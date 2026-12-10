"""Replay boundary regressions, including actual test-owned child exits."""
import base64
import json
import subprocess
import sys
import unittest

from tools.game_update.observation_replay_boundary import ReplayBoundary
from tools.game_update.test_observation_v2 import identity, snapshot


def line(row=None):
    return json.dumps(snapshot() if row is None else row).encode("utf-8") + b"\n"


class ReplayBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.b = ReplayBoundary(identity())

    def seed(self):
        self.b.accept_line(line())
        self.assertEqual(self.b.fresh(110, 30)["stage"]["dp"]["value"], 0)

    def assert_closed(self):
        self.assertTrue(self.b.closed)
        self.assertIsNone(self.b.inspect())
        self.assertIsNone(self.b.fresh(110, 30))
        with self.assertRaises(ValueError):
            self.b.accept_line(line(dict(snapshot(), sequence=2)))

    def test_eof_and_explicit_close(self):
        self.seed()
        self.assertIsNone(self.b.accept_line(b""))
        self.b.close()
        self.assert_closed()

    def test_explicit_io_failure_notification(self):
        self.seed()
        self.b.close()
        self.assert_closed()

    def test_crlf_and_multiple_frames_in_order(self):
        self.seed()
        self.b.accept_line(line(dict(snapshot(), sequence=2))[:-1] + b"\r\n")
        self.assertEqual(self.b.fresh(110, 30)["sequence"], 2)

    def test_reject_malformed_or_unterminated_records(self):
        for bad in (b"{", line(dict(snapshot(), sequence=2))[:-1],
                    b"{}\n{}\n", b"\xff\n", b"\n", b"NaN\n",
                    b'{"version":2,"version":2}\n', b"[" * 1500 + b"\n"):
            with self.subTest(bad=bad[:40]):
                self.b = ReplayBoundary(identity())
                self.seed()
                with self.assertRaises((ValueError, RecursionError)):
                    self.b.accept_line(bad)
                self.assert_closed()

    def test_size_bound(self):
        self.b = ReplayBoundary(identity(), max_line_bytes=len(line()))
        self.seed()
        with self.assertRaisesRegex(ValueError, "exceeds limit"):
            self.b.accept_line(b" " * len(line()) + b"\n")
        self.assert_closed()

    def test_duplicate_sequence_is_terminal(self):
        self.seed()
        with self.assertRaisesRegex(ValueError, "sequence"):
            self.b.accept_line(line())
        self.assert_closed()

    def test_mismatched_identity_is_terminal(self):
        self.seed()
        with self.assertRaisesRegex(ValueError, "mismatch"):
            self.b.accept_line(line(dict(snapshot(), sequence=2,
                                         identity=identity(session="other"))))
        self.assert_closed()

    def test_live_identity_is_not_supported(self):
        for kind in ("runtime", "screen"):
            with self.assertRaisesRegex(ValueError, "offline replay only"):
                ReplayBoundary(identity(kind=kind))

    def test_child_clean_exit_and_nonzero_exit(self):
        for code in (0, 7):
            with self.subTest(code=code):
                self.b = ReplayBoundary(identity())
                payload = base64.b64encode(line()).decode("ascii")
                child = subprocess.run(
                    [sys.executable, "-c",
                     "import base64,sys;sys.stdout.buffer.write(base64.b64decode(sys.argv[1]));"
                     "sys.stdout.buffer.flush();sys.exit(int(sys.argv[2]))", payload, str(code)],
                    capture_output=True, timeout=10)
                self.assertEqual(child.returncode, code)
                self.b.accept_line(child.stdout)
                self.assertIsNotNone(self.b.fresh(110, 30))
                self.b.accept_line(b"")
                self.assert_closed()

    def test_child_truncated_output(self):
        payload = base64.b64encode(line() + b'{"version":2').decode("ascii")
        child = subprocess.run(
            [sys.executable, "-c",
             "import base64,sys;sys.stdout.buffer.write(base64.b64decode(sys.argv[1]));"
             "sys.stdout.buffer.flush();sys.exit(9)", payload],
            capture_output=True, timeout=10)
        self.assertEqual(child.returncode, 9)
        first, partial = child.stdout.split(b"\n", 1)
        self.b.accept_line(first + b"\n")
        self.assertIsNotNone(self.b.fresh(110, 30))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.b.accept_line(partial)
        self.assert_closed()

    def test_killed_child_cannot_leave_snapshot_current(self):
        payload = base64.b64encode(line()).decode("ascii")
        child = subprocess.Popen(
            [sys.executable, "-u", "-c",
             "import base64,sys,time;sys.stdout.buffer.write(base64.b64decode(sys.argv[1]));"
             "sys.stdout.buffer.flush();time.sleep(30)", payload],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            self.b.accept_line(child.stdout.readline(65537))
            self.assertIsNotNone(self.b.fresh(110, 30))
            child.kill()
            child.wait(timeout=10)
            self.assertNotEqual(child.returncode, 0)
            self.b.accept_line(child.stdout.readline(65537))
            self.assert_closed()
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)
            child.stdout.close()
            child.stderr.close()


if __name__ == "__main__":
    unittest.main()
