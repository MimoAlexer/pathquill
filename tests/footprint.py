"""Run python3 -B tests/footprint.py ./pathquill -v. Synthetic metadata only."""

from bisect import bisect_right
from collections import Counter, defaultdict
import stat
import unittest

import digest as q


d, inv = q.d, q.inventory
SCANS = (5, 21, 33, d.LIMIT)
DEEP = b"p/" * 511 + b"\xfe"
DROPPED = b"tie!/x.dat"
# Compare the parent bytes. "tie" precedes "tie!" even though "tie/x.dat" follows "tie!/x.dat".
TIES = (("alpha", b"tie/x.dat"), ("alpha", DROPPED), ("alpha", b"tie-/x.dat"),
        ("omega", b"tie/x.dat"), ("zulu", b"tie/x.dat"))
WINNER = ("zulu", b"\xff/tail.dat")


def timeline():
    base = d.fixed()
    for name in (b"!", b"-", b".+", b".0", b"a!", b"a.", b"a/d!", b"a/d0", b"a0",
                 b"\x80", b"raw-\xff", b'line\n"\\', "雪".encode(), DEEP):
        base["alpha", name + b"/x.dat"] = d.file(b"x")
    base.update({
        ("alpha", b"a/aa.dat"): d.file(b"aa"),
        ("alpha", b"a/d/a.dat"): d.file(b"aaa"),
        ("alpha", b"a/d/z.dat"): d.file(b"zzzz"),
        ("alpha", b"a/z.dat"): d.file(b"zzzzz"),
        ("alpha", b"named/sub"): inv.entry("dir"),
        ("alpha", b"named/sub/leaf"): d.file(b"deep"),
        ("omega", b"named"): inv.entry("dir"),
        ("omega", b"named/sub"): inv.entry("dir"),
        ("omega", b"named/sub/disk"): inv.entry("block"),
        ("omega", b"\x80/raw.dat"): inv.entry("fifo"),
        ("zulu", b"node.dat"): inv.entry("dir"),
        ("zulu", b"node.dat/zero.dat"): d.file(b""),
        ("zulu", b"raw-\xfe/link.dat"): inv.entry("symlink", b"target-\xff"),
        WINNER: d.file(b"x" * 51),
    })
    base.update({key: d.file(b"x" * 31) for key in TIES})
    changed = dict(base)
    for key in (WINNER, ("alpha", DROPPED), ("alpha", b"named/sub/leaf")):
        del changed[key]
    changed["alpha", b"named/sub"] = inv.entry("symlink", b"now-\xfe")
    changed["omega", b"named/sub/new"] = d.file(b"z" * 75)
    return base, changed, changed, {}, base


def reference(tree, depth, largest, digests, view):
    # Select full entries first. A bucket limit never restricts individual
    # file sizes or discards members of the other six kinds.
    rows, _ = q.reference("inspect", tree, digests, False, view)
    groups = defaultdict(Counter)
    for row in rows:
        name = row["path"].encode() if row["path"] is not None else bytes.fromhex(row["path_hex"])
        parent = b"/".join(name.split(b"/")[:-1][:depth]) or b"."
        totals = groups[row["root"], parent]
        totals[row["kind"]] += 1
        totals["bytes"] += row.get("size", 0)
    keys = sorted(groups)
    if largest is not None:
        keys = sorted(keys, key=lambda key: -groups[key]["bytes"])[:largest]
    result = []
    for key in keys:
        counts = groups[key]
        fields = {kind + "s": counts[kind] for kind in inv.KINDS}
        result.append(dict(schema="pathquill.footprint.v1", **d.location(key), depth=depth,
                           entries=sum(fields.values()), **fields, bytes=counts["bytes"]))
    return result


class Footprint(unittest.TestCase):
    cli = q.storage.RecordedStorage.cli

    def setUp(self):
        q.storage.RecordedStorage.load(self, timeline(), SCANS)

    def query(self, depth, *, largest=None, digests=(), cutoff=None, profile=False, check=True,
              **view):
        end = d.LIMIT if cutoff is None else cutoff
        index = bisect_right(SCANS, end)
        rows = reference(self.states[index], depth, largest, digests, view)
        data, code = b"".join(map(d.line, rows)), int(check and bool(rows))
        flags = ["--summary", "--depth", str(depth)]
        if check:
            flags.append("--check")
        if largest is not None:
            flags.append(f"--largest={largest}")
        if profile:
            policy = dict(schema="pathquill.filters.v1", include=view.get("only", ()),
                          exclude=view.get("omit", ()))
            (self.home / "policy").write_bytes(d.line(policy))
            flags.extend(("--filters-from", "policy"))
        for key, flag in (("labels", "--label"), ("kinds", "--kind"),
                          ("only", "--only"), ("omit", "--omit")):
            if not profile or key not in ("only", "omit"):
                for item in view.get(key, ()):
                    flags.extend((flag, item))
        for key, flag in (("low", "--min-bytes"), ("high", "--max-bytes")):
            if key in view:
                flags.extend((flag, str(view[key])))
        for digest in digests:
            flags.extend(("--sha256", digest))
        (self.home / "seal").write_bytes(q.seal.seal_bytes(self.folder, end))
        args = ["--recording", self.folder, "--expect-seal", "seal"]
        if cutoff is not None:
            args.extend(("--through-scan", str(cutoff)))
        for source, inputs, batch in (("snapshot", [self.endpoints[index]], 3),
                                      ("recording", args, None),
                                      ("stream", [*args, "--stream-steps"], 1)):
            with self.subTest(source=source, flags=flags, cutoff=cutoff):
                cmd = ("inspect", *inputs, *flags)
                self.cli(*cmd, expected=data, status=code)
                prior = set(self.out.iterdir())
                dest = self.out / f"buckets {len(prior)}"
                extra = () if batch is None else ("--chunk-entries", str(batch))
                self.cli(*cmd, *extra, "--output", dest, status=code, mask=0o777)
                self.assertEqual(set(self.out.iterdir()), prior | {dest})
                self.assertEqual(dest.lstat().st_mode, stat.S_IFREG | 0o600)
                self.assertEqual(dest.read_bytes(), data)
        return rows

    def test_each_path_counted_once_at_every_depth(self):
        baseline = inv.reference(self.states[-1], labels=d.ROOTS, summary=True)
        self.cli("inspect", self.endpoints[-1], "--summary", expected=b"".join(map(d.line, baseline)))
        for depth in (0, 1, 2, 512):
            rows = self.query(depth)
            index = {(row["root"], row["path"]): row for row in rows if row["path"] is not None}
            for total in baseline:
                pieces = [row for row in rows if row["root"] == total["root"]]
                self.assertEqual(bool(pieces), bool(total["entries"]))
                for key in ("entries", "bytes", *(kind + "s" for kind in inv.KINDS)):
                    self.assertEqual(sum(row[key] for row in pieces), total[key])
            if depth == 0:
                self.assertEqual([r["path"] for r in rows], ["."] * 3)
            else:
                self.assertEqual([r["path"] for r in rows[:5]], ["!", "-", ".", ".+", ".0"])
                self.assertEqual(index["alpha", "."]["dirs"], 1)
                self.assertEqual(index["alpha", "named"]["dirs"], 1)
                self.assertEqual(index["alpha", "a"]["bytes"], 16 if depth == 1 else 7)
            if depth == 512:
                self.assertTrue(any(r.get("path_hex") == DEEP.hex() for r in rows))

    def test_global_ranking_and_zero_byte_groups(self):
        for n in (1, 2, 4, 6):
            rows = self.query(2, largest=n)
            self.assertEqual(rows[0]["path_hex"], b"\xff".hex())
            self.assertEqual([(r["root"], r["path"], r["bytes"]) for r in rows[1:]],
                             [(label, name.split(b"/")[0].decode(), 31) for label, name in TIES[:n-1]])
        rows = self.query(2, largest=20, kinds=("fifo", "char", "socket", "block"))
        self.assertEqual([r["bytes"] for r in rows], [0, 0, 0])
        self.assertEqual(rows[0]["entries"], 4)
        self.assertEqual(rows[-1]["path_hex"], "80")
        rows = self.query(2, kinds=("dir",), labels=("omega", "empty"))
        self.assertEqual([(r["path"], r["dirs"]) for r in rows], [(".", 1), ("named", 1)])

    def test_filters_apply_to_entries_before_grouping(self):
        rows = self.query(2, labels=("omega", "empty", "alpha"), profile=True,
                          only=("named/**", "src/**"), omit=("named/sub", "src/hidden"), check=False)
        self.assertFalse(any(r["path"] in ("named/sub", "src/hidden") for r in rows))
        rows = self.query(1, digests=(q.A.upper(), q.MIXED, q.A), low=5, high=5, largest=2)
        self.assertEqual([(r["path"], r["files"], r["bytes"]) for r in rows],
                         [("named", 2, 10), ("odd", 2, 10)])
        rows = self.query(512, high=0, only=("node.dat/**", "zero.dat"))
        self.assertEqual(sum(r["files"] for r in rows), 3)
        self.assertFalse(self.query(1, digests=(q.MISS,)))
        self.assertFalse(self.query(1, labels=("empty",), largest=1))

    def test_recorded_identity_drain_and_rollback(self):
        for cutoff, size in ((0, 51), (9, 75), (21, 75), (40, 0), (d.LIMIT, 51)):
            rows = self.query(2, cutoff=cutoff, largest=1)
            self.assertEqual([r["bytes"] for r in rows], [size] if size else [])
        rows = self.query(2, cutoff=10, kinds=("dir", "symlink"), only=("named/**",))
        item = next(r for r in rows if r["root"] == "alpha" and r["path"] == "named")
        self.assertEqual((item["dirs"], item["symlinks"]), (0, 2))

    def test_checked_byte_totals_are_per_bucket(self):
        tree = {("alpha", f"a/{i}.dat".encode()): d.file(b"large", size=size)
                for i, size in enumerate((d.BIG, d.BIG, 1))}
        tree["alpha", b"b/x.dat"] = d.file(b"x")
        (self.home / "huge").write_bytes(d.seal(tree))
        rows = reference(tree, 1, 1, (), {})
        self.assertEqual(rows[0]["bytes"], d.LIMIT)
        self.cli("inspect", "huge", "--summary", "--depth=1", "--largest=1",
                 expected=d.line(rows[0]))
        self.cli("inspect", "huge", "--summary", "--depth=0", status=2)
        self.cli("inspect", "huge", "--summary", "--depth=0", "--chunk-entries", "1",
                 "--output", self.out / "never", status=2)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_invalid_combinations(self):
        for flags in (("--depth", "0"), ("--largest", "3", "--summary"),
                      ("--summary", "--depth", "513"), ("--summary", "--depth", "-1"),
                      ("--summary", "--depth", "1", "--chunk-entries", "1"),
                      ("--summary", "--depth", "1", "--kind", "fifo", "--min-bytes", "0")):
            self.cli("inspect", self.endpoints[0], *flags, status=2)


if __name__ == "__main__":
    unittest.main()
