"""Run python3 -B tests/watch_record.py ./pathquill -v. Generated roots only."""

import os
import stat
import unittest

import watch_report as w
from events import snapshot as unfiltered
from watch_summary import VIEW, delta, summary


def filename(scan):
    return f"step-{scan:020d}.delta"


class WatchRecord(unittest.TestCase):
    setUp = w.WatchReports.setUp
    watch = w.WatchReports.watch

    def private(self, path, data):
        self.assertEqual(path.lstat().st_mode, stat.S_IFREG | 0o600)
        self.assertEqual(path.read_bytes(), data)

    def record(self, name, initial, changes, *args, **options):
        dest = self.base / name
        dest.mkdir()
        self.watch(*args, "--record-steps", dest, **options)
        expected = {"base.pq": w.snapshot(initial)}
        previous = initial
        for scan, current in changes:
            self.assertNotEqual(previous, current)
            expected[filename(scan)] = delta(previous, current)
            previous = current
        self.assertEqual({p.name for p in dest.iterdir()}, set(expected))
        for member, data in expected.items():
            self.private(dest / member, data)
        return dest

    def test_fresh_without_any_capture_flags(self):
        self.live.rename(self.base / "retired")
        for root in w.ROOTS:
            (self.live / root).mkdir(parents=True)
        tree = {("alpha", b"unfiltered-\xff.bin"): w.file(b"captured"),
                ("zulu", b"dangling"): ("symlink", 0o777, b"missing-\xfe")}
        for (root, path), entry in tree.items():
            w.write(self.live / root / os.fsdecode(path), entry)
        dest = self.base / "ordinary"
        dest.mkdir()
        self.watch("--record-steps", dest, polls=1, cap=1, counts=(len(tree),))
        self.assertEqual(list(dest.iterdir()), [dest / "base.pq"])
        self.private(dest / "base.pq", unfiltered(tree)[0])

    def test_silent_fresh_hidden_resume_and_caught_up(self):
        self.record("fresh", w.LIVE, (), *w.FRESH, "--check", polls=1, cap=1)
        # The empty label suppresses every event, including raw names, a
        # replacement, a deletion, a chmod and edits in two nonempty roots.
        recorded = self.record("hidden", w.OLD, [(1, w.LIVE)], *w.RESUME, "--label", "empty",
                               "--until-change", "--check", polls=1, cap=1)
        self.record("caught-up", w.LIVE, (), "--from", recorded / "base.pq",
                    "--step", recorded / filename(1), "--check", polls=1, cap=1)

    def test_resumed_summary_uses_fully_replayed_base(self):
        middle = {**w.OLD, w.RAW: w.file(b"temporary")}
        previous = {**w.LIVE, w.CHANGED: w.file(b"step two"), w.HIDDEN: w.file(b"hidden"),
                    w.OTHER: w.file(b"another label")}
        del previous[w.ADD]
        first, second = delta(w.OLD, middle), delta(middle, previous)
        (self.base / "90-first").write_bytes(first)
        (self.base / "01-last").write_bytes(second)
        self.record("steps", previous, [(1, w.LIVE)], *w.RESUME, "--step", "90-first",
                    "--step=01-last", "--event", "added", "--label", "alpha", *VIEW,
                    "--summary", "--until-change", "--check", polls=1, cap=4, status=1,
                    expected=summary(1, "alpha", previous, w.LIVE, view=True, added=1))
        self.assertEqual((self.base / "90-first").read_bytes(), first)
        self.assertEqual((self.base / "01-last").read_bytes(), second)

    def test_each_published_change_has_its_own_inverse_even_after_rollback(self):
        first = {**w.LIVE, w.CHANGED: w.file(b"first edit", 0o600)}
        second = {**w.LIVE, w.CHANGED: w.file(b"second edit", 0o640)}
        path = self.live / "alpha/src/changed.txt"
        for name, state in (("one", first), ("two", second), ("restore", w.LIVE)):
            w.write(self.base / name, state[w.CHANGED])

        def restore():
            # Metrics for poll 3 imply poll 2 finished. Its durable step must
            # already exist while the process is still running.
            self.private(self.base / "edits" / filename(2), delta(w.LIVE, first))
            (self.base / "restore").replace(path)

        actions = (lambda: (self.base / "one").replace(path),
                   lambda: (self.base / "two").replace(path), restore)
        states = [w.LIVE, first, second, w.LIVE]
        rows = b"".join(w.batch(i, [w.CHANGED], a, b)
                        for i, (a, b) in enumerate(zip(states, states[1:]), 2))
        self.record("edits", w.LIVE, [(2, first), (3, second), (4, w.LIVE)], *w.FRESH,
                    "--hash-cache", "--only", "src/changed.txt", "--label", "alpha",
                    after=actions, polls=5, cap=5, expected=rows)

    def test_hidden_pending_paths_block_publication_until_full_rollback(self):
        previous = {**w.LIVE, w.CHANGED: w.file(b"original", 0o600)}
        (self.base / "previous").write_bytes(w.snapshot(previous))
        w.write(self.base / "restore", previous[w.CHANGED])
        w.write(self.base / "hidden", w.file(b"hidden addition"))
        hidden = self.live / "zulu/late.txt"
        # A new pending path on each of scans 2, 3 and 4 prevents three
        # partial states from being recorded. By scan 5 both edits reverted.
        actions = (lambda: (self.base / "hidden").rename(hidden),
                   lambda: (self.base / "restore").replace(self.live / "alpha/src/changed.txt"),
                   lambda: hidden.rename(self.base / "hidden"))
        n = len(w.LIVE)
        rows = w.batch(2, [w.CHANGED], previous, w.LIVE) + w.batch(4, [w.CHANGED], w.LIVE, previous)
        self.record("net-zero", previous, (), "--from", "previous", "--label", "alpha",
                    "--only", "src/changed.txt", "--check", "--max-delay-ms", "1", quiet=w.DAY,
                    after=actions, cap=5, polls=5, counts=(n, n + 1, n + 1, n, n),
                    expected=rows, status=1)

    def test_deferred_edits_share_one_step_and_survive_a_later_pending_exit(self):
        addition = ("zulu", b"late.txt")
        settled = {**w.LIVE, addition: w.file(b"hidden but settled")}
        w.write(self.base / "hidden", settled[addition])
        w.write(self.base / "pending", w.file(b"not settled"))
        actions = (lambda: (self.base / "hidden").rename(self.live / "zulu/late.txt"),
                   lambda: None,
                   lambda: (self.base / "pending").rename(self.live / "zulu/pending.txt"))
        # Poll 2 reports visible additions but cannot publish while late.txt
        # is pending. Poll 3 is quiet in the report and publishes both polls.
        n = len(w.LIVE)
        self.record("last-good", w.OLD, [(3, settled)], *w.RESUME, "--event", "added",
                    "--label", "alpha", "--check", "--max-delay-ms", "1", quiet=w.DAY,
                    after=actions, polls=4, cap=4, counts=(n, n + 1, n + 1, n + 2),
                    expected=w.batch(2, [w.ADD, w.RAW]), status=2)


if __name__ == "__main__":
    unittest.main()
