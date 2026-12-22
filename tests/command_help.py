"""Keep the offline help index and per-command option lists in sync."""

from pathlib import Path
import re
import shlex
import json
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve()
LIVE = {"root", "jobs", "stats", "limit-entries", "limit-bytes", "limit-file-bytes"}
CAPTURE = {"include", "exclude", "filters-from"}
SELECT = {"label", "only", "omit", "filters-from"}
REPORT = {"moves", "event", "kind", "ignore-mode", "summary"}
OPTIONS = {
    "snapshot": LIVE | CAPTURE | {"output", "chunk-entries"},
    "compose": {"label", "rename", "output"},
    "explain": CAPTURE | {"check", "output"},
    "watch": LIVE | CAPTURE | SELECT | {
        "from", "step", "checkpoint", "delta-output", "interval-ms", "debounce-ms", "max-delay-ms", "idle-ms",
        "scans", "duration-ms", "max-events", "hash-cache", "rehash-every", "until-change", "wait-settled", "event", "kind", "ignore-mode", "summary", "check",
        "limit-pending", "limit-settled", "debounce-stats", "unstable-retries", "record-steps", "recording", "through-scan", "expect-seal",
    },
    "check": LIVE | SELECT | REPORT | {"step", "checkpoint", "delta-output", "chunk-entries",
                                      "stream-steps", "recording", "through-scan", "expect-seal"},
    "compare": (LIVE - {"root"}) | {"left", "right", "check", "output", "chunk-entries"} | CAPTURE | SELECT | REPORT,
    "diff": SELECT | REPORT | {"check", "output", "chunk-entries", "recording", "through-scan",
                               "after-scan", "stream-steps", "expect-seal"},
    "growth": SELECT | {"output", "chunk-entries", "depth", "direction", "largest", "min-bytes", "check",
                         "recording", "through-scan", "after-scan", "expect-seal", "stream-steps"},
    "history": SELECT | {"order", "most-changed", "chunk-entries", "transitions", "event", "kind", "ignore-mode", "net", "min-changes", "after-scan", "summary", "by-step", "check", "step", "stream-steps", "output", "recording", "through-scan", "expect-seal"},
    "inspect": SELECT | {"depth", "sha256", "check", "recording", "through-scan", "expect-seal", "stream-steps",
                          "chunk-entries", "kind", "min-bytes", "max-bytes", "largest", "filters",
                          "summary", "output"},
    "links": SELECT | {"recording", "through-scan", "expect-seal", "stream-steps",
                        "summary", "check", "output", "status", "trace"},
    "duplicates": SELECT | {"sha256", "summary", "check", "min-bytes", "max-bytes", "output", "chunk-entries",
                             "recording", "through-scan", "expect-seal", "stream-steps"},
    "verify": {"output", "stream-steps", "recording", "through-scan", "expect-seal"},
    "seal": {"recording", "through-scan", "stream-steps", "output"},
    "delta": {"output"},
    "replay": {"output", "stream-steps", "recording", "through-scan", "expect-seal"},
    "squash": {"output", "stream-steps", "recording", "through-scan", "expect-seal", "after-scan", "reverse"},
}


def switches(text):
    return set(re.findall(r"--([a-z][a-z0-9-]*)", text)) - {"version", "help"}


class Help(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory(prefix="pq-command-help-")
        self.addCleanup(box.cleanup)
        self.work = Path(box.name)

    def info(self, *args, status=0):
        p = subprocess.run([CLI, *args], capture_output=True, cwd=self.work,
                           stdin=subprocess.DEVNULL, timeout=8)
        self.assertEqual(p.returncode, status, (args, p.stderr))
        self.assertEqual(list(self.work.iterdir()), [])
        if status:
            self.assertFalse(p.stdout)
            self.assertTrue(p.stderr)
            return ""
        self.assertFalse(p.stderr)
        self.assertTrue(p.stdout.endswith(b"\n"))
        return p.stdout.decode()

    def test_index_lists_commands_and_options(self):
        index = self.info("help")
        self.assertEqual(index, self.info("--help"))
        self.assertEqual(index, self.info("-h"))
        for name in OPTIONS:
            self.assertRegex(index, rf"\b{name}\b")
        self.assertEqual(switches(index), set().union(*OPTIONS.values()))

    def test_focused_help_and_aliases(self):
        for name, options in OPTIONS.items():
            with self.subTest(command=name):
                page = self.info(name, "--help")
                self.assertEqual(page, self.info("help", name))
                self.assertEqual(page, self.info(name, "-h"))
                self.assertIn(f"pathquill {name}", page)
                self.assertEqual(switches(page), options)

    def test_all_help_examples_are_runnable(self):
        # Extract native argument lists. No shell or other executable is used.
        samples = {}
        for name in OPTIONS:
            page = self.info("help", name).split("\nExample", 1)
            self.assertEqual(len(page), 2, name)
            samples[name] = [shlex.split(line) for line in page[1].splitlines()
                             if line.startswith("  pathquill ")]
            self.assertTrue(samples[name], name)

        def execute(name, code):
            outputs = []
            for args in samples[name]:
                self.assertEqual(args[:2], ["pathquill", name])
                proc = subprocess.run([CLI, *args[1:]], cwd=self.work, timeout=10,
                                      capture_output=True, stdin=subprocess.DEVNULL)
                self.assertEqual(proc.returncode, code, (args, proc.stderr))
                outputs.append([json.loads(row) for row in proc.stdout.splitlines()])
            return outputs

        tree = self.work / "src"
        tree.mkdir()
        (tree / "text.txt").write_bytes(b"first")
        (tree / "old.txt").write_bytes(b"same")
        execute("snapshot", 0)
        combined = execute("compose", 0)[0]
        self.assertEqual(combined[0]["roots"], ["release"])
        self.assertEqual([row["root"] for row in combined[1:]], ["release", "release"])
        self.assertEqual([r["decision"] for r in execute("explain", 0)[0]],
                         ["selected", "excluded"])
        self.assertTrue(execute("verify", 0)[0][0]["valid"])
        (tree / "text.txt").write_bytes(b"final")
        (tree / "old.txt").rename(tree / "new.txt")
        self.assertEqual(execute("check", 1)[0][0]["event"], "modified")
        release = self.work / "release"
        release.mkdir()
        (release / "old.txt").write_bytes(b"same")
        moved, saved = execute("compare", 1)
        self.assertEqual(saved, [])
        review = (self.work / "review.ndjson").read_bytes()
        self.assertEqual([(r["event"], r["path"]) for r in map(json.loads, review.splitlines())],
                         [("added", "new.txt"), ("removed", "old.txt"), ("added", "text.txt")])
        self.assertEqual([(r["event"], r["from_path"], r["path"]) for r in moved],
                         [("moved", "old.txt", "new.txt")])
        first = (self.work / "base.pq").read_bytes()
        last = (self.work / "current.pq").read_bytes()
        (self.work / "middle.pq").write_bytes(last)
        (self.work / "final.pq").write_bytes(first)
        execute("delta", 0)
        session = self.work / "session"
        session.mkdir()
        (session / "base.pq").write_bytes(first)
        (session / "step-00000000000000000042.delta").write_bytes((self.work / "edit.delta").read_bytes())
        moved, saved, recorded = execute("diff", 1)
        self.assertEqual(moved[0]["event"], "moved")
        self.assertEqual(saved, [])
        diff = (self.work / "moves.ndjson").read_bytes()
        self.assertEqual([r["event"] for r in map(json.loads, diff.splitlines())], ["moved", "modified"])
        self.assertEqual(recorded, list(map(json.loads, diff.splitlines())))
        groups, recorded_groups, saved, subset = execute("duplicates", 0)
        self.assertEqual((subset[0]["files"], subset[0]["groups"]), (1, 0))
        self.assertEqual(groups[0]["groups"], 0)
        self.assertEqual(saved, [])
        self.assertEqual((self.work / "copies.ndjson").read_bytes(), b"")
        self.assertEqual(groups, recorded_groups)
        self.assertEqual(execute("growth", 0), [[], [], []])
        self.assertEqual((self.work / "growth.ndjson").read_bytes(), b"")
        self.assertEqual(execute("seal", 0), [[]])
        seal = json.loads((self.work / "session.seal").read_bytes())
        self.assertEqual((seal["schema"], seal["last_scan"]), ("pathquill.recording-seal.v1", 42))
        links, trace, session_links = execute("links", 0)
        self.assertEqual(links[0]["links"], 0)
        self.assertEqual(trace, [])
        self.assertEqual((self.work / "trace.ndjson").read_bytes(), b"")
        self.assertEqual(session_links, links)
        listed, grouped, profile, saved, ranked, endpoint, hit = execute("inspect", 0)
        self.assertEqual([(r["schema"], r["path"], r["depth"], r["files"], r["bytes"])
                          for r in grouped], [("pathquill.footprint.v1", ".", 1, 2, 9)])
        self.assertEqual(hit, listed[:1])
        self.assertEqual(listed[0]["path"], "text.txt")
        self.assertEqual((profile, saved, ranked), ([], [], []))
        ranks = (self.work / "ranked.ndjson").read_bytes()
        self.assertEqual(list(map(json.loads, ranks.splitlines())), listed)
        inventory = (self.work / "inventory.ndjson").read_bytes()
        self.assertEqual([row["path"] for row in map(json.loads, inventory.splitlines())],
                         ["old.txt", "text.txt"])
        self.assertEqual([r["path"] for r in endpoint], ["new.txt", "text.txt"])
        full, stepped, saved, by_step, edits, restored, window, ranked, timeline = execute("history", 1)
        self.assertEqual([(r["step"], r["path"]) for r in timeline],
                         [(step, path) for step in (1, 2) for path in ("new.txt", "old.txt", "text.txt")])
        self.assertEqual([(r["path"], r["changes"]) for r in ranked], [("new.txt", 2), ("old.txt", 2)])
        self.assertEqual([(r["path"], r["step"], r["scan"], r["event"]) for r in edits],
                         [("new.txt", 2, None, "removed"), ("old.txt", 1, None, "removed")])
        self.assertEqual([(r["path"], r["changes"], r["net"]) for r in restored],
                         [("old.txt", 2, "restored"), ("text.txt", 2, "restored")])
        self.assertEqual([(r["step"], r["scan"], r["changes"]) for r in window], [(1, 42, 3)])
        self.assertEqual([(r["step"], r["scan"], r["changes"], r["bytes_delta"]) for r in by_step],
                         [(1, None, 3, 0), (2, None, 3, 0)])
        self.assertEqual(saved, [])
        detail = [json.loads(row) for row in (self.work / "activity.ndjson").read_bytes().splitlines()]
        self.assertEqual(len(detail), stepped[0]["paths"])
        self.assertEqual([row["path"] for row in detail], ["new.txt", "old.txt", "text.txt"])
        self.assertEqual(full[0]["net_changes"], 0)
        self.assertEqual((stepped[0]["snapshots"], stepped[0]["net_changes"]), (2, 3))
        self.assertEqual(execute("squash", 0), [[], []])
        undo = json.loads((self.work / "undo.delta").read_bytes().splitlines()[0])
        self.assertEqual((undo["base"], undo["target"], undo["changes"]),
                         (json.loads(last.splitlines()[0])["sha256"], json.loads(first.splitlines()[0])["sha256"], 3))
        self.assertEqual((self.work / "combined.delta").read_bytes(),
                         (self.work / "edit.delta").read_bytes())
        execute("replay", 0)
        self.assertEqual((self.work / "rebuilt.pq").read_bytes(), last)
        self.assertEqual(execute("watch", 0), [[], [], [], [], []])

    def test_invalid_help_never_starts_a_command(self):
        for args in [("missing", "--help"), ("help", "invalid"), ("help", "diff", "extra"),
                     ("snapshot", "--help", "extra"), ("help", "--version")]:
            with self.subTest(args=args):
                self.info(*args, status=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
