"""Run python3 -B tests/history_rank.py ./pathquill -v. Generated metadata only."""

from bisect import bisect_right
import unittest

import history_filter as f


h, p, w = f.h, f.p, f.w
SCANS = (*w.SCANS, 51, 57, 61, 79, 83, 125, 130, p.MAX - 1, p.MAX)
TIES = tuple(b"sparse/top-" + s + b".leaf" for s in (b'!\n"', b"z", b"\x80", "雪".encode(), b"\xff"))
NESTED = b"sparse/top.hidden/item.leaf"
WINNER = ("zulu", b"\xff.leaf")


def timeline():
    series = f.timeline()
    last = series[-1]
    series.extend(last.copy() for _ in range(len(SCANS) + 1 - len(series)))
    plain, chmod = h.file(b"value"), h.file(b"value", 0o700)

    def alternate(key, changes, other=chmod):
        for i, tree in enumerate(series):
            # The second transition is an identity across the entire inventory.
            n = min(changes, i - int(i >= 2))
            tree[key] = (plain, other)[n % 2]

    # The last key in the last label displaces earlier candidates. A global
    # limit can also cut through a tie within a label or across two labels.
    alternate(WINNER, 14)
    alternate(("alpha", NESTED), 13)
    alternate(("zulu", NESTED), 12)
    for root in ("alpha", "zulu"):
        for path in TIES:
            other = h.link(b"raw-\xfe") if (root, path) == ("zulu", TIES[-1]) else chmod
            alternate((root, path), 11, other)
    alternate(("alpha", b"other/item.leaf"), 9)
    alternate(("zulu", b"other/item.leaf"), 10)
    return series


def key(row):
    path = row["path"].encode() if row["path"] is not None else bytes.fromhex(row["path_hex"])
    return row["root"], path


def rank(series, limit, labels, keep, nets, minimum):
    rows, _ = f.expected(series, labels, keep)
    eligible = [r for r in rows if (not nets or r["net"] in nets)
                and r["changes"] >= (minimum or 1)]
    return sorted(eligible, key=lambda r: (-r["changes"], key(r)))[:limit]


class HistoryRank(unittest.TestCase):
    invoke = p.ThroughScan.invoke
    save = p.ThroughScan.save
    recording = p.ThroughScan.recording

    def setUp(self):
        p.ThroughScan.setUp(self)
        self.series = timeline()
        self.folder = self.recording(158, self.series, SCANS)
        self.snapshots = [self.base / f"inventory {i}" for i in range(len(self.series))]
        for path, state in zip(self.snapshots, self.series):
            path.write_bytes(p.f.snapshot(state)[0])
        self.chain = [self.snapshots[0]]
        for scan in SCANS:
            self.chain.extend(("--step", self.folder / f"step-{scan:020d}.delta"))

    def compare(self, limit, *, nets=(), minimum=None, bounds=None, labels=h.ROOTS,
                flags=(), keep=lambda path: True, check=True):
        opts = ["--most-changed", str(limit), *flags]
        if labels != h.ROOTS:
            for label in reversed(labels):
                opts.extend(("--label", label))
        for name in nets:
            opts.extend(("--net", name))
        if minimum is not None:
            opts.append(f"--min-changes={minimum}")
        if check:
            opts.append("--check")

        series = self.series
        recorded = ["--recording", self.folder]
        sources = [("recording", recorded)]
        if bounds is None:
            sources.extend((("snapshots", self.snapshots), ("steps", self.chain)))
        else:
            a, b = bounds
            series = series[bisect_right(SCANS, a):bisect_right(SCANS, b) + 1]
            recorded.extend(("--after-scan", str(a), "--through-scan", str(b)))
        rows = rank(series, limit, labels, keep, nets, minimum)
        data = b"".join(map(h.line, rows))
        status = int(check and bool(rows))
        for source, inputs in sources:
            with self.subTest(source=source, options=opts, bounds=bounds):
                args = ("history", *inputs, *opts)
                self.assertEqual(self.invoke(*args, status=status), data)
                self.save(*args, "--chunk-entries", "3", status=status, data=data)
                if source == "snapshots":
                    self.save(*args, "--chunk-entries=1", status=status, data=data)
                else:
                    self.assertEqual(self.invoke(*args, p.STREAM, status=status), data)
                    self.save(*args, p.STREAM, status=status, data=data)
                    self.save(*args, p.STREAM, "--chunk-entries=1", status=status, data=data)
        return rows

    def test_global_order_and_tie_boundaries(self):
        self.assertEqual([key(r) for r in self.compare(1)], [WINNER])
        ties = [(root, path) for root in ("alpha", "zulu") for path in TIES]
        for limit in (7, 10):
            rows = self.compare(limit)
            self.assertEqual([r["changes"] for r in rows], [14, 13, 12] + [11] * (limit - 3))
            self.assertEqual([key(r) for r in rows[3:]], ties[:limit - 3])
        rows = self.compare(1_000_000, check=False)
        self.assertEqual([r["changes"] for r in rows[13:15]], [10, 9])
        self.assertEqual(rows[0]["net"], "restored")

    def test_filter_whole_histories_before_limiting(self):
        rows = self.compare(3, nets=("added", "removed", "replaced"), minimum=2)
        self.assertEqual([key(r) for r in rows], [("zulu", TIES[-1]),
                         ("alpha", b"sparse/gone.leaf"), ("alpha", f.SWITCH)])
        rows = self.compare(3, labels=("void", "zulu"), flags=("--filters-from", "profile"),
                            keep=lambda name: name.startswith(b"sparse/") and name.count(b"/") == 1)
        self.assertEqual([key(r) for r in rows], [("zulu", name) for name in TIES[:3]])
        rows = self.compare(2, nets=("transient", "restored"), minimum=3,
                            flags=("--only", "sparse/**", "--omit", "sparse/top.hidden"),
                            keep=lambda name: name.startswith(b"sparse/") and name != NESTED)
        self.assertEqual([key(r) for r in rows], [w.CONFIG, w.RAW])
        self.assertFalse(self.compare(5, minimum=15))

    def test_window_scores_and_ordinals(self):
        rows = self.compare(2, bounds=(7, 33), nets=("transient", "restored"), minimum=3)
        self.assertEqual([(key(r), r["first_step"], r["last_step"], r["changes"]) for r in rows],
                         [(w.CONFIG, 2, 4, 3), (w.RAW, 2, 4, 3)])
        rows = self.compare(2, bounds=(p.MAX - 3, p.MAX))
        self.assertEqual([(key(r), r["changes"]) for r in rows], [(WINNER, 2), (("alpha", NESTED), 1)])
        for bounds in ((3, 11), (19, 19)):
            self.assertFalse(self.compare(1, bounds=bounds))

    def test_limits_and_incompatible_views(self):
        inputs = self.snapshots[:2]
        rank_one = ("--most-changed", "1")
        dest = self.out / "never"
        save = ("--output", dest)
        cases = [("--most-changed", n) for n in ("0", "-1", "1000001", "1x")]
        cases += [(*rank_one, mode) for mode in ("--summary", "--by-step", "--transitions")]
        cases += [(*rank_one, "--chunk-entries", "1"), ("--chunk-entries", "1", *save)]
        cases += [(*rank_one, "--chunk-entries", n, *save) for n in ("0", "1000001")]
        for args in cases:
            with self.subTest(args=args):
                self.invoke("history", *inputs, *args, status=2)
                self.assertEqual(list(self.out.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
