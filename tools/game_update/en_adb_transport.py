"""Opt-in recovery of one explicitly selected local ADB TCP transport.

Never changes Android privileges, restarts adbd, starts the emulator,
disconnects a healthy transport, or selects another device.
"""
import re
import subprocess
import time

from tools.game_update.en_connection import Unavailable


def ensure_transport(adb, serial, *, run=subprocess.run, sleep=time.sleep):
    match = re.fullmatch(r"127\.0\.0\.1:([1-9][0-9]{0,4})", serial)
    if not match or int(match[1]) > 65535:
        raise Unavailable("adb_recovery_endpoint_invalid")

    def call(*args, timeout=4):
        try:
            return run([str(adb), *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            return None

    def online():
        result = call("-s", serial, "get-state")
        return (result is not None and result.returncode == 0
                and result.stdout.strip() == "device")

    if online():
        return False

    for attempt in range(3):
        listing = call("devices")
        if listing is not None and listing.returncode == 0:
            # Only an explicitly offline, exact serial can be disconnected.
            # Recheck state before doing anything disruptive.
            offline = any(line.split()[:2] == [serial, "offline"]
                          for line in listing.stdout.splitlines())
            if online():
                return False
            if offline:
                call("disconnect", serial)
        call("connect", serial, timeout=6)
        if online():
            return True
        if attempt < 2:
            sleep(.5)
    raise Unavailable("adb_transport_unavailable")
