"""Finished references (APA, Chicago author-date, AER), to paste into Word,
Google Docs or an email.

- APA: 7th edition. Titles in sentence case, all authors up to 20.
- Chicago: 18th edition, author-date (no place of publication, no page range
  for a chapter, three names and "et al." from seven authors).
- AER: the AEA's style guide, which is Chicago author-date with up to ten
  authors listed, seven and "et al." from eleven. Its sample references carry
  no DOI, so one is given only where nothing else says where the paper is.

Only what the record holds is printed: a missing volume is left out, never
guessed, and book editors are not in a record at all.
"""

from __future__ import annotations

import html
import re

from . import bib, venues

STYLES = {"apa": "APA", "chicago": "Chicago", "aer": "AER"}

# Italics are marked with two control characters while a reference is put
# together, then become <i> in the HTML and nothing in the plain text.
_ON, _OFF = "\x01", "\x02"
_MARKS = str.maketrans("", "", _ON + _OFF)
_NBER = re.compile(r"^10\.3386/w(\d+)$")
_ARXIV = re.compile(r"^10\.48550/arxiv\.(.+)$")
_URL = re.compile(r"https://doi\.org/\S+")


def _it(text: str) -> str:
    return f"{_ON}{text}{_OFF}" if text else ""


# --- titles ------------------------------------------------------------------------
# Registries give titles in either case. APA wants sentence case, the other two
# headline case. A title already in the case wanted is left exactly as it is,
# which is also how to overrule a wrong guess: edit the record's title.

_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")
_SMALL = frozenset("a an and as at but by en for from if in into nor of off on onto or out over per so than the to "
                   "up via vs with yet versus".split())
_FOREIGN = frozenset("und der das eine des les une della sur dans para por nel och het een".split())
_NEW_PART = re.compile(r"[:?!—]\s*[\"“‘'(]*$|\s–\s*$")
# Names that keep their capital in a sentence-case title.
_NAMES = frozenset("""
i afghanistan africa african africans alabama alaska albania algeria amazon america american americans angola arab arabia
arabic argentina argentine arizona arkansas armenia asia asian asians athens atlanta atlantic australia australian austria
austrian azerbaijan baltic bangalore bangladesh beijing belarus belgian belgium berkeley berlin bolivia bosnia boston
botswana brazil brazilian brexit britain british brussels buddhist bulgaria california cambodia cameroon canada canadian
caribbean catholic catholics chicago chile chilean china chinese christian christianity christians cleveland colombia
colombian colorado confucian connecticut croatia cuba cuban cyprus czech dallas danish delaware delhi denmark detroit dutch
ecuador egypt egyptian england english estonia ethiopia ethiopian eurasia europe european europeans finland finnish florida
france french gambia georgia german germans germany ghana greece greek guatemala haiti harvard hawaii hindi hindu hindus
hispanic hispanics hollywood honduras houston hungarian hungary iceland idaho illinois india indian indiana indians
indonesia indonesian iowa iran iranian iraq ireland irish islam islamic israel israeli istanbul italian italy jakarta
jamaica japan japanese jew jewish jews jordan kansas kentucky kenya kenyan kong korea korean kuwait lagos laos latin latino
latinos latvia lebanon liberia libya lithuania london louisiana madagascar maine malawi malaysia mali manhattan maryland
massachusetts mediterranean mexican mexico miami michigan milan minneapolis minnesota mississippi missouri mongolia montana
moroccan morocco moscow mozambique mumbai muslim muslims myanmar namibia nebraska nepal netherlands nevada nicaragua niger
nigeria nigerian nordic norway norwegian ohio oklahoma ontario oregon ottoman pacific pakistan pakistani palestine
palestinian panama paraguay paris pennsylvania peru peruvian philadelphia philippines pittsburgh poland polish portugal
portuguese prussia prussian quebec romania rome russia russian rwanda scandinavia scandinavian scotland scottish seattle
senegal serbia shanghai singapore slovakia slovenia somalia soviet spain spanish stockholm sudan sweden swedish swiss
switzerland sydney syria syrian taiwan tanzania tennessee texas thai thailand tokyo toronto tunisia turkey turkish uganda
ugandan ukraine ukrainian uruguay utah venezuela vermont vienna vietnam vietnamese virginia wales washington welsh wisconsin
wyoming yemen zambia zimbabwe
amsterdam arrow bayes bayesian bellman bernoulli bertrand bitcoin blackwell boltzmann bonferroni brownian cobb coase coasian
cournot darwin darwinian debreu dirichlet ebay edgeworth engel euler facebook fisher fourier friedman gauss gaussian gini
github google granger harrod harsanyi hayek hayekian heckscher hicks hicksian hotelling instagram jensen kalman keynes
keynesian knightian kuznets laffer lagrange lagrangian laplace leontief lindahl lucas malthus malthusian markov markovian
marshall marshallian marx marxian marxist medicaid medicare mirrlees nash netflix neumann newton obamacare ohlin pareto
phillips pigou pigouvian poisson ramsey reddit ricardian ricardo robinson samuelson savage schumpeter schumpeterian shapley
slutsky solow stackelberg stolper tiebout tinder tobin twitter uber vickrey walras walrasian wikipedia zipf
monday tuesday wednesday thursday friday saturday sunday january february april june july september october november december
ramadan christmas easter olympic olympics nobel fed congress medicare
""".split())
_PHRASES = re.compile(r"\b(?:" + "|".join((
    r"New (?:York(?: City)?|Jersey|Zealand|Hampshire|Mexico|Orleans|Delhi|England|Deal|Guinea|Keynesian)",
    r"United (?:States|Kingdom|Nations|Arab Emirates)", r"(?:North|South|Central|Latin) (?:America|Korea|Africa|Asia|Carolina|Dakota|American|African|Asian|Korean)\b",
    r"(?:East|West) (?:Germany|Germans?|Africa|African|Asia|Asian|Bank|Virginia|Bengal)", r"Middle East(?:ern)?",
    r"Great (?:Depression|Recession|Britain|Migration|Society|War)", r"(?:First |Second )?World War(?: [IVX]+| One| Two)?",
    r"Cold War", r"World Bank", r"World Trade Organization", r"Federal Reserve", r"Supreme Court", r"Wall Street",
    r"Silicon Valley", r"Hong Kong", r"Los Angeles", r"San (?:Francisco|Diego|Antonio|Jose)", r"Las Vegas", r"Sri Lanka",
    r"Costa Rica", r"Puerto Ric(?:o|an)", r"El Salvador", r"Sierra Leone", r"Burkina Faso", r"Saudi Arabian?",
    r"Rhode Island", r"Côte d['’]Ivoire", r"Ivory Coast", r"Soviet Union", r"European Union", r"Euro(?= Area)", r"Roman Empire",
    r"Industrial Revolution", r"Green Revolution", r"Arab Spring", r"Civil Rights Act", r"Affordable Care Act", r"Clean (?:Air|Water) Act",
    r"Head Start", r"Social Security", r"Native Americans?", r"Jim Crow", r"Black(?= Americans?| Workers?| Men| Women| and White|[- ]White)",
    r"(?<=Black and )White", r"(?<=Black[- ])White", r"Black[- ]Scholes", r"Adam Smith", r"Von Neumann", r"Monte Carlo", r"Moore['’]s(?= Law)",
    r"Part [A-D]", r"(?:March|May|August)(?= \d)")) + r")\b")


# Acronyms that a title printed all in capitals would otherwise lose.
_ACRONYMS = frozenset("us usa uk eu gdp gnp nber oecd imf wto nafta covid aids hiv ols gmm iv rct ceo ipo r d".split())


def _cased(word: str) -> bool:
    """Acronyms and names with a capital inside: US, GDP, iPhone, McDonald."""
    return any(ch.isupper() for ch in word[1:])


def _known_forms(work: dict) -> dict[str, str]:
    """Words the paper's description writes with a capital in mid-sentence
    (Vioxx, Tennessee): names, whatever list they are missing from."""
    text = work.get("description") or ""
    forms = {}
    for m in _WORD.finditer(text):
        before = text[:m.start()].rstrip(" \"“‘'(")
        if before and before[-1] not in ".:?!—" and m.group()[0].isupper():
            forms[m.group().lower()] = m.group()
    return forms


def _recase(title: str, sentence: bool, known: dict[str, str]) -> str:
    if title.isupper() and " " in title:              # printed all in capitals
        title = _WORD.sub(lambda m: known.get(m[0].lower()) or (
            m[0] if m[0].lower() in _ACRONYMS else m[0].lower() if m[0].lower() in _SMALL else m[0].capitalize()), title)
    words = list(_WORD.finditer(title))
    if not words or any(m.group().lower() in _FOREIGN for m in words):
        return title                                  # capitals follow other rules in other languages
    kept = [m.span() for m in _PHRASES.finditer(title)]

    def is_name(m: re.Match) -> bool:
        word = m.group()
        stem = re.sub(r"['’]s$", "", word.lower())
        return _cased(word) or stem in _NAMES or stem in known \
            or any(a <= m.start() and m.end() <= b for a, b in kept)

    def starts(m: re.Match) -> bool:
        return m is words[0] or bool(_NEW_PART.search(title[:m.start()]))

    telling = [m.group()[0].isupper() for m in words
               if len(m.group()) > 1 and m.group()[0].isalpha() and not starts(m) and not is_name(m)
               and m.group().lower() not in _SMALL]
    headline = bool(telling) and sum(telling) * 2 > len(telling)
    # Nothing to tell the case by ("Risk in Kenya"): it already fits both.
    fits = not telling or headline != sentence

    out, pos = [], 0
    for m in words:
        word = m.group()
        out.append(title[pos:m.start()])
        pos = m.end()
        if is_name(m):
            pass
        elif starts(m):
            word = word[0].upper() + word[1:]
        elif fits:
            pass
        elif sentence:
            # A lone letter is a name (Vitamin A, Theory X), except the article.
            if len(word) > 1 or (word == "A" and title[m.end():m.end() + 1] == " "):
                word = word.lower()
        elif word.lower() not in _SMALL or m is words[-1]:
            word = word[0].upper() + word[1:]
        out.append(word)
    return "".join(out) + title[pos:]


# --- names, pages, publishers ---------------------------------------------------------

_SUFFIX = re.compile(r",?\s+(Jr|Sr|II|III|IV)\.?$")
_PAGES = re.compile(r"^(\D*)(\d+)\s*[-–—]+\s*(\D*)(\d+)$")


def _split_suffix(author: dict) -> tuple[str, str, str]:
    family, given = (author.get("family") or "").strip(), (author.get("given") or "").strip()
    for text in (given, family):
        if m := _SUFFIX.search(text):
            suffix = m[1] + ("." if m[1] in {"Jr", "Sr"} else "")
            rest = text[:m.start()].rstrip(",")
            return (family, rest, suffix) if text is given else (rest, given, suffix)
    return family, given, ""


def _initials(given: str) -> str:
    """"Jean-Paul B." -> "J.-P. B."; a particle ("van") stays."""
    if re.fullmatch(r"[A-Z]{2,3}", given):            # "JB"
        given = " ".join(given)
    out = []
    for word in given.replace(".", ". ").split():
        if word.islower():
            out.append(word)
            continue
        parts = [p for p in word.split("-") if p.strip(".")]
        initials = "-".join(p[0].upper() + "." for p in parts)
        if word.startswith("-") and out:              # "J.-P." was split at its first period
            out[-1] += "-" + initials
        elif initials:
            out.append(initials)
    return " ".join(out)


def _full_given(given: str) -> str:
    """Crossref's "Daniel L" -> "Daniel L."."""
    return re.sub(r"(?<![\w.'’-])([A-Z])(?=\s|$)", r"\1.", given)


def _authors_apa(authors: list[dict]) -> str:
    names = []
    for author in authors:
        family, given, suffix = _split_suffix(author)
        names.append(", ".join(p for p in (family, _initials(given), suffix) if p))
    if len(names) > 20:
        return ", ".join(names[:19]) + ", . . . " + names[-1]
    if len(names) < 2:
        return "".join(names)
    return ", ".join(names[:-1]) + ", & " + names[-1]


def _authors_chicago(authors: list[dict], most: int, shown: int) -> str:
    names = []
    for n, author in enumerate(authors):
        family, given, suffix = _split_suffix(author)
        given = _full_given(given)
        names.append(", ".join(p for p in (family, given, suffix) if p) if n == 0
                     else " ".join(p for p in (given, family, suffix) if p))
    if len(names) > most:
        return ", ".join(names[:shown]) + ", et al."
    if len(names) < 2:
        return "".join(names)
    return ", ".join(names[:-1]) + ", and " + names[-1]


def _pages(text: str | None, short: bool) -> str:
    """A page range with an en dash: in full (1369–1401), or as Chicago
    shortens it (1369–401, 101–8, 100–104)."""
    text = (text or "").strip()
    m = _PAGES.match(text)
    if not m:
        return re.sub(r"\s*[-–—]+\s*", "–", text)
    before, first, before_end, last = m.groups()
    if before != before_end and before_end:
        return f"{before}{first}–{before_end}{last}"
    if len(last) < len(first):                        # "1369-95"
        last = first[:len(first) - len(last)] + last
    if not short:
        return f"{before}{first}–{before_end}{last}"
    if len(first) == len(last) and int(first) > 100 and int(first) % 100 and int(last) > int(first):
        same = next(i for i in range(len(first)) if first[i] != last[i])
        # 101 to 109 of any hundred: only what changes; otherwise two digits or more.
        keep = 1 if int(first) % 100 < 10 else 2
        last = last[min(same, len(last) - keep):]
    return f"{before}{first}–{before_end}{last}"


def _publisher(name: str | None) -> str:
    """"Oxford University Press (OUP)", "Elsevier BV" -> the name a reference prints."""
    name = re.sub(r"\s*\([A-Z&]+\)$", "", (name or "").strip())
    return re.sub(r",?\s+(?:B\.?V\.?|Ltd\.?|Inc\.?|LLC|GmbH)$", "", name)


def _stop(text: str) -> str:
    """End with a period, unless it ends with a mark of its own."""
    return text if not text or text.translate(_MARKS).rstrip("”")[-1:] in {".", "?", "!"} else text + "."


def _quoted(title: str) -> str:
    # Quotation marks inside quotation marks become single.
    title = re.sub(r"“([^”]*)”|\"([^\"]*)\"", lambda m: f"‘{m[1] or m[2] or ''}’", title)
    return f"“{_stop(title)}”"


# --- one reference --------------------------------------------------------------------

def _series(meta: dict, kind: str) -> tuple[str, str, str]:
    """A report's or working paper's (series, number, institution)."""
    if m := _NBER.match((meta.get("doi") or "").lower()):
        return "NBER Working Paper", m[1], "National Bureau of Economic Research"
    venue, publisher, number = meta.get("venue") or "", _publisher(meta.get("publisher")), str(meta.get("issue") or "")
    if (meta.get("doi") or "").lower().startswith("10.2139/ssrn"):
        return "", "", "SSRN"
    if kind == "unpublished" and not re.search(r"paper|report|series", venue, re.I):
        return "", "", venue
    if venue and re.search(r"paper|report|series", venue, re.I):
        return re.sub(r"\bPapers\b", "Paper", re.sub(r"\s+Series$", "", venue)), number, \
            publisher if kind == "techreport" else ""
    return "", number, venue or publisher


def _reference(work: dict, style: str) -> str:
    meta = work.get("meta") or {}
    kind = bib._entry_type(meta)
    doi = (meta.get("doi") or "").strip()
    link = f"https://doi.org/{doi}" if doi else ""
    apa = style == "apa"
    known = _known_forms(work)
    title = _recase(" ".join((meta.get("title") or "").split()).rstrip(" :;,") or "Untitled", apa, known)
    venue = " ".join((meta.get("venue") or "").split())
    if not apa and kind == "article":
        venue = re.sub(r"^The\s+", "", venue)         # Chicago drops a journal's article
    elif apa and kind == "incollection":
        venue = _recase(venue, True, known)           # a book's title, unlike a journal's name
    volume, issue = str(meta.get("volume") or ""), str(meta.get("issue") or "")
    pages, publisher = _pages(meta.get("pages"), short=not apa), _publisher(meta.get("publisher"))
    year = str(meta.get("year") or "n.d.")
    authors = [a for a in meta.get("authors") or [] if (a.get("family") or "").strip()]
    arxiv = _ARXIV.match(doi.lower()) if kind != "article" else None
    if kind != "article" and _NBER.match(doi.lower()):
        kind = "techreport"

    nature = venues.nature(meta)
    if kind == "misc" and not link and nature == venues.WEBSITE:
        link = (work.get("user") or {}).get("source_url") or ""

    if apa:
        who = _authors_apa(authors)
        if kind == "article":
            numbers = _it(volume) + (f"({issue})" if issue else "")
            body = [_stop(title), _stop(", ".join(p for p in (_it(venue), numbers, pages) if p))]
        elif kind == "book":
            body = [_stop(_it(title)), _stop(publisher)]
        elif kind in {"incollection", "inproceedings"}:
            body = [_stop(title), _stop(f"In {_it(venue)}" + (f" (pp. {pages})" if pages else "")) if venue else "",
                    _stop(publisher)]
        elif kind == "phdthesis":
            school = venue or publisher
            body = [_stop(f"{_it(title)} [Doctoral dissertation{f', {school}' if school else ''}]")]
        elif kind == "misc" and nature == venues.WEBSITE:
            body = [_stop(_it(title)), _stop(venue)]
        elif kind == "misc" and not arxiv:
            body = [_stop(f"{_it(title)} [{nature.capitalize()}]"), _stop(venue)]
        elif arxiv:
            body = [_stop(f"{_it(title)} (arXiv:{arxiv[1]})"), "arXiv."]
        else:
            series, number, institution = _series(meta, kind)
            label = " ".join(p for p in (series, f"No. {number}" if number else "") if p)
            if label:
                label = f" ({label})"
            elif kind == "unpublished":
                label = " [Working paper]" if institution or meta.get("is_working_paper") else " [Unpublished manuscript]"
            body = [_stop(_it(title) + label), _stop(institution)]
        # With no author the title takes the author's place, before the date.
        parts = [_stop(who), f"({year})."] + body if who else [body[0], f"({year})."] + body[1:]
        return " ".join(p for p in (*parts, link) if p)

    aer = style == "aer"
    who = _authors_chicago(authors, 10, 7) if aer else _authors_chicago(authors, 6, 3)
    placed = True                                     # the reference says where the work is, without its DOI
    if kind == "article":
        numbers = f" {volume}" if volume else ""
        if issue:
            numbers += f" ({issue})" if volume else f", no. {issue}"
        if pages:
            numbers += (": " if numbers else ", ") + pages
        body = [_quoted(title), _stop(_it(venue) + numbers) if venue else ""]
        placed = bool(venue and (volume or pages))
    elif kind == "book":
        body = [_stop(_it(title)), _stop(publisher)]
        placed = bool(publisher)
    elif kind in {"incollection", "inproceedings"}:
        within = f"In {_it(venue)}" + (f", {pages}" if aer and pages else "") if venue else ""
        body = [_quoted(title), _stop(within), _stop(publisher)]
        placed = bool(venue)
    elif kind == "phdthesis":
        school = venue or publisher
        body = [_quoted(title), _stop(f"PhD diss.{f', {school}' if school else ''}")]
    elif kind == "misc" and not arxiv:
        body = [_quoted(title), _stop(", ".join(p for p in ("Preprint" if nature == venues.PREPRINT else "", venue) if p))]
        placed = nature == venues.ARCHIVE
    elif arxiv:
        body = [_quoted(title), "Preprint, arXiv."]
        placed = False
    else:
        series, number, institution = _series(meta, kind)
        if series and number:
            text = f"{series} {number}" if aer else f"{series} No. {number}"
        else:
            text = series or (f"No. {number}" if number else "")
        if kind == "unpublished" and not text:
            text = "Working paper" if institution or meta.get("is_working_paper") else "Unpublished manuscript"
        # The AER gives an NBER paper by its number alone.
        if (aer and series.startswith("NBER")) or (institution and institution in series):
            institution = ""
        body = [_quoted(title), _stop(", ".join(p for p in (text, institution) if p))]
        placed = bool((series and number) or (institution and institution != "SSRN"))
    parts = [_stop(who), f"{_stop(year)}"] + body if who else [body[0], _stop(year)] + body[1:]
    if link and (not aer or not placed):
        parts.append(link + ".")
    return " ".join(p for p in parts if p)


def reference(work: dict, style: str) -> dict:
    """One finished reference: {"text": plain, "html": with italics and a link}."""
    if style not in STYLES:
        raise ValueError(f"no such citation style: {style}")
    marked = _reference(work, style)
    rich = html.escape(marked, quote=False).replace(_ON, "<i>").replace(_OFF, "</i>")

    def linked(m: re.Match) -> str:
        url = m[0].removesuffix(".")
        return f'<a href="{url.replace(chr(34), "%22")}">{url}</a>{m[0][len(url):]}'
    return {"text": marked.translate(_MARKS), "html": _URL.sub(linked, rich)}


def references(works: list[dict], style: str) -> dict:
    """A reference list, in alphabetical order by authors, then year."""
    def order(work: dict) -> tuple:
        meta = work.get("meta") or {}
        names = [bib._norm_title(f"{a.get('family') or ''}{a.get('given') or ''}") for a in meta.get("authors") or []]
        return (names or [bib._norm_title(meta.get("title") or "")], str(meta.get("year") or "9999"),
                bib._norm_title(meta.get("title") or ""))
    made = [reference(w, style) for w in sorted(works, key=order)]
    if len(made) == 1:                                # one goes into the line you are writing
        return {"count": 1, **made[0]}
    return {"count": len(made), "text": "\n\n".join(r["text"] for r in made),
            "html": "".join(f"<p>{r['html']}</p>" for r in made)}
