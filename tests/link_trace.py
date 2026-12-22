"""Run python3 -B tests/link_trace.py ./pathquill -v. Saved metadata only."""

from collections import Counter
from pathlib import Path
import stat
import tempfile
import unittest

import links as l


def fixture():
    # Only leaf names are captured. Each route lists expansions explicitly,
    # independent of the recursive resolver used for the ordinary result.
    inv = l.Inventory(("**/*.link", "**/*.txt"), ("**/skip",))
    routes = {}

    def source(name, target, status, *via, root="alpha"):
        path = b"show/" + name + b".link"
        inv.link(path, target, root=root)
        routes[root, path] = status, (path, *via)

    for root in ("alpha", "zulu"):
        inv.add(b"data/other.txt", root=root)
        inv.link(b"hidden/local.link", b"../data/home.txt", root=root)
        source(b"local", b"../hidden/local.link", "resolved" if root == "alpha" else "missing",
               b"hidden/local.link", root=root)
    inv.add(b"data/home.txt")
    inv.add(b"data/\x80.txt")
    inv.link(b"hidden/dir.link", b"../data/")
    inv.link(b"data/\xff.link", b"./\x80.txt")
    source(b"raw-\xfe", b"../hidden/dir.link/\xff.link", "resolved",
           b"hidden/dir.link", b"data/\xff.link")
    source(b"directory", b"../hidden/dir.link", "resolved", b"hidden/dir.link")
    source(b"excluded", b"../data/skip/missing.txt", "unrecorded")
    source(b"hidden", b"../data/item.bin", "unrecorded")
    source(b"above", b"../hidden/dir.link/../../home.txt", "escape", b"hidden/dir.link")
    source(b"file-slash", b"../hidden/local.link/", "not_directory", b"hidden/local.link")
    inv.link(b"hidden/absolute.link", b'//other/"\\\n')
    source(b"absolute", b"../hidden/absolute.link", "absolute", b"hidden/absolute.link")
    source(b"self", b"self.link", "cycle")

    inv.link(b"x.link", b".")
    for n, status in ((2, "resolved"), (39, "resolved"), (40, "depth_limit")):
        source(f"repeat-{n}".encode(), b"../" + b"x.link/" * n + b"data/home.txt",
               status, *([b"x.link"] * min(n, 39)))
    # The 41st attempted expansion re-enters the active source. A cycle
    # takes precedence over depth_limit and neither gets a 41st trace row.
    loop = [f"loop/{i:02}.link".encode() for i in range(39)]
    for path, successor in zip(loop, loop[1:] + [b"show/ring.link"]):
        inv.link(path, b"../" + successor)
    source(b"ring", b"../loop/00.link", "cycle", *loop)
    return inv, routes


def report(inv, routes, statuses=(), *, labels=(), only=("show/**",), omit=(), mode="detail"):
    details, _ = l.reference(inv, labels, only, omit)
    accepted = set(statuses or l.STATUSES)
    if "unresolved" in accepted:
        accepted.update(l.STATUSES[1:])
    counts = {root: Counter() for root in sorted(labels or l.ROOTS)}
    rows = []
    for row in details:
        root = row["root"]
        path = row["path"].encode() if row["path"] is not None else bytes.fromhex(row["path_hex"])
        outcome, expansions = routes[root, path]
        if (outcome, len(expansions)) != (row["status"], row["hops"]):
            raise AssertionError((path, outcome, len(expansions), row))
        if outcome not in accepted:
            continue
        counts[root][outcome] += 1
        if mode == "trace":
            for hop, link in enumerate(expansions, 1):
                target = inv.rows[root][link][1]
                rows.append(dict(schema="pathquill.link-step.v1", root=root, **l.raw("path", path),
                                 hop=hop, **l.raw("link", link), **l.raw("target", target)))
        if mode != "summary":
            rows.append(row)
    if mode == "summary":
        for root, counter in counts.items():
            rows.append(dict(schema="pathquill.links.v1", root=root, links=sum(counter.values()),
                             **{key: counter[key] for key in l.STATUSES}))
    failed = any(c[k] for c in counts.values() for k in l.STATUSES[1:])
    return rows, failed


class LinkTrace(unittest.TestCase):
    invoke = l.Links.invoke

    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="pq-link-trace-")
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        self.inv, self.routes = fixture()
        self.src = self.base / "inventory"
        self.src.write_bytes(self.inv.seal())
        self.out = self.base / "reports"
        self.out.mkdir()

    def query(self, *statuses, mode="detail", check=True, save=False, profile=False,
              labels=(), only=("show/**",), omit=()):
        rows, failed = report(self.inv, self.routes, statuses, labels=labels, only=only,
                              omit=omit, mode=mode)
        args = [self.src]
        if mode != "detail":
            args.append("--" + mode)
        if check:
            args.append("--check")
        for key, items in (("--label", labels), ("--status", statuses)):
            for value in items:
                args.extend((key, value))
        if profile:
            policy = dict(schema="pathquill.filters.v1", include=only, exclude=omit)
            (self.base / "policy").write_bytes(l.line(policy))
            args.extend(("--filters-from", "policy"))
        else:
            for key, items in (("--only", only), ("--omit", omit)):
                for value in items:
                    args.extend((key, value))
        code = int(check and failed)
        expected = b"".join(map(l.line, rows))
        self.invoke(args, code, expected)
        if save:
            prior = set(self.out.iterdir())
            target = self.out / f"links Δ {len(prior)}"
            self.invoke(["--output", target, *args], code)
            self.assertEqual(set(self.out.iterdir()), prior | {target})
            self.assertEqual(target.lstat().st_mode, stat.S_IFREG | 0o600)
            self.assertEqual(target.read_bytes(), expected)
        self.assertEqual(self.src.read_bytes(), self.inv.seal())
        return rows

    def test_every_expansion_immediately_precedes_its_result(self):
        rows = self.query(mode="trace", save=True)
        final = [r for r in rows if r["schema"] == "pathquill.link.v1"]
        self.assertEqual({r["status"] for r in final}, set(l.STATUSES))
        self.assertEqual(len(rows), sum(1 + r["hops"] for r in final))
        self.assertEqual([r["status"] for r in final if r["path"] == "show/local.link"],
                         ["resolved", "missing"])
        self.query("cycle", "depth_limit", "cycle", mode="trace", check=False, save=True)
        self.query("resolved", mode="trace", profile=True, omit=("hidden", "data", "x.link"),
                   labels=("zulu", "alpha"), save=True)

    def test_status_union_and_summary_scope(self):
        for value in l.STATUSES:
            with self.subTest(status=value):
                rows = self.query(value)
                self.assertEqual({r["status"] for r in rows}, {value})
        self.assertEqual(self.query("unresolved", "missing", "unresolved", save=True),
                         self.query(*l.STATUSES[1:]))
        self.assertEqual(self.query("unresolved", "resolved", mode="trace"),
                         self.query(mode="trace"))
        rows = self.query("resolved", "resolved", mode="summary", save=True)
        self.assertEqual([(r["root"], r["links"]) for r in rows],
                         [("alpha", 5), ("empty", 0), ("zulu", 0)])
        self.query("missing", "escape", "unrecorded", mode="summary", save=True,
                   labels=("zulu", "empty", "alpha"), omit=("show/hidden.link",))
        self.query("unresolved", mode="summary", labels=("empty", "alpha"), save=True)

    def test_no_matching_outcome_suppresses_all_steps_and_check(self):
        view = dict(only=("show/raw-?.link", "show/directory.link"), labels=("alpha", "empty"))
        self.assertEqual(self.query("unresolved", mode="trace", save=True, **view), [])
        summary = self.query("cycle", "missing", mode="summary", save=True, **view)
        self.assertEqual([r["links"] for r in summary], [0, 0])
        self.query("resolved", mode="trace", save=True, **view)

    def test_incompatible_or_unknown_flags(self):
        target = self.out / "refused"
        for options in (("--trace", "--summary"), ("--status", "broken"),
                        ("--status", "resolved", "--status", "RESOLVED"), ("--status",)):
            self.invoke([self.src, "--output", target, *options], 2)
            self.assertEqual(list(self.out.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
