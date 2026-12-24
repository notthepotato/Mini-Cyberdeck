"""A fake MeshBoost T-Beam on a pty, built with the official Meshtastic protobufs (pip install meshtastic)."""
import os, struct, threading, time, json, select
from meshtastic.protobuf import mesh_pb2, portnums_pb2, config_pb2, channel_pb2, telemetry_pb2

MY = 0x1234abcd
PEER = 0x0badf00d
FAR = 0x0c0ffee0

def frame(msg):
    b = msg.SerializeToString()
    return bytes([0x94, 0xC3, len(b) >> 8, len(b) & 0xff]) + b

class FakeNode:
    def __init__(self, meshboost=True, version="1.1.0", extra=None):
        self.meshboost = meshboost
        self.version = version
        self.extra = {"cl": [2, 1]} if extra is None else extra   # MeshBoost 1.1+: the deck plus a phone on Bluetooth
        self.master, slave = os.openpty()
        self.path = os.ttyname(slave)
        self.slave = slave
        self.received = []
        self.saver = True
        self.stop = False
        self.buf = bytearray()
        threading.Thread(target=self.loop, daemon=True).start()

    def send(self, fr):
        os.write(self.master, frame(fr))

    def status(self):
        return json.dumps({"v": self.version, "ok": 1, "bat": [1, 87, 3980, 0, 0, 580], "sv": [1 if self.saver else 0, 0, 1],
                           "ob": [1, 1], "hs": 1, "lk": [1, -97, -3.5, 14.0, 9.1, 3.0, 16, 11, 12, PEER, 0], **self.extra},
                          separators=(",", ":")).encode()

    def config(self, nonce):
        os.write(self.master, b"INFO | boot noise before API mode\r\n")
        fr = mesh_pb2.FromRadio(); fr.my_info.my_node_num = MY; self.send(fr)
        fr = mesh_pb2.FromRadio(); fr.metadata.firmware_version = "2.8.3.mb1"; self.send(fr)
        for num, short, long, snr, hops in ((MY, "TB1", "T-Beam one", 0, 0), (PEER, "PEER", "Peer node", 6.25, 0),
                                             (FAR, "FAR", "Far node", -2.0, 3)):
            fr = mesh_pb2.FromRadio()
            ni = fr.node_info
            ni.num = num; ni.user.id = f"!{num:08x}"; ni.user.long_name = long; ni.user.short_name = short
            ni.snr = snr; ni.last_heard = int(time.time()) - 30; ni.hops_away = hops
            ni.device_metrics.battery_level = 77; ni.device_metrics.voltage = 3.91
            self.send(fr)
        fr = mesh_pb2.FromRadio(); fr.config.lora.use_preset = True
        fr.config.lora.modem_preset = config_pb2.Config.LoRaConfig.LONG_FAST
        fr.config.lora.region = config_pb2.Config.LoRaConfig.US; fr.config.lora.hop_limit = 3; self.send(fr)
        fr = mesh_pb2.FromRadio(); fr.channel.index = 0; fr.channel.role = channel_pb2.Channel.PRIMARY; self.send(fr)
        fr = mesh_pb2.FromRadio(); fr.config_complete_id = nonce; self.send(fr)
        # an incoming chat with a negative RSSI, relayed over 1 hop
        fr = mesh_pb2.FromRadio()
        p = fr.packet; setattr(p, "from", PEER); p.to = 0xFFFFFFFF; p.id = 0x55; p.rx_snr = -4.5; p.rx_rssi = -101
        p.hop_start = 3; p.hop_limit = 3; p.decoded.portnum = portnums_pb2.TEXT_MESSAGE_APP; p.decoded.payload = "hello deck ☕".encode()
        self.send(fr)

    def reply_packet(self, src, to, port, payload, request_id):
        fr = mesh_pb2.FromRadio()
        p = fr.packet; setattr(p, "from", src); p.to = to; p.id = 0x77
        p.decoded.portnum = port; p.decoded.payload = payload; p.decoded.request_id = request_id
        self.send(fr)

    def handle(self, tr):
        self.received.append(tr)
        which = tr.WhichOneof("payload_variant")
        if which == "want_config_id":
            self.config(tr.want_config_id)
        elif which == "packet":
            p = tr.packet
            if p.decoded.portnum == 300:
                if not self.meshboost:
                    return
                cmd = p.decoded.payload.decode()
                if cmd == "saver off": self.saver = False
                if cmd == "saver on": self.saver = True
                if cmd == "outbox list" and self.version >= "1.3":
                    held = {"v": self.version, "ok": 1, "obl": [[FAR, 72, 1, 2]]}
                    self.reply_packet(MY, MY, 300, json.dumps(held).encode(), p.id)
                    return
                self.reply_packet(MY, MY, 300, self.status(), p.id)
            elif p.decoded.portnum == portnums_pb2.TEXT_MESSAGE_APP:
                r = mesh_pb2.Routing(); r.error_reason = mesh_pb2.Routing.MAX_RETRANSMIT if p.to == FAR else mesh_pb2.Routing.NONE
                self.reply_packet(MY if p.to in (FAR, 0xFFFFFFFF) else p.to, MY, portnums_pb2.ROUTING_APP, r.SerializeToString(), p.id)
                if p.to == FAR:   # MeshBoost outbox later delivers it and reports against the original id
                    time.sleep(0.2)
                    ok = mesh_pb2.Routing()
                    self.reply_packet(FAR, MY, portnums_pb2.ROUTING_APP, ok.SerializeToString(), p.id)

    def loop(self):
        while not self.stop:
            r, _, _ = select.select([self.master], [], [], 0.1)
            if not r: continue
            try:
                self.buf.extend(os.read(self.master, 4096))
            except OSError:
                return
            while True:
                i = self.buf.find(b"\x94\xc3")
                if i < 0 or len(self.buf) < i + 4: break
                ln = (self.buf[i+2] << 8) | self.buf[i+3]
                if len(self.buf) < i + 4 + ln: break
                tr = mesh_pb2.ToRadio(); tr.ParseFromString(bytes(self.buf[i+4:i+4+ln]))
                del self.buf[:i+4+ln]
                self.handle(tr)
