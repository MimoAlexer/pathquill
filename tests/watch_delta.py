"""Single-poll watch --delta-output acceptance. Run python3 tests/watch_delta.py ./pathquill -v."""

import hashlib
import json
import os
from pathlib import Path
import select
import stat
import subprocess
import sys
import tempfile
import time
import unittest


CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve()
BIND = ("--root", "Z=z", "--root", "A=a")
SELECT = ("--label", "A", "--only", "focus/**", "--event", "added", "--event", "modified",
          "--ignore-mode")
ADD = ("A", b"focus/added.txt")
EDIT = ("A", b"focus/selected.txt")
MODE = ("A", b"focus/mode.txt")
DROP = ("A", b"else/\xff.txt")
TYPE = ("A", b"else/link.txt")
OTHER = ("Z", b"focus/selected.txt")
STABLE = ("Z", b"stable.txt")
# Octal mode and payload. None is a symlink to raw target bytes.
OLD = {DROP: (0o640, b"gone"), EDIT: (0o600, b"old"), MODE: (0o640, b"same"),
       TYPE: (0o640, b"regular"), OTHER: (0o640, b"before"), STABLE: (0o640, b"still")}
NOW = {ADD: (0o640, b"extra"), EDIT: (0o750, b"new"), MODE: (0o700, b"same"),
       TYPE: (None, b"target-\xfe"), OTHER: (0o640, b"after"), STABLE: OLD[STABLE]}


def line(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def location(key):
    root, name = key
    try:
        return dict(root=root, path=name.decode())
    except UnicodeDecodeError:
        return dict(root=root, path=None, path_hex=name.hex())


def fields(item):
    if item is None:
        return None
    mode, value = item
    if mode is None:
        return dict(kind="symlink", mode="0777", target=None, target_hex=value.hex())
    return dict(kind="file", mode=f"{mode:04o}", size=len(value), sha256=hashlib.sha256(value).hexdigest())


def sealed(header, records):
    body = b"".join(map(line, records))
    digest = hashlib.sha256(line(header) + body).hexdigest()
    return line(dict(header, sha256=digest)) + body, digest


def snapshot(tree):
    rows = [dict(**location(key), **fields(tree[key])) for key in sorted(tree)]
    return sealed(dict(schema="pathquill.snapshot.v1", roots=["A", "Z"], include=["**/*.txt"],
                       exclude=["**/omitted"], entries=len(rows)), rows)


def delta(old):
    edits = []
    for key in sorted(old.keys() | NOW.keys()):
        if old.get(key) == NOW.get(key):
            continue
        row = dict(**location(key), op="put" if key in NOW else "drop")
        if key in NOW:
            row.update(fields(NOW[key]))
        edits.append(row)
    return sealed(dict(schema="pathquill.delta.v1", base=snapshot(old)[1],
                       target=snapshot(NOW)[1], changes=len(edits)), edits)[0]


def report(key, event):
    return line(dict(schema="pathquill.change.v1", scan=1, **location(key), event=event,
                     before=fields(OLD.get(key)), after=fields(NOW.get(key))))


BATCH = report(ADD, "added") + report(EDIT, "modified")


class WatchDelta(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-watch-delta-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.out = self.base / "saved"
        self.out.mkdir()
        for (label, raw), (mode, data) in NOW.items():
            path = self.base / label.lower() / os.fsdecode(raw)
            path.parent.mkdir(parents=True, exist_ok=True)
            if mode is None:
                os.symlink(data, os.fsencode(path))
            else:
                path.write_bytes(data)
                path.chmod(mode)
        (self.base / "z/omitted").mkdir()
        (self.base / "z/omitted/secret.txt").write_bytes(b"excluded at capture")
        (self.base / "a/other.bin").write_bytes(b"not selected at capture")
        (self.base / "base").write_bytes(snapshot(OLD)[0])
        (self.base / "current").write_bytes(snapshot(NOW)[0])

    def command(self, *args, quiet=0):
        return [CLI, "watch", *BIND, "--scans", "1", "--debounce-ms", str(quiet), "--stats", *args]

    def check_save(self, name, origin, *flags, status=0, expected=b"", quiet=0):
        target = self.out / name
        args = self.command("--from", origin, "--delta-output", target, *flags, quiet=quiet)
        p = subprocess.run(args, cwd=self.base, stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=10, umask=0)
        self.assertEqual((p.returncode, p.stdout), (status, expected), p.stderr)
        stats = json.loads(p.stderr)
        self.assertEqual((stats["schema"], stats["scan"], stats["roots"], stats["entries"]),
                         ("pathquill.scan.v1", 1, 2, len(NOW)))
        self.assertTrue(stat.S_ISREG(target.lstat().st_mode))
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        old = OLD if origin == "base" else NOW
        self.assertEqual((self.base / origin).read_bytes(), snapshot(old)[0])
        self.assertEqual(target.read_bytes(), delta(old))
        # Also exercise the consumer, independent of the byte-level oracle.
        replay = subprocess.run([CLI, "replay", origin, target], cwd=self.base,
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        self.assertEqual((replay.returncode, replay.stdout), (0, snapshot(NOW)[0]), replay.stderr)

    def test_complete_delta_regardless_of_visible_changes(self):
        self.check_save("selected Δ", "base", *SELECT, "--check", "--until-change",
                        status=1, expected=BATCH)
        self.check_save("suppressed", "base", "--only", "focus/mode.txt", "--ignore-mode", "--check")
        self.check_save("ordinary", "base", "--event", "replaced", expected=report(TYPE, "replaced"))

    def test_unchanged_saves_exactly_one_header_even_with_quiet_period(self):
        self.check_save("identity", "current", "--check", "--until-change", quiet=60000)
        self.assertEqual((self.out / "identity").read_bytes().count(b"\n"), 1)

    def test_pending_hidden_edits_prevent_publication(self):
        args = self.command("--from", "base", "--only", "stable.txt", "--until-change",
                            "--check", "--delta-output", "saved/unsafe", quiet=60000)
        p = subprocess.run(args, cwd=self.base, stdin=subprocess.DEVNULL, capture_output=True, timeout=8)
        self.assertEqual((p.returncode, p.stdout), (2, b""), p)
        first, diagnostic = p.stderr.split(b"\n", 1)
        self.assertEqual(json.loads(first)["scan"], 1)
        self.assertTrue(diagnostic.strip())
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual((self.base / "base").read_bytes(), snapshot(OLD)[0])

    def test_report_barrier_prevents_late_baseline_or_live_rereads(self):
        # Hold the first poll's tiny report behind a full pipe. Once the scan
        # metric arrives, replace the baseline name and edit a hidden live file.
        # The saved endpoints must be the two inventories already in memory.
        target = self.out / "pinned"
        cmd = self.command("--from", "base", "--delta-output", target, "--until-change",
                           "--check", *SELECT)
        rd, wr = os.pipe()
        with os.fdopen(rd, "rb", buffering=0) as reader, os.fdopen(wr, "wb", buffering=0) as writer:
            os.set_blocking(wr, False)
            pad = 0
            try:
                while True:
                    pad += os.write(wr, b"." * 4096)
            except BlockingIOError:
                os.set_blocking(wr, True)
            self.assertGreaterEqual(pad, 4096)
            p = subprocess.Popen(cmd, cwd=self.base, stdin=subprocess.DEVNULL,
                                 stdout=writer, stderr=subprocess.PIPE, bufsize=0)
            writer.close()
            try:
                deadline = time.monotonic() + 6
                message = b""
                while b"\n" not in message:
                    wait = max(0, deadline - time.monotonic())
                    self.assertTrue(select.select([p.stderr], [], [], wait)[0], "no scan metric")
                    chunk = os.read(p.stderr.fileno(), 4096)
                    self.assertTrue(chunk)
                    message += chunk
                self.assertEqual(json.loads(message)["scan"], 1)
                self.assertIsNone(p.poll())
                self.assertFalse(target.exists())
                (self.base / "base").rename(self.base / "original")
                (self.base / "current").rename(self.base / "base")
                (self.base / "z/focus/selected.txt").write_bytes(b"too late")
                while pad:
                    data = reader.read(min(pad, 16384))
                    self.assertTrue(data)
                    self.assertEqual(data, b"." * len(data))
                    pad -= len(data)
                _, rest = p.communicate(timeout=8)
                self.assertEqual((p.returncode, rest), (1, b""))
                self.assertEqual(reader.read(), BATCH)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=3)
                p.stderr.close()
        self.assertEqual(target.read_bytes(), delta(OLD))
        self.assertEqual((self.base / "original").read_bytes(), snapshot(OLD)[0])
        self.assertEqual((self.base / "base").read_bytes(), snapshot(NOW)[0])

    def test_reject_bad_donor_flags_and_unsafe_output_before_reporting(self):
        (self.base / "bad").write_bytes(snapshot(OLD)[0][:-1])
        (self.base / "base-link").symlink_to("base")
        (self.out / "existing").write_bytes(b"keep")
        (self.out / "pointer").symlink_to("existing")
        (self.out / "dangling").symlink_to("must-not-exist")
        (self.base / "out-link").symlink_to("saved")
        save = ("--delta-output", "saved/new")
        start = ("--from", "base")
        invalid = [
            save, ("--from", "bad", *save), ("--from", "base-link", *save),
            (*start, "--delta-output"), (*start, "--delta-output="),
            (*start, *save, "--checkpoint", "saved/other"),
            (*start, "--checkpoint", "saved/other", *save), (*start, *save, *save),
            (*start, "--include", "**", *save), (*start, "--label", "missing", *save),
        ]
        for path in ("base", "saved/existing", "saved/dangling", "saved/pointer",
                     "out-link/new", "a/unselected.bin", "z/omitted/new"):
            invalid.append((*start, "--label", "A", "--delta-output", path))
        initial = set(self.out.iterdir())
        for args in invalid:
            with self.subTest(args=args):
                p = subprocess.run(self.command(*args), cwd=self.base, stdin=subprocess.DEVNULL,
                                   capture_output=True, timeout=8)
                self.assertEqual((p.returncode, p.stdout), (2, b""), p)
                self.assertTrue(p.stderr)
                self.assertNotIn(b"pathquill.scan.v1", p.stderr)
                self.assertEqual(set(self.out.iterdir()), initial)
                self.assertFalse((self.base / "a/unselected.bin").exists())
                self.assertFalse((self.base / "z/omitted/new").exists())
                self.assertTrue((self.out / "pointer").is_symlink())
                self.assertTrue((self.out / "dangling").is_symlink())
                self.assertEqual((self.out / "existing").read_bytes(), b"keep")
                self.assertEqual((self.base / "base").read_bytes(), snapshot(OLD)[0])


if __name__ == "__main__":
    unittest.main()
