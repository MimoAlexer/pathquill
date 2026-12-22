"""Run python3 -B tests/recorded_storage.py ./pathquill -v. Synthetic metadata only."""

from bisect import bisect_right
import json
from pathlib import Path
import stat
import tempfile
import unittest

import compare  # Common CLI harness consumes the binary argument first.
import chain
import duplicates as d
import growth as g


DRAIN = (1 << 63) + 5
SCANS = (5, 23, 57, 83, 113, DRAIN, d.LIMIT)
RAW = ("omega", b"src/\xfe.dat")
COPY = ("zulu", b"src/plain.dat")
CATALOG = b"catalog"


def timeline():
    left = {
        ("alpha", b"src/hidden/witness.dat"): d.file(CATALOG),
        RAW: d.file(CATALOG, "0751"),
        COPY: d.file(b"another"),
        ("alpha", b"src/other-size.dat"): d.file(CATALOG, size=8),
        ("alpha", b"src/zero.dat"): d.file(b""),
        ("omega", b"src/zero.dat"): d.file(b"", "0600"),
        ("alpha", b"parent/z.dat"): d.file(b"unchanged"),
        ("alpha", b"named"): g.DIR,
        ("alpha", b"named/leaf"): d.file(b"gone"),
    }
    right = {**left, COPY: d.file(CATALOG, "0600"),
             ("zulu", b"src/zero.dat"): d.file(b""), ("alpha", b"named/leaf"): g.LINK}
    # Alternating equal changes. Direct and nested buckets close out of
    # lexical order, and the root sentinel '.' sorts between '!' and '.+'.
    paths = (b"!/x.dat", b"top.dat", b".+/x.dat", b"parent/a.dat", b"parent!/x.dat",
             b"parent./x.dat", b"parent/d/x.dat", b"parent/d!/x.dat", b"parent/d/sub/x.dat",
             b"parent0/x.dat", b"\x80raw/x.dat", b'line\n"\\/x.dat', b"d/" * 511 + b"\xff/x.dat")
    for n, path in enumerate(paths):
        small, large = (d.file(bytes([n]) * k) for k in (3, 14))
        key = ("alpha", path)
        left[key], right[key] = (small, large) if n % 2 else (large, small)
    # Only the unchanged witness remains at 83. An exact rollback at 113
    # restores the original pair. The final step recreates a drained inventory.
    single = {**right, COPY: g.LINK, ("zulu", b"\xff-tail.dat"): d.file(b"temporary")}
    del single[RAW]
    return {("zulu", b"initial.dat"): d.file(b"initial")}, left, left, right, single, left, {}, right


def maximum(folder):
    return {("alpha", folder + b"/a.dat"): d.file(b"huge", size=d.BIG),
            ("alpha", folder + b"/\xff.dat"): d.file(b"huge", "0700", size=d.BIG),
            ("alpha", folder + b"/one.dat"): d.file(b"1")}


class RecordedStorage(unittest.TestCase):
    cli = compare.Compare.cli

    def load(self, states, scans=SCANS):
        tmp = tempfile.TemporaryDirectory(prefix="pq-recorded-storage-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.out, self.folder = self.home / "saved", self.home / "recording Δ"
        self.out.mkdir()
        self.folder.mkdir()
        self.states, self.scans = states, scans
        self.assertEqual(len(states), len(scans) + 1)
        self.endpoints, hashes = [], []
        for n, state in enumerate(states):
            data = d.seal(state)
            hashes.append(json.loads(data.split(b"\n", 1)[0])["sha256"])
            path = self.home / f"observation {n}"
            path.write_bytes(data)
            self.endpoints.append(path)
        members = {"base.pq": self.endpoints[0].read_bytes()}
        for n, scan in enumerate(scans):
            members[f"step-{scan:020d}.delta"] = chain.patch(
                states[n], states[n + 1], base=hashes[n], target=hashes[n + 1])
        for name in reversed(members):
            (self.folder / name).write_bytes(members[name])

        def unchanged(folder):
            self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, members)
        self.addCleanup(unchanged, self.folder)

    def query(self, command, through=None, *, after=None, check=True, profile=False, summary=False,
              chunk=1, **view):
        end = bisect_right(self.scans, d.LIMIT if through is None else through)
        flags = ["--check"] if check else []
        inputs = [self.endpoints[end]]
        total = None
        if command == "growth":
            start = bisect_right(self.scans, 0 if after is None else after)
            inputs.insert(0, self.endpoints[start])
            rows = g.oracle(self.states[start], self.states[end], **view)
        else:
            rows, total = d.expected(self.states[end], **view)
            if summary:
                flags.append("--summary")
        data = d.line(total) if summary else b"".join(map(d.line, rows))
        status = int(check and bool(rows))

        if profile:
            rules = dict(schema="pathquill.filters.v1", include=view.get("only", ()),
                         exclude=view.get("omit", ()))
            (self.home / "rules").write_bytes(d.line(rules))
            flags.extend(("--filters-from", "rules"))
        for key, flag in (("labels", "--label"), ("only", "--only"), ("omit", "--omit")):
            if key == "labels" or not profile:
                for item in view.get(key, ()):
                    flags.extend((flag, item))
        for key, flag in (("depth", "--depth"), ("largest", "--largest"), ("direction", "--direction"),
                          ("minimum", "--min-bytes"), ("low", "--min-bytes"), ("high", "--max-bytes")):
            if key in view:
                flags.extend((flag, str(view[key])))
        self.cli(command, *inputs, *flags, expected=data, status=status)
        args = ["--recording", self.folder, *flags]
        if through is not None:
            args.extend(("--through-scan", str(through)))
        if after is not None:
            args.append(f"--after-scan={after}")
        for stream in (False, True):
            with self.subTest(command=command, after=after, through=through, flags=flags, stream=stream):
                mode = ["--stream-steps"] if stream else []
                self.cli(command, *mode, *args, expected=data, status=status)
                for n in (None, chunk):
                    prior = set(self.out.iterdir())
                    dest = self.out / f"result Δ {len(prior)}"
                    batch = [] if n is None else [f"--chunk-entries={n}"]
                    self.cli(command, *args, *batch, "--output", dest, *mode, status=status,
                             mask=0o777 if stream else 0)
                    self.assertEqual(set(self.out.iterdir()), prior | {dest})
                    self.assertEqual(dest.lstat().st_mode, stat.S_IFREG | 0o600)
                    self.assertEqual(dest.read_bytes(), data)
        return total if summary else rows

    def test_growth_overlapping_prefixes_and_cutoffs(self):
        self.load(timeline())
        self.query("growth")
        rows = self.query("growth", 57, after=5, depth=512)
        parent = next(r for r in rows if r["path"] == "parent")
        self.assertEqual((parent["files_before"], parent["files_after"], parent["bytes_delta"]),
                         (2, 2, 11))
        self.assertTrue(any(r.get("path_hex", "").endswith("2fff") for r in rows))
        top = self.query("growth", 70, after=15, depth=512, largest=3, chunk=3)
        self.assertEqual([(r["path"], r["bytes_delta"]) for r in top],
                         [("!", -11), (".", 11), (".+", -11)])
        self.query("growth", 57, after=23, depth=2, minimum=11, direction="decrease", largest=4)
        self.query("growth", after=113, labels=("empty", "alpha"), only=("parent*/**",),
                   omit=("parent/d",), profile=True, direction="increase", depth=3, check=False)
        self.assertFalse(self.query("growth", 57, after=5, only=("src/**",)))
        for after, through in ((5, 23), (5, 113), (57, 57)):
            self.assertFalse(self.query("growth", through, after=after, largest=2))
        self.query("growth", 83, after=57, depth=0)
        self.query("growth", d.LIMIT, after=DRAIN, depth=0, largest=3, chunk=127)

    def test_global_duplicates_disappear_and_return(self):
        self.load(timeline())
        self.query("duplicates")
        for through, count in ((0, 0), (5, 2), (51, 2), (57, 3), (83, 0), (113, 2), (DRAIN, 0)):
            rows = self.query("duplicates", through, low=7, high=7)
            self.assertEqual([r["copies"] for r in rows], [count] * count)
            if count:
                self.assertIn(RAW[1].hex(), [r.get("path_hex") for r in rows])
        zero = self.query("duplicates", 57, summary=True, low=0, high=0)
        self.assertEqual((zero["groups"], zero["duplicate_paths"], zero["extra_bytes"]), (1, 3, 0))
        self.query("duplicates", 57, labels=("zulu", "omega"), summary=True, check=False)
        chosen = self.query("duplicates", 57, only=("src/**",), omit=("**/hidden",),
                            profile=True, chunk=3)
        self.assertEqual([r["root"] for r in chosen], ["omega", "zulu"])
        self.assertFalse(self.query("duplicates", 57, low=8, high=d.LIMIT))
        self.query("duplicates", 23, labels=("empty",), summary=True)

    def test_no_steps_and_exact_unsigned_total(self):
        self.load((timeline()[1],), ())
        self.query("growth", after=0)
        self.query("duplicates", summary=True)
        self.load(({}, maximum(b"drop"), maximum(b"rise")), (1, 9))
        rows = self.query("growth", 9, after=1, minimum=d.LIMIT, largest=2)
        self.assertEqual([r["bytes_delta"] for r in rows], [-d.LIMIT, d.LIMIT])
        total = self.query("duplicates", 8, summary=True)
        self.assertEqual((total["bytes"], total["extra_bytes"]), (d.LIMIT, d.BIG))


if __name__ == "__main__":
    unittest.main()
