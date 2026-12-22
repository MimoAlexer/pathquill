"""Run python3 -B tests/kind_events.py ./pathquill -v. Synthetic roots and manifests only."""

from collections import Counter
import json
import stat
import unittest

import compare  # Shared live fixtures, CLI argument and bounded subprocess runner.
import chain
import debounce_stats as ds


m = compare.m
BIND = tuple(word for label in reversed(m.ROOTS) for word in ("--root", f"{label}=right/{label}"))
KINDS = ("file", "dir", "symlink", "fifo", "socket", "block", "char")
SCANS = (4, 17, 93)


def options(kinds):
    return [word for k in kinds for word in ("--kind", k)]


def matches(row, kinds):
    return any(row[side] and row[side]["kind"] in kinds for side in ("before", "after"))


def wire(rows, scan=None):
    if scan is not None:
        rows = [dict(schema=r["schema"], scan=scan, **{k: v for k, v in r.items() if k != "schema"})
                for r in rows]
    return b"".join(map(m.line, rows))


def projected(kinds, **filters):
    # Resolve ordinary events including moves first. Only the event counters
    # change when a kind is omitted from a summary, never the inventory totals.
    groups, events, summaries = m.report(**filters)
    rows = [row for row in map(json.loads, events.splitlines()) if matches(row, kinds)]
    totals = list(map(json.loads, summaries.splitlines()))
    for row in totals:
        counts = Counter(r["event"] for r in rows if r["root"] == row["root"])
        row.update(changes=sum(counts.values()), **{k: counts[k] for k in m.EVENTS})
    return options(kinds) + [word for group in groups for word in group], rows, totals


def timeline():
    file = m.file(b"payload")
    link = ("symlink", 0o777, b"missing-\xfe")
    fifo, socket, block, char = [(kind, 0o600, None) for kind in KINDS[3:]]
    # Special kinds exist only as metadata. No device or socket is opened.
    values = {
        ("alpha", b"cycle-\xff"): (file, fifo, link, file),
        ("alpha", b"drive"): (block, ("block", 0o640, None), None, char),
        ("alpha", b"server"): (socket, char, fifo, file),
        ("alpha", b"typed"): (("dir", 0o750, None), link, None, link),
        ("zulu", b"gone"): (char, None, None, char),
        ("zulu", b"new"): (None, socket, socket, None),
    }
    return [{key: series[i] for key, series in values.items() if series[i] is not None}
            for i in range(4)]


def transitions(states, kinds, *, events=(), ignore=False, restored=False, scans=None, step=False):
    rows = []
    for key in sorted(set().union(*states)):
        values = [tree.get(key) for tree in states]
        changes = [(i, a, b) for i, (a, b) in enumerate(zip(values, values[1:]), 1) if a != b]
        if restored and (values[0] is None or values[0] != values[-1] or len(changes) < 3):
            continue
        for i, a, b in changes:
            if not any(v and v[0] in kinds for v in (a, b)):
                continue
            event = ("added" if not a else "removed" if not b else
                     "replaced" if a[0] != b[0] else "modified")
            if (events and event not in events) or (ignore and event == "modified" and a[2] == b[2]):
                continue
            rows.append(dict(schema="pathquill.history-transition.v1", step=i,
                             scan=scans[i - 1] if scans else None, **m.location(key), event=event,
                             before=m.fields(a), after=m.fields(b)))
    return sorted(rows, key=lambda row: row["step"]) if step else rows


class KindEvents(unittest.TestCase):
    cli = compare.Compare.cli

    def setUp(self):
        compare.Compare.setUp(self)
        self.full, target = m.snapshot(m.AFTER)
        self.delta = m.delta(m.snapshot(m.BEFORE)[1], target)

    def save(self, args, data, status, flag="--output", expected=b""):
        before = set(self.out.iterdir())
        dest = self.out / f"result {len(before)}"
        stderr = self.cli(*args, flag, dest, status=status, expected=expected, mask=0o777)
        self.assertEqual(set(self.out.iterdir()), before | {dest})
        self.assertEqual(dest.lstat().st_mode, stat.S_IFREG | 0o600)
        self.assertEqual(dest.read_bytes(), data)
        return stderr

    def test_ordinary_and_external_move_paths(self):
        cases = (
            (("file",), dict(ignore=True, hide=True)),
            (("dir",), {}),
            (("symlink", "dir", "symlink"), dict(labels=("empty", "alpha"), ignore=True,
                                                 events=("modified", "replaced", "moved"))),
            (("file", "dir"), dict(events=("replaced",))),
            (("symlink",), dict(events=("moved",))),
            (("file",), dict(events=("added",), only=(m.DST[1],))),
            (("file",), dict(events=("moved",), only=m.PAIR)),
            (("socket", "block", "char", "fifo"), {}),
        )
        for kinds, filters in cases:
            flags, rows, totals = projected(kinds, moves=True, **filters)
            status = int(bool(rows))
            for summary, report in ((False, rows), (True, totals)):
                with self.subTest(kinds=kinds, filters=filters, summary=summary):
                    extra = ["--summary"] if summary else []
                    data = wire(report)
                    for cmd in (("diff", "left.pq", "right.pq"), ("compare", *compare.bind())):
                        args = (*cmd, *flags, "--check", *extra)
                        self.cli(*args, status=status, expected=data)
                        self.save((*args, "--chunk-entries", "1"), data, status)
                    check = ("check", "left.pq", *BIND, *flags, *extra)
                    self.cli(*check, status=status, expected=data)
                    save = ("--delta-output", self.delta) if summary else ("--checkpoint", self.full)
                    self.save((*check, "--chunk-entries", "2"), save[1], status, save[0], data)

    def test_watch_selection_summary_metrics_and_full_saves(self):
        cases = (
            (("dir",), dict(ignore=True)),
            (("file", "symlink"), dict(only=(b"type", b"link", b"mode-file", *m.PAIR))),
            (("symlink",), dict(events=("added", "removed"))),
            (("file",), dict(labels=("zulu",), ignore=True)),
        )
        for kinds, filters in cases:
            flags, rows, totals = projected(kinds, **filters)
            n = len(m.ORDINARY)
            for summary in (False, True):
                with self.subTest(kinds=kinds, summary=summary):
                    report = [r for r in totals if r["changes"]] if summary else rows
                    args = ("watch", "--from", "left.pq", *BIND, "--debounce-ms", "0",
                            "--scans", "1", "--check", "--debounce-stats", *flags)
                    if summary:
                        args += ("--summary",)
                    err = self.save(args, self.full, int(bool(rows)), "--checkpoint", wire(report, 1))
                    self.assertEqual(err, ds.metric(1, started=n, settled=n, selected=len(rows)))

    def test_all_kinds_and_complete_path_qualification(self):
        states = timeline()
        folder = self.home / "recording"
        folder.mkdir()
        snapshots = []
        steps = []
        for i, state in enumerate(states):
            data, digest = m.snapshot(state)
            path = self.home / f"state {i}"
            path.write_bytes(data)
            snapshots.append(path)
            if i == 0:
                (folder / "base.pq").write_bytes(data)
            else:
                old, new = [{k: m.fields(v) for k, v in tree.items()} for tree in states[i-1:i+1]]
                part = folder / f"step-{SCANS[i-1]:020d}.delta"
                part.write_bytes(chain.patch(old, new, base=prior, target=digest))
                steps.extend(("--step", part))
            prior = digest

        cases = [((kind,), {}) for kind in KINDS] + [
            (("char", "block", "char"), dict(ignore=True)),
            (("fifo",), dict(restored=True, events=("replaced",))),
            (("dir",), dict(events=("added", "removed"))),
        ]
        for kinds, filters in cases:
            flags = options(kinds)
            if filters.get("ignore"):
                flags.append("--ignore-mode")
            if filters.get("restored"):
                flags.extend(("--net", "restored", "--min-changes", "3"))
            for event in filters.get("events", ()):
                flags.extend(("--event", event))
            rows = transitions(states, kinds, **filters)
            if filters.get("restored"):
                # The third change restores the file but neither endpoint is a FIFO.
                self.assertEqual([r["step"] for r in rows], [1, 2])
            status = int(bool(rows))
            with self.subTest(kinds=kinds, filters=filters):
                args = ("history", "--transitions", "--check", *flags)
                self.cli(*args, *snapshots, expected=wire(rows), status=status)
                self.save((*args, snapshots[0], *steps, "--stream-steps"), wire(rows), status)
                ordered = transitions(states, kinds, scans=SCANS, step=True, **filters)
                self.save((*args, "--recording", folder, "--stream-steps", "--order", "step",
                           "--chunk-entries", "1"), wire(ordered), status)
                if not filters:
                    changed = [dict(schema="pathquill.change.v1", **{k: v for k, v in row.items()
                               if k not in ("schema", "step", "scan")}) for row in rows if row["step"] == 1]
                    self.cli("diff", *snapshots[:2], *flags, "--check", status=int(bool(changed)),
                             expected=wire(changed))

    def test_invalid_kinds_and_history_scope(self):
        pairs = ("left.pq", "right.pq")
        for args in (("diff", *pairs), ("compare", *compare.bind()), ("check", "left.pq", *BIND),
                     ("watch", "--from", "left.pq", *BIND, "--scans", "1"),
                     ("history", *pairs, "--transitions")):
            for bad in ("link", "File", ""):
                self.assertTrue(self.cli(*args, "--kind", "file", f"--kind={bad}", status=2))
        for mode in ((), ("--summary",), ("--by-step",), ("--most-changed", "1")):
            self.assertTrue(self.cli("history", *pairs, *mode, "--kind", "file", status=2))


if __name__ == "__main__":
    unittest.main()
