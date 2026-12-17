"""No network or production credentials required."""
import unittest
from game_relay import Pair, sign


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.pair = Pair(0, seconds=60)
        self.h, self.g = ("127.0.0.1", 1000), ("127.0.0.1", 2000)

    def packet(self, role, seq, data=b""):
        body = role + self.pair.id + seq.to_bytes(8, "little") + data
        return sign(self.pair.peers[role].key, body)

    def test_forward_only_to_registered_peer(self):
        self.assertIsNone(self.pair.route(self.packet(b"G", 1, b"hello"), self.g, 1))
        ack, target = self.pair.route(self.packet(b"H", 1), self.h, 1)
        self.assertEqual(target, self.h)
        self.assertEqual(ack[:1], b"h")
        self.assertIsNone(self.pair.route(ack, self.h, 1))
        for n in [3, 2]:
            message = bytes([n]) * 1200
            frame, target = self.pair.route(self.packet(b"G", n, message), self.g, 2)
            self.assertEqual(target, self.h)
            self.assertEqual(frame[17:-16], message)
            self.assertEqual(frame, sign(self.pair.peers[b"H"].key, frame[:-16]))
            self.assertIsNone(self.pair.route(self.packet(b"G", n, message), self.g, 2))

    def test_bad_pairs_cannot_register_or_move_a_peer(self):
        packet = self.packet(b"H", 1)
        for bad in [b"", packet[:-1], packet + b"x", b"G" + packet[1:],
                    self.packet(b"H", 0), self.packet(b"H", 2, bytes(1201)),
                    sign(bytes(32), packet[:-16])]:
            self.assertIsNone(self.pair.route(bad, self.g, 1))
        self.assertIsNone(self.pair.peers[b"H"].address)
        self.pair.route(packet, self.h, 2)
        self.assertIsNone(self.pair.route(self.packet(b"H", 2), self.g, 3))
        self.assertEqual(self.pair.peers[b"H"].address, self.h)
        self.assertIsNone(self.pair.route(self.packet(b"G", 3, b"late"), self.g, 12))

    def test_time_volume_and_rate_caps(self):
        self.assertIsNone(self.pair.route(self.packet(b"H", 1), self.h, 60))
        for i in range(1,351):
            self.assertIsNotNone(self.pair.route(self.packet(b"H", i), self.h, 2))
        self.assertIsNone(self.pair.route(self.packet(b"H", 351), self.h, 2))
        self.pair.budget = 33
        self.assertIsNotNone(self.pair.route(self.packet(b"H", 352), self.h, 3))
        self.assertIsNone(self.pair.route(self.packet(b"H", 353), self.h, 4))

    def test_passes_have_distinct_keys(self):
        server = "127.0.0.1:41220"
        h, g = self.pair.passes(server)
        self.assertNotIn(self.pair.peers[b"H"].key.hex(), g)
        self.assertNotIn(self.pair.peers[b"G"].key.hex(), h)
        self.assertTrue(g.endswith("," + server))


if __name__ == "__main__":
    unittest.main()
