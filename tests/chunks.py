"""Chunked capture through the CLI. Run python3 tests/chunks.py ./pathquill -v."""

import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

import events as model  # Python wire encoder and CLI argument handling.


BIND = ("--root", "zulu=z", "--root", "empty=e", "--root", "alpha=a")
INCLUDE = ("a/**", "**/*.keep", "a/**")
EXCLUDE = ("**/private", "**/*.tmp", "**/private")
POLICY = tuple(x for flag, values in (("--include", INCLUDE), ("--exclude", EXCLUDE))
               for pattern in values for x in (flag, pattern))
LIMITS = ("--limit-entries", "--limit-bytes", "--limit-file-bytes")
SIZES = (1, 2, 3, 7, 31, 1_000_000)


def fixture():
    """A full pathname sort interleaves a's children with its parent's entries."""
    rows = {}
    for root in ("zulu", "alpha"):
        for name in (b"a", b"a/private", b"a/b", b"unlisted", b"unlisted/\x81", b"private"):
            rows[root, name] = ("dir", 0o750, None)
        for i, name in enumerate((
            b"a!.keep", b"a-.keep", b"a.keep", b"a0.keep", b"a/leaf", b"a/b/x",
            b"a/b!", b"a/b0", b"a/b/.hidden", b"a/b/\xff", b"a/space name ",
            b"a/\x01\t\r\n\"\\", b"a/\x80.keep", b"a/\x7f.keep", b"a/\xc2\x80.keep",
            b"a/b/private.tmp", b"a/private/no.keep", b"private/big.keep",
            b"unlisted/\x81/raw-\xfe.keep", b"unlisted/skip", b"--option.keep",
            "é.keep".encode(), "e\u0301.keep".encode(), b"unlisted/a.keep",
        )):
            data = root.encode() + b"\0" + bytes([i]) + name
            if name == b"private/big.keep":
                data = b"x" * 180000
            rows[root, name] = model.file(data, 0o640 if i % 2 else 0o751)
        for i in reversed(range(38)):
            size = 131073 if i == 3 and root == "zulu" else i
            rows[root, f"a/worker-{i:02}".encode()] = model.file(bytes([i]) * size)
        rows[root, b"a/alias"] = rows[root, b"a/worker-03"]
        rows[root, b"a/fifo"] = ("fifo", 0o620, None)
        for name, target in ((b"a/self", b"."), (b"a/relative", b"../private"),
                             (b"broken.keep", b"missing/\xff"),
                             (b"a/quoted", b"b/\"escaped\\\t\n")):
            rows[root, name] = ("symlink", 0o777, target)
    return rows


def sparse(rows):
    return {key: value for key, value in rows.items()
            for path in (key[1],)
            if (path == b"a" or path.startswith(b"a/") or path.endswith(b".keep"))
            and b"private" not in path.split(b"/") and not path.endswith(b".tmp")}


def encode(rows, include=(), exclude=()):
    header = dict(schema="pathquill.snapshot.v1", roots=model.ROOTS,
                  include=sorted(set(include)), exclude=sorted(set(exclude)), entries=len(rows))
    records = [dict(**model.location(k), **model.fields(rows[k])) for k in sorted(rows)]
    return model.seal(header, records)[0]


def counts(rows):
    sizes = [len(data) for kind, _, data in rows.values() if kind == "file"]
    return len(rows), sum(sizes), max(sizes, default=0)


def install(home, rows):
    for label in model.ROOTS:
        (home / label[0]).mkdir()
    for (root, name), (kind, mode, data) in rows.items():
        path = home / root[0] / os.fsdecode(name)
        if kind == "symlink":
            os.symlink(data, os.fsencode(path))
            continue
        if kind == "dir":
            path.mkdir()
        elif kind == "fifo":
            os.mkfifo(path)
        elif name == b"a/alias":
            os.link(path.with_name("worker-03"), path)
        else:
            path.write_bytes(data)
        path.chmod(mode)


class Chunks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-chunks-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.out = self.home / "saved"
        self.out.mkdir()
        self.rows = fixture()
        install(self.home, self.rows)

    def cli(self, *args, status=0, mask=0):
        result = subprocess.run([model.CLI, *args], cwd=self.home, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=15, umask=mask)
        self.assertEqual(result.returncode, status, (args, result.stderr[:600]))
        return result

    def metrics(self, data, rows):
        self.assertEqual(data.count(b"\n"), 1)
        stats = json.loads(data)
        self.assertGreaterEqual(stats.pop("elapsed_us"), 0)
        files = sum(kind == "file" for kind, _, _ in rows.values())
        expected = dict(schema="pathquill.scan.v1", roots=len(model.ROOTS), scan=1,
                        entries=len(rows), files=files, hashed_files=files,
                        bytes_hashed=counts(rows)[1], cache_hits=0, retries=0)
        self.assertEqual({k: stats[k] for k in expected}, expected)
        return stats

    def save(self, name, n, jobs, expected, *flags):
        target = self.out / name
        before = set(self.out.iterdir())
        self.assertNotIn(target, before)
        result = self.cli("snapshot", *BIND, *flags, "--jobs", str(jobs), "--stats",
                          f"--chunk-entries={n}", "--output", target, mask=0o777 if n % 2 else 0)
        self.assertEqual(result.stdout, b"")
        self.assertEqual(set(self.out.iterdir()), before | {target})
        meta = target.lstat()
        self.assertTrue(stat.S_ISREG(meta.st_mode))
        self.assertEqual(stat.S_IMODE(meta.st_mode), 0o600)
        self.assertEqual(target.read_bytes(), expected)
        return result.stderr

    def reject(self, *args, startup=True):
        # Check the fixture's own paths, never following links or opening FIFOs.
        def footprint():
            found = {}
            for base, dirs, files in os.walk(self.home, followlinks=False):
                for name in dirs + files:
                    path = Path(base) / name
                    meta = path.lstat()
                    data = path.read_bytes() if stat.S_ISREG(meta.st_mode) else None
                    if stat.S_ISLNK(meta.st_mode):
                        data = os.readlink(path)
                    found[path] = meta.st_ino, meta.st_mode, meta.st_nlink, data
            return found

        before = footprint()
        result = self.cli(*args, status=2)
        self.assertEqual(result.stdout, b"")
        self.assertTrue(result.stderr)
        if startup:
            self.assertNotIn(b"pathquill.scan.v1", result.stderr)
            self.assertNotIn(b"pathquill: ready", result.stderr)
        self.assertEqual(footprint(), before, "input modified or staging files left behind")

    def test_wire_order_and_all_counters_match_serial_capture(self):
        for prefix, policy, rows, expected in (
            ("full", (), self.rows, encode(self.rows)),
            ("sparse", POLICY, sparse(self.rows), encode(sparse(self.rows), INCLUDE, EXCLUDE)),
        ):
            reference = self.cli("snapshot", *BIND, *policy, "--stats")
            self.assertEqual(reference.stdout, expected)
            metrics = self.metrics(reference.stderr, rows)
            for n, jobs in zip(SIZES, (1, 4, 2, 32, 3, 4)):
                with self.subTest(policy=prefix, chunk=n, jobs=jobs):
                    name = f"{prefix} Δ-{n}"
                    result = self.save(name, n, jobs, expected, *policy)
                    self.assertEqual(self.metrics(result, rows), metrics)

    def test_empty_partial_exact_and_spill_boundaries(self):
        # Grow a single selected run in a root that began empty. The other
        # roots have files, but this policy can't match any of them.
        selected = {}
        boundaries = sorted((n + offset, n) for n in SIZES[:-1] for offset in (-1, 0, 1))
        for size, n in boundaries:
            while len(selected) < size:
                name = f"cut-{100 - len(selected):03}".encode()
                path = self.home / "e" / name.decode()
                path.touch()
                path.chmod(0o600)
                selected["empty", name] = model.file(b"", 0o600)
            self.assertEqual(len(selected), size)
            expected = encode(selected, ("cut-*",))
            data = self.save(f"boundary-{n}-{size}", n, 3, expected, "--include", "cut-*",
                             "--limit-file-bytes", "0", "--limit-bytes", "0",
                             "--limit-entries", str(size))
            self.metrics(data, selected)

    def test_limits_apply_across_runs_labels_and_hardlinks(self):
        rows = sparse(self.rows)
        expected = encode(rows, INCLUDE, EXCLUDE)
        profile = dict(schema="pathquill.filters.v1", include=INCLUDE, exclude=EXCLUDE)
        (self.home / "policy").write_bytes(model.line(profile))
        exact = [f"{flag}={value}" for flag, value in zip(LIMITS, counts(rows))]
        data = self.save("bounded", 2, 4, expected, "--filters-from", "policy", *exact)
        self.metrics(data, rows)
        silent = self.cli("snapshot", "--output", "saved/silent", "--chunk-entries", "7",
                          "--filters-from", "saved/bounded", *BIND)
        self.assertEqual((silent.stdout, silent.stderr), (b"", b""))
        self.assertEqual((self.out / "silent").read_bytes(), expected)
        for i, (flag, value) in enumerate(zip(LIMITS, counts(rows))):
            with self.subTest(flag=flag):
                args = exact.copy()
                args[i] = f"{flag}={value - 1}"
                self.reject("snapshot", *BIND, "--filters-from", "saved/bounded", *args,
                            "--jobs", "4", "--chunk-entries", "2", "--stats", "--output", "saved/no")

    def test_chunked_baseline_remains_usable_for_normal_check_and_watch(self):
        selected = sparse(self.rows)
        original = encode(selected, INCLUDE, EXCLUDE)
        self.save("baseline", 1, 4, original, *POLICY)
        before = "saved/baseline"
        self.assertTrue(json.loads(self.cli("verify", before).stdout)["valid"])
        self.assertEqual(self.cli("check", before, *BIND).stdout, b"")
        self.assertEqual(self.cli("watch", "--from", before, *BIND, "--scans", "1",
                                  "--debounce-ms", "0", "--check").stdout, b"")
        key = ("zulu", b"unlisted/\x81/raw-\xfe.keep")
        new = model.file(b"changed outside the listed ancestors", selected[key][1])
        (self.home / "z" / os.fsdecode(key[1])).write_bytes(new[2])
        (self.home / "a/private/big.keep").write_bytes(b"still excluded")
        after = encode({**selected, key: new}, INCLUDE, EXCLUDE)
        poll = ("--from", before, "--scans", "1", "--debounce-ms", "0", "--check")
        for command, flags in (("check", (before,)), ("watch", poll)):
            row = dict(schema="pathquill.change.v1")
            if command == "watch":
                row.update(scan=1)
            row.update(**model.location(key), event="modified",
                       before=model.fields(selected[key]), after=model.fields(new))
            target = self.out / command
            result = self.cli(command, *flags, *BIND, "--jobs", "2", "--checkpoint", target,
                              status=1)
            self.assertEqual(result.stdout, model.line(row))
            self.assertEqual(target.read_bytes(), after)
            self.assertEqual((self.home / before).read_bytes(), original)

    def test_refuse_unsafe_destinations_and_root_aliases(self):
        (self.out / "keep").write_bytes(b"retain this")
        (self.out / "link").symlink_to("keep")
        (self.out / "dangling").symlink_to("no")
        (self.home / "out-alias").symlink_to("saved")
        (self.home / "in-alias").symlink_to("z")
        os.link(self.home / "a/a/leaf", self.out / "input-alias")
        args = ("snapshot", *BIND, *POLICY, "--chunk-entries", "1", "--jobs", "2")
        for name in ("saved/keep", "saved/input-alias", "saved/link", "saved/dangling",
                     "out-alias/new", "a/new", "z/a/new", "z/private/new", "e/new",
                     "missing/new", "saved"):
            with self.subTest(name=name):
                self.reject(*args, "--output", name, startup=False)
        self.reject(*args, "--root", "zz=in-alias", "--output", "saved/no", "--stats")

    def test_option_range_and_command_scope(self):
        args = ("snapshot", *BIND, "--stats", "--output", "saved/no")
        for bad in ("0", "1000001", "-1", "+3", "1.5", "", " 1", "1 ", "2x", str(2**64)):
            with self.subTest(value=bad):
                self.reject(*args, f"--chunk-entries={bad}")
        self.reject(*args, "--chunk-entries")
        self.reject(*args, "--chunk-entries", "2", "--chunk-entries=3")
        self.reject("snapshot", *BIND, "--chunk-entries", "3", "--stats")
        (self.home / "base").write_bytes(encode(self.rows))
        for cmd in (("watch", *BIND, "--scans", "1", "--stats", "--checkpoint", "saved/no"),
                    ("check", "base", *BIND, "--stats"),
                    ("diff", "base", "base", "--output", "saved/no"),
                    ("delta", "base", "base", "--output", "saved/no"),
                    ("verify", "base")):
            with self.subTest(command=cmd[0]):
                self.reject(*cmd, "--chunk-entries", "2")


if __name__ == "__main__":
    unittest.main()
