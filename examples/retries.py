"""Compare the ordinary CLI with a bounded test-only short-read simulation."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    cli, simulated = (Path(name).resolve(strict=True) for name in sys.argv[1:])
    with tempfile.TemporaryDirectory(prefix="pq-busy-") as tmp:
        home = Path(tmp)
        root = home / "build"
        root.mkdir()
        file = root / "busy"
        file.write_bytes(b"before\n")
        file.chmod(0o640)
        bind = ["--root", "app=build"]

        def run(program, args, expected=0):
            result = subprocess.run([program, *args], cwd=home, capture_output=True,
                                    stdin=subprocess.DEVNULL, timeout=10)
            if result.returncode != expected:
                raise SystemExit(f"unexpected exit for {args}: {result.returncode}, {result.stderr!r}")
            return result

        run(cli, ["snapshot", *bind, "--output", "base"])
        file.write_bytes(b"PQFIX:short:3\nfinished\n")
        watch = ["watch", *bind, "--from", "base", "--stats", "--scans", "1",
                 "--debounce-ms", "0", "--unstable-retries", "1"]
        reference = run(cli, watch)
        recovered = run(simulated, [*watch, "--checkpoint", "saved"])
        if not reference.stdout or reference.stdout != recovered.stdout:
            raise SystemExit("the recovered event does not match the unmodified CLI")
        if (home / "saved").read_bytes() != run(cli, ["snapshot", *bind]).stdout:
            raise SystemExit("the recovered checkpoint does not match a fresh snapshot")
        counts = [json.loads(p.stderr)["retries"] for p in (reference, recovered)]
        if counts != [0, 3]:
            raise SystemExit(f"unexpected ordinary and simulated retry counts {counts}")
        print(json.dumps(dict(ordinary_retries=counts[0], simulated_retries=counts[1],
                              events=1, checkpoint_matches=True), separators=(",", ":")))


if __name__ == "__main__":
    main()
