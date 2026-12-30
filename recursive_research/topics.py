"""Pages that cut across the folders: one per topic, and a glossary.

Each folder's session already gave every file its tags and the terms it explains. So Claude is asked only which tags
belong together, and what to make of a term that several files explain differently. Ordinary code does the rest, and
puts a new file whose tags are known on the right pages without asking."""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import files, readme, writer

MIN_FILES = 5  # with fewer, the folder's own page says it all
TAGS_CHARS, FOLDERS_CHARS = 200_000, 40_000
TERMS_CHARS, TERMS_GROUPS = 60_000, 40
MAX_COMMON = 3  # a second name that more terms than this share, such as "the Company", does not connect them
MAX_PAGE_TERMS = 150
MAX_LINKS = 4
FOLDER = "topics"
GLOSSARY = "glossary"
NOTES = ".descriptions.json"  # for dot-context, which puts them in the pages it writes
VERSION = re.compile(r"(?: ?\((\d+)\)| copy(?: (\d+))?)$")


@dataclass
class Entry:
    path: str  # from the top folder
    target: Path  # what a page links to: the copy in .context where there is one
    description: str
    tags: list = field(default_factory=list)
    terms: list = field(default_factory=list)

    @property
    def family(self):
        """The same for "Resume.docx", "Resume (2).docx" and "Resume copy.docx" in one folder."""
        folder, _, name = self.path.rpartition("/")
        stem, dot, suffix = name.rpartition(".")
        return folder, VERSION.sub("", stem if dot else name), suffix if dot else ""

    @property
    def order(self):
        name = self.path.rpartition("/")[2]
        found = VERSION.search(name.rpartition(".")[0] or name)
        return self.family, int(found[1] or found[2] or 1) if found else 0, self.path


# Topics

def new_tags(old, entries):
    """Tags that no session has placed yet. Without any, the topics stay as they are."""
    return {t for e in entries for t in e.tags} - set(old.get("seen", []))


def topics_prompt(old, entries, notes):
    count = Counter(t for e in entries for t in e.tags)
    named = {}
    for e in entries:
        for tag in e.tags:
            named.setdefault(tag, {})[e.family] = e.path.rpartition("/")[2]
    lines = [f"- {t} ({n}): " + ", ".join(list(named[t].values())[:3]) for t, n in count.most_common()]
    parts = ["TAGS, with how many files have each, and some of those files\n\n" + _fit(lines, TAGS_CHARS)]
    parts.append("FOLDERS\n\n" + _fit([f"- {rel or '(top)'}: {text}" for rel, text in notes.items()], FOLDERS_CHARS))
    if old.get("topics"):
        parts.append("YOUR EARLIER ANSWER (keep its topics and wording wherever they still fit, and place the new tags)"
                     "\n\n" + json.dumps(old["topics"], ensure_ascii=False))
    return "\n\n".join(parts), {t for t, n in count.items() if n > 1}, set(count)


def _fit(lines, limit):
    kept, size = [], 0
    for line in lines:
        size += len(line) + 1
        if size > limit:
            break
        kept.append(line)
    return "\n".join(kept)


def check_topics(answer, wanted, known):
    problems, titles = [], Counter(t["title"].strip().casefold() for t in answer["topics"])
    placed = {tag for t in answer["topics"] for tag in t["tags"]}
    problems += [f'the tag "{t}" is in no topic' for t in sorted(wanted - placed)]
    problems += [f'"{t}" is not one of the tags' for t in sorted(placed - known)]
    problems += [f'more than one topic is called "{t}"' for t, n in titles.items() if n > 1 and t]
    problems += [f'the topic "{t["title"]}" has no title, description or tags' for t in answer["topics"]
                 if not (t["title"].strip() and t["description"].strip() and t["tags"])]
    return problems


def usable(topics, known):
    """What can be used of an answer that still has problems."""
    kept = {}
    for topic in topics:
        title, tags = " ".join(topic["title"].split()), [t for t in topic["tags"] if t in known]
        if title and tags:
            kept.setdefault(title.casefold(), {"title": title, "description": topic["description"], "tags": tags})
    return list(kept.values())


def ask_topics(claude, old, entries, notes):
    prompt, wanted, known = topics_prompt(old, entries, notes)
    answer, problems = writer.converse(claude, prompt, writer.TOPICS, writer.TOPICS_SYSTEM,
                                       lambda a: check_topics(a, wanted, known))
    return {"seen": sorted(known), "topics": usable(answer["topics"], known)}, problems


# Glossary

def groups(entries):
    """The explanations of each term, with those that may be about the same thing together."""
    seen, found = set(), {}
    for e in sorted(entries, key=lambda e: e.order):
        for t in e.terms:
            if (e.family, t["term"].casefold()) in seen:
                continue  # another version of the same file says it too
            seen.add((e.family, t["term"].casefold()))
            found.setdefault((t["term"], t["also"], t["meaning"]), []).append(e)
    shared = {}
    for term, also, _ in found:
        if also:
            shared.setdefault(also.casefold(), set()).add(term.casefold())
    parent = {}

    def top(name):
        while parent.setdefault(name, name) != name:
            name = parent[name]
        return name

    for term, also, _ in found:
        if also and len(shared[also.casefold()]) <= MAX_COMMON:
            parent[top(also.casefold())] = top(term.casefold())
    together = {}
    for words in sorted(found):
        together.setdefault(top(words[0].casefold()), []).append((words, found[words]))
    return list(together.values())


def group_key(group, version):
    return files.digest(json.dumps([version, [words for words, _ in group]], ensure_ascii=False))


def merge(claude, asked):
    """Claude's entries for each group in asked. An entry has the numbers of the explanations it came from."""
    batches, size = [], 0
    for group in asked:
        length = sum(len("".join(words)) + 60 for words, _ in group)
        if not batches or size + length > TERMS_CHARS or len(batches[-1]) >= TERMS_GROUPS:
            batches.append([])
            size = 0
        batches[-1].append(group)
        size += length
    for batch in batches:
        lines, owner = [], []
        for n, group in enumerate(batch):
            lines.append("")
            for (term, also, meaning), where in group:
                lines.append(f"{len(owner)}. {term}{f' (also: {also})' if also else ''}: {meaning} [{where[0].path}]")
                owner.append(n)
        answer, problems = writer.converse(claude, "EXPLANATIONS\n" + "\n".join(lines), writer.TERMS,
                                           writer.TERMS_SYSTEM, lambda a: check_terms(a, owner))
        yield batch, _by_group(answer["entries"], batch, owner), problems


def check_terms(answer, owner):
    used = [n for e in answer["entries"] for n in e["from"]]
    problems = [f"explanation {n} is in no entry" for n in range(len(owner)) if n not in used]
    problems += [f"there is no explanation {n}" for n in sorted(set(used)) if not 0 <= n < len(owner)]
    for e in answer["entries"]:
        if not (e["term"].strip() and e["meaning"].strip() and e["from"]):
            problems.append(f'the entry "{e["term"]}" has no term, meaning or numbers')
        elif len({owner[n] for n in e["from"] if 0 <= n < len(owner)}) > 1:
            problems.append(f'the entry "{e["term"]}" joins explanations from different groups')
    return problems


def _by_group(entries, batch, owner):
    out = []
    for n, group in enumerate(batch):
        first, made, used = owner.index(n), [], set()
        for e in entries:
            numbers = [i for i in e["from"] if 0 <= i < len(owner)]
            if numbers and {owner[i] for i in numbers} == {n} and e["term"].strip() and e["meaning"].strip():
                numbers = sorted({i - first for i in numbers} - used)
                used |= set(numbers)
                if numbers:
                    made.append({"term": e["term"], "also": e["also"], "meaning": e["meaning"], "from": numbers})
        made += [plain_entry(words, i) for i, (words, _) in enumerate(group) if i not in used]
        out.append(made)
    return out


def plain_entry(words, number=0):
    term, also, meaning = words
    return {"term": term, "also": [also] if also else [], "meaning": meaning, "from": [number]}


# Pages

def slug(title, used):
    base = re.sub(r"[^\w]+", "-", title.casefold()).strip("-_")[:60].strip("-") or "topic"
    base = f"{base}-topic" if base in ("index", "readme", "log") else base
    name, n = base, 2
    while name in used:
        name, n = f"{base}-{n}", n + 1
    used.add(name)
    return f"{name}.md"


def topic_pages(place, topics, entries):
    """The text of each page in the topics folder, and a line about each topic."""
    pages, listed, used, covered = {}, [], set(), set()
    for topic in topics:
        inside = [e for e in entries if set(e.tags) & set(topic["tags"])]
        if not inside:
            continue
        covered |= {e.path for e in inside}
        path = place / FOLDER / slug(topic["title"], used)
        out = [f"# {readme.plain(topic['title'])}", "", readme.plain(topic["description"]), ""]
        under = {}
        for e in inside:
            under.setdefault(next(t for t in topic["tags"] if t in e.tags), []).append(e)
        for tag in topic["tags"]:
            if tag in under:
                out += [f"## {readme.plain(tag)}", "", *_lines(under[tag], path), ""]
        tags = [t for t in topic["tags"] if t in under or any(t in e.tags for e in inside)]
        pages[path] = _page("Topic", topic["title"], topic["description"], out, tags)
        listed.append({"title": topic["title"], "description": topic["description"], "path": path,
                       "files": len(inside), "tags": tags})
    rest = [e for e in entries if e.path not in covered]
    if listed:
        index = place / FOLDER / "index.md"
        out = ["# Topics", ""]
        out += [f"* [{readme.label(t['title'])}]({readme.href(t['path'], index.parent)}) - {readme.plain(t['description'])} "
                f"({t['files']} files: {readme.plain(', '.join(t['tags'][:12]))})" for t in listed] + [""]
        if rest:
            out += ["# In no topic", "", *_lines(rest, index), ""]
        pages[index] = "\n".join([*out, f"{readme.COPY} -->", ""])
    return pages, listed


def _lines(entries, page):
    """One line per file. Versions of a file share one, so that ten of them do not hide the rest."""
    families = {}
    for e in sorted(entries, key=lambda e: e.order):
        families.setdefault(e.family, []).append(e)
    for first, *others in families.values():
        line = f"* {_link(first, page)} - {readme.plain(first.description)}"
        if others:
            line = line.rstrip(".") + f". Also here, with the same name: {', '.join(_link(e, page, True) for e in others)}."
        yield line


def _link(entry, page, short=False):
    name = entry.path.rpartition("/")[2] if short else entry.path
    if short and (found := VERSION.search(name.rpartition(".")[0])):
        name = found[0].strip()
    return f"[{readme.label(name)}]({readme.href(entry.target, page.parent)})"


def glossary_pages(place, terms):
    """terms: pairs of an entry and the files it came from."""
    if not terms:
        return {}
    main = place / f"{GLOSSARY}.md"
    own = {e["term"].casefold() for e, _ in terms}
    rows = [(e["term"], e, where) for e, where in terms]
    rows += [(also, e, None) for e, _ in terms for also in dict.fromkeys(e["also"]) if also.casefold() not in own]
    letters = {}
    for name, e, where in sorted(rows, key=lambda r: (r[0].casefold(), r[1]["meaning"])):
        first = name.lstrip("\"'“‘(").upper()[:1]
        letters.setdefault(first if first.isalpha() else "0-9", []).append((name, e, where))
    about = "Terms, names and abbreviations in these files, and where each is explained."
    if len(rows) <= MAX_PAGE_TERMS:
        out = ["# Glossary", ""]
        for letter, some in letters.items():
            out += [f"## {letter}", "", *(_term(*row, main) for row in some), ""]
        return {main: _page("Glossary", "Glossary", about, out)}
    pages, out = {}, ["# Glossary", "", "Each letter has its own page. These are the terms on them.", ""]
    for letter, some in letters.items():
        path = place / GLOSSARY / f"{letter.casefold()}.md"
        names = ", ".join(dict.fromkeys(readme.plain(row[0]) for row in some))
        out.append(f"* [{letter}]({readme.href(path, main.parent)}) - {names}")
        text = [f"# Glossary: {letter}", "", *(_term(*row, path) for row in some), ""]
        pages[path] = _page("Glossary", f"Glossary: {letter}", f"Terms that start with {letter}.", text)
    return {main: _page("Glossary", "Glossary", about, [*out, ""]), **pages}


def _term(name, entry, where, page):
    if where is None:
        return f"* **{readme.plain(name)}**: see {readme.plain(entry['term'])}."
    also = list({a.casefold(): readme.plain(a) for a in entry["also"] if a.casefold() != name.casefold()}.values())
    more = f" and {len(where) - MAX_LINKS} more" if len(where) > MAX_LINKS else ""
    meaning = readme.plain(entry["meaning"]).rstrip(".")
    others = f" (also {', '.join(also)})" if also else ""
    return (f"* **{readme.plain(name)}**{others}: {meaning}. "
            f"From {', '.join(_link(e, page) for e in where[:MAX_LINKS])}{more}.")


def _page(kind, title, description, body, tags=()):
    front = readme.front(kind, title, description)
    if tags:
        front.insert(-2, f"tags: {json.dumps(list(tags), ensure_ascii=False)}")
    return "\n".join([*front, *body, f"{readme.COPY} -->", ""])
