"""Run python3 -B tests/through_scan.py ./pathquill -v. Synthetic recordings only."""

from bisect import bisect_right
import random
import unittest

import history_by_step as model


h, f = model.h, model.f
MAX = (1 << 64) - 1
SCANS = (3, 19, 61, (1 << 32) + 5, (1 << 63) - 1, (1 << 63) + 5, MAX)
STREAM = "--stream-steps"
SELECT = ("--label", "zulu", "--label", "void", "--label", "alpha",
          "--only", "sparse/**", "--only", "tree/branch.extra", "--omit", "sparse/item-0.leaf")
LABELS = ("alpha", "void", "zulu")


def visible(p):
    return (p.startswith(b"sparse/") and p != b"sparse/item-0.leaf") or p == b"tree/branch.extra"


def timeline(seed):
    states = list(model.random_states(seed))
    # This raw path appears only between two identities and the rollback.
    for state in states[1:]:
        state["alpha", b"sparse/transient-\x80.leaf"] = h.file(b"transient")
    return [states[i] for i in (0, 0, 1, 1, 2, 3, 4, 0)]


def prefix(states, scans, cutoff):
    n = bisect_right(scans, cutoff)
    selected = states[:n + 1]
    original, last = selected[0], selected[-1]
    final, target = f.snapshot(last)
    receipt = h.line(dict(schema="pathquill.chain.v1", valid=True, deltas=n, entries=len(last),
                          base=f.snapshot(original)[1], target=target))
    view = [{k: v for k, v in tree.items() if k[0] in LABELS and visible(k[1])} for tree in selected]
    details, totals = h.history(view)
    batches = model.reference(selected, LABELS, visible, scans)
    summary = [r for r in totals if r["root"] in LABELS]
    return receipt, final, f.patch(original, last), details, summary, batches


class ThroughScan(unittest.TestCase):
    setUp = model.recordings.Recording.setUp
    invoke = model.recordings.Recording.invoke
    save = model.recordings.Recording.save

    def recording(self, seed, states, scans, damage=None):
        folder = self.base / f"recording Δ {seed}"
        folder.mkdir()
        self.assertEqual(len(states), len(scans) + 1)
        members = {"base.pq": f.snapshot(states[0])[0]}
        for scan, before, after in zip(scans, states, states[1:]):
            data = f.patch(before, after)
            members[f"step-{scan:020d}.delta"] = data[:-1] if scan == damage else data
        order = list(members)
        random.Random(seed + 1).shuffle(order)
        for name in order:
            (folder / name).write_bytes(members[name])

        def unchanged():
            self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, members)
        self.addCleanup(unchanged)
        return folder

    def compare(self, folder, states, scans, cutoff):
        args = ("--through-scan", str(cutoff), "--recording", folder)
        stream = (f"--recording={folder}", STREAM, f"--through-scan={cutoff}")
        receipt, final, delta, rows, totals, batches = prefix(states, scans, cutoff)
        for mode in (args, stream):
            self.assertEqual(self.invoke("verify", *mode), receipt)
        for command, data in (("replay", final), ("squash", delta)):
            self.assertEqual(self.invoke(command, *args), data)
            self.save(command, *stream, data=data)
        status = int(bool(rows))
        flags = (*SELECT, "--check")
        self.assertEqual(self.invoke("history", *args, *flags, status=status), b"".join(map(h.line, rows)))
        self.save("history", *stream, *flags, status=status, data=b"".join(map(h.line, rows)))
        self.assertEqual(self.invoke("history", *stream, "--summary", *flags, status=status),
                         b"".join(map(h.line, totals)))
        self.assertEqual(self.invoke("history", "--by-step", *stream, *flags, status=status),
                         b"".join(map(h.line, batches)))

    def test_inclusive_boundaries_identity_steps_and_full_rollback(self):
        states = timeline(142)
        folder = self.recording(142, states, SCANS)
        for cutoff in (0, 2, 3, 18, 19, 61, 1 << 63, MAX - 1, MAX):
            with self.subTest(cutoff=cutoff):
                self.compare(folder, states, SCANS, cutoff)
        _, _, _, rows, totals, batches = prefix(states, SCANS, MAX)
        self.assertEqual({r["net"] for r in rows}, {"transient", "restored"})
        self.assertEqual([r["scan"] for r in batches[::len(LABELS)]], list(SCANS))
        self.assertTrue(all(r["net_changes"] == 0 for r in totals))

    def test_seeded_gaps_and_past_final_scan(self):
        seed = 0x142A
        states = list(model.random_states(seed))
        scans = sorted(random.Random(seed).sample(range(1, 1000000), len(states) - 1))
        folder = self.recording(seed, states, scans)
        for cutoff in (scans[2] - 1, scans[2], MAX):
            with self.subTest(cutoff=cutoff):
                self.compare(folder, states, scans, cutoff)
        self.compare(self.recording(72, [{}], ()), [{}], (), MAX)

    def test_unselected_corrupt_suffix_is_skipped_until_reached(self):
        states = timeline(7)
        damaged = SCANS[3]
        folder = self.recording(7, states, SCANS, damage=damaged)
        self.compare(folder, states, SCANS, damaged - 1)
        prior = set(self.out.iterdir())
        for cutoff in (damaged, MAX):
            for mode in ((), (STREAM,)):
                with self.subTest(cutoff=cutoff, mode=mode):
                    args = ("--recording", folder, "--through-scan", str(cutoff), *mode)
                    self.invoke("verify", *args, status=2)
                    self.invoke("history", *args, "--by-step", "--label", "void", status=2)
                    for command in ("replay", "squash"):
                        self.invoke(command, *args, "--output", self.out / "never", status=2)
                    self.assertEqual(set(self.out.iterdir()), prior)


if __name__ == "__main__":
    unittest.main()
