"""Run python3 -B tests/stream_history.py ./pathquill -v. No live roots."""

import os
import stat
import unittest

import history_steps as f
from history_steps import h


STREAM = "--stream-steps"


def expected(states, labels, include):
    projected = [{k: v for k, v in state.items() if k[0] in labels and include(k[1])}
                 for state in states]
    rows, totals = h.history(projected)
    return rows, [r for r in totals if r["root"] in labels]


class StreamHistory(unittest.TestCase):
    invoke = h.History.invoke

    def setUp(self):
        f.HistorySteps.setUp(self)
        self.out = self.base / "saved"
        self.out.mkdir()
        self.states["0"] = {}
        bulk = {("alpha", f"sparse/bulk-{i:04}.leaf".encode()): h.file(str(i).encode())
                for i in range(360)}
        self.states["g"] = {**self.states["a"], **bulk}
        for name in ("0", "g"):
            (self.base / name).write_bytes(f.snapshot(self.states[name])[0])

    def chain(self, sequence):
        args = [sequence[0]]
        for i, (a, b) in enumerate(zip(sequence, sequence[1:])):
            name = f"part {a}-{b}"
            (self.base / name).write_bytes(f.patch(self.states[a], self.states[b]))
            args.extend([f"--step={name}"] if i % 2 else ["--step", name])
        return args

    def compare(self, sequence, *selectors, labels=h.ROOTS, include=lambda path: True, check=True):
        rows, totals = expected([self.states[x] for x in sequence], labels, include)
        code = int(check and bool(rows))
        flags = list(selectors)
        if check:
            flags.append("--check")
        if labels != h.ROOTS:
            for root in reversed(labels):
                flags.extend(("--label", root))
        chain = self.chain(sequence)
        for title, inputs in (("snapshots", list(sequence)), ("steps", chain),
                              ("stream", [STREAM, *chain])):
            for summary, records in ((False, rows), (True, totals)):
                with self.subTest(route=sequence, mode=title, summary=summary):
                    wanted = b"".join(map(h.line, records))
                    args = [*flags, *inputs]
                    if summary:
                        args.append("--summary")
                    if summary or title != "stream":
                        self.assertEqual(self.invoke("history", *args, status=code), wanted)
                    prior = set(self.out.iterdir())
                    path = self.out / f"report Δ {len(prior)}"
                    self.assertEqual(self.invoke("history", "--output", path, *args, status=code), b"")
                    self.assertEqual(set(self.out.iterdir()), prior | {path})
                    self.assertEqual(path.lstat().st_mode, stat.S_IFREG | 0o600)
                    self.assertEqual(path.read_bytes(), wanted)
        return rows, totals

    def test_mixed_identity_restored_and_transient_histories(self):
        rows, _ = self.compare(f.ROUTE)
        mode = next(r for r in rows if r["path"] == "sparse/mode.leaf")
        self.assertEqual((mode["first_step"], mode["last_step"], mode["changes"]), (2, 5, 2))
        rows, totals = self.compare(f.ROUTE + "a")
        self.assertEqual({r["net"] for r in rows}, {"restored", "transient"})
        self.assertFalse(any(r["net_changes"] for r in totals))
        self.compare("aaa")
        self.compare("00")

    def test_delete_only_and_all_transient(self):
        rows, _ = self.compare("a0", check=False)
        self.assertEqual({r["net"] for r in rows}, {"removed"})
        rows, _ = self.compare("0g0")
        self.assertEqual({r["net"] for r in rows}, {"transient"})
        self.assertGreater(sum(len(h.line(r)) for r in rows), 65536)

    def test_raw_paths_ancestor_omission_profiles_and_quiet_selection(self):
        self.compare(f.ROUTE, "--only", "sparse/raw-?.leaf", "--only", "tree/**",
                     "--omit", "tree/branch", labels=("alpha", "void", "zulu"),
                     include=lambda p: p in (b"sparse/raw-\x80.leaf", b"tree", b"tree/branch.extra"))
        self.compare(f.ROUTE, "--filters-from", "profile",
                     include=lambda p: p not in (b"tree/branch", b"tree/branch/child",
                                                  b"sparse/temporary.leaf"))
        rows, totals = self.compare("ab", "--only", "never", labels=("alpha", "void"),
                                    include=lambda p: False)
        self.assertEqual(rows, [])
        self.assertEqual([r["changes"] for r in totals], [0, 0])

    def footprint(self):
        files = {}
        for parent in (self.base, self.out):
            for p in parent.iterdir():
                meta = p.lstat()
                data = p.read_bytes() if stat.S_ISREG(meta.st_mode) else None
                if stat.S_ISLNK(meta.st_mode):
                    data = os.readlink(p)
                files[p] = meta.st_ino, meta.st_mode, meta.st_nlink, data
        return files

    def reject(self, *args):
        before = self.footprint()
        self.invoke("history", *args, status=2)
        self.assertEqual(self.footprint(), before, "input modified or incomplete report left behind")

    def test_late_hidden_corruption_and_repaired_invalid_ancestor(self):
        g, b = self.states["g"], self.states["b"]
        # The missing tree/ belongs to the final, unselected label. Its step
        # and the next repair both carry correct checksums and target digests.
        broken = {**g, ("zulu", b"tree/late"): h.file(b"missing parent")}
        (self.base / "break").write_bytes(f.patch(g, broken))
        (self.base / "repair").write_bytes(f.patch(broken, g))
        for name, data in (("bad-step", f.patch(g, b)), ("bad-snapshot", f.snapshot(b)[0])):
            prefix, last, _ = data.rsplit(b"\n", 2)
            self.assertIn(b'"root":"zulu"', last)
            altered = last.replace(b'"0640"', b'"0641"')
            self.assertNotEqual(last, altered)
            (self.base / name).write_bytes(prefix + b"\n" + altered + b"\n")
        filters = ("--label", "alpha", "--only", "sparse/**", "--check")
        target = ("--output", "saved/never")
        start = self.chain("ag")
        for tail in (("--step", "break", "--step", "repair"), ("--step", "bad-step")):
            self.reject(*start, *tail, *filters, *target)
            self.reject(STREAM, *start, *tail, *filters, *target)
            self.reject(STREAM, *start, *tail, *filters, "--summary")
        self.reject("a", "g", "bad-snapshot", *filters, *target)

    def test_option_scope_and_no_clobber(self):
        steps = self.chain("ab")
        (self.out / "keep").write_bytes(b"unrelated data")
        (self.out / "link").symlink_to("missing")
        os.link(self.base / "part a-b", self.out / "hard")
        target = ("--output", "saved/no")
        for args in (("a", "b", STREAM, "--summary"), ("a", "b", STREAM, *target),
                     ("a", STREAM, "--summary"), (*steps, STREAM), (*steps, STREAM, "--check"),
                     (*steps, STREAM, STREAM, *target), ("a", "b", *target, "--output=second"),
                     (*steps, STREAM, *target, "--label", "unknown"), ("a", "b", "--output=")):
            with self.subTest(flags=args):
                self.reject(*args)
        for name in ("a", "part a-b", "saved/hard", "saved/link", "saved/keep", "missing/path"):
            with self.subTest(destination=name):
                self.reject(*steps, STREAM, f"--output={name}")


if __name__ == "__main__":
    unittest.main()
