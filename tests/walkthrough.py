"""Exercise CLI examples as argument vectors in generated, isolated directories.

Only the documented fixture operations have adapters here. Never pass Markdown
to a shell, recurse into make, or resolve a root outside the current fixture.
"""

from contextlib import ExitStack
import json
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve(strict=True)
DOCS = ("README.md", "docs/guide.md")
LOCATIONS = {"demo": ("project",), "work": ("assets", "build"), "pair": ("staged", "release")}
BINDINGS = ("--root", "--left", "--right")
FENCE = re.compile(r"^```sh\n(.*?)^```$", re.MULTILINE | re.DOTALL)


def statements(markdown):
    for block in FENCE.finditer(markdown):
        start = markdown.count("\n", 0, block.start()) + 2
        command = ""
        for offset, line in enumerate(block.group(1).splitlines()):
            if not command:
                first = start + offset
            if line.endswith("\\"):
                command += line[:-1]
                continue
            command += line
            if command.strip():
                yield first, command
            command = ""
        if command:
            raise ValueError(f"unfinished documentation command at line {first}")


def records(data):
    if data and not data.endswith(b"\n"):
        raise ValueError("incomplete NDJSON")
    return [json.loads(row) for row in data.split(b"\n")[:-1]]


class Walkthrough(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pathquill guide ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.folders = {}
        self.calls = []

    def expand(self, token):
        # The examples use a small, deliberate subset of shell syntax. Keep
        # relative glob operands intact and require explicit fixture variables.
        if "$" not in token:
            if re.fullmatch(r"[A-Za-z0-9_][\w.-]*=[A-Za-z0-9_][\w.-]*", token):
                return token  # A compose label rename, with no path components.
            if token.startswith("/") or "=" in token or ".." in token.split("/"):
                raise ValueError(f"unexpected operand {token!r}")
            return token
        match = re.fullmatch(r"([\w.-]+=)?\$(\w+)((?:/[\w.-]+)+)", token)
        if not match or match[2] not in self.folders:
            raise ValueError(f"unrecognized fixture path {token!r}")
        parts = match[3][1:].split("/")
        if any(part in (".", "..") for part in parts):
            raise ValueError("unsafe fixture path")
        path = self.folders[match[2]].joinpath(*parts)
        if match[1] and (len(parts) != 1 or parts[0] not in LOCATIONS[match[2]]):
            raise ValueError("undocumented root binding")
        return (match[1] or "") + str(path)

    def local(self, token):
        path = Path(token)
        self.assertTrue(path.is_absolute() and self.home in path.parents, token)
        return path

    def invoke(self, args, executable=CLI):
        for i, flag in enumerate(args):
            if flag in BINDINGS:
                label, sep, value = args[i + 1].partition("=")
                self.assertTrue(label and sep)
                self.assertTrue(self.local(value).is_dir())
        if args[0] == "watch":
            self.assertTrue("--scans" in args or "--duration-ms" in args, args)
            if "--scans" in args:
                self.assertIn(int(args[args.index("--scans") + 1]), range(1, 101))
            if "--duration-ms" in args:
                self.assertIn(int(args[args.index("--duration-ms") + 1]), range(1, 5001))
        # The session guide adds notice.txt between live observations.
        expected = int(args[0] == "check" and "--recording" in args and
                       str(self.folders["work"] / "downtime.delta") in args)
        with ExitStack() as stack:
            sink = subprocess.PIPE
            if args[-2:-1] == ["2>"]:
                sink = stack.enter_context(self.local(args[-1]).open("xb"))
                args = args[:-2]
            process = subprocess.run([executable, *args], stdin=subprocess.DEVNULL, cwd=self.home,
                                     stdout=subprocess.PIPE, stderr=sink, timeout=25)
        self.assertEqual(process.returncode, expected, (args, process.stderr))
        if args[0] in ("--version", "help"):
            self.assertIn(b"pathquill", process.stdout)
            return
        result = records(process.stdout)
        self.calls.append((args, result))
        for flag in ("--output", "--checkpoint", "--delta-output"):
            if flag in args:
                saved = self.local(args[args.index(flag) + 1])
                self.assertEqual(saved.lstat().st_mode, stat.S_IFREG | 0o600)
                records(saved.read_bytes())
                if flag == "--output":
                    self.assertEqual(process.stdout, b"")
        if expected:
            self.assertEqual([(r["event"], r["path"]) for r in result], [("added", "notice.txt")])

    def run_line(self, command):
        if command in ("make -j2", "make test", "make -s walkthrough") or re.fullmatch(
                r"make -s demo(?:-[a-z-]+)?", command):
            return  # The release verifier independently runs the build, tests and all demos.
        match = re.fullmatch(r"(\w+)=\$\(mktemp -d\)", command)
        if match:
            name = match[1]
            self.assertIn(name, LOCATIONS)
            self.assertNotIn(name, self.folders)
            folder = self.home / (name + " files")
            folder.mkdir(mode=0o700)
            self.folders[name] = folder
            return
        verb, *operands = shlex.split(command)
        args = [self.expand(value) for value in operands]
        if verb == "./pathquill":
            self.invoke(args)
        elif verb == "python3":
            dest = self.folders["work"] / "local"
            self.assertEqual(args, ["-I", "-S", "-B", "tools/install.py", "--prefix", str(dest)])
            proc = subprocess.run([sys.executable, *args], capture_output=True,
                                  stdin=subprocess.DEVNULL, cwd=ROOT, timeout=15)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual((dest / "bin/pathquill").read_bytes(), CLI.read_bytes())
            page = "share/man/man1/pathquill.1"
            self.assertEqual((dest / page).read_bytes(), (ROOT / "docs/pathquill.1").read_bytes())
        elif verb == "$work/local/bin/pathquill":
            installed = self.local(self.expand(verb))
            self.assertEqual(installed.lstat().st_mode, stat.S_IFREG | 0o755)
            self.invoke(args, installed)
        elif verb == "mkdir":
            if args[:2] == ["-m", "700"]:
                args = args[2:]
            for name in args:
                self.local(name).mkdir(mode=0o700)
        elif verb == "printf":
            text, redirect, file = args
            self.assertEqual(redirect, ">")
            self.assertRegex(text, r"^[a-z ]+\\n$")
            self.local(file).write_bytes(text[:-2].encode("ascii") + b"\n")
        elif verb == "cmp":
            first, second = map(self.local, args)
            self.assertEqual(first.read_bytes(), second.read_bytes())
        elif verb == "cat":
            path, = args
            self.assertTrue(records(self.local(path).read_bytes()))
        else:
            self.fail(f"unsupported fixture command {verb!r}")

    def play(self, document):
        contents = (ROOT / document).read_text(encoding="utf-8")
        for line, command in statements(contents):
            try:
                self.run_line(command)
            except Exception as exc:
                self.fail(f"{document}:{line} {command}\n{exc}")
        print(f"PASS  {document}   {len(self.calls)} native example invocations", flush=True)

    def test_readme(self):
        self.play(DOCS[0])
        actions = [args[0] for args, _ in self.calls]
        self.assertEqual(actions, ["snapshot", "snapshot", "verify", "diff", "watch", "check"])
        self.assertEqual(self.calls[2][1][0]["entries"], 1)
        diff, = self.calls[3][1]
        watch, = self.calls[4][1]
        self.assertEqual((diff["root"], diff["path"], diff["event"]), ("site", "banner.txt", "modified"))
        self.assertEqual((diff["before"]["size"], diff["after"]["size"]), (6, 6))
        self.assertNotEqual(diff["before"]["sha256"], diff["after"]["sha256"])
        self.assertGreater(watch.pop("scan"), 1)
        self.assertEqual(watch, diff)
        self.assertEqual(self.calls[-1][1], [])

    def test_guide(self):
        self.play(DOCS[1])
        work = self.folders["work"]

        installed_check, = [rows for args, rows in self.calls
                            if args == ["verify", str(work / "after.ndjson")]]
        self.assertTrue(installed_check[0]["valid"])
        self.assertEqual(installed_check[0]["entries"], 1)

        def compare(reference, *results):
            expected = (work / reference).read_bytes()
            for name in results:
                self.assertEqual((work / name).read_bytes(), expected, name)

        compare("after.ndjson", "observed.ndjson", "joined.ndjson", "bounded.ndjson",
                "batched.ndjson", "replayed.ndjson", "streamed-check.ndjson")
        compare("before.ndjson", "session/base.pq", "session-start.pq", "recovered-start.pq")
        found, quiet, singleton = [rows for args, rows in self.calls if "--sha256" in args]
        self.assertEqual([(r["root"], r["path"], r["size"]) for r in found], [("app", "config.txt", 6)])
        self.assertEqual([(r["root"], r["entries"]) for r in quiet], [("app", 0), ("art", 0)])
        self.assertEqual([(r["files"], r["groups"]) for r in singleton], [(1, 0)])
        compare("top-path.ndjson", "top-from-steps.ndjson")
        leader, = records((work / "top-path.ndjson").read_bytes())
        self.assertEqual((leader["root"], leader["path"], leader["changes"]), ("app", "config.txt", 2))
        compare("undo.delta", "reverse-chain.delta")
        compare("last.ndjson", "resumed.ndjson", "watched.ndjson", "session-final.pq",
                "continuation/base.pq", "accepted.pq", "fully-settled.pq")
        step = "step-00000000000000000001.delta"
        compare("combined.delta", "watched.delta", "session-net.delta", "session/" + step)
        compare("downtime.delta", "continuation/" + step)
        settled, quiet_resume = [rows for args, rows in self.calls if "--wait-settled" in args]
        self.assertEqual([(r["scan"], r["path"], r["event"]) for r in settled],
                         [(2, "config.txt", "modified")])
        self.assertEqual(quiet_resume, [])
        metric, = records((work / "quiet-resume.ndjson").read_bytes())
        self.assertEqual((metric["schema"], metric["scan"]), ("pathquill.scan.v1", 1))
        grouped, = [rows for args, rows in self.calls
                    if args[0] == "inspect" and "--depth" in args and "--output" not in args]
        self.assertEqual(grouped, [dict(schema="pathquill.footprint.v1", root="app", path=".",
                                        depth=1, entries=1, files=1, dirs=0, symlinks=0, fifos=0,
                                        sockets=0, blocks=0, chars=0, bytes=6)])
        self.assertEqual(records((work / "folders.ndjson").read_bytes()), grouped)
        file_edits, link_replacements = [rows for args, rows in self.calls
                                         if args[0] == "diff" and "--kind" in args]
        self.assertEqual([(r["path"], r["event"]) for r in file_edits],
                         [("config.txt", "modified")])
        self.assertEqual(link_replacements, [])
        accepted, = [rows for args, rows in self.calls if "--limit-settled" in args]
        self.assertEqual([(r["scan"], r["path"], r["event"]) for r in accepted],
                         [(1, "config.txt", "modified")])
        quiet_watch, backlog = [rows for args, rows in self.calls if "--max-events" in args]
        self.assertEqual(quiet_watch, [])
        self.assertEqual([(r["scan"], r["root"], r["modified"], r["changes"]) for r in backlog],
                         [(1, "app", 1, 1)])
        pair = self.folders["pair"]
        timeline = (pair / "timeline.ndjson").read_bytes()
        self.assertEqual((pair / "timeline-from-steps.ndjson").read_bytes(), timeline)
        self.assertEqual([(r["step"], r["path"], r["event"]) for r in records(timeline)],
                         [(1, "install.txt", "removed"), (1, "setup.txt", "added"),
                          (2, "install.txt", "added"), (2, "setup.txt", "removed")])
        events, none = [rows for args, rows in self.calls
                        if "--transitions" in args and "--order" not in args]
        self.assertEqual([(r["path"], r["step"], r["scan"], r["event"]) for r in events],
                         [("config.txt", 1, None, "modified"), ("config.txt", 2, None, "modified")])
        self.assertEqual(events[0]["before"], events[1]["after"])
        self.assertEqual(events[0]["after"], events[1]["before"])
        self.assertEqual(none, [])
        restored, filtered = [rows for args, rows in self.calls
                              if "--min-changes" in args and "--transitions" not in args]
        self.assertEqual([(r["root"], r["path"], r["net"], r["changes"]) for r in restored],
                         [("app", "config.txt", "restored", 2)])
        self.assertEqual([(r["step"], r["root"], r["changes"]) for r in filtered],
                         [(1, "app", 0), (1, "art", 0), (2, "app", 0), (2, "art", 0)])
        growth, groups, copies = [rows for args, rows in self.calls
                                  if args[0] in ("growth", "duplicates") and "--recording" in args]
        self.assertEqual((growth, copies), ([], []))
        self.assertEqual([(r["files"], r["bytes"], r["groups"]) for r in groups], [(1, 6, 0)])
        self.assertEqual((work / "recorded-copies.ndjson").read_bytes(), b"")
        direct, saved, equal = [rows for args, rows in self.calls
                                if args[0] == "diff" and "--recording" in args]
        self.assertEqual([(r["root"], r["path"], r["event"]) for r in direct],
                         [("app", "config.txt", "modified")])
        self.assertEqual(records((work / "recorded-changes.ndjson").read_bytes()), direct)
        self.assertEqual(saved, [])
        self.assertEqual([(r["root"], r["changes"]) for r in equal], [("app", 0), ("art", 0)])
        window, quiet = [rows for args, rows in self.calls
                         if args[0] == "history" and "--after-scan" in args]
        self.assertEqual([(r["root"], r["step"], r["scan"], r["changes"]) for r in window],
                         [("app", 1, 1, 1), ("art", 1, 1, 0)])
        self.assertEqual([(r["root"], r["snapshots"], r["changes"]) for r in quiet],
                         [("app", 1, 0), ("art", 1, 0)])
        compare("inventory.ndjson", "by-size.ndjson")
        compare("filters.json", "session-filters.json")
        ranked, = records((work / "session-ranking.ndjson").read_bytes())
        _, final = records((work / "last.ndjson").read_bytes())
        self.assertEqual(ranked, dict(schema="pathquill.entry.v1", **final))
        compare("changes.ndjson", "paired.ndjson")
        for report in ("copies", "by-directory", "growth", "link-steps"):
            self.assertEqual((work / (report + ".ndjson")).read_bytes(), b"")
        diagnostics = records((work / "debounce.ndjson").read_bytes())
        self.assertEqual(diagnostics, [
            dict(schema="pathquill.debounce.v1", scan=1, started=1, updated=0,
                 canceled=0, pending=1, settled=0, forced=0, selected=0),
            dict(schema="pathquill.debounce.v1", scan=2, started=0, updated=0,
                 canceled=0, pending=0, settled=1, forced=1, selected=1)])
        observed, = [rows for args, rows in self.calls if "--debounce-stats" in args]
        self.assertEqual([(r["scan"], r["path"], r["event"]) for r in observed],
                         [(2, "config.txt", "modified")])
        stats = records((work / "scans.ndjson").read_bytes())
        self.assertEqual([r["scan"] for r in stats], [1, 2, 3, 4, 5])
        self.assertEqual([r["hashed_files"] for r in stats], [2, 0, 0, 2, 0])
        self.assertEqual([r["cache_hits"] for r in stats], [0, 2, 2, 0, 2])
        summary, = next(rows for args, rows in self.calls
                        if args[0] == "inspect" and str(work / "relocated.ndjson") in args)
        self.assertEqual((summary["files"], summary["bytes"]), (2, 25))

    def test_only_fixture_operations_are_accepted(self):
        self.run_line("demo=$(mktemp -d)")
        for line in ("cat /outside", "mkdir $demo/../unsafe", "mkdir $(anything)",
                     "./pathquill watch --root site=../other", "./pathquill watch --max-events 1",
                     "./pathquill watch --duration-ms 60000", "arbitrary-program"):
            with self.assertRaises((ValueError, AssertionError)):
                self.run_line(line)
        self.assertEqual(self.calls, [])
        self.assertEqual(list(self.folders["demo"].iterdir()), [])


if __name__ == "__main__":
    unittest.main()
