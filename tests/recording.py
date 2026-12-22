"""Recording consumers. Run python3 -B tests/recording.py ./pathquill -v."""

import stat
import unittest

import history_steps as f
from stream_history import expected


h = f.h
SCANS = (3, 19, 91, 103, 4096, 5027, 99995, 611230, 999999999)
STREAM = "--stream-steps"


class Recording(unittest.TestCase):
    invoke = h.History.invoke

    def setUp(self):
        f.HistorySteps.setUp(self)
        self.states["0"] = {}
        self.out = self.base / "reports"
        self.out.mkdir()

    def directory(self, route, *, corrupt=False):
        root = self.base / f"recording Δ {route}"
        root.mkdir()
        states = [self.states[x] for x in route]
        self.assertLessEqual(len(states) - 1, len(SCANS))
        files = {root / "base.pq": f.snapshot(states[0])[0]}
        for scan, a, b in zip(SCANS, states, states[1:]):
            files[root / f"step-{scan:020d}.delta"] = f.patch(a, b)
        if corrupt:
            final = next(reversed(files))
            files[final] = files[final][:-1]
        # Deliberately create the newest step first and the baseline last.
        for path, data in reversed(list(files.items())):
            path.write_bytes(data)
            path.chmod(0o600)

        def unchanged():
            self.assertEqual(set(root.iterdir()), set(files))
            for path, data in files.items():
                self.assertEqual(path.read_bytes(), data)
        self.addCleanup(unchanged)
        return root, states, list(files)

    def save(self, command, *args, data, status=0):
        prior = set(self.out.iterdir())
        dest = self.out / f"result {len(prior)}"
        self.assertEqual(self.invoke(command, *args, "--output", dest, status=status), b"")
        self.assertEqual(set(self.out.iterdir()), prior | {dest})
        self.assertEqual(dest.lstat().st_mode, stat.S_IFREG | 0o600)
        self.assertEqual(dest.read_bytes(), data)

    def consumers(self, root, states, files):
        base = f.snapshot(states[0])[1]
        last, target = f.snapshot(states[-1])
        receipt = h.line(dict(schema="pathquill.chain.v1", valid=True, deltas=len(states) - 1,
                              entries=len(states[-1]), base=base, target=target))
        self.assertEqual(self.invoke("verify", "--recording", root), receipt)
        self.assertEqual(self.invoke("verify", STREAM, f"--recording={root}"), receipt)
        if len(states) > 1:
            self.assertEqual(self.invoke("verify", *files), receipt)
        for command, data in (("replay", last), ("squash", f.patch(states[0], states[-1]))):
            self.assertEqual(self.invoke(command, "--recording", root), data)
            self.save(command, f"--recording={root}", data=data)
            self.save(command, STREAM, "--recording", root, data=data)
            if len(states) > 1:
                self.assertEqual(self.invoke(command, *files), data)

    def reports(self, root, states, files, *filters, labels=h.ROOTS, keep=lambda p: True):
        rows, totals = expected(states, labels, keep)
        status = int(bool(rows))
        select = list(filters)
        if labels != h.ROOTS:
            for label in reversed(labels):
                select += ["--label", label]
        for summary, body in (((), rows), (("--summary",), totals)):
            data = b"".join(map(h.line, body))
            args = (*select, *summary, "--check")
            self.assertEqual(self.invoke("history", *args, "--recording", root, status=status), data)
            self.save("history", STREAM, *args, f"--recording={root}", status=status, data=data)
            if summary:
                self.assertEqual(self.invoke("history", STREAM, "--recording", root, *args,
                                             status=status), data)
            if len(files) > 1:
                chain = [files[0], *(x for path in files[1:] for x in ("--step", path))]
                self.assertEqual(self.invoke("history", *chain, *args, status=status), data)
        self.save("history", "--recording", root, *select, data=b"".join(map(h.line, rows)))
        return rows, totals

    def test_zero_steps_including_empty_inventory(self):
        for name in ("0", "a"):
            with self.subTest(base=name):
                fixture = self.directory(name)
                self.consumers(*fixture)
                rows, totals = self.reports(*fixture)
                self.assertEqual(rows, [])
                self.assertEqual([(r["root"], r["snapshots"], r["changes"]) for r in totals],
                                 [(label, 1, 0) for label in h.ROOTS])
                if name == "a":
                    self.reports(*fixture, labels=("alpha", "void"))

    def test_gapped_scan_numbers_are_not_history_ordinals(self):
        fixture = self.directory(f.ROUTE)
        self.consumers(*fixture)
        rows, _ = self.reports(*fixture)
        mode = next(r for r in rows if r["path"] == "sparse/mode.leaf")
        self.assertEqual((mode["first_step"], mode["last_step"], mode["changes"]), (2, 5, 2))
        self.reports(*fixture, "--only", "tree/**", "--only", "sparse/raw-?.leaf",
                     "--omit", "tree/branch", labels=("alpha", "void", "zulu"),
                     keep=lambda p: p in (b"tree", b"tree/branch.extra", b"sparse/raw-\x80.leaf"))
        self.reports(*fixture, "--filters-from", "profile",
                     keep=lambda p: p not in (b"tree/branch", b"tree/branch/child",
                                              b"sparse/temporary.leaf"))
        self.reports(*fixture, labels=("idle", "void"))

    def test_repeated_identities_and_reversions_have_different_status(self):
        for route in ("aaaa", f.ROUTE + "a"):
            with self.subTest(route=route):
                fixture = self.directory(route)
                self.consumers(*fixture)
                rows, totals = self.reports(*fixture)
                self.assertFalse(any(r["net_changes"] for r in totals))
                self.assertTrue(all(r["snapshots"] == len(route) for r in totals))
                self.assertEqual({r["net"] for r in rows},
                                 set() if route == "aaaa" else {"restored", "transient"})

    def test_invalid_chains_fail_before_any_result(self):
        self.states["x"] = {**self.states["b"], f.BRANCH: h.file(b"still has a child")}
        truncated = self.directory(f.ROUTE, corrupt=True)[0]
        repaired = self.directory("abxbc")[0]
        for root in (truncated, repaired):
            for command, args in (("verify", ()), ("replay", ()), ("squash", ()),
                                  ("history", ("--label", "void", "--summary", "--check"))):
                for stream in ((), (STREAM,)):
                    with self.subTest(recording=root.name, command=command, stream=stream):
                        opts = [*args, *stream, "--recording", root]
                        if stream and command in ("replay", "squash"):
                            opts += ["--output", self.out / "never"]
                        self.invoke(command, *opts, status=2)
                        self.assertEqual(list(self.out.iterdir()), [])
            self.invoke("history", STREAM, "--recording", root, "--output", self.out / "never",
                        "--label", "alpha", status=2)
            self.assertEqual(list(self.out.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
