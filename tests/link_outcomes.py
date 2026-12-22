"""Filter post-resolution outcomes and exercise link-trace publication failures."""

from collections import Counter
from pathlib import Path
import random
import resource
import subprocess
import tempfile
import unittest

import links as model


class LinkOutcomes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pq-link-outcomes-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.reports = self.home / "reports"
        self.reports.mkdir()
        self.snapshot = self.home / "capture"

    def query(self, *args, status=0, cap=None, save=False):
        def limit():
            resource.setrlimit(resource.RLIMIT_FSIZE, (cap, cap))

        entries = set(self.reports.iterdir())
        dest = self.reports / "links"
        flags = ("--output", dest) if save else ()
        p = subprocess.run([model.CLI, "links", "capture", *flags, *args], cwd=self.home,
                           preexec_fn=limit if cap is not None else None, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=15)
        self.assertEqual(p.returncode, status, (args, p.stderr[:300]))
        if status == 2:
            self.assertTrue(p.stderr)
            self.assertEqual(p.stdout, b"")
            self.assertEqual(set(self.reports.iterdir()), entries)
            return b""
        self.assertEqual(p.stderr, b"")
        if save:
            self.assertEqual(p.stdout, b"")
            self.assertEqual(set(self.reports.iterdir()), entries | {dest})
            return dest.read_bytes()
        return p.stdout

    def test_seeded_resolution_then_status_union(self):
        for seed in range(model.SEED, model.SEED + 8):
            tree = model.graph(seed)
            original = tree.seal()
            self.snapshot.write_bytes(original)
            args = ("--only", "**/*.link", "--omit", "hidden", "--check")
            rows, _ = model.reference(tree, only=("**/*.link",), omit=("hidden",))
            rng = random.Random(seed)
            statuses = list(rng.sample(model.STATUSES, 1 + seed % 8))
            if seed % 3 == 0:
                statuses.append("unresolved")
            if seed % 4 == 0:
                statuses.append("resolved")
            statuses += [statuses[0]]
            selected = [r for r in rows if r["status"] in statuses or
                        ("unresolved" in statuses and r["status"] != "resolved")]
            code = int(any(row["status"] != "resolved" for row in selected))
            flags = [f"--status={value}" for value in statuses]
            with self.subTest(seed=seed, statuses=statuses):
                self.assertEqual(self.query(*args, *flags, status=code), b"".join(map(model.line, selected)))
                summary = []
                for root in model.ROOTS:
                    counts = Counter(r["status"] for r in selected if r["root"] == root)
                    summary.append(dict(schema="pathquill.links.v1", root=root, links=sum(counts.values()),
                                        **{name: counts[name] for name in model.STATUSES}))
                self.assertEqual(self.query(*args, *reversed(flags), "--summary", status=code),
                                 b"".join(map(model.line, summary)))
                self.assertEqual(self.snapshot.read_bytes(), original)

    def test_late_corruption_hides_the_first_labels_steps(self):
        data = model.full_tree().seal()
        self.snapshot.write_bytes(data + b"\n")
        for flags in (("--trace",), ("--trace", "--status=unresolved"),
                      ("--summary", "--status=resolved"), ("--trace", "--label", "empty")):
            for save in (True, False):
                self.query(*flags, save=save, status=2)

    def test_thirty_nine_completed_aliases_and_exact_file_limit(self):
        tree = model.Inventory()
        tree.link(b"dot", b".")
        tree.add(b"end")
        tree.link(b"limit", b"dot/" * 39 + b"end")
        self.snapshot.write_bytes(tree.seal())
        opts = ("--only", "limit", "--status", "resolved", "--trace", "--check")
        detail, _ = model.reference(tree, only=("limit",))
        self.assertEqual(detail[0]["hops"], 40)
        expected = b"".join(model.line(dict(schema="pathquill.link-step.v1", root="alpha",
                                            path="limit", hop=i, link="dot" if i > 1 else "limit",
                                            target="." if i > 1 else "dot/" * 39 + "end"))
                            for i in range(1, 41)) + model.line(detail[0])
        self.query(*opts, save=True, cap=len(expected) - 1, status=2)
        self.assertEqual(self.query(*opts, save=True, cap=len(expected)), expected)

    def test_invalid_status_mixing_and_existing_targets(self):
        self.snapshot.write_bytes(model.full_tree().seal())
        for flags in (("--trace", "--trace"), ("--trace=yes",), ("--status=",),
                      ("--status", "missing,cycle"), ("--status", "unresolved", "--status", "other"),
                      ("--summary", "--trace"), ("--trace", "--output", "capture")):
            self.query(*flags, save=True, status=2)
        self.query("--trace", "--output", "capture", status=2)


if __name__ == "__main__":
    unittest.main()
