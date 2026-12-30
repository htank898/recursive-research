"""Find the folders and files to document, and decide how each file can be read."""
from __future__ import annotations

import fnmatch
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import documents, files, readme, synced

IGNORE_FILE = ".recursive-researchignore"
SKIP_DIRS = {"node_modules", "__pycache__", "venv", "env", "site-packages", "target", "dist", "build",
             "vendor", "bower_components"}
SKIP_FILES = {"thumbs.db", "desktop.ini"}
SECRET_FILES = ["*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx", "*.ppk", "*.env",
                "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "credentials*", "secrets*", "secret.*",
                "client_secret*", "service-account*.json", "service_account*.json", "passwords*"]
NOTES = {"secret": "Looks like it holds secrets, so it was not read.", "binary": "Not a text file. Not read."}
CLOUD_NOTE = "Only in the cloud, not downloaded to this computer. Not read."
STATE_DIR = ".recursive-research"
PAGES_DIR = "recursive-research"  # in .context, where the dot-context plugin leaves it alone


@dataclass
class File:
    path: Path
    kind: str  # text, document, secret, binary
    copy: Path | None = None  # the Markdown copy of a document
    link: Path | None = None  # what a README may link to for its contents
    shown: Path | None = None  # what a page in .context links to for its contents: a copy, also of a text file
    stamp: list = field(default_factory=list)  # its size and time when it was looked at
    note: str = ""  # why its contents were not read
    cloud: bool = False  # opening it would download it

    @property
    def name(self):
        return self.path.name


@dataclass
class Folder:
    path: Path
    rel: str  # "" for the top folder, otherwise "a/b"
    depth: int
    readme: Path
    files: list = field(default_factory=list)
    folders: list = field(default_factory=list)
    own: str = ""  # what a person wrote in this folder's README
    leftovers: list = field(default_factory=list)

    @property
    def name(self):
        return self.path.name


def scan(root, download=False):
    """The folder tree, without empty folders. Links are never followed.

    Copies and READMEs from an earlier run that no longer belong are listed as the top folder's leftovers."""
    return _scan(root, "", 0, _patterns(root), download, documents.context(root))


def shown(root, path):
    """The copy in .context of a file that is not in the tree as one: the README that a person wrote."""
    context = documents.context(root)
    return context.shown(path) if context else None


def pages(root):
    """Where the copies of the READMEs go: this tool's own part of the .context folder. None if there is no place.

    An app would upload a new .context folder, so in a synced folder there are copies only once dot-context has
    made its folder, which it keeps outside."""
    context = documents.context(root)
    if context:
        place = context.out / PAGES_DIR / root.relative_to(context.root)
    elif synced.sync_service(root):
        return None
    else:
        place = root / ".context" / PAGES_DIR
    return place if os.path.realpath(place) == str(place) else None  # never through a link


def _patterns(root):
    ignore = root / IGNORE_FILE
    if not ignore.is_file():
        return []
    lines = (line.strip() for line in ignore.read_text(encoding="utf-8").splitlines())
    return [line.rstrip("/") for line in lines if line and not line.startswith("#")]


def _entries(path, rel, patterns):
    entries = sorted(os.scandir(path), key=lambda e: (e.name.lower(), e.name))
    entries = [e for e in entries if not _skipped(e, rel, patterns)]
    ignored = _git_ignored(path, [e.name for e in entries])
    return [e for e in entries if e.name not in ignored]


def _scan(path, rel, depth, patterns, download, context):
    folder = Folder(path, rel, depth, path / "README.md")
    person = None
    for entry in _entries(path, rel, patterns):
        child = Path(entry.path)
        if entry.is_dir(follow_symlinks=False):
            below = _scan(child, f"{rel}/{entry.name}".lstrip("/"), depth + 1, patterns, download, context)
            folder.leftovers += below.leftovers
            if below.files or below.folders or below.own.strip():
                folder.folders.append(below)
            elif below.readme.is_file() and not below.readme.is_symlink() and readme.is_ours(files.read(below.readme)):
                folder.leftovers.append(below.readme)
        elif not entry.is_file(follow_symlinks=False):
            continue
        elif entry.name.lower() == "readme.md" and person is None:
            person = folder.readme = child
            folder.own = readme.own_text(files.read(child))
        elif not _cloud_only(entry) and documents.is_old_copy(child):
            folder.leftovers.append(child)
        else:
            folder.files.append(_file(entry, child, download, context))
    return folder


def _file(entry, path, download, context):
    suffix, info = path.suffix.lower(), entry.stat(follow_symlinks=False)
    stamp = [info.st_size, info.st_mtime_ns]
    cloud = _cloud_only(entry) and not download
    if any(fnmatch.fnmatch(path.name.lower(), p) for p in SECRET_FILES):
        kind = "secret"
    elif suffix in documents.SUFFIXES:
        kind = "document"
    else:
        kind = "binary" if cloud else _sniff(path)  # looking inside would download it
    if kind == "document":
        copy = context.copy(path, cloud) if context else None
        note = "" if copy else CLOUD_NOTE if cloud else documents.NO_COPY
        return File(path, kind, copy, copy if copy and context.near else None, copy, stamp, note, cloud)
    shown = context.shown(path) if context and kind == "text" else None
    return File(path, kind, shown=shown, stamp=stamp, note=CLOUD_NOTE if cloud and kind == "binary" else NOTES.get(kind, ""), cloud=cloud)


def _cloud_only(entry):
    """True for a placeholder that OneDrive, SharePoint, iCloud or Dropbox fills in only when it is opened."""
    info = entry.stat(follow_symlinks=False)
    return bool(getattr(info, "st_flags", 0) & 0x40000000  # macOS SF_DATALESS
                or getattr(info, "st_file_attributes", 0) & 0x441000)  # Windows OFFLINE and RECALL_ON_*


def _skipped(entry, rel, patterns):
    name = entry.name
    if name.startswith((".", "~$")) or entry.is_symlink():
        return True
    if entry.is_dir(follow_symlinks=False):
        if name.lower() in SKIP_DIRS:
            return True
    elif name.lower() in SKIP_FILES:
        return True
    where = f"{rel}/{name}".lstrip("/")
    return any(fnmatch.fnmatch(name, p) or fnmatch.fnmatch(where, p) for p in patterns)


def _git_ignored(path, names):
    if not names:
        return set()
    try:
        # fsmonitor is off because a repository's own config could name a program to run there.
        run = subprocess.run(["git", "-c", "core.fsmonitor=false", "check-ignore", "-z", "--stdin"], cwd=path,
                             input="\0".join(names).encode("utf-8", "surrogateescape"), capture_output=True)
    except FileNotFoundError:
        return set()
    return set(run.stdout.decode("utf-8", "surrogateescape").split("\0"))


def _sniff(path):
    try:
        with open(path, "rb") as f:
            start = f.read(8192)
    except OSError:
        return "binary"
    if start.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "text"
    return "binary" if b"\0" in start else "text"


def walk(folder):
    """Every folder in the tree, this one first."""
    yield folder
    for below in folder.folders:
        yield from walk(below)
