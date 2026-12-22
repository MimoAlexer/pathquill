"""Recording seals and offline consumers. Run python3 -B tests/seal.py ./pathquill -v."""

import hashlib
import json
import stat
import unittest

import through_scan as p


def seal_bytes(folder, cutoff=p.MAX):
    """Construct the exact transcript directly from the saved fixture bytes."""
    parts = [b"pathquill.recording-seal.v1\n"]
    scans = []
    for path in sorted(folder.iterdir()):
        if path.name != "base.pq":
            number = int(path.name[5:25])
            if number > cutoff:
                continue
            scans.append(number)
        with path.open("rb") as source:
            header = source.readline()
        assert header.endswith(b"\n")
        parts.extend((path.name.encode("ascii"), b"\n", header))
    record = dict(schema="pathquill.recording-seal.v1", deltas=len(scans),
                  last_scan=scans[-1] if scans else None, sha256=hashlib.sha256(b"".join(parts)).hexdigest())
    return json.dumps(record, separators=(",", ":")).encode("ascii") + b"\n"


class Seal(unittest.TestCase):
    setUp = p.ThroughScan.setUp
    invoke = p.ThroughScan.invoke
    save = p.ThroughScan.save
    recording = p.ThroughScan.recording

    def compare(self, root, states, scans, cutoff=None):
        number = p.MAX if cutoff is None else cutoff
        policy = () if cutoff is None else ("--through-scan", str(cutoff))
        args = (*policy, "--recording", root)
        wanted = seal_bytes(root, number)
        self.assertEqual(self.invoke("seal", *args), wanted)
        self.assertEqual(self.invoke("seal", p.STREAM, *args), wanted)
        proof = self.out / f"seal Δ {len(list(self.out.iterdir()))}"
        flags = (p.STREAM,) if cutoff is not None else ()
        self.assertEqual(self.invoke("seal", *args, *flags, "--output", proof), b"")
        self.assertEqual(proof.lstat().st_mode, stat.S_IFREG | 0o600)
        self.assertEqual(proof.read_bytes(), wanted)
        ordinary = ("--expect-seal", proof, *args)
        streamed = (*args, p.STREAM, f"--expect-seal={proof}")
        receipt, final, delta, rows, _, batches = p.prefix(states, scans, number)
        for mode in (ordinary, streamed):
            self.assertEqual(self.invoke("verify", *mode), receipt)
        for command, data in (("replay", final), ("squash", delta)):
            self.assertEqual(self.invoke(command, *ordinary), data)
            self.save(command, *streamed, data=data)
        view = ("--check", *p.SELECT)
        self.assertEqual(self.invoke("history", *ordinary, *view, status=int(bool(rows))),
                         b"".join(map(p.h.line, rows)))
        self.assertEqual(self.invoke("history", *streamed, *view, "--by-step", status=int(bool(rows))),
                         b"".join(map(p.h.line, batches)))
        self.assertEqual(proof.read_bytes(), wanted)
        return proof

    def refused(self, folder, proof, *policy):
        files = set(self.out.iterdir())
        expected = proof.read_bytes()
        args = ("--recording", folder, "--expect-seal", proof, *policy)
        for command in ("verify", "replay", "squash", "history"):
            self.invoke(command, *args, status=2)
            target = () if command == "verify" else ("--output", self.out / "refused")
            self.invoke(command, *args, p.STREAM, *target, status=2)
            self.assertEqual(set(self.out.iterdir()), files)
        self.assertEqual(proof.read_bytes(), expected)

    def test_identity_changes_seal_gap_does_not_and_full_rollback_is_distinct(self):
        states, scans = p.timeline(143), p.SCANS
        folder = self.recording(143, states, scans)
        base = self.compare(folder, states, scans, 0)
        quiet = self.compare(folder, states, scans, scans[0])
        self.assertNotEqual(base.read_bytes(), quiet.read_bytes())
        self.refused(folder, base, "--through-scan", str(scans[0]))
        gap = scans[1] - 1
        self.assertEqual(self.invoke("seal", "--recording", folder, "--through-scan", str(gap)),
                         quiet.read_bytes())
        self.assertEqual(self.invoke("replay", "--recording", folder, "--through-scan", str(gap),
                                     "--expect-seal", quiet), p.f.snapshot(states[0])[0])
        partial = self.compare(folder, states, scans, scans[4])
        complete = self.compare(folder, states, scans)
        self.assertNotEqual(base.read_bytes(), complete.read_bytes())
        self.assertEqual(json.loads(complete.read_bytes())["last_scan"], p.MAX)
        self.refused(folder, partial)
        self.refused(folder, complete, "--through-scan", str(scans[4]))

    def test_empty_recording_has_null_last_scan(self):
        root = self.recording(0, [{}], ())
        saved = self.compare(root, [{}], ())
        self.assertIsNone(json.loads(saved.read_bytes())["last_scan"])

    def test_move_directory_rename_member_and_change_middle_state(self):
        a, b, c, d = (self.states[name] for name in "abcd")
        scans, states = (2, 14, 90), [a, b, b, d]
        original = self.recording(1, states, scans)
        proof = self.compare(original, states, scans)
        relocated = self.recording(2, states, scans)
        self.assertEqual(self.invoke("seal", "--recording", relocated), proof.read_bytes())
        self.assertEqual(self.invoke("replay", "--recording", relocated, "--expect-seal", proof),
                         p.f.snapshot(d)[0])
        renamed = self.recording(3, states, (2, 15, 90))
        alternate = self.recording(4, [a, c, b, d], scans)
        for changed in (renamed, alternate):
            with self.subTest(recording=changed.name):
                self.assertNotEqual(seal_bytes(changed), proof.read_bytes())
                self.assertEqual(self.invoke("seal", "--recording", changed), seal_bytes(changed))
                self.refused(changed, proof)

    def test_matching_headers_still_require_complete_valid_contents(self):
        a, b, c = (self.states[name] for name in "abc")
        scans = (2, 14)
        healthy = self.recording(10, [a, b, c], scans)
        truncated = self.recording(11, [a, b, c], scans, damage=14)
        self.assertEqual(seal_bytes(healthy), seal_bytes(truncated))
        self.compare(truncated, [a, b, c], scans, 13)
        broken = {**b, p.f.BRANCH: p.h.file(b"cannot have children")}
        repaired = self.recording(12, [a, broken, c], scans)
        for folder in (truncated, repaired):
            proof = self.base / "expected"
            proof.write_bytes(seal_bytes(folder))
            self.refused(folder, proof)
            for options in ((), (p.STREAM,)):
                self.invoke("seal", "--recording", folder, *options, status=2)
                dest = self.out / "invalid"
                self.invoke("seal", "--recording", folder, *options, "--output", dest, status=2)
                self.assertFalse(dest.exists())

    def test_expectation_requires_exact_canonical_fields_and_framing(self):
        root = self.recording(20, [self.states["a"], self.states["b"]], (27,))
        data = seal_bytes(root)
        obj = json.loads(data)
        malformed = [b"", data[:-1], data + b"\n", data * 2, b" " + data,
                     p.h.line(dict(reversed(list(obj.items()))))]
        for change in (dict(schema="wrong"), dict(deltas=0), dict(last_scan=28),
                       dict(last_scan=None), dict(sha256=obj["sha256"].upper()),
                       dict(sha256="0" * 64), dict(extra=False)):
            malformed.append(p.h.line(dict(obj, **change)))
        for i, content in enumerate(malformed):
            with self.subTest(case=i):
                proof = self.base / "bad"
                proof.write_bytes(content)
                self.invoke("verify", "--recording", root, "--expect-seal", proof, status=2)


if __name__ == "__main__":
    unittest.main()
