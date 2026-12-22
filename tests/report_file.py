"""Saved diff and delta tests. Run python3 report_file.py ./pathquill -v."""

import json
import os
from pathlib import Path
import resource
import stat
import subprocess
import tempfile
import unittest

import events as model  # Independent synthetic endpoints, reports and CLI argument.


def large_pair():
    left, right, changes, edits = {}, {}, [], []
    for i in range(768):
        key = ("alpha", f"staged-report-datum-{i:04}.bin".encode())
        left[key] = model.file(f"before-{i}".encode())
        right[key] = model.file(f"after-{i}".encode())
        before, after = model.fields(left[key]), model.fields(right[key])
        changes.append(dict(schema="pathquill.change.v1", **model.location(key),
                            event="modified", before=before, after=after))
        edits.append(dict(**model.location(key), op="put", **after))
    a, base = model.snapshot(left)
    b, target = model.snapshot(right)
    header = dict(schema="pathquill.delta.v1", base=base, target=target, changes=len(edits))
    patch, _ = model.seal(header, edits)
    report = b"".join(map(model.line, changes))
    # Only the final row disagrees with the original, otherwise valid checksum.
    prefix, tail, _ = b.rsplit(b"\n", 2)
    damaged = prefix + b"\n" + model.line(dict(json.loads(tail), mode="0701"))
    # Correct checksum, invalid last row: unrestricted capture requires this parent.
    orphan = model.snapshot({**right, ("zulu", b"missing/leaf"): model.file(b"orphan")})[0]
    return a, b, damaged, orphan, report, patch


class ReportFile(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pathquill-report-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.out = self.home / "saved"
        self.out.mkdir()
        self.a, self.base_digest = model.snapshot(model.BEFORE)
        self.b, self.target_digest = model.snapshot(model.AFTER)
        (self.home / "a").write_bytes(self.a)
        (self.home / "b").write_bytes(self.b)

    def invoke(self, args, code=0, stdout=b"", limit=None, mask=0):
        def cap_file_size():
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))

        result = subprocess.run([model.CLI, *args], cwd=self.home, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=12, umask=mask,
                                preexec_fn=cap_file_size if limit is not None else None)
        self.assertEqual(result.returncode, code, (args, result.stderr[:400]))
        self.assertEqual(result.stdout, stdout, args)
        if code == 2:
            self.assertTrue(result.stderr, args)

    def save(self, name, args, expected, code=0, limit=None, mask=0):
        target = self.out / name
        initial = set(self.out.iterdir())
        self.assertNotIn(target, initial)
        self.invoke([*args, "--output", f"saved/{name}"], code=code, limit=limit, mask=mask)
        self.assertEqual(set(self.out.iterdir()), initial | {target})
        info = target.lstat()
        self.assertTrue(stat.S_ISREG(info.st_mode))
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
        self.assertEqual(info.st_size, len(expected))
        self.assertEqual(target.read_bytes(), expected)
        self.assertEqual((self.home / "a").read_bytes(), self.a)
        self.assertEqual((self.home / "b").read_bytes(), self.b)
        return target

    def footprint(self):
        result = {}
        for directory in (self.home, self.out):
            for path in directory.iterdir():
                info = path.lstat()
                data = path.read_bytes() if stat.S_ISREG(info.st_mode) else None
                if stat.S_ISLNK(info.st_mode):
                    data = os.readlink(path)
                result[path] = info.st_ino, info.st_mode, info.st_nlink, data
        return result

    def reject(self, args, limit=None):
        before = self.footprint()
        self.invoke(args, code=2, limit=limit)
        self.assertEqual(self.footprint(), before, "partial publication, modified input or staging residue")

    def test_exact_report_bytes_and_status_follow_findings_not_file_length(self):
        views = [
            ({}, False, False),
            ({}, False, True),
            (dict(moves=True), False, True),
            (dict(moves=True, ignore=True, hide=True, labels=("empty", "alpha"),
                  events=("moved", "modified", "replaced")), True, True),
            (dict(moves=True, events=("moved",), only=model.PAIR), False, True),
            (dict(labels=("zulu",), ignore=True), True, True),
            (dict(moves=True, events=("added", "removed"), only=model.PAIR), False, True),
            (dict(labels=("empty",)), False, False),
        ]
        for i, (options, summary, check) in enumerate(views):
            with self.subTest(options=options, summary=summary, check=check):
                groups, rows, totals = model.report(**options)
                args = ["diff", "a", "b", *(word for group in groups for word in group)]
                if summary:
                    args.append("--summary")
                if check:
                    args.append("--check")
                expected = totals if summary else rows
                code = int(check and bool(rows))
                self.invoke(args, code, expected)
                self.save(f"view {i}=Δ.ndjson", args, expected, code, mask=0o777 if i % 2 else 0)
        # An actual identity comparison still publishes a private, empty file.
        self.save("unchanged", ["diff", "--check", "a", "a"], b"", limit=0)

    def test_regular_and_identity_delta_preserve_wire_bytes(self):
        changed = model.delta(self.base_digest, self.target_digest)
        header = dict(schema="pathquill.delta.v1", base=self.base_digest,
                      target=self.base_digest, changes=0)
        unchanged, _ = model.seal(header, [])
        for end, expected, result in (("b", changed, self.b), ("a", unchanged, self.a)):
            with self.subTest(end=end):
                args = ["delta", "a", end]
                self.invoke(args, stdout=expected)
                target = self.save(f"delta-{end}", args, expected, mask=0o777)
                self.invoke(["replay", "a", target], stdout=result)

    def test_multiple_buffers_and_exact_write_limits(self):
        a, b, _, _, report, patch = large_pair()
        (self.home / "left").write_bytes(a)
        (self.home / "right").write_bytes(b)
        for cmd, expected in (("diff", report), ("delta", patch)):
            self.assertGreater(len(expected), 2 * 65536)
            args = [cmd, "left", "right"]
            if cmd == "diff":
                args.append("--check")
            for limit in (65536, len(expected) - 1):
                with self.subTest(command=cmd, limit=limit):
                    self.reject([*args, "--output=saved/refused"], limit=limit)
            with self.subTest(command=cmd, limit=len(expected)):
                self.save(f"complete-{cmd}", args, expected, code=int(cmd == "diff"),
                          limit=len(expected))

    def test_late_checksum_or_hierarchy_error_discards_staged_data(self):
        a, b, damaged, orphan, report, patch = large_pair()
        self.assertNotEqual(damaged, b)
        # All but the final row can be consumed before detecting either fault.
        for expected in (report, patch):
            self.assertGreater(len(expected.rsplit(b"\n", 3)[0]), 65536)
        (self.home / "left").write_bytes(a)
        for label, bad in (("checksum", damaged), ("structure", orphan)):
            (self.home / "right").write_bytes(bad)
            for command in (["diff", "--check"], ["diff", "--moves"], ["delta"]):
                with self.subTest(fault=label, command=command):
                    self.reject([*command, "left", "right", "--output", "saved/partial"])
            # A filtered view still validates the entire input.
            self.reject(["diff", "left", "right", "--label", "empty", "--summary",
                         "--output", "saved/partial"])

    def test_output_identity_symlink_and_no_clobber(self):
        (self.out / "keep").write_bytes(b"unrelated data")
        os.link(self.home / "a", self.out / "base-hardlink")
        os.link(self.home / "b", self.out / "target-hardlink")
        os.link(self.out / "keep", self.out / "keep-hardlink")
        (self.out / "pointer").symlink_to("keep")
        (self.out / "dangling").symlink_to("must-not-exist")
        (self.home / "alias").symlink_to("saved")
        (self.home / "input-link").symlink_to("b")
        for command in ("diff", "delta"):
            args = [command, "a", "b"]
            for name in ("a", "b", "saved/base-hardlink", "saved/target-hardlink",
                         "saved/keep", "saved/keep-hardlink", "saved/pointer", "saved/dangling",
                         "alias/new", "saved", "missing/new"):
                with self.subTest(command=command, target=name):
                    self.reject([*args, "--output", name])
            self.reject([command, "a", "input-link", "--output", "saved/never"])
            self.reject([*args, "--output", "saved/one", "--output=saved/two"])
            self.reject([*args, "--output="])


if __name__ == "__main__":
    unittest.main()
