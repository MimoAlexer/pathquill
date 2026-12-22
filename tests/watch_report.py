"""Bounded public watch tests. Run python3 tests/watch_report.py ./pathquill -v."""

import hashlib
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import unittest


CLI = Path(sys.argv.pop(1) if len(sys.argv) > 1 and not sys.argv[1].startswith("-")
           else "./pathquill").resolve()
ROOTS = ("alpha", "empty", "zulu")
BIND = tuple(word for root in reversed(ROOTS) for word in ("--root", f"{root}=live/{root}"))
CAPTURE = dict(include=["**/*.txt"], exclude=["**/pruned"])
RESUME = ("--from", "base")
FRESH = ("--filters-from", "capture.json")
DAY = "86400000"

ADD = ("alpha", b"src/added.txt")
DROP = ("alpha", b"src/deleted.txt")
RAW = ("alpha", b"src/raw-\xff.txt")
CHANGED = ("alpha", b"src/changed.txt")
MODE = ("alpha", b"src/mode.txt")
TYPE = ("alpha", b"src/type.txt")
HIDDEN = ("alpha", b"src/hidden/note.txt")
OTHER = ("zulu", b"src/changed.txt")
STABLE = ("alpha", b"steady.txt")


def file(data, mode=0o640):
    return "file", mode, data


OLD = {CHANGED: file(b"old", 0o600), DROP: file(b"removed"), MODE: file(b"same"),
       TYPE: file(b"regular"), HIDDEN: file(b"secret"), OTHER: file(b"before"), STABLE: file(b"still")}
LIVE = {ADD: file(b"first"), RAW: file(b"second"), CHANGED: file(b"new", 0o751),
        MODE: file(b"same", 0o750), TYPE: ("symlink", 0o777, b"missing-\xfe"),
        HIDDEN: file(b"not reported"), OTHER: file(b"after"), STABLE: OLD[STABLE]}


def line(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def raw(field, value):
    try:
        return {field: value.decode()}
    except UnicodeDecodeError:
        return {field: None, field + "_hex": value.hex()}


def fields(value):
    if value is None:
        return None
    kind, mode, data = value
    result = dict(kind=kind, mode=f"{mode:04o}")
    if kind == "file":
        result.update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    else:
        result.update(raw("target", data))
    return result


def snapshot(tree):
    header = dict(schema="pathquill.snapshot.v1", roots=ROOTS, **CAPTURE, entries=len(tree))
    body = b"".join(line(dict(root=root, **raw("path", path), **fields(value)))
                    for (root, path), value in sorted(tree.items()))
    header["sha256"] = hashlib.sha256(line(header) + body).hexdigest()
    return line(header) + body


def batch(scan, keys, old=OLD, new=LIVE):
    result = []
    for key in sorted(keys):
        a, b = old.get(key), new.get(key)
        if a == b:
            raise ValueError(f"unchanged fixture path {key!r}")
        event = ("added" if a is None else "removed" if b is None else
                 "modified" if a[0] == b[0] else "replaced")
        result.append(line(dict(schema="pathquill.change.v1", scan=scan, root=key[0],
                                **raw("path", key[1]), event=event, before=fields(a), after=fields(b))))
    return b"".join(result)


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    kind, mode, data = value
    if kind == "symlink":
        os.symlink(data, os.fsencode(path))
    else:
        path.write_bytes(data)
        path.chmod(mode)


class WatchReports(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="pathquill-watch-report-")
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.live = self.base / "live"
        (self.base / "base").write_bytes(snapshot(OLD))
        (self.base / "capture.json").write_bytes(line(dict(schema="pathquill.filters.v1", **CAPTURE)))
        for root in ROOTS:
            write(self.live / root / "pruned" / "ignored.txt", file(b"excluded"))
            write(self.live / root / "other.bin", file(b"not included"))
        for (root, name), data in LIVE.items():
            write(self.live / root / os.fsdecode(name), data)

    def checkpoint(self, name, expected=LIVE):
        self.assertEqual((self.base / name).read_bytes(), snapshot(expected))

    def watch(self, *args, polls, cap=6, quiet="0", expected=b"", status=0, after=(), counts=None):
        # Each action runs after its poll was captured, before the next interval.
        # No guessed startup sleeps. Both successful and broken runs are bounded.
        command = [CLI, "watch", *BIND, "--stats", "--scans", str(cap),
                   "--interval-ms", "220" if after else "15", "--debounce-ms", quiet, *args]
        p = subprocess.Popen(command, cwd=self.base, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        seen = []
        try:
            for number, action in enumerate(after, 1):
                self.assertTrue(select.select([p.stderr], [], [], 5)[0], "missing poll metrics")
                metric = p.stderr.readline()
                self.assertTrue(metric, f"watch stopped before poll {number}")
                self.assertEqual(json.loads(metric)["scan"], number, metric)
                seen.append(metric)
                action()
            stdout, tail = p.communicate(timeout=8)
            self.assertEqual(p.returncode, status, (command, seen, tail))
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=3)
            p.stdout.close()
            p.stderr.close()

        seen.extend(tail.splitlines(keepends=True))
        self.assertEqual(stdout, expected, command)
        if status == 2:
            self.assertTrue(seen[polls:], "missing checkpoint error")
            self.assertNotIn(b"pathquill.scan.v1", b"".join(seen[polls:]))
        else:
            self.assertEqual(len(seen), polls, seen)
        self.assertEqual(len(seen[:polls]), polls)
        for i, record in enumerate(seen[:polls], 1):
            row = json.loads(record)
            self.assertEqual((row["schema"], row["scan"], row["roots"]),
                             ("pathquill.scan.v1", i, len(ROOTS)))
            self.assertEqual(row["entries"], len(LIVE) if counts is None else counts[i - 1])
        self.assertEqual((self.base / "base").read_bytes(), snapshot(OLD))

    def test_resume_publishes_whole_first_matching_batch_and_full_checkpoint(self):
        self.watch(*RESUME, "--label", "empty", "--label", "alpha", "--only", "src/**",
                   "--omit", "src/hidden", "--event", "added", "--event", "modified",
                   "--event", "replaced", "--ignore-mode", "--until-change", "--check",
                   "--checkpoint", "settled", polls=1, status=1, expected=batch(1, [ADD, CHANGED, RAW, TYPE]))
        self.checkpoint("settled")
        # Nothing suppressed by the first report may appear on the next unfiltered resume.
        self.watch("--from", "settled", "--until-change", "--check", cap=3, polls=3)

    def test_status_latches_even_after_more_silent_polls(self):
        self.watch(*RESUME, "--event", "added", "--event", "added", "--check",
                   cap=4, polls=4, expected=batch(1, [ADD, RAW]), status=1)
        self.watch(*RESUME, "--event", "removed", "--until-change", polls=1,
                   expected=batch(1, [DROP]))
        self.watch(*RESUME, "--label", "zulu", "--event", "removed", "--until-change",
                   "--check", cap=3, polls=3)
        self.watch(*RESUME, "--only", "src/mode.txt", "--ignore-mode", "--until-change",
                   "--check", "--checkpoint", "mode", cap=3, polls=3)
        self.checkpoint("mode")

    def test_settlement_and_idle_consider_hidden_activity(self):
        # Poll 1 observes changes. Poll 2 forces them to settle. Even when every
        # event is hidden, the first fully idle poll is poll 3.
        self.watch(*RESUME, "--label", "empty", "--until-change", "--check", "--idle-ms", "1",
                   "--max-delay-ms", "1", "--checkpoint", "idle", quiet=DAY, polls=3)
        self.checkpoint("idle")
        self.watch(*RESUME, "--only", "src/changed.txt", "--omit", "src/hidden",
                   "--max-delay-ms", "1", "--check", "--until-change", quiet=DAY,
                   expected=batch(2, [CHANGED, OTHER]), polls=2, status=1)
        self.watch(*RESUME, "--only", "never", "--idle-ms", "1", "--until-change",
                   "--checkpoint", "pending", "--check", cap=3, quiet=DAY, polls=3, status=2)
        self.assertFalse((self.base / "pending").exists())

    def test_matching_exit_with_late_hidden_pending_edit_has_error_priority(self):
        # The newly observed hidden path has its own quiet period. The emitted
        # batch is still complete, but its status 1 must yield to checkpoint failure.
        def add_hidden():
            write(self.live / "zulu/late.txt", file(b"not settled"))
        initial = set(self.base.iterdir())
        self.watch(*RESUME, "--label", "alpha", "--event", "added", "--until-change",
                   "--check", "--checkpoint", "refused", "--max-delay-ms", "1",
                   quiet=DAY, polls=2, after=(add_hidden,), status=2,
                   expected=batch(2, [ADD, RAW]), counts=(len(LIVE), len(LIVE) + 1))
        self.assertEqual(set(self.base.iterdir()), initial)

    def test_fresh_capture_profile_and_later_selected_batch(self):
        # Directory renames make each batch indivisible. Its parent directory is
        # absent from the sparse capture, and report omission is independent.
        hidden = ("zulu", b"late/invisible.txt")
        one = ("alpha", b"src/batch/one.txt")
        two = ("alpha", b"src/batch/two.txt")
        current = {**LIVE, hidden: file(b"hidden"), one: file(b"1"), two: file(b"2")}
        write(self.base / "offstage/invisible.txt", current[hidden])
        write(self.base / "onstage/one.txt", current[one])
        write(self.base / "onstage/two.txt", current[two])
        actions = (
            lambda: (self.base / "offstage").rename(self.live / "zulu/late"),
            lambda: (self.base / "onstage").rename(self.live / "alpha/src/batch"),
        )
        self.watch(*FRESH, "--only", "src/**", "--only", "late/**", "--omit", "src/hidden",
                   "--label", "alpha", "--event", "added", "--until-change", "--check",
                   "--checkpoint", "fresh", after=actions, polls=3, status=1,
                   counts=(len(LIVE), len(LIVE) + 1, len(LIVE) + 3),
                   expected=batch(3, [one, two], LIVE, current))
        self.checkpoint("fresh", current)

    def test_suppressed_mode_change_advances_settled_before_value(self):
        path = self.live / "alpha/src/mode.txt"
        intermediate = {**LIVE, MODE: file(b"same", 0o600)}
        final = {**LIVE, MODE: file(b"edited", 0o600)}
        self.watch(*FRESH, "--only", "src/mode.txt", "--event", "modified", "--ignore-mode",
                   "--until-change", "--checkpoint", "latest", polls=3,
                   after=(lambda: path.chmod(0o600), lambda: write(path, final[MODE])),
                   expected=batch(3, [MODE], intermediate, final))
        self.checkpoint("latest", final)

    def test_bad_options_fail_before_first_metric(self):
        common = ["watch", *BIND, "--scans", "1", "--stats", "--checkpoint", "unused"]
        for flags in (("--event", "moved"), ("--moves",), ("--summary", "--summary"),
                      ("--event", "other"), ("--event", "Added"), ("--event=",),
                      ("--label", "nonexistent"), ("--only", "a**b"), ("--omit", "../escape"),
                      ("--ignore-mode", "--ignore-mode"), ("--until-change", "--until-change"),
                      ("--check", "--check"), (*RESUME, *FRESH)):
            with self.subTest(flags=flags):
                p = subprocess.run([CLI, *common, *flags], cwd=self.base, stdin=subprocess.DEVNULL,
                                   capture_output=True, timeout=8)
                self.assertEqual((p.returncode, p.stdout), (2, b""), p)
                self.assertTrue(p.stderr)
                self.assertNotIn(b"pathquill.scan.v1", p.stderr)
                self.assertNotIn(b"pathquill: ready", p.stderr.splitlines())
                self.assertFalse((self.base / "unused").exists())


if __name__ == "__main__":
    unittest.main()
