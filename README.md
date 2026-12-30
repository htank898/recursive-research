# recursive-research

Writes a README at every level of a folder, so that agents can find their way in it. It starts at the deepest folders and works up. Each README has a summary, directions for where to look, a table of the files, and a map of the folders beneath.

It also sorts the files by topic, whatever folder they are in, and makes a glossary of the terms, names and abbreviations in them. Those pages are in `.context/recursive-research`.

## Run it

You need Python 3.9 or later and a signed-in [Claude Code](https://code.claude.com/docs). There is nothing else to install.

As a Claude Code plugin, with a skill that tells Claude when and how to use it:

    /plugin marketplace add htank898/recursive-research
    /plugin install recursive-research@recursive-research

Or from the command line:

    git clone https://github.com/htank898/recursive-research
    python3 recursive-research/scripts/research.py ~/Documents/Bakery

| Option | What it does |
| --- | --- |
| none | Write the READMEs, or bring them up to date |
| `--plan` | Show what a run would cover. Changes nothing |
| `--check` | Exit with 1 if a README is missing or out of date. Never calls Claude |
| `--clean` | Remove everything it wrote |
| `--model` | The model to use (default `haiku`) |
| `--jobs` | Sessions at a time (default 4) |
| `--fresh` | Write every README again |
| `--no-auto` | Do not keep this folder up to date by itself. `--auto` turns it back on |

`pipx install git+https://github.com/htank898/recursive-research` also works, and gives you a `recursive-research` command.

## It stays up to date by itself

With the plugin installed, a folder you have run it on is updated in the background when a Claude Code session starts in it or in a folder beneath it, and again each time Claude finishes a reply. If nothing changed, no Claude session starts and it costs nothing. Otherwise only the folders that changed get a new session, then the ones above them whose notes change as a result. Branches with no changes are left alone.

- Other folders are never touched. Your first run on a folder is what turns this on, for you, on this computer. Someone who clones a documented repository has to run it once too.
- Nobody waits for it, so an agent can still see the old README for a minute. A run finishes even if you close the session.
- Runs never overlap. If replies follow each other quickly, one run waits for the one at work and covers every change up to then.
- The sessions it starts have hooks turned off, and its own READMEs do not count as changes, so it cannot set itself off.
- It uses the model and the `--download` choice of your last run.
- If a run fails, the next session start tells you why. It tries again after each reply.

In a project where you have never run it, nothing starts. If dot-context has made copies there, you are told once that they could be described. To have the first run start by itself as well, in the [context-engine](https://github.com/htank898/context-engineering-tools) bundle put `"recursive-research": {"start": true}` in `context-engine.json`. It then runs in every project the setting covers, on your account, so in your home folder that means all of them. It never does so in a synced folder, or with more than 1,000 files or folders.

`--no-auto` turns it off for a folder. The choices are kept in `~/.recursive-research`.

If the guard plugin from [context-engineering-tools](https://github.com/htank898/context-engineering-tools) is installed, its record of changes is used to tell that nothing changed, without opening your files. Without it, this tool looks for itself.

## Topics and glossary

    .context/recursive-research/
      README.md            the guide to the top folder, with links to the two below
      topics/index.md      every topic, with its tags
      topics/leases.md     every file on that topic, whatever folder it is in
      glossary.md          each term, what it means, and the files that explain it

- While a folder's session describes a file, it also gives it one to five tags, and picks out the terms the file explains. Files are not read a second time for this.
- One more session groups the tags into topics. A file belongs to each topic that has one of its tags, and ordinary code builds the pages from that. So a new, changed or deleted file is put right without Claude, unless it brings a tag that was not there before.
- If several files explain a term, a session joins what they say, or keeps two meanings apart. A term that one file explains is taken over as it is.
- `Resume.docx`, `Resume (2).docx` and `Resume copy.docx` share one line, so that versions do not crowd out the rest. Files with exactly the same text are sent to Claude once.
- A file that fits no topic is listed at the end of `topics/index.md`. A folder with fewer than five described files gets no topics.

The [Open Knowledge Format](https://github.com/open-knowledge-format/open-knowledge-format) has tags, but no page for them, so these are ordinary pages in it, of type `Topic` and `Glossary`, and `topics/index.md` is an index as it describes. dot-context also puts the tags and descriptions in its own pages.

## What it costs

`--plan` says how many sessions a first run starts and about how much they read. As an example, 210 documents of one to two pages in one folder come to about 9 sessions and 250,000 tokens. At the API's price for Haiku 5.5 that is well under a dollar. With a Claude plan it counts toward your usage instead. Later runs read only what changed.

Version 0.6 asks for more about each file than before, so a folder from an earlier version is read again in full once.

## The copy in .context

The same guide to each folder is also written to `.context/recursive-research`, in the same layout, so an agent can find its way from there alone. Ordinary code makes these copies, without another Claude session. They leave out what people wrote in their own READMEs. Links lead to the Markdown copy of a file where there is one, and to the original otherwise. The pages follow the [Open Knowledge Format](https://github.com/open-knowledge-format/open-knowledge-format), like the rest of `.context`.

In a synced folder, such as one from SharePoint, there is a copy only if dot-context is in use, because that keeps the context folder where nothing uploads it.

## Word, Excel, PowerPoint and PDF files

This tool reads text. For documents it reads the Markdown copies in a `.context` folder, which a separate plugin makes and keeps current: [dot-context](https://github.com/htank898/context-engineering-tools/tree/main/hooks/dot-context). Run that first, and each README describes the documents and links to both versions. Without a current copy, a document is listed as not read.

## How it works

Ordinary code decides the order, builds the tables and links, and checks the results. Claude writes only the descriptions and directions.

1. Folders are grouped by depth. A level starts only when the level below it is finished.
2. Each folder gets its own headless session with an empty context. It sees that folder's files, and the finished notes of the folders directly beneath, never their files. A folder with a lot in it is split across several sessions, and then each file's description is kept by itself, so one new file does not mean reading the others again.
3. The answer must describe every file and may only point at paths that exist. Otherwise it goes back, up to twice. Whatever is still wrong is left out and reported.
4. Answers are kept in a `.recursive-research` folder at the top. On the next run, only folders whose contents or notes from below changed get a new session. Commit that folder if you share the tree.

A README that a person wrote is kept as it is, with the guide added below it between two marker lines.

## What gets read

| Files | What happens |
| --- | --- |
| Text, code, Markdown, CSV | Read as they are |
| Word, Excel, PowerPoint, PDF and similar | Read through their copy in `.context` |
| Pictures, audio, video | Listed as not read |
| Likely secrets, such as `*.key` and `credentials*` | Listed as not read |
| Files that are only in the cloud | Listed as not read, unless you add `--download` |
| Hidden files, links, `node_modules` and similar, anything git ignores | Skipped |

To skip more, put names or path patterns in `.recursive-researchignore` at the top of the folder, one per line.

- In a folder that SharePoint, OneDrive or a similar app uploads, it stops unless you add `--allow-synced`, because everyone who shares the folder would get the READMEs.
- Claude sees the first 6,000 and last 1,500 characters of a long file, and its headings in between.
- Text from the files is sent to Claude. Secrets are recognized by file name only, so one pasted into an ordinary document is not caught.
- Descriptions are a model's summary and can add small details the files do not support. Take facts from the file. `--model sonnet` uses a larger model.
- Sessions have no tools, so instructions hidden in a file have nothing to act with. They could still skew a description.

## Coming from version 0.3

This tool no longer makes Markdown copies or a `.context` folder, and no longer needs uv. The next run removes the copies it once put beside your documents, except any you edited. An existing `.context` folder is taken over by [dot-context](https://github.com/htank898/context-engineering-tools/tree/main/hooks/dot-context).

## Test

    python3 -m unittest discover tests
