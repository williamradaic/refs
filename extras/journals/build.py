"""Rebuild src/refs/journals.tsv.gz, the journal abbreviations cite.py uses.

    uv run python extras/journals/build.py

The lists are JabRef's (https://github.com/JabRef/abbrv.jabref.org, CC0). A line
of the result is: the title as `journals.norm` writes it, the dotted
abbreviation (IEEE), and the undotted one (Vancouver) where it is not simply the
first without its periods.
"""
import csv
import gzip
import io
import re
import urllib.request
from pathlib import Path

from refs import journals

BASE = "https://raw.githubusercontent.com/JabRef/abbrv.jabref.org/main/journals/journal_abbreviations_{}.csv"
# In each group a later list wins. AEA's is used only where no other list has the journal.
DOTTED = ("ubc", "ieee")
MEDLINE = ("entrez", "medicus")                 # the National Library of Medicine's


def read(name: str) -> dict[str, str]:
    with urllib.request.urlopen(BASE.format(name)) as answer:
        rows = list(csv.reader(io.StringIO(answer.read().decode())))
    found = {}
    for row in rows:
        if len(row) < 2 or not row[1].strip() or (len(row) > 2 and row[2].startswith(" ")):
            continue                            # (an unquoted comma split the abbreviation)
        # "Science (80- )", "Nature (London)": which journal of that name, not part of the title.
        title, short = row[0].strip(), " ".join(re.sub(r"\s*\([^)]*\)?$", "", row[1]).split())
        # "Econometrica : journal of the Econometric Society" is also "Econometrica".
        for form in (title, *([title.split(" : ")[0]] if " : " in title else [])):
            if key := journals.norm(form):
                if form == title or key not in found:
                    found[key] = short
    return found


def dotted(title: str, short: str) -> str:
    """"Am Econ Rev" -> "Am. Econ. Rev.": a period after each shortened word."""
    whole = set(title.split())
    return " ".join(w if journals.norm(w) in whole or not re.search(r"[a-z]$|^[A-Z]$", w) else w + "."
                    for w in short.split())


plain: dict[str, str] = {}
for name in MEDLINE:
    plain |= read(name)
dots: dict[str, str] = {}
for name in DOTTED:
    dots |= read(name)
last = read("aea")
lines = []
for key in sorted(last | plain | dots):
    with_dots = dots.get(key) or (dotted(key, plain[key]) if key in plain else last[key])
    without = plain.get(key) or journals.undotted(with_dots)
    lines.append("\t".join([key, with_dots] + ([without] if without != journals.undotted(with_dots) else [])))
out = Path(journals.__file__).with_name("journals.tsv.gz")
out.write_bytes(gzip.compress("\n".join(lines).encode(), 9, mtime=0))
print(f"{len(lines)} journals, {out.stat().st_size // 1000} KB: {out}")
