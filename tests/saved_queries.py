"""Saved offline queries. Run python3 -B tests/saved_queries.py ./pathquill -v."""

from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

import chain as c  # Consumes the binary argument before importing the other models.
import explain
import growth
import inventory
import links
import seal


class SavedQueries(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pq-saved-queries-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.out = self.home / "reports"
        self.out.mkdir()
        self.inputs = {}

    def put(self, name, data):
        path = self.home / name
        path.write_bytes(data)
        path.chmod(0o600)
        self.inputs[path] = data
        return path

    def tearDown(self):
        for path, data in self.inputs.items():
            self.assertEqual(path.read_bytes(), data)

    def report(self, command, *args, rows, status=0):
        expected = b"".join(map(c.line, rows))
        prior = set(self.out.iterdir())
        target = self.out / f"{command} Δ {len(prior)}"
        # Place --output before any literal '--' and alternate both option forms.
        save = ("--output", target, *args)
        if len(prior) % 2 and "--" not in args:
            save = (*args, f"--output={target}")
        for saved, flags in ((False, args), (True, save)):
            with self.subTest(command=command, args=flags):
                proc = subprocess.run([c.CLI, command, *flags], cwd=self.home,
                                      stdin=subprocess.DEVNULL, capture_output=True,
                                      timeout=12, umask=0o777 if len(prior) % 2 else 0)
                self.assertEqual(proc.returncode, status, proc.stderr[:500])
                self.assertEqual(proc.stdout, b"" if saved else expected)
                self.assertEqual(set(self.out.iterdir()), prior | ({target} if saved else set()))
                if saved:
                    self.assertEqual(target.lstat().st_mode, stat.S_IFREG | 0o600)
                    self.assertEqual(target.read_bytes(), expected)

    def test_inspect_full_filtered_ranked_and_empty(self):
        data = inventory.inventory()
        src = self.put("inventory", inventory.seal(data))
        self.report("inspect", src, rows=inventory.reference(data))
        self.report("inspect", src, "--summary", rows=inventory.reference(data, summary=True))
        self.report("inspect", src, "--label", "empty", "--largest", "3", rows=[])
        self.report("inspect", src, "--only", "src/**", "--kind", "symlink", "--kind", "dir",
                    rows=inventory.reference(data, only=("src/**",), kinds=("dir", "symlink")))
        self.report("inspect", src, "--label", "zulu", "--label", "alpha", "--only", "**/*.txt",
                    "--omit", "src/private", "--min-bytes", "7", "--max-bytes", "8", "--largest", "4",
                    rows=inventory.reference(data, labels=("alpha", "zulu"), only=("**/*.txt",),
                                             omit=("src/private",), low=7, high=8, largest=4))
        self.report("inspect", src, "--filters",
                    rows=[dict(schema="pathquill.filters.v1", include=[], exclude=[])])

    def test_link_targets_are_local_even_outside_the_report(self):
        inv = links.Inventory()
        inv.add(b"shared")
        inv.add(b"shared", "fifo", root="zulu")
        inv.add(b"raw-\xff")
        for label in ("alpha", "zulu"):
            inv.link(b"view-peer", b"shared", root=label)
            inv.link(b"view-\x81", b"raw-\xff", root=label)
        source = self.put("links", inv.seal())
        detail, summary = links.reference(inv, only=("view-*",))
        self.assertEqual([r["status"] for r in detail], ["resolved"] * 3 + ["missing"])
        self.assertEqual([r["resolved_kind"] for r in detail], ["file", "file", "fifo", None])
        flags = (source, "--only", "view-*")
        self.report("links", *flags, rows=detail)
        self.report("links", *flags, "--check", rows=detail, status=1)
        self.report("links", *flags, "--check", "--summary", rows=summary, status=1)
        ok, _ = links.reference(inv, omit=("view-?",))
        self.report("links", source, "--check", "--omit", "view-?", rows=ok)
        self.report("links", source, "--check", "--label", "empty", rows=[])

    def test_growth_signed_buckets_and_ranked_profile(self):
        a, b = growth.fixed()
        left = self.put("before", growth.seal(a))
        right = self.put("after", growth.seal(b))
        self.report("growth", left, right, rows=growth.oracle(a, b))
        self.report("growth", left, right, "--check", "--depth", "2",
                    rows=growth.oracle(a, b, depth=2), status=1)
        profile = dict(schema="pathquill.filters.v1", include=growth.ALLOW, exclude=growth.DENY)
        policy = self.put("filter.json", c.line(profile))
        ranked = growth.oracle(a, b, only=growth.ALLOW, omit=growth.DENY,
                               minimum=5, direction="decrease", largest=2)
        self.assertEqual([r["bytes_delta"] for r in ranked], [-12, -12])
        self.report("growth", left, right, "--filters-from", policy, "--direction", "decrease",
                    "--min-bytes", "5", "--largest", "2", "--check", rows=ranked, status=1)
        self.report("growth", left, right, "--only", "balanced/**", "--check", rows=[])
        self.report("growth", left, left, "--depth", "0", "--check", rows=[])

    def test_explain_repetitions_raw_prefixes_and_literal_flags(self):
        policy = self.put("policy.pq", explain.donor())
        names = (*explain.QUERIES, b"--output", b"--check", b"src/main.py")
        rows = explain.expected(names, explain.INCLUDE, explain.EXCLUDE)
        self.assertEqual({r["decision"] for r in rows}, {"pruned", "selected", "excluded", "unmatched"})
        self.report("explain", "--filters-from", policy, "--check", "--", *names, rows=rows, status=1)
        self.report("explain", *explain.inline(explain.INCLUDE, explain.EXCLUDE), "--", *names, rows=rows)
        self.report("explain", "--check", "--", *names, rows=explain.expected(names))

    def test_verify_legacy_chain_and_gapped_recording_receipts(self):
        base = c.inventory()
        middle = c.update(base, c.CHILD, puts={c.FRESH: c.file(b"new")})
        final = c.update(middle, c.RAW, puts={c.FRESH: c.link(b"raw-\xff")})
        states = (base, middle, middle, final)
        directory = self.home / "session"
        directory.mkdir()
        original, digest = c.snapshot(base)
        start = self.put(directory / "base.pq", original)
        self.report("verify", start, rows=[dict(schema="pathquill.verify.v1", valid=True,
                                                entries=len(base))])

        def receipt(n):
            return [dict(schema="pathquill.chain.v1", valid=True, deltas=n, entries=len(states[n]),
                         base=digest, target=c.snapshot(states[n])[1])]

        recording = ("--recording", directory)
        self.report("verify", *recording, rows=receipt(0))
        steps = [self.put(directory / f"step-{scan:020d}.delta", c.patch(a, b))
                 for scan, a, b in zip((3, 17, 90), states, states[1:])]
        self.report("verify", start, *steps, rows=receipt(3))
        self.report("verify", "--stream-steps", start, *steps, rows=receipt(3))
        self.report("verify", *recording, "--through-scan", "2", rows=receipt(0))
        self.report("verify", *recording, "--through-scan", "15", rows=receipt(1))
        self.report("verify", *recording, "--through-scan", "17", "--stream-steps", rows=receipt(2))
        proof = self.put("session.seal", seal.seal_bytes(directory))
        self.report("verify", *recording, "--stream-steps", "--expect-seal", proof, rows=receipt(3))
        self.assertEqual(set(directory.iterdir()), {start, *steps})


if __name__ == "__main__":
    unittest.main()
