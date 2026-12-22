"""Run python3 -B tests/squash_window.py ./pathquill -v. Generated metadata only."""

from bisect import bisect_right
import stat
import unittest

import squash as model


w = model.fixture
HIGH, MAX = 1 << 63, (1 << 64) - 1
SCANS = (3, 11, 23, 47, HIGH - 1, HIGH + 7, MAX - 1, MAX)
TAIL = ("zulu", b"\xff-tail.leaf")


def timeline():
    start = w.inventory()
    left = w.update(start, puts={w.CHILD: w.link(b"old-\x80"), TAIL: w.file(b"old tail")})
    interim = w.update(left, w.RAW, puts={w.CHILD: w.file(b"transient"),
                                          model.TEMP: w.file(b"temporary")})
    # A raw child disappears with its parent replacement. The matching raw
    # file in another label changes kind, while alpha has only a mode change.
    right = w.update(left, w.CHILD, puts={
        w.BRANCH: w.link(b"new-\xfe"), w.RAW: dict(left[w.RAW], mode="0711"),
        ("zulu", w.RAW[1]): w.link(b"same-name-\xff"), TAIL: w.file(b""),
        ("alpha", b'tree/add-\n"\\'): w.file(b"fresh"),
    })
    final = w.update(right, TAIL, puts={w.BRANCH: w.link(b"other-\xff")})
    return start, left, left, interim, right, {}, right, left, final


class SquashWindow(unittest.TestCase):
    setUp = model.Squash.setUp
    run_cli = model.Squash.run_cli

    def load(self, states, scans):
        self.states, self.scans = states, scans
        self.assertEqual(len(states), len(scans) + 1)
        self.folder = self.work / "recording Δ"
        self.folder.mkdir()
        self.out = self.work / "results"
        self.out.mkdir()
        self.images = [w.snapshot(tree)[0] for tree in states]
        self.saved = [self.work / f"state {i}" for i in range(len(states))]
        self.parts = [self.folder / f"step-{scan:020d}.delta" for scan in scans]
        members = {self.folder / "base.pq": self.images[0]}
        for i, part in enumerate(self.parts):
            members[part] = w.patch(states[i], states[i + 1])
        for path in reversed(members):
            path.write_bytes(members[path])
        for path, data in zip(self.saved, self.images):
            path.write_bytes(data)

        def unchanged():
            self.assertEqual({p: p.read_bytes() for p in self.folder.iterdir()}, members)
            self.assertEqual([path.read_bytes() for path in self.saved], self.images)
        self.addCleanup(unchanged)

    def compare(self, args, i, j):
        for reverse in (False, True):
            source, dest = (j, i) if reverse else (i, j)
            with self.subTest(inputs=args, reverse=reverse, source=source, dest=dest):
                data = model.endpoint(self.states[source], self.states[dest])
                if self.images[source] == self.images[dest]:
                    self.assertEqual(data.count(b"\n"), 1)
                flags = ("--reverse",) if reverse else ()
                self.run_cli("squash", *flags, *args, expected=data)
                for extra in ((), ("--stream-steps",)):
                    prior = set(self.out.iterdir())
                    path = self.out / f"compact {len(prior)}.delta"
                    self.run_cli("squash", *args, *extra, "--output", path, *flags)
                    self.assertEqual(set(self.out.iterdir()), prior | {path})
                    self.assertEqual(path.lstat().st_mode, stat.S_IFREG | 0o600)
                    self.assertEqual(path.read_bytes(), data)
                # Feed the actual streamed product to replay, starting at the
                # exact inventory selected by the lower or upper endpoint.
                self.run_cli("replay", self.saved[source], path, expected=self.images[dest])

    def window(self, low=None, high=None):
        args = ["--recording", self.folder]
        if low is not None:
            args.extend(("--after-scan", str(low)))
        if high is not None:
            args.extend(("--through-scan", str(high)))
        i = bisect_right(self.scans, low if low is not None else 0)
        j = bisect_right(self.scans, high if high is not None else MAX)
        self.compare(args, i, j)

    def test_recorded_endpoints(self):
        self.load(timeline(), SCANS)
        for low, high in (
            (None, None), (None, 0), (None, 3), (0, MAX),
            (3, 11), (7, 18), (9, 60), (11, 47), (23, 47), (47, 47),
            (47, HIGH), (HIGH, HIGH + 6), (HIGH - 2, HIGH + 8),
            (HIGH + 7, MAX - 1), (3, MAX - 1), (MAX - 1, None), (MAX, None),
            (HIGH, None),
        ):
            self.window(low, high)

    def test_explicit_subchains(self):
        self.load(timeline(), SCANS)
        # Full, identity, rollback, drain to empty, restore from empty, retarget.
        for i, j in ((0, 8), (1, 2), (1, 7), (4, 5), (5, 8), (6, 8)):
            self.compare([self.saved[i], *self.parts[i:j]], i, j)

    def test_base_only(self):
        self.load([w.inventory()], ())
        self.window()
        self.window(MAX, MAX)

    def test_streamed_reverse_needs_a_destination(self):
        self.load(timeline(), SCANS)
        for args in (["--recording", self.folder, "--after-scan", "3"],
                     [self.saved[0], *self.parts]):
            self.run_cli("squash", "--reverse", *args, "--stream-steps", status=2)


if __name__ == "__main__":
    unittest.main()
