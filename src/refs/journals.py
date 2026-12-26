"""Journal titles as Vancouver ("Am Econ Rev") and IEEE ("Am. Econ. Rev.") shorten them.

The table (journals.tsv.gz) is made by extras/journals/build.py from JabRef's
public-domain lists, which include the National Library of Medicine's. A journal
that is not in it keeps its full title: an abbreviation is never made up.

(venues.py has the names economists use, like "AER", for the list of papers.)
"""

from __future__ import annotations

import gzip
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

_NOT_WORD = re.compile(r"[^a-z0-9]+")
# Journals the lists lack, or have under another title only.
_MORE = {
    "AEA Papers and Proceedings": "AEA Pap. Proc.",
    "American Economic Journal: Applied Economics": "Am. Econ. J. Appl. Econ.",
    "American Economic Journal: Economic Policy": "Am. Econ. J. Econ. Policy",
    "American Economic Journal: Macroeconomics": "Am. Econ. J. Macroecon.",
    "American Economic Journal: Microeconomics": "Am. Econ. J. Microecon.",
    "American Economic Review: Insights": "Am. Econ. Rev. Insights",
    "Annual Review of Economics": "Annu. Rev. Econ.",
    "Journal of Political Economy Macroeconomics": "J. Polit. Econ. Macroecon.",
    "Journal of Political Economy Microeconomics": "J. Polit. Econ. Microecon.",
    "Journal of the European Economic Association": "J. Eur. Econ. Assoc.",
    "Proceedings of the National Academy of Sciences": "Proc. Natl. Acad. Sci. U.S.A.",
    "Quantitative Economics": "Quant. Econ.",
    "Quantitative Marketing and Economics": "Quant. Mark. Econ.",
    "Theoretical Economics": "Theor. Econ.",
}


def norm(title: str) -> str:
    """A title as the table writes it: no case, accents, punctuation, "the" or "and"."""
    text = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower().replace("&", " and ")
    words = [w for w in _NOT_WORD.sub(" ", text).split() if w != "and"]
    return " ".join(words[1:] if words[:1] == ["the"] else words)


def undotted(short: str) -> str:
    return " ".join(re.sub(r"[.:]", " ", short).split())


@lru_cache(maxsize=1)
def _table() -> dict[str, tuple[str, str]]:
    data = gzip.decompress(Path(__file__).with_name("journals.tsv.gz").read_bytes()).decode()
    rows = (line.split("\t") for line in data.splitlines())
    table = {row[0]: (row[1], row[2] if len(row) > 2 else undotted(row[1])) for row in rows}
    return table | {norm(title): (short, undotted(short)) for title, short in _MORE.items()}


def abbreviated(title: str, dots: bool) -> str:
    """The journal's short title, or the title itself when none is known."""
    found = _table().get(norm(title))
    return title if not found else found[0 if dots else 1]
