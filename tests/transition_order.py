"""Run python3 -B tests/transition_order.py ./pathquill -v. Synthetic metadata only."""

from bisect import bisect_right
import unittest

import history_rank as r
import history_transitions as t


h, p, w = r.h, r.p, r.w


def chronological(view, scans, events, ignore):
    """Walk pairs of complete observations, including silent steps."""
    rows = []
    for step, (left, right) in enumerate(zip(view, view[1:]), 1):
        for root, path in sorted(left.keys() | right.keys()):
            before, after = left.get((root, path)), right.get((root, path))
            event = h.event(before, after)
            if not event or (events and event not in events):
                continue
            a, b = h.metadata(before), h.metadata(after)
            if ignore and a and b and dict(a, mode=b["mode"]) == b:
                continue
            rows.append(dict(schema="pathquill.history-transition.v1", step=step,
                             scan=scans[step - 1] if scans is not None else None,
                             root=root, **h.raw("path", path), event=event, before=a, after=b))
    return rows


class TransitionOrder(unittest.TestCase):
    setUp = r.HistoryRank.setUp
    recording = r.HistoryRank.recording
    invoke = r.HistoryRank.invoke
    save = r.HistoryRank.save

    def compare(self, *, bounds=None, labels=h.ROOTS, flags=(), keep=lambda path: True,
                minimum=None, nets=(), events=(), ignore=False, check=True):
        opts = ["--transitions", *flags]
        if labels != h.ROOTS:
            for label in reversed(labels):
                opts.extend(("--label", label))
        for option, values in (("--event", events), ("--net", nets)):
            for value in values:
                opts.extend((option, value))
        if minimum is not None:
            opts.extend(("--min-changes", str(minimum)))
        if ignore:
            opts.append("--ignore-mode")
        if check:
            opts.append("--check")

        series, scans = self.series, r.SCANS
        recorded = ["--recording", self.folder]
        if bounds is not None:
            low, high = bounds
            i, j = bisect_right(scans, low), bisect_right(scans, high)
            series, scans = series[i:j + 1], scans[i:j]
            recorded.extend(("--after-scan", str(low), "--through-scan", str(high)))
        view = r.f.project(series, labels, keep, nets, minimum)
        sources = [("recording", recorded, scans)]
        if bounds is None:
            sources.extend((("snapshots", self.snapshots, None), ("steps", self.chain, None)))
        for name, inputs, numbers in sources:
            by_step = chronological(view, numbers, events, ignore)
            by_path = t.transitions(view, numbers, events, ignore)
            self.assertEqual(by_step, sorted(by_path, key=lambda row: row["step"]))
            expected = b"".join(map(h.line, by_step))
            original = b"".join(map(h.line, by_path))
            status = int(check and bool(by_step))
            args = ("history", *inputs, *opts)
            step = (*args, "--order", "step")
            with self.subTest(source=name, options=opts, bounds=bounds):
                self.assertEqual(self.invoke(*args, status=status), original)
                self.assertEqual(self.invoke(*args, "--order=path", status=status), original)
                self.assertEqual(self.invoke(*step, status=status), expected)
                self.save(*step, status=status, data=expected)
                self.save(*step, "--chunk-entries", "3", status=status, data=expected)
                if name != "snapshots":
                    self.save(*args, p.STREAM, "--order", "path", status=status, data=original)
                    self.save(*step, p.STREAM, status=status, data=expected)
                    self.save(*step, p.STREAM, "--chunk-entries=1", status=status, data=expected)
                else:
                    self.save(*step, "--chunk-entries=1", status=status, data=expected)
        return chronological(view, scans, events, ignore)

    def test_multidigit_steps_interleave_labels_and_raw_names(self):
        rows = self.compare(flags=("--only", "sparse/top-*.leaf"), keep=lambda name: name in r.TIES,
                            check=False)
        keys = [(root, path) for root in ("alpha", "zulu") for path in r.TIES]
        self.assertEqual([(row["step"], r.key(row)) for row in rows],
                         [(step, key) for step in (1, *range(3, 13)) for key in keys])

    def test_absence_and_reappearance(self):
        rows = self.compare()
        self.assertEqual([(x["step"], x["event"], x["before"] is None, x["after"] is None)
                          for x in rows if r.key(x) == w.RAW],
                         [(1, "removed", False, True), (3, "added", True, False),
                          (4, "replaced", False, False), (5, "removed", False, True),
                          (6, "added", True, False)])
        self.assertEqual((r.key(rows[-1]), rows[-1]["scan"]), (r.WINNER, p.MAX))

    def test_event_union_after_lifetime_selection(self):
        rows = self.compare(labels=("alpha", "zulu"), nets=("restored", "transient", "replaced"),
                            minimum=2, events=("added", "removed", "modified"), ignore=True,
                            flags=("--only", "sparse/**", "--omit", "sparse/hide"),
                            keep=lambda name: name.startswith(b"sparse/")
                            and not name.startswith(b"sparse/hide/"))
        self.assertEqual([(x["step"], x["event"]) for x in rows
                          if r.key(x) == ("alpha", r.f.SWITCH)], [(1, "removed"), (5, "added")])
        self.assertFalse(any(r.key(x)[1] in r.TIES for x in rows))
        rows = self.compare(labels=("void", "zulu"), nets=("replaced",), minimum=10,
                            flags=("--filters-from", "profile"), events=("replaced",), ignore=True,
                            keep=lambda name: name.startswith(b"sparse/") and name.count(b"/") == 1)
        self.assertEqual([r.key(x) for x in rows], [("zulu", r.TIES[-1])] * 11)
        self.assertEqual(rows[0]["after"], h.metadata(h.link(b"raw-\xfe")))

    def test_window_ordinals_include_silent_and_hidden_steps(self):
        opts = dict(bounds=(7, 33), labels=("alpha",), nets=("restored", "transient"), minimum=3,
                    flags=("--only", "sparse/raw-?.leaf", "--only", "sparse/channel.leaf"),
                    keep=lambda name: name in (w.RAW[1], w.CONFIG[1]))
        rows = self.compare(**opts, events=("added", "modified", "removed"))
        self.assertEqual([(x["step"], x["scan"], x["event"]) for x in rows],
                         [(2, 19, "added"), (3, 29, "modified"), (4, 31, "removed")])
        rows = self.compare(**opts, events=("modified",), ignore=True)
        self.assertEqual([(x["step"], x["scan"]) for x in rows], [(3, 29)])
        rows = self.compare(bounds=(53, p.MAX), labels=("zulu",),
                            flags=("--only", "*.leaf"), keep=lambda name: b"/" not in name)
        self.assertEqual([(x["step"], x["scan"]) for x in rows], list(enumerate(r.SCANS[7:], 1)))

    def test_empty_views(self):
        self.assertFalse(self.compare(bounds=(p.MAX, p.MAX)))
        self.assertFalse(self.compare(labels=("alpha",), ignore=True,
                                      flags=("--only", "sparse/top-*.leaf"), keep=lambda x: x in r.TIES))

    def test_order_and_storage_requirements(self):
        detail = ("--transitions",)
        chunk = ("--chunk-entries", "1")
        save = ("--output", self.out / "never")
        for flags in (("--order", "step"), (*detail, "--order", "scan"),
                      (*detail, "--order", "step", *chunk), (*detail, *chunk, *save),
                      (*detail, "--order", "path", *chunk, *save)):
            self.invoke("history", *self.snapshots[:2], *flags, status=2)
        for source in (self.chain, ["--recording", self.folder]):
            for order in ("step", "path"):
                self.invoke("history", *source, *detail, p.STREAM, "--order", order, status=2)
        self.assertEqual(list(self.out.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
