"""Black-box path-selection oracle. Run python3 tests/explain.py ./pathquill -v."""

import hashlib
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve()
SEED = 0xE1A1
INCLUDE = ("src/*.py", "exact", "src/**/*.py", "docs/guide?.md", "assets/??.bin", "src/*.py")
EXCLUDE = ("src/private", "src/pri*", "**/generated", "blocked", "unused/secret",
           "src/raw-?", "exact/*", "src/private")
QUERIES = (
    b"src", b"src/main.py", b"src/private/main.py", b"src/generated/data.py",
    b"src/\xff.py", b"src/raw-\xfe/test.py", b"src/main.py", b"src/not.txt",
    b"assets/\xff.bin/child", "assets/é.bin".encode(), b"assets/x.bin",
    b"docs/guide1.md", b"docs/a/other", b"exact", b"exact/child",
    b"blocked/child", b"unused/secret", b"other",
)


def line(record):
    return json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def raw(name, value):
    if value is None:
        return {name: None}
    try:
        return {name: value.decode()}
    except UnicodeDecodeError:
        return {name: None, name + "_hex": value.hex()}


class Pattern:
    """Independent finite-state matcher over slash-delimited byte components."""

    def __init__(self, text):
        self.text = text
        self.parts = []
        for part in text.encode().split(b"/"):
            expr = re.escape(part).replace(rb"\*", b".*").replace(rb"\?", b".")
            self.parts.append(None if part == b"**" else re.compile(expr, re.DOTALL))

    def closure(self, states):
        # ** consumes zero components as well as looping on a whole component.
        for i, part in enumerate(self.parts):
            if i in states and part is None:
                states.add(i + 1)
        return states

    def step(self, states, component):
        output = set()
        for pos in states:
            if pos == len(self.parts):
                continue
            part = self.parts[pos]
            if part is None:
                output.add(pos)
            elif part.fullmatch(component) is not None:
                output.add(pos + 1)
        return self.closure(output)


def explain(name, allow, deny):
    rules = allow + deny
    states = {p: p.closure({0}) for p in rules}
    parts = name.split(b"/")

    def row(decision, selected=None, blocked=None, excluded=None, descend=False):
        return dict(schema="pathquill.explain.v1", **raw("path", name), decision=decision,
                    include_pattern=selected, **raw("blocked_at", blocked),
                    exclude_pattern=excluded, descend=descend)

    for i, part in enumerate(parts, 1):
        states = {p: p.step(states[p], part) for p in rules}
        hit = next((p.text for p in deny if len(p.parts) in states[p]), None)
        if hit is not None:
            return row("excluded", blocked=b"/".join(parts[:i]), excluded=hit)
        # Any state before the terminal state can consume a future child.
        descend = not allow or any(any(pos < len(p.parts) for pos in states[p]) for p in allow)
        if not descend and i < len(parts):
            return row("pruned", blocked=b"/".join(parts[:i]))
    hit = next((p.text for p in allow if len(p.parts) in states[p]), None)
    return row("selected" if hit or not allow else "unmatched", selected=hit, descend=descend)


def expected(names, include=(), exclude=()):
    allow = [Pattern(p) for p in sorted(set(include))]
    deny = [Pattern(p) for p in sorted(set(exclude))]
    return [explain(path, allow, deny) for path in names]


def inline(include, exclude):
    return [arg for option, items in (("--include", include), ("--exclude", exclude))
            for pattern in items for arg in (option, pattern)]


def donor():
    header = dict(schema="pathquill.snapshot.v1", roots=["onlyThePolicyMatters"],
                  include=sorted(set(INCLUDE)), exclude=sorted(set(EXCLUDE)), entries=1)
    item = dict(root="onlyThePolicyMatters", path="src/main.py", kind="file", mode="0640",
                size=0, sha256=hashlib.sha256(b"").hexdigest())
    body = line(item)
    header["sha256"] = hashlib.sha256(line(header) + body).hexdigest()
    return line(header) + body


def random_case(seed):
    rng = random.Random(seed)
    names = (b"src", b"data", b"a", b"b", b"abc", b"1.py", b".dot", b"obj", b"X",
             b"two words", b"\x01", b"\xff", b"\xfe.py", b"quote\n\"\\", "雪".encode())
    patterns = ("src", "data", "a", "b", "*", "?", "??", "???", ".*", "*.py", "a*",
                "1.py", "src", "雪", "**", "obj", "a?c", "X", "[abc]", "**")

    def globs():
        return ["/".join(rng.choice(patterns) for _ in range(rng.randint(1, 4)))
                for _ in range(rng.randint(0, 6))]
    queries = [b"/".join(rng.choice(names) for _ in range(rng.randint(1, 5))) for _ in range(56)]
    return queries + queries[:3], globs(), globs()


class Explain(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="pathquill-explain-")
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name)
        profile = dict(exclude=EXCLUDE, include=INCLUDE, schema="pathquill.filters.v1")
        (cls.base / "profile.json").write_text(json.dumps(profile, indent=2), encoding="utf-8")
        (cls.base / "donor").write_bytes(donor())
        (cls.base / "corrupt").write_bytes(donor().replace(b"src/main.py", b"src/evil.py"))

    def invoke(self, args, status, output=b"", command="explain"):
        p = subprocess.run([CLI, command, *args], cwd=self.base, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=12)
        self.assertEqual(p.returncode, status, (args[:8], p.stderr[:300], p.stdout[:100]))
        if status == 2:
            self.assertTrue(p.stderr)
        if p.stdout != output:
            idx = next((i for i, (a, b) in enumerate(zip(p.stdout, output)) if a != b),
                       min(len(p.stdout), len(output)))
            section = slice(max(0, idx - 100), idx + 180)
            self.fail(f"byte {idx}: got {p.stdout[section]!r}, wanted {output[section]!r}")
        return p.stdout

    def compare(self, names, include=(), exclude=(), source=None, separator=False):
        rows = expected(names, include, exclude)
        output = b"".join(map(line, rows))
        code = int(any(r["decision"] != "selected" for r in rows))
        flags = ["--filters-from", source] if source else inline(include, exclude)
        args = [*flags, *(["--"] if separator else []), *names]
        self.invoke(args, 0, output)
        self.invoke(["--check", *args], code, output)
        return rows

    def test_prefix_precedence_pruning_and_sorted_explanations(self):
        rows = self.compare(QUERIES, INCLUDE, EXCLUDE)
        self.assertEqual(rows[1]["include_pattern"], "src/**/*.py")
        self.assertEqual((rows[2]["blocked_at"], rows[2]["exclude_pattern"]),
                         ("src/private", "src/pri*"))
        self.assertEqual(rows[5]["blocked_at_hex"], b"src/raw-\xfe".hex())
        self.assertEqual((rows[7]["decision"], rows[7]["descend"]), ("unmatched", True))
        self.assertEqual((rows[8]["decision"], rows[8]["blocked_at_hex"]),
                         ("pruned", b"assets/\xff.bin".hex()))
        self.assertEqual((rows[13]["decision"], rows[13]["descend"]), ("selected", False))
        self.assertEqual((rows[14]["decision"], rows[14]["blocked_at"]), ("pruned", "exact"))
        self.assertEqual(rows[15]["decision"], "excluded")
        self.assertEqual((rows[16]["decision"], rows[16]["blocked_at"]), ("pruned", "unused"))
        self.compare(QUERIES, INCLUDE, EXCLUDE, source="profile.json")
        self.compare(QUERIES, INCLUDE, EXCLUDE, source="donor")

    def test_unrestricted_globstar_and_ignored_future_exclusions(self):
        self.compare((b".dot", b"a/b", b"a/b", b"\xff", b'quote"\n\\', "雪".encode()))
        self.compare((b"tree", b"tree/child", b"tree/child/grandchild"), ("tree/**/**",))
        self.compare((b"tree", b"tree/a"), (), ("tree/*",))
        self.compare((b"tree", b"tree/file.txt", b"tree/src/test.cc", b"a/literal"),
                     ("**/*.txt", "tree/**/test.??", "tree/**/test.cc", "a/literal"),
                     ("tree/src/**", "tree/src/test.cc"))
        self.compare((b"[ab]", b"a", b"\\", b".hidden"), ("[ab]", "\\", ".hidden"))

    def test_argument_order_flag_like_paths_and_size_edges(self):
        self.compare((b"--help", b"-h", b"--check", b"--", b"-", b"--include", b"--root=sample",
                      b" -- ", b"--check"), separator=True)
        maximum = b"/".join([b"x"] * 513)
        # A purely lexical path may exceed the system's pathname lookup limit.
        long_name = b"/".join([b"a" * 100] * 55)
        self.compare((b"z" * 255, "é".encode() * 127 + b"q", maximum, long_name, b"\xff" * 255))
        self.compare((maximum,), ("**/x",))

    def test_late_invalid_argument_never_leaks_a_decision(self):
        for name in (b"", b"/a", b"/", b"a/", b".", b"..", b"a/./x", b"x/../z", b"a//b",
                     b"x" * 256, "é".encode() * 128, b"/".join([b"x"] * 514)):
            with self.subTest(name=name[:24], length=len(name)):
                self.invoke(["--check", "valid", name], 2)
        for args in (
            [], ["--check"], ["--include", "a**b", "path"], ["--exclude", "a//b", "path"],
            ["--include", b"\xff", "path"], ["--root", "lab=.", "x"],
            ["--label", "lab", "x"], ["--only", "a", "x"], ["--filters-from", "corrupt", "x"],
            ["--include", "*", "--filters-from", "profile.json", "x"],
            ["--filters-from", "donor", "--exclude", "*", "x"],
        ):
            with self.subTest(args=args):
                self.invoke(args, 2)

    def test_no_lookup_of_hypothetical_names_but_protect_filter_inputs(self):
        probe = self.base / "probe"
        probe.write_bytes(b"regular file backing diagnostics\n")
        (self.base / "dangling").symlink_to("not-here")
        os.mkfifo(self.base / "fifo")
        names = [b"probe", b"probe/hypothetical", b"fifo/hypothetical", b"dangling", b"probe"]
        before = probe.read_bytes()
        with probe.open("ab") as sink:
            p = subprocess.run([CLI, "explain", "--check", *names], cwd=self.base,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=sink, timeout=8)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout, b"".join(map(line, expected(names))))
        self.assertEqual(probe.read_bytes(), before)
        for source in ("donor", "profile.json"):
            target = self.base / source
            alias = self.base / f"alias-{source}"
            os.link(target, alias)
            original = target.read_bytes()
            for channel in ("stderr", "stdout"):
                with self.subTest(source=source, channel=channel), alias.open("ab") as sink:
                    streams = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, channel: sink}
                    p = subprocess.run([CLI, "explain", "--filters-from", source, "src/main.py"],
                                       cwd=self.base, stdin=subprocess.DEVNULL, timeout=8, **streams)
                    self.assertEqual(p.returncode, 2)
                    self.assertFalse(p.stdout)
                    self.assertEqual(target.read_bytes(), original)

    def test_seeded_differential(self):
        for seed in range(SEED, SEED + 24):
            with self.subTest(seed=hex(seed)):
                self.compare(*random_case(seed))

    def test_predicted_selection_and_descent_match_a_small_generated_capture(self):
        root = self.base / "tree"
        files = (b"src/main.py", b"src/\xff.py", b"src/sub/test.py", b"src/sub/data.bin",
                 b"src/private/skip.py", b"src/generated/skip.py", b"docs/guideA.md",
                 b"docs/other/wrong.md", b"else/secret", b"exact/invisible", b"blocked/leaf")
        queries = set(files)
        folders = set()
        for name in files:
            target = root / os.fsdecode(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"x")
            parts = name.split(b"/")
            folders.update(b"/".join(parts[:i]) for i in range(1, len(parts)))
        queries.update(folders)
        ordered = sorted(queries)
        rows = self.compare(ordered, INCLUDE, EXCLUDE)
        p = subprocess.run([CLI, "snapshot", "--root", "case=tree", "--stats", *inline(INCLUDE, EXCLUDE)],
                           cwd=self.base, stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        _, *captured = [json.loads(row) for row in p.stdout.split(b"\n")[:-1]]
        actual = [row["path"].encode() if row["path"] is not None else bytes.fromhex(row["path_hex"])
                  for row in captured]
        pairs = list(zip(ordered, rows))
        self.assertEqual(actual, [path for path, row in pairs if row["decision"] == "selected"])
        visited = [row for path, row in pairs if path in folders and row["decision"] in ("selected", "unmatched")]
        stats = json.loads(p.stderr)
        self.assertEqual(stats["directories"], 1 + sum(row["descend"] for row in visited))
        self.assertEqual(stats["pruned_dirs"], sum(not row["descend"] for row in visited))


if __name__ == "__main__":
    unittest.main()
