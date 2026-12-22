"""Black-box unstable watch tests.

Run python3 tests/busy_watch.py ./pathquill ./build/busy_fixture -v
The second executable simulates short reads only for test marker payloads.
"""

import hashlib
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time
import unittest


CLI = Path("./pathquill").resolve()
FIXTURE = Path("./build/busy_fixture").resolve()
ROOTS = ("a", "z")
BIND = ("--root", "z=right", "--root", "a=left")
POLICY = ("--include", "**/*.txt")
BUSY = ("z", "busy.txt")
NORMAL = ("a", "common.txt")
STABLE = {
    NORMAL: b"left",
    ("a", "empty.txt"): b"",
    ("a", "wide.txt"): b"wide" * 40000,
    ("z", "common.txt"): b"right",
}
READY = b"pathquill: ready\n"


def line(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def metadata(value):
    if value is None:
        return None
    return dict(kind="file", mode="0640", size=len(value), sha256=hashlib.sha256(value).hexdigest())


def snapshot(tree):
    header = dict(schema="pathquill.snapshot.v1", roots=ROOTS, include=["**/*.txt"],
                  exclude=[], entries=len(tree))
    body = b"".join(line(dict(root=root, path=path, **metadata(value)))
                    for (root, path), value in sorted(tree.items()))
    header["sha256"] = hashlib.sha256(line(header) + body).hexdigest()
    return line(header) + body


def events(old, new, scan):
    rows = []
    for key in sorted(new):
        if new[key] != old.get(key):
            rows.append(line(dict(schema="pathquill.change.v1", scan=scan, root=key[0],
                                  path=key[1], event="modified" if key in old else "added",
                                  before=metadata(old.get(key)), after=metadata(new[key]))))
    return b"".join(rows)


def marker(name):
    return f"PQFIX:{name}\n".encode() + b"complete content\n"


def put(path, value):
    path.write_bytes(value)
    path.chmod(0o640)


class BusyWatch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-busy-fixture-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.out = self.base / "out"
        self.out.mkdir()
        self.dirs = {"a": self.base / "left", "z": self.base / "right"}
        for folder in self.dirs.values():
            folder.mkdir()
        self.files = dict(STABLE)
        for (root, path), data in self.files.items():
            put(self.dirs[root] / path, data)
        self.serial = 0

    def mark(self, name, pending=False):
        self.files[BUSY] = marker(name)
        # The pending file is under the bound root but outside the capture glob.
        # It crosses into capture with one rename after the first scan.
        place = "busy.pending" if pending else BUSY[1]
        put(self.dirs[BUSY[0]] / place, self.files[BUSY])

    def introduce_after_baseline(self, command):
        p = subprocess.Popen(command, cwd=self.base, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        try:
            received = b""
            deadline = time.monotonic() + 6
            while b"\n" not in received:
                delay = max(0, deadline - time.monotonic())
                self.assertTrue(select.select([p.stderr], [], [], delay)[0], "missing first poll")
                chunk = os.read(p.stderr.fileno(), 4096)
                self.assertTrue(chunk, "watch exited before first poll")
                received += chunk
            self.assertEqual(json.loads(received.split(b"\n", 1)[0])["scan"], 1)
            (self.dirs["z"] / "busy.pending").rename(self.dirs["z"] / BUSY[1])
            stdout, tail = p.communicate(timeout=12)
            return subprocess.CompletedProcess(command, p.returncode, stdout, received + tail)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=3)
            p.stdout.close()
            p.stderr.close()

    def watch(self, binary, *flags, retries, warm=(), status=0, origin=None, expected=b"",
              scans=None, plain=False, introduce=False, quiet=0):
        self.serial += 1
        target = self.out / f"result-{self.serial}"
        initial = set(self.out.iterdir())
        source = POLICY
        if origin is not None:
            (self.base / "baseline").write_bytes(snapshot(origin))
            source = ("--from", "baseline")
        cap = scans if scans is not None else max(1, len(retries))
        command = [binary, "watch", *BIND, *source, "--scans", str(cap),
                   "--interval-ms", "300" if introduce else "25", "--debounce-ms", str(quiet),
                   "--checkpoint", target, *flags]
        if not plain:
            command.append("--stats")
        if introduce:
            result = self.introduce_after_baseline(command)
        else:
            result = subprocess.run(command, cwd=self.base, stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=12)
        self.assertEqual(result.returncode, status, (command, result.stderr[:1000]))
        self.assertEqual(result.stdout, expected, command)
        if status in (0, 1):
            self.assertEqual(target.read_bytes(), snapshot(self.files))
            self.assertEqual(set(self.out.iterdir()), initial | {target})
        else:
            self.assertEqual(set(self.out.iterdir()), initial, "failure published a partial checkpoint")
        if origin is not None:
            self.assertEqual((self.base / "baseline").read_bytes(), snapshot(origin))

        lines = result.stderr.splitlines(keepends=True)
        if plain:
            if status in (0, 1):
                self.assertEqual(result.stderr, READY)
                return
            self.assertNotIn(READY, lines)
        else:
            self.assertGreaterEqual(len(lines), len(retries))
            for scan, expected_retries in enumerate(retries, 1):
                raw = lines[scan - 1]
                self.assertTrue(raw.endswith(b"\n"))
                row = json.loads(raw)
                tree = STABLE if introduce and scan == 1 else self.files
                count = len(tree)
                cached = count if scan in warm else 0
                self.assertEqual(row["schema"], "pathquill.scan.v1")
                self.assertEqual((row["scan"], row["retries"]), (scan, expected_retries))
                self.assertEqual((row["roots"], row["files"], row["entries"]), (2, count, count))
                self.assertEqual((row["cache_hits"], row["hashed_files"]), (cached, count - cached))
                self.assertEqual(row["bytes_hashed"], 0 if cached else sum(map(len, tree.values())))
                self.assertGreaterEqual(row["elapsed_us"], 0)
            lines = lines[len(retries):]
        # Errors may include a diagnostic, but never a fabricated poll or
        # readiness line. A signal exit need not print a message.
        self.assertNotIn(READY, lines)
        self.assertNotIn(b"pathquill.scan.v1", b"".join(lines))
        if status == 2:
            self.assertTrue(lines)
        elif status in (0, 1):
            self.assertEqual(lines, [])

    def test_normal_and_fixture_binaries_agree_on_stable_polls(self):
        for binary in (CLI, FIXTURE):
            self.watch(binary, "--unstable-retries", "0", retries=[0, 0])
            self.watch(binary, "--jobs", "3", "--unstable-retries=32", "--hash-cache",
                       retries=[0, 0, 0], warm=(2, 3))
        # The production binary treats all simulator payloads as ordinary bytes.
        for name in ("short:3", "short:4", "later:3", "interrupt:3", "io:1"):
            with self.subTest(marker=name):
                self.mark(name)
                self.watch(CLI, retries=[0, 0])

    def test_default_three_attempts_and_one_extra_startup_attempt(self):
        self.mark("short:3")
        self.watch(FIXTURE, retries=[], status=2, plain=True)
        self.watch(FIXTURE, "--unstable-retries", "0", retries=[], status=2)
        self.watch(FIXTURE, "--unstable-retries", "1", retries=[3, 0])
        self.watch(FIXTURE, "--jobs", "4", "--unstable-retries", "1", "--hash-cache",
                   retries=[3, 0], warm=(2,))
        self.watch(FIXTURE, "--unstable-retries", "1", retries=[3], plain=True)

    def test_four_short_reads_and_no_partial_resumed_batch(self):
        self.mark("short:4")
        origin = {**self.files, BUSY: b"old", NORMAL: b"old other root"}
        # The first label is already different when the second root fails.
        self.watch(FIXTURE, "--jobs", "3", "--unstable-retries", "1", "--check",
                   retries=[], status=2, origin=origin)
        batch = events(origin, self.files, 1)
        for binary, counts in ((CLI, [0, 0]), (FIXTURE, [4, 0])):
            self.watch(binary, "--jobs", "3", "--unstable-retries=2", "--check", origin=origin,
                       retries=counts, expected=batch, status=1)
        self.watch(FIXTURE, "--unstable-retries", "32", "--until-change", scans=5,
                   origin=origin, retries=[4], expected=batch)

    def test_later_recovery_counts_one_poll_and_restarts_idle(self):
        self.mark("later:3")
        self.watch(FIXTURE, retries=[0], status=2, scans=3)
        for options in ((), ("--jobs", "3", "--hash-cache", "--rehash-every", "1")):
            self.watch(FIXTURE, "--unstable-retries", "1", "--idle-ms", "1", *options,
                       scans=5, retries=[0, 3, 0])
        # With a warm cache there is no second content read to fault.
        self.watch(FIXTURE, "--hash-cache", "--unstable-retries", "1",
                   retries=[0, 0, 0], warm=(2, 3))

    def test_recovery_restarts_quiet_time_but_preserves_max_delay(self):
        self.mark("later:3")
        origin = {**self.files, BUSY: b"prior contents"}
        # Poll 1 starts a burst. Poll 2 recovers after three failed reads and
        # must not count that gap as quiet. Only the original maximum deadline
        # can publish at poll 2; otherwise wait until the next stable poll.
        for flags, scan in (((), 3), (("--max-delay-ms", "1"), 2)):
            with self.subTest(flags=flags):
                self.watch(FIXTURE, "--unstable-retries", "1", "--check", "--jobs", "2",
                           *flags, origin=origin, quiet=1, retries=[0, 3, 0],
                           expected=events(origin, self.files, scan), status=1)

    def test_extended_recovery_rehashes_unchanged_siblings_then_rewarms(self):
        self.mark("short:3", pending=True)
        self.watch(FIXTURE, "--unstable-retries", "1", "--jobs", "3",
                   "--hash-cache", "--rehash-every", "60", "--check",
                   introduce=True, retries=[0, 3, 0], warm=(3,),
                   expected=events(STABLE, self.files, 2), status=1)

    def test_nonretryable_io_and_interrupt_never_publish(self):
        self.mark("io:1")
        self.watch(FIXTURE, "--unstable-retries", "32", "--jobs", "3", retries=[], status=2)
        self.mark("interrupt:3")
        for options in ((), ("--jobs", "3", "--hash-cache", "--rehash-every", "1")):
            self.watch(FIXTURE, "--unstable-retries", "2", *options,
                       retries=[0], status=130, scans=3)

    def test_watch_delta_requires_a_successful_final_recovery(self):
        origin = {**STABLE, BUSY: b"original"}
        (self.base / "baseline").write_bytes(snapshot(origin))
        target = self.out / "step"
        flags = ("watch", *BIND, "--from", "baseline", "--delta-output", target,
                 "--scans", "2", "--interval-ms", "5", "--debounce-ms", "0",
                 "--unstable-retries", "1", "--jobs", "2", "--check")
        for tag, code in (("interrupt:3", 130), ("short:4", 2), ("later:3", 1)):
            with self.subTest(tag=tag):
                self.mark(tag)
                p = subprocess.run([FIXTURE, *flags], cwd=self.base, stdin=subprocess.DEVNULL,
                                   capture_output=True, timeout=12)
                self.assertEqual(p.returncode, code, p.stderr)
                self.assertEqual(p.stdout, b"" if code == 2 else events(origin, self.files, 1))
                self.assertEqual((self.base / "baseline").read_bytes(), snapshot(origin))
                if code != 1:
                    self.assertEqual(list(self.out.iterdir()), [])
                    continue
                replay = subprocess.run([CLI, "replay", "baseline", target], cwd=self.base,
                                        stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
                self.assertEqual((replay.returncode, replay.stdout), (0, snapshot(self.files)))

    def test_scan_budget_restarts_after_every_failed_attempt(self):
        self.mark("short:3")
        limits = ("--limit-entries", str(len(self.files)), "--limit-bytes",
                  str(sum(map(len, self.files.values()))), "--limit-file-bytes",
                  str(max(map(len, self.files.values()))))
        self.watch(FIXTURE, "--jobs", "3", "--hash-cache", "--unstable-retries", "1",
                   *limits, retries=[3, 0], warm=(2,))

    def test_limit_precedes_opening_data_with_a_simulated_io_error(self):
        self.mark("io:1")
        args = [FIXTURE, "watch", *BIND, "--include", "busy.txt", "--scans", "1",
                "--limit-file-bytes", "1", "--stats", "--unstable-retries", "32"]
        result = subprocess.run(args, cwd=self.base, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=8)
        self.assertEqual((result.returncode, result.stdout), (2, b""))
        self.assertIn(b"--limit-file-bytes", result.stderr)
        self.assertNotIn(b"pathquill.scan.v1", result.stderr)

    def test_flag_bounds_duplicates_and_scope(self):
        (self.base / "baseline").write_bytes(snapshot(self.files))
        watch = ("watch", *BIND, "--stats", "--scans", "1")
        invalid = [(*watch, "--unstable-retries", value) for value in
                   ("-1", "33", "1.5", "none", "", "18446744073709551616")]
        invalid.extend([
            (*watch, "--unstable-retries"),
            (*watch, "--unstable-retries=0", "--unstable-retries", "1"),
            ("snapshot", *BIND, "--unstable-retries", "0", "--stats"),
            ("check", "baseline", *BIND, "--unstable-retries", "1", "--stats"),
        ])
        for args in invalid:
            with self.subTest(args=args):
                p = subprocess.run([CLI, *args], cwd=self.base, stdin=subprocess.DEVNULL,
                                   capture_output=True, timeout=8)
                self.assertEqual((p.returncode, p.stdout), (2, b""), p)
                self.assertTrue(p.stderr)
                self.assertNotIn(READY, p.stderr.splitlines(keepends=True))
                self.assertNotIn(b"pathquill.scan.v1", p.stderr)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit(f"usage: {sys.argv[0]} ./pathquill ./build/busy_fixture [-v]")
    CLI, FIXTURE = (Path(name).resolve(strict=True) for name in sys.argv[1:3])
    del sys.argv[1:3]
    unittest.main()
