"""Exercise long sparse histories and late failures without live roots."""

import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import unittest


CLI, REWIND = (Path(arg).resolve(strict=True) for arg in sys.argv[1:3])
del sys.argv[1:3]
from header_edge import FIELDS, line
from chain import seal


class HistoryPasses(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="pq-history-passes-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        header = dict(schema="pathquill.snapshot.v1", roots=["app"], include=[], exclude=[], entries=0)
        loc = dict(root="app", path="item")
        base, original = seal(header, [])
        _, changed = seal(dict(header, entries=1), [line(dict(**loc, **FIELDS))])
        (self.home / "base").write_bytes(base)
        for name, start, end, edits in (
            ("add", original, changed, [dict(**loc, op="put", **FIELDS)]),
            ("idle", changed, changed, []),
            ("drop", changed, original, [dict(**loc, op="drop")]),
        ):
            preamble = dict(schema="pathquill.delta.v1", base=start, target=end, changes=len(edits))
            (self.home / name).write_bytes(seal(preamble, map(line, edits))[0])

    def run_history(self, count, error=None, summary=False):
        def limits():
            resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))

        command = [CLI if error is None else REWIND, "history", "base", "--step", "add"]
        command.extend(["--step=idle"] * count)
        command.extend(["--step", "drop", "--check"])
        if summary:
            command.append("--summary")
        result = subprocess.run(command, cwd=self.home, capture_output=True, timeout=15,
                                stdin=subprocess.DEVNULL, preexec_fn=limits,
                                env=dict(os.environ, PATHQUILL_TEST_REWIND=str(error or 0)))
        self.assertEqual(result.returncode, 1 if error is None else 2, result.stderr)
        if error is not None:
            self.assertEqual(result.stdout, b"")
            self.assertTrue(result.stderr)
            return None
        return json.loads(result.stdout)

    def test_repeated_unchanged_steps_preserve_ordinals_and_release_descriptors(self):
        row = self.run_history(128)
        self.assertEqual((row["first_step"], row["last_step"], row["net"]), (1, 130, "transient"))
        summary = self.run_history(128, summary=True)
        self.assertEqual((summary["snapshots"], summary["changes"], summary["net_changes"]),
                         (131, 2, 0))

    def test_rewind_errors_including_last_validation_never_release_partial_history(self):
        # One rewind per later comparison and the final target check.
        for error in range(1, 6):
            for summary in (False, True):
                with self.subTest(ordinal=error, summary=summary):
                    self.run_history(3, error=error, summary=summary)


if __name__ == "__main__":
    unittest.main()
