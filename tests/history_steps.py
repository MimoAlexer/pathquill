"""Run python3 -B tests/history_steps.py ./pathquill -v. No live roots."""

from pathlib import Path
import tempfile
import unittest

import history as h  # Independent path histories, metadata and CLI argument.
import chain as wire


BRANCH = ("alpha", b"tree/branch")
ROUTE = "aabbbccde"


def snapshot(tree):
    header = dict(schema="pathquill.snapshot.v1", roots=h.ROOTS, include=["**/*.leaf", "tree/**"],
                  exclude=["**/private"], entries=len(tree))
    return wire.seal(header, (h.line(dict(**wire.location(k), **h.metadata(tree[k])))
                              for k in sorted(tree)))


def patch(old, new, *, rows=None, target=None):
    def entries(tree):
        return {k: h.metadata(v) for k, v in tree.items()}

    return wire.patch(entries(old), entries(new), rows=rows, base=snapshot(old)[1],
                      target=target or snapshot(new)[1])


class HistorySteps(unittest.TestCase):
    invoke = h.History.invoke

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pq-history-steps-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.states = {}
        for name, entries in h.data_set().items():
            if name not in ("a", "b", "c", "d", "e"):
                continue
            # The parent sparse/ is absent under the saved policy. In tree/
            # all ancestors are required, including during an intermediate step.
            tree = {(r, b"sparse/" + p + b".leaf"): v for (r, p), v in entries.items()}
            tree[BRANCH] = tree["alpha", b"tree"] = ("dir", 0o750, None)
            tree["alpha", b"tree/branch/child"] = h.file(name.encode())
            tree["alpha", b"tree/branch.extra"] = h.file(b"one" if name == "a" else b"two")
            self.states[name] = tree
            (self.base / name).write_bytes(snapshot(tree)[0])
        profile = dict(schema="pathquill.filters.v1", include=["sparse/*.leaf", "tree/**"],
                       exclude=["tree/branch", "sparse/temporary.leaf"])
        (self.base / "profile").write_bytes(h.line(profile))

    def compare(self, names, *filters, labels=h.ROOTS, keep=lambda path: True, check=True):
        args = [names[0]]
        for i, (a, b) in enumerate(zip(names, names[1:])):
            filename = a + "-" + b
            (self.base / filename).write_bytes(patch(self.states[a], self.states[b]))
            args.extend([f"--step={filename}"] if i % 2 else ["--step", filename])
        flags = list(filters)
        if labels != h.ROOTS:
            for root in reversed(labels):
                flags.extend(("--label", root))
        if check:
            flags.append("--check")
        projected = [{k: v for k, v in self.states[name].items() if k[0] in labels and keep(k[1])}
                     for name in names]
        rows, totals = h.history(projected)
        summaries = [r for r in totals if r["root"] in labels]
        for extra, expected in (((), rows), (("--summary",), summaries)):
            for inputs in (args, names):
                with self.subTest(route=names, flags=flags, extra=extra, inputs=inputs):
                    result = self.invoke("history", *flags, *inputs, *extra, status=int(check and bool(rows)))
                    self.assertEqual(result, b"".join(map(h.line, expected)))
        return rows, summaries

    def test_identity_steps_numbering_reversions_and_transients(self):
        rows, _ = self.compare(ROUTE)
        self.assertEqual({r["net"] for r in rows}, set(h.TYPES) | {"restored", "transient"})
        mode = next(r for r in rows if r["path"] == "sparse/mode.leaf")
        self.assertEqual((mode["first_step"], mode["last_step"], mode["changes"]), (2, 5, 2))
        _, totals = self.compare(ROUTE + "a")
        self.assertEqual(sum(r["net_changes"] for r in totals), 0)
        self.compare("aaaa")
        self.compare("ab", check=False)

    def test_selectors_apply_to_every_state(self):
        self.compare(ROUTE, "--only", "sparse/raw-?.leaf", "--only", "tree/**",
                     "--omit", "tree/branch", labels=("alpha", "void", "zulu"),
                     keep=lambda p: p in (b"sparse/raw-\x80.leaf", b"tree", b"tree/branch.extra"))
        self.compare(ROUTE, "--filters-from", "profile",
                     keep=lambda p: p not in (b"tree/branch", b"tree/branch/child", b"sparse/temporary.leaf"))
        self.compare(ROUTE, labels=("idle", "void"))
        self.compare(ROUTE, "--omit", "sparse", "--omit", "tree", keep=lambda p: False)

    def test_invalid_intermediate_even_when_repaired_or_hidden(self):
        a, b, c = (self.states[name] for name in "abc")
        invalid = {**b, BRANCH: h.file(b"not a directory")}
        corrupt = patch(b, c).replace(b'"0640"', b'"0641"', 1)
        self.assertNotEqual(corrupt, patch(b, c))
        files = {
            "first": patch(a, b), "bad": corrupt, "wrong-target": patch(b, c, target="0" * 64),
            "break": patch(b, invalid), "repair": patch(invalid, c),
            "redundant": patch(b, b, rows=[wire.operation(BRANCH, h.metadata(b[BRANCH]))]),
            "bad-base": snapshot(a)[0].replace(b'"0640"', b'"0641"', 1),
        }
        for name, data in files.items():
            (self.base / name).write_bytes(data)
        (self.base / "alias").symlink_to("first")
        for first, steps in (("bad-base", ["first"]), ("a", ["alias"]), ("a", ["first", "first"]),
                             ("a", ["first", "missing"]), ("a", ["first", "bad"]),
                             ("a", ["first", "wrong-target"]), ("a", ["first", "redundant"]),
                             ("a", ["first", "break", "repair"])):
            for view in ((), ("--label", "void", "--summary", "--check")):
                with self.subTest(base=first, steps=steps, view=view):
                    self.invoke("history", first, *(f"--step={name}" for name in steps), *view, status=2)

    def test_step_mode_requires_one_positional_base(self):
        (self.base / "step").write_bytes(patch(self.states["a"], self.states["b"]))
        for args in (("--step", "step"), ("a", "--step=step", "b"), ("a", "--step"),
                     ("a", "--step="), ("a", "--step", "step", "--label", "unknown")):
            self.invoke("history", *args, status=2)


if __name__ == "__main__":
    unittest.main()
