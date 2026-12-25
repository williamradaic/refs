# Roadmap

What refs may do later. Nothing here is promised, or has a date.

## Mac, Windows and Linux apps

Release refs as a signed Mac app, a Windows app and a Linux app. Today it is installed from the terminal and runs on macOS only: it relies on the Keychain, the login service and macOS folder events, which each of the other two needs its own version of.

## Search in the terminal

Improve `refs find`, the search in the terminal.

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
