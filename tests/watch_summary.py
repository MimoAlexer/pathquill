"""Settled per-poll summaries. Run python3 -B tests/watch_summary.py ./pathquill -v."""

import hashlib
import json
import os
import stat
import unittest

import watch_report as w  # Generated fixtures and bounded, metric-driven poll harness.


VIEW = ("--only", "src/**", "--omit", "src/hidden")


def summary(scan, root, old, new, *, view=False, added=0, removed=0, modified=0, replaced=0):
    """Counts are explicit. Totals are recomputed independently from settled snapshots."""
    def totals(tree):
        sizes = [len(data) for (label, path), (kind, _, data) in tree.items()
                 if label == root and kind == "file" and
                 (not view or (path.startswith(b"src/") and not path.startswith(b"src/hidden/")))]
        return len(sizes), sum(sizes)

    n, a = totals(old)
    m, b = totals(new)
    count = added + removed + modified + replaced
    if not count:
        raise ValueError("quiet roots have no summary row")
    return w.line(dict(schema="pathquill.summary.v1", scan=scan, root=root, changes=count,
                       added=added, removed=removed, modified=modified, replaced=replaced, moved=0,
                       files_before=n, files_after=m, bytes_before=a, bytes_after=b, bytes_delta=b - a))


def delta(old, new):
    edits = []
    for root, name in sorted(old.keys() | new.keys()):
        key = (root, name)
        if old.get(key) == new.get(key):
            continue
        row = dict(root=root, **w.raw("path", name), op="put" if key in new else "drop")
        if key in new:
            row.update(w.fields(new[key]))
        edits.append(w.line(row))
    base, target = [json.loads(w.snapshot(t).split(b"\n", 1)[0])["sha256"] for t in (old, new)]
    header = dict(schema="pathquill.delta.v1", base=base, target=target, changes=len(edits))
    body = b"".join(edits)
    return w.line(dict(header, sha256=hashlib.sha256(w.line(header) + body).hexdigest())) + body


class WatchSummary(unittest.TestCase):
    setUp = w.WatchReports.setUp
    watch = w.WatchReports.watch
    checkpoint = w.WatchReports.checkpoint

    def test_resume_sorted_batch_then_debounced_filtered_view(self):
        rows = (summary(1, "alpha", w.OLD, w.LIVE, added=2, removed=1, modified=3, replaced=1)
                + summary(1, "zulu", w.OLD, w.LIVE, modified=1))
        self.watch(*w.RESUME, "--summary", "--until-change", "--checkpoint", "all",
                   polls=1, expected=rows)
        self.checkpoint("all")
        # Rejected removals and replacements still affect this poll's totals.
        rows = (summary(2, "alpha", w.OLD, w.LIVE, view=True, added=2, modified=1)
                + summary(2, "zulu", w.OLD, w.LIVE, view=True, modified=1))
        self.watch(*w.RESUME, "--summary", *VIEW, "--label", "zulu", "--label", "empty",
                   "--label", "alpha", "--event", "modified", "--event", "added",
                   "--ignore-mode", "--check", quiet="1", cap=4, polls=4, status=1, expected=rows)

    def test_no_accepted_event_means_no_row_or_early_exit(self):
        for i, flags in enumerate((("--only", "src/mode.txt", "--ignore-mode"),
                                   ("--label", "empty"), ("--label", "zulu", "--event", "added"))):
            with self.subTest(flags=flags):
                target = f"quiet-{i}"
                self.watch(*w.RESUME, "--summary", *flags, "--until-change", "--check",
                           "--checkpoint", target, polls=3, cap=3)
                self.checkpoint(target)

    def test_silent_addition_changes_next_totals_then_rename_is_not_a_move(self):
        added = ("alpha", b"src/buffer.txt")
        renamed = ("alpha", b"src/renamed-\x80.txt")
        first = {**w.LIVE, added: w.file(b"appears without an accepted event")}
        second = {**first, w.CHANGED: w.file(b"longer replacement content")}
        final = second.copy()
        final[renamed] = final.pop(added)
        w.write(self.base / "buffer", first[added])
        w.write(self.base / "update", second[w.CHANGED])
        src = self.live / "alpha/src"
        # Each mutation is a single rename after the previous poll metric.
        # The last rename is a hidden addition plus a reported removal.
        actions = (
            lambda: (self.base / "buffer").rename(src / "buffer.txt"),
            lambda: (self.base / "update").replace(src / "changed.txt"),
            lambda: (src / "buffer.txt").rename(self.live / "alpha" / os.fsdecode(renamed[1])),
        )
        rows = (summary(3, "alpha", first, second, view=True, modified=1)
                + summary(4, "alpha", second, final, view=True, removed=1))
        self.watch(*w.FRESH, "--summary", "--label", "alpha", *VIEW, "--event", "modified",
                   "--event", "removed", "--check", "--hash-cache", "--checkpoint", "latest",
                   cap=4, polls=4, status=1, after=actions, expected=rows,
                   counts=tuple(map(len, (w.LIVE, first, second, final))))
        self.checkpoint("latest", final)

    def test_pending_file_is_not_counted_until_its_own_settlement(self):
        late = ("alpha", b"src/late.txt")
        final = {**w.LIVE, late: w.file(b"this poll has not settled yet")}
        path = self.live / "alpha/src/late.txt"
        row2 = summary(2, "alpha", w.OLD, w.LIVE, view=True, added=2)
        row3 = summary(3, "alpha", w.LIVE, final, view=True, added=1)
        args = (*w.RESUME, "--summary", *VIEW, "--label", "alpha", "--event", "added",
                "--check", "--max-delay-ms", "1")
        # A long quiet period plus the one-millisecond maximum settles each
        # candidate on its next observation. Scan 2 sees the late file already.
        actions = (lambda: (self.base / "prepared").rename(path),)
        counts = (len(w.LIVE), len(final), len(final))
        w.write(self.base / "prepared", final[late])
        self.watch(*args, "--until-change", "--delta-output", "unsafe", quiet=w.DAY,
                   polls=2, status=2, after=actions, counts=counts, expected=row2)
        self.assertFalse((self.base / "unsafe").exists())
        path.rename(self.base / "prepared")
        self.watch(*args, "--checkpoint", "settled", quiet=w.DAY, polls=3, cap=3,
                   status=1, after=actions, counts=counts, expected=row2 + row3)
        self.checkpoint("settled", final)

    def test_step_endpoint_controls_totals_and_full_delta(self):
        intermediate = {**w.OLD, w.RAW: w.file(b"temporary")}
        previous = {**w.LIVE, w.CHANGED: w.file(b"previous changed content"),
                    w.HIDDEN: w.file(b"unreported"), w.OTHER: w.file(b"other root")}
        del previous[w.ADD]
        (self.base / "one").write_bytes(delta(w.OLD, intermediate))
        (self.base / "two").write_bytes(delta(intermediate, previous))
        origin = (*w.RESUME, "--step", "one", "--step=two")
        self.watch(*origin, "--summary", "--event", "added", *VIEW, "--label", "alpha",
                   "--check", "--until-change", "--delta-output", "three", polls=1, status=1,
                   expected=summary(1, "alpha", previous, w.LIVE, view=True, added=1))
        result = self.base / "three"
        self.assertEqual(result.lstat().st_mode, stat.S_IFREG | 0o600)
        self.assertEqual(result.read_bytes(), delta(previous, w.LIVE))
        self.watch(*origin, "--step", "three", "--summary", "--until-change", "--check",
                   "--checkpoint", "extended", cap=2, polls=2)
        self.checkpoint("extended")


if __name__ == "__main__":
    unittest.main()
