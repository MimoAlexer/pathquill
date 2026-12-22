"""Run python3 -B tests/compare_chunks.py ./pathquill -v."""

from collections import Counter
import os
from pathlib import Path
import stat
import tempfile
import unittest

import compare
import stream_moves as oracle


ALL = ((), (), ())
SEEDS = tuple(oracle.FIRST + i for i in (0, 3, 5, 11))
SPARSE = ("--include", "**/*.dat")
PRUNED = ("--filters-from", "sparse.json")
NONE = ("--include", "**/*.absent")


def trees(seed):
    sides = oracle.inventories(seed)
    for side, tree in enumerate(sides):
        for root in ("alpha", "omega"):
            files = tree[root]
            # In raw path order a!, a. and a/child must precede a0, even
            # when a directory's entire contents were visited in one batch.
            files[b"tree/a"] = ("dir", 0o750 if side else 0o700, None)
            files[b"tree/a!.dat"] = oracle.file(b"chmod", 0o600 if side else 0o755)
            files[b"tree/a.\xff.dat"] = ("symlink", 0o777, b"target-\x80" if side else b"other")
            files[b'tree/a/\x02"\\\n.dat'] = ("fifo", 0o600, None) if side else oracle.file(b"regular")
            files[b"tree/a/\x80/deep/\xfe.dat"] = oracle.file(b"after" if side else b"before")
            files[b"tree/a0.dat"] = oracle.file(b"unchanged")
            if not side:
                files[b"tree/a/\xff-removed.dat"] = oracle.file(b"drop only")
            # Witness sorts after both visible endpoints and can be in a
            # different sorted run. A report omission must not erase it.
            files[b"zz-shadow/witness.dat"] = oracle.file(b"guarded move")
            name = b"src/guard-new.dat" if side else b"src/guard-old.dat"
            files[name] = oracle.file(b"guarded move", 0o751 if side else 0o640)
            for path in list(files):
                while b"/" in path:
                    path = path.rsplit(b"/", 1)[0]
                    files.setdefault(path, ("dir", 0o750, None))
    return sides


def install(folder, inventory):
    for label, entries in inventory.items():
        root = folder / label
        root.mkdir(parents=True)
        for raw, (kind, mode, payload) in sorted(entries.items()):
            path = root / os.fsdecode(raw)
            if kind == "symlink":
                os.symlink(payload, os.fsencode(path))
                continue
            if kind == "dir":
                path.mkdir()
            elif kind == "fifo":
                os.mkfifo(path)
            else:
                path.write_bytes(payload)
            path.chmod(mode)


def capture(tree, policy, scan):
    selected = {label: {} for label in tree}
    visits, excluded, sizes = len(tree), 0, []
    for label, entries in tree.items():
        for raw, value in entries.items():
            if policy == PRUNED and raw.split(b"/")[0] == b"zz-shadow":
                excluded += int(raw == b"zz-shadow")
                continue
            visits += int(value[0] == "dir")
            if policy == NONE or (policy and not raw.endswith(b".dat")):
                continue
            selected[label][raw] = value
            if value[0] == "file":
                sizes.append(len(value[2]))
    stats = dict(schema="pathquill.scan.v1", scan=scan, roots=len(tree),
                 entries=sum(map(len, selected.values())), files=len(sizes),
                 hashed_files=len(sizes), bytes_hashed=sum(sizes), cache_hits=0,
                 directories=visits, pruned_dirs=0, excluded=excluded, retries=0)
    return selected, stats


def raw_path(row, field):
    return row[field].encode() if row[field] is not None else bytes.fromhex(row[field + "_hex"])


def reference(left, right, view, moves, ignore, events):
    rows, totals = oracle.reference(left, right, view)
    if not moves:
        # Expand pairs back into ordinary changes, then sort both endpoints.
        expanded = []
        for row in rows:
            if row["event"] != "moved":
                expanded.append(row)
                continue
            for name, kind in (("from_path", "removed"), ("path", "added")):
                expanded.append(dict(schema=row["schema"], root=row["root"],
                    **oracle.raw("path", raw_path(row, name)), event=kind,
                    before=row["before"] if kind == "removed" else None,
                    after=row["after"] if kind == "added" else None))
        rows = sorted(expanded, key=lambda r: (r["root"], raw_path(r, "path")))
    if ignore:
        rows = [r for r in rows if r["event"] != "modified" or
                dict(r["before"], mode=None) != dict(r["after"], mode=None)]
    if events:
        rows = [r for r in rows if r["event"] in events]
    for total in totals:
        counts = Counter(r["event"] for r in rows if r["root"] == total["root"])
        total.update(changes=sum(counts.values()), **{kind: counts[kind] for kind in oracle.KINDS})
    return rows, totals


class CompareChunks(unittest.TestCase):
    cli = compare.Compare.cli
    metrics = compare.Compare.metrics

    def fixture(self, seed):
        temp = tempfile.TemporaryDirectory(prefix="pq-compare-chunks-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.out = self.home / "results"
        self.out.mkdir()
        self.inputs = trees(seed)
        for side, data in zip(("old", "new"), self.inputs):
            install(self.home / side, data)
        profile = dict(schema="pathquill.filters.v1", include=["**/*.dat"], exclude=["zz-shadow"])
        (self.home / "sparse.json").write_bytes(oracle.line(profile))

    def check(self, n, policy, view=ALL, *, reverse=False, jobs=3, moves=True,
              summary=False, ignore=False, events=(), check=True):
        (a, b), (x, y) = self.inputs, ("old", "new")
        if reverse:
            a, b, x, y = b, a, y, x
        left, s1 = capture(a, policy, 1)
        right, s2 = capture(b, policy, 2)
        rows, totals = reference(left, right, view, moves, ignore, events)
        report = [flag for flag, active in (("--moves", moves), ("--summary", summary),
                  ("--ignore-mode", ignore), ("--check", check)) if active]
        for flag, values in zip(("--label", "--only", "--omit", "--event"), (*view, events)):
            for value in values:
                report += [flag, value]
        status = int(check and bool(rows))
        expected = b"".join(map(oracle.line, totals if summary else rows))
        if policy == SPARSE:
            for name, inventory in (("a", left), ("b", right)):
                (self.home / name).write_bytes(oracle.snapshot(inventory))
            self.cli("diff", "a", "b", *report, expected=expected, status=status)
        bindings = []
        for l, r in zip(oracle.ROOTS, reversed(oracle.ROOTS)):
            bindings += [f"--right={r}={y}/{r}", "--left", f"{l}={x}/{l}"]
        limits = ("--limit-entries=0", "--limit-bytes=0") if policy == NONE else ()
        prior = set(self.out.iterdir())
        target = self.out / f"report Δ-{len(prior)}"
        err = self.cli("compare", *bindings, *policy, *report, *limits, "--stats",
                       "--jobs", str(jobs), "--output", target, "--chunk-entries", str(n),
                       status=status, mask=0o777 if reverse else 0)
        self.metrics(err, [s1, s2])
        self.assertEqual(set(self.out.iterdir()), prior | {target})
        self.assertEqual(target.lstat().st_mode, stat.S_IFREG | 0o600)
        self.assertEqual(target.read_bytes(), expected)
        return rows

    def test_seeded_forward_reverse_and_summary_views(self):
        for seed in SEEDS:
            with self.subTest(seed=hex(seed)):
                self.fixture(seed)
                self.check(1, (), jobs=1, moves=False)
                self.check(3, SPARSE, jobs=4)
                self.check(7, SPARSE, oracle.selection(seed), reverse=True, summary=True)
                view = (("empty", "alpha"), ("tree/**", "src/**"), ("src/private",))
                self.check(31, (), view, reverse=True, summary=True, ignore=True,
                           events=("modified", "moved", "replaced"), check=False)

    def test_witness_in_another_batch_and_one_visible_endpoint(self):
        self.fixture(SEEDS[-1])
        view = ((), ("src/guard-*",), ("zz-shadow",))
        self.assertFalse(self.check(1, SPARSE, view, events=("moved",)))
        rows = self.check(2, PRUNED, view, events=("moved",))
        self.assertEqual([r["root"] for r in rows], ["alpha", "omega"])
        boundary = (("omega",), ("src/guard-new.dat",), ())
        rows = self.check(1, PRUNED, boundary)
        self.assertEqual([r["event"] for r in rows], ["added"])

    def test_no_captured_rows_even_with_zero_budgets(self):
        self.fixture(SEEDS[1])
        self.assertFalse(self.check(1, NONE))
        self.assertFalse(self.check(1_000_000, NONE, reverse=True, summary=True))


if __name__ == "__main__":
    unittest.main()
