"""meshlink.py against the official Meshtastic protobufs and a fake MeshBoost node on a pty."""
import json
import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "UI"))
sys.path.insert(0, HERE)

import meshlink as ml  # noqa: E402
from fake_node import FAR, MY, PEER, FakeNode  # noqa: E402
from meshtastic.protobuf import mesh_pb2  # noqa: E402


class Codec(unittest.TestCase):
    def test_to_radio_packet_matches_official(self):
        b = ml.to_radio_packet(ml.enc_packet(0x0badf00d, 0x7fffffff, 1, "hi ☕".encode(), channel=2, want_ack=True))
        tr = mesh_pb2.ToRadio()
        tr.ParseFromString(b)
        p = tr.packet
        self.assertEqual((p.to, p.id, p.channel, p.want_ack, p.decoded.portnum, p.decoded.payload),
                         (0x0badf00d, 0x7fffffff, 2, True, 1, "hi ☕".encode()))

    def test_broadcast_and_private_port(self):
        tr = mesh_pb2.ToRadio()
        tr.ParseFromString(ml.to_radio_packet(ml.enc_packet(ml.BROADCAST, 5, 300, b"status")))
        self.assertEqual((tr.packet.to, tr.packet.decoded.portnum, tr.packet.want_ack), (0xFFFFFFFF, 300, False))

    def test_want_config_heartbeat_disconnect(self):
        tr = mesh_pb2.ToRadio()
        tr.ParseFromString(ml.to_radio_want_config(123456789))
        self.assertEqual(tr.want_config_id, 123456789)
        tr = mesh_pb2.ToRadio()
        tr.ParseFromString(ml.to_radio_heartbeat(42))
        self.assertEqual(tr.WhichOneof("payload_variant"), "heartbeat")
        self.assertEqual(tr.heartbeat.nonce, 42)
        tr = mesh_pb2.ToRadio()
        tr.ParseFromString(ml.to_radio_disconnect())
        self.assertTrue(tr.disconnect)

    def test_negative_rssi_decodes(self):
        fr = mesh_pb2.FromRadio()
        fr.packet.rx_rssi = -101
        fr.packet.decoded.portnum = 1
        m = ml.decode(fr.packet.SerializeToString())
        self.assertEqual(ml.g_sint32(m, 12), -101)

    def test_frame_reader_skips_junk_and_splits(self):
        r = ml.FrameReader()
        a, b = ml.frame(b"\x08\x01"), ml.frame(b"\x10\x02")
        data = b"boot log\r\n\x94junk" + a + b"\x94\xc3"  # stray start byte + a partial header
        out = r.feed(data) + r.feed(b"\x00\x02\x18\x03" + b)
        self.assertEqual(out, [b"\x08\x01", b"\x18\x03", b"\x10\x02"])
        self.assertIn("boot log", r.text_lines())


class LinkCase(unittest.TestCase):
    node_kwargs = {}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.node = FakeNode(**self.node_kwargs)
        self.link = ml.MeshLink()
        self.assertTrue(self.link.connect(self.node.path))
        self.wait(lambda: self.link.synced)

    def tearDown(self):
        self.link.disconnect(quiet=True)
        self.node.stop = True
        self.tmp.cleanup()

    def wait(self, cond, t=3.0):
        end = time.time() + t
        while time.time() < end:
            if cond():
                return
            time.sleep(0.02)
        self.fail("timed out")

    def status(self, text):
        return next(m.status for m in self.link.message_list() if m.text == text)


class EndToEnd(LinkCase):
    def test_sync_nodes_radio(self):
        L = self.link
        self.assertEqual(L.my_num, MY)
        self.assertEqual(L.fw, "2.8.3.mb1")
        self.assertEqual((L.preset_name, L.sf, ml.REGIONS[L.region], L.hop_limit), ("LongFast", 11, "US", 3))
        self.wait(lambda: L.message_list())
        n = {x.num: x for x in L.sorted_nodes()}
        self.assertNotIn(MY, n)
        self.assertEqual((n[PEER].short, n[PEER].hops, n[FAR].hops), ("PEER", 0, 3))
        self.assertAlmostEqual(n[PEER].snr, -4.5)     # updated from the live direct packet
        self.assertEqual(n[PEER].battery, 77)
        msg = L.message_list()[0]
        self.assertEqual((msg.frm, msg.text, msg.rssi, msg.hops), (PEER, "hello deck ☕", -101, 0))

    def test_meshboost_status_and_command(self):
        L = self.link
        L.poll()
        self.wait(lambda: L.meshboost_view() is not None)
        v = L.meshboost_view()
        self.assertEqual((v["version"], v["battery"], v["margin"], v["outbox_waiting"], v["saver_on"]),
                         ("1.1.0", 87, 14.0, 1, True))
        self.assertEqual((v["clients"], v["ble_clients"]), (2, 1))
        L.meshboost("saver off")
        self.wait(lambda: L.meshboost_view()["saver_on"] is False)

    def test_outbox_list_is_not_a_status(self):
        L, node = self.link, self.node
        L.poll()
        self.wait(lambda: L.meshboost_view() is not None)
        for payload in (b'{"obl":7}', b'{"obl":[["x",1,2,3]]}', b'[1]', b'{"v":"1.3.0","ok":1,"obl":[[%d,5,0,1]]}' % PEER):
            node.reply_packet(MY, MY, 300, payload, 1)
        self.wait(lambda: L.outbox == [(PEER, 5, 0, 1)])
        self.assertEqual(L.meshboost_view()["battery"], 87)
        node.reply_packet(PEER, MY, 300, b'{"v":"9","bat":["x"]}', 1)          # someone else's idea of our status
        node.reply_packet(MY, MY, 300, b'{"obl":[]}', 1)
        self.wait(lambda: L.outbox == [])
        self.assertEqual(L.meshboost_view()["battery"], 87)

    def test_receipts(self):
        L = self.link
        L.send_text("to peer", dest=PEER)
        L.send_text("to all")
        L.send_text("to far", dest=FAR)
        self.wait(lambda: self.status("to peer") == "delivered" and self.status("to all") == "sent")
        self.wait(lambda: self.status("to far") == "delivered")   # failed first, then the late outbox ACK
        sent = [tr for tr in self.node.received
                if tr.WhichOneof("payload_variant") == "packet" and tr.packet.decoded.portnum == 1]
        self.assertTrue(all(tr.packet.want_ack for tr in sent))

    def test_long_text_is_cut_on_a_character_boundary(self):
        L = self.link
        text = "☕" * 100                                  # 300 bytes of 3-byte characters
        L.send_text(text, dest=PEER)
        self.wait(lambda: any(tr.WhichOneof("payload_variant") == "packet" and tr.packet.decoded.portnum == 1
                              for tr in self.node.received))
        sent = [tr.packet.decoded.payload for tr in self.node.received
                if tr.WhichOneof("payload_variant") == "packet" and tr.packet.decoded.portnum == 1][-1]
        self.assertLessEqual(len(sent), ml.MAX_TEXT_BYTES)
        self.assertEqual(sent.decode("utf-8"), "☕" * 66)   # decodes cleanly: no half character at the end
        self.assertEqual(L.message_list()[-1].text, "☕" * 66)

    def test_stale_follows_the_poll_interval(self):
        L = self.link
        L.poll(2.0)
        self.wait(lambda: L.meshboost_view() is not None)
        L.mb_time = time.monotonic() - 10                 # last status 10 s ago
        self.assertTrue(L.meshboost_view()["stale"])      # 3 x 2 s + 2 = 8 s
        L.poll(15.0)                                      # off the MESH page the deck asks every 15 s
        self.assertFalse(L.meshboost_view()["stale"])

    def test_message_sent_from_the_phone_shows_as_ours(self):
        L = self.link
        self.wait(lambda: L.message_list())
        fr = mesh_pb2.FromRadio()                         # MeshBoost 1.1 copies what the phone app sends
        p = fr.packet
        setattr(p, "from", MY)
        p.to, p.id = PEER, 0x4242
        p.decoded.portnum = 1
        p.decoded.payload = "typed on the phone".encode()
        self.node.send(fr)
        self.wait(lambda: any(m.text == "typed on the phone" for m in L.message_list()))
        m = next(m for m in L.message_list() if m.text == "typed on the phone")
        self.assertEqual((m.mine, m.to, m.status, m.via), (True, PEER, "sent", "phone"))
        ok = mesh_pb2.Routing()
        self.node.reply_packet(PEER, MY, 5, ok.SerializeToString(), 0x4242)   # the peer's ACK, fanned out too
        self.wait(lambda: self.status("typed on the phone") == "delivered")

    def test_same_packet_twice_is_one_message(self):
        L = self.link
        self.wait(lambda: L.message_list())
        self.node.config(12345)                           # replays the greeting packet with the same id
        time.sleep(0.3)
        self.assertEqual(sum(1 for m in L.message_list() if m.text == "hello deck ☕"), 1)


    def test_control_characters_from_the_radio_are_blanked(self):
        L = self.link
        fr = mesh_pb2.FromRadio()
        p = fr.packet
        setattr(p, "from", PEER)
        p.to, p.id = 0xFFFFFFFF, 0x4343
        p.decoded.portnum = 1
        p.decoded.payload = b"a\x00b\x1b[2J\nc"
        self.node.send(fr)
        self.wait(lambda: any(m.pid == 0x4343 for m in L.message_list()))
        self.assertEqual(next(m.text for m in L.message_list() if m.pid == 0x4343), "a b [2J c")


class OlderMeshBoost(LinkCase):
    node_kwargs = {"version": "1.0.0", "extra": {}}

    def test_no_client_count_before_1_1(self):
        L = self.link
        L.poll()
        self.wait(lambda: L.meshboost_view() is not None)
        v = L.meshboost_view()
        self.assertEqual(v["version"], "1.0.0")
        self.assertIsNone(v["clients"])


class History(LinkCase):
    def test_round_trip(self):
        path = os.path.join(self.tmp.name, "hist.jsonl")
        L = self.link
        L.load_history(path)
        self.wait(lambda: L.message_list())
        L.send_text("to peer", dest=PEER)
        self.wait(lambda: self.status("to peer") == "delivered")
        L.save_history(force=True)

        again = ml.MeshLink()
        self.assertEqual(again.load_history(path), 2)
        msgs = again.message_list()
        self.assertEqual([m.text for m in msgs], ["hello deck ☕", "to peer"])
        self.assertEqual((msgs[1].mine, msgs[1].status, msgs[1].to), (True, "delivered", PEER))
        self.assertEqual(msgs[0].rssi, -101)

    def test_unanswered_send_is_not_shown_as_sending_forever(self):
        path = os.path.join(self.tmp.name, "hist.jsonl")
        with open(path, "w") as f:
            f.write(json.dumps({"t": 1.0, "frm": MY, "to": PEER, "text": "x", "pid": 9, "mine": True,
                                "status": "sending"}) + "\n")
            f.write("not json\n")                         # a torn line is skipped, not fatal
        L = ml.MeshLink()
        self.assertEqual(L.load_history(path), 1)
        self.assertEqual(L.message_list()[0].status, "not confirmed")

    def test_clear_empties_the_file(self):
        path = os.path.join(self.tmp.name, "hist.jsonl")
        L = self.link
        L.load_history(path)
        self.wait(lambda: L.message_list())
        L.save_history(force=True)
        L.clear_history()
        self.assertEqual(ml.MeshLink().load_history(path), 0)

    def test_missing_file_is_fine(self):
        self.assertEqual(ml.MeshLink().load_history(os.path.join(self.tmp.name, "none", "h.jsonl")), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
