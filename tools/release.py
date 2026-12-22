"""Package the audited source allowlist and optionally verify the actual ZIP."""

import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import stat
import shlex
import sys
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent.parent
PREFIX = "pathquill/"
FIXED_TIME = (2026, 12, 19, 0, 0, 0)


def version(source):
    text = (source / "src/main.cpp").read_text(encoding="utf-8")
    match = re.search(r'^constexpr char version\[\] = "pathquill ([0-9]+\.[0-9]+\.[0-9]+)";$',
                      text, re.MULTILINE)
    if not match:
        raise ValueError("version declaration is missing")
    return match.group(1)


def files(source):
    # An explicit list avoids sweeping logs, fixtures or editor files into a release.
    listed = (source / "tools/release-files.txt").read_text(encoding="utf-8").splitlines()
    required = {"tools/release.py", "tools/release-files.txt", "Makefile", "tools/native.mk", "src/main.cpp"}
    if listed != sorted(set(listed)) or not required.issubset(listed):
        raise ValueError("release list must include the build and release tools and be sorted and unique")
    for item in listed:
        name = PurePosixPath(item)
        if not item or str(name) != item or name.is_absolute() or ".." in name.parts or "\\" in item:
            raise ValueError(f"invalid release path {item!r}")
        current = source
        for part in name.parts:
            current = current / part
            if current.is_symlink():
                raise ValueError(f"symbolic release path {item!r}")
        if not current.is_file():
            raise ValueError(f"missing regular file {item!r}")
    return listed


def pack(source, output):
    members = files(source)
    with output.open("xb") as destination, zipfile.ZipFile(destination, "w") as z:
        os.fchmod(destination.fileno(), 0o600)
        for item in members:
            info = zipfile.ZipInfo(PREFIX + item, FIXED_TIME)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            data = (source / item).read_bytes()
            if b"\0" in data:
                raise ValueError(f"unexpected binary in source list {item!r}")
            z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(output) as z:
        if z.testzip() or z.namelist() != [PREFIX + item for item in members]:
            raise ValueError("archive member or CRC check failed")
        for item in members:
            if z.read(PREFIX + item) != (source / item).read_bytes():
                raise ValueError(f"archive contents differ for {item}")
    return len(members)


def verify(archive, workspace, release, bench):
    extracted = workspace / "clean extraction"
    extracted.mkdir()
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(extracted)
    project = extracted / "pathquill"
    env = os.environ.copy()
    for key in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "GNUMAKEFLAGS", "MAKEFILES",
                "PYTHONOPTIMIZE", "PYTHONPATH"):
        env.pop(key, None)
    # Keep compiler, jobserver and test temporaries local to this private
    # release workspace so concurrent clean builds cannot share temp names.
    env["TMPDIR"] = str(workspace.resolve())
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHON"] = shlex.quote(sys.executable)

    def run(*command, capture=False, timeout=600):
        return subprocess.run(command, cwd=project, env=env, check=True,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if capture else None,
                              timeout=timeout)

    run("make", "-j2")
    if run("./pathquill", "--version", capture=True).stdout != f"pathquill {release}\n".encode():
        raise ValueError("binary version does not match the archive")
    run("./pathquill", "--help", capture=True)
    executable = project / "pathquill"
    binary_digest = hashlib.sha256(executable.read_bytes()).hexdigest()
    print("Native SHA-256 ", binary_digest, flush=True)
    run("make", "-j2", "test")
    run("make", "-s", "demos")
    if bench:
        run("make", "-s", "benchmarks", timeout=1200)
    if hashlib.sha256(executable.read_bytes()).hexdigest() != binary_digest:
        raise ValueError("the verified executable changed during testing")
    # Use the actual extracted packager. A missing script or entry point
    # now fails verification even if the original builder still exists.
    repacked = workspace / "repacked" / f"pathquill-{release}-source.zip"
    run(sys.executable, "tools/release.py", "--output-dir", str(repacked.parent.resolve()),
        capture=True)
    if archive.read_bytes() != repacked.read_bytes():
        raise ValueError("archive did not reproduce after build and test")
    print("PASS: clean build, executable, tests, examples and byte-identical repack")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="build and test the extracted ZIP")
    parser.add_argument("--bench", action="store_true", help="also verify benchmark fixtures")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    release = version(ROOT)
    if args.output_dir.is_symlink():
        parser.error("choose a non-symbolic output directory")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    target = args.output_dir / f"pathquill-{release}-source.zip"
    with tempfile.TemporaryDirectory(dir=args.output_dir, prefix=".release-") as tmp:
        work = Path(tmp)
        archive = work / "candidate.zip"
        total = pack(ROOT, archive)
        if args.verify or args.bench:
            verify(archive, work, release, args.bench)
        data = archive.read_bytes()
        try:
            os.link(archive, target)
        except FileExistsError:
            if target.is_symlink() or not target.is_file() or target.read_bytes() != data:
                parser.error(f"refusing to overwrite an existing different release at {target}")
            if stat.S_IMODE(target.stat().st_mode) != 0o600:
                parser.error(f"existing source ZIP does not have private mode 0600 at {target}")
    print(f"{target.name}   {total} source files   {len(data)} bytes")
    print(f"SHA-256  {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    main()
