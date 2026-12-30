"""Find the Markdown copy of a Word file, PDF or similar in the .context folder that the dot-context plugin keeps."""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import files

SUFFIXES = {".docx", ".pptx", ".xlsx", ".xlsm", ".pdf", ".msg", ".epub", ".doc", ".docm", ".rtf", ".odt", ".ppt",
            ".pptm", ".odp", ".xls", ".ods"}
STATE_DIR = ".dot-context"
MARK = re.compile(r"(?:---\n(?:(?!---\n).*\n)*?---\n)?<!-- dot-context copy v=\d+ source=(\w+) body=(\w+) -->\n")
NO_COPY = "Not read, because it has no current Markdown copy."


class Context:
    def __init__(self, root, out):
        self.root, self.out = root, out
        self.near = out.parent == root  # otherwise it is in someone's home folder, where a README must not link
        self.cache = out / STATE_DIR / "cache.json"
        state = json.loads(files.read(self.cache)) if self.cache.is_file() else {}
        self.seen, self.unreadable = state.get("seen", {}), state.get("unreadable", {})

    def copy(self, path, cloud):
        """The copy of this document, or None if there is none that matches what the document says now."""
        rel, info = path.relative_to(self.root), path.stat()
        old = self.seen.get(rel.as_posix())
        if old and old[:2] == [info.st_size, info.st_mtime_ns]:
            digest = old[2]
        elif cloud:
            return None  # working it out would download the file
        else:
            digest = files.file_digest(path)
        for name in (path.name + ".md", path.name + ".md.md"):
            copy = self.out / rel.parent / name
            mark = MARK.match(files.read(copy)) if copy.is_file() and not copy.is_symlink() else None
            if mark and mark[1] == digest:
                return copy
        return None

    def shown(self, path):
        """The copy of a text file. It is not checked: what it says is read from the original, and it is only linked to."""
        names = (path.name, path.name + ".md", path.name + ".md.md") if path.suffix == ".md" else (path.name + ".md", path.name + ".md.md")
        for name in names:
            copy = self.out / path.relative_to(self.root).parent / name
            if copy.is_file() and not copy.is_symlink():
                with open(copy, "rb") as f:
                    if MARK.match(f.read(8192).decode("utf-8", "replace")):
                        return copy
        return None


def context(root):
    """The context folder that covers this folder, if there is one."""
    for folder in (root, *root.parents):
        for out in (folder / ".context", Path.home() / STATE_DIR / f"{folder.name}-{files.digest(str(folder))[:8]}"):
            if (out / STATE_DIR).is_dir():
                return Context(folder, out)
    return None


def body(copy):
    """The document's own contents, without the lines that say it is a copy."""
    text = files.read(copy)
    text = text[MARK.match(text).end():]
    return text.split("\n\n", 1)[-1] if text.startswith("> Readable copy of ") else text


# Until version 0.4 this tool wrote copies beside the originals.
OLD_MARK = re.compile(r"<!-- recursive-research copy v=\d+ source=\w+ body=(\w+) -->\n")


def is_old_copy(path):
    if path.suffix != ".md":
        return False
    with open(path, "rb") as f:
        return bool(OLD_MARK.match(f.read(400).decode("utf-8", "replace")))


def is_edited(old_copy):
    text = files.read(old_copy)
    mark = OLD_MARK.match(text)
    return files.digest(text[mark.end():]) != mark[1]
