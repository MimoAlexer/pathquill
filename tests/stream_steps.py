"""Run python3 -B tests/stream_steps.py ./pathquill -v."""

import os
import random
import stat
import unittest

import chunk_live as live  # Synthetic roots, report model and CLI argument.
import chain as w


FLAG = "--stream-steps"
FRONT = ("alpha", b"\x01.leaf")
BETWEEN = ("alpha", b"tree/branch!")
GAP = ("empty", b"new/\x80.leaf")
TAIL = ("zulu", b"\xff.leaf")


def routes():
    a = w.inventory(99)
    b = w.update(a, w.CHILD, w.RAW, puts={
        w.BRANCH: w.file(b"collapsed"), FRONT: w.file(b"first"), BETWEEN: w.file(b"between"),
        GAP: w.link(b"raw-\x80"), TAIL: w.file(b"last")})
    c = w.update(b, BETWEEN, puts={
        w.BRANCH: w.DIR, w.CHILD: w.file(b"reopened"), w.RAW: w.link(b"back-\xfe"),
        FRONT: w.link(b"\xff"), TAIL: w.file(b"tail changed")})
    yield ({}, {})
    yield (a, b)
    yield (a, b, b, c, a)
    yield (a, b, c, {}, {}, w.inventory(9), w.inventory(10), w.inventory(100))
    yield (w.inventory(1000), c, b, a, {})
    # Mix historical insertions and untouched base rows in independent batches.
    rng = random.Random(133)
    keys = [("alpha", f"tree/pad-{i:04}".encode()) for i in range(100)]
    keys.extend((FRONT, BETWEEN, GAP, TAIL, w.RAW))
    states = [a]
    for i in range(8):
        tree = states[-1].copy()
        for k in rng.sample(keys, 25):
            if rng.randrange(3):
                tree[k] = rng.choice((w.file(bytes([i])), w.link(b"x-\xff"), w.DIR))
            else:
                tree.pop(k, None)
        states.append(tree)
    yield tuple(states)


class StreamSteps(unittest.TestCase):
    setUp = live.ChunkLive.setUp
    invoke = live.ChunkLive.invoke
    save = live.ChunkLive.save

    def put(self, name, data):
        (self.home / name).write_bytes(data)
        self.inputs[name] = data
        return name

    def reject(self, *args):
        prior = set(self.home.iterdir()), set(self.out.iterdir())
        err = self.invoke(*args, code=2)
        self.assertTrue(err)
        self.assertNotIn(b"pathquill.scan.v1", err)
        self.assertEqual((set(self.home.iterdir()), set(self.out.iterdir())), prior)

    def offline(self, first, last, names):
        data, start = w.snapshot(first)
        final, end = w.snapshot(last)
        base = self.put("origin", data)
        receipt = w.line(dict(schema="pathquill.chain.v1", valid=True, deltas=len(names),
                              entries=len(last), base=start, target=end))
        for options in ((), (FLAG,)):
            output = self.out / f"rebuilt {len(list(self.out.iterdir()))}"
            self.invoke("verify", *options, base, *names, code=0, stdout=receipt)
            self.invoke("replay", base, *names, "--output", output, *options, code=0)
            self.assertEqual(output.lstat().st_mode, stat.S_IFREG | 0o600)
            self.assertEqual(output.read_bytes(), final)

    def test_stream_and_normal_receipts_and_byte_exact_replay(self):
        for i, states in enumerate(routes()):
            with self.subTest(route=i, counts=list(map(len, states))):
                names = [self.put(f"step {90-j}", w.patch(a, b))
                         for j, (a, b) in enumerate(zip(states, states[1:]))]
                self.offline(states[0], states[-1], names)

    def test_repeated_identity_inputs_and_aliases_have_independent_offsets(self):
        a, b = w.inventory(9), w.inventory(10)
        identity = self.put("identity", w.patch(a, a))
        os.link(self.home / identity, self.home / "alias")
        advance = self.put("advance", w.patch(a, b))
        back = self.put("back", w.patch(b, a))
        self.offline(a, b, (identity, identity, "alias", advance, back, "alias", advance))

    def test_chunked_live_reports_and_complete_saved_state(self):
        for options in (dict(moves=True, hide=True), dict(moves=True, profile=True, events=("moved",)),
                        dict(labels=("empty", "zulu"), ignore=True)):
            groups, rows, totals = live.m.report(**options)
            flags = [x for group in groups for x in group]
            for mode in ((), (FLAG,)):
                with self.subTest(view=options, options=mode):
                    self.save(live.CHAIN, "--checkpoint", 1, args=(*flags, *mode),
                              rows=rows, code=int(bool(rows)))
                    step = self.save(live.CHAIN, "--delta-output", 2, args=(*mode, "--summary", *flags),
                                     rows=totals, code=int(bool(rows)))
        # The preceding selected summary is quiet but the saved delta is complete.
        self.save((*live.CHAIN, "--step", step), "--delta-output", 3,
                  args=(FLAG,), before=live.m.AFTER)

    def test_hidden_intermediate_corruption_never_publishes(self):
        a = w.inventory()
        b = w.update(a, w.RAW, puts={TAIL: w.file(b"new tail")})
        self.put("origin", w.snapshot(a)[0])
        self.put("start", w.patch(a, b))
        orphan = w.update(b, w.SPINE)
        link_parent = w.update(b, puts={w.BRANCH: w.link(b"replaced-\xff")})
        wrong = "0" * 64
        cases = {
            "missing selected ancestor": (w.patch(b, orphan), w.patch(orphan, b)),
            "link over untouched child": (w.patch(b, link_parent), w.patch(link_parent, b)),
            "linked target lie": (w.patch(b, a, target=wrong), w.patch(a, b, base=wrong)),
            "repeat put": (w.patch(b, b, rows=[w.operation(TAIL, b[TAIL])]), w.patch(b, a)),
            "double drop": (w.patch(b, b, rows=[w.operation(w.RAW)]), w.patch(b, a)),
            "truncated tail": (w.patch(b, a), w.patch(a, b)[:-1]),
            "bad checksum": (w.patch(b, a), w.patch(a, b).replace(b'"size":8', b'"size":9')),
        }
        self.assertNotEqual(cases["bad checksum"][1], w.patch(a, b))
        for reason, (middle, end) in cases.items():
            self.put("middle", middle)
            self.put("end", end)
            with self.subTest(reason=reason):
                names = ("origin", "start", "middle", "end")
                self.reject("verify", FLAG, *names)
                self.reject("replay", FLAG, *names, "--output", "saved/incomplete")
                self.reject("check", "origin", FLAG, "--step", "start", "--step=middle",
                            "--step", "end", *live.m.BIND, "--label", "empty", "--stats",
                            "--chunk-entries=1", "--delta-output", "saved/incomplete")

    def test_option_scope_and_protected_inputs(self):
        base, first = "latest", "90-first"
        bind = live.m.BIND
        chunk = ("--chunk-entries", "1", "--checkpoint", "saved/no")
        (self.home / "link").symlink_to(first)
        os.link(self.home / first, self.out / "alias")
        for command in (
            ("verify", base), ("verify", base, first, FLAG), ("verify", base, "link"),
            ("replay", base, first), ("replay", base, first, "--output", "saved/alias"),
            ("check", base, *bind, *chunk), ("check", *live.CHAIN, *bind),
            ("check", *live.CHAIN, *bind, "--delta-output", "saved/no"),
            ("watch", "--from", base, "--step", first, *bind, "--scans", "1"),
            ("snapshot", *bind, "--chunk-entries=1", "--output", "saved/no"),
            ("history", *live.CHAIN), ("squash", base, first), ("diff", base, "old"),
        ):
            with self.subTest(command=command):
                self.reject(*command, FLAG)


if __name__ == "__main__":
    unittest.main()
