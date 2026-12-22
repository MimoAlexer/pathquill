"""Round-trip every non-NUL Unicode scalar through a JSON filter and snapshot."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="pq-profile-unicode-") as tmp:
        home = Path(tmp)
        (home / "empty").mkdir()
        # UTF-16 surrogate code units are represented only inside valid pairs.
        # U+002F is a legal separator with nonempty components on both sides.
        text = "".join(chr(i) for i in range(1, 0x110000) if not 0xD800 <= i < 0xE000)
        document = dict(schema="pathquill.filters.v1", include=[text], exclude=[])
        source = home / "profile.json"
        source.write_text(json.dumps(document, ensure_ascii=True), encoding="ascii")
        if source.stat().st_size > 16 * 1024 * 1024:
            raise SystemExit("unexpected profile size")

        def run(*args):
            proc = subprocess.run([cli, *args], cwd=home, stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=45)
            if proc.returncode or proc.stderr:
                raise SystemExit(f"{args} failed {proc.stderr[:200]!r}")
            return proc.stdout

        run("snapshot", "--root", "scope=empty", "--filters-from", source, "--output", "saved")
        record = json.loads((home / "saved").read_bytes())
        if record["include"] != [text] or record["entries"] != 0:
            raise SystemExit("decoded Unicode filter did not survive snapshot creation")
        exported = run("inspect", "--filters", "saved")
        if json.loads(exported) != document or not exported.endswith(b"\n"):
            raise SystemExit("exported filter differs from input")
        print(f"PASS: {len(text):,} non-NUL Unicode scalars round-tripped")


if __name__ == "__main__":
    main()
