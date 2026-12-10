"""Reproducible, bounded Android experiment using only our synthetic publisher."""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import socket
import statistics
import subprocess
import threading
import time

from tools.transport_lab.stream_lab import Latest, consume


def stats(ns):
    a = sorted(ns)
    return dict(median_ms=round(statistics.median(a)/1e6, 4),
                p99_ms=round(a[int(.99*(len(a)-1))]/1e6, 4),
                max_ms=round(a[-1]/1e6, 4))


def build(args, directory):
    jar = args.sdk / "platforms" / "android-28" / "android.jar"
    d8 = args.sdk / "build-tools" / "28.0.2" / "lib" / "d8.jar"
    src = Path(__file__).with_name("SyntheticPublisher.java")
    subprocess.run([str(args.javac), "-source", "8", "-target", "8",
                    "-classpath", str(jar), "-d", str(directory), str(src)],
                   check=True, timeout=20)
    subprocess.run([str(args.javac.with_name("java.exe")), "-cp", str(d8),
                    "com.android.tools.r8.D8", "--min-api", "28", "--lib",
                    str(jar), "--output", str(directory),
                    str(directory / "SyntheticPublisher.class")],
                   check=True, timeout=20)


def experiment(adb, directory):
    def run(args):
        return subprocess.run(adb+args, check=True, timeout=8, capture_output=True)

    def verify(condition, detail):
        if not condition:
            raise RuntimeError(str(detail))

    baseline = run(["reverse", "--list"]).stdout
    root = "/data/local/tmp/transport-lab-" + secrets.token_hex(8)
    dex = root + "/classes.dex"
    results = []
    run(["shell", f"mkdir -m 700 {root}"])
    try:
        run(["push", str(directory / "classes.dex"), dex])
        run(["shell", f"chmod 400 {dex}"])
        old = None
        for hz, count, mode in [(30, 60, "normal"), (60, 120, "normal"),
                                (120, 720, "normal"), (120, 12, "stall"),
                                (120, 12, "partial"), (120, 120, "normal")]:
            name = "transport-lab-" + secrets.token_hex(12)
            spec = "localabstract:" + name
            child = listener = conn = thread = None
            owned = False
            slot = Latest()
            samples, errors, queries, finished = [], [], [], []
            try:
                listener = socket.socket()
                listener.bind(("127.0.0.1", 0))
                listener.listen(1)
                listener.settimeout(4)
                port = listener.getsockname()[1]
                run(["reverse", "--no-rebind", spec, f"tcp:{port}"])
                owned = True
                child = subprocess.Popen(
                    adb+["shell", "-T", f"CLASSPATH={dex} toybox timeout 15 "
                         f"app_process /system/bin SyntheticPublisher {name} {hz} {count} {mode}"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE)
                conn, _ = listener.accept()
                listener.close()
                listener = None
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                def receive():
                    try:
                        consume(conn, slot, timeout_s=.1, on_sample=samples.append)
                    except Exception as e:
                        errors.append(type(e).__name__)
                    finally:
                        finished.append(time.perf_counter_ns())

                thread = threading.Thread(target=receive)
                thread.start()
                last = misses = 0
                end = time.perf_counter() + 12
                while thread.is_alive() and time.perf_counter() < end:
                    t = time.perf_counter_ns()
                    value = slot.latest_received(100_000_000)
                    queries.append(time.perf_counter_ns()-t)
                    if value is not None:
                        verify(value.sequence >= last, "sequence regressed")
                        last = value.sequence
                    else:
                        misses += 1
                    time.sleep(.002)
                thread.join(1)
                verify(not thread.is_alive(), "receiver did not stop")
                verify(slot.latest_received(10**12) is None, "closed slot retained sample")
                if old is not None:
                    verify(old.latest_received(10**12) is None, "old slot reopened")
                old = slot
                expected = {"normal": [], "stall": ["TimeoutError"],
                            "partial": ["EOFError"]}[mode]
                verify(errors == expected, (mode, errors))
                verify(len(samples) == count-(mode=="partial"), (mode, len(samples)))
                rc = child.wait(timeout=4)
                verify(rc == 0, (mode, rc))
                intervals = [b.received_ns-a.received_ns for a,b in zip(samples,samples[1:])]
                producer = [b.producer_ns-a.producer_ns for a,b in zip(samples,samples[1:])]
                result = dict(hz=hz, mode=mode, frames=len(samples), errors=errors,
                              exit=rc, arrival_interval=stats(intervals),
                              producer_interval=stats(producer), query=stats(queries),
                              query_count=len(queries), no_sample_queries=misses,
                              actual_hz=round((len(samples)-1)*1e9/sum(intervals),2),
                              terminal_after_last_receipt_ms=round(
                                  (finished[0]-samples[-1].received_ns)/1e6,3))
                results.append(result)
                print(json.dumps(result), flush=True)
            finally:
                if listener is not None:
                    listener.close()
                if conn is not None:
                    try:
                        conn.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    conn.close()
                if thread is not None:
                    thread.join(1)
                slot.close()
                try:
                    if owned:
                        run(["reverse", "--remove", spec])
                finally:
                    if child is not None:
                        try:
                            if child.poll() is None:
                                try:
                                    child.wait(timeout=16)
                                except subprocess.TimeoutExpired:
                                    child.kill()
                                    child.wait(timeout=5)
                            err = child.stderr.read()
                            if err:
                                print("child stderr", repr(err), flush=True)
                        finally:
                            child.stdout.close()
                            child.stderr.close()
    finally:
        run(["shell", f"rm -f {dex}; rmdir {root}"])
        verify(not run(["shell", f"if [ -e {root} ]; then echo remains; fi"]).stdout.strip(),
               "temporary directory remains")
        verify(run(["reverse", "--list"]).stdout == baseline, "reverse list changed")
        print("Owned fixture removed; reverse baseline restored", flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", required=True, type=Path)
    parser.add_argument("--serial", required=True)
    parser.add_argument("--sdk", required=True, type=Path)
    parser.add_argument("--javac", required=True, type=Path)
    args = parser.parse_args()
    directory = Path(".cache") / ("transport-lab-" + secrets.token_hex(5))
    directory.mkdir(parents=True, exist_ok=False)
    build(args, directory)
    clock = time.get_clock_info("perf_counter")
    print("Fixture", directory.resolve(), "host clock", clock, flush=True)
    results = experiment([str(args.adb), "-s", args.serial], directory)
    path = directory / "results.json"
    with path.open("x", encoding="utf-8") as f:
        json.dump({"host_clock": vars(clock), "results": results}, f, indent=2)
    print("Results", path.resolve(), "SHA256", hashlib.sha256(path.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
