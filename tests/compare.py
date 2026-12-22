"""Two-sided live comparison. Run python3 -B tests/compare.py ./pathquill -v."""

import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

import events as m  # Independent endpoints, expected event rows and CLI argument.


def bind(right="right"):
    # Deliberately interleave the sides and bind their labels in different orders.
    return ("--right", f"zulu={right}/zulu", "--left", "empty=left = source/empty",
            f"--right=alpha={right}/alpha", "--left", "alpha=left = source/alpha",
            "--left=zulu=left = source/zulu", "--right", f"empty={right}/empty")


def install(parent, tree):
    for label in m.ROOTS:
        (parent / label).mkdir(parents=True)
    for (root, raw), (kind, mode, value) in sorted(tree.items()):
        path = parent / root / os.fsdecode(raw)
        if kind == "symlink":
            os.symlink(value, os.fsencode(path))
            continue
        if kind == "dir":
            path.mkdir()
        else:
            path.write_bytes(value)
        path.chmod(mode)


def sizes(tree):
    return [len(value) for kind, _, value in tree.values() if kind == "file"]


def metric(scan, tree, *, excluded=0, pruned=0):
    files = sizes(tree)
    return dict(schema="pathquill.scan.v1", scan=scan, roots=len(m.ROOTS), entries=len(tree),
                files=len(files), hashed_files=len(files), bytes_hashed=sum(files), cache_hits=0,
                directories=len(m.ROOTS) + sum(v[0] == "dir" for v in tree.values()),
                pruned_dirs=pruned, excluded=excluded, retries=0)


FULL = (metric(1, m.BEFORE), metric(2, m.AFTER))


class Compare(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pq-compare-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.out = self.home / "saved"
        self.out.mkdir()
        install(self.home / "left = source", m.BEFORE)
        install(self.home / "right", m.AFTER)
        for name, data in (("left.pq", m.BEFORE), ("right.pq", m.AFTER)):
            (self.home / name).write_bytes(m.snapshot(data)[0])

    def cli(self, *args, status=0, expected=b"", mask=0):
        p = subprocess.run([m.CLI, *args], cwd=self.home, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=12, umask=mask)
        self.assertEqual(p.returncode, status, (args, p.stderr[:512]))
        self.assertEqual(p.stdout, expected, args)
        return p.stderr

    def metrics(self, stderr, expected):
        stats = [json.loads(line) for line in stderr.splitlines()]
        for record in stats:
            self.assertGreaterEqual(record.pop("elapsed_us"), 0)
        self.assertEqual(stats, list(expected))

    def compare(self, flags, data, code, stats=FULL, roots=bind()):
        args = ("compare", *roots, *flags)
        self.assertEqual(self.cli(*args, expected=data, status=code), b"")
        prior = set(self.out.iterdir())
        dest = self.out / f"changes Δ {len(prior)}"
        err = self.cli(*args, "--stats", "--jobs", "4", "--output", dest, status=code, mask=0o777)
        self.metrics(err, stats)
        self.assertEqual(set(self.out.iterdir()), prior | {dest})
        self.assertEqual(dest.lstat().st_mode, stat.S_IFREG | 0o600)
        self.assertEqual(dest.read_bytes(), data)

    def test_two_live_scans_match_independent_bytes_and_saved_diff(self):
        cases = (
            ({}, False, False),
            ({}, False, True),
            (dict(moves=True, hide=True), False, True),
            (dict(moves=True, ignore=True, hide=True, labels=("empty", "alpha"),
                  events=("moved", "modified", "replaced")), True, True),
            (dict(moves=True, only=(m.DST[1],), events=("added",)), False, True),
            (dict(labels=("zulu", "empty"), ignore=True), True, True),
        )
        for options, summary, check in cases:
            with self.subTest(options=options, summary=summary, check=check):
                groups, rows, totals = m.report(**options)
                flags = [x for group in groups for x in group]
                if check:
                    flags.append("--check")
                if summary:
                    flags.append("--summary")
                data, code = totals if summary else rows, int(check and bool(rows))
                self.cli("diff", "left.pq", "right.pq", *flags, status=code, expected=data)
                self.compare(flags, data, code)

    def test_capture_profile_and_report_selection_are_independent(self):
        includes = ["*.txt", "content", "link", "mode-file", "zzz-mode"]
        profile = dict(schema="pathquill.filters.v1", include=includes, exclude=["mode-file"])
        (self.home / "policy.json").write_bytes(m.line(profile))
        donor = dict(schema="pathquill.snapshot.v1", roots=["unrelated"], include=includes,
                     exclude=["mode-file"], entries=0)
        (self.home / "donor").write_bytes(m.seal(donor, [])[0])
        inline = [x for p in reversed(includes) for x in ("--include", p)] + ["--exclude", "mode-file"]
        stats = []
        for scan, tree in enumerate((m.BEFORE, m.AFTER), 1):
            selected = {k: v for k, v in tree.items() if k[1] in (*m.PAIR, b"content", b"link", b"zzz-mode")}
            stats.append(metric(scan, selected, excluded=1, pruned=2 if scan == 1 else 3))
        groups, rows, _ = m.report(moves=True, events=("moved",), only=m.PAIR, labels=("alpha",))
        report = [x for group in groups for x in group]
        for capture in (inline, ("--filters-from", "policy.json"), ("--filters-from=donor",)):
            with self.subTest(capture=capture):
                self.compare([*capture, *report, "--check"], rows, 1, stats)

    def test_report_omission_keeps_move_ambiguity_but_capture_exclusion_removes_it(self):
        flags = ("--moves", "--only", "clone-*", "--event", "moved", "--check")
        self.compare((*flags, "--omit", "hidden"), b"", 0)
        value = m.fields(m.file(b"ambiguous"))
        moved = dict(schema="pathquill.change.v1", root="alpha", path="clone-new", event="moved",
                     from_path="clone-old", basis="unique-file-content", before=value, after=value)
        stats = [metric(i, {k: v for k, v in tree.items() if k[1].split(b"/")[0] != b"hidden"},
                        excluded=1) for i, tree in enumerate((m.BEFORE, m.AFTER), 1)]
        self.compare(("--exclude", "hidden", *flags), m.line(moved), 1, stats)

    def test_identical_separate_trees_and_empty_reports(self):
        install(self.home / "same", m.BEFORE)
        stats = (FULL[0], metric(2, m.BEFORE))
        roots = bind("same")
        self.compare(("--check",), b"", 0, stats, roots)
        summaries = []
        for label in m.ROOTS:
            files = sizes({k: v for k, v in m.BEFORE.items() if k[0] == label})
            summaries.append(m.line(dict(schema="pathquill.summary.v1", root=label, changes=0,
                added=0, removed=0, modified=0, replaced=0, moved=0, files_before=len(files),
                files_after=len(files), bytes_before=sum(files), bytes_after=sum(files), bytes_delta=0)))
        self.compare(("--summary", "--moves", "--check"), b"".join(summaries), 0, stats, roots)

    def test_per_side_limits_and_late_error_suppress_all_metrics(self):
        limits = ("--limit-entries", "--limit-bytes", "--limit-file-bytes")
        left = sizes(m.BEFORE)
        exact = (len(m.BEFORE), sum(left), max(left))
        flags = [f"{k}={v}" for k, v in zip(limits, exact)]
        self.compare((*flags, "--check"), m.report()[1], 1)
        # Even with an empty report selection the entire capture is charged.
        # Left fits exactly. The extra hidden file makes each right budget fail.
        (self.home / "right/alpha/hidden/large").write_bytes(b"L" * 64)
        for side, offset in (("left", 1), ("right", 0)):
            for flag, value in zip(limits, exact):
                with self.subTest(side=side, limit=flag):
                    prior = set(self.out.iterdir())
                    err = self.cli("compare", *bind(), "--label", "empty", "--summary",
                                   "--jobs=3", "--stats", flag, str(value - offset),
                                   "--output", "saved/refused", status=2)
                    self.assertTrue(err)
                    self.assertNotIn(b"pathquill.scan.v1", err)
                    self.assertEqual(set(self.out.iterdir()), prior)


if __name__ == "__main__":
    unittest.main()
