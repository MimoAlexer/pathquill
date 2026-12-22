"""Check local documentation references without executing the examples."""

from html import unescape
from pathlib import Path, PurePosixPath
import posixpath
import re
import unittest
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
HEADING = re.compile(r"^ {0,3}#{1,6}\s+(.+)")
LINK = re.compile(r"(?:\]\(\s*|^ {0,3}\[[^\]]+\]:\s*)(<[^>]+>|[^\s)]+)")
MAKE = re.compile(r"\bmake\s+-s\s+((?:(?:demo|bench)[\w-]*\b[ \t]*)+)")
SOURCE = re.compile(r"(?<![\w./-])(?:\./)?((?:examples|tests|tools)/[\w.-]+\.py"
                    r"|src/[\w.-]+\.(?:cpp|hpp)|tools/release-files\.txt)\b")


def headings_and_links(text):
    """Index the project's Markdown headings and ordinary inline/reference links."""
    anchors, links = set(), []
    fence = None
    for number, raw in enumerate(text.splitlines(), 1):
        marker = FENCE.match(raw)
        if fence:
            if marker and marker[1].startswith(fence) and not raw[marker.end():].strip():
                fence = None
            continue
        if marker:
            fence = marker[1]
            continue
        line = re.sub(r"`[^`]*`", "", raw)
        links.extend((number, link.strip("<>")) for link in LINK.findall(line))
        heading = HEADING.match(raw)
        if heading:
            title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading[1])
            slug = re.sub(r"[^\w -]", "", unescape(title).lower()).strip().replace(" ", "-")
            anchor, i = slug, 0
            while anchor in anchors:
                i += 1
                anchor = f"{slug}-{i}"
            anchors.add(anchor)
    return anchors, links


def problems(documents, makefile, packaged):
    targets = set()
    for group in re.findall(r"^([\w.-]+(?: +[\w.-]+)*)[ \t]*:(?!=)", makefile, re.M):
        targets.update(group.split())
    folders = {str(p) for name in packaged for p in PurePosixPath(name).parents}
    index = {name: headings_and_links(text) for name, text in documents.items()}
    for name, text in documents.items():
        if name not in packaged:
            yield f"{name} is missing from tools/release-files.txt"
        for number, link in index[name][1]:
            parsed = urlsplit(link)
            if parsed.scheme or parsed.netloc:
                continue
            path = unquote(parsed.path)
            target = posixpath.normpath(posixpath.join(posixpath.dirname(name), path)) if path else name
            fragment = unquote(parsed.fragment)
            if target not in packaged and target not in folders:
                yield f"{name}:{number} missing or unpackaged link {link!r} ({target})"
            elif fragment and target in index and fragment not in index[target][0]:
                yield f"{name}:{number} missing heading {fragment!r} in {target}"
        # Example commands and source names are also meaningful inside code fences.
        for number, line in enumerate(text.splitlines(), 1):
            for invocation in MAKE.findall(line):
                for target in invocation.split():
                    if target not in targets:
                        yield f"{name}:{number} unknown Makefile target {target!r}"
            for source in SOURCE.findall(line):
                if source not in packaged:
                    yield f"{name}:{number} missing or unpackaged source {source!r}"


class Documentation(unittest.TestCase):
    def test_release_references(self):
        paths = [ROOT / "README.md", ROOT / "CHANGELOG.md", *sorted((ROOT / "docs").glob("*.md"))]
        docs = {path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8") for path in paths}
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        manifest = (ROOT / "tools/release-files.txt").read_text(encoding="utf-8")
        packaged = {name for name in manifest.splitlines() if (ROOT / name).is_file()}
        errors = list(problems(docs, makefile, packaged))
        if errors:
            self.fail("\n" + "\n".join(errors))


if __name__ == "__main__":
    unittest.main()
