---
name: recursive-research
description: Write a README at every level of a folder, from the deepest folder up, and sort the files by topic with a glossary, so that agents can find their way. Use when asked to document, map, index or organize a folder, project or database of files, to bring those READMEs up to date, or to find something in a folder that has them.
---

# Recursive research

The command does the work. It walks the folder in a fixed order, starts one fresh headless Claude session per folder, and rolls the notes up to the top. Do not write or edit the READMEs yourself.

    python3 "${CLAUDE_SKILL_DIR}/../../scripts/research.py" FOLDER

It needs Python 3.9 or later and a signed-in `claude` command. There is nothing to install.

## Document a folder

1. Run it with `--plan` first. This changes nothing. Tell the user how many Claude sessions it starts on their account and about how much they read, and which files it takes for secrets.
2. If it says that documents have no Markdown copy, their contents will be missing from the READMEs. Offer to run the `dot-context` skill on the folder first. If that plugin is not installed, it is at https://github.com/htank898/context-engineering-tools.
3. If it says that an app uploads the folder, everyone who shares the folder will get the READMEs. Ask before adding `--allow-synced`.
4. If something should be left out, list it in a `.recursive-researchignore` file at the top of the folder, one name or path pattern per line.
5. If the user has not already asked for the run itself, get their go-ahead. It writes a file in every folder, and sends text from the files to Claude.
6. Run it without `--plan`, in the background if there are more than about 20 folders. If it stops, fix the cause it names and run it again. Finished folders are kept.
7. Report the top `README.md` and everything under "Worth a look".

## Keep it up to date

A folder that has been run once updates in the background when a session starts in it and after each reply, unless it was run with `--no-auto`. Tell the user this after a first run, since it uses their account.

To update it now, run the same command again. Only folders whose contents changed get a new session. `--check` says which READMEs are missing or out of date without starting any.

## Find something in a documented folder

For everything on a subject, open `.context/recursive-research/topics/index.md`. For what a name or abbreviation means, open `glossary.md` beside it. To go by folder, start at the top `README.md`, or at the same page in `.context/recursive-research`. Follow "Where to look", then the same page in the folder it points to. Where a document has a Markdown link beside it, open that. These pages are summaries, so confirm any fact in the file itself.

## Undo

`--clean` removes every README the command wrote, and the pages in `.context`. Text that people wrote stays.
