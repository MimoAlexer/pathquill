"""Compare squash to an independent endpoint oracle. Run python3 squash.py ./pathquill."""

import hashlib
import json
from pathlib import Path
import random
import stat
import subprocess
import tempfile
import unittest

import chain as fixture  # Sibling input encoders. This also parses the binary argument.


FIRST = 0x517A50
NODE = ("alpha", b"tree/swap")
CHILD = ("alpha", b"tree/swap/\xfe")
TEMP = ("alpha", b"unrecorded/transient.leaf")


def line(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def endpoint(first, last):
    """Classify only endpoint keys, independent of the supplied operation stream."""
    edits = {k: {"op": "drop"} for k in first if k not in last}
    for key, entry in last.items():
        if first.get(key) != entry:
            edits[key] = dict(op="put", **entry)
    records = []
    for root, name in sorted(edits):
        try:
            row = dict(root=root, path=name.decode("utf-8"))
        except UnicodeDecodeError:
            row = dict(root=root, path=None, path_hex=name.hex())
        row.update(edits[root, name])
        records.append(line(row))
    header = dict(schema="pathquill.delta.v1", base=fixture.snapshot(first)[1],
                  target=fixture.snapshot(last)[1], changes=len(records))
    body = b"".join(records)
    header["sha256"] = hashlib.sha256(line(header) + body).hexdigest()
    return line(header) + body


def histories(seed):
    rng = random.Random(seed)
    names = [b"raw-\x80", b"raw-\xff", b"line\n", b'"\\', "雪\u2028".encode(), b"space here"]
    keys = [(root, b"unrecorded/" + name + b".leaf")
            for root in ("alpha", "zulu") for name in names]

    def mutate(tree):
        for key in rng.sample(keys, rng.randint(3, len(keys))):
            value = rng.choice((None, None, fixture.DIR, dict(kind="fifo", mode="0600"),
                                fixture.link(b"missing-\x80"), fixture.file(b""),
                                fixture.file(bytes([rng.randrange(5)]) * rng.randrange(1, 20))))
            if value is None:
                tree.pop(key, None)
            else:
                tree[key] = value

    start = fixture.inventory()
    mutate(start)
    start[NODE], start[CHILD] = fixture.DIR, fixture.file(b"child")
    states = [start]
    for step in range(1, rng.randint(6, 11)):
        current = dict(states[-1])
        mutate(current)
        # A replacement directory can disappear with a child drop in the
        # same delta. The next step may reinsert a completely different kind.
        current.pop(CHILD, None)
        current.pop(NODE, None)
        if step % 4 == 0:
            current[NODE], current[CHILD] = fixture.DIR, fixture.link(b"changed-\xff")
        elif step % 4 == 1:
            current[NODE] = fixture.file(b"flat")
        elif step % 4 == 3:
            current[NODE] = fixture.link(b"missing-\xfe")
        current[TEMP] = fixture.file(str(step).encode())
        if step % 2:
            current.pop(fixture.RAW, None)
        else:
            current[fixture.RAW] = fixture.link(b"temporary-\xff")
        states.append(current)
        if step == 2:
            states.append(dict(current))  # Identity in the middle of a real chain.
    states[-1].pop(TEMP)
    states[-1][fixture.RAW] = start[fixture.RAW]
    if seed % 5 == 0:
        states.append(dict(start))
    return states


class Squash(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pathquill-squash-")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def run_cli(self, *args, status=0, expected=b""):
        p = subprocess.run([fixture.CLI, *args], cwd=self.work, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=12)
        self.assertEqual(p.returncode, status, (args, p.stderr[:400], p.stdout[:100]))
        self.assertEqual(p.stdout, expected, args)
        if status:
            self.assertTrue(p.stderr, args)

    def check_history(self, states, stem):
        first, final = states[0], states[-1]
        base_bytes, base_hash = fixture.snapshot(first)
        final_bytes, target_hash = fixture.snapshot(final)
        expected = endpoint(first, final)
        base = stem + " base"
        target = stem + " final"
        compact = stem + " Δ"
        (self.work / base).write_bytes(base_bytes)
        (self.work / target).write_bytes(final_bytes)
        parts = []
        for i, (left, right) in enumerate(zip(states, states[1:])):
            name = f"{stem} part {i}"
            data = fixture.patch(left, right)
            (self.work / name).write_bytes(data)
            parts.append(name)
        if len(parts) == 1:
            self.assertEqual((self.work / parts[0]).read_bytes(), expected)
        if first == final:
            self.assertEqual(expected.count(b"\n"), 1)
            self.assertEqual(json.loads(expected)["changes"], 0)
        self.run_cli("delta", base, target, expected=expected)
        self.run_cli("squash", base, *parts, expected=expected)
        self.run_cli("squash", base, *parts, "--output", compact)
        output = self.work / compact
        self.assertEqual(output.read_bytes(), expected)
        self.assertTrue(stat.S_ISREG(output.lstat().st_mode))
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
        receipt = dict(schema="pathquill.chain.v1", valid=True, deltas=1,
                       entries=len(final), base=base_hash, target=target_hash)
        self.run_cli("verify", base, compact, expected=line(receipt))
        self.run_cli("replay", base, compact, expected=final_bytes)
        self.assertEqual((self.work / base).read_bytes(), base_bytes)

    def test_single_patch_and_empty_endpoints(self):
        tree = fixture.inventory()
        for i, route in enumerate((({}, {}), ({}, tree), (tree, {}), (tree, {}, tree, {}))):
            with self.subTest(route=i):
                self.check_history(route, str(i))

    def test_all_changes_cancel_including_transients(self):
        first = fixture.inventory()
        second = fixture.update(first, fixture.RAW, puts={TEMP: fixture.file(b"short lived")})
        third = fixture.update(second, TEMP, puts={fixture.RAW: fixture.link(b"\xff")})
        self.check_history([first, second, third, first], "restored")

    def test_seeded_sparse_replacement_and_reinsertion(self):
        for seed in range(FIRST, FIRST + 16):
            with self.subTest(seed=hex(seed)):
                self.check_history(histories(seed), str(seed))

    def reject(self, *inputs):
        original = set(self.work.iterdir())
        for options in ((), ("--output", "unpublished")):
            with self.subTest(options=options):
                self.run_cli("squash", *inputs, *options, status=2)
                self.assertEqual(set(self.work.iterdir()), original, "partial output or temporary debris")

    def test_invalid_intermediate_state_must_not_disappear(self):
        a = fixture.inventory()
        b = fixture.update(a, fixture.RAW)
        invalid = fixture.update(b, fixture.SPINE)  # Surviving sparse grandchild needs this directory.
        (self.work / "base").write_bytes(fixture.snapshot(a)[0])
        (self.work / "first").write_bytes(fixture.patch(a, b))
        (self.work / "back").write_bytes(fixture.patch(b, a))
        (self.work / "bad-base").write_bytes(fixture.snapshot(a)[0][:-1])
        for reason, tail in (
            ("healed invalid hierarchy", [fixture.patch(b, invalid), fixture.patch(invalid, b)]),
            ("repeated drop", [fixture.patch(b, b, rows=[fixture.operation(fixture.RAW)])]),
            ("wrong target", [fixture.patch(b, b, target="f" * 64)]),
            ("bad checksum", [fixture.patch(b, b).replace(
                json.loads(fixture.patch(b, b))["sha256"].encode(), b"0" * 64)]),
            ("truncated tail", [fixture.patch(b, b)[:-1]]),
            ("wrong link", [fixture.patch(a, b)]),
        ):
            with self.subTest(reason=reason):
                names = []
                for i, part in enumerate(tail):
                    name = f"step-{i}"
                    (self.work / name).write_bytes(part)
                    names.append(name)
                self.reject("base", "first", *names, "back")
        self.reject("base")
        self.reject("bad-base", "first")
        self.reject("base", "first", "missing")

    def test_links_and_existing_outputs_are_never_followed_or_replaced(self):
        a = fixture.inventory()
        files = {"base": fixture.snapshot(a)[0], "part": fixture.patch(a, {}),
                 "keep": b"unrelated bytes"}
        for name, data in files.items():
            (self.work / name).write_bytes(data)
        for alias, dest in (("base-link", "base"), ("part-link", "part"), ("ancestor", "."),
                            ("keep-link", "keep"), ("dangling", "must-not-exist")):
            (self.work / alias).symlink_to(dest)
        original = set(self.work.iterdir())
        for base, patch in (("base-link", "part"), ("base", "part-link"), ("base", "ancestor/part")):
            self.reject(base, patch)
        for output in ("base", "part", "keep", "keep-link", "dangling", "ancestor/escape"):
            with self.subTest(output=output):
                self.run_cli("squash", "base", "part", "--output", output, status=2)
                self.assertEqual(set(self.work.iterdir()), original)
                self.assertTrue((self.work / "keep-link").is_symlink())
                self.assertTrue((self.work / "dangling").is_symlink())
                for name, data in files.items():
                    self.assertEqual((self.work / name).read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
