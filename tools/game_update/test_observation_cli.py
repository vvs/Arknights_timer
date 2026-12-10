"""CLI output contract tests with an entirely synthetic supervisor."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from tools.game_update.en_connection import Unavailable
from tools.game_update.en_observation_profile import PROFILE_DIGEST
from tools.game_update.en_live_reader import main
from tools.game_update.test_observation_stream import managed


class Supervisor:
    session = "connection-a"
    reader = object()
    terminal = None
    last_reason = None
    pending_cleanup = None

    def __init__(self, fail=False, bad=False):
        self.fail = fail
        self.bad = bad
        self.closed = False

    def sample(self):
        r = managed(1)
        r["source"] = "en37.7.41-readonly-experimental"
        r["profile_sha256"] = PROFILE_DIGEST
        if self.bad:
            r["connection_session_id"] = "unexpected"
        return r

    def close(self):
        self.closed = True
        if self.fail:
            raise Unavailable("remote_exit_unconfirmed")


class CLITests(unittest.TestCase):
    def invoke(self, fake, *, scope=True):
        args = ["reader", "--adb", "fixture", "--serial", "fixture",
                "--managed", "--discover-binding", "--lifecycle",
                "--memsrv", "fixture", "--memsrv-sha256", "0"*64,
                "--contract-v2", "--samples", "1", "--hz", "1"]
        if scope:
            args += ["--account-scope", "FUN"]
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.argv", args), patch(
            "tools.game_update.en_connection.ConnectionSupervisor",
            return_value=fake
        ) as factory, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main()
        return code, out.getvalue(), err.getvalue(), factory

    def test_only_v2_output_and_explicit_scope(self):
        fake = Supervisor()
        code, stdout, stderr, factory = self.invoke(fake)
        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertTrue(fake.closed)
        rows = [json.loads(line) for line in stdout.splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["version"], 2)
        self.assertEqual(rows[0]["identity"]["account_scope"], "FUN")
        self.assertEqual(rows[0]["stage"]["dp"]["state"], "candidate")

    def test_scope_required_before_transport_setup(self):
        code, stdout, stderr, factory = self.invoke(Supervisor(), scope=False)
        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertIn("account_scope", stderr)
        factory.assert_not_called()

    def test_cleanup_error_never_mixes_raw_output(self):
        fake = Supervisor(fail=True)
        code, stdout, stderr, _ = self.invoke(fake)
        self.assertEqual(code, 3)
        self.assertTrue(fake.closed)
        self.assertEqual(len(stdout.splitlines()), 1)
        self.assertEqual(json.loads(stdout)["version"], 2)
        self.assertIn("cleanup_failed", stderr)

    def test_rejected_stream_stops_with_no_raw_output(self):
        fake = Supervisor(bad=True)
        code, stdout, stderr, _ = self.invoke(fake)
        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertIn("observation_unavailable", stderr)
        self.assertTrue(fake.closed)


if __name__ == "__main__":
    unittest.main()
