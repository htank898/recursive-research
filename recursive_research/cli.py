"""recursive-research: document a folder tree from the bottom up, one fresh Claude session per folder, and sort it by topic."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import auto, documents, files, readme, synced, topics, tree, writer

FORMAT = 3  # raise it when a change to the prompts should rewrite every README
START_CHARS, END_CHARS, MAX_HEADINGS = 6000, 1500, 60
BATCH_CHARS, BATCH_FILES = 120_000, 40
BELOW_CHARS = 80_000
MAX_READ = 5_000_000
MAX_TAGS_SHOWN = 150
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
        self.state = {"folders": {}, "topics": {}, "glossary": {}}
        if self.state_path.is_file():
            self.state |= json.loads(files.read(self.state_path))
        self.answers, self.warnings, self.stale = {}, [], []
        self.pages = tree.pages(root)
        self.tags = Counter(t for f in self.state["folders"].values() for d in f["answer"]["files"] for t in d.get("tags", []))
        self.topics = []
        self.lock = threading.Lock()

    def go(self, jobs):
        top = tree.scan(self.root, self.download)
        if self.state["folders"] and not (top.files or top.folders):
            raise ValueError(f"{self.root} is empty now. If it is a synced folder, check that it is connected.")
        self.clear_leftovers(top)
        folders = self.scanned = list(tree.walk(top))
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
        if self.pages and not self.stale:
            self.across(folders)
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
            if self.pages and folder.rel:  # the top one comes last, because it points to the topics
                page = self.page(folder)
                wrote |= self.write(page, readme.render(folder, answer, notes, _paths(folder, page=self.page), page))
        except Stale as e:
            with self.lock:
                self.stale.append(f"{shown}: {e}")
            return
        if not self.check:
            with self.lock:
                print(f"{'wrote' if wrote else 'unchanged'}  {shown}", flush=True)

    def write(self, page, text):
        """Write a page in .context. Returns whether that was needed."""
        if page.is_file() and files.read(page) == text:
            return False
        if self.check:
            raise Stale("its page in .context is out of date")
        page.parent.mkdir(parents=True, exist_ok=True)
        files.write(page, text)
        return True

    def across(self, folders):
        """The pages that do not belong to one folder: the topics, the glossary and the top page."""
        entries = self.entries(folders)
        notes = {f.rel: self.answers[f.rel]["one_line"] for f in folders}
        try:
            pages, self.topics = topics.topic_pages(self.pages, self.sort(entries, notes), entries)
            pages |= topics.glossary_pages(self.pages, self.explain(entries))
            names = {"Files by topic": self.pages / topics.FOLDER / "index.md", "Glossary": self.pages / f"{topics.GLOSSARY}.md"}
            top, page = folders[0], self.page(folders[0])
            also = [(name, path) for name, path in names.items() if path in pages]
            below = {k: v for k, v in notes.items() if k}
            pages[page] = readme.render(top, self.answers[""], below, _paths(top, page=self.page), page, also)
            for path in self.old_pages():
                if path not in pages:
                    if self.check:
                        raise Stale(f"{path.name} is left over")
                    path.unlink()
                    files.remove_empty(path.parent, self.pages)
            for path, text in pages.items():
                self.write(path, text)
        except Stale as e:
            self.stale.append(f"the topics, glossary or top page: {e}")
            return
        if not self.check:
            self.leave_notes(entries, notes, names["Glossary"] in pages)

    def entries(self, folders):
        found = []
        for folder in folders:
            here = {f.name: f for f in folder.files} | {folder.readme.name: None}
            for said in self.answers[folder.rel]["files"]:
                file = here[said["name"]]
                path = file.path if file else folder.readme
                shown = file.shown if file else tree.shown(self.root, path)
                found.append(topics.Entry(self.rel(path), shown or path, said["description"], said["tags"], said["terms"]))
        return found

    def old_pages(self):
        """The topic and glossary pages of an earlier run."""
        found = [self.pages / f"{topics.GLOSSARY}.md"]
        for name in (topics.FOLDER, topics.GLOSSARY):
            found += sorted((self.pages / name).glob("*.md"))
        return [p for p in found if p.is_file() and not p.is_symlink() and p.name != "README.md" and readme.COPY in files.read(p)]

    def sort(self, entries, notes):
        """The topics. Claude is asked again only when there is a tag that was not there before."""
        if len(entries) < topics.MIN_FILES:
            return []
        old = {} if self.fresh else self.state["topics"]
        if topics.new_tags(old, entries):
            if self.check:
                raise Stale("there are new tags to place")
            self.state["topics"], problems = topics.ask_topics(self.claude, old, entries, notes)
            self.warnings += [f"topics: {p}" for p in problems]
            self.save()
        return self.state["topics"].get("topics", [])

    def explain(self, entries):
        """The glossary's entries, each with the files it came from. Claude is asked only where explanations differ."""
        groups = topics.groups(entries)
        old = {} if self.fresh else self.state["glossary"]
        keys = [topics.group_key(g, FORMAT) for g in groups]
        made = {k: [topics.plain_entry(g[0][0])] if len(g) == 1 else old.get(k) for k, g in zip(keys, groups)}
        asked = [g for k, g in zip(keys, groups) if made[k] is None]
        if asked and self.check:
            raise Stale("there are new terms to explain")
        for batch, answers, problems in topics.merge(self.claude, asked):
            for group, answer in zip(batch, answers):
                key = topics.group_key(group, FORMAT)
                made[key] = self.state["glossary"][key] = answer
            self.warnings += [f"glossary: {p}" for p in problems]
            self.save()
        if not self.check:
            kept = {k: made[k] for k, g in zip(keys, groups) if len(g) > 1}
            if kept != self.state["glossary"]:
                self.state["glossary"] = kept
                self.save()
        return [(e, list({w.path: w for n in e["from"] for w in group[n][1]}.values()))
                for k, group in zip(keys, groups) for e in made[k]]

    def leave_notes(self, entries, notes, glossary):
        """What dot-context can put in the pages and the frontmatter it writes."""
        stamps = {self.rel(f.path): f.stamp for folder in self.scanned for f in folder.files}
        found = {"version": 1, "folders": notes, "glossary": glossary,
                 "files": {e.path: {"stamp": stamps.get(e.path), "description": e.description, "tags": e.tags} for e in entries},
                 "topics": [{**t, "path": t["path"].relative_to(self.pages).as_posix()} for t in self.topics]}
        self.write(self.pages / topics.NOTES, json.dumps(found, ensure_ascii=False, indent=1, sort_keys=True) + "\n")

    def words(self, folder):
        """Claude's words for one folder, asked for only when what the folder holds has changed."""
        old = {} if self.fresh else self.state["folders"].get(folder.rel, {})
        new = {"described": {}}
        asked = False
        paths = _paths(folder)
        listed, groups = readme.group(folder.files)
        read, same = _read(folder, [f for f in listed if not f.note])
        names = [name for name, _ in read]
        described = []
        if len(_batches(read)) > 1:
            # Each file's description is kept by itself, so that one new file does not mean describing all of them again.
            keys = {name: files.digest(f"{FORMAT}\n{text}") for name, text in read}
            new["described"] = {k: old["described"][k] for k in keys.values() if k in old.get("described", {})}
            for batch in _batches([(name, text) for name, text in read if keys[name] not in new["described"]]):
                asked = True
                prompt = "FILES\n\n" + "\n\n".join(text for _, text in batch)
                answer = self.ask(folder, prompt, writer.FILES, [n for n, _ in batch], paths)
                new["described"] |= {keys[f["name"]]: f for f in answer["files"]}
            described = [new["described"][keys[n]] for n in names if keys[n] in new["described"]]
            shown = "FILES (already described)\n\n" + "\n".join(f"- {d['name']}: {d['description']}" for d in described)
            shown += '\n\nReturn an empty list for "files".'
            names = []
        else:
            shown = "FILES\n\n" + ("\n\n".join(text for _, text in read) or "None.")

        prompt = _prompt(folder, shown, [f for f in listed if f.note], same, groups, self.answers)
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
        said = {f["name"]: f for f in answer["files"]}
        copies = [{**said[first], "name": name, "description": f"The same text as {first}. {said[first]['description']}", "terms": []}
                  for name, first in same.items() if first in said]
        return {**answer, "files": answer["files"] + copies}, asked

    def ask(self, folder, prompt, schema, names, paths):
        if self.check:
            raise Stale("its contents have changed")
        with self.lock:
            tags = [t for t, _ in self.tags.most_common(MAX_TAGS_SHOWN)]
        if tags and names:
            prompt += "\n\nTAGS IN USE\n\n" + ", ".join(tags)
        answer, problems = writer.ask(self.claude, prompt, schema, names, paths)
        with self.lock:
            self.tags.update(t for f in answer["files"] for t in f["tags"])
            self.warnings += [f"{folder.rel or '.'}: {p}" for p in problems]
        return answer

    def save(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        files.write(self.state_path, json.dumps(self.state, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


def _paths(folder, prefix="", page=None):
    """Every path under folder that Claude may give directions to, and the file it opens.

    Files that were not read are only in the tables. page gives a folder's page in .context, for links from there."""
    found = {prefix + file.name: (file.shown if page else file.link) or file.path for file in folder.files if not file.note}
    for below in folder.folders:
        path = f"{prefix}{below.name}/"
        found |= {path: page(below) if page else below.readme} | _paths(below, path, page)
    return found


def _read(folder, read):
    """The name and shown text of each file, and which files say the same as another one. Those are not sent again."""
    out, same, first = [], {}, {}
    if folder.own.strip():
        out.append((folder.readme.name, f"=== {folder.readme.name}\n{_shorten(folder.own)}"))
    texts = {f.name: documents.body(f.copy) if f.copy else files.read_text(f.path, MAX_READ) for f in read}
    for file in sorted(read, key=lambda f: (len(f.name), f.name)):  # "Report.docx" stands for "Report (2).docx"
        text = texts[file.name]
        found = first.setdefault((file.path.suffix.lower(), files.digest(text)), file.name)
        if found != file.name and text.strip():
            same[file.name] = found
    out += [(f.name, f"=== {f.name}\n{_shorten(texts[f.name])}") for f in read if f.name not in same]
    return out, dict(sorted(same.items()))


def _batches(read):
    batches, size = [], 0
    for name, text in read:
        if not batches or size + len(text) > BATCH_CHARS or len(batches[-1]) >= BATCH_FILES:
            batches.append([])
            size = 0
        batches[-1].append((name, text))
        size += len(text)
    return batches


def _shorten(text):
    if len(text) <= START_CHARS + END_CHARS:
        return text
    middle = text[START_CHARS:-END_CHARS]
    headings = [line for line in middle.splitlines() if line.startswith("#")][:MAX_HEADINGS]
    gap = f"[... {len(middle)} characters not shown"
    gap += ". Headings in that part:\n" + "\n".join(headings) + "\n...]" if headings else " ...]"
    return f"{text[:START_CHARS]}\n{gap}\n{text[-END_CHARS:]}"


def _prompt(folder, shown, unread, same, groups, answers):
    parts = [f"FOLDER: {folder.name}"]
    if folder.own.strip():
        parts.append(f"A person wrote the {folder.readme.name} here. It is one of the files. Do not contradict it.")
    parts.append(shown)
    if unread or groups:
        lines = [f"- {f.name}: {f.note}" for f in unread] + [f"- {n} {suffix} files" for suffix, n in groups.items()]
        parts.append("OTHER FILES, contents not shown (do not list them under files)\n\n" + "\n".join(lines))
    if same:
        parts.append("SAME TEXT AS ANOTHER FILE (do not list them under files)\n\n" + "\n".join(f"- {a}: {b}" for a, b in same.items()))
    paths = [f.name for f in folder.files if not f.note and f.name not in same]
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
    sessions = tokens = 0
    for folder in folders:
        batches = _batches(_read(folder, [f for f in readme.group(folder.files)[0] if not f.note])[0])
        sessions += len(batches) + 1 if len(batches) > 1 else 1
        tokens += sum(len(text) for batch in batches for _, text in batch) // 4
    print(f"{len(folders)} folders, {max(f.depth for f in folders) + 1} levels deep. Each gets a README, and .context gets "
          f"topic pages and a glossary. A first run starts about {sessions + 2} Claude sessions, which read about "
          f"{tokens + 1500 * sessions:,} tokens. After that, only what changed is read again.")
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
