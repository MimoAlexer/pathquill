"""Run python3 -B tests/history_transitions.py ./pathquill -v. Generated metadata only."""

from bisect import bisect_right
import unittest

import history_filter as f


h, p, w = f.h, f.p, f.w
MODE = b"sparse/mode-\xff.leaf"
ONLY_MODE = b"sparse/mode-only.leaf"


def timeline():
    series = f.timeline()
    plain, chmod = h.file(b"same", 0o600), h.file(b"same", 0o644)
    changed = h.file(b"edit", 0o751)
    folder = ("dir", 0o700, None)
    # Preserve the identity at scan 11. Scan 19 changes mode and content together.
    additions = {
        ("alpha", MODE): (plain, chmod, chmod, changed, plain, plain, plain),
        ("alpha", ONLY_MODE): (plain, chmod, chmod, plain, plain, plain, plain),
        ("zulu", b'sparse/quote-"\n.leaf'): (None, folder, folder, plain, folder, None, None),
    }
    for key, values in additions.items():
        for tree, item in zip(series, values):
            if item is not None:
                tree[key] = item
    return series


def transitions(view, scans, events, ignore):
    """Expand already-qualified lifetimes in key order, keeping original ordinals."""
    rows = []
    for key in sorted(set().union(*view)):
        values = [state.get(key) for state in view]
        for step, (a, b) in enumerate(zip(values, values[1:]), 1):
            event = h.event(a, b)
            if not event or (events and event not in events):
                continue
            if ignore and event == "modified" and a[2] == b[2]:
                continue
            rows.append(dict(schema="pathquill.history-transition.v1", step=step,
                             scan=scans[step - 1] if scans is not None else None,
                             root=key[0], **h.raw("path", key[1]), event=event,
                             before=h.metadata(a), after=h.metadata(b)))
    return rows


class HistoryTransitions(unittest.TestCase):
    invoke = p.ThroughScan.invoke
    save = p.ThroughScan.save
    recording = p.ThroughScan.recording

    def setUp(self):
        p.ThroughScan.setUp(self)
        self.series = timeline()
        self.folder = self.recording(156, self.series, w.SCANS)
        self.snapshots = [self.base / f"state {i}" for i in range(len(self.series))]
        for path, state in zip(self.snapshots, self.series):
            path.write_bytes(p.f.snapshot(state)[0])
        self.chain = [self.snapshots[0]]
        for scan in w.SCANS:
            self.chain.extend(("--step", self.folder / f"step-{scan:020d}.delta"))

    def compare(self, *, nets=(), minimum=None, events=(), ignore=False, bounds=None,
                labels=h.ROOTS, flags=(), keep=lambda path: True, check=True):
        opts = ["--transitions", *flags]
        for option, values in (("--event", events), ("--net", nets),
                               ("--label", reversed(labels) if labels != h.ROOTS else ())):
            for value in values:
                opts.extend((option, value))
        if ignore:
            opts.append("--ignore-mode")
        if minimum is not None:
            opts.extend(("--min-changes", str(minimum)))
        if check:
            opts.append("--check")

        states, scans = self.series, w.SCANS
        recording = ["--recording", self.folder]
        if bounds is not None:
            low, high = bounds
            start, end = bisect_right(scans, low), bisect_right(scans, high)
            states, scans = states[start:end + 1], scans[start:end]
            recording.extend(("--after-scan", str(low), "--through-scan", str(high)))
        view = f.project(states, labels, keep, nets, minimum)
        sources = [("recording", recording, scans)]
        if bounds is None:
            sources.extend((("snapshots", self.snapshots, None), ("steps", self.chain, None)))
        for name, inputs, numbers in sources:
            rows = transitions(view, numbers, events, ignore)
            data = b"".join(map(h.line, rows))
            status = int(check and bool(rows))
            args = ("history", *inputs, *opts)
            with self.subTest(source=name, options=opts, window=bounds):
                self.assertEqual(self.invoke(*args, status=status), data)
                if name == "recording":
                    self.save(*args, data=data, status=status)
                if name != "snapshots":
                    self.save(*args, p.STREAM, data=data, status=status)
        return transitions(view, scans, events, ignore)

    def test_order_and_unfiltered_adjacency(self):
        rows = self.compare()
        self.assertEqual({r["event"] for r in rows}, set(h.TYPES))
        self.assertFalse(any(r["step"] == 2 for r in rows))
        self.assertEqual([r["root"] for r in rows if r.get("path_hex") == f.SWITCH.hex()],
                         ["alpha", "alpha", "zulu", "zulu"])
        self.compare(check=False, events=("replaced", "modified", "replaced"), ignore=True)

    def test_net_does_not_stand_in_for_event(self):
        rows = self.compare(nets=("replaced",), minimum=2)
        self.assertEqual([(r["event"], r["step"]) for r in rows], [("removed", 1), ("added", 5)])
        self.assertFalse(self.compare(nets=("replaced",), events=("replaced",)))
        rows = self.compare(nets=("added", "removed", "modified"), minimum=2, events=("modified",))
        self.assertEqual([r["path"] for r in rows], ["sparse/gone.leaf", "sparse/new.leaf"])

    def test_ignored_mode_still_qualifies_and_preserves_adjacent_metadata(self):
        opts = dict(nets=("restored",), events=("modified",), flags=("--only", "sparse/mode-*.leaf"),
                    keep=lambda path: path in (MODE, ONLY_MODE))
        self.assertEqual(len(self.compare(**opts, minimum=2)), 5)
        rows = self.compare(**opts, minimum=3, ignore=True)
        self.assertEqual([(r["path_hex"], r["step"], r["before"]["mode"], r["after"]["mode"])
                          for r in rows], [(MODE.hex(), 3, "0644", "0751"),
                                           (MODE.hex(), 4, "0751", "0600")])
        self.assertFalse(self.compare(ignore=True, minimum=2, flags=("--only", ONLY_MODE.decode()),
                                      keep=lambda path: path == ONLY_MODE))

    def test_selection_and_canceled_changes(self):
        rows = self.compare(labels=("alpha", "void", "zulu"), nets=("transient", "restored"),
                            events=("added", "removed"), flags=("--filters-from", "profile"),
                            keep=lambda path: path.startswith(b"sparse/") and path.count(b"/") == 1)
        self.assertNotIn("sparse/hide/x.leaf", [r["path"] for r in rows])
        self.assertTrue(any(r["path"] == 'sparse/quote-"\n.leaf' for r in rows))
        self.assertFalse(self.compare(labels=("idle", "void")))

    def test_gap_window_counts_all_changes_before_event_filter(self):
        rows = self.compare(bounds=(7, 33), nets=("transient",), minimum=3, labels=("alpha",),
                            events=("removed", "added"), flags=("--only", "sparse/**", "--omit",
                            "sparse/hide"), keep=lambda path: path.startswith(b"sparse/")
                            and not path.startswith(b"sparse/hide/"))
        self.assertEqual([(r["step"], r["scan"], r["path_hex"], r["event"]) for r in rows],
                         [(2, 19, w.RAW[1].hex(), "added"), (4, 31, w.RAW[1].hex(), "removed")])
        rows = self.compare(bounds=(3, 31), nets=("restored",), events=("modified",),
                            minimum=3, ignore=True, flags=("--only", w.CONFIG[1].decode()),
                            keep=lambda path: path == w.CONFIG[1])
        self.assertEqual([(r["step"], r["scan"]) for r in rows], [(3, 29)])
        self.assertEqual(rows[0]["before"], h.metadata(h.link(b"preview-\xff")))
        self.assertEqual(rows[0]["after"], h.metadata(h.link(b"other")))

    def test_streaming_transition_detail_needs_destination(self):
        for source in (self.chain, ["--recording", self.folder]):
            self.invoke("history", *source, p.STREAM, "--transitions", status=2)

    def test_empty_and_identity_windows(self):
        for bounds in ((0, 0), (3, 11), (19, 19), (48, p.MAX)):
            self.assertFalse(self.compare(bounds=bounds))
        self.compare(bounds=(19, p.MAX), events=("modified", "replaced"), check=False)


if __name__ == "__main__":
    unittest.main()
