"""Transport-only recovery tests. No real device calls."""
import subprocess
import unittest

from tools.game_update.en_adb_transport import ensure_transport
from tools.game_update.en_connection import Unavailable

SERIAL = "127.0.0.1:16384"


class FakeADB:
    def __init__(self,state="device",connect_works=True):
        self.state=state
        self.connect_works=connect_works
        self.calls=[]
        self.sleeps=[]
        self.timeout=False

    def run(self,args,**kwargs):
        self.calls.append(args[1:])
        if self.timeout:
            raise subprocess.TimeoutExpired(args,kwargs["timeout"])
        cmd=args[1:]
        if cmd==["-s",SERIAL,"get-state"]:
            return subprocess.CompletedProcess(args,0 if self.state=="device" else 1,
                                               self.state,"")
        if cmd==["devices"]:
            listing="List of devices attached\n127.0.0.1:7555 device\n"
            if self.state:
                listing+=SERIAL+" "+self.state+"\n"
            return subprocess.CompletedProcess(args,0,listing,"")
        if cmd==["disconnect",SERIAL]:
            self.state=""
        elif cmd==["connect",SERIAL]:
            if self.connect_works:
                self.state="device"
        else:
            raise AssertionError(cmd)
        return subprocess.CompletedProcess(args,0,"","")

    def ensure(self,serial=SERIAL):
        return ensure_transport("fake-adb",serial,run=self.run,
                                sleep=self.sleeps.append)


class TransportTests(unittest.TestCase):
    def test_healthy_transport_not_modified(self):
        f=FakeADB()
        self.assertFalse(f.ensure())
        self.assertEqual(f.calls,[["-s",SERIAL,"get-state"]])

    def test_missing_transport_connects_only_requested_serial(self):
        f=FakeADB("")
        self.assertTrue(f.ensure())
        self.assertIn(["connect",SERIAL],f.calls)
        self.assertFalse(any(c[0]=="disconnect" for c in f.calls))

    def test_offline_exact_serial_reconnect(self):
        f=FakeADB("offline")
        self.assertTrue(f.ensure())
        self.assertIn(["disconnect",SERIAL],f.calls)
        self.assertIn(["connect",SERIAL],f.calls)

    def test_no_other_devices_or_global_restart(self):
        f=FakeADB("",False)
        with self.assertRaisesRegex(Unavailable,"adb_transport_unavailable"):
            f.ensure()
        self.assertEqual(f.calls.count(["connect",SERIAL]),3)
        self.assertEqual(f.sleeps,[.5,.5])
        self.assertFalse(any("7555" in " ".join(c) for c in f.calls))
        self.assertFalse(any("root" in c or "kill-server" in c for c in f.calls))

    def test_timeout_remains_bounded(self):
        f=FakeADB()
        f.timeout=True
        with self.assertRaisesRegex(Unavailable,"adb_transport_unavailable"):
            f.ensure()
        self.assertEqual(f.calls.count(["connect",SERIAL]),3)

    def test_unexpected_endpoint_not_contacted(self):
        f=FakeADB()
        for serial in ("emulator-5554","192.168.1.1:5555","127.0.0.1:65536","127.0.0.1:0"):
            with self.assertRaisesRegex(Unavailable,"adb_recovery_endpoint_invalid"):
                f.ensure(serial)
        self.assertEqual(f.calls,[])
