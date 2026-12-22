"""Event filtering through the public CLI. Run python3 tests/events.py ./pathquill."""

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
BIND = tuple(arg for label in reversed(ROOTS) for arg in ("--root", f"{label}=live/{label}"))
EVENTS = ("added", "removed", "modified", "replaced", "moved")
SRC, DST = ("alpha", b"from-\x80.txt"), ("alpha", b"to-\xff.txt")
PAIR = (SRC[1], DST[1])


def file(data, mode=0o640):
    return "file", mode, data


# Independently describe the endpoints and classify each changed key. The
# hidden copy blocks a second rename, even when the directory is omitted.
SAME = {
    ("alpha", b"hidden"): ("dir", 0o750, None),
    ("alpha", b"hidden/copy"): file(b"ambiguous"),
    ("alpha", b"stable"): file(b"unchanged"),
    ("zulu", b"copy"): file(b"unique move"),
}
BEFORE = {
    **SAME,
    ("alpha", b"mode-dir"): ("dir", 0o755, None),
    ("alpha", b"mode-file"): file(b"permissions", 0o600),
    ("alpha", b"content"): file(b"same length A", 0o600),
    ("alpha", b"length"): file(b"x"),
    ("alpha", b"link"): ("symlink", 0o777, b"old"),
    ("alpha", b"type"): file(b"becomes a directory"),
    ("alpha", b"deleted"): file(b"gone"),
    ("alpha", b"clone-old"): file(b"ambiguous"),
    SRC: file(b"unique move", 0o600),
    ("zulu", b"zzz-mode"): file(b"quiet root", 0o640),
}
AFTER = {
    **SAME,
    ("alpha", b"mode-dir"): ("dir", 0o700, None),
    ("alpha", b"mode-file"): file(b"permissions", 0o750),
    ("alpha", b"content"): file(b"same length B", 0o751),
    ("alpha", b"length"): file(b"longer"),
    ("alpha", b"link"): ("symlink", 0o777, b"new-\xfe"),
    ("alpha", b"type"): ("dir", 0o750, None),
    ("alpha", b"created"): file(b"brand new"),
    ("alpha", b"clone-new"): file(b"ambiguous"),
    DST: file(b"unique move", 0o755),
    ("zulu", b"zzz-mode"): file(b"quiet root", 0o600),
}
MODE_ONLY = {("alpha", b"mode-dir"), ("alpha", b"mode-file"), ("zulu", b"zzz-mode")}
ORDINARY = {
    **{key: "modified" for key in MODE_ONLY},
    ("alpha", b"content"): "modified",
    ("alpha", b"length"): "modified",
    ("alpha", b"link"): "modified",
    ("alpha", b"type"): "replaced",
    ("alpha", b"deleted"): "removed",
    ("alpha", b"created"): "added",
    ("alpha", b"clone-old"): "removed",
    ("alpha", b"clone-new"): "added",
    SRC: "removed", DST: "added",
}


def raw(name, value):
    try:
        return {name: value.decode()}
    except UnicodeDecodeError:
        return {name: None, name + "_hex": value.hex()}


def location(key):
    return dict(root=key[0], **raw("path", key[1]))


def fields(value):
    if value is None:
        return None
    kind, mode, data = value
    result = dict(kind=kind, mode=f"{mode:04o}")
    if kind == "file":
        result.update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    elif kind == "symlink":
        result.update(raw("target", data))
    return result


def line(row):
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def seal(header, rows):
    body = b"".join(map(line, rows))
    digest = hashlib.sha256(line(header) + body).hexdigest()
    return line(dict(header, sha256=digest)) + body, digest


def snapshot(tree):
    rows = [dict(**location(key), **fields(tree[key])) for key in sorted(tree)]
    return seal(dict(schema="pathquill.snapshot.v1", roots=ROOTS, include=[], exclude=[],
                     entries=len(rows)), rows)


def delta(old_hash, new_hash):
    rows = []
    for key in sorted(BEFORE.keys() | AFTER.keys()):
        if BEFORE.get(key) == AFTER.get(key):
            continue
        row = dict(**location(key), op="put" if key in AFTER else "drop")
        if key in AFTER:
            row.update(fields(AFTER[key]))
        rows.append(row)
    return seal(dict(schema="pathquill.delta.v1", base=old_hash, target=new_hash,
                     changes=len(rows)), rows)[0]


def report(events=(), moves=False, ignore=False, labels=(), only=(), hide=False, profile=False):
    """Return option groups and explicit expected records for one selection."""
    groups = [("--label", name) for name in labels] + [("--event", kind) for kind in events]
    if moves:
        groups.append(("--moves",))
    if ignore:
        groups.append(("--ignore-mode",))
    if hide:
        groups.append(("--omit", "hidden"))
    if profile:
        groups.append(("--filters-from", "pair.json"))
        only = PAIR
    else:
        # All selected names except the two raw endpoints are literal.
        for name in only:
            pattern = {SRC[1]: "from-?.txt", DST[1]: "to-?.txt"}.get(name)
            groups.append(("--only", pattern or name.decode()))
    labels = sorted(labels or ROOTS)
    keys = {k for k in BEFORE.keys() | AFTER.keys() if k[0] in labels
            and (not only or k[1] in only)
            and not (hide and k[1].split(b"/")[0] == b"hidden")}
    changes = {k: event for k, event in ORDINARY.items() if k in keys}
    if moves and SRC in keys and DST in keys:
        del changes[SRC]
        changes[DST] = "moved"
    rows, summaries = [], []
    for root in labels:
        counts = Counter()
        for key, kind in sorted(changes.items()):
            if key[0] != root or (ignore and key in MODE_ONLY) or (events and kind not in events):
                continue
            counts[kind] += 1
            row = dict(schema="pathquill.change.v1", **location(key), event=kind)
            if kind == "moved":
                row.update(raw("from_path", SRC[1]), basis="unique-file-content")
            row.update(before=fields(BEFORE.get(SRC if kind == "moved" else key)),
                       after=fields(AFTER.get(key)))
            rows.append(row)
        # File totals describe the selected inventory, even for zero-event reports.
        totals = [[len(v[2]) for k, v in tree.items() if k[0] == root and k in keys and v[0] == "file"]
                  for tree in (BEFORE, AFTER)]
        old, new = map(sum, totals)
        summaries.append(dict(schema="pathquill.summary.v1", root=root, changes=sum(counts.values()),
                              **{kind: counts[kind] for kind in EVENTS},
                              files_before=len(totals[0]), files_after=len(totals[1]),
                              bytes_before=old, bytes_after=new, bytes_delta=new - old))
    return groups, b"".join(map(line, rows)), b"".join(map(line, summaries))


class Events(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="pathquill-events-")
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name)
        for root in ROOTS:
            (cls.base / "live" / root).mkdir(parents=True)
        for (root, name), (kind, mode, payload) in sorted(AFTER.items()):
            path = cls.base / "live" / root / os.fsdecode(name)
            if kind == "symlink":
                os.symlink(payload, os.fsencode(path))
                continue
            if kind == "dir":
                path.mkdir()
            else:
                path.write_bytes(payload)
            path.chmod(mode)
        cls.before, old = snapshot(BEFORE)
        cls.after, new = snapshot(AFTER)
        cls.full_delta = delta(old, new)
        (cls.base / "a").write_bytes(cls.before)
        (cls.base / "b").write_bytes(cls.after)
        (cls.base / "full.delta").write_bytes(cls.full_delta)
        (cls.base / "bad").write_bytes(cls.before.replace(b"zzz-mode", b"zzz-edit"))
        (cls.base / "pair.json").write_bytes(line(dict(schema="pathquill.filters.v1",
            include=["from-?.txt", "to-?.txt"], exclude=[])))

    def cli(self, *args, status=0, expected=b""):
        p = subprocess.run([CLI, *args], cwd=self.base, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=12)
        self.assertEqual(p.returncode, status, (args, p.stderr, p.stdout[:160]))
        self.assertEqual(p.stdout, expected, args)
        if status == 2:
            self.assertTrue(p.stderr, args)

    def compare(self, **options):
        groups, rows, totals = report(**options)
        forward = [word for group in groups for word in group]
        reverse = [word for group in reversed(groups) for word in group]
        status = int(bool(rows))
        self.cli("diff", *forward, "a", "b", expected=rows)
        self.cli("diff", "--check", "--summary", *reverse, "a", "b", status=status, expected=totals)
        self.cli("check", "a", *reverse, *BIND, status=status, expected=rows)
        self.cli("check", "a", *BIND, *forward, "--summary", status=status, expected=totals)

    def test_fixture_and_ordinary_reports(self):
        self.cli("snapshot", *BIND, expected=self.after)
        self.cli("replay", "a", "full.delta", expected=self.after)
        self.compare()
        self.compare(moves=True)

    def test_event_unions_duplicates_and_full_metadata(self):
        for event in EVENTS:
            with self.subTest(event=event):
                self.compare(events=(event,), moves=True, ignore=True)
        self.compare(events=("modified", "added", "modified", "replaced"))
        self.compare(events=("moved", "added", "moved"), moves=True, ignore=True, hide=True)
        self.compare(events=("removed", "added"), moves=True, hide=True)

    def test_ignore_mode_only_suppresses_permission_only_differences(self):
        self.compare(ignore=True)
        self.compare(events=("modified",), only=(b"mode-dir", b"mode-file"), ignore=True)
        self.compare(labels=("zulu", "empty"), ignore=True)
        self.compare(labels=("zulu",), events=("modified",))
        self.compare(events=("modified", "replaced"), ignore=True,
                     only=(b"content", b"length", b"link", b"type"))

    def test_endpoint_visibility_precedes_event_selection(self):
        self.compare(events=("removed", "added"), moves=True, only=PAIR)
        self.compare(events=("removed", "added"), only=PAIR)
        self.compare(events=("moved",), moves=True, ignore=True, profile=True)
        self.compare(events=("added",), moves=True, only=(DST[1],))
        self.compare(events=("removed",), moves=True, only=(SRC[1],))
        self.compare(events=("moved",), moves=True, only=(DST[1],))
        self.compare(events=("moved",), moves=True, only=(b"clone-old", b"clone-new"), hide=True)

    def test_check_capture_never_discards_filtered_changes(self):
        cases = (
            dict(events=("modified",), ignore=True, only=(b"mode-file",)),
            dict(events=("added", "removed"), moves=True, profile=True),
            dict(events=("moved",), moves=True, labels=("alpha",), ignore=True),
        )
        for i, opts in enumerate(cases):
            groups, rows, _ = report(**opts)
            args = [word for group in groups for word in group]
            for flag in ("--checkpoint", "--delta-output"):
                name = f"capture-{i}{flag}"
                with self.subTest(flag=flag, options=opts):
                    self.cli("check", "a", *BIND, *args, flag, name, status=int(bool(rows)), expected=rows)
                    actual = (self.base / name).read_bytes()
                    self.assertEqual(actual, self.after if flag == "--checkpoint" else self.full_delta)
                    if flag == "--delta-output":
                        self.cli("replay", "a", name, expected=self.after)

    def test_bad_final_checksum_never_releases_filtered_results(self):
        for flags in (("--event", "added"), ("--event", "moved", "--moves", "--summary"),
                      ("--ignore-mode", "--only", "mode-file", "--event", "modified")):
            self.cli("diff", "--check", *flags, "bad", "b", status=2)
            self.cli("diff", *flags, "b", "bad", status=2)
            self.cli("check", "bad", *BIND, *flags, "--checkpoint", "unused", status=2)
            self.assertFalse((self.base / "unused").exists())

    def test_invalid_values_and_duplicate_switches(self):
        for flags in (("--event", "moved"), ("--event", "added", "--event", "moved"),
                      ("--event", "unknown"), ("--event", "Added"), ("--event", "added,removed"),
                      ("--event=",), ("--event",), ("--ignore-mode", "--ignore-mode")):
            self.cli("diff", "a", "b", *flags, status=2)
            self.cli("check", "a", *BIND, *flags, status=2)

    def test_nonreporting_commands_reject_both_switches(self):
        for command in (
            ("snapshot", *BIND), ("links", "a"), ("duplicates", "a"),
            ("inspect", "a"), ("inspect", "--filters", "a"), ("verify", "a"),
            ("history", "a", "b"), ("delta", "a", "b"), ("replay", "a", "full.delta"),
        ):
            for flags in (("--event", "added"), ("--ignore-mode",)):
                with self.subTest(command=command, flags=flags):
                    self.cli(*command, *flags, status=2)


if __name__ == "__main__":
    unittest.main()
