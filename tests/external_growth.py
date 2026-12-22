"""Run python3 -B tests/external_growth.py ./pathquill -v. Synthetic metadata only."""

from pathlib import Path
import stat
import tempfile
import unittest

import growth as g


PREFIXES = ("a", "a-", "a.", "a.-", "a.0", "a0", "a_")
ROOTS = (*PREFIXES, *g.ROOTS)


def collisions():
    before, after = {}, {}
    # Root-level x.bin contributes to '.', which sorts between '-' and '.+'.
    # Buckets close in a different order than their rows should appear.
    names = (b"x.bin", b"!/x.bin", b"-/x.bin", b".+/x.bin", b".0/x.bin", b".dir/x.bin",
             b"node!/x.bin", b"node-/x.bin", b"node./x.bin", b"node/a.bin", b"node/d/x.bin",
             b"node/d!/x.bin", b"node/d/y/x.bin", b"node/d0/x.bin", b"node0/x.bin",
             b'line\n"\\/x.bin', b"\x80/x.bin", "雪/x.bin".encode(), b"\xff/x.bin",
             b"deep/" + b"d/" * 510 + b"\x81/x.bin", b"deep/" + b"d/" * 510 + b"\x80/x.bin")
    keys = [("a", path) for path in names]
    keys.extend((label, b"dir/x.bin") for label in PREFIXES[1:])
    for i, key in enumerate(keys):
        before[key], after[key] = (g.file(14), g.file(5)) if i % 2 else (g.file(5), g.file(14))
    before["a", b"node/z.bin"] = after["a", b"node/z.bin"] = g.file(3)
    # Two late winners displace equal-magnitude early rows when ranking.
    before["a0", b"drop/x.bin"] = g.file(23)
    after["zulu", b"rise/x.bin"] = g.file(23)
    return before, after


class ExternalGrowth(unittest.TestCase):
    invoke = g.Growth.invoke

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pq-external-growth-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.out = self.base / "reports"
        self.out.mkdir()

    def compare(self, a, b, batches, *, check=True, profile=False, **options):
        sources = {"before": g.seal(a, roots=ROOTS), "after": g.seal(b, roots=ROOTS)}
        flags = ["--check"] if check else []
        if profile:
            sources["policy"] = g.line(dict(schema="pathquill.filters.v1",
                                            include=options["only"], exclude=options["omit"]))
            flags.extend(("--filters-from", "policy"))
        for key, flag in (("labels", "--label"), ("only", "--only"), ("omit", "--omit")):
            if not profile or key == "labels":
                for value in options.get(key, ()):
                    flags.extend((flag, value))
        for key, flag in (("depth", "--depth"), ("minimum", "--min-bytes"),
                          ("direction", "--direction"), ("largest", "--largest")):
            if key in options:
                flags.extend((flag, str(options[key])))
        for name, data in sources.items():
            (self.base / name).write_bytes(data)
        rows = g.oracle(a, b, **options)
        expected = b"".join(map(g.line, rows))
        for n in batches:
            with self.subTest(batch=n, flags=flags):
                prior = set(self.out.iterdir())
                dest = self.out / f"growth Δ {len(prior)}"
                self.invoke(["before", f"--chunk-entries={n}", "after", *flags, "--output", dest],
                            status=int(check and bool(rows)))
                self.assertEqual(set(self.out.iterdir()), prior | {dest})
                self.assertEqual(dest.lstat().st_mode, stat.S_IFREG | 0o600)
                self.assertEqual(dest.read_bytes(), expected)
        for name, data in sources.items():
            self.assertEqual((self.base / name).read_bytes(), data)
        return rows

    def test_raw_buckets_and_ties_across_runs(self):
        a, b = collisions()
        rows = self.compare(a, b, (1, 5, 257), depth=512)
        self.assertEqual([r["path"] for r in rows[:5]], ["!", "-", ".", ".+", ".0"])
        self.assertEqual([r["root"] for r in rows].count("a"), 21)
        parent = next(r for r in rows if r["path"] == "node")
        self.assertEqual((parent["files_before"], parent["files_after"]), (2, 2))
        ranked = self.compare(a, b, (1, 7), depth=512, largest=24, check=False)
        self.assertEqual([r["bytes_delta"] for r in ranked[:2]], [-23, 23])
        self.assertEqual(ranked[2:], rows[:22])
        self.assertEqual(ranked[-1]["root"], "a-")
        self.compare(a, b, (3,), depth=0, largest=3)

    def test_filters_before_grouping_and_ranking(self):
        a, b = g.fixed()
        selection = dict(labels=("zulu", "empty", "alpha"), only=g.ALLOW, omit=g.DENY,
                         minimum=12, direction="decrease")
        rows = self.compare(a, b, (1,), **selection)
        self.assertEqual([(r["root"], r["path"]) for r in rows], [("alpha", "old"), ("zulu", "a")])
        self.assertEqual(self.compare(a, b, (1,), profile=True, largest=1, **selection), rows[:1])
        self.compare(b, a, (3,), depth=2, direction="increase", minimum=5, largest=4)

    def test_unsigned_magnitude_and_opposite_signs(self):
        a, b, _ = g.arithmetic()
        # Buckets just above and exactly at INT64_MAX compete with both
        # signs of UINT64_MAX. The independent buckets need no global sum.
        a["alpha", b"mid/a.bin"] = g.file(g.MAX_FILE)
        a["alpha", b"mid/b.bin"] = g.file(1)
        b["alpha", b"low/a.bin"] = g.file(g.MAX_FILE)
        rows = self.compare(a, b, (1, 3), largest=3)
        self.assertEqual([r["bytes_delta"] for r in rows],
                         [-g.MAX_BYTES, g.MAX_BYTES, -g.MAX_FILE - 1])
        self.compare(b, a, (1,), minimum=g.MAX_BYTES)

    def test_empty_input_and_quiet_selections(self):
        self.assertEqual(self.compare({}, {}, (1,)), [])
        a, b = g.fixed()
        self.assertEqual(self.compare(a, b, (5,), labels=("empty",), largest=1), [])
        self.assertEqual(self.compare(a, b, (1,), only=("new/**", "old/**"), depth=0), [])


if __name__ == "__main__":
    unittest.main()
