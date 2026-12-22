"""Run python3 -B tests/history_by_step.py ./pathquill -v. Saved fixtures only."""

from collections import Counter
import random
import unittest

import recording as recordings


h, f = recordings.h, recordings.f
SEED = 0x141BA


def reference(states, labels=h.ROOTS, keep=lambda p: True, scans=None):
    rows = []
    for step, (before, after) in enumerate(zip(states, states[1:]), 1):
        for root in sorted(labels):
            a, b = [{p: v for (label, p), v in side.items() if label == root and keep(p)}
                    for side in (before, after)]
            counts = Counter(added=len(b.keys() - a.keys()), removed=len(a.keys() - b.keys()))
            for path in a.keys() & b.keys():
                if a[path] != b[path]:
                    counts["modified" if a[path][0] == b[path][0] else "replaced"] += 1
            old, new = [[len(data) for kind, _, data in table.values() if kind == "file"]
                        for table in (a, b)]
            rows.append(dict(schema="pathquill.history-step.v1", step=step,
                             scan=None if scans is None else scans[step - 1], root=root,
                             changes=sum(counts.values()), added=counts["added"], removed=counts["removed"],
                             modified=counts["modified"], replaced=counts["replaced"],
                             files_delta=len(new) - len(old), bytes_delta=sum(new) - sum(old)))
    return rows


def random_states(seed):
    rng = random.Random(seed)
    choices = [None, None, ("dir", 0o750, None), ("fifo", 0o600, None), h.link(b"missing-\xff"),
               h.file(b""), h.file(b"same"), h.file(b"same", 0o750), h.file(b"x" * 317)]
    names = [b"tree/branch/item", b"tree/branch.extra", b"tree/branch!", b"sparse/raw-\xff.leaf",
             b'sparse/\n"\\.leaf', "sparse/雪.leaf".encode()]
    names.extend(f"sparse/item-{i}.leaf".encode() for i in range(11))
    for _ in range(6):
        state = {("idle", b"still.leaf"): h.file(b"unchanged")}
        for label in ("alpha", "zulu"):
            state[label, b"tree"] = state[label, b"tree/branch"] = ("dir", 0o750, None)
            for name in names:
                value = rng.choice(choices)
                if value is not None:
                    state[label, name] = value
        yield state


class HistoryByStep(unittest.TestCase):
    invoke = recordings.Recording.invoke
    directory = recordings.Recording.directory
    save = recordings.Recording.save

    def setUp(self):
        recordings.Recording.setUp(self)
        self.add_state("0", {})

    def add_state(self, name, state):
        self.states[name] = state
        (self.base / name).write_bytes(f.snapshot(state)[0])

    def compare(self, route, *selectors, labels=h.ROOTS, keep=lambda p: True, check=True):
        root, trees, files = self.directory(route)
        flags = ["--by-step", *selectors]
        if check:
            flags.append("--check")
        if labels != h.ROOTS:
            for label in reversed(labels):
                flags.extend(("--label", label))
        views = [("recorded", ("--recording", root), recordings.SCANS),
                 ("stream-recorded", (f"--recording={root}", recordings.STREAM), recordings.SCANS)]
        if len(files) > 1:
            args = [files[0]]
            for i, path in enumerate(files[1:]):
                args.extend([f"--step={path}"] if i % 2 else ["--step", path])
            views += [("snapshots", route, None), ("steps", args, None),
                      ("stream-steps", [recordings.STREAM, *args], None)]
        for title, inputs, scans in views:
            with self.subTest(route=route, mode=title, selection=selectors):
                rows = reference(trees, labels, keep, scans)
                data = b"".join(map(h.line, rows))
                status = int(check and any(row["changes"] for row in rows))
                actual = self.invoke("history", *flags, *inputs, status=status)
                self.assertEqual(actual, data)
                self.save("history", *inputs, *flags, data=data, status=status)
        return reference(trees, labels, keep, recordings.SCANS)

    def test_gapped_recording_return_to_baseline_and_quiet_steps(self):
        rows = self.compare(f.ROUTE + "a")
        self.assertEqual(len(rows), 9 * len(h.ROOTS))
        self.assertEqual(sum(r["changes"] for r in rows), 45)
        self.assertFalse(any(r["changes"] for r in rows if r["step"] in (1, 3, 4, 6)))
        for root in h.ROOTS:
            for field in ("files_delta", "bytes_delta"):
                self.assertEqual(sum(r[field] for r in rows if r["root"] == root), 0)
        self.assertEqual(self.compare("a"), [])
        self.assertEqual(self.compare("0"), [])

    def test_transient_file_conversions_and_suppressed_views(self):
        rows = self.compare("abcde", "--only", "sparse/temporary.leaf", labels=("alpha", "void"),
                            keep=lambda p: p == b"sparse/temporary.leaf")
        self.assertEqual([(r["scan"], r["files_delta"], r["bytes_delta"]) for r in rows[::2]],
                         [(3, 1, 3), (19, -1, -3), (91, 0, 0), (103, 0, 0)])
        self.assertEqual([r["changes"] for r in rows[1::2]], [0] * 4)
        quiet = self.compare("0ab0", "--omit", "sparse", "--omit", "tree", keep=lambda p: False)
        self.assertEqual(len(quiet), 12)
        self.assertFalse(any(r["changes"] for r in quiet))

    def test_renames_are_two_events_and_chmod_changes_no_bytes(self):
        self.add_state("x", {("alpha", b"src.leaf"): h.file(b"rename"),
                             ("zulu", b"mode.leaf"): h.file(b"same")})
        self.add_state("y", {("alpha", b"dst.leaf"): h.file(b"rename"),
                             ("zulu", b"mode.leaf"): h.file(b"same", 0o700)})
        rows = self.compare("xy", labels=("alpha", "zulu"), check=False)
        self.assertEqual((rows[0]["added"], rows[0]["removed"], rows[1]["modified"]), (1, 1, 1))
        self.assertTrue(all((r["files_delta"], r["bytes_delta"]) == (0, 0) for r in rows))

    def test_seeded_raw_paths_and_ancestor_selection(self):
        cases = (
            ((), h.ROOTS, lambda p: True),
            (("--only", "sparse/raw-?.leaf", "--only", "tree/**", "--omit", "tree/branch"),
             ("alpha", "void", "zulu"), lambda p: p in (
                 b"sparse/raw-\xff.leaf", b"tree", b"tree/branch!", b"tree/branch.extra")),
            (("--filters-from", "profile"), h.ROOTS, lambda p: p.startswith(b"sparse/") or
             (p.startswith(b"tree") and p not in (b"tree/branch", b"tree/branch/item"))),
            (("--omit", "tree"), ("idle", "zulu"), lambda p: not p.startswith(b"tree")),
        )
        for i, (flags, labels, keep) in enumerate(cases):
            seed = SEED + i
            with self.subTest(seed=hex(seed)):
                names = [f"r{i}-{j}" for j in range(6)]
                for name, state in zip(names, random_states(seed)):
                    self.add_state(name, state)
                route = tuple(names[j] for j in (0, 1, 1, 2, 3, 4, 5, 0))
                self.compare(route, *flags, labels=labels, keep=keep)

    def test_summary_and_step_rows_are_exclusive(self):
        self.invoke("history", "a", "b", "--summary", "--by-step", status=2)


if __name__ == "__main__":
    unittest.main()
