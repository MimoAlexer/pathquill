"""Offline link resolution oracle. Run python3 tests/links.py ./pathquill -v."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve()
ROOTS = ("alpha", "empty", "zulu")
STATUSES = ("resolved", "missing", "unrecorded", "absolute", "escape",
            "not_directory", "cycle", "depth_limit")
SEED = 0x118A0


def line(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def raw(name, value):
    try:
        return {name: value.decode()}
    except UnicodeDecodeError:
        return {name: None, name + "_hex": value.hex()}


def matcher(pattern):
    expr = b""
    for part in pattern.encode().split(b"/"):
        expr += (b"(?:[^/]+/)*" if part == b"**" else
                 re.escape(part).replace(rb"\*", b"[^/]*").replace(rb"\?", b"[^/]") + b"/")
    return re.compile(expr).fullmatch


def selector(include, exclude):
    allow, deny = list(map(matcher, include)), list(map(matcher, exclude))

    def selected(path):
        key = path + b"/"
        if allow and not any(rule(key) for rule in allow):
            return False
        prefixes = (key[:i + 1] for i, c in enumerate(key) if c == ord("/"))
        return not any(rule(part) for part in prefixes for rule in deny)
    return selected


class Inventory:
    """A flat manifest. No source path or target is passed to the filesystem."""

    def __init__(self, include=(), exclude=()):
        self.include, self.exclude = sorted(include), sorted(exclude)
        self.captured = selector(self.include, self.exclude)
        self.rows = {label: {} for label in ROOTS}

    def add(self, name, kind="file", target=None, root="alpha"):
        if name in self.rows[root] or not self.captured(name):
            raise ValueError((root, name))
        self.rows[root][name] = kind, target

    def link(self, name, target, root="alpha"):
        self.add(name, "symlink", target, root)

    def seal(self):
        body = []
        for root, entries in self.rows.items():
            for name, (kind, target) in sorted(entries.items()):
                mode = {"dir": "0755", "symlink": "0777"}.get(kind, "0640")
                row = dict(root=root, **raw("path", name), kind=kind, mode=mode)
                if kind == "file":
                    row.update(size=len(name), sha256=hashlib.sha256(name).hexdigest())
                if kind == "symlink":
                    row.update(raw("target", target))
                body.append(line(row))
        header = dict(schema="pathquill.snapshot.v1", roots=ROOTS, include=self.include,
                      exclude=self.exclude, entries=len(body))
        payload = b"".join(body)
        header["sha256"] = hashlib.sha256(line(header) + payload).hexdigest()
        return line(header) + payload


class Unresolved(Exception):
    pass


def resolve(inv, root, source):
    """Recursion scopes active expansions. Hops accumulate across returned calls."""
    entries = inv.rows[root]
    hops = 0

    def follow(link, active):
        nonlocal hops
        if link in active:
            raise Unresolved("cycle")
        if hops == 40:
            raise Unresolved("depth_limit")
        hops += 1
        target = entries[link][1]
        if target.startswith(b"/"):
            raise Unresolved("absolute")
        parent = tuple(link.split(b"/")[:-1])
        kind = "dir"
        for part in target.split(b"/"):
            # Empty components preserve the directory requirement of a trailing slash.
            if kind != "dir":
                raise Unresolved("not_directory")
            if part in (b"", b"."):
                continue
            if part == b"..":
                if not parent:
                    raise Unresolved("escape")
                parent = parent[:-1]
                continue
            child = parent + (part,)
            key = b"/".join(child)
            if key in entries:
                kind = entries[key][0]
            elif any(name.startswith(key + b"/") for name in entries):
                kind = "dir"
            elif len(part) > 255 or len(child) > 513 or not inv.captured(key):
                raise Unresolved("unrecorded")
            else:
                raise Unresolved("missing")
            if kind == "symlink":
                parent, kind = follow(key, active | {link})
            else:
                parent = child
        return parent, kind

    try:
        parts, kind = follow(source, frozenset())
        return "resolved", hops, b"/".join(parts) or b".", kind
    except Unresolved as error:
        return str(error), hops, None, None


def reference(inv, labels=(), only=(), omit=()):
    selected = selector(only, omit)
    details, summaries = [], []
    for root in sorted(labels or ROOTS):
        counts = Counter()
        for name, (kind, target) in sorted(inv.rows[root].items()):
            if kind != "symlink" or not selected(name):
                continue
            status, hops, path, final_kind = resolve(inv, root, name)
            counts[status] += 1
            row = dict(schema="pathquill.link.v1", root=root, **raw("path", name),
                       **raw("target", target), status=status, hops=hops)
            row.update(raw("resolved_path", path) if path is not None else {"resolved_path": None})
            row["resolved_kind"] = final_kind
            details.append(row)
        summaries.append(dict(schema="pathquill.links.v1", root=root, links=sum(counts.values()),
                              **{s: counts[s] for s in STATUSES}))
    return details, summaries


def full_tree():
    inv = Inventory()
    for name in (b"pass", b"bad", b"dir", b"dir/sub", b"depth", b"loop"):
        inv.add(name, "dir")
    for name, kind in ((b"file", "file"), (b"dir/peer", "fifo"), (b"dir/sub/file", "file"),
                       (b"raw-\xff", "char"), (b".dot", "block"), (b"sock", "socket")):
        inv.add(name, kind)
    for name, target in (
        (b"x", b"."), (b"alias", b"dir/sub"), (b"dir/sub/back", b"../../file"),
        (b"pass/root", b".."), (b"pass/repeated", b"../x/x/file"),
        (b"pass/relative", b"../alias/back"), (b"pass/semantic", b"../alias/../peer"),
        (b"pass/deep", b"..//dir///sub/./"), (b"pass/raw-\xfe", b"../raw-\xff"),
        ("pass/雪\n".encode(), b"../.dot"), (b"pass/socket", b"../sock"),
        (b"pass/local", b"../file"), (b"pass/forty", b"../" + b"x/" * 39 + b"file"),
        (b"bad/absolute", b"/"), (b"bad/double", b"//not-a-root/file"),
        (b"bad/indirect", b"absolute/child"), (b"bad/escape", b"../../file"),
        (b"bad/escape-after-alias", b"../alias/../../../file"),
        (b"bad/trailing", b"../file/"), (b"bad/dot", b"../file/."),
        (b"bad/up", b"../file/.."), (b"bad/through-link", b"../alias/back/extra"),
        (b"bad/missing", b"missing-name/../file"), (b"bad/self", b"self"),
        (b"bad/one", b"two/more"), (b"bad/two", b"one"),
        (b"bad/forty-one", b"../" + b"x/" * 40 + b"file"),
        (b"bad/long", b"z" * 256),
    ):
        inv.link(name, target)
    for i in range(41):
        inv.link(f"depth/{i:02}".encode(), f"{i+1:02}".encode() if i < 40 else b"../file")
    # Re-entering the active first link at hop 40 must take priority over depth.
    for i in range(40):
        inv.link(f"loop/{i:02}".encode(), f"{(i+1) % 40:02}".encode())
    inv.add(b"file", "fifo", root="zulu")
    inv.add(b"pass", "dir", root="zulu")
    inv.link(b"pass/local", b"../file", root="zulu")
    inv.link(b"only-in-alpha", b"raw-\xff", root="zulu")
    return inv


def sparse_tree():
    inv = Inventory(("**/*.link", "**/*.txt", "known/**"),
                    ("**/.cache", "**/skip*.txt", "known/pruned"))
    inv.add(b"known", "dir")
    inv.add(b"known/\x80")
    inv.add(b"some/implicit/file.txt")
    inv.link(b"some/implicit/back.link", b"../../known/\x80")
    for name, target in (
        (b"directory", b"../some/implicit/"), (b"parent", b"../some"),
        (b"existing", b"../some/implicit/file.txt"), (b"via", b"../some/implicit/back.link"),
        (b"missing", b"../some/implicit/absent.txt"), (b"unrecorded", b"../some/implicit/raw.bin"),
        (b"unproven", b"../unseen/absent.txt"), (b"excluded", b"../some/implicit/skip-it.txt"),
        (b"hidden", b"../some/.cache/file.txt"), (b"pruned", b"../known/pruned/file"),
        (b"byte-limit", b"../known/" + b"z" * 255), (b"over-limit", b"../known/" + b"z" * 256),
    ):
        inv.link(b"reports/" + name + b".link", target)
    return inv


def graph(seed):
    rng = random.Random(seed)
    inv = Inventory()
    parents = (b"", b"group/", b"group/deep/", b"hidden/")
    marks = (b".", b"\n", b"\x80", b"\xff", "雪".encode(), b'"\\')
    for root in ("alpha", "zulu"):
        for parent in parents[1:]:
            inv.add(parent[:-1], "dir", root=root)
        leaves = [parent + b"leaf" for parent in parents]
        for leaf in leaves:
            inv.add(leaf, rng.choice(("file", "fifo", "socket", "char")), root=root)
        names = [rng.choice(parents) + f"node-{n}-".encode() + rng.choice(marks) + b".link"
                 for n in range(24)]
        targets = leaves + names + [b"group", b"hidden", b"missing", b"./group//deep/leaf"]
        for name in names:
            prefix = b"../" * name.count(b"/")
            target = prefix + rng.choice(targets) + rng.choice((b"", b"", b"", b"/", b"/..", b"/leaf"))
            if rng.randrange(5) == 0:
                target = rng.choice((b"//absolute", prefix + b"..", b".", name.split(b"/")[-1]))
            inv.link(name, target, root=root)
    return inv


class Links(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="pathquill-links-")
        cls.addClassCleanup(temp.cleanup)
        cls.base = Path(temp.name)
        cls.full, cls.sparse = full_tree(), sparse_tree()
        (cls.base / "full").write_bytes(cls.full.seal())
        (cls.base / "sparse").write_bytes(cls.sparse.seal())
        (cls.base / "view.json").write_bytes(line(dict(schema="pathquill.filters.v1",
            include=["bad/**", "pass/**"], exclude=["bad"])))

    def invoke(self, args, status, expected=b""):
        with self.subTest(args=args):
            p = subprocess.run([CLI, "links", *args], cwd=self.base, stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=12)
            self.assertEqual(p.returncode, status, (args, p.stderr[:320], p.stdout[:160]))
            if status == 2:
                self.assertTrue(p.stderr)
            if p.stdout != expected:
                index = next((i for i, (a, b) in enumerate(zip(p.stdout, expected)) if a != b),
                             min(len(p.stdout), len(expected)))
                sample = slice(max(0, index - 100), index + 180)
                self.fail(f"byte {index}: got {p.stdout[sample]!r}, expected {expected[sample]!r}")

    def compare(self, name, inv, labels=(), only=(), omit=(), profile=False, defaults=False):
        rows, totals = reference(inv, labels, only, omit)
        code = int(any(row["status"] != "resolved" for row in rows))
        options = [("--label", root) for root in labels]
        if profile:
            options.append(("--filters-from", "view.json"))
        else:
            options.extend(("--only", pattern) for pattern in only)
            options.extend(("--omit", pattern) for pattern in omit)
        for summary, data in ((False, rows), (True, totals)):
            args = [name]
            if summary:
                args.append("--summary")
            for option in (reversed(options) if summary else options):
                args.extend(option)
            expected = b"".join(map(line, data))
            self.invoke([*args, "--check"], code, expected)
            if defaults:
                self.invoke(args, 0, expected)

    def test_active_recursion_and_hop_boundaries(self):
        for name, expected in (
            (b"pass/repeated", ("resolved", 3, b"file", "file")),
            (b"pass/semantic", ("resolved", 2, b"dir/peer", "fifo")),
            (b"pass/relative", ("resolved", 3, b"file", "file")),
            (b"pass/root", ("resolved", 1, b".", "dir")),
            (b"pass/forty", ("resolved", 40, b"file", "file")),
            (b"bad/forty-one", ("depth_limit", 40, None, None)),
            (b"bad/indirect", ("absolute", 2, None, None)),
            (b"bad/self", ("cycle", 1, None, None)),
            (b"bad/one", ("cycle", 2, None, None)),
            (b"depth/00", ("depth_limit", 40, None, None)),
            (b"depth/01", ("resolved", 40, b"file", "file")),
            (b"loop/00", ("cycle", 40, None, None)),
        ):
            self.assertEqual(resolve(self.full, "alpha", name), expected, name)
        self.compare("full", self.full, defaults=True)

    def test_selection_does_not_hide_targets_or_cross_roots(self):
        self.compare("full", self.full, labels=("zulu", "empty", "alpha"), only=("pass/**",),
                     omit=("dir", "alias", "file", "raw-*"))
        self.compare("full", self.full, labels=("empty", "alpha"), only=("bad/**", "pass/**"),
                     omit=("bad",), profile=True)
        self.compare("full", self.full, labels=("zulu",), only=("only-in-alpha",))
        self.compare("full", self.full, labels=("empty",))
        self.compare("full", self.full, only=("absent",), defaults=True)

    def test_filter_policy_and_inferred_parent_directories(self):
        for name, status in (("directory", "resolved"), ("via", "resolved"),
                             ("byte-limit", "missing"), ("over-limit", "unrecorded"),
                             ("missing", "missing"), ("excluded", "unrecorded"),
                             ("unproven", "unrecorded"), ("pruned", "unrecorded")):
            self.assertEqual(resolve(self.sparse, "alpha", f"reports/{name}.link".encode())[0], status)
        self.compare("sparse", self.sparse, defaults=True)
        self.compare("sparse", self.sparse, only=("reports/via.link", "reports/parent.link"),
                     omit=("known", "some"))

    def test_deep_implicit_tree_and_large_borrowed_targets(self):
        inv = Inventory(("**/*.link", "**/proof"))
        parent = b"ab/" * 512
        inv.add(parent + b"proof", "dir")
        inv.link(b"deep.link", parent + b"proof")
        inv.link(b"implicit.link", parent)
        inv.link(b"beyond.link", parent + b"proof/proof")
        inv.link(b"missing.link", b"ab/" * 511 + b"proof")
        (self.base / "deep").write_bytes(inv.seal())
        self.compare("deep", inv)
        self.assertEqual(resolve(inv, "alpha", b"beyond.link")[0], "unrecorded")
        self.assertEqual(resolve(inv, "alpha", b"missing.link")[0], "missing")

        # Near the 2 MiB row ceiling, don't materialize a million tokens in
        # the oracle. One chain expands to a directory and one to a file.
        large = Inventory()
        large.add(b"end")
        large.link(b"file", b"./" * (1024 * 1024 - 512) + b"end")
        large.link(b"dir", b"." + b"/" * (2 * 1024 * 1024 - 512))
        large.link(b"again", b"dir/dir/file")
        large.link(b"bad", b"file/.")
        (self.base / "large").write_bytes(large.seal())
        summary = dict(schema="pathquill.links.v1", root="alpha", links=4, resolved=3,
                       missing=0, unrecorded=0, absolute=0, escape=0, not_directory=1,
                       cycle=0, depth_limit=0)
        self.invoke(["large", "--label", "alpha", "--summary", "--check"], 1, line(summary))
        expected = dict(schema="pathquill.link.v1", root="alpha", path="again",
                        target="dir/dir/file", status="resolved", hops=4,
                        resolved_path="end", resolved_kind="file")
        self.invoke(["large", "--only", "again", "--check"], 0, line(expected))

    def test_seeded_graphs(self):
        for seed in range(SEED, SEED + 12):
            with self.subTest(seed=hex(seed)):
                graph_data = graph(seed)
                name = f"graph-{seed}"
                (self.base / name).write_bytes(graph_data.seal())
                self.compare(name, graph_data)
                self.compare(name, graph_data, labels=("zulu", "empty"),
                             only=("**/node-*.link",), omit=("hidden", "group/deep"))

    def test_damaged_tail_and_bad_options_never_release_rows(self):
        data = self.full.seal()
        prefix, tail, _ = data.rsplit(b"\n", 2)
        altered = tail.replace(b'"0777"', b'"0776"')
        self.assertNotEqual(tail, altered)
        (self.base / "corrupt").write_bytes(prefix + b"\n" + altered + b"\n")
        (self.base / "truncated").write_bytes(data[:-1])
        for name in ("corrupt", "truncated"):
            for opts in ((), ("--summary", "--check"), ("--label", "empty"),
                         ("--only", "pass/**", "--check")):
                self.invoke([name, *opts], 2)
        for args in ((), ("full", "sparse"), ("full", "--label", "absent"),
                     ("full", "--only", "a**b"), ("full", "--omit", "../outside"),
                     ("full", "--filters-from", "view.json", "--only", "pass/**"),
                     ("full", "--moves"), ("full", "--largest", "2")):
            self.invoke(list(args), 2)


if __name__ == "__main__":
    unittest.main()
