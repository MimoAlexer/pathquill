"""Black-box chain verification and atomic replay. Run python3 tests/chain.py ./pathquill."""

import hashlib
import json
from pathlib import Path
import resource
import stat
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve()
ROOTS = ("alpha", "empty", "zulu")
DIR = dict(kind="dir", mode="0750")
BRANCH = ("alpha", b"tree/branch")
CHILD = ("alpha", b"tree/branch/\x80")
SPINE = ("alpha", b"spine.leaf")
RAW = ("alpha", b"sparse/\xff.leaf")
FRESH = ("alpha", b"tree/inserted")


def file(payload):
    return dict(kind="file", mode="0640", size=len(payload), sha256=hashlib.sha256(payload).hexdigest())


def link(raw):
    return dict(kind="symlink", mode="0777", target=None, target_hex=raw.hex())


def inventory(count=9):
    if not count:
        return {}
    tree = {
        ("alpha", b"tree"): DIR,
        BRANCH: DIR,
        # This sorts between the parent and child in byte order.
        ("alpha", b"tree/branch.extra"): file(b"sibling"),
        CHILD: link(b"missing-\xfe"),
        SPINE: DIR,
        ("alpha", b"spine.leaf/omitted/child.leaf"): file(b"sparse"),
        RAW: file(b"alpha"),
        ("zulu", RAW[1]): file(b"zulu"),
        ("zulu", "line\n雪\u2028.leaf".encode()): file(b"quoted"),
    }
    for i in range(count - len(tree)):
        tree["alpha", f"tree/pad-{i:04}".encode()] = file(str(i).encode())
    if len(tree) != count:
        raise ValueError("fixture requires zero or at least nine entries")
    return tree


def update(tree, *drops, puts=None):
    result = tree.copy()
    for key in drops:
        del result[key]
    result.update(puts or {})
    return result


def line(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def location(key):
    label, raw = key
    try:
        return dict(root=label, path=raw.decode())
    except UnicodeDecodeError:
        return dict(root=label, path=None, path_hex=raw.hex())


def seal(header, records):
    # Hash the exact supplied record bytes, including intentionally noncanonical ones.
    body = b"".join(records)
    digest = hashlib.sha256(line(header) + body).hexdigest()
    return line(dict(header, sha256=digest)) + body, digest


def snapshot(tree):
    header = dict(schema="pathquill.snapshot.v1", roots=ROOTS, include=["**/*.leaf", "tree/**"],
                  exclude=["**/private"], entries=len(tree))
    return seal(header, (line(dict(**location(k), **tree[k])) for k in sorted(tree)))


def operation(key, value=None):
    row = dict(**location(key), op="drop" if value is None else "put")
    if value is not None:
        row.update(value)
    return line(row)


def patch(old, new, *, rows=None, base=None, target=None):
    if rows is None:
        rows = [operation(k, new.get(k)) for k in sorted(old.keys() | new.keys())
                if old.get(k) != new.get(k)]
    header = dict(schema="pathquill.delta.v1", base=base or snapshot(old)[1],
                  target=target or snapshot(new)[1], changes=len(rows))
    return seal(header, rows)[0]


def limit_descriptors():
    # This runs only in the CLI subprocess, never in the test runner.
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft == resource.RLIM_INFINITY or soft > 16:
        resource.setrlimit(resource.RLIMIT_NOFILE, (16, hard))


class Chain(unittest.TestCase):
    def exercise(self, first, patches, last=None, limited=False, legacy=False):
        """None means rejection. An empty mapping is a valid empty final inventory."""
        original, base_digest = snapshot(first)
        outputs = {"verify": b"", "stdout": b"", "output": b""}
        valid = last is not None
        if valid:
            outputs["stdout"], target_digest = snapshot(last)
            outputs["verify"] = line(dict(schema="pathquill.chain.v1", valid=True,
                                          deltas=len(patches), entries=len(last),
                                          base=base_digest, target=target_digest))
        with tempfile.TemporaryDirectory(prefix="pathquill-chain-") as tmp:
            work = Path(tmp)
            (work / "base").write_bytes(original)
            arguments = ["base"]
            for i, data in enumerate(patches):
                name = f"delta {i:03}"
                (work / name).write_bytes(data)
                arguments.append(name)
            initial = set(work.iterdir())
            target = work / "rebuilt"
            if legacy:
                p = subprocess.run([CLI, "verify", "base"], cwd=work, stdin=subprocess.DEVNULL,
                                   capture_output=True, timeout=12)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual(p.stdout, line(dict(schema="pathquill.verify.v1", valid=True,
                                                     entries=len(first))))
            for mode in ("verify", "stdout", "output"):
                with self.subTest(mode=mode, count=len(patches)):
                    args = ["verify" if mode == "verify" else "replay", *arguments]
                    if mode == "output":
                        args += ["--output", target.name]
                    p = subprocess.run([CLI, *args], cwd=work, stdin=subprocess.DEVNULL,
                                       capture_output=True, timeout=20,
                                       preexec_fn=limit_descriptors if limited else None)
                    self.assertEqual(p.returncode, 0 if valid else 2, p.stderr[:400])
                    self.assertEqual(p.stdout, outputs[mode])
                    if not valid:
                        self.assertTrue(p.stderr)
                    if valid and mode == "output":
                        info = target.lstat()
                        self.assertTrue(stat.S_ISREG(info.st_mode))
                        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
                        self.assertEqual(target.read_bytes(), outputs["stdout"])
                    else:
                        self.assertFalse(target.exists())
                    expected = initial | ({target} if valid and mode == "output" else set())
                    self.assertEqual(set(work.iterdir()), expected, "partial output or staging debris")
                    self.assertEqual((work / "base").read_bytes(), original)

    def route(self, *states, **options):
        self.exercise(states[0], [patch(a, b) for a, b in zip(states, states[1:])],
                      last=states[-1], **options)

    def test_legacy_and_identity_receipts_differ_even_for_empty_inventory(self):
        for first in ({}, inventory()):
            self.route(first, first, legacy=True)

    def test_entry_count_widths_and_reversed_overlay_counts(self):
        states = [inventory(n) for n in (0, 9, 10, 99, 100, 999, 1000)]
        self.route(*states)
        self.route(*reversed(states))

    def test_base_and_inserted_paths_repeatedly_change_kind_and_return(self):
        a = inventory()
        b = update(a, RAW, CHILD, puts={BRANCH: file(b"collapsed"), FRESH: file(b"one")})
        c = update(b, FRESH, puts={BRANCH: DIR, CHILD: file(b"restored"), RAW: link(b"\xff")})
        d = update(c, RAW, puts={FRESH: DIR, ("alpha", b"tree/inserted/new"): file(b"child")})
        e = update(d, ("alpha", b"tree/inserted/new"), puts={FRESH: file(b"two"), RAW: a[RAW]})
        # A parent sorts before its child. Validate hierarchy between deltas,
        # not between individual operations within a delta.
        self.route(a, b, c, c, d, e)
        self.route(a, b, c, d, e, a)

    def test_long_chain_has_bounded_open_inputs(self):
        a = inventory()
        b = update(a, RAW, puts={FRESH: file(b"added")})
        c = update(b, FRESH, puts={RAW: link(b"\x80")})
        d = update(c, puts={FRESH: file(b"returned")})
        # 129 deltas, including identities, while the child has <=16 descriptors.
        self.route(a, *([b, c, d, d, a] * 25), b, c, d, d, limited=True)

    def test_unusable_middle_state_cannot_be_repaired_by_the_next_delta(self):
        a = inventory()
        b = update(a, puts={FRESH: file(b"anchor")})
        broken = {
            "dropped ancestor across unselected directory": update(b, SPINE),
            "link above existing raw child": update(b, puts={BRANCH: link(b"\x80")}),
            "excluded ancestor": update(b, puts={("zulu", b"private/new.leaf"): file(b"x")}),
            "unselected parent as row": update(b, puts={("alpha", b"sparse"): DIR}),
            "unbound label": update(b, puts={("other", b"item.leaf"): file(b"x")}),
        }
        for reason, bad in broken.items():
            with self.subTest(reason=reason):
                # Every seal, count and target digest is correct, including bad.
                self.exercise(a, [patch(a, b), patch(b, bad), patch(bad, b), patch(b, a)])

    def test_invalid_edits_against_overlay_despite_correct_seals_and_targets(self):
        a = inventory()
        b = update(a, RAW, puts={FRESH: file(b"edited")})
        c = update(b, puts={FRESH: file(b"updated")})
        good = operation(FRESH, c[FRESH])
        earlier = ("alpha", b"tree/branch.extra")
        two = update(c, puts={earlier: file(b"also changed")})
        cases = {
            "descending keys": (two, [good, operation(earlier, two[earlier])]),
            "drop already tombstoned base key": (b, [operation(RAW)]),
            "repeat put matching overlay only": (b, [operation(FRESH, b[FRESH])]),
            "duplicate key via legal drop then legal put": (c, [operation(FRESH), good]),
            "noncanonical whitespace": (c, [good.replace(b'"op":', b'"op": ')]),
            "noncanonical path escape": (c, [good.replace(b"tree/", b"tree\\/")]),
        }
        for reason, (result, ops) in cases.items():
            with self.subTest(reason=reason):
                self.exercise(a, [patch(a, b), patch(b, result, rows=ops), patch(result, a)])
        # A new key inserted and then removed is also absent, without any base row.
        self.exercise(a, [patch(a, b), patch(b, a),
                          patch(a, a, rows=[operation(FRESH)]), patch(a, b)])

    def test_late_checksum_and_false_intermediate_digest_fail_closed(self):
        a = inventory()
        b = update(a, RAW, puts={FRESH: file(b"new")})
        c = update(b, puts={RAW: link(b"\xff")})
        prefix = [patch(a, b), patch(b, a)] * 8 + [patch(a, b)]
        wrong = "0" * 64
        for reason, tail in (
            ("late target", [patch(b, c, target=wrong)]),
            ("linked lie", [patch(b, c, target=wrong), patch(c, a, base=wrong)]),
            ("late body corruption", [patch(b, c).replace(b'"target_hex":"ff"', b'"target_hex":"fe"')]),
            ("late truncation", [patch(b, c)[:-1]]),
        ):
            with self.subTest(reason=reason):
                self.exercise(a, prefix + tail)


if __name__ == "__main__":
    unittest.main()
