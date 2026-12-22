"""Run python3 -B tests/external_duplicates.py ./pathquill -v. Synthetic metadata only."""

from collections import Counter
from pathlib import Path
import random
import stat
import tempfile
import unittest

import duplicates as d


SEED = 0x145C
MARKS = (b"\xff", b"\x80", b"\n", b'"\t\\', b"\x03", "雪".encode())
MODES = ("0600", "0644", "0751")


def dispersed():
    rng = random.Random(SEED)
    # Equal sizes in groups 0/1, equal digests in groups 0/2. Every group
    # crosses labels, permissions, prefix order and many external runs.
    signatures = (d.file(b"A" * 17), d.file(b"B" * 17), d.file(b"A" * 17, size=18))
    schedule = [0] * 4097 + [1] * 3073 + [2] * 1025
    rng.shuffle(schedule)
    tree = {}
    for i, group in enumerate(schedule):
        label = ("alpha", "zulu", "omega")[i % 3]
        name = b"pool/" + rng.choice(MARKS) + f"{i:05}.dat".encode()
        tree[label, name] = dict(signatures[group], mode=rng.choice(MODES))
    for i in range(257):
        # Each pair has one member before and one after all large groups.
        tag = f"{i:03}".encode()
        tree["alpha", b"!/" + tag + b".dat"] = d.file(b"pair-" + tag)
        tree["zulu", b"\xfe/" + tag + b".dat"] = d.file(b"pair-" + tag, "0755")
        tree["omega", b"single/" + tag + b".dat"] = d.file(b"solo-" + tag)
    return tree


def tricky():
    tree = d.fixed()
    tree["alpha", b"named/k"] = dict(kind="dir", mode="0755")
    for root, name in (
        ("alpha", b"named/k!\n"), ("alpha", b'named/k."\\'), ("alpha", b"named/k/\xff"),
        ("alpha", "named/k/é".encode()), ("alpha", b"named/k0"), ("omega", b"odd/\x81.dat"),
        ("zulu", b"odd/raw-\xfe.dat"),
    ):
        tree[root, name] = d.file(b"boundary-marker")
    return tree


class ExternalDuplicates(unittest.TestCase):
    invoke = d.Duplicates.invoke

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pq-external-duplicates-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.out = self.base / "reports"
        self.out.mkdir()

    def compare(self, tree, batches, *, labels=(), only=(), omit=(), low=None, high=None,
                profile=False, check=True):
        source = self.base / "source Δ"
        original = d.seal(tree)
        source.write_bytes(original)
        flags = [x for label in labels for x in ("--label", label)]
        if profile:
            policy = dict(schema="pathquill.filters.v1", include=only, exclude=omit)
            (self.base / "profile").write_bytes(d.line(policy))
            flags.extend(("--filters-from", "profile"))
        else:
            for option, values in (("--only", only), ("--omit", omit)):
                for value in values:
                    flags.extend((option, value))
        if low is not None:
            flags.extend(("--min-bytes", str(low)))
        if high is not None:
            flags.append(f"--max-bytes={high}")
        if check:
            flags.append("--check")
        rows, totals = d.expected(tree, labels, only, omit, low if low is not None else 1,
                                  high if high is not None else d.LIMIT)
        status = int(check and bool(rows))
        for summary in (False, True):
            args = [source, *flags]
            if summary:
                args.append("--summary")
            expected = d.line(totals) if summary else b"".join(map(d.line, rows))
            self.invoke(args, status, expected)
            for batch in (None, *batches):
                with self.subTest(summary=summary, batch=batch, flags=flags):
                    prior = set(self.out.iterdir())
                    target = self.out / f"result Δ {len(prior)}"
                    extra = [] if batch is None else [f"--chunk-entries={batch}"]
                    self.invoke(["--output", target, *args, *extra], status)
                    self.assertEqual(set(self.out.iterdir()), prior | {target})
                    self.assertEqual(target.lstat().st_mode, stat.S_IFREG | 0o600)
                    actual = target.read_bytes()
                    if actual != expected:
                        i = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b),
                                 min(len(actual), len(expected)))
                        self.fail(f"byte {i}: {actual[i:i+100]!r} expected {expected[i:i+100]!r}")
        self.assertEqual(source.read_bytes(), original)
        return rows, totals

    def test_large_groups_and_distant_pairs(self):
        rows, totals = self.compare(dispersed(), (97, 257))
        self.assertEqual(Counter(r["copies"] for r in rows),
                         {2: 514, 1025: 1025, 3073: 3073, 4097: 4097})
        self.assertEqual([totals[k] for k in ("files", "groups", "duplicate_paths", "extra_paths")],
                         [8966, 260, 8709, 8449])
        self.assertEqual(totals["extra_bytes"], 7168 * 17 + 1024 * 18 + 257 * 8)

    def test_prefix_order_and_selected_group_counts(self):
        tree = tricky()
        marker = d.file(b"boundary-marker")["sha256"]
        rows, _ = self.compare(tree, (1, 2, 7), low=0)
        self.assertEqual([r["copies"] for r in rows if r["sha256"] == marker], [7] * 7)
        for profile in (False, True):
            rows, _ = self.compare(tree, (3,), labels=("zulu", "empty", "alpha"),
                                   only=("named/**", "odd/**"), omit=("named/k", "odd/?.dat"),
                                   profile=profile, check=not profile)
            self.assertEqual([r["copies"] for r in rows if r["sha256"] == marker], [4] * 4)

    def test_unsigned_totals_and_inclusive_size_bounds(self):
        near = {("alpha", b"first.dat"): d.file(b"big", size=d.BIG),
                ("omega", b"\xff.dat"): d.file(b"big", "0755", size=d.BIG),
                ("zulu", b"tail.dat"): d.file(b"x")}
        _, totals = self.compare(near, (1, 2), high=d.LIMIT)
        self.assertEqual(totals["bytes"], d.LIMIT)
        rows, totals = self.compare(near, (1,), low=d.BIG, high=d.BIG)
        self.assertEqual((len(rows), totals["files"], totals["extra_bytes"]), (2, 2, d.BIG))
        self.compare(near, (3,), low=d.BIG + 1, high=d.LIMIT)
        rows, totals = self.compare(tricky(), (1,), low=0, high=0)
        self.assertEqual((len(rows), totals["extra_bytes"]), (2, 0))

    def test_empty_and_singleton_reports(self):
        self.compare({}, (1, 1_000_000))
        self.compare(tricky(), (3,), labels=("empty",))
        rows, totals = self.compare(tricky(), (1,), only=("src/**",), omit=("**/hidden",))
        self.assertEqual((rows, totals["files"]), ([], 1))

    def test_seeded_sparse_and_mixed_kind_captures(self):
        for i in range(4):
            with self.subTest(seed=hex(SEED + i)):
                tree = d.generated(SEED + i)
                self.compare(tree, (1 + i, 13), low=i % 3, high=8, check=i != 0,
                             labels=("zulu", "alpha") if i % 2 else (),
                             only=("src/**", "odd/**") if i >= 2 else (), omit=("**/hidden",))


if __name__ == "__main__":
    unittest.main()
