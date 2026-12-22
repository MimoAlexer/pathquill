"""Recording seals as live preconditions, alias safety and error boundaries."""

import os
import resource
import subprocess
import unittest

import live_recording as prior
from seal import seal_bytes


model, m = prior.model, prior.m


class SealEdges(unittest.TestCase):
    invoke = prior.LiveRecording.invoke
    save = prior.LiveRecording.save
    refuse = prior.LiveRecording.refuse
    source = prior.LiveRecording.source
    poll = prior.LiveRecording.poll
    private = prior.LiveRecording.private

    def setUp(self):
        prior.LiveRecording.setUp(self)
        self.src = self.source("archive")
        self.data = seal_bytes(self.src)
        self.proof = self.home / "release.seal"
        self.proof.write_bytes(self.data)
        self.inputs[self.proof] = self.data
        self.guard = ("--expect-seal", self.proof)
        self.origin = ("--recording", self.src)

    def test_verified_live_check_and_watch_keep_wire_bytes(self):
        args = (*self.guard, *self.origin)
        flags, rows, code = prior.view(moves=True, ignore=True, hide=True)
        self.invoke("check", *args, *m.BIND, *flags, code=code, stdout=rows)
        self.save(args, "--delta-output", 1, args=("--stream-steps", *flags), rows=rows, code=code)
        flags, rows, code = prior.view(watch=True, summary=True, ignore=True)
        checkpoint = self.out / "result"
        self.poll(self.src, *self.guard, "--check", *flags, "--checkpoint", checkpoint,
                  rows=rows, code=code)
        self.private(checkpoint, model.snapshot(m.AFTER)[0])

    def test_sealed_prefix_can_resume_independently(self):
        proof = self.home / "base.seal"
        proof.write_bytes(seal_bytes(self.src, cutoff=0))
        args = ("--through-scan", "5", "--expect-seal", proof)
        self.save((*self.origin, *args), "--checkpoint", 2, before=m.AFTER,
                  args=("--stream-steps",))
        self.poll(self.src, *args, "--check")
        self.refuse("check", *self.origin, *m.BIND, "--expect-seal", proof)

    def test_mismatch_and_unchecked_body_never_start_live_work(self):
        broken = self.source("partial", damage=True)
        self.assertEqual(seal_bytes(broken), self.data)  # Only the final LF is missing.
        branch = self.out / "continuation"
        branch.mkdir()
        for origin in ((*self.origin, "--through-scan=31"), ("--recording", broken)):
            args = (*origin, *self.guard, *m.BIND)
            self.refuse("check", *args, "--checkpoint", "saved/no")
            self.refuse("check", *args, "--delta-output", "saved/no", "--chunk-entries=1",
                        "--stream-steps")
            self.refuse("watch", *args, "--record-steps", branch, "--scans=1")
            self.assertEqual(list(branch.iterdir()), [])

    def test_read_only_reference_requires_a_regular_unaliased_file(self):
        os.mkfifo(self.home / "pipe")
        (self.home / "symlink").symlink_to("release.seal")
        (self.home / "via").symlink_to(".")
        for name in ("pipe", "symlink", "via/release.seal", "missing", "saved"):
            self.invoke("verify", *self.origin, "--expect-seal", name, code=2)
        alias = self.home / "alias"
        os.link(self.proof, alias)
        for stream in ("stdout", "stderr"):
            with alias.open("ab") as sink:
                streams = dict(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                streams[stream] = sink
                args = () if stream == "stdout" else ("--invalid",)
                p = subprocess.run([m.CLI, "verify", *self.origin, *self.guard, *args],
                                   stdin=subprocess.DEVNULL, cwd=self.home, timeout=15, **streams)
            self.assertEqual(p.returncode, 2)
            self.assertEqual(alias.read_bytes(), self.data)

    def test_expected_seal_requires_recording_and_cannot_be_overwritten(self):
        for args in (("seal",), ("seal", "old"), ("seal", *self.origin, *self.guard),
                     ("seal", *self.origin, "--output", self.proof),
                     ("seal", *self.origin, "--output", self.src / "extra"),
                     ("verify", "old", *self.guard), ("history", "old", "latest", *self.guard),
                     ("verify", *self.origin, *self.guard, *self.guard),
                     ("replay", *self.origin, *self.guard, "--output", self.proof)):
            self.invoke(*args, code=2)
        self.refuse("watch", "--from", "old", *m.BIND, *self.guard, "--scans=1")
        self.refuse("check", "old", *m.BIND, *self.guard, "--checkpoint", "saved/no")

    def test_output_one_byte_short(self):
        target = self.out / "new"
        for limit, code in ((len(self.data) - 1, 2), (len(self.data), 0)):
            def cap():
                resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
            p = subprocess.run([m.CLI, "seal", *self.origin, "--stream-steps", "--output", target],
                               stdin=subprocess.DEVNULL, capture_output=True, preexec_fn=cap,
                               cwd=self.home, timeout=15)
            self.assertEqual((p.returncode, p.stdout), (code, b""), p.stderr)
            if code:
                self.assertEqual(list(self.out.iterdir()), [])
            else:
                self.private(target, self.data)


if __name__ == "__main__":
    unittest.main()
