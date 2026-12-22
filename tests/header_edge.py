"""Exercise the exact manifest header limit with a 9 -> 10 -> 9 entry chain."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path("./pathquill").resolve()
LIMIT = 16 * 1024 * 1024  # Sealed header bytes, excluding its final LF.
CONTENT = b"sample"
FIELDS = dict(kind="file", mode="0644", size=len(CONTENT),
              sha256=hashlib.sha256(CONTENT).hexdigest())


def line(record):
    return json.dumps(record, separators=(",", ":")).encode("ascii") + b"\n"


def header_parts(count, digest=None):
    # A single nonmatching exclusion pads the policy without millions of globs.
    h = dict(schema="pathquill.snapshot.v1", roots=["app"], include=[],
             exclude=["#"], entries=count)
    if digest is not None:
        h["sha256"] = digest
    return line(h).split(b"#")


def header(count, digest=None):
    left, right = header_parts(9, "0" * 64)
    padding = LIMIT + 1 - len(left) - len(right)
    left, right = header_parts(count, digest)
    yield left
    block = b"z" * 65536
    while padding:
        piece = block[:padding]
        yield piece
        padding -= len(piece)
    yield right


def inventory(count, path=None):
    body = b"".join(line(dict(root="app", path=f"f{i}", **FIELDS)) for i in range(count))
    sha = hashlib.sha256()
    for chunk in header(count):
        sha.update(chunk)
    sha.update(body)
    digest = sha.hexdigest()
    if path is not None:
        with path.open("xb") as out:
            out.writelines(header(count, digest))
            out.write(body)
    return digest


def delta(before, after, edit):
    h = dict(schema="pathquill.delta.v1", base=before, target=after, changes=1)
    body = line(dict(root="app", path="f9", **edit))
    return line(dict(h, sha256=hashlib.sha256(line(h) + body).hexdigest())) + body


def fixtures(home):
    tree = home / "tree"
    tree.mkdir()
    for i in range(10):
        item = tree / f"f{i}"
        item.write_bytes(CONTENT)
        item.chmod(0o644)
    base = inventory(9, home / "base")
    middle = inventory(10)
    (home / "add").write_bytes(delta(base, middle, dict(op="put", **FIELDS)))
    (home / "drop").write_bytes(delta(middle, base, dict(op="drop")))
    return base, middle


class HeaderEdge(unittest.TestCase):
    def test_header_size_at_each_observation(self):
        with tempfile.TemporaryDirectory(prefix="pq-header-") as tmp:
            home = Path(tmp)
            base, middle = fixtures(home)
            self.assertEqual(sum(map(len, header(9, base))) - 1, LIMIT)
            self.assertEqual(sum(map(len, header(10, middle))) - 1, LIMIT + 1)
            initial = set(home.iterdir())

            def run(*args):
                return subprocess.run([CLI, *args], cwd=home, stdin=subprocess.DEVNULL,
                                      capture_output=True, timeout=30)

            good = run("verify", "base")
            self.assertEqual(good.returncode, 0, good.stderr[:512])
            self.assertEqual(json.loads(good.stdout), dict(schema="pathquill.verify.v1",
                                                           valid=True, entries=9))

            # A check can flush its change report before the save fails.
            chain = ("base", "add", "drop")
            for args in [
                ("check", "base", "--root", "app=tree", "--delta-output", "live.delta"),
                ("replay", *chain),
                ("replay", *chain, "--output", "rebuilt"),
                ("verify", *chain),
                ("verify", *chain, "--stream-steps"),
                ("replay", *chain, "--stream-steps", "--output", "streamed"),
                ("history", "base", "--step", "add", "--step", "drop", "--summary"),
                ("history", "base", "--step", "add", "--step", "drop", "--stream-steps", "--summary"),
                ("history", "base", "--step", "add", "--step", "drop", "--stream-steps",
                 "--output", "history.ndjson"),
                ("squash", *chain),
                ("squash", *chain, "--output", "net.delta"),
                ("squash", *chain, "--stream-steps", "--output", "stream.delta"),
            ]:
                with self.subTest(command=args):
                    result = run(*args)
                    self.assertEqual(result.returncode, 2, result.stderr[:512])
                    self.assertTrue(result.stderr)
                    if args[0] != "check":
                        self.assertEqual(len(result.stdout), 0)
                    self.assertEqual(set(home.iterdir()), initial)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        CLI = Path(sys.argv.pop(1)).resolve(strict=True)
    unittest.main()
