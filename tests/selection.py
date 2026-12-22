"""Selection regressions for diff, check and history. Use only temporary fixtures."""

from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve()
ROOTS = ("alpha", "empty", "zulu")
BIND = tuple(arg for name in reversed(ROOTS) for arg in ("--root", f"{name}=live/{name}"))
EVENTS = ("added", "removed", "modified", "replaced")
OLD = b"src/old-\x80.txt"
NEW = b"src/new-\xff.txt"
STEPS = ("a", "a", "middle", "middle", "b")


def file(data, mode=0o640):
    return "file", mode, data


def fixtures():
    # Sparse capture policy selects files below unrecorded directory ancestors.
    common = {
        ("alpha", b"src/stable.txt"): file(b"unchanged"),
        ("alpha", b"src/back.txt"): file(b"original"),
        ("alpha", b"src/private/duplicate.txt"): file(b"ambiguous"),
        ("zulu", b"src/stable.txt"): file(b"unique"),  # Other root does not block an alpha move.
    }
    before = dict(common)
    before.update({
        ("alpha", OLD): file(b"unique", 0o600),
        ("alpha", b"src/clone-old.txt"): file(b"ambiguous"),
        ("alpha", b"src/private/hidden.txt"): file(b"old"),
        ("alpha", b"src/out.txt"): file(b"going out"),
        ("alpha", b"archive/in.txt"): file(b"coming in"),
        ("alpha", b"src/type.txt"): file(b"file"),
        ("zulu", b"zzz.txt"): file(b"old root"),
    })
    middle = dict(before)
    middle["alpha", b"src/back.txt"] = file(b"temporary edit")
    middle["alpha", b"src/temporary.txt"] = file(b"short-lived")
    middle["alpha", b"src/type.txt"] = file(b"midpoint")
    after = dict(common)
    after.update({
        ("alpha", NEW): file(b"unique", 0o750),
        ("alpha", b"src/clone-new.txt"): file(b"ambiguous"),
        ("alpha", b"src/private/hidden.txt"): file(b"new"),
        ("alpha", b"archive/out.txt"): file(b"going out"),
        ("alpha", b"src/in.txt"): file(b"coming in"),
        ("alpha", b"src/type.txt"): ("symlink", 0o777, b"missing-\xfe"),
        ("zulu", b"zzz.txt"): file(b"new root"),
    })
    return {"a": before, "middle": middle, "b": after}


def raw(name, data):
    try:
        return {name: data.decode()}
    except UnicodeDecodeError:
        return {name: None, name + "_hex": data.hex()}


def metadata(value):
    if value is None:
        return None
    kind, mode, data = value
    result = dict(kind=kind, mode=f"{mode:04o}")
    if kind == "file":
        result.update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    else:
        result.update(raw("target", data))
    return result


def line(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def snapshot(tree, exclude=("**/ignored",)):
    header = dict(schema="pathquill.snapshot.v1", roots=ROOTS, include=["**/*.txt"],
                  exclude=exclude, entries=len(tree))
    body = b"".join(line(dict(root=root, **raw("path", path), **metadata(value)))
                    for (root, path), value in sorted(tree.items()))
    header["sha256"] = hashlib.sha256(line(header) + body).hexdigest()
    return line(header) + body


def live(base, tree):
    for label in ROOTS:
        excluded = base / "live" / label / "ignored"
        excluded.mkdir(parents=True)
        (excluded / "copy.txt").write_bytes(b"unique")
        (excluded.parent / "unselected.bin").write_bytes(b"unique")
    for (root, path), (kind, mode, data) in tree.items():
        item = base / "live" / root / os.fsdecode(path)
        item.parent.mkdir(parents=True, exist_ok=True)
        if kind == "file":
            item.write_bytes(data)
            item.chmod(mode)
        else:
            os.symlink(data, os.fsencode(item))


def event(a, b):
    if a == b:
        return None
    if a is None:
        return "added"
    if b is None:
        return "removed"
    return "modified" if a[0] == b[0] else "replaced"


def differences(trees, labels, keys, moves):
    # Hand-classified eligible pairs from the complete snapshots. clone-old and
    # clone-new never pair because the hidden duplicate survives on both sides.
    eligible = {NEW: OLD, b"src/in.txt": b"archive/in.txt", b"archive/out.txt": b"src/out.txt"}
    pairs = {("alpha", dst): ("alpha", src) for dst, src in eligible.items()
             if moves and ("alpha", dst) in keys and ("alpha", src) in keys}
    a, b = trees["a"], trees["b"]
    rows, totals = [], []
    for root in sorted(labels):
        counts = Counter()
        selected = {key for key in keys if key[0] == root}
        for key in sorted(selected - set(pairs.values())):
            before, after = a.get(pairs.get(key, key)), b.get(key)
            kind = "moved" if key in pairs else event(before, after)
            if kind is None:
                continue
            counts[kind] += 1
            row = dict(schema="pathquill.change.v1", root=root, **raw("path", key[1]),
                       event=kind, before=metadata(before), after=metadata(after))
            if key in pairs:
                row.update(raw("from_path", pairs[key][1]), basis="unique-file-content")
            rows.append(row)
        sizes = [[len(tree[k][2]) for k in selected if k in tree and tree[k][0] == "file"]
                 for tree in (a, b)]
        old, new = map(sum, sizes)
        totals.append(dict(schema="pathquill.summary.v1", root=root, changes=sum(counts.values()),
                           **{kind: counts[kind] for kind in (*EVENTS, "moved")},
                           files_before=len(sizes[0]), files_after=len(sizes[1]),
                           bytes_before=old, bytes_after=new, bytes_delta=new - old))
    return rows, totals


def history(trees, labels, keys):
    rows, totals = [], []
    for root in sorted(labels):
        counts = Counter()
        net = Counter()
        for key in sorted(k for k in keys if k[0] == root):
            seq = [trees[name].get(key) for name in STEPS]
            edits = [(i, event(x, y)) for i, (x, y) in enumerate(zip(seq, seq[1:]), 1) if x != y]
            if not edits:
                continue
            end = event(seq[0], seq[-1]) or ("restored" if seq[0] else "transient")
            net[end] += 1
            changes = Counter(kind for _, kind in edits)
            counts.update(changes)
            rows.append(dict(schema="pathquill.history.v1", root=root, **raw("path", key[1]),
                             first_step=edits[0][0], last_step=edits[-1][0], changes=len(edits),
                             **{kind: changes[kind] for kind in EVENTS}, net=end,
                             before=metadata(seq[0]), after=metadata(seq[-1])))
        totals.append(dict(schema="pathquill.history-summary.v1", root=root, snapshots=len(STEPS),
                           paths=sum(net.values()), changes=sum(counts.values()),
                           **{kind: counts[kind] for kind in EVENTS},
                           net_changes=sum(net[k] for k in EVENTS),
                           restored=net["restored"], transient=net["transient"]))
    return rows, totals


class Selection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sandbox = tempfile.TemporaryDirectory(prefix="pathquill-selection-")
        cls.addClassCleanup(sandbox.cleanup)
        cls.base = Path(sandbox.name)
        cls.trees = fixtures()
        cls.keys = set().union(*cls.trees.values())
        for name, tree in cls.trees.items():
            (cls.base / name).write_bytes(snapshot(tree))
        (cls.base / "incompatible").write_bytes(snapshot(cls.trees["b"], exclude=()))
        (cls.base / "corrupt").write_bytes(snapshot(cls.trees["b"]).replace(b"zzz.txt", b"yzz.txt"))
        live(cls.base, cls.trees["b"])

    def invoke(self, args, status, expected=()):
        with self.subTest(args=args):
            result = subprocess.run([CLI, *args], cwd=self.base, stdin=subprocess.DEVNULL,
                                    capture_output=True, timeout=12)
            self.assertEqual(result.returncode, status, (result.stderr, result.stdout[:200]))
            if status == 2:
                self.assertTrue(result.stderr)
            if not expected:
                self.assertEqual(result.stdout, b"")
            else:
                self.assertTrue(result.stdout.endswith(b"\n"))
                rows = [json.loads(row.decode()) for row in result.stdout.split(b"\n")[:-1]]
                self.assertEqual(rows, expected)

    def compare(self, labels, keys, patterns, moves=True, with_history=False):
        filters = [("--label", label) for label in labels] + list(patterns)
        labels = labels or ROOTS
        forward = [word for pair in filters for word in pair]
        reverse = [word for pair in reversed(filters) for word in pair]
        options = ["--moves"] if moves else []
        changes, totals = differences(self.trees, labels, keys, moves)
        code = int(bool(changes))
        self.invoke(["diff", *options, *forward, "a", "b"], 0, changes)
        self.invoke(["diff", *reverse, "--summary", "--check", *options, "a", "b"], code, totals)
        self.invoke(["check", "a", *BIND, *reverse, *options], code, changes)
        self.invoke(["check", "a", *options, "--summary", *forward, *BIND], code, totals)
        if with_history:
            events, summary = history(self.trees, labels, keys)
            status = int(bool(events))
            self.invoke(["history", "--check", *forward, *STEPS], status, events)
            self.invoke(["history", *reverse, "--summary", "--check", *STEPS], status, summary)

    def test_sparse_ancestor_omission_and_partial_moves(self):
        keys = {k for k in self.keys if k[0] == "alpha" and k[1].startswith(b"src/")
                and not k[1].startswith(b"src/private/")}
        flags = [("--only", "src/**"), ("--omit", "**/private"), ("--omit", "archive/**")]
        self.compare(("empty", "alpha"), keys, flags, with_history=True)
        self.compare(("alpha",), keys, flags, moves=False)

    def test_unions_cross_label_uniqueness_and_hidden_duplicate(self):
        keys = {k for k in self.keys if k[0] == "alpha" and not k[1].startswith(b"src/private/")}
        flags = [("--only", "archive/**"), ("--only", "src/**"), ("--omit", "src/private")]
        self.compare(("alpha", "empty"), keys, flags)
        self.compare(("zulu", "alpha"), {k for k in self.keys if k[0] != "empty"}, [],
                     with_history=True)

    def test_unlabeled_path_filter_preserves_all_summary_labels(self):
        # --only hides the surviving duplicate, but it still prevents a move.
        keys = {("alpha", b"src/clone-old.txt"), ("alpha", b"src/clone-new.txt")}
        self.compare((), keys, [("--only", "src/clone-*.txt")], with_history=True)

    def test_one_or_both_raw_move_endpoints(self):
        old, new = ("--only", "src/old-?.txt"), ("--only", "src/new-?.txt")
        self.compare(("alpha",), {("alpha", OLD)}, [old])
        self.compare(("alpha",), {("alpha", NEW)}, [new])
        self.compare(("alpha",), {("alpha", OLD), ("alpha", NEW)}, [new, old], with_history=True)

    def test_restored_and_transient_paths_do_not_change_endpoint_status(self):
        keys = {("alpha", b"src/back.txt"), ("alpha", b"src/temporary.txt")}
        self.compare(("alpha", "empty"), keys,
                     [("--only", "**/back.txt"), ("--only", "**/temporary.txt")],
                     moves=False, with_history=True)

    def test_selected_stable_or_empty_rows_ignore_every_other_change(self):
        self.compare(("alpha",), {("alpha", b"src/stable.txt")}, [("--only", "**/stable.txt")],
                     with_history=True)
        self.compare(("empty",), set(), [], moves=False, with_history=True)
        self.compare(("alpha",), set(), [("--omit", "src"), ("--omit", "archive")],
                     moves=False, with_history=True)

    def test_no_matches_still_require_complete_valid_inputs(self):
        none = ["--label", "alpha", "--only", "no-matches"]
        for invalid in ("corrupt", "incompatible"):
            self.invoke(["diff", *none, "a", invalid], 2)
            self.invoke(["diff", "--moves", "--summary", *none, invalid, "a"], 2)
            self.invoke(["history", "--check", *none, "a", invalid, "b"], 2)
            self.invoke(["history", "--summary", *none, "a", "middle", invalid], 2)
        self.invoke(["check", "corrupt", *none, *BIND], 2)
        self.invoke(["check", "a", *none, "--root", "alpha=live/alpha"], 2)

    def test_selection_errors_precede_live_scanning_and_never_mutate_captures(self):
        for selection in (["--label", "absent"], ["--only", "a/**b"], ["--omit", "../x"]):
            result = subprocess.run(
                [CLI, "check", "a", *BIND, "--stats", *selection],
                cwd=self.base, capture_output=True, timeout=8)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(b"pathquill.scan.v1", result.stderr)
            self.assertEqual(result.stdout, b"")
        for args in (["snapshot", *BIND], ["verify", "a"], ["delta", "a", "b"]):
            self.invoke([*args, "--only", "src/**"], 2)
        self.assertEqual((self.base / "a").read_bytes(), snapshot(self.trees["a"]))

    def test_unknown_label_fails_even_alongside_valid_label(self):
        bad = ["--label", "alpha", "--label", "missing", "--omit", "**"]
        self.invoke(["diff", *bad, "a", "b"], 2)
        self.invoke(["check", "a", *BIND, *bad], 2)
        self.invoke(["history", *bad, *STEPS], 2)


if __name__ == "__main__":
    unittest.main()
