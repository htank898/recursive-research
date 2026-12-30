# recursive-research

Writes a README at every level of a folder, so that agents can find their way in it. It starts at the deepest folders and works up. Each README has a summary, directions for where to look, a table of the files, and a map of the folders beneath.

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

`pipx install git+https://github.com/htank898/recursive-research` also works, and gives you a `recursive-research` command.

## Word, Excel, PowerPoint and PDF files

This tool reads text. For documents it reads the Markdown copies in a `.context` folder, which a separate plugin makes and keeps current: [dot-context](https://github.com/htank898/context-engineering-tools/tree/main/plugins/dot-context). Run that first, and each README describes the documents and links to both versions. Without a current copy, a document is listed as not read.

## How it works

Ordinary code decides the order, builds the tables and links, and checks the results. Claude writes only the descriptions and directions.

1. Folders are grouped by depth. A level starts only when the level below it is finished.
2. Each folder gets its own headless session with an empty context. It sees that folder's files, and the finished notes of the folders directly beneath, never their files. A folder with a lot in it is split across several sessions.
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

This tool no longer makes Markdown copies or a `.context` folder, and no longer needs uv. The next run removes the copies it once put beside your documents, except any you edited. An existing `.context` folder is taken over by [dot-context](https://github.com/htank898/context-engineering-tools/tree/main/plugins/dot-context).

## Test

    python3 -m unittest discover tests
