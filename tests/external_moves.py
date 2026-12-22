"""Run python3 -B tests/external_moves.py ./pathquill -v. No live roots."""

from collections import Counter
from pathlib import Path
import random
import stat
import tempfile
import unittest

import compare_chunks as model


wire = model.oracle
SEED = 0x144A
VISIBLE = (("omega", "empty", "alpha"), ("pool/**",), ("pool/!hidden", "pool/zz-hidden"))
MARKS = (b"\x01", b"\xff", b"\x80", b'"\t|\r\n\\', b" =:", "雪\u2028".encode())


def crossings(seed):
    rng = random.Random(seed)
    left, right = ({root: {} for root in wire.ROOTS} for _ in range(2))
    for label in ("alpha", "omega"):
        a, b = left[label], right[label]
        # Equal payloads across labels, independent eligibility within each.
        # Half the candidates move from an early prefix to a late prefix.
        order = list(range(48))
        rng.shuffle(order)
        for i, j in enumerate(order):
            payload = b"key:" + i.to_bytes(3, "big")
            src = b"pool/a/" + rng.choice(MARKS) + f"src-{i:02}.dat".encode()
            dst = b"pool/y/" + rng.choice(MARKS) + f"dst-{j:02}.dat".encode()
            if i % 8 >= 4:
                src, dst = dst, src
            a[src], b[dst] = wire.file(payload, 0o600), wire.file(payload, 0o751)
            # A persistent hidden path repeats the key on both sides, the
            # left only, or the right only. Only indices divisible by 4 move.
            if i % 4:
                prefix = b"pool/!hidden/" if i % 2 else b"pool/zz-hidden/"
                witness = prefix + f"dup-{i}.dat".encode()
                a[witness] = wire.file(payload if i % 4 != 3 else b"other")
                b[witness] = wire.file(payload if i % 4 != 2 else b"other")
        # Delimiters and raw-byte ordering around an explicitly saved parent.
        a[b"pivot.dat"] = b[b"pivot.dat"] = ("dir", 0o750, None)
        for i, key in enumerate((b"pivot.dat!.dat", b"pivot.dat-.dat", b"pivot.dat/\xff.dat",
                                 b"pivot.dat0.dat", b"pivot.dat/\x80.dat")):
            content = f"between-{i}".encode()
            a[b'source/\t"\\|' + bytes([65 + i]) + b".dat"] = wire.file(content)
            b[key] = wire.file(content)
        # An occupied destination and a surviving retyped source are not moves.
        a[b"taken.dat"], a[b"occupied.dat"] = wire.file(b"taken"), wire.file(b"old")
        b[b"occupied.dat"] = wire.file(b"taken")
        a[b"retyped.dat"] = b[b"copy.dat"] = wire.file(b"retyped")
        b[b"retyped.dat"] = ("symlink", 0o777, b"missing-\xff")
        a[b"chmod.dat"], b[b"chmod.dat"] = wire.file(b"mode"), wire.file(b"mode", 0o755)
    return left, right


class ExternalMoves(unittest.TestCase):
    cli = model.compare.Compare.cli

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-external-moves-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.out = self.home / "saved"
        self.out.mkdir()

    def load(self, sides):
        self.sides = sides
        for name, tree in zip(("before", "after"), sides):
            (self.home / name).write_bytes(wire.snapshot(tree))

    def exercise(self, chunks, view=model.ALL, *, reverse=False, summary=False,
                 ignore=False, events=(), check=True):
        left, right = self.sides[::-1] if reverse else self.sides
        rows, totals = model.reference(left, right, view, True, ignore, events)
        flags = ["--moves"]
        for name, active in (("--check", check), ("--summary", summary), ("--ignore-mode", ignore)):
            if active:
                flags.append(name)
        for name, values in zip(("--label", "--only", "--omit", "--event"), (*view, events)):
            for value in values:
                flags.extend((name, value))
        paths = ("after", "before") if reverse else ("before", "after")
        data = b"".join(map(wire.line, totals if summary else rows))
        status = int(check and bool(rows))
        self.cli("diff", *paths, *flags, expected=data, status=status)
        for n in chunks:
            with self.subTest(chunk=n, flags=flags):
                prior = set(self.out.iterdir())
                dest = self.out / f"changes Δ {len(prior)}"
                self.cli("diff", f"--chunk-entries={n}", *paths, *flags, "--output", dest,
                         status=status, mask=0o777 if reverse else 0)
                self.assertEqual(set(self.out.iterdir()), prior | {dest})
                self.assertEqual(dest.lstat().st_mode, stat.S_IFREG | 0o600)
                self.assertEqual(dest.read_bytes(), data)
        return rows

    def test_cross_run_candidates_and_early_or_late_witnesses(self):
        self.load(crossings(SEED))
        rows = self.exercise((1, 3, 11, 1_000_000), VISIBLE, events=("moved",), ignore=True)
        self.assertEqual(Counter(r["root"] for r in rows), {"alpha": 12, "omega": 12})
        self.assertEqual({(r["before"]["mode"], r["after"]["mode"]) for r in rows},
                         {("0600", "0751")})
        self.assertTrue(any(r["path"] is None or r["from_path"] is None for r in rows))
        rows = self.exercise((2, 17), VISIBLE, summary=True, events=("added", "removed"))
        self.assertEqual(Counter(r["event"] for r in rows), {"added": 72, "removed": 72})
        self.exercise((1, 7), reverse=True, ignore=True)
        self.exercise((5,), reverse=True, summary=True, check=False)

    def test_single_endpoint_and_occupied_addresses(self):
        self.load(crossings(SEED + 1))
        boundary = (("alpha",), ("pool/a/**",), ())
        rows = self.exercise((1, 13), boundary)
        self.assertEqual(Counter(r["event"] for r in rows), {"added": 24, "removed": 24})
        self.assertFalse(self.exercise((3,), boundary, events=("moved",)))
        taken = (("omega",), ("occupied.dat", "taken.dat", "retyped.dat", "copy.dat"), ())
        rows = self.exercise((1,), taken, ignore=True)
        self.assertEqual(Counter(r["event"] for r in rows),
                         {"added": 1, "removed": 1, "modified": 1, "replaced": 1})

    def test_seeded_sparse_contests_and_filtered_summaries(self):
        for offset in (0, 1, 2, 3, 4, 7, 11, 14):
            seed = wire.FIRST + offset
            with self.subTest(seed=hex(seed)):
                self.load(wire.inventories(seed))
                self.exercise((1 + offset % 3,), reverse=bool(offset % 2), ignore=bool(offset % 3))
                self.exercise((7,), wire.selection(seed), reverse=not offset % 2, summary=True,
                              ignore=True, events=("moved", "modified", "replaced"))

    def test_moves_and_private_output_are_required(self):
        self.load(wire.inventories(wire.FIRST + 4))
        for flags in (("--chunk-entries", "2", "--moves"),
                      ("--chunk-entries", "2", "--output", "saved/no"),
                      ("--chunk-entries=0", "--moves", "--output", "saved/no"),
                      ("--chunk-entries=1000001", "--moves", "--output", "saved/no")):
            with self.subTest(flags=flags):
                err = self.cli("diff", "before", "after", *flags, status=2)
                self.assertTrue(err)
                self.assertEqual(list(self.out.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
