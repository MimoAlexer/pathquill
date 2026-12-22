"""Run python3 -B tests/history_window.py ./pathquill -v. Synthetic recordings only."""

from bisect import bisect_right
import json
import unittest

import seal
import through_scan as p
from stream_history import expected


h = p.h
SCANS = (3, 11, 19, 29, 31, 47)
CONFIG = ("alpha", b"sparse/channel.leaf")
RAW = ("alpha", b"sparse/raw-\x80.leaf")
PREFIX = ("zulu", b"sparse/prefix.leaf")


def timeline():
    # At scan 3 the raw path disappears and the channel changes. Relative to
    # this new start, later edits restore the channel and the raw path is transient.
    quiet = {("idle", b"still.leaf"): h.file(b"fixed")}
    base = {**quiet, CONFIG: h.file(b"old"), RAW: h.file(b"original")}
    hold = {**quiet, CONFIG: h.file(b"hold"), PREFIX: h.file(b"prefix only")}
    preview = {**hold, CONFIG: h.link(b"preview-\xff"), RAW: h.file(b"test")}
    edit = {**hold, CONFIG: h.link(b"other"), RAW: h.link(b"test")}
    return base, hold, hold, preview, edit, hold, base


def model(states, scans, after, through, labels, keep):
    # Include exactly one starting observation, even if there are no transitions.
    first = bisect_right(scans, after)
    stop = bisect_right(scans, through)
    observations = states[first:stop + 1]
    detail, totals = expected(observations, labels, keep)
    steps = p.model.reference(observations, labels, keep, scans[first:stop])
    return detail, totals, steps


class HistoryWindow(unittest.TestCase):
    setUp = p.ThroughScan.setUp
    recording = p.ThroughScan.recording
    invoke = p.ThroughScan.invoke
    save = p.ThroughScan.save

    def load(self, states=None, scans=SCANS):
        self.series = timeline() if states is None else states
        self.scans = scans
        self.folder = self.recording(151, self.series, scans)

    def compare(self, after, through=None, *, labels=h.ROOTS, keep=lambda path: True,
                flags=(), check=True, sealed=True):
        end = p.MAX if through is None else through
        detail, totals, steps = model(self.series, self.scans, after, end, labels, keep)
        args = ["--recording", self.folder, *flags]
        if labels != h.ROOTS:
            for label in reversed(labels):
                args.extend(("--label", label))
        if through is not None:
            args.extend(("--through-scan", str(through)))
        if check:
            args.append("--check")
        if sealed:
            proof = self.base / "prefix.seal"
            proof.write_bytes(seal.seal_bytes(self.folder, end))
            self.assertEqual(json.loads(proof.read_bytes())["deltas"], sum(s <= end for s in self.scans))
            args.extend(("--expect-seal", proof))
        status = int(check and bool(detail))
        ordinary = [*args, "--after-scan", str(after)]
        stream = [f"--after-scan={after}", p.STREAM, *args]
        # Streamed per-path details require private output. Exercise both
        # publication paths and the two stdout-capable aggregate formats.
        for mode, rows in (((), detail), (("--summary",), totals), (("--by-step",), steps)):
            data = b"".join(map(h.line, rows))
            with self.subTest(after=after, through=through, mode=mode, flags=flags):
                direct, saved = (stream, ordinary) if mode == ("--summary",) else (ordinary, stream)
                self.assertEqual(self.invoke("history", *direct, *mode, status=status), data)
                self.save("history", *saved, *mode, data=data, status=status)
        return detail, totals, steps

    def test_local_endpoints_after_prefix_change_and_identity(self):
        self.load()
        whole, _, _ = self.compare(0, 31)
        self.assertEqual([r["net"] for r in whole], ["modified", "removed", "added"])
        rows, totals, steps = self.compare(3, 31)
        self.assertEqual([(r["net"], r["first_step"], r["last_step"], r["changes"]) for r in rows],
                         [("restored", 2, 4, 3), ("transient", 2, 4, 3)])
        self.assertEqual(rows[0]["before"], h.metadata(h.file(b"hold")))
        self.assertEqual(rows[1]["path_hex"], RAW[1].hex())
        self.assertTrue(all(t["snapshots"] == 5 and t["net_changes"] == 0 for t in totals))
        self.assertEqual([(s["step"], s["scan"], s["changes"]) for s in steps if s["root"] == "alpha"],
                         [(1, 11, 0), (2, 19, 2), (3, 29, 2), (4, 31, 2)])
        # Both bounds fall between saved scans. The first state is the preview.
        rows, _, _ = self.compare(22, 45, check=False, sealed=False)
        self.assertEqual([r["net"] for r in rows], ["replaced", "removed"])
        self.assertEqual(rows[0]["before"], h.metadata(h.link(b"preview-\xff")))

    def test_selected_quiet_roots_and_hidden_transitions(self):
        self.load()
        rows, totals, steps = self.compare(3, 31, labels=("void", "zulu"))
        self.assertFalse(rows)
        self.assertEqual([r["snapshots"] for r in totals], [5, 5])
        self.assertEqual([r["changes"] for r in steps], [0] * 8)
        rows, _, _ = self.compare(11, labels=("alpha", "void"), flags=("--only", "sparse/raw-?.leaf"),
                                  keep=lambda path: path == RAW[1])
        self.assertEqual([(r["net"], r["last_step"]) for r in rows], [("added", 4)])

    def test_identities_equal_bounds_and_past_last_poll(self):
        self.load()
        for a, b, observations in ((3, 11, 2), (19, 19, 1), (72, None, 1)):
            rows, totals, steps = self.compare(a, b)
            self.assertFalse(rows)
            self.assertEqual([r["snapshots"] for r in totals], [observations] * len(h.ROOTS))
            self.assertEqual(len(steps), (observations - 1) * len(h.ROOTS))

    def test_seeded_sparse_selection_and_uint64_scans(self):
        self.load(p.timeline(151), p.SCANS)
        opts = dict(labels=p.LABELS, keep=p.visible,
                    flags=("--only", "sparse/**", "--only", "tree/branch.extra",
                           "--omit", "sparse/item-0.leaf"))
        for a, b, scan in ((1 << 63, p.MAX - 1, (1 << 63) + 5), (p.MAX - 1, p.MAX, p.MAX)):
            rows, _, steps = self.compare(a, b, **opts)
            self.assertTrue(rows)
            self.assertEqual([(r["step"], r["scan"]) for r in steps], [(1, scan)] * len(p.LABELS))
        self.assertFalse(self.compare(p.MAX, **opts)[2])


if __name__ == "__main__":
    unittest.main()
