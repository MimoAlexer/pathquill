"""Run python3 -B tests/live_recording.py ./pathquill -v. Generated roots only."""

import json
import stat
import unittest

import chunk_live as model


m = model.m
SCANS = (7, 31, 1209, 9771, 60000)
MIDDLE = {**m.AFTER, ("zulu", b"temporary-\x81"): m.file(b"not in either endpoint")}
# The recorded base already matches the live tree. Only a complete replay
# produces the reference differences, including the original raw-byte move.
ROUTE = (m.AFTER, MIDDLE, MIDDLE, m.BEFORE)


def view(*, watch=False, summary=False, **selection):
    groups, changes, totals = m.report(**selection)
    flags = [x for group in groups for x in group]
    if summary:
        flags.append("--summary")
    data = totals if summary else changes
    if watch:
        records = [json.loads(line) for line in data.splitlines()]
        data = b"".join(m.line(dict(schema=r.pop("schema"), scan=1, **r)) for r in records
                        if not summary or r["changes"])
    return flags, data, int(bool(changes))


class LiveRecording(unittest.TestCase):
    setUp = model.ChunkLive.setUp
    invoke = model.ChunkLive.invoke
    save = model.ChunkLive.save
    refuse = model.ChunkLive.refuse

    def source(self, name, states=ROUTE, damage=False):
        src = self.home / name
        src.mkdir()
        members = {src / "base.pq": model.snapshot(states[0])[0]}
        for n, a, b in zip(SCANS, states, states[1:]):
            members[src / f"step-{n:020d}.delta"] = model.delta(a, b)
        if damage:
            last = next(reversed(members))
            members[last] = members[last][:-1]
        for path, data in reversed(list(members.items())):
            path.write_bytes(data)
            path.chmod(0o600)
        self.inputs.update(members)
        self.addCleanup(lambda: self.assertEqual(set(src.iterdir()), set(members)))
        return src

    def poll(self, src, *args, rows=b"", code=0):
        stderr = self.invoke("watch", f"--recording={src}", *m.BIND, "--stats", "--scans", "1",
                             "--debounce-ms", "0", "--jobs", "2", *args, code=code, stdout=rows)
        metric = json.loads(stderr)
        self.assertEqual((metric["schema"], metric["scan"], metric["entries"]),
                         ("pathquill.scan.v1", 1, len(m.AFTER)))

    def private(self, path, data):
        self.assertEqual(path.lstat().st_mode, stat.S_IFREG | 0o600)
        self.assertEqual(path.read_bytes(), data)

    def test_check_plain_and_streaming_save_the_whole_replayed_comparison(self):
        src = self.source("session Δ")
        flags, rows, code = view(moves=True, ignore=True, hide=True)
        self.invoke("check", "--recording", src, *m.BIND, *flags, code=code, stdout=rows)
        for opts in (dict(moves=True, events=("moved",), profile=True),
                     dict(labels=("empty", "zulu"), ignore=True)):
            for output in model.DESTS:
                with self.subTest(options=opts, output=output):
                    flags, rows, code = view(summary=output == "--checkpoint", **opts)
                    self.save(("--recording", src), output, 1, args=("--stream-steps", *flags),
                              rows=rows, code=code)

    def test_watch_filtered_reports_preserve_hidden_metadata_and_status(self):
        src = self.source("gapped")
        flags, rows, code = view(watch=True, labels=("alpha", "empty"), hide=True,
                                 events=("added", "replaced", "modified"), ignore=True)
        change = self.out / "full.delta"
        self.poll(src, *flags, "--check", "--until-change", "--delta-output", change,
                  rows=rows, code=code)
        self.private(change, model.delta(m.BEFORE, m.AFTER))
        flags, rows, _ = view(watch=True, summary=True, labels=("alpha", "empty"),
                              events=("added", "removed"), only=m.PAIR)
        current = self.out / "full.pq"
        self.poll(src, *flags, "--checkpoint", current, rows=rows)  # Without --check status stays zero.
        self.private(current, model.snapshot(m.AFTER)[0])

    def test_independent_continuation_restarts_numbering_and_can_resume(self):
        src = self.source("original")
        dest = self.out / "continued"
        dest.mkdir()
        self.poll(src, "--label", "empty", "--check", "--record-steps", dest)
        first = dest / "step-00000000000000000001.delta"
        self.assertEqual(set(dest.iterdir()), {dest / "base.pq", first})
        self.private(dest / "base.pq", model.snapshot(m.BEFORE)[0])
        self.private(first, model.delta(m.BEFORE, m.AFTER))
        self.save((f"--recording={dest}",), "--delta-output", 2,
                  before=m.AFTER, args=("--stream-steps",))
        caught = self.out / "caught-up"
        caught.mkdir()
        self.poll(dest, "--check", "--record-steps", caught)
        self.assertEqual(set(caught.iterdir()), {caught / "base.pq"})
        self.private(caught / "base.pq", model.snapshot(m.AFTER)[0])

    def test_base_only_recording_with_and_without_live_changes(self):
        changed = self.source("base-only", (m.BEFORE,))
        flags, rows, code = view(watch=True, only=m.PAIR)
        self.poll(changed, "--check", *flags, rows=rows, code=code)
        self.save(("--recording", changed), "--delta-output", 2, args=("--stream-steps",),
                  rows=m.report()[1], code=1)
        unchanged = self.source("current", (m.AFTER,))
        self.invoke("check", "--recording", unchanged, *m.BIND, code=0)
        self.save(("--recording", unchanged), "--checkpoint", 1, before=m.AFTER)
        target = self.out / "identity"
        self.poll(unchanged, "--check", "--delta-output", target)
        self.private(target, model.delta(m.AFTER, m.AFTER))

    def test_broken_recordings_fail_before_first_scan_even_when_hidden(self):
        # The hidden/copy child survives the illegal replacement of its parent.
        broken = {**m.BEFORE, ("alpha", b"hidden"): m.file(b"cannot contain children")}
        bad = (self.source("late-corruption", damage=True),
               self.source("healed", (*ROUTE, broken, m.BEFORE)))
        dest = self.out / "unused"
        dest.mkdir()
        for src in bad:
            with self.subTest(session=src.name):
                args = ("--recording", src, *m.BIND, "--label", "empty")
                self.refuse("check", *args, "--checkpoint", "saved/no")
                self.refuse("check", *args, "--chunk-entries=1", "--stream-steps",
                            "--delta-output", "saved/no")
                self.refuse("watch", *args, "--scans", "1", "--record-steps", dest)
                self.assertEqual(list(dest.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
