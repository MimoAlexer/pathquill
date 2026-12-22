"""Run python3 -B tests/recorded_queries.py ./pathquill -v. No live trees."""

from bisect import bisect_right
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

import chain as c  # Consumes the binary argument first.
import inventory as i
import link_trace
import links as l
import seal


SCANS = (3, 17, 74, 109, 1200)
INCLUDE = ["**/*.leaf", "tree/**"]
EXCLUDE = ["**/private"]
SOURCE = b"view/\xfe.leaf"
RELAY = b"tree/relay"
TARGET = b"data/\xff.leaf"
ONLY = ("view/?.leaf",)


def timeline():
    # The visible links never change. Only alpha loses its target, cycles,
    # then gets a replacement file where the intermediary used to be.
    base = {}
    for label in ("alpha", "zulu"):
        base[label, b"tree"] = c.DIR
        base[label, SOURCE] = i.entry("symlink", b"../" + RELAY)
        base[label, RELAY] = i.entry("symlink", b"../" + TARGET)
        base[label, TARGET] = c.file(b"three")
        base[label, b"data/proof.leaf"] = c.file(b"other")
    base["alpha", b"view/draft.leaf"] = i.entry("symlink", b"../tree/private/draft")
    missing = c.update(base, ("alpha", TARGET), puts={
        ("alpha", b"tree/temporary"): c.file(b"preview build"),
        ("alpha", b"tree/dir"): c.DIR,
        ("alpha", b"tree/dir/\x80"): c.file(b"three"),
    })
    cycle = c.update(missing, ("alpha", b"tree/dir/\x80"), puts={
        ("alpha", b"tree/dir"): c.file(b"replacement"),
        ("alpha", RELAY): i.entry("symlink", b"../" + SOURCE),
    })
    replaced = c.update(cycle, ("alpha", b"tree/temporary"),
                        puts={("alpha", RELAY): c.file(b"standalone")})
    return base, missing, missing, cycle, replaced, base


def graph(tree):
    inv = l.Inventory(INCLUDE, EXCLUDE)
    for (root, name), item in tree.items():
        target = None
        if item["kind"] == "symlink":
            target = (item["target"].encode() if item["target"] is not None
                      else bytes.fromhex(item["target_hex"]))
        inv.add(name, item["kind"], target, root)
    return inv


def visible_links(tree, index, statuses=(), mode="trace"):
    status = ("resolved", "missing", "missing", "cycle", "resolved", "resolved")[index]
    routes = {("alpha", SOURCE): (status, (SOURCE,) if index == 4 else (SOURCE, RELAY)),
              ("zulu", SOURCE): ("resolved", (SOURCE, RELAY))}
    return link_trace.report(graph(tree), routes, statuses, only=ONLY, mode=mode)


class RecordedQueries(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pq-recorded-queries-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.out = self.home / "results"
        self.out.mkdir()
        self.states = timeline()

    def recording(self, states):
        folder = self.home / "session Δ"
        folder.mkdir()
        members = {"base.pq": c.snapshot(states[0])[0]}
        for scan, a, b in zip(SCANS, states, states[1:]):
            members[f"step-{scan:020d}.delta"] = c.patch(a, b)
        for name in reversed(members):
            (folder / name).write_bytes(members[name])
            (folder / name).chmod(0o600)

        def unchanged():
            self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, members)
        self.addCleanup(unchanged)
        return folder

    def query(self, folder, command, *flags, rows, status=0, cutoff=None,
              saved="stream", sealed=True):
        args = ["--recording", folder, *flags]
        if cutoff is not None:
            args.extend(("--through-scan", str(cutoff)))
        if sealed:
            proof = self.home / "prefix.seal"
            proof.write_bytes(seal.seal_bytes(folder, (1 << 64) - 1 if cutoff is None else cutoff))
            args.extend(("--expect-seal", proof))
        wanted = b"".join(map(c.line, rows))
        for mode in ("ordinary", "stream"):
            with self.subTest(command=command, cutoff=cutoff, mode=mode, flags=flags):
                prior = set(self.out.iterdir())
                dest = self.out / f"report Δ {len(prior)}"
                save = saved in ("both", mode)
                extra = ["--stream-steps"] if mode == "stream" else []
                if save:
                    extra.extend(("--output", dest))
                p = subprocess.run([c.CLI, command, *args, *extra], cwd=self.home,
                                   capture_output=True, stdin=subprocess.DEVNULL, timeout=12)
                self.assertEqual(p.returncode, status, p.stderr[:400])
                self.assertEqual(p.stdout, b"" if save else wanted)
                self.assertEqual(set(self.out.iterdir()), prior | ({dest} if save else set()))
                if save:
                    self.assertEqual(dest.lstat().st_mode, stat.S_IFREG | 0o600)
                    self.assertEqual(dest.read_bytes(), wanted)

    def test_exact_views_through_gaps_identity_and_rollback(self):
        folder = self.recording(self.states)
        for cutoff in (0, 3, 51, 74, 1199, None):
            n = len(SCANS) if cutoff is None else bisect_right(SCANS, cutoff)
            tree = self.states[n]
            self.query(folder, "inspect", cutoff=cutoff, rows=i.reference(tree, labels=c.ROOTS),
                       saved="ordinary" if n % 2 else "stream")
            rows, failed = visible_links(tree, n)
            self.query(folder, "links", "--trace", "--only", ONLY[0], "--check", cutoff=cutoff,
                       rows=rows, status=int(failed), saved="stream" if n % 2 else "ordinary")

    def test_capture_policy_summary_and_top_k(self):
        folder = self.recording(self.states)
        profile = dict(schema="pathquill.filters.v1", include=INCLUDE, exclude=EXCLUDE)
        self.query(folder, "inspect", "--filters", cutoff=17, rows=[profile], saved="both")
        top = i.reference(self.states[2], labels=c.ROOTS, low=5, high=13, largest=4)
        self.assertEqual([r["size"] for r in top], [13, 5, 5, 5])
        self.query(folder, "inspect", "--largest", "4", "--chunk-entries", "1", "--min-bytes", "5",
                   "--max-bytes", "13", rows=top, cutoff=17, saved="both")
        summary = i.reference(self.states[3], labels=("empty", "alpha"), only=("tree/**",),
                              omit=("tree/temporary",), kinds=("file", "symlink"), summary=True)
        self.query(folder, "inspect", "--label", "empty", "--label", "alpha", "--summary",
                   "--only", "tree/**", "--omit", "tree/temporary", "--kind", "symlink", "--kind",
                   "file", rows=summary, cutoff=100, saved="ordinary", sealed=False)

    def test_hidden_failures_filtered_counts_and_empty_trace(self):
        folder = self.recording(self.states)
        policy = dict(schema="pathquill.filters.v1", include=ONLY, exclude=["tree", "data"])
        profile = self.home / "view.json"
        profile.write_bytes(c.line(policy))
        flags = ("--filters-from", profile, "--check")
        rows, failed = visible_links(self.states[1], 1, ("unresolved",), "summary")
        self.assertEqual([r["links"] for r in rows], [1, 0, 0])
        self.query(folder, "links", *flags, "--status", "unresolved", "--summary",
                   cutoff=16, rows=rows, status=int(failed))
        rows, failed = visible_links(self.states[3], 3, ("resolved",))
        self.assertFalse(failed)
        self.query(folder, "links", *flags, "--status", "resolved", "--trace", rows=rows,
                   cutoff=74, saved="ordinary")
        self.query(folder, "links", *flags, "--status", "cycle", "--status", "missing", "--trace",
                   rows=[], sealed=False)

    def test_actual_base_only_session(self):
        tree = self.states[0]
        folder = self.recording((tree,))
        self.query(folder, "inspect", rows=i.reference(tree, labels=c.ROOTS), sealed=False)
        self.query(folder, "links", rows=l.reference(graph(tree))[0], sealed=False)
        self.query(folder, "links", "--summary", "--label", "empty", "--check",
                   rows=l.reference(graph(tree), labels=("empty",))[1], saved="ordinary")


if __name__ == "__main__":
    unittest.main()
