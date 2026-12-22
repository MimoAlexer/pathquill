"""Run python3 -B tests/history_filter.py ./pathquill -v. Synthetic history only."""

from bisect import bisect_right
import unittest

import history_window as w
from stream_history import expected


p, h = w.p, w.h
SWITCH = b"sparse/switch-\xff.leaf"


def timeline():
    states = [tree.copy() for tree in w.timeline()]
    old, new, link = h.file(b"old"), h.file(b"longer"), h.link(b"dest-\x80")
    # Two identical raw paths in different labels have different net classes.
    # Removal followed by creation can produce a net replacement or edit even
    # when no individual step reports a replacement or modification.
    extra = {
        ("alpha", SWITCH): (old, None, None, None, None, link, link),
        ("zulu", SWITCH): (old, old, old, new, old, old, old),
        ("alpha", b"sparse/gone.leaf"): (old, old, old, new, None, None, None),
        ("alpha", b"sparse/revise.leaf"): (old, old, old, None, new, new, new),
        ("zulu", b"sparse/new.leaf"): (None, None, None, old, new, new, new),
        ("zulu", b"sparse/quick.leaf"): (None, old, old, old, old, old, old),
        ("zulu", b"sparse/short.leaf"): (None, None, None, old, None, None, None),
        ("alpha", b"sparse/hide/x.leaf"): (None, None, None, old, None, None, None),
    }
    for path, values in extra.items():
        for tree, value in zip(states, values):
            if value is not None:
                tree[path] = value
    return states


def project(states, labels, keep, nets, minimum):
    candidates, _ = expected(states, labels, keep)
    matches = [r for r in candidates if (not nets or r["net"] in nets)
               and r["changes"] >= (minimum or 1)]
    keys = {(r["root"], r["path"].encode() if r["path"] is not None else bytes.fromhex(r["path_hex"]))
            for r in matches}
    # Replay the complete lifetimes of the selected keys. Keep empty observations.
    return [{k: v for k, v in tree.items() if k in keys} for tree in states]


class HistoryFilter(unittest.TestCase):
    invoke = p.ThroughScan.invoke
    save = p.ThroughScan.save
    recording = p.ThroughScan.recording

    def setUp(self):
        p.ThroughScan.setUp(self)
        self.series = timeline()
        self.folder = self.recording(152, self.series, w.SCANS)
        self.snapshots = [self.base / f"state {index}" for index in range(len(self.series))]
        for path, state in zip(self.snapshots, self.series):
            path.write_bytes(p.f.snapshot(state)[0])
        self.chain = [self.snapshots[0]]
        for scan in w.SCANS:
            self.chain.extend(("--step", self.folder / f"step-{scan:020d}.delta"))

    def compare(self, *nets, minimum=None, bounds=None, labels=h.ROOTS, flags=(),
                keep=lambda path: True, check=True):
        opts = list(flags)
        for name in nets:
            opts.extend(("--net", name))
        if minimum is not None:
            opts.append(f"--min-changes={minimum}")
        if check:
            opts.append("--check")
        if labels != h.ROOTS:
            for label in reversed(labels):
                opts.extend(("--label", label))

        states, scans = self.series, None
        if bounds is None:
            modes = (("snapshots", self.snapshots), ("steps", self.chain),
                     ("stream", [p.STREAM, *self.chain]))
        else:
            a, b = bounds
            first, last = bisect_right(w.SCANS, a), bisect_right(w.SCANS, b)
            states, scans = states[first:last + 1], w.SCANS[first:last]
            args = ["--recording", self.folder, "--after-scan", str(a), "--through-scan", str(b)]
            modes = (("recording", args), ("stream", [p.STREAM, *args]))

        view = project(states, labels, keep, nets, minimum)
        detail, totals = expected(view, labels, lambda path: True)
        steps = p.model.reference(view, labels, scans=scans)
        status = int(check and bool(detail))
        for mode, inputs in modes:
            for extra, rows in (((), detail), (("--summary",), totals), (("--by-step",), steps)):
                with self.subTest(mode=mode, flags=opts, bounds=bounds, extra=extra):
                    data = b"".join(map(h.line, rows))
                    args = ("history", *opts, *inputs, *extra)
                    if (mode == "stream" and not extra) or (mode == "steps" and extra == ("--summary",)):
                        self.save(*args, data=data, status=status)
                    else:
                        self.assertEqual(self.invoke(*args, status=status), data)
        return detail, totals, steps

    def test_net_replacement_keeps_original_operations(self):
        rows, totals, steps = self.compare("replaced")
        self.assertEqual([(r["root"], r["path_hex"], r["changes"]) for r in rows],
                         [("alpha", SWITCH.hex(), 2)])
        first = totals[0]
        self.assertEqual((first["added"], first["removed"], first["replaced"]), (1, 1, 0))
        self.assertEqual([(r["step"], r["removed"], r["added"], r["bytes_delta"])
                          for r in steps if r["changes"]], [(1, 1, 0, -3), (5, 0, 1, 0)])

    def test_union_intersects_inclusive_threshold(self):
        rows, _, _ = self.compare("added", "removed", "modified", "added", minimum=2)
        self.assertEqual([(r["net"], r["changes"]) for r in rows],
                         [("removed", 2), ("modified", 2), ("added", 2)])
        self.assertEqual(rows[1]["modified"], 0)
        rows, _, _ = self.compare(minimum=5, check=False)
        self.assertEqual([(r["net"], r["changes"]) for r in rows], [("restored", 5)] * 2)

    def test_window_reclassifies_endpoints_and_restarts_counts(self):
        rows, _, _ = self.compare("modified", "removed", minimum=4, bounds=(0, 31))
        self.assertEqual([r["net"] for r in rows], ["modified", "removed"])
        rows, totals, steps = self.compare("restored", "transient", minimum=3, bounds=(3, 31))
        self.assertEqual([(r["net"], r["first_step"], r["last_step"]) for r in rows],
                         [("restored", 2, 4), ("transient", 2, 4)])
        self.assertEqual([r["snapshots"] for r in totals], [5] * 4)
        self.assertEqual([(r["scan"], r["changes"]) for r in steps if r["root"] == "alpha"],
                         [(11, 0), (19, 2), (29, 2), (31, 2)])
        self.assertEqual(sum(r["net_changes"] for r in totals), 0)

    def test_selected_transient_and_quiet_windows(self):
        rows, totals, _ = self.compare("transient", minimum=2, bounds=(7, 33),
                                      labels=("alpha", "void"), flags=("--only", "sparse/**",
                                      "--omit", "sparse/hide"), keep=lambda p: p.startswith(b"sparse/")
                                      and not p.startswith(b"sparse/hide/"))
        self.assertEqual([r["path_hex"] for r in rows], [w.RAW[1].hex()])
        self.assertEqual([r["changes"] for r in totals], [3, 0])
        for bounds, size in ((None, 7), ((3, 31), 5), ((19, 19), 1)):
            rows, totals, steps = self.compare("added", minimum=3, bounds=bounds)
            self.assertFalse(rows)
            self.assertEqual([r["snapshots"] for r in totals], [size] * 4)
            self.assertEqual([r["changes"] for r in steps], [0] * ((size - 1) * 4))


if __name__ == "__main__":
    unittest.main()
