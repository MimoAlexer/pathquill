"""Run python3 -B tests/digest.py ./pathquill -v. Generated metadata only."""

from bisect import bisect_right
import hashlib
import stat
import unittest

import recorded_storage as storage  # Fixture writer and CLI argument.
import inventory
import seal


d = storage.d
SCANS = (5, 17, 33, 41, d.LIMIT)
A, B, EMPTY, RARE, XY, MISS = [hashlib.sha256(x).hexdigest() for x in
                                (b"alpha", b"bravo", b"", b"rare", b"xy", b"absent")]
MIXED = B[:32].upper() + B[32:]
RAW = ("omega", b"odd/\x80.dat")


def timeline():
    first = d.fixed()
    # An existing raw path changes digest without changing size. A symlink
    # becomes a file. The new group spans two labels, then vanishes.
    next_state = {**first, RAW: d.file(b"bravo", "0701"),
                  ("alpha", b"named/link"): d.file(b"bravo", "0600")}
    reduced = {k: v for k, v in next_state.items() if v.get("sha256") not in (A, B)}
    reduced[RAW] = inventory.entry("symlink", b"missing-\xff")
    return first, next_state, next_state, reduced, {}, first


def reference(command, state, digests, summary, options):
    wanted = {x.lower() for x in digests}
    if wanted:
        state = {k: v for k, v in state.items() if v.get("sha256") in wanted}
    if command == "inspect":
        rows = inventory.reference(state, summary=summary, **{"labels": d.ROOTS, **options})
        matches = any(row["entries"] for row in rows) if summary else bool(rows)
        return rows, matches
    members, totals = d.expected(state, **options)
    return ([totals] if summary else members), bool(members)


class Digest(unittest.TestCase):
    cli = storage.RecordedStorage.cli

    def setUp(self):
        storage.RecordedStorage.load(self, timeline(), SCANS)

    def query(self, command, *digests, cutoff=None, summary=False, check=True, profile=False,
              **options):
        end = d.LIMIT if cutoff is None else cutoff
        index = bisect_right(SCANS, end)
        rows, matches = reference(command, self.states[index], digests, summary, options)
        data = b"".join(map(d.line, rows))
        status = int(check and matches)
        flags = ["--check"] if check else []
        if summary:
            flags.append("--summary")
        for n, digest in enumerate(digests):
            flags.extend([f"--sha256={digest}"] if n % 2 else ["--sha256", digest])
        if profile:
            rules = dict(schema="pathquill.filters.v1", include=options.get("only", ()),
                         exclude=options.get("omit", ()))
            (self.home / "rules").write_bytes(d.line(rules))
            flags.extend(("--filters-from", "rules"))
        for key, flag in (("labels", "--label"), ("kinds", "--kind"),
                          ("only", "--only"), ("omit", "--omit")):
            if not profile or key not in ("only", "omit"):
                for value in options.get(key, ()):
                    flags.extend((flag, value))
        for key, flag in (("low", "--min-bytes"), ("high", "--max-bytes"), ("largest", "--largest")):
            if key in options:
                flags.extend((flag, str(options[key])))

        (self.home / "proof").write_bytes(seal.seal_bytes(self.folder, end))
        saved = ["--recording", self.folder, "--expect-seal", "proof"]
        if cutoff is not None:
            saved.extend(("--through-scan", str(cutoff)))
        for source, args in (("snapshot", [self.endpoints[index]]), ("recording", saved),
                             ("stream", [*saved, "--stream-steps"])):
            with self.subTest(command=command, source=source, cutoff=cutoff, flags=flags):
                self.cli(command, *args, *flags, status=status, expected=data)
                if source == "recording":
                    continue
                prior = set(self.out.iterdir())
                dest = self.out / f"result Δ {len(prior)}"
                chunk = []
                if command == "duplicates" or "largest" in options:
                    chunk = ["--chunk-entries", "1" if source == "stream" else "3"]
                self.cli(command, *args, *flags, *chunk, "--output", dest, status=status, mask=0o777)
                self.assertEqual(set(self.out.iterdir()), prior | {dest})
                self.assertEqual(dest.lstat().st_mode, stat.S_IFREG | 0o600)
                self.assertEqual(dest.read_bytes(), data)
        return rows

    def test_repeated_digests_intersect_sizes_before_grouping_and_ranking(self):
        digests = (A.upper(), MIXED, A, B, MISS)
        rows = self.query("inspect", *digests, kinds=("file",), low=5, high=5)
        self.assertEqual(len(rows), 6)
        self.assertEqual({r["sha256"] for r in rows}, {A, B})
        rows = self.query("duplicates", *digests, low=5, high=5)
        self.assertEqual([(r["sha256"], r["copies"]) for r in rows], [(A, 5)] * 5)
        total, = self.query("duplicates", *digests, summary=True, check=False)
        self.assertEqual((total["files"], total["bytes"], total["groups"], total["duplicate_paths"]),
                         (7, 36, 1, 5))
        ranked = self.query("inspect", XY, A.upper(), A, largest=4)
        self.assertEqual([r["size"] for r in ranked], [6, 5, 5, 5])
        self.assertEqual(ranked[-1]["path_hex"], RAW[1].hex())
        self.assertFalse(self.query("inspect", *digests, high=4, largest=1))
        self.assertEqual(len(self.query("duplicates", XY, check=False)), 2)

    def test_group_appears_and_disappears_at_cutoffs(self):
        for cutoff, count in ((0, 0), (5, 3), (28, 3), (33, 0), (42, 0), (d.LIMIT, 0)):
            rows = self.query("duplicates", MIXED, cutoff=cutoff)
            self.assertEqual(len(rows), count)
            if count:
                self.assertEqual(rows[-1]["path_hex"], RAW[1].hex())
            raw = self.query("inspect", MIXED, cutoff=cutoff, only=("odd/?.dat",), labels=("omega",))
            self.assertEqual(len(raw), int(bool(count)))
        self.assertFalse(self.query("inspect", A, cutoff=38))
        self.assertEqual(len(self.query("inspect", A, cutoff=0)), 6)

    def test_filter_before_counting_witnesses(self):
        opts = dict(labels=("omega", "empty", "alpha"), only=("src/**",), omit=("**/hidden",))
        rows = self.query("inspect", RARE, summary=True, profile=True, **opts)
        self.assertEqual([(r["root"], r["entries"]) for r in rows],
                         [("alpha", 0), ("empty", 0), ("omega", 1)])
        total, = self.query("duplicates", RARE, summary=True, profile=True, **opts)
        self.assertEqual((total["files"], total["groups"]), (1, 0))
        self.assertEqual(len(self.query("duplicates", RARE, only=("src/**",))), 2)
        self.assertFalse(self.query("duplicates", A, labels=("omega",), only=("odd/**",)))
        self.assertEqual(len(self.query("inspect", A, omit=("named", "odd"))), 1)

    def test_zero_bytes_and_quiet_summaries(self):
        self.assertEqual(len(self.query("inspect", EMPTY, high=0)), 2)
        self.assertFalse(self.query("duplicates", EMPTY))
        total, = self.query("duplicates", EMPTY.upper(), low=0, high=0, summary=True)
        self.assertEqual((total["groups"], total["duplicate_paths"], total["extra_bytes"]), (1, 2, 0))
        for digests in ((MISS,), ()):
            rows = self.query("inspect", *digests, summary=True, cutoff=42 if not digests else None)
            self.assertEqual([r["entries"] for r in rows], [0] * len(d.ROOTS))
        self.assertEqual(len(self.query("inspect", kinds=("symlink", "fifo"))), 2)
        self.query("inspect", kinds=("dir",), summary=True)
        self.query("inspect", labels=("empty",), summary=True)
        self.query("inspect", A, check=False, summary=True)

    def test_digest_syntax_and_conflicts(self):
        dest = self.out / "never"
        invalid = (A[:63], A + "0", "g" + A[1:], " " + A[1:], A[:-1] + "\n", "é" * 32,
                   "０" + A[1:], "0x" + A[:62], "")
        for command in ("inspect", "duplicates"):
            for value in invalid:
                with self.subTest(command=command, value=value):
                    self.cli(command, self.endpoints[0], "--sha256", A, "--sha256", value,
                             "--output", dest, status=2)
        for args in (("--filters", "--check"), ("--sha256", A, "--filters"),
                     ("--kind", "dir", "--sha256", A), ("--sha256", A, "--kind", "file",
                     "--kind", "symlink")):
            self.cli("inspect", "--recording", self.folder, *args, "--output", dest, status=2)
        self.assertEqual(list(self.out.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
