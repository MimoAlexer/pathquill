"""Install the local executable and man page under an explicit Linux prefix."""

import argparse
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import stat
import sys


ROOT = Path(__file__).absolute().parent.parent
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
SOURCE = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
NEW = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


def components(text):
    if not text.startswith("/") or ".." in text.split("/"):
        raise argparse.ArgumentTypeError("use an absolute directory without '..' components")
    return tuple(part for part in text.split("/") if part and part != ".")


@contextmanager
def directory(parts, create=False):
    """Pin each component without following an intermediate symlink."""
    fd = os.open("/", DIRECTORY)
    try:
        for name in parts:
            try:
                child = os.open(name, DIRECTORY, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(name, 0o755, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(name, DIRECTORY, dir_fd=fd)
            previous, fd = fd, child
            os.close(previous)
        yield fd
    finally:
        os.close(fd)


def source(parent, name):
    before = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError(f"expected a regular source file {name!r}")
    f = os.fdopen(os.open(name, SOURCE, dir_fd=parent), "rb")
    if not os.path.samestat(before, os.fstat(f.fileno())):
        f.close()
        raise ValueError(f"source changed while opening {name!r}")
    return f


def absent(parent, name):
    try:
        os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise FileExistsError(f"refusing to replace existing {name!r}")


@contextmanager
def staged(parent, stream, mode):
    """Yield a fully written, private staging name on the target filesystem."""
    tmp = ".pq-install-" + os.urandom(16).hex()
    original = os.fstat(stream.fileno())
    out = os.fdopen(os.open(tmp, NEW, 0o600, dir_fd=parent), "wb")
    ident = os.fstat(out.fileno())
    try:
        with out:
            while True:
                block = stream.read(1024 * 1024)
                if not block:
                    break
                out.write(block)
            out.flush()
            final = os.fstat(stream.fileno())
            if (final.st_size != out.tell() or final.st_size != original.st_size or
                    final.st_ctime_ns != original.st_ctime_ns):
                raise ValueError("source changed during installation")
            os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
        # Close the writer before making the binary executable by name.
        yield tmp, ident
    finally:
        try:
            current = os.stat(tmp, dir_fd=parent, follow_symlinks=False)
            if os.path.samestat(ident, current):
                os.unlink(tmp, dir_fd=parent)
        except FileNotFoundError:
            pass


def install(prefix, destdir):
    base = destdir + prefix
    root = components(str(ROOT))
    published = []
    try:
        with ExitStack() as stack:
            enter = stack.enter_context
            binary = enter(source(enter(directory(root)), "pathquill"))
            manual = enter(source(enter(directory(root + ("docs",))), "pathquill.1"))
            bindir = enter(directory(base + ("bin",), create=True))
            mandir = enter(directory(base + ("share", "man", "man1"), create=True))
            files = ((mandir, "pathquill.1", manual, 0o644),
                     (bindir, "pathquill", binary, 0o755))
            for parent, name, _, _ in files:
                absent(parent, name)

            # Prepare both copies before linking either one. Publication of
            # each name is atomic. A competitor always keeps its own file.
            copies = [enter(staged(parent, stream, mode))
                      for parent, _, stream, mode in files]
            for (parent, name, _, _), (tmp, ident) in zip(files, copies):
                if not os.path.samestat(ident, os.stat(tmp, dir_fd=parent, follow_symlinks=False)):
                    raise ValueError("installation staging file changed")
                os.link(tmp, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                published.append(name)
                os.fsync(parent)
    except (ValueError, OSError) as exc:
        if published:
            raise ValueError(f"{exc}. Already published {', '.join(published)}") from exc
        raise


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            raise argparse.ArgumentError(self, "supply only once")
        setattr(namespace, self.dest, values)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--prefix", type=components, action=Once, required=True, metavar="PATH",
                        help="absolute installation prefix")
    parser.add_argument("--destdir", type=components, action=Once, metavar="PATH",
                        help="optional absolute package staging directory")
    args = parser.parse_args()
    previous = os.umask(0o022)
    try:
        install(args.prefix, args.destdir or ())
    except (ValueError, OSError) as exc:
        print(f"pathquill install failed: {exc}", file=sys.stderr)
        return 2
    finally:
        os.umask(previous)
    print("Installed bin/pathquill and share/man/man1/pathquill.1")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
