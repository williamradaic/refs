# Roadmap

What refs may do later. Nothing here is promised, or has a date.

## Mac, Windows and Linux apps

Release refs as a signed Mac app, a Windows app and a Linux app. Today it is installed from the terminal and runs on macOS only: it relies on the Keychain, the login service and macOS folder events, which each of the other two needs its own version of.

## Search in the terminal

Improve `refs find`, the search in the terminal.

## Check a draft's bibliography

Before you submit a paper, point refs at its `.tex` and `.bib` files. It would list:

- keys that are cited but are not in the `.bib` file;
- entries that no registry confirms;
- working papers that have been published since;
- papers that have been retracted or corrected;
- papers you cite but never marked as read.

refs knows most of this already for the papers in the library (`updates.py`, `notices.py`, the reading status, `bibkeys.py`). An entry it cannot confirm is "not found", never "fake": checkers like this often flag real references, above all books and old papers.

## Library access for chat apps

Let chat apps such as Claude Desktop search the library, through an MCP server. Coding agents already can, with the skill and the `refs` command, but a chat app cannot run commands. It would offer what the skill does, and keep its rules: folders marked *never sent to the AI* stay out.

## A small free AI allowance, maybe

A potential idea, not decided. New users could try the AI without a key of their own, up to about $1 each, paid by the app's author. The key cannot ship inside the app, where anyone could take it out, so requests would go through a small web service that holds it. What that involves:

- Each installation gets an anonymous ID, and the service adds up what it spends. Someone can reset the ID, so the real protection is a monthly cap on the whole key.
- The service accepts only the requests refs makes, so it cannot be used as free AI for anything else.
- Text from people's papers would pass through it. It must store none, and refs must say so before the first use.
- When the allowance or the cap is used up, refs asks for the person's own key.

## Renaming projects

Renaming works today from a project's right-click menu, and with `refs collection rename OLD NEW` in the terminal. Still missing:

- `refs project rename`, where one would look for it: `refs project` only has `new`.
- Renaming a project that comes from a folder. refs says to rename the folder instead.

## Coursework materials, maybe

refs keeps papers, books, chapters and articles. Slides, problem sets, exams, syllabi and lecture notes are left in their folders: refs counts them all as `other` and does not list them. Until December 2026 it told them apart and could list them, which got in the way of the part that matters most, papers.

Later, refs could keep these too, as items of their own next to a project's papers. Questions to settle first:

- What they are: they have no DOI, no registry and nothing to cite, so they should not be works with a citekey.
- Where they show: in their project, apart from its papers, and never in the main list.
- Whether refs reads them with the AI at all, given what that costs.

What is already there to build on: a project for each course, *Import a folder…*, which sorts papers from the rest of a course's files, and read records made before the change, which still say `slides`, `syllabus`, `notes` or `problem-set` (`records.RETIRED_KINDS`).
