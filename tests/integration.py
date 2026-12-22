"""Test live streams, raw manifests and error paths through the public executable."""

import hashlib
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest

CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 else "./pathquill").resolve()


def encode(record):
    return json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def seal(header, rows):
    fields = dict(header)
    del fields["sha256"]
    fields["entries"] = len(rows)
    body = b"".join(map(encode, rows))
    fields["sha256"] = hashlib.sha256(encode(fields) + body).hexdigest()
    return encode(fields) + body


class Integration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-live-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.tree = self.base / "tree"
        self.tree.mkdir()
        self.source = ["--root", "lab=" + str(self.tree)]

    def cli(self, *args, status=0):
        result = subprocess.run([CLI, *args], capture_output=True, timeout=8, cwd=self.base)
        self.assertEqual(result.returncode, status, (args, result.stdout[:200], result.stderr))
        if status == 2:
            self.assertEqual(result.stdout, b"")
            self.assertTrue(result.stderr)
        return result.stdout

    def watch(self, *args):
        p = subprocess.Popen([CLI, "watch", *self.source, "--interval-ms", "25", *args],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, cwd=self.base, bufsize=0)
        def finish():
            if p.poll() is None:
                p.terminate()
                p.wait(timeout=3)
            p.stdout.close()
            p.stderr.close()
        self.addCleanup(finish)
        self.assertTrue(select.select([p.stderr], [], [], 4)[0], "no ready message")
        self.assertIn(b"ready", p.stderr.readline())
        return p

    def test_graceful_signal_checkpoint_and_resume(self):
        target = self.tree / "article"
        target.write_bytes(b"baseline")
        baseline = self.base / "shutdown"
        p = self.watch("--debounce-ms", "0", "--checkpoint", baseline)
        self.assertFalse(baseline.exists())
        target.write_bytes(b"published")
        self.assertTrue(select.select([p.stdout], [], [], 4)[0], "no change")
        event = json.loads(p.stdout.readline())
        self.assertEqual(event["path"], "article")
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.communicate(timeout=3), (b"", b""))
        self.assertEqual(p.returncode, 0)
        self.assertEqual(baseline.read_bytes(), self.cli("snapshot", *self.source))
        self.assertEqual(self.cli("watch", *self.source, "--from", baseline,
                                  "--scans", "1", "--debounce-ms", "0"), b"")

    def test_checkpoint_parent_remains_pinned(self):
        folder = self.base / "reports"
        folder.mkdir()
        target = folder / "saved"
        p = self.watch("--checkpoint", target)
        folder.rename(self.base / "previous")
        folder.mkdir()
        p.send_signal(signal.SIGINT)
        stdout, stderr = p.communicate(timeout=4)
        self.assertEqual((p.returncode, stdout), (2, b""))
        self.assertTrue(stderr)
        self.assertEqual(list(folder.iterdir()), [])
        self.assertEqual(list((self.base / "previous").iterdir()), [])

    def test_late_checkpoint_collision_never_overwrites(self):
        target = self.base / "claimed"
        p = self.watch("--checkpoint", target)
        target.write_bytes(b"someone else won")
        p.send_signal(signal.SIGTERM)
        stdout, stderr = p.communicate(timeout=4)
        self.assertEqual((p.returncode, stdout), (2, b""))
        self.assertTrue(stderr)
        self.assertEqual(target.read_bytes(), b"someone else won")

    def test_failed_stream_cannot_advance_checkpoint(self):
        original = self.base / "baseline"
        original.write_bytes(self.cli("snapshot", *self.source))
        old = original.read_bytes()
        (self.tree / "changed").write_bytes(b"edit")
        destination = self.base / "last"
        reader, writer = os.pipe()
        os.close(reader)
        with os.fdopen(writer, "wb") as stream:
            p = subprocess.run([CLI, "watch", *self.source, "--from", original,
                                "--debounce-ms", "0", "--scans", "1", "--checkpoint", destination],
                               stdout=stream, stderr=subprocess.PIPE, timeout=4)
        self.assertEqual(p.returncode, 2, p)
        self.assertTrue(p.stderr)
        self.assertFalse(destination.exists())
        self.assertEqual(original.read_bytes(), old)

    def test_periodic_full_reads_bound_cache_lifetime(self):
        (self.tree / "one").write_bytes(b"abc")
        (self.tree / "two").write_bytes(b"xy")
        cmd = [CLI, "watch", *self.source, "--stats", "--hash-cache", "--interval-ms", "2",
               "--rehash-every", "2", "--scans", "5"]
        p = subprocess.run(cmd, capture_output=True, timeout=5, check=True)
        self.assertFalse(p.stdout)
        metrics = list(map(json.loads, p.stderr.splitlines()))
        self.assertEqual([x["cache_hits"] for x in metrics], [0, 2, 0, 2, 0])
        self.assertEqual([x["bytes_hashed"] for x in metrics], [5, 0, 5, 0, 5])
        self.cli("watch", *self.source, "--scans", "1", "--rehash-every", "3", status=2)
        self.cli("watch", *self.source, "--scans", "1", "--hash-cache", "--rehash-every", "0", status=2)

    def test_rapid_edits_only_publish_final_value(self):
        target = self.tree / "article"
        target.write_bytes(b"alpha")
        p = self.watch("--debounce-ms", "180")
        for text in (b"bravo", b"delta", b"final"):
            target.write_bytes(text)
            time.sleep(0.045)
        self.assertTrue(select.select([p.stdout], [], [], 4)[0], "watch did not flush")
        row = json.loads(p.stdout.readline())
        self.assertEqual(row["event"], "modified")
        self.assertEqual(row["path"], "article")
        self.assertGreater(row["scan"], 2)
        self.assertEqual(row["before"]["sha256"], hashlib.sha256(b"alpha").hexdigest())
        self.assertEqual(row["after"]["sha256"], hashlib.sha256(b"final").hexdigest())
        p.send_signal(signal.SIGINT)
        self.assertEqual(p.communicate(timeout=3), (b"", b""))
        self.assertEqual(p.returncode, 0)

    def test_short_burst_and_unsettled_change_stay_quiet(self):
        target = self.tree / "article"
        target.write_bytes(b"one")
        p = self.watch("--debounce-ms", "300", "--scans", "17")
        target.write_bytes(b"two")
        time.sleep(0.070)
        target.write_bytes(b"one")
        self.assertEqual(p.communicate(timeout=4), (b"", b""))
        self.assertEqual(p.returncode, 0)
        p = self.watch("--debounce-ms", "10000", "--scans", "3")
        target.write_bytes(b"unused")
        self.assertEqual(p.communicate(timeout=4), (b"", b""))
        self.assertEqual(p.returncode, 0)

    def test_replaced_root_stops_without_phantom_deletions(self):
        (self.tree / "file").write_bytes(b"old")
        p = self.watch("--debounce-ms", "0")
        self.tree.rename(self.base / "previous")
        self.tree.mkdir()
        (self.tree / "file").write_bytes(b"new")
        out, err = p.communicate(timeout=4)
        self.assertEqual((p.returncode, out), (2, b""))
        self.assertTrue(err)

    def test_swapped_root_link_stops_before_read(self):
        (self.tree / "file").write_bytes(b"old")
        neighbor = self.base / "neighbor"
        neighbor.mkdir()
        (neighbor / "out-of-scope").write_bytes(b"private")
        p = self.watch("--debounce-ms", "0")
        self.tree.rename(self.base / "previous")
        self.tree.symlink_to("neighbor")
        out, err = p.communicate(timeout=4)
        self.assertEqual((p.returncode, out), (2, b""))
        self.assertNotIn(b"out-of-scope", err)

    def test_recovery_budget_never_allows_a_root_to_change_identity(self):
        for action in ("missing", "directory", "symlink"):
            with self.subTest(action=action):
                root = self.base / action
                root.mkdir()
                (root / "captured").write_bytes(b"before")
                saved = self.base / ("saved-" + action)
                changed = self.base / ("staged-" + action)
                changed.mkdir()
                (changed / "foreign").write_bytes(b"outside")
                p = self.watch("--root", f"second={root}", "--unstable-retries", "32",
                               "--scans", "20", "--checkpoint", saved, "--debounce-ms", "0")
                root.rename(self.base / ("earlier-" + action))
                if action == "directory":
                    changed.rename(root)
                elif action == "symlink":
                    root.symlink_to(changed, target_is_directory=True)
                # Exhausting the configured backoff would take over 20 s.
                # A root problem has to end the operation without that wait.
                out, err = p.communicate(timeout=4)
                self.assertEqual((p.returncode, out), (2, b""))
                self.assertTrue(err)
                self.assertNotIn(b"foreign", err)
                self.assertFalse(saved.exists())

    def test_checksum_and_schema_validation_independent_of_hash(self):
        (self.tree / "a").mkdir()
        (self.tree / "a/b").write_bytes(b"hello")
        raw = self.cli("snapshot", *self.source)
        header, parent, child = map(json.loads, raw.splitlines())
        self.assertEqual(seal(header, [parent, child]), raw)
        valid = self.base / "ok"
        valid.write_bytes(raw)
        bad = self.base / "bad"
        for records in [
            [child], [parent, parent], [child, parent],
            [dict(parent, kind="fifo"), child],
            [dict(parent, kind="device")],
            [dict(parent, root="unknown")],
            [dict(parent, path="..")], [dict(parent, path="/a")],
            [dict(parent, path="a/./b")], [dict(parent, mode="9999")],
            [dict(parent, extra=True)], [parent, dict(child, size=-1)],
            [parent, dict(child, sha256="x" * 64)],
        ]:
            with self.subTest(records=records):
                bad.write_bytes(seal(header, records))
                self.cli("verify", bad, status=2)
                self.cli("diff", valid, bad, status=2)
        for data in [raw[:-1], raw + b"\n", raw.replace(b'"dir"', b'"???\xff"'),
                     raw.replace(b'"entries":2', b'"entries":02'),
                     raw.replace(b'"path":"a"', b'"path":"\\u0061"'),
                     raw.replace(b'"kind":"dir"', b'"kind":"dir","kind":"dir"')]:
            bad.write_bytes(data)
            self.cli("verify", bad, status=2)
        # Special-file metadata can be checked without creating any devices or sockets.
        for kind in ("fifo", "char", "block", "socket"):
            metadata = self.base / "special"
            metadata.write_bytes(seal(header, [dict(parent, kind=kind)]))
            self.cli("verify", metadata)
        os.mkfifo(self.base / "fifo")
        (self.base / "link").symlink_to("ok")
        for path in ("fifo", "link", self.tree):
            self.cli("verify", path, status=2)

    def test_touch_is_quiet_and_same_length_rewrite_is_detected(self):
        file = self.tree / "file"
        data = b"abcdef" * 100000
        file.write_bytes(data)
        os.link(file, self.tree / "hardlink")
        base = self.base / "base"
        base.write_bytes(self.cli("snapshot", *self.source))
        stamp = 1600000000000000000
        os.utime(file, ns=(stamp, stamp))
        self.assertEqual(self.cli("check", base, *self.source), b"")
        file.write_bytes(data[::-1])
        os.utime(file, ns=(stamp, stamp))
        changes = list(map(json.loads, self.cli("check", base, *self.source, status=1).splitlines()))
        self.assertEqual([row["path"] for row in changes], ["file", "hardlink"])
        for row in changes:
            self.assertEqual(row["after"]["sha256"], hashlib.sha256(data[::-1]).hexdigest())
        self.cli("check", base, "--root", f"other={self.tree}", status=2)
        self.cli("check", base, *self.source, "--include", "*", status=2)

    def test_summary_limit_and_negative_delta(self):
        (self.tree / "a").write_bytes(b"123")
        old = self.base / "old"
        new = self.base / "new"
        old.write_bytes(self.cli("snapshot", *self.source))
        header, one = map(json.loads, old.read_bytes().splitlines())
        new.write_bytes(seal(header, []))
        result = json.loads(self.cli("diff", "--summary", old, new))
        self.assertEqual(result["bytes_delta"], -3)
        high = 2**63 - 1
        entries = [dict(one, path=letter, size=high) for letter in "abc"]
        old.write_bytes(seal(header, entries[:2]))
        result = json.loads(self.cli("diff", "--summary", old, new))
        self.assertEqual(result["bytes_delta"], -(2**64 - 2))
        old.write_bytes(seal(header, entries))
        self.cli("diff", "--summary", old, new, status=2)

    def test_move_raw_bytes(self):
        original = self.tree / os.fsdecode(b"\xff-old")
        original.write_bytes(b"payload")
        old = self.base / "old"
        old.write_bytes(self.cli("snapshot", *self.source))
        original.rename(self.tree / os.fsdecode(b"\xfe-new"))
        change = json.loads(self.cli("check", old, "--moves", *self.source, status=1))
        self.assertEqual(change["event"], "moved")
        self.assertIsNone(change["from_path"])
        self.assertEqual(bytes.fromhex(change["from_path_hex"]), b"\xff-old")
        self.assertIsNone(change["path"])
        self.assertEqual(bytes.fromhex(change["path_hex"]), b"\xfe-new")

    def test_includes_skip_only_irrelevant_subtrees(self):
        kept = self.tree / "selected"
        kept.mkdir()
        (kept / "doc.txt").write_text("required")
        junk = self.tree / "other"
        junk.mkdir()
        # This branch would exceed the depth cap if the scanner descended.
        deep = junk
        for _ in range(513):
            deep = deep / "x"
            deep.mkdir()
        self.cli("snapshot", *self.source, status=2)
        patterns = ["--include", "other", "--include", "s*ed/*.txt"]
        raw = self.cli("snapshot", *self.source, *patterns)
        rows = [json.loads(line) for line in raw.splitlines()[1:]]
        self.assertEqual([row["path"] for row in rows], ["other", "selected/doc.txt"])
        # Placement checks still cover paths bypassed by the scan.
        self.cli("snapshot", *self.source, *patterns, "--output", junk / "x" / "data", status=2)
        self.assertFalse((junk / "x" / "data").exists())
        old = self.base / "shallow"
        old.write_bytes(raw)
        self.assertEqual(self.cli("check", old, *self.source), b"")
        self.cli("snapshot", *self.source, "--include", "**/*.txt", status=2)

    def test_unusual_names(self):
        names = [b"\x01", b"\xf4\x8f\xbf\xbf", b"\xc0\x80", b"\xed\xa0\x80",
                 b"\xe0\x80\x80", b"\xf4\x90\x80\x80", b"\xf5", b"\xe2\x82"]
        for name in names:
            (self.tree / os.fsdecode(name)).write_bytes(b"x")
        blob = self.cli("snapshot", *self.source)
        baseline = self.base / "odd"
        baseline.write_bytes(blob)
        self.cli("verify", baseline)
        rows = list(map(json.loads, blob.split(b"\n")[1:-1]))
        actual = [r["path"].encode() if r["path"] is not None else bytes.fromhex(r["path_hex"])
                  for r in rows]
        self.assertEqual(actual, sorted(names))


if __name__ == "__main__":
    unittest.main(verbosity=2)
