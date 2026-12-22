"""Offline history oracle. Run python3 tests/history.py /path/to/pathquill."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve()
ROOTS = ("alpha", "idle", "void", "zulu")
TYPES = ("added", "removed", "modified", "replaced")
SEED = 0x71F0


def file(data, mode=0o640):
    return "file", mode, data


def link(target):
    return "symlink", 0o777, target


def data_set():
    """Describe each path's timeline first, then transpose into snapshots."""
    one, two = file(b"one"), file(b"two")
    fifo, folder = ("fifo", 0o600, None), ("dir", 0o755, None)
    timelines = {
        ("alpha", b"mode"): [one, file(b"one", 0o755), one, one, one],
        ("alpha", b"gap"): [one, None, None, one, one],
        ("alpha", b"temporary"): [None, one, fifo, link(b"missing"), None],
        ("alpha", b"same-kind"): [one, folder, two, None, two],
        ("alpha", b"replace"): [one, link(b"missing"), folder, fifo, link(b"\xff")],
        ("alpha", b"late"): [None, None, None, None, two],
        ("alpha", b"remove"): [one, two, two, None, None],
        ("alpha", b'escape-\n"\\'): [two, two, one, None, None],
        ("alpha", b"raw-\x80"): [link(b"\xfe"), link(b"ok"), None, one, link(b"\xff")],
        ("alpha", "雪\u2028.txt".encode()): [one, two, two, two, two],
        ("alpha", b"unchanged"): [one] * 5,
        ("idle", b"static"): [two] * 5,
        ("zulu", b"late"): [one, one, two, two, one],
        ("zulu", b"raw-\x80"): [None, two, one, None, None],
    }
    result = {name: {key: sequence[i] for key, sequence in timelines.items()
                     if sequence[i] is not None}
              for i, name in enumerate("abcde")}
    result["empty"] = {}
    rng = random.Random(SEED)
    choices = [None, None, one, two, file(b"two", 0o750), file(b""), link(b"\xfe"),
               link("雪".encode()), fifo, folder]
    for k in range(7):
        tree = {}
        for root in ("alpha", "zulu"):
            for i in range(14):
                item = rng.choice(choices)
                if item is not None:
                    tree[root, f"item-{i}".encode()] = item
        result[f"r{k}"] = tree
    return result


def raw(name, value):
    try:
        return {name: value.decode()}
    except UnicodeDecodeError:
        return {name: None, name + "_hex": value.hex()}


def metadata(entry):
    if entry is None:
        return None
    kind, mode, data = entry
    fields = dict(kind=kind, mode=f"{mode:04o}")
    if kind == "file":
        fields.update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    elif kind == "symlink":
        fields.update(raw("target", data))
    return fields


def line(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def snapshot(tree, roots=ROOTS, exclude=("**/*.tmp",)):
    # Build input documents independently. No live root is created, even in setup.
    rows = [dict(root=root, **raw("path", path), **metadata(entry))
            for (root, path), entry in sorted(tree.items())]
    body = b"".join(map(line, rows))
    header = dict(schema="pathquill.snapshot.v1", roots=roots, include=[],
                  exclude=exclude, entries=len(rows))
    header["sha256"] = hashlib.sha256(line(header) + body).hexdigest()
    return line(header) + body


def event(a, b):
    if a == b:
        return None
    if a is None:
        return "added"
    if b is None:
        return "removed"
    return "modified" if a[0] == b[0] else "replaced"


def history(states):
    rows, totals = [], []
    keys = sorted(set().union(*states))
    for root in ROOTS:
        counts = Counter()
        distinct = net_changes = 0
        for key in keys:
            if key[0] != root:
                continue
            values = [state.get(key) for state in states]
            transitions = [(step, event(a, b))
                           for step, (a, b) in enumerate(zip(values, values[1:]), 1) if a != b]
            if not transitions:
                continue
            distinct += 1
            first, last = values[0], values[-1]
            net = event(first, last)
            if net is None:
                net = "transient" if first is None else "restored"
                counts[net] += 1
            else:
                net_changes += 1
            per_path = Counter(kind for _, kind in transitions)
            counts.update(per_path)
            rows.append(dict(schema="pathquill.history.v1", root=root, **raw("path", key[1]),
                             first_step=transitions[0][0], last_step=transitions[-1][0],
                             changes=len(transitions), **{t: per_path[t] for t in TYPES},
                             net=net, before=metadata(first), after=metadata(last)))
        totals.append(dict(schema="pathquill.history-summary.v1", root=root, snapshots=len(states),
                           paths=distinct, changes=sum(counts[t] for t in TYPES),
                           **{t: counts[t] for t in TYPES}, net_changes=net_changes,
                           restored=counts["restored"], transient=counts["transient"]))
    return rows, totals


class History(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="pathquill-history-")
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name)
        cls.states = data_set()
        for name, tree in cls.states.items():
            (cls.base / name).write_bytes(snapshot(tree))
        # Same entries as a, different labels or filters. Tampering keeps valid JSON.
        a = cls.states["a"]
        (cls.base / "labels").write_bytes(snapshot(a, roots=("alpha", "idle", "unused", "zulu")))
        (cls.base / "filters").write_bytes(snapshot(a, exclude=()))
        (cls.base / "bad").write_bytes(snapshot(a).replace(b'"unchanged"', b'"unsealed"'))

    def invoke(self, *args, status=0):
        p = subprocess.run([CLI, *args], cwd=self.base, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=12)
        self.assertEqual(p.returncode, status, (args, p.stdout[:200], p.stderr))
        if status == 2:
            self.assertTrue(p.stderr, args)
            self.assertEqual(p.stdout, b"", args)
        return p.stdout

    def route(self, names, both=False):
        states = [self.states[n] for n in names]
        rows, totals = history(states)
        changed = any(a != b for a, b in zip(states, states[1:]))
        self.assertEqual(bool(rows), changed)
        for summary, expected in ((False, rows), (True, totals)):
            for check in ((False, True) if both else (True,)):
                args = ["history"] + (["--summary"] if summary else []) + (["--check"] if check else [])
                with self.subTest(inputs=names, summary=summary, check=check):
                    actual = self.invoke(*args, *names, status=int(check and changed))
                    self.assertEqual(actual, b"".join(map(line, expected)))
        return rows, totals

    def test_input_documents_are_canonical(self):
        for name in (*self.states, "labels", "filters"):
            with self.subTest(name=name):
                self.invoke("verify", name)
        self.invoke("verify", "bad", status=2)

    def test_mixed_kinds_reverse_and_end_to_end(self):
        rows, totals = self.route("abcde", both=True)
        self.assertEqual({row["net"] for row in rows}, set(TYPES) | {"restored", "transient"})
        self.assertEqual([row["paths"] for row in totals], [10, 0, 0, 2])
        self.route("edcba")
        self.route("ae")

    def test_repeated_inputs_preserve_step_numbers(self):
        rows, _ = self.route("aabbbcc")
        mode = next(row for row in rows if row["path"] == "mode")
        self.assertEqual((mode["first_step"], mode["last_step"], mode["changes"]), (2, 5, 2))
        self.route("aaaa", both=True)
        self.route(("empty", "empty"))

    def test_check_counts_activity_when_net_is_zero(self):
        rows, totals = self.route("abcdea", both=True)
        self.assertEqual({row["net"] for row in rows}, {"restored", "transient"})
        self.assertEqual(sum(row["net_changes"] for row in totals), 0)
        self.route(("empty", "a", "empty"), both=True)

    def test_seeded_nonchronological_histories(self):
        rng = random.Random(SEED + 1)
        for length in (3, 6, 13, 27):
            self.route(tuple(f"r{rng.randrange(7)}" for _ in range(length)))

    def test_incomplete_or_invalid_chain_has_no_partial_output(self):
        for route in ((), ("a",), ("a", "b", "bad", "c"), ("a", "b", "missing", "c"),
                      ("a", "b", "c", "labels"), ("a", "b", "c", "filters")):
            for flags in ((), ("--summary", "--check")):
                with self.subTest(inputs=route, flags=flags):
                    self.invoke("history", *flags, *route, status=2)


if __name__ == "__main__":
    unittest.main()
