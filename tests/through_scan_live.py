"""Live checks and independent watch branches from a saved recording prefix."""

import unittest

import live_recording as prior


model, m = prior.model, prior.m
# A rollback follows two duplicate observations at the preview state.
ROUTE = (m.AFTER, m.BEFORE, m.BEFORE, m.AFTER)


class ThroughScanLive(unittest.TestCase):
    setUp = prior.LiveRecording.setUp
    invoke = prior.LiveRecording.invoke
    save = prior.LiveRecording.save
    refuse = prior.LiveRecording.refuse
    source = prior.LiveRecording.source
    poll = prior.LiveRecording.poll
    private = prior.LiveRecording.private

    def test_gap_identity_and_rollback_with_checkpoint_or_delta(self):
        src = self.source("release", states=ROUTE)
        for n in (0, 6, 7, 8, 30, 31, 1208, 1209, 2**64 - 1):
            with self.subTest(scan=n):
                origin = ("--through-scan", str(n), "--recording", src)
                different = 7 <= n < 1209
                before = m.BEFORE if different else m.AFTER
                flags, rows, _ = prior.view(moves=True, ignore=True, hide=True)
                if not different:
                    rows = b""
                self.invoke("check", *origin, *m.BIND, *flags, code=int(different), stdout=rows)
                for dest in model.DESTS:
                    self.save(origin, dest, 2, before=before, args=("--stream-steps", *flags),
                              rows=rows, code=int(different))

    def test_watch_prefix_receives_hidden_changes_and_restarts_scan_numbers(self):
        src = self.source("original", states=ROUTE)
        continuation = self.out / "branch"
        continuation.mkdir()
        self.poll(src, "--through-scan=100", "--label", "empty", "--check",
                  "--record-steps", continuation)
        step = continuation / "step-00000000000000000001.delta"
        self.assertEqual(set(continuation.iterdir()), {continuation / "base.pq", step})
        self.private(continuation / "base.pq", model.snapshot(m.BEFORE)[0])
        self.private(step, model.delta(m.BEFORE, m.AFTER))
        self.poll(continuation, "--check", "--through-scan=1")
        flags, rows, code = prior.view(watch=True, hide=True, ignore=True)
        self.poll(continuation, "--check", "--through-scan=0", *flags, rows=rows, code=code)

    def test_invalid_suffix_does_not_contaminate_earlier_baseline(self):
        src = self.source("torn", states=ROUTE, damage=True)
        target = self.out / "resume.delta"
        flags, rows, code = prior.view(watch=True, events=("added", "removed"))
        self.poll(src, "--through-scan=31", "--check", *flags, "--delta-output", target,
                  rows=rows, code=code)
        self.private(target, model.delta(m.BEFORE, m.AFTER))
        self.save(("--recording", src, "--through-scan=0"), "--checkpoint", 1,
                  before=m.AFTER, args=("--stream-steps",))
        for suffix in ((), ("--through-scan=1209",)):
            self.refuse("check", "--recording", src, *m.BIND, *suffix)
            self.refuse("watch", "--recording", src, *m.BIND, *suffix, "--scans=1")

    def test_cutoff_requires_a_recording_and_preserves_directory_guard(self):
        src = self.source("guard", states=ROUTE)
        for n in ("0", "1", str(2**64 - 1)):
            option = f"--through-scan={n}"
            self.refuse("check", "old", *m.BIND, option)
            self.refuse("watch", "--from", "old", *m.BIND, option, "--scans", "1")
        origin = ("--recording", src, *m.BIND, "--through-scan=0")
        self.refuse("check", *origin, "--delta-output", src / "unexpected.delta")
        self.refuse("watch", *origin, "--checkpoint", src / "unexpected", "--scans", "1")


if __name__ == "__main__":
    unittest.main()
