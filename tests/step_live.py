"""Live checks against replayed endpoints. Run python3 step_live.py ./pathquill -v."""

import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

import chain as wire  # Sibling canonical fixture encoders and CLI argument.


FIRST, SECOND = "90-first", "01 second"
STEPS = (FIRST, SECOND)
BIND = tuple(word for label in reversed(wire.ROOTS) for word in ("--root", f"{label}=live/{label}"))
VISIBLE = ("alpha", b"tree/visible")
CARRIED = ("alpha", b"tree/settled")
MODE = ("alpha", b"tree/mode")
NEW = ("alpha", b"tree/new")
DROP = ("alpha", b"tree/drop")
RAW = ("alpha", b"sparse/\xff.leaf")
OTHER = ("zulu", b"other/hidden.leaf")
TEMP = ("zulu", b"temporary.leaf")
SELECT = ("--label", "alpha", "--only", "tree/**", "--event", "added",
          "--event", "modified", "--ignore-mode")

# VISIBLE and NEW already match BASE on disk. They must still be reported
# relative to the final step, while CARRIED is already at that newer value.
PAYLOADS = {VISIBLE: b"live", CARRIED: b"carried", MODE: b"same", NEW: b"returned",
            RAW: b"now a file", OTHER: b"unreported live change"}
TOP = ("alpha", b"tree")
BASE = {TOP: wire.DIR, VISIBLE: wire.file(b"live"), CARRIED: wire.file(b"earlier"),
        MODE: wire.file(b"same"), NEW: wire.file(b"returned"), OTHER: wire.file(b"initial")}
MIDDLE = wire.update(BASE, NEW, puts={VISIBLE: wire.file(b"middle"), TEMP: wire.file(b"temporary"),
                    RAW: wire.file(b"middle raw"), CARRIED: wire.file(b"carried")})
LAST = wire.update(MIDDLE, TEMP, puts={VISIBLE: wire.file(b"step two"), DROP: wire.file(b"removed"),
                   RAW: wire.link(b"missing-\xfe"), OTHER: wire.file(b"last hidden"),
                   MODE: dict(wire.file(b"same"), mode="0600")})
LIVE = {key: wire.file(data) for key, data in PAYLOADS.items()}
LIVE[TOP] = wire.DIR
LIVE[MODE] = dict(LIVE[MODE], mode="0750")
ALL_CHANGES = {VISIBLE: "modified", MODE: "modified", NEW: "added", DROP: "removed",
               RAW: "replaced", OTHER: "modified"}
VIEW = {VISIBLE: "modified", NEW: "added"}


def report(command, old, changes):
    result = []
    for key, event in sorted(changes.items()):
        row = dict(schema="pathquill.change.v1")
        if command == "watch":
            row["scan"] = 1
        row.update(wire.location(key), event=event, before=old.get(key), after=LIVE.get(key))
        result.append(wire.line(row))
    return b"".join(result)


def arguments(command, steps, base="base", stats=True):
    args = [wire.CLI, command]
    if command == "watch":
        args += ["--scans", "1", "--debounce-ms", "0", "--check", "--from"]
    args.append(base)
    for i, name in enumerate(steps):
        args += ["--step", name] if i % 2 == 0 else [f"--step={name}"]
    if stats:
        args.append("--stats")
    return args


class LiveSteps(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pathquill-step-live-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.out = self.base / "out"
        self.out.mkdir()
        self.inputs = {
            "base": wire.snapshot(BASE)[0],
            FIRST: wire.patch(BASE, MIDDLE),
            SECOND: wire.patch(MIDDLE, LAST),
            "identity": wire.patch(LAST, LAST),
        }
        for name, data in self.inputs.items():
            (self.base / name).write_bytes(data)
        for label in wire.ROOTS:
            folder = self.base / "live" / label
            (folder / "private").mkdir(parents=True)
            (folder / "private/invisible.leaf").write_bytes(b"excluded")
            (folder / "unrecorded.dat").write_bytes(b"outside the saved includes")
        for (label, path), data in PAYLOADS.items():
            target = self.base / "live" / label / os.fsdecode(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            target.chmod(int(LIVE[label, path]["mode"], 8))
        (self.base / "live/alpha/tree").chmod(0o750)

    def compare(self, command, steps, endpoint, changes, flags, output, tag):
        target = self.out / f"{command} {tag}"
        args = arguments(command, steps) + [*BIND, *flags, output, target]
        p = subprocess.run(args, cwd=self.base, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=10, umask=0)
        self.assertEqual(p.returncode, int(bool(changes)), (args, p.stderr, p.stdout[:200]))
        self.assertEqual(p.stdout, report(command, endpoint, changes))
        metric = json.loads(p.stderr)
        self.assertEqual((metric["schema"], metric["scan"], metric["roots"], metric["entries"]),
                         ("pathquill.scan.v1", 1, len(wire.ROOTS), len(LIVE)))
        mode = target.lstat().st_mode
        self.assertTrue(stat.S_ISREG(mode))
        self.assertEqual(stat.S_IMODE(mode), 0o600)
        expected = wire.snapshot(LIVE)[0] if output == "--checkpoint" else wire.patch(endpoint, LIVE)
        self.assertEqual(target.read_bytes(), expected)
        for name, data in self.inputs.items():
            self.assertEqual((self.base / name).read_bytes(), data)
        return target

    def test_ordered_chain_and_filtered_delta_can_extend_the_chain(self):
        for command in ("check", "watch"):
            with self.subTest(command=command):
                patch = self.compare(command, STEPS, LAST, VIEW, SELECT, "--delta-output", "advance")
                # The just-saved step includes dropped, raw-byte, mode-only and
                # other-root changes. Reusing it must yield an empty report and delta.
                self.compare(command, (*STEPS, str(patch)), LIVE, {}, (), "--delta-output", "identity")

    def test_one_step_and_repeated_identity_steps(self):
        for command in ("check", "watch"):
            with self.subTest(command=command):
                self.compare(command, (FIRST,), MIDDLE, VIEW, SELECT, "--delta-output", "middle")
                self.compare(command, (*STEPS, "identity", "identity"), LAST, ALL_CHANGES,
                             (), "--checkpoint", "all")

    def test_already_caught_up_view_still_saves_the_entire_observation(self):
        for command in ("check", "watch"):
            for output in ("--checkpoint", "--delta-output"):
                with self.subTest(command=command, output=output):
                    self.compare(command, STEPS, LAST, {}, ("--only", "tree/settled"), output, output)

    def reject(self, args):
        p = subprocess.run(args, cwd=self.base, stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=10)
        self.assertEqual((p.returncode, p.stdout), (2, b""), p)
        self.assertTrue(p.stderr)
        self.assertNotIn(b"pathquill.scan.v1", p.stderr)
        self.assertNotIn(b"pathquill: ready", p.stderr.splitlines())
        self.assertEqual(list(self.out.iterdir()), [])
        for name, data in self.inputs.items():
            self.assertEqual((self.base / name).read_bytes(), data)

    def test_every_step_validates_before_the_first_live_observation(self):
        # The intermediate state has a matching digest but tree/ is no longer
        # a directory. A later patch repairs it; a final-only check would pass.
        broken = wire.update(LAST, puts={TOP: wire.file(b"cannot have children")})
        (self.base / "break").write_bytes(wire.patch(LAST, broken))
        (self.base / "repair").write_bytes(wire.patch(broken, LAST))
        (self.base / "lie").write_bytes(wire.patch(MIDDLE, LAST, target="0" * 64))
        (self.base / "bad").write_bytes(self.inputs[SECOND].replace(b'"0600"', b'"0601"'))
        self.assertNotEqual((self.base / "bad").read_bytes(), self.inputs[SECOND])
        (self.base / "alias").symlink_to(SECOND)
        chains = ((SECOND, FIRST), (FIRST, FIRST), (FIRST, "bad"), (FIRST, "lie"),
                  (*STEPS, "break", "repair"), (FIRST, "missing"), (FIRST, "alias"))
        for command in ("check", "watch"):
            for steps in chains:
                with self.subTest(command=command, steps=steps):
                    args = arguments(command, steps) + [*BIND, "--label", "empty",
                                                       "--delta-output", "out/unsafe"]
                    self.reject(args)
        # Check ordinary readiness separately from NDJSON scan metrics.
        self.reject(arguments("watch", (FIRST, "bad"), stats=False)
                    + [*BIND, "--checkpoint", "out/unsafe"])

    def test_failure_diagnostic_cannot_append_to_a_later_step(self):
        alias = self.base / "diagnostics"
        os.link(self.base / SECOND, alias)
        for command in ("check", "watch"):
            args = arguments(command, ("missing", SECOND)) + [*BIND, "--delta-output", "out/unsafe"]
            with self.subTest(command=command), alias.open("ab") as sink:
                p = subprocess.run(args, cwd=self.base, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=sink, timeout=10)
                self.assertEqual((p.returncode, p.stdout), (2, b""))
                self.assertEqual(alias.read_bytes(), self.inputs[SECOND])
                self.assertEqual(list(self.out.iterdir()), [])

    def test_step_requires_baseline_and_all_saved_root_bindings(self):
        self.reject([wire.CLI, "watch", *BIND, "--step", FIRST, "--scans", "1", "--stats"])
        self.reject([wire.CLI, "check", *BIND, "--step", FIRST, "--stats"])
        for command in ("check", "watch"):
            self.reject(arguments(command, STEPS) + ["--root", "alpha=live/alpha",
                        "--label", "alpha", "--checkpoint", "out/unsafe"])
            self.reject(arguments(command, ()) + [*BIND, "--step="])


if __name__ == "__main__":
    unittest.main()
