import socket
import threading
import unittest

from tools.transport_lab.stream_lab import Latest, Sample, consume, frame


class StreamLabTests(unittest.TestCase):
    def test_latest_slot_replaces_and_expires(self):
        slot = Latest()
        for i in range(1, 10001):
            slot.publish(Sample(i, i, 100))
        self.assertEqual(slot.latest_received(10, now_ns=110).sequence, 10000)
        self.assertIsNone(slot.latest_received(10, now_ns=111))
        self.assertIsNone(slot.latest_received(10, now_ns=99))
        slot.close()
        self.assertIsNone(slot.latest_received(10, now_ns=100))
        with self.assertRaises(ValueError):
            slot.publish(Sample(10001, 10001, 101))

    def test_regressed_producer_clock(self):
        slot = Latest()
        slot.publish(Sample(1, 2, 100))
        with self.assertRaises(ValueError):
            slot.publish(Sample(2, 1, 101))
        self.assertIsNone(slot.latest_received(10, now_ns=101))

    def run_case(self, data, expected, *, stall=False):
        a, b = socket.socketpair()
        slot = Latest()
        observed = []
        errors = []
        def receiver():
            try:
                consume(a, slot, timeout_s=0.15,
                        on_sample=lambda s: observed.append(s.sequence))
            except Exception as e:
                errors.append(e)
        t = threading.Thread(target=receiver)
        t.start()
        try:
            b.sendall(data)
            if not stall:
                b.shutdown(socket.SHUT_WR)
            t.join(3)
            self.assertFalse(t.is_alive())
            self.assertIsNone(slot.latest_received(10**12))
            if expected is None:
                self.assertEqual(errors, [])
            else:
                self.assertEqual(len(errors), 1)
                self.assertIsInstance(errors[0], expected)
        finally:
            b.close()
            t.join(3)
        return observed

    def test_clean_eof(self):
        self.assertEqual(self.run_case(frame(1, 1)+frame(2, 2), None), [1,2])

    def test_truncated_frame(self):
        self.assertEqual(self.run_case(frame(1, 1)+frame(2, 2)[:10], EOFError), [1])

    def test_duplicate_sequence(self):
        self.assertEqual(self.run_case(frame(1, 1)*2, ValueError), [1])

    def test_bad_payload(self):
        self.assertEqual(self.run_case(frame(1, 1)+frame(2, 2)[:-1]+b"x", ValueError), [1])

    def test_silent_producer(self):
        self.assertEqual(self.run_case(frame(1, 1), TimeoutError, stall=True), [1])

    def test_partial_frame_stall(self):
        self.assertEqual(self.run_case(frame(1, 1)+frame(2, 2)[:10],
                                       TimeoutError, stall=True), [1])

    def test_invalid_timeout_closes_owned_socket_and_slot(self):
        a, b = socket.socketpair()
        slot = Latest()
        slot.publish(Sample(1, 1, 1))
        try:
            with self.assertRaises(ValueError):
                consume(a, slot, timeout_s=0)
            self.assertEqual(a.fileno(), -1)
            self.assertIsNone(slot.latest_received(100, now_ns=1))
        finally:
            a.close()
            b.close()

    def test_replacement_is_separate_slot(self):
        old = Latest()
        old.publish(Sample(1, 1, 1))
        old.close()
        new = Latest()
        new.publish(Sample(1, 1, 2))
        self.assertIsNone(old.latest_received(100, now_ns=2))
        self.assertEqual(new.latest_received(100, now_ns=2).sequence, 1)


if __name__ == "__main__":
    unittest.main()
