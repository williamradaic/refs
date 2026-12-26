r"""LaTeX text to plain Unicode, for reading .bib files.

A .bib file written for classic BibTeX spells accents as commands:
Garc{\'\i}a, G{\"o}del, {\O}konomie. refs keeps names and titles as people read
them (García, Gödel, Økonomie) and writes them that way (bib.py exports UTF-8).
Mathematics ($...$) is left as it is.
"""

from __future__ import annotations

import re
import unicodedata

# Accent command -> the Unicode combining mark that follows the letter.
_ACCENTS = {
    "`": "\u0300", "'": "\u0301", "^": "\u0302", "~": "\u0303", "=": "\u0304", "u": "\u0306",
    ".": "\u0307", '"': "\u0308", "r": "\u030a", "H": "\u030b", "v": "\u030c", "d": "\u0323",
    "c": "\u0327", "k": "\u0328", "b": "\u0331",
}
_SYMBOLS = {
    "ss": "ß", "SS": "ẞ", "o": "ø", "O": "Ø", "l": "ł", "L": "Ł", "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ",
    "aa": "å", "AA": "Å", "i": "ı", "j": "ȷ", "dh": "ð", "DH": "Ð", "th": "þ", "TH": "Þ", "dj": "đ", "DJ": "Đ",
    "ng": "ŋ", "NG": "Ŋ", "textendash": "–", "textemdash": "—", "textquoteright": "’", "textquoteleft": "‘",
    "textquotedblleft": "“", "textquotedblright": "”", "textquotesingle": "'", "textasciitilde": "~",
    "textbackslash": "\\", "textunderscore": "_", "textregistered": "®", "texttrademark": "™", "copyright": "©",
    "pounds": "£", "texteuro": "€", "euro": "€", "S": "§", "P": "¶", "dots": "…", "ldots": "…", "textdegree": "°",
    "LaTeX": "LaTeX", "TeX": "TeX", "quad": " ", "qquad": " ", "newline": " ",
}
# \' \" and the like, \& \% ..., a named command, or a line break; and what stands for itself.
_COMMAND = re.compile(r"\\([a-zA-Z]+|.)", re.DOTALL)
_WS = re.compile(r"\s+")


def _argument(text: str, pos: int) -> tuple[str, int]:
    """What an accent goes on: the next letter, command or {group}."""
    while pos < len(text) and text[pos].isspace():
        pos += 1
    if pos >= len(text):
        return "", pos
    if text[pos] == "{":
        end = group_end(text, pos)
        return _decode(text[pos + 1:end - 1]), end
    if text[pos] == "\\" and (m := _COMMAND.match(text, pos)):
        if m.group(1) in _SYMBOLS:
            return _SYMBOLS[m.group(1)], m.end()
        return "", pos
    return text[pos], pos + 1


def group_end(text: str, pos: int) -> int:
    """The position just after the } that closes the { at `pos`."""
    depth = 0
    n, length = pos, len(text)
    while n < length:
        ch = text[n]
        if ch == "\\":
            n += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return n + 1
        n += 1
    return length + 1                       # never closed: the group runs to the end


def _accented(mark: str, letters: str) -> str:
    base = {"ı": "i", "ȷ": "j"}.get(letters[:1], letters[:1])
    return unicodedata.normalize("NFC", base + mark) + letters[1:] if base else ""


def _decode(text: str) -> str:
    out: list[str] = []
    pos = 0
    while pos < len(text):
        ch = text[pos]
        if ch == "$":
            end = text.find("$", pos + 1)
            if end == -1:                      # a lone dollar sign
                out.append(ch)
                pos += 1
            else:
                out.append(text[pos:end + 1])
                pos = end + 1
        elif ch in "{}":
            pos += 1
        elif ch == "~":
            out.append(" ")
            pos += 1
        elif ch == "\\" and (m := _COMMAND.match(text, pos)):
            name, pos = m.group(1), m.end()
            if name in _ACCENTS:
                letters, pos = _argument(text, pos)
                out.append(_accented(_ACCENTS[name], letters))
                continue
            if name in _SYMBOLS:
                out.append(_SYMBOLS[name])
            elif not name.isalpha():           # \& \% \_ \$; a thin space, a hyphenation point, a line break
                out.append(name if name in "&%$#_{}" else "" if name in "-/,!@" else " ")
            # Any other command (\emph, \textit, \url) goes; its argument stays.
            if name.isalpha():                 # a space after a command only ends its name
                while pos < len(text) and text[pos].isspace():
                    pos += 1
        else:
            out.append(ch)
            pos += 1
    return "".join(out)


def decode(text: str) -> str:
    """Plain text for a name, title or journal: accents as letters, no braces."""
    if "\\" not in text and "$" not in text:
        plain = text.replace("{", "").replace("}", "").replace("~", " ")
    else:
        plain = _decode(text)
    plain = plain.replace("---", "—").replace("--", "–").replace("``", "“").replace("''", "”")
    return _WS.sub(" ", plain).strip()


def verbatim(text: str) -> str:
    r"""A DOI, URL or number: braces and escapes (\_, \%) go, nothing else changes."""
    plain = text.replace("{", "").replace("}", "").replace("\\textasciitilde", "~").replace("\\~", "~")
    return _WS.sub(" ", re.sub(r"\\([&%$#_])", r"\1", plain)).strip()
