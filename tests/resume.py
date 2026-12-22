"""Black-box restart checks. Run python3 tests/resume.py ./pathquill."""

import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve()
POLICY = ("--include", "src/**", "--include", "**/*.txt",
          "--exclude", "**/cache", "--exclude", "**/*.tmp")
READY = b"pathquill: ready"


class Restart(unittest.TestCase):
    def invoke(self, *args, status=0):
        result = subprocess.run([CLI, *args], cwd=self.work, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=12)
        self.assertEqual(result.returncode, status, (args, result.stdout[:200], result.stderr))
        if status:
            self.assertTrue(result.stderr, args)
        return result

    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="pathquill-resume-")
        self.addCleanup(sandbox.cleanup)
        self.work = Path(sandbox.name)
        a, z = self.work / "old-a", self.work / "old-z"
        (a / "src" / "cache").mkdir(parents=True)
        z.mkdir()
        self.item = "src/é\n雪.md"
        (a / self.item).write_bytes(b"old")
        (a / "src/link").symlink_to("missing")
        (a / "drop.txt").write_bytes(b"delete")
        (a / "item.txt").write_bytes(b"change type")
        (a / "src/cache/pruned.txt").write_bytes(b"before")
        (a / "src/skip.tmp").write_bytes(b"before")
        (a / "other.md").write_bytes(b"before")
        (z / "mode.txt").write_bytes(b"same")
        (z / "mode.txt").chmod(0o600)
        (z / "stable.txt").write_bytes(b"one")
        self.before = self.invoke("snapshot", "--root", "Z=old-z", "--root", "A=old-a",
                                  *POLICY).stdout
        (self.work / "base").write_bytes(self.before)
        # Remove both old bindings. Only labels and filters carry across machines.
        self.a = a.rename(self.work / "new = α")
        self.z = z.rename(self.work / "new-z")
        self.roots = ("--root", "A=new = α", "--root", "Z=new-z")
        (self.a / self.item).write_bytes(b"new")
        (self.a / "src/link").unlink()
        (self.a / "src/link").symlink_to("雪\nmissing")
        (self.a / "drop.txt").unlink()
        (self.a / "item.txt").unlink()
        (self.a / "item.txt").mkdir()
        (self.a / "added.txt").write_bytes(b"create")
        (self.z / "mode.txt").chmod(0o750)
        self.ignored_edits(b"after")

    def ignored_edits(self, payload):
        for path in ("src/cache/pruned.txt", "src/skip.tmp", "other.md"):
            (self.a / path).write_bytes(payload)

    def fresh(self):
        return self.invoke("snapshot", *self.roots, *POLICY).stdout

    def watch(self, *extra, baseline="base", scans=1, quiet=0, interval=2, status=0):
        origin = () if baseline is None else ("--from", baseline)
        p = self.invoke("watch", *origin, *self.roots, *extra, "--scans", str(scans),
                        "--interval-ms", str(interval), "--debounce-ms", str(quiet), status=status)
        if status == 0:
            self.assertEqual(p.stderr.splitlines().count(READY), 1, p.stderr)
        return p.stdout

    def assert_checkpoint(self, filename, expected):
        target = self.work / filename
        self.assertTrue(stat.S_ISREG(target.lstat().st_mode))
        self.assertEqual(target.read_bytes(), expected)
        self.assertEqual((self.work / "base").read_bytes(), self.before)

    def assert_events(self, raw, scheduled_scans):
        fresh = self.fresh()
        (self.work / "current").write_bytes(fresh)
        reference = self.invoke("diff", "base", "current").stdout
        events = [json.loads(line) for line in reference.split(b"\n")[:-1]]
        # Guard against a correlated error in diff and watch.
        self.assertEqual([(r["root"], r["path"], r["event"]) for r in events], [
            ("A", "added.txt", "added"),
            ("A", "drop.txt", "removed"),
            ("A", "item.txt", "replaced"),
            ("A", "src/link", "modified"),
            ("A", self.item, "modified"),
            ("Z", "mode.txt", "modified"),
        ])
        self.assertTrue(raw.endswith(b"\n"), raw)
        actual = [json.loads(line.decode()) for line in raw.split(b"\n")[:-1]]
        self.assertEqual(len(actual), len(events))
        scan = actual[0].get("scan")
        self.assertIs(type(scan), int)
        self.assertIn(scan, scheduled_scans)
        self.assertEqual(actual, [dict(row, scan=scan) for row in events])
        return fresh

    def test_downtime_rebinding_and_repeated_restarts(self):
        first = self.watch("--checkpoint", "résumé 1", scans=4)
        self.assert_checkpoint("résumé 1", self.assert_events(first, {1}))
        self.ignored_edits(b"between restarts")
        self.assertEqual(self.watch("--checkpoint", "second", baseline="résumé 1",
                                    quiet=10000), b"")
        self.assert_checkpoint("second", (self.work / "résumé 1").read_bytes())
        (self.z / "stable.txt").write_bytes(b"two")
        third = self.watch("--checkpoint", "third", baseline="second")
        self.assert_checkpoint("third", self.fresh())
        diff = self.invoke("diff", "second", "third").stdout
        row = json.loads(diff)
        self.assertEqual((row["root"], row["path"], row["event"]), ("Z", "stable.txt", "modified"))
        self.assertEqual(json.loads(third), dict(row, scan=1))
        self.assertEqual(self.watch(baseline="third", scans=3), b"")

    def test_no_checkpoint_still_reports_the_initial_difference(self):
        self.assert_events(self.watch(), {1})

    def test_fresh_watch_has_a_silent_first_scan(self):
        self.assertEqual(self.watch(*POLICY, "--checkpoint", "fresh", baseline=None), b"")
        self.assert_checkpoint("fresh", self.fresh())
        self.assertEqual(self.watch(baseline="fresh"), b"")

    def test_unsettled_shutdown_never_advances_the_baseline(self):
        initial_names = set(self.work.iterdir())
        self.assertEqual(self.watch(quiet=10000), b"")
        self.assertEqual(self.watch("--checkpoint", "pending", quiet=10000, status=2), b"")
        self.assertEqual(set(self.work.iterdir()), initial_names)
        self.assertEqual((self.work / "base").read_bytes(), self.before)
        retry = self.watch("--checkpoint", "pending")
        self.assert_checkpoint("pending", self.assert_events(retry, {1}))

    def test_positive_debounce_settles_once_across_later_scans(self):
        result = self.watch("--checkpoint", "settled", scans=4, interval=40, quiet=50)
        self.assert_checkpoint("settled", self.assert_events(result, {2, 3}))

    def test_invalid_inputs_fail_before_ready_or_stdout(self):
        (self.work / "extra").mkdir()
        (self.work / "keep").write_bytes(b"keep me")
        (self.work / "bad").write_bytes(b"not a snapshot\n")
        (self.work / "tampered").write_bytes(self.before.replace(b"drop.txt", b"drap.txt"))
        (self.work / "dangling").symlink_to("uncreated")
        self.assertNotEqual((self.work / "tampered").read_bytes(), self.before)
        original = set(self.work.iterdir())
        inside = self.a / "src/cache/excluded.ndjson"
        source = ("--from", "base")
        common = (*source, *self.roots)
        for args in (
            (*source,),
            (*source, *self.roots[:2]),
            (*source, *self.roots[:2], "--root", "other=new-z"),
            (*source, *self.roots[:2], "--root", "Z=no-such-root"),
            (*common, "--root", "extra=extra"),
            (*common, "--include", "src/**"),
            (*common, "--exclude", "**/cache"),
            ("--from", "missing", *self.roots),
            ("--from", "bad", *self.roots),
            ("--from", "tampered", *self.roots),
            (*common, "--checkpoint", "base"),
            (*common, "--checkpoint", "keep"),
            (*common, "--checkpoint", "dangling"),
            (*common, "--checkpoint", str(inside)),
        ):
            with self.subTest(args=args):
                p = self.invoke("watch", *args, "--scans", "1", "--debounce-ms", "0", status=2)
                self.assertEqual(p.stdout, b"")
                self.assertNotIn(READY, p.stderr.splitlines())
                self.assertEqual(set(self.work.iterdir()), original)
                self.assertFalse(inside.exists())
                self.assertEqual((self.work / "base").read_bytes(), self.before)
                self.assertEqual((self.work / "keep").read_bytes(), b"keep me")
                self.assertTrue((self.work / "dangling").is_symlink())


if __name__ == "__main__":
    unittest.main()
