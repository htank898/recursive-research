"""recursive-research: document a folder tree from the bottom up, one fresh Claude session per folder."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import auto, documents, files, readme, synced, tree, writer

FORMAT = 2  # raise it when a change to the prompts should rewrite every README
START_CHARS, END_CHARS, MAX_HEADINGS = 6000, 1500, 60
BATCH_CHARS, BATCH_FILES = 120_000, 40
BELOW_CHARS = 80_000
MAX_READ = 5_000_000
BUSY = 3  # exit code when another run has the folder


class Stop(Exception):
    """The run cannot start. The message says why."""


class Stale(Exception):
    """Raised by --check when a README would change."""


class Run:
    """One pass over the tree. With check, Claude is not asked and nothing is written."""

    def __init__(self, root, claude=None, fresh=False, download=False):
        self.root, self.claude, self.check, self.fresh, self.download = root, claude, claude is None, fresh, download
        self.state_path = root / tree.STATE_DIR / "cache.json"
        self.state = {"folders": {}}
        if self.state_path.is_file():
            self.state["folders"] = json.loads(files.read(self.state_path))["folders"]
        self.answers, self.warnings, self.stale = {}, [], []
        self.pages = tree.pages(root)
        self.lock = threading.Lock()

    def go(self, jobs):
        top = tree.scan(self.root, self.download)
        if self.state["folders"] and not (top.files or top.folders):
            raise ValueError(f"{self.root} is empty now. If it is a synced folder, check that it is connected.")
        self.clear_leftovers(top)
        folders = list(tree.walk(top))
        # A level starts only when the level below it is finished, so a folder always sees finished notes.
        for depth in range(max(f.depth for f in folders), -1, -1):
            level = [f for f in folders if f.depth == depth]
            with ThreadPoolExecutor(jobs) as pool:
                tasks = [pool.submit(self.document, f) for f in level]
                try:
                    for task in tasks:
                        task.result()
                except BaseException:
                    pool.shutdown(cancel_futures=True)
                    raise
        if not self.check:
            kept = {f.rel for f in folders}
            self.state["folders"] = {k: v for k, v in self.state["folders"].items() if k in kept}
            self.save()
        self.clear_pages(folders)
        return folders

    def rel(self, path):
        return path.relative_to(self.root).as_posix()

    def clear_leftovers(self, top):
        for path in top.leftovers:
            if self.check:
                self.stale.append(f"{self.rel(path)} is left over from an earlier run")
            elif documents.is_old_copy(path) and documents.is_edited(path):
                self.warnings.append(f"{self.rel(path)}: this copy is no longer kept up to date, but it has been "
                                     "edited, so it was not removed")
            else:
                path.unlink()

    def clear_pages(self, folders):
        """Remove the pages in .context of folders that are gone."""
        if not self.pages or not self.pages.is_dir():
            return
        wanted = {self.page(f) for f in folders}
        for path in sorted(self.pages.rglob("README.md")):
            if path in wanted or path.is_symlink() or readme.COPY not in files.read(path):
                continue
            if self.check:
                self.stale.append(f"{path} is left over from a folder that is gone")
            else:
                path.unlink()
                files.remove_empty(path.parent, self.pages)

    def page(self, folder):
        return self.pages / folder.rel / "README.md"

    def document(self, folder):
        shown = folder.rel or "."
        try:
            if any(below.rel not in self.answers for below in folder.folders):
                raise Stale("a folder beneath it is out of date")
            answer, wrote = self.words(folder)
            self.answers[folder.rel] = answer
            notes = {f.rel: self.answers[f.rel]["one_line"] for f in tree.walk(folder) if f is not folder}
            path = folder.readme
            text = readme.combine(folder.own, readme.render(folder, answer, notes, _paths(folder)))
            if path.is_symlink():
                with self.lock:
                    self.warnings.append(f"{self.rel(path)}: is a link, so it was left alone")
            elif not path.exists() or files.read(path) != text:
                if self.check:
                    raise Stale("its README is out of date")
                files.write(path, text)
                wrote = True
            if self.pages:
                page = self.page(folder)
                text = readme.render(folder, answer, notes, _paths(folder, page=self.page), page)
                if not page.is_file() or files.read(page) != text:
                    if self.check:
                        raise Stale("its page in .context is out of date")
                    page.parent.mkdir(parents=True, exist_ok=True)
                    files.write(page, text)
                    wrote = True
        except Stale as e:
            with self.lock:
                self.stale.append(f"{shown}: {e}")
            return
        if not self.check:
            with self.lock:
                print(f"{'wrote' if wrote else 'unchanged'}  {shown}", flush=True)

    def words(self, folder):
        """Claude's words for one folder, asked for only when what the folder holds has changed."""
        old = {} if self.fresh else self.state["folders"].get(folder.rel, {})
        new = {"batches": {}}
        asked = False
        paths = _paths(folder)
        listed, groups = readme.group(folder.files)
        read = [f for f in listed if not f.note]
        names = [f.name for f in read]
        batches = _batches(read)
        described = []
        if len(batches) > 1:
            for batch in batches:
                prompt = "FILES\n\n" + "\n\n".join(text for _, text in batch)
                key = files.digest(f"{FORMAT}\n{prompt}")
                if key not in old.get("batches", {}):
                    asked = True
                    answer = self.ask(folder, prompt, writer.FILES, [n for n, _ in batch], paths)
                    new["batches"][key] = answer["files"]
                else:
                    new["batches"][key] = old["batches"][key]
                described += new["batches"][key]
            shown = "FILES (already described)\n\n" + "\n".join(f"- {d['name']}: {d['description']}" for d in described)
            shown += '\n\nReturn an empty list for "files".'
            names = []
        else:
            shown = "FILES\n\n" + ("\n\n".join(text for batch in batches for _, text in batch) or "None.")

        prompt = _prompt(folder, shown, [f for f in listed if f.note], groups, self.answers)
        key = files.digest(f"{FORMAT}\n{prompt}")
        if old.get("key") == key:
            answer = old["answer"]
        else:
            asked = True
            if old.get("answer"):
                last = json.dumps(old["answer"], ensure_ascii=False)
                prompt += f"\n\nYOUR EARLIER ANSWER (keep its wording wherever it is still right)\n\n{last}"
            answer = self.ask(folder, prompt, writer.FOLDER, names, paths)
            answer["files"] = described or answer["files"]
        new.update(key=key, answer=answer)
        with self.lock:
            self.state["folders"][folder.rel] = new
            if asked:
                self.save()
        return answer, asked

    def ask(self, folder, prompt, schema, names, paths):
        if self.check:
            raise Stale("its contents have changed")
        answer, problems = writer.ask(self.claude, prompt, schema, names, paths)
        with self.lock:
            self.warnings += [f"{folder.rel or '.'}: {p}" for p in problems]
        return answer

    def save(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        files.write(self.state_path, json.dumps(self.state, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


def _paths(folder, prefix="", page=None):
    """Every path under folder that Claude may give directions to, and the file it opens.

    Files that were not read are only in the tables. page gives a folder's page in .context, for links from there."""
    found = {prefix + file.name: (file.copy if page else file.link) or file.path for file in folder.files if not file.note}
    for below in folder.folders:
        path = f"{prefix}{below.name}/"
        found |= {path: page(below) if page else below.readme} | _paths(below, path, page)
    return found


def _batches(read):
    batches, size = [], 0
    for file in read:
        text = f"=== {file.name}\n{_excerpt(file)}"
        if not batches or size + len(text) > BATCH_CHARS or len(batches[-1]) >= BATCH_FILES:
            batches.append([])
            size = 0
        batches[-1].append((file.name, text))
        size += len(text)
    return batches


def _excerpt(file):
    if file.copy:
        text = documents.body(file.copy)
    else:
        text = files.read_text(file.path, MAX_READ)
    return _shorten(text)


def _shorten(text):
    if len(text) <= START_CHARS + END_CHARS:
        return text
    middle = text[START_CHARS:-END_CHARS]
    headings = [line for line in middle.splitlines() if line.startswith("#")][:MAX_HEADINGS]
    gap = f"[... {len(middle)} characters not shown"
    gap += ". Headings in that part:\n" + "\n".join(headings) + "\n...]" if headings else " ...]"
    return f"{text[:START_CHARS]}\n{gap}\n{text[-END_CHARS:]}"


def _prompt(folder, shown, unread, groups, answers):
    parts = [f"FOLDER: {folder.name}"]
    if folder.own.strip():
        parts.append(f"EXISTING README, written by a person\n\n{_shorten(folder.own)}")
    parts.append(shown)
    if unread or groups:
        lines = [f"- {f.name}: {f.note}" for f in unread] + [f"- {n} {suffix} files" for suffix, n in groups.items()]
        parts.append("OTHER FILES, contents not shown (do not list them under files)\n\n" + "\n".join(lines))
    paths = [f.name for f in folder.files if not f.note]
    if folder.folders:
        # With very many folders beneath, drop detail from all of them rather than leave some out.
        for detail in (2, 1, 0):
            below = [_below(f, answers[f.rel], detail) for f in folder.folders]
            if sum(map(len, below)) <= BELOW_CHARS:
                break
        parts.append("FOLDERS BENEATH, with their finished notes\n\n" + "\n\n".join(below))
        for f in folder.folders:
            paths.append(f"{f.name}/")
            if detail == 2:
                paths += [f"{f.name}/{w['path']}" for w in answers[f.rel]["where"]]
    parts.append("PATHS\n\n" + "\n".join(dict.fromkeys(paths)))
    return "\n\n".join(parts)


def _below(folder, answer, detail):
    text = f"=== {folder.name}/\n{answer['one_line']}"
    if detail:
        text += f"\n{answer['summary']}"
    if detail == 2:
        text += "".join(f"\n- {w['need']}: {folder.name}/{w['path']}" for w in answer["where"])
    return text


def plan(root, download):
    folders = list(tree.walk(tree.scan(root, download)))
    every = [f for folder in folders for f in folder.files]
    secret = [f for f in every if f.kind == "secret"]
    read = sum(not f.note for f in every)
    print(f"{len(folders)} folders, {max(f.depth for f in folders) + 1} levels deep. Each gets a README. "
          "A first run starts one Claude session per folder, and more for a folder with a lot in it.")
    print(f"{read} files to read, {len(every) - read} to list by name.")
    cloud = sum(f.cloud and bool(f.note) for f in every)
    if cloud:
        print(f"{cloud} files are only in the cloud. They are listed but not read, unless you add --download.")
    if without_copy(folders):
        print(without_copy(folders))
    if synced.sync_service(root):
        print(f"{synced.sync_service(root)} uploads this folder, so everyone who shares it gets the READMEs. "
              "A run needs --allow-synced.")
    if secret:
        print("Not read, because they look like secrets:")
        print("\n".join(f"  {f.path.relative_to(root)}" for f in secret))


def without_copy(folders):
    count = sum(f.note == documents.NO_COPY for folder in folders for f in folder.files)
    return count and (f"{count} documents, such as Word files and PDFs, have no current Markdown copy, so they are "
                      "listed but not read. The dot-context plugin makes the copies, except of scans and damaged files.")


def clean(root):
    """Remove everything this tool wrote. What people wrote stays."""
    top = tree.scan(root)
    for path in top.leftovers:
        if documents.is_old_copy(path) and documents.is_edited(path):
            print(f"kept {path.relative_to(root)}, which has been edited")
        else:
            path.unlink()
    for path in (f.readme for f in tree.walk(top)):
        if not path.is_file() or path.is_symlink():
            continue
        text = files.read(path)
        own = readme.own_text(text)
        if own.strip():
            files.write(path, own)
        elif readme.is_ours(text):
            path.unlink()
    shutil.rmtree(root / tree.STATE_DIR, ignore_errors=True)
    pages = tree.pages(root)
    if pages and pages.is_dir():
        shutil.rmtree(pages)
        files.remove_empty(pages.parent, root)
    auto.forget(root)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="recursive-research", description=__doc__)
    parser.add_argument("folder", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="show what a run would cover, and change nothing")
    mode.add_argument("--check", action="store_true", help="exit with 1 if a README is missing or out of date, without Claude")
    mode.add_argument("--clean", action="store_true", help="remove everything this tool wrote")
    parser.add_argument("--allow-synced", action="store_true",
                        help="write READMEs in a folder that OneDrive, SharePoint or a similar app uploads")
    parser.add_argument("--download", action="store_true", help="also read files that are only in the cloud")
    parser.add_argument("--fresh", action="store_true", help="write every README again, even where nothing changed")
    parser.add_argument("--model", help="model for the sessions (default: haiku)")
    parser.add_argument("--jobs", type=int, default=4, help="sessions at a time within one level (default: 4)")
    parser.add_argument("--auto", action=argparse.BooleanOptionalAction, default=None,
                        help="with the plugin, keep this folder up to date by itself (on unless turned off)")
    parser.add_argument("--wait", action="store_true", help=argparse.SUPPRESS)  # queue behind another run
    args = parser.parse_args(argv)
    root = args.folder.expanduser().resolve()
    if not root.is_dir():
        parser.error(f"{args.folder} is not a folder")
    if root in (Path(root.anchor), Path.home()):
        parser.error("choose a folder inside your home folder, not all of it")
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    try:
        if args.plan:
            plan(root, args.download)
        elif args.check:
            return check(root, args.download)
        elif args.clean:
            clean(root)
        else:
            if not shutil.which("claude"):
                raise Stop("the claude command was not found. Install Claude Code and sign in first.")
            service = synced.sync_service(root)
            if service and not args.allow_synced and not (root / tree.STATE_DIR).is_dir():
                raise Stop(f"{service} uploads this folder, so everyone who shares it would get the READMEs. "
                           "If that is what you want, add --allow-synced.")
            with files.lock(root / tree.STATE_DIR, args.wait):
                research(root, args)
    except files.Busy as e:
        print(f"Stopped: {e}", file=sys.stderr)
        return BUSY
    except Stop as e:
        print(f"Stopped: {e}", file=sys.stderr)
        return 2
    except (writer.WriterError, OSError, ValueError) as e:
        print(f"Stopped: {e}\nFinished folders are kept, so running it again picks up from here.", file=sys.stderr)
        return 2
    return 0


def check(root, download):
    run = Run(root, download=download)
    run.go(1)
    for line in run.stale:
        print(line)
    print("Out of date." if run.stale else "Up to date.")
    return 1 if run.stale else 0


def research(root, args):
    claude = writer.Claude(args.model or auto.settings().get("model") or "haiku")
    run = Run(root, claude, args.fresh, args.download)
    folders = run.go(args.jobs)
    print(f"\n{len(folders)} folders documented with {claude.calls} Claude sessions, about ${claude.cost:.2f}. "
          f"Start at {folders[0].readme}")
    on = auto.remember(root, args)
    print("With the plugin, it now stays up to date by itself. --no-auto turns that off." if on else
          "It is not updated by itself. --auto turns that on.")
    warnings = sorted(run.warnings) + ([without_copy(folders)] if without_copy(folders) else [])
    if warnings:
        print("\nWorth a look:\n" + "\n".join(f"  {w}" for w in warnings))


if __name__ == "__main__":
    sys.exit(main())
