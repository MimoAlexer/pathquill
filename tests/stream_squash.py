"""Run python3 -B tests/stream_squash.py ./pathquill -v."""

import os
import stat
import unittest

import chain as w  # Fixture encoders and CLI argument.
import squash as model
import stream_steps as stream


def histories():
    yield from stream.routes()
    a = w.inventory()
    # Content is unchanged at both of these paths. A digest-only comparison
    # would accidentally discard the mode edits from the final delta.
    b = w.update(a, puts={w.RAW: dict(a[w.RAW], mode="0711"),
                          w.BRANCH: dict(a[w.BRANCH], mode="0700")})
    c = w.update(b, w.CHILD, puts={w.BRANCH: dict(kind="fifo", mode="0600"),
                                   stream.TAIL: w.link(b"raw-\xfe")})
    d = w.update(c, puts={w.BRANCH: b[w.BRANCH], w.CHILD: w.file(b"new kind")})
    yield (a, b, b)
    yield (a, b, c, d, a, b, c, d)
    yield ({}, a, b, c, {}, a, {})
    yield ({}, a, b, d, w.inventory(1000))


class StreamSquash(unittest.TestCase):
    setUp = model.Squash.setUp
    run_cli = model.Squash.run_cli

    def put(self, name, data):
        (self.work / name).write_bytes(data)
        return name

    def test_exact_output_replays_directly_to_endpoint(self):
        for n, states in enumerate(histories()):
            with self.subTest(route=n, counts=list(map(len, states))):
                first, last = states[0], states[-1]
                source, base = w.snapshot(first)
                final, target = w.snapshot(last)
                self.put("origin", source)
                self.put("expanded", final)
                # Reuse filenames for recurring steps to exercise independent
                # input offsets. Keep filenames out of chronological order.
                documents, parts = {}, []
                for i, (old, new) in enumerate(zip(states, states[1:])):
                    encoded = w.patch(old, new)
                    if encoded not in documents:
                        documents[encoded] = self.put(f"part {80-i}", encoded)
                    parts.append(documents[encoded])
                compact = self.work / f"saved Δ {n}"
                expected = model.endpoint(first, last)
                self.run_cli("delta", "origin", "expanded", expected=expected)
                self.run_cli("squash", "origin", *parts, expected=expected)
                prior = set(self.work.iterdir())
                flags = (stream.FLAG, "--output", compact)
                args = ("origin", *parts)
                self.run_cli("squash", *(flags + args if n % 2 else args + flags))
                self.assertEqual(set(self.work.iterdir()), prior | {compact})
                self.assertEqual(compact.lstat().st_mode, stat.S_IFREG | 0o600)
                self.assertEqual(compact.read_bytes(), expected)
                receipt = dict(schema="pathquill.chain.v1", valid=True, deltas=1,
                               entries=len(last), base=base, target=target)
                self.run_cli("verify", stream.FLAG, "origin", compact, expected=w.line(receipt))
                self.run_cli("replay", "origin", compact, expected=final)
                self.assertEqual((self.work / "origin").read_bytes(), source)
                for data, name in documents.items():
                    self.assertEqual((self.work / name).read_bytes(), data)

    def footprint(self):
        state = {}
        for path in self.work.iterdir():
            meta = path.lstat()
            body = path.read_bytes() if stat.S_ISREG(meta.st_mode) else None
            if stat.S_ISLNK(meta.st_mode):
                body = os.readlink(path)
            state[path] = meta.st_ino, meta.st_mode, meta.st_nlink, body
        return state

    def refuse(self, *args):
        initial = self.footprint()
        self.run_cli("squash", *args, status=2)
        self.assertEqual(self.footprint(), initial, "input modified or staged output left behind")

    def test_cancelling_endpoints_do_not_excuse_invalid_steps(self):
        a = w.inventory()
        b = w.update(a, w.RAW, puts={stream.GAP: w.file(b"inserted")})
        bad = w.update(b, w.SPINE)  # A sparse grandchild still requires this ancestor.
        gap, raw = w.operation(stream.GAP), w.operation(w.RAW, a[w.RAW])
        wrong = "0" * 64
        back = w.patch(b, a)
        damaged = back.replace(b'"size":5', b'"size":6')
        self.assertNotEqual(back, damaged)
        self.put("base", w.snapshot(a)[0])
        self.put("first", w.patch(a, b))
        cases = {
            "healed orphan": (w.patch(b, bad), w.patch(bad, b), back),
            "duplicate key": (w.patch(b, b, rows=[gap, w.operation(stream.GAP, b[stream.GAP])]), back),
            "descending keys": (w.patch(b, a, rows=[gap, raw]),),
            "redundant put": (w.patch(b, b, rows=[w.operation(stream.GAP, b[stream.GAP])]), back),
            "second drop": (w.patch(b, b, rows=[w.operation(w.RAW)]), back),
            "false linked digest": (w.patch(b, b, target=wrong), w.patch(b, a, base=wrong)),
            "unsealed tail": (damaged,),
            "missing final LF": (back[:-1],),
        }
        for reason, suffix in cases.items():
            with self.subTest(reason=reason):
                names = [self.put(f"tail-{i}", data) for i, data in enumerate(suffix)]
                self.refuse(stream.FLAG, "base", "first", *names, "--output", "never")

    def test_saved_output_required_and_destinations_protected(self):
        a, b = w.inventory(9), w.inventory(10)
        self.put("base", w.snapshot(a)[0])
        self.put("bad-base", w.snapshot(a)[0][:-1])
        self.put("part", w.patch(a, b))
        self.put("keep", b"private data")
        os.link(self.work / "part", self.work / "alias")
        (self.work / "link").symlink_to("part")
        (self.work / "dangling").symlink_to("missing")
        (self.work / "parent").symlink_to(".")
        self.refuse("base", "part", stream.FLAG)
        self.refuse("base", stream.FLAG, "--output", "never")
        self.refuse("base", "part", stream.FLAG, stream.FLAG, "--output", "never")
        self.refuse("base", "part", stream.FLAG, "--output", "one", "--output=two")
        self.refuse("bad-base", "part", stream.FLAG, "--output", "never")
        self.refuse("base", "link", stream.FLAG, "--output", "never")
        for name in ("", "base", "part", "alias", "keep", "dangling", "parent/new", "missing/new"):
            with self.subTest(destination=name):
                self.refuse("base", "part", stream.FLAG, f"--output={name}")


if __name__ == "__main__":
    unittest.main()
