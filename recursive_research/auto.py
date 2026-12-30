"""Bring a folder's READMEs up to date by itself: when a Claude Code session starts in it, and after each reply.

Only for folders that the command has been run on, on this computer. Each has a small file in ~/.recursive-research.
With the "start" setting, the first run in a project starts by itself too."""
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import documents, files, synced, tree

OWN_SESSION = "RECURSIVE_RESEARCH_SESSION"  # set in the sessions this tool starts, so that they never start a run
COPY_SECONDS = 90  # how long to wait for dot-context to convert a new document
GUARD_SECONDS = 5  # how long to wait for guard to finish looking
MAX_FIRST = 1000  # with more files or folders than this, the first run is always for a person to start
TELL_FROM = 10  # with fewer documents, there is no need to say that they could be described
BUNDLE_SECONDS = 120  # in the context-engine bundle guard looks first, and documents are converted before this starts


def settings():
    """This tool's section of the settings that the context-engine bundle passes on: "auto", "start" and "model"."""
    return json.loads(os.environ.get("CONTEXT_ENGINE_SETTINGS") or "{}")


def _file(root):
    return Path.home().resolve() / tree.STATE_DIR / f"{root.name}-{files.digest(str(root))[:8]}.json"


def _load(root):
    path = _file(root)
    return json.loads(files.read(path)) if path.is_file() else None


def _save(root, entry):
    path = _file(root)
    path.parent.mkdir(exist_ok=True)
    files.write(path, json.dumps(entry, indent=1) + "\n")


def remember(root, args):
    """After a finished run, keep its options for the automatic ones. Returns whether those are on."""
    on = args.auto if args.auto is not None else (_load(root) or {}).get("auto", True)
    _save(root, {"folder": str(root), "auto": on, "model": args.model, "download": args.download, "problem": ""})
    return on


def forget(root):
    _file(root).unlink(missing_ok=True)
    _told(root).unlink(missing_ok=True)


def _told(root):
    return _file(root).with_suffix(".told")


def hook(event):
    """Start a run in the background and return at once, so that nobody waits for it."""
    if os.environ.get(OWN_SESSION) or not settings().get("auto", True):
        return
    here = Path(event["cwd"]).resolve()
    for root in reversed((here, *here.parents)):  # the outermost folder covers the ones inside it
        entry = _load(root)
        # Without the saved answers this would be a full first run, which is for a person to start.
        if entry and entry["auto"] and (root / tree.STATE_DIR / "cache.json").is_file():
            break
    else:
        if event["hook_event_name"] == "SessionStart":
            first(here)
        return
    start(root)
    if entry["problem"] and event["hook_event_name"] == "SessionStart":
        say(f"recursive-research could not update the READMEs in {root} last time, and is trying again. {entry['problem']}")


def first(here):
    """A project that was never described: start that if the settings say so, and otherwise say once that it is possible."""
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or here).resolve()
    if root in (Path(root.anchor), Path.home()) or root in Path.home().parents or synced.sync_service(root):
        return
    entry, context = _load(root), documents.context(root)
    if entry and not entry["auto"]:
        return
    if settings().get("start") is True:
        if entry and entry["problem"]:
            say(f"recursive-research could not describe {root} last time, and is trying again. {entry['problem']}")
        elif not entry:
            say(f"recursive-research is describing every folder in {root} for the first time, in the background. It writes a "
                "README in each folder, sends text from the files to Claude and uses your account. To stop that, take "
                '"start" out of context-engine.json.')
            _save(root, {"folder": str(root), "auto": True, "model": None, "download": False, "problem": ""})
        start(root)
    elif not entry and context and context.root == root and len(context.seen) >= TELL_FROM and not _told(root).exists():
        _told(root).parent.mkdir(exist_ok=True)
        files.write(_told(root), "")
        say(f"The files in {root} have copies in {context.out}, but nothing describes them yet or sorts them by topic. To have "
            "that done, ask Claude to run recursive-research. It uses your account, so it does not start by itself.")


def say(text):
    print(json.dumps({"systemMessage": text}))


def start(root):
    # Its own process group, so that it finishes even if the session is closed first.
    apart = {"creationflags": 0x208} if sys.platform == "win32" else {"start_new_session": True}
    subprocess.Popen([sys.executable, os.path.abspath(sys.argv[0]), str(root), str(time.time())], cwd=root,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **apart)


def run(root, started):
    """The background part. A problem is kept, and shown when the next session starts."""
    from . import cli
    entry, seen = _load(root), None
    command = [str(root), "--wait", *(["--model", entry["model"]] if entry["model"] else []),
               *(["--download"] if entry["download"] else [])]
    out = io.StringIO()
    try:
        seen = _guard(root, started)
        if seen:
            seen.append(cli.FORMAT)
            if seen == entry.get("guard"):
                return
        _wait_for_copies(root, started)
        if not (root / tree.STATE_DIR / "cache.json").is_file():
            folders = list(tree.walk(tree.scan(root)))
            if max(len(folders), sum(not f.note for folder in folders for f in folder.files)) > MAX_FIRST:
                raise ValueError(f"It has more than {MAX_FIRST} files or folders, so the first run is yours to start.")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(out):
            code = cli.main(command)
    except Exception as e:
        code = 1
        out.write(f"{type(e).__name__}: {e}")
    if code == 0:
        _save(root, {**_load(root), "guard": seen})
    elif code != cli.BUSY:
        _save(root, {**entry, "problem": out.getvalue().strip()})


def _guard(root, started):
    """What the guard plugin's record of this folder says now: its id and revision. None if it cannot be relied on.

    The revision goes up when any file in the project changes, so the same one as last time means there is nothing to do."""
    context = documents.context(root)
    if context and not context.near:
        return None  # the copies are outside the project, where guard does not look
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    records = [config / "guard/projects" / f"{hashlib.sha256(str(p).encode()).hexdigest()[:16]}.json"
               for p in (root, *root.parents)]
    record = next((r for r in records if r.is_file()), None)
    earliest = int(started) - (BUNDLE_SECONDS if os.environ.get("CONTEXT_ENGINE") else 0)
    while record and time.time() < started + GUARD_SECONDS:
        with contextlib.suppress(OSError, ValueError, KeyError):
            found = json.loads(files.read(record))
            if found["version"] == 1 and found["updated"] >= earliest:
                return [found["id"], found["revision"]]
        time.sleep(0.2)
    return None


def _wait_for_copies(root, started):
    """The dot-context plugin converts documents at the same moments. Give it time to finish with new ones."""
    context = documents.context(root)
    if not context or not any(f.note == documents.NO_COPY and f.path.relative_to(context.root).as_posix() not in
                              context.unreadable for folder in tree.walk(tree.scan(root)) for f in folder.files):
        return
    while time.time() < started + COPY_SECONDS:
        if context.cache.is_file() and context.cache.stat().st_mtime >= started:
            break
        time.sleep(0.5)


def main():
    if len(sys.argv) > 1:
        run(Path(sys.argv[1]), float(sys.argv[2]))
    else:
        hook(json.load(sys.stdin))
