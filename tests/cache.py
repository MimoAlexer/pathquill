"""Black-box live scan accounting and opt-in digest-cache checks."""

import hashlib
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest


CLI = Path("./pathquill").resolve()
FIELDS = ("scan", "roots", "entries", "files", "hashed_files", "bytes_hashed",
          "cache_hits", "directories", "pruned_dirs", "excluded", "retries", "elapsed_us")


def identity(path):
    st = path.stat()
    return (st.st_dev, st.st_ino, st.st_size, st.st_mode, st.st_mtime_ns, st.st_ctime_ns)


class ScanCache(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pathquill-cache-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.tree = self.base / "tree"
        self.tree.mkdir()
        self.source = ("--root", "A=tree")

    def cli(self, *args, status=0):
        result = subprocess.run([CLI, *args], cwd=self.base, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=8)
        self.assertEqual(result.returncode, status, (args, result.stderr))
        return result

    def records(self, raw):
        if raw:
            self.assertTrue(raw.endswith(b"\n"), raw)
        return [json.loads(line.decode("utf-8")) for line in raw.split(b"\n")[:-1]]

    def stats(self, raw, count):
        rows = self.records(raw)
        self.assertEqual(len(rows), count, raw)
        for scan, row in enumerate(rows, 1):
            self.assertEqual(row["schema"], "pathquill.scan.v1")
            self.assertEqual(row["scan"], scan)
            for field in FIELDS:
                self.assertIs(type(row[field]), int, (field, row))
                self.assertGreaterEqual(row[field], 0, (field, row))
            self.assertEqual(row["hashed_files"] + row["cache_hits"], row["files"])
            self.assertGreaterEqual(row["entries"], row["files"])
            self.assertGreaterEqual(row["directories"], row["roots"])
            self.assertEqual(row["retries"], 0, row)
        return rows

    def test_filtered_counts_and_stdout_are_independent(self):
        # The two src directories are traversed but not selected. Two other
        # directories are pruned by the include prefix. Exclusions are separate.
        other = self.base / "other"
        for folder in [self.tree / "src/sub", self.tree / "tmp",
                       self.tree / "vendor", other / "src"]:
            folder.mkdir(parents=True)
        for name in ("src/sub/item.txt", "tmp/item.txt", "vendor/item.txt",
                     "src/drop.txt", "src/skip.bin"):
            (self.tree / name).write_bytes(b"ignored")
        (self.tree / "src/zero.txt").write_bytes(b"")
        (self.tree / "src/item.txt").write_bytes(b"12345")
        (self.tree / "src/link.txt").symlink_to("item.txt")
        (other / "src/item.txt").write_bytes(b"abc")
        roots = (*self.source, "--root", "B=other")
        filters = ("--include", "src/*.txt", "--exclude", "vendor",
                   "--exclude", "src/drop.txt")
        args = ("snapshot", *roots, *filters)
        baseline = self.cli(*args).stdout
        counted = self.cli(*args, "--stats")
        self.assertEqual(counted.stdout, baseline)
        output = self.cli(*args, "--output", "saved", "--stats")
        self.assertEqual(output.stdout, b"")
        self.assertEqual((self.base / "saved").read_bytes(), baseline)
        (other / "src/item.txt").write_bytes(b"xyz")
        check = ("check", "saved", *roots)
        live = self.cli(*check, "--stats", status=1)
        self.assertEqual(live.stdout, self.cli(*check, status=1).stdout)
        self.assertEqual(json.loads(live.stdout)["root"], "B")
        expected = dict(roots=2, entries=4, files=3, hashed_files=3, bytes_hashed=8,
                        cache_hits=0, directories=4, pruned_dirs=2, excluded=2)
        for result in (counted, output, live):
            row, = self.stats(result.stderr, 1)
            self.assertEqual({k: row[k] for k in expected}, expected)
        # Both roots use src/item.txt. A cache keyed only by the relative
        # path would lose one of the two digests between scans.
        watched = self.cli("watch", *roots, *filters, "--stats", "--hash-cache",
                           "--interval-ms", "5", "--scans", "2")
        self.assertEqual(watched.stdout, b"")
        cold, warm = self.stats(watched.stderr, 2)
        self.assertEqual({k: cold[k] for k in expected}, expected)
        cached = dict(expected, hashed_files=0, bytes_hashed=0, cache_hits=3)
        self.assertEqual({k: warm[k] for k in cached}, cached)

    def test_uncached_polls_and_hard_link_accounting(self):
        # Distinct paths through the same inode still count as independent reads.
        (self.tree / "a").write_bytes(b"four")
        os.link(self.tree / "a", self.tree / "b")
        (self.tree / "alias").symlink_to("a")
        (self.tree / "empty").mkdir()
        args = ("watch", *self.source, "--interval-ms", "5", "--scans", "4")
        plain = self.cli(*args, "--hash-cache")
        self.assertEqual(plain.stderr.splitlines(), [b"pathquill: ready"])
        self.assertEqual(plain.stdout, b"")
        for cached in (False, True):
            flags = ("--hash-cache",) if cached else ()
            result = self.cli(*args, "--stats", *flags)
            self.assertEqual(result.stdout, plain.stdout)
            for row in self.stats(result.stderr, 4):
                warm = cached and row["scan"] > 1
                self.assertEqual((row["entries"], row["files"], row["directories"]), (4, 2, 2))
                self.assertEqual((row["hashed_files"], row["cache_hits"], row["bytes_hashed"]),
                                 (0, 2, 0) if warm else (2, 0, 8))

    def test_resume_is_cold_and_cache_does_not_replace_debounce_state(self):
        file = self.tree / "note"
        file.write_bytes(b"old")
        self.cli("snapshot", *self.source, "--output", "old")
        file.write_bytes(b"new")
        current = self.cli("snapshot", *self.source).stdout
        args = ("watch", *self.source, "--stats", "--hash-cache", "--scans", "3",
                "--interval-ms", "45", "--debounce-ms", "20")
        changed = self.cli(*args, "--from", "old", "--checkpoint", "settled")
        event, = self.records(changed.stdout)
        self.assertEqual((event["scan"], event["event"]), (2, "modified"))
        self.assertEqual(event["after"]["sha256"], hashlib.sha256(b"new").hexdigest())
        self.assertEqual((self.base / "settled").read_bytes(), current)
        restart = self.cli(*args, "--from", "settled")
        self.assertEqual(restart.stdout, b"")
        for result in (changed, restart):
            rows = self.stats(result.stderr, 3)
            self.assertEqual([(r["hashed_files"], r["cache_hits"], r["bytes_hashed"])
                              for r in rows], [(1, 0, 3), (0, 1, 0), (0, 1, 0)])

    def test_live_invalidation_and_eviction(self):
        folder = self.tree / "folder"
        folder.mkdir()
        file = folder / "item.txt"
        file.write_bytes(b"first")
        file.chmod(0o600)
        (self.tree / "stable.txt").write_bytes(b"S")
        parked = self.tree / "parked"
        args = ("watch", *self.source, "--include", "**/*.txt", "--exclude", "parked",
                "--stats", "--hash-cache", "--scans", "9", "--interval-ms", "125",
                "--debounce-ms", "0")
        p = subprocess.Popen([CLI, *args], cwd=self.base, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        lines = []
        try:
            # Each flushed line signals the previous observation is complete.
            for scan in range(1, 10):
                self.assertTrue(select.select([p.stderr], [], [], 5)[0], "missing scan stats")
                line = p.stderr.readline()
                self.assertTrue(line, f"watch stopped before scan {scan}")
                self.assertEqual(json.loads(line)["scan"], scan)
                lines.append(line)
                if scan == 2:
                    before = identity(file)
                    stamp = file.stat()
                    file.write_bytes(b"other")
                    os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                    after = identity(file)
                    self.assertEqual(before[:-1], after[:-1])
                    self.assertNotEqual(before[-1], after[-1], "fixture needs distinct ctime")
                elif scan == 3:
                    file.chmod(0o640)
                elif scan == 4:
                    original = identity(file)
                    folder.rename(parked)
                elif scan == 5:
                    # Reappear at the same path with identical file metadata.
                    # A cache older than the preceding scan would falsely hit.
                    parked.rename(folder)
                    self.assertEqual(identity(file), original)
                elif scan == 6:
                    folder.rename(self.tree / "moved")
                    file = self.tree / "moved/item.txt"
                    self.assertEqual(identity(file), original)
                elif scan == 7:
                    # Same size, mode and mtime, different inode.
                    fresh = self.base / "replacement"
                    fresh.write_bytes(b"final")
                    fresh.chmod(0o640)
                    os.utime(fresh, ns=(file.stat().st_atime_ns, file.stat().st_mtime_ns))
                    fresh.replace(file)
                    self.assertNotEqual(file.stat().st_ino, original[1])
            output, trailing = p.communicate(timeout=5)
            self.assertEqual((p.returncode, trailing), (0, b""))
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            p.stdout.close()
            p.stderr.close()
        rows = self.stats(b"".join(lines), 9)
        self.assertEqual([(r["hashed_files"], r["cache_hits"], r["bytes_hashed"]) for r in rows],
                         [(2, 0, 6), (0, 2, 0), (1, 1, 5), (1, 1, 5), (0, 1, 0),
                          (1, 1, 5), (1, 1, 5), (1, 1, 5), (0, 2, 0)])
        events = self.records(output)
        old, new = "folder/item.txt", "moved/item.txt"
        self.assertEqual([(r["scan"], r["event"], r["path"]) for r in events], [
            (3, "modified", old), (4, "modified", old), (5, "removed", old),
            (6, "added", old), (7, "removed", old), (7, "added", new), (8, "modified", new),
        ])
        self.assertEqual(events[0]["after"]["sha256"], hashlib.sha256(b"other").hexdigest())
        self.assertEqual(events[1]["after"]["mode"], "0640")
        self.assertEqual(events[-1]["after"]["sha256"], hashlib.sha256(b"final").hexdigest())

    def test_invalid_combinations(self):
        self.cli("snapshot", *self.source, "--output", "empty")
        watch = ("watch", *self.source, "--scans", "1")
        for args in [
            ("snapshot", *self.source, "--hash-cache"),
            ("check", "empty", *self.source, "--hash-cache"),
            ("verify", "empty", "--stats"),
            ("diff", "empty", "empty", "--stats"),
            (*watch, "--stats", "--stats"), (*watch, "--hash-cache", "--hash-cache"),
            (*watch, "--hash-cache=1"), (*watch, "--stats=yes"),
            ("snapshot", "--root", "X=missing", "--stats"),
        ]:
            with self.subTest(args=args):
                result = self.cli(*args, status=2)
                self.assertTrue(result.stderr)
                self.assertNotIn(b"pathquill.scan.v1", result.stderr)
                self.assertEqual(result.stdout, b"")


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        CLI = Path(sys.argv.pop(1)).resolve(strict=True)
    unittest.main(verbosity=2)
