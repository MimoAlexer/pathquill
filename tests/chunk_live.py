"""Run python3 -B tests/chunk_live.py ./pathquill -v."""

import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

import events as m  # Independent endpoints, expected reports and CLI argument.


CHAIN = ("latest", "--step", "90-first", "--step=01-final")
DESTS = ("--checkpoint", "--delta-output")
LIMITS = ("--limit-entries", "--limit-bytes", "--limit-file-bytes")


def snapshot(tree):
    header = dict(schema="pathquill.snapshot.v1", roots=m.ROOTS, include=["*", "hidden/**"],
                  exclude=["private"], entries=len(tree))
    rows = [dict(**m.location(k), **m.fields(tree[k])) for k in sorted(tree)]
    return m.seal(header, rows)


def delta(old, new):
    rows = []
    for key in sorted(old.keys() | new.keys()):
        if old.get(key) == new.get(key):
            continue
        op = dict(**m.location(key), op="put" if key in new else "drop")
        if key in new:
            op.update(m.fields(new[key]))
        rows.append(op)
    return m.seal(dict(schema="pathquill.delta.v1", base=snapshot(old)[1],
                       target=snapshot(new)[1], changes=len(rows)), rows)[0]


def sizes(tree):
    return [len(data) for kind, _, data in tree.values() if kind == "file"]


class ChunkLive(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-chunk-live-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.out = self.home / "saved"
        self.out.mkdir()
        self.live = self.home / "live"
        for root in m.ROOTS:
            (self.live / root / "private").mkdir(parents=True)
            (self.live / root / "private/drop").write_bytes(b"excluded" * 100)
        for (root, name), (kind, mode, payload) in sorted(m.AFTER.items()):
            path = self.live / root / os.fsdecode(name)
            if kind == "symlink":
                os.symlink(payload, os.fsencode(path))
                continue
            if kind == "dir":
                path.mkdir()
            else:
                path.write_bytes(payload)
            path.chmod(mode)
        (self.live / "alpha/type/unmatched").write_bytes(b"outside includes" * 100)
        # The chain starts at the live value and ends at the differing BEFORE
        # value, so skipping even one step changes both the report and delta.
        middle = {**m.AFTER, ("zulu", b"transient"): m.file(b"intermediate")}
        self.inputs = {
            "old": snapshot(m.BEFORE)[0], "latest": snapshot(m.AFTER)[0],
            "90-first": delta(m.AFTER, middle), "01-final": delta(middle, m.BEFORE),
            "pair.json": m.line(dict(schema="pathquill.filters.v1",
                                     include=["from-?.txt", "to-?.txt"], exclude=[])),
        }
        for name, data in self.inputs.items():
            (self.home / name).write_bytes(data)

    def invoke(self, *args, code, stdout=b""):
        p = subprocess.run([m.CLI, *args], cwd=self.home, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=12, umask=0)
        self.assertEqual(p.returncode, code, (args, p.stderr[:500]))
        self.assertEqual(p.stdout, stdout, args)
        for name, data in self.inputs.items():
            self.assertEqual((self.home / name).read_bytes(), data)
        return p.stderr

    def save(self, origin, flag, n, *, before=m.BEFORE, after=m.AFTER, args=(), rows=b"", code=0):
        prior = set(self.out.iterdir())
        target = self.out / f"capture {len(prior)}"
        stderr = self.invoke("check", *origin, *m.BIND, *args, "--stats", "--jobs", "3",
                             "--chunk-entries", str(n), flag, target, code=code, stdout=rows)
        data = json.loads(stderr)
        count = len(sizes(after))
        expected = dict(schema="pathquill.scan.v1", scan=1, retries=0, roots=len(m.ROOTS),
                        entries=len(after), files=count, hashed_files=count,
                        bytes_hashed=sum(sizes(after)), cache_hits=0)
        self.assertEqual({k: data[k] for k in expected}, expected)
        self.assertEqual(set(self.out.iterdir()), prior | {target})
        self.assertEqual(target.lstat().st_mode, stat.S_IFREG | 0o600)
        expected = snapshot(after)[0] if flag == "--checkpoint" else delta(before, after)
        self.assertEqual(target.read_bytes(), expected)
        return target

    def test_report_views_and_full_state_are_independent(self):
        cases = (
            (1, False, {}),
            (2, False, dict(moves=True, hide=True)),
            (3, True, dict(moves=True, hide=True, labels=("alpha", "empty"),
                           events=("added", "modified", "moved"), ignore=True)),
            (7, False, dict(moves=True, profile=True, events=("moved",))),
            (1, False, dict(moves=True, only=(m.DST[1],), events=("added",))),
            (2, False, dict(moves=True, profile=True, events=("added", "removed"))),
            (1_000_000, True, dict(labels=("empty", "zulu"), ignore=True)),
        )
        for index, (chunk, summary, opts) in enumerate(cases):
            groups, rows, totals = m.report(**opts)
            flags = [arg for group in groups for arg in group]
            if summary:
                flags.append("--summary")
            for j, output in enumerate(DESTS):
                with self.subTest(options=opts, output=output):
                    origin = CHAIN if (index + j) % 2 else ("old",)
                    self.save(origin, output, chunk, args=flags, rows=totals if summary else rows,
                              code=int(bool(rows)))

    def test_hidden_changes_extend_chain_and_limits_count_every_path(self):
        values = (len(m.AFTER), sum(sizes(m.AFTER)), max(sizes(m.AFTER)))
        exact = tuple(f"{k}={v}" for k, v in zip(LIMITS, values))
        last = self.save(CHAIN, "--delta-output", 1, args=("--label", "empty", *exact))
        applied = (*CHAIN, "--step", last)
        for flag in DESTS:
            self.save(applied, flag, 2, before=m.AFTER)
        for limit, n in zip(LIMITS, values):
            with self.subTest(limit=limit):
                self.refuse("check", *CHAIN, *m.BIND, "--label", "empty", "--jobs", "3",
                            limit, str(n - 1), "--chunk-entries=1", "--checkpoint", "saved/no")

    def test_empty_capture_and_identity_deltas(self):
        # Rebind the same labels to trees containing only the excluded folders.
        self.live.rename(self.home / "retired")
        for label in m.ROOTS:
            (self.live / label / "private").mkdir(parents=True)
        flags = ("--limit-entries=0", "--limit-bytes=0", "--limit-file-bytes=0")
        empty = self.save(CHAIN, "--checkpoint", 1, args=("--label", "empty", *flags), after={})
        self.save(CHAIN, "--delta-output", 1, args=("--label", "empty", *flags), after={})
        for output in DESTS:
            self.save((empty,), output, 1, before={}, after={}, args=flags)

    def refuse(self, *args, early=True):
        def names():
            return {str(p.relative_to(self.home)) for p in self.home.rglob("*")}

        initial = names()
        stderr = self.invoke(*args, "--stats", code=2)
        self.assertTrue(stderr)
        if early:
            self.assertNotIn(b"pathquill.scan.v1", stderr)
            self.assertNotIn(b"pathquill: ready", stderr)
        self.assertEqual(names(), initial)

    def test_bad_input_invalid_scope_and_unsafe_destinations(self):
        for name in ("old", "01-final"):
            body = self.inputs[name]
            damaged = body.replace(b"zzz-mode", b"zzz-edIt")
            self.assertNotEqual(body, damaged)
            (self.home / f"bad-{name}").write_bytes(damaged)
        chunk = ("--chunk-entries=1", "--label", "empty")
        for origin in (("bad-old",), ("latest", "--step", "01-final"),
                       ("latest", "--step", "90-first", "--step", "bad-01-final")):
            self.refuse("check", *origin, *m.BIND, *chunk, "--delta-output", "saved/no")
        self.refuse("check", "old", "--root", "empty=live/empty", *chunk, "--checkpoint", "saved/no")
        self.refuse("check", "old", *m.BIND, *chunk)
        self.refuse("check", "old", *m.BIND, *chunk, "--checkpoint", "saved/a",
                    "--delta-output", "saved/b")
        for value in ("0", "-1", "1000001", "2.5", ""):
            self.refuse("check", "old", *m.BIND, f"--chunk-entries={value}", "--checkpoint", "saved/no")
        (self.home / "alias").symlink_to("saved")
        (self.out / "link").symlink_to("../old")
        for flag in DESTS:
            self.refuse("watch", "--from", "old", *m.BIND, "--scans", "1", *chunk, flag, "saved/no")
            for path in ("old", "90-first", "saved/link", "alias/no", "live/zulu/private/no"):
                with self.subTest(output=flag, path=path):
                    self.refuse("check", *CHAIN, *m.BIND, "--chunk-entries=1", flag, path, early=False)


if __name__ == "__main__":
    unittest.main()
