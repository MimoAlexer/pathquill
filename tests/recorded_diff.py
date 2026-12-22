"""Run python3 -B tests/recorded_diff.py ./pathquill -v. Synthetic recordings only."""

from bisect import bisect_right
from collections import Counter
import json
from pathlib import Path
import stat
import tempfile
import unittest

import compare_chunks as model  # Supplies CLI, independent move oracle and event projections.
import chain


wire = model.oracle
MAX = (1 << 64) - 1
DRAIN = (1 << 63) + 5
SCANS = (3, 19, 47, 90, DRAIN, MAX)
PUBLIC = (("omega", "empty", "alpha"), ("src/**",), ("src/hidden",))
SRC, DST = b"src/old-\xff.dat", b"src/new-\x80.dat"


def blank():
    return {label: {} for label in wire.ROOTS}


def timeline():
    prefix, left, right = blank(), blank(), blank()
    for state in (prefix, left, right):
        state["idle"][b"stable.dat"] = wire.file(b"same")
    prefix["alpha"][b"!prefix.dat"] = wire.file(b"prefix only")
    for root in ("alpha", "omega"):
        a, b = left[root], right[root]
        # The same payloads in another label must not affect uniqueness.
        for tag in (b"left", b"right", b"both", b"middle"):
            old = SRC if tag == b"middle" else b"src/old-" + tag + b".dat"
            new = DST if tag == b"middle" else b"src/new-" + tag + b".dat"
            a[old], b[new] = wire.file(tag, 0o600), wire.file(tag, 0o755)
            if root == "alpha":
                witness = b"src/hidden/" + tag + b".dat"
                if tag in (b"left", b"both"):
                    a[witness] = wire.file(tag)
                if tag in (b"right", b"both"):
                    b[witness] = wire.file(tag)
        a[b"src/mode.dat"], b[b"src/mode.dat"] = wire.file(b"pin"), wire.file(b"pin", 0o751)
        a[b"src/edit.dat"], b[b"src/edit.dat"] = wire.file(b"old"), wire.file(b"updated", 0o600)
        a[b"src/node.dat"] = ("dir", 0o750, None)
        a[b"src/node.dat/child.dat"] = wire.file(b"gone with parent")
        b[b"src/node.dat"] = ("symlink", 0o777, b"missing-\xfe")
        a[b"src/node.dat!.dat"] = b[b"src/node.dat!.dat"] = wire.file(b"between")
    left["omega"][b"\xff-last.dat"] = wire.file(b"drop the last key")
    right["omega"][b"\xfe-last.dat"] = wire.file(b"new tail")
    middle = {root: entries.copy() for root, entries in left.items()}
    # A duplicate and an occupied destination exist only between the endpoints.
    middle["alpha"][b"src/hidden/middle.dat"] = wire.file(b"middle")
    middle["alpha"][DST] = ("symlink", 0o777, b"midpoint")
    middle["omega"][b'src/tmp\n"\\.dat'] = wire.file(b"transient")
    return prefix, left, left, middle, right, blank(), left


def metadata(tree):
    return {(root, path): wire.fields(entry) for root, items in tree.items()
            for path, entry in items.items()}


class RecordedDiff(unittest.TestCase):
    cli = model.compare.Compare.cli

    def load(self, states, scans=SCANS):
        tmp = tempfile.TemporaryDirectory(prefix="pq-recorded-diff-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.out, self.folder = self.home / "results", self.home / "session Δ"
        self.out.mkdir()
        self.folder.mkdir()
        self.states, self.scans = states, scans
        self.assertEqual(len(states), len(scans) + 1)
        self.snapshots = []
        digests = []
        for index, state in enumerate(states):
            data = wire.snapshot(state)
            digests.append(json.loads(data.split(b"\n", 1)[0])["sha256"])
            path = self.home / f"endpoint {index}"
            path.write_bytes(data)
            self.snapshots.append(path)
        members = {"base.pq": self.snapshots[0].read_bytes()}
        for j, scan in enumerate(scans):
            members[f"step-{scan:020d}.delta"] = chain.patch(
                metadata(states[j]), metadata(states[j + 1]), base=digests[j], target=digests[j + 1])
        for name in reversed(members):
            (self.folder / name).write_bytes(members[name])

        def unchanged(folder):
            self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, members)
        self.addCleanup(unchanged, self.folder)

    def compare(self, a=None, b=None, *, view=model.ALL, moves=False, ignore=False,
                events=(), summary=False, check=True, profile=False, chunk=1):
        i = bisect_right(self.scans, 0 if a is None else a)
        j = bisect_right(self.scans, MAX if b is None else b)
        rows, totals = model.reference(self.states[i], self.states[j], view, moves, ignore, events)
        data = b"".join(map(wire.line, totals if summary else rows))
        status = int(check and bool(rows))
        flags = [name for name, on in (("--check", check), ("--summary", summary),
                 ("--moves", moves), ("--ignore-mode", ignore)) if on]
        labels, only, omit = view
        if profile:
            policy = dict(schema="pathquill.filters.v1", include=only, exclude=omit)
            (self.home / "profile").write_bytes(wire.line(policy))
            flags.extend(("--filters-from", "profile"))
            only = omit = ()
        for opt, choices in (("--label", labels), ("--only", only), ("--omit", omit), ("--event", events)):
            for value in choices:
                flags.extend((opt, value))
        # The direct snapshot comparison and every recording variant must
        # independently agree with the model, including a quiet --check.
        self.cli("diff", self.snapshots[i], self.snapshots[j], *flags, expected=data, status=status)
        args = ["--recording", self.folder]
        if b is not None:
            args.extend(("--through-scan", str(b)))
        if a is not None:
            args.append(f"--after-scan={a}")
        for stream in (False, True):
            mode = ["--stream-steps"] if stream else []
            with self.subTest(start=a, end=b, stream=stream, flags=flags):
                self.cli("diff", *args, *mode, *flags, expected=data, status=status)
                for n in ((None, chunk) if moves else (None,)):
                    prior = set(self.out.iterdir())
                    dest = self.out / f"diff Δ {len(prior)}"
                    extra = [] if n is None else ["--chunk-entries", str(n)]
                    self.cli("diff", *mode, *flags, *args, "--output", dest, *extra,
                             status=status, mask=0o777 if stream else 0)
                    self.assertEqual(set(self.out.iterdir()), prior | {dest})
                    self.assertEqual(dest.lstat().st_mode, stat.S_IFREG | 0o600)
                    self.assertEqual(dest.read_bytes(), data)
        return rows, totals

    def test_endpoint_kind_after_move_pairing(self):
        self.load(timeline())
        rows, _ = model.reference(self.states[1], self.states[4], model.ALL, True, False, ())
        for kinds in (("dir",), ("symlink",), ("file", "symlink"), ("fifo",)):
            selected = [row for row in rows if any(
                row[end] and row[end]["kind"] in kinds for end in ("before", "after"))]
            expected = b"".join(map(wire.line, selected))
            args = ["diff", "--recording", self.folder, "--after-scan", "3", "--through-scan", "90",
                    "--check", "--moves", *[flag for kind in kinds for flag in ("--kind", kind)]]
            for streaming in ([], ["--stream-steps"]):
                self.cli(*args, *streaming, expected=expected, status=int(bool(selected)))
                path = self.out / f"kind {len(list(self.out.iterdir()))}"
                self.cli(*args, *streaming, "--chunk-entries", "2", "--output", path,
                         expected=b"", status=int(bool(selected)))
                self.assertEqual(path.read_bytes(), expected)

    def test_only_endpoint_witnesses_decide_moves(self):
        self.load(timeline())
        rows, _ = self.compare(3, 90, view=PUBLIC, moves=True, events=("moved",))
        self.assertEqual(Counter(r["root"] for r in rows), {"alpha": 1, "omega": 4})
        self.assertEqual((rows[0]["from_path_hex"], rows[0]["path_hex"]), (SRC.hex(), DST.hex()))
        self.assertEqual((rows[0]["before"]["mode"], rows[0]["after"]["mode"]), ("0600", "0755"))
        # Both cutoffs fall in gaps, yielding the same endpoint states.
        _, totals = self.compare(15, 101, view=PUBLIC, moves=True, events=("moved",),
                                 profile=True, summary=True, chunk=3)
        self.assertEqual([r["moved"] for r in totals], [1, 0, 4])
        rows, _ = self.compare(19, 90, view=PUBLIC, moves=True, events=("added", "removed"))
        self.assertEqual(Counter(r["event"] for r in rows), {"added": 3, "removed": 5})
        self.compare(3, 90, moves=True, check=False)
        self.compare(3, 90, summary=True, view=PUBLIC)
        self.compare(3, 90, ignore=True, events=("modified", "replaced"), view=PUBLIC)

    def test_selected_endpoints_and_filtered_status(self):
        self.load(timeline())
        for name, event in (("new", "added"), ("old", "removed")):
            boundary = (("omega",), (f"src/{name}-*",), ())
            rows, _ = self.compare(3, 90, moves=True, view=boundary)
            self.assertEqual([r["event"] for r in rows], [event] * 4)
        for view, events in (
            ((("alpha",), ("src/*-left.dat",), ()), ("moved",)),
            (((), ("src/mode.dat",), ()), ()),
            ((("empty", "idle"), (), ()), ()),
            ((("omega",), ("src/tmp*",), ()), ()),
        ):
            rows, _ = self.compare(3, 90, moves=True, ignore=True, view=view, events=events,
                                   summary=True, chunk=7)
            self.assertFalse(rows)

    def test_defaults_deletions_and_full_rollback(self):
        self.load(timeline())
        self.compare()
        self.compare(b=47, moves=True, summary=True)
        self.compare(a=90, moves=True)
        rows, _ = self.compare(3, 90)
        self.assertEqual((rows[-1]["path_hex"], rows[-1]["event"]), (b"\xff-last.dat".hex(), "removed"))
        rows, _ = self.compare(90, DRAIN, moves=True)
        self.assertEqual({r["event"] for r in rows}, {"removed"})
        rows, _ = self.compare(MAX - 1, MAX, moves=True, summary=True)
        self.assertEqual({r["event"] for r in rows}, {"added"})
        for a, b in ((None, 0), (3, 19), (47, 47), (48, 89), (3, None), (MAX, None)):
            self.assertFalse(self.compare(a, b, moves=True, summary=a == b)[0])

    def test_base_only_and_seeded_intermediate_noise(self):
        self.load((timeline()[1],), ())
        self.compare(moves=True)
        self.compare(0, MAX, summary=True)
        for i in (3, 5, 8, 14):
            seed = wire.FIRST + i
            with self.subTest(seed=hex(seed)):
                a, b = wire.inventories(seed)
                middle, _ = wire.inventories(seed + 1)
                self.load((blank(), a, middle, b, blank()), (2, 7, 11, 21))
                self.compare(6, 20, moves=True, summary=bool(i % 2), ignore=True,
                             view=wire.selection(seed), chunk=3, events=("moved", "modified", "removed"))


if __name__ == "__main__":
    unittest.main()
