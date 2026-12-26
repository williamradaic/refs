"""refs with a made-up library, to look at the page without touching your own:

    uv run python tests/demo.py [port] [folder] [--empty | --setup]

The library is made anew each time in `folder` (default: refs-demo-<port> in the
temporary folder), with its own settings, index, home and Downloads. No AI, no
Keychain, no search model. --empty: no papers. --setup: the first-run screens.
"""
import datetime, json, os, shutil, sys, tempfile
from pathlib import Path

args = [a for a in sys.argv[1:] if not a.startswith("--")]
PORT = int(args[0]) if args else 8765
ROOT = Path(args[1] if len(args) > 1 else Path(tempfile.gettempdir()) / f"refs-demo-{PORT}").resolve()
EMPTY, SETUP = "--empty" in sys.argv, "--setup" in sys.argv
assert "refs-demo" in str(ROOT), "the folder's name must have refs-demo in it: it is emptied"
shutil.rmtree(ROOT, ignore_errors=True)
box = ROOT / "Dropbox"
for d in ("refs-library", "Coursework", "Shared with Jane/lit"):
    (box / d).mkdir(parents=True)
(ROOT / "home/Downloads").mkdir(parents=True)
(ROOT / "notes").mkdir()
os.environ.update(HOME=str(ROOT / "home"), REFS_DROPBOX_ROOT=str(box), REFS_INDEX_DB=str(ROOT / "index.db"),
                  REFS_CONFIG=str(ROOT / "config.toml"))
if not SETUP:
    (ROOT / "config.toml").write_text(f'''roots = ["refs-library"]
dump = "refs-library"
notes_folder = "{ROOT / 'notes'}"
downloads_folder = "{ROOT / 'home/Downloads'}"
annotation_authors = ["Me", ""]
''')
TESTS = str(Path(__file__).parent)
sys.path.insert(0, TESTS)
# Adding a paper runs refs in a process of its own: it gets the same stand-ins.
(ROOT / "python").mkdir()
(ROOT / "python/sitecustomize.py").write_text("""import os, sys
if "refs.cli" in sys.orig_argv:
    import conftest
    from refs import embed, keys
    embed.set_encoder(conftest.fake_encoder)
    keys.get_api_key = keys.get_openalex_key = lambda *a, **k: None
""")
os.environ.update(PYTHONPATH=os.pathsep.join([str(ROOT / "python"), TESTS]), PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring")
import hashlib
import conftest, pdfs, uvicorn
from fastapi.testclient import TestClient
from refs import collection, config, embed, fulltext, index, keys, notices, scan, storage, works
embed.set_encoder(conftest.fake_encoder)
keys.get_api_key = lambda *a, **k: None
keys.get_openalex_key = lambda *a, **k: None
notices.Checker.start = lambda self: None

P = '''unread|Acemoglu, Johnson, Robinson|2001|The Colonial Origins of Comparative Development|American Economic Review|240b|12-20
unread|Akerlof|1970|The Market for “Lemons”: Quality Uncertainty and the Market Mechanism|Quarterly Journal of Economics|220a 219a|12-20
read|Angrist, Krueger|1991|Does Compulsory School Attendance Affect Schooling and Earnings?|Quarterly Journal of Economics|240b|12-20
read|Arrow|1963|Uncertainty and the Welfare Economics of Medical Care|American Economic Review|220a defaults|12-19
skimmed|Becker|1968|Crime and Punishment: An Economic Approach|Journal of Political Economy|219a|12-19
queued|Berry, Levinsohn, Pakes|1995|Automobile Prices in Market Equilibrium|Econometrica|220a|12-18
unread|Bertrand, Duflo, Mullainathan|2004|How Much Should We Trust Differences-in-Differences Estimates?|Quarterly Journal of Economics|240b|12-18
skimmed|Card|1990|The Impact of the Mariel Boatlift on the Miami Labor Market|ILR Review|240b|12-18
read|Chetty, Looney, Kroft|2009|Salience and Taxation: Theory and Evidence|American Economic Review|219a|12-16
read|DellaVigna, Malmendier|2006|Paying Not to Go to the Gym|American Economic Review|defaults 219a|12-16
skimmed|Diamond, Dybvig|1983|Bank Runs, Deposit Insurance, and Liquidity|Journal of Political Economy|household-debt|12-16
reading|Gabaix, Laibson|2006|Shrouded Attributes, Consumer Myopia, and Information Suppression in Competitive Markets|Quarterly Journal of Economics|household-debt two-sided 219a|12-16
queued|Grossman, Hart|1986|The Costs and Benefits of Ownership|Journal of Political Economy|220a|12-14
unread|Handel|2013|Adverse Selection and Inertia in Health Insurance Markets|American Economic Review|defaults|12-12
unread|Imbens, Angrist|1994|Identification and Estimation of Local Average Treatment Effects|Econometrica|240b|12-12
queued|Kahneman, Tversky|1979|Prospect Theory: An Analysis of Decision under Risk|Econometrica|defaults|12-12
reading|Kleinberg, Lakkaraju, Leskovec, Ludwig, Mullainathan|2018|Human Decisions and Machine Predictions|Quarterly Journal of Economics|defaults household-debt 220a|12-11
read|Laibson|1997|Golden Eggs and Hyperbolic Discounting|Quarterly Journal of Economics|household-debt 219a|12-11
read|Madrian, Shea|2001|The Power of Suggestion: Inertia in 401(k) Participation and Savings Behavior|Quarterly Journal of Economics|defaults|12-09
unread|Milgrom, Weber|1982|A Theory of Auctions and Competitive Bidding|Econometrica|220a|12-09
skimmed|Mullainathan, Spiess|2017|Machine Learning: An Applied Econometric Approach|Journal of Economic Perspectives|240b|12-09
unread|Nevo|2001|Measuring Market Power in the Ready-to-Eat Cereal Industry|Econometrica|220a|12-09
read|O’Donoghue, Rabin|1999|Doing It Now or Later|American Economic Review|defaults|12-05
reading|Rochet, Tirole|2003|Platform Competition in Two-Sided Markets|Journal of the European Economic Association|two-sided defaults 220a 219a|12-05
queued|Rochet, Tirole|2006|Two-Sided Markets: A Progress Report|RAND Journal of Economics|two-sided|12-05
read|Samuelson, Zeckhauser|1988|Status Quo Bias in Decision Making|Journal of Risk and Uncertainty|defaults|12-05
unread|Spence|1973|Job Market Signaling|Quarterly Journal of Economics|220a|12-02
read|Stango, Zinman|2009|Exponential Growth Bias and Household Finance|Journal of Finance|household-debt|12-02
skimmed|Stiglitz, Weiss|1981|Credit Rationing in Markets with Imperfect Information|American Economic Review|household-debt|12-02
unread|Thaler, Sunstein|2003|Libertarian Paternalism|American Economic Review|defaults|12-01
unread|Vickrey|1961|Counterspeculation, Auctions, and Competitive Sealed Tenders|Journal of Finance|220a|12-01
skimmed|Weitzman|1974|Prices vs. Quantities|Review of Economic Studies|219a|12-01
unread|Wilson|1977|A Bidding Model of Perfect Competition|Review of Economic Studies|220a|11-28
read|LaCour, Green|2014|When Contact Changes Minds: An Experiment on Transmission of Support for Gay Equality|Science|219a|11-26'''.split("\n")
GIVEN = {"Kleinberg": "Jon", "Lakkaraju": "Himabindu", "Leskovec": "Jure", "Ludwig": "Jens", "Mullainathan": "Sendhil",
         "Gabaix": "Xavier", "Laibson": "David", "Akerlof": "George", "Rochet": "Jean-Charles", "Tirole": "Jean"}
FIELDS = {"household-debt": "household finance", "defaults": "behavioral", "two-sided": "industrial organization",
          "220a": "industrial organization", "219a": "behavioral", "240b": "econometrics"}


# Sentences for the search inside PDFs: (first author, year) -> page, sentence.
INSIDE = {
    ("Chetty", "2009"): [(2, "Posting tax-inclusive prices reduced demand by 8 percent, so shoppers knew the tax but did not think of it."),
                         (3, "Inattention to a small tax is cheap for the consumer and costly for the planner.")],
    ("DellaVigna", "2006"): [(3, "Members who chose the monthly contract kept paying 2.3 months after their last visit, which inattention alone cannot explain.")],
    ("Gabaix", "2006"): [(2, "Firms gain from inattention: the price of printer ink is shrouded, and few buyers ask for it.")],
    ("Handel", "2013"): [(2, "We cannot tell switching costs from inattention with these data, and we call both inertia.")],
    ("Madrian", "2001"): [(3, "Employees hired before the change stayed at zero, a sign of procrastination or of inattention to the plan.")],
    ("Stango", "2009"): [(2, "More biased households borrow more, save less, and pay less attention to loan terms; their inattention persists with age.")],
}


def people(who):
    return [{"given": GIVEN.get(n, "A."), "family": n} for n in who.split(", ")]


def add(cfg, rel, who, year, title, venue, colls, *, status="verified", salt="", n=0):
    path = box / "refs-library" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    marks = []
    if who.startswith("Kleinberg") and not salt:
        marks = [pdfs.mark("Me", n=2, colour="#ffd84d", content="Same structure as a lending decision."),
                 pdfs.mark("Me", n=5, colour="#7bd88f", content="The heart of the paper.")]
    text = [title + "\n" + who + "\n" + "Abstract. " + "We study how people decide and what a model can add. " * 9 + salt] * 3
    for page, sentence in INSIDE.get((who.split(",")[0], str(year)), ()):
        text[page - 1] = "We now turn to the main results of this section, and to what they mean. " + sentence + " " + "The next section asks whether this holds in other markets. " * 6
    path.write_bytes(pdfs.make([t.replace("’", "'").replace("“", '"').replace("”", '"') for t in text], marks))
    h = hashlib.sha256(path.read_bytes()).hexdigest()
    doi = "10.1093/qje/qjx032" if who.startswith("Kleinberg") else f"10.1000/demo.{year}.{n}"
    rec = {"status": status, "issues": [] if status == "verified" else ["the title and the best match disagree"], "registry": None,
           "reading": {"kind": "paper", "title": title, "year": int(year), "venue": venue, "authors": people(who),
                       "is_working_paper": False, "fields": [FIELDS[colls[0]]] if colls else ["behavioral"],
                       "methods": [], "topics": ["prediction", "law and economics"] if n % 3 == 1 else ["theory"],
                       "description": "Compares judges’ bail decisions with a machine learning prediction of flight risk, and asks how much better release decisions could be."
                       if who.startswith("Kleinberg") else f"A paper on {title.split(':')[0].lower()}."}}
    if status == "verified":
        rec["registry"] = {"via": "doi", "record": {"title": title, "year": int(year), "venue": venue, "doi": doi,
            "type": "journal-article", "authors": people(who), "volume": "133", "issue": "1", "pages": "237-293",
            "publisher": "Oxford", "source": "crossref"}}
    p = cfg.absolute(cfg.state_dir) / "reads" / f"{h}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rec))
    return path, h


def slug(who, year, title):
    words = "".join(c if c.isalnum() or c == " " else "" for c in title.lower()).split()
    return f"{who.split(',')[0].lower().replace('’','')}-{year}-{'-'.join(words[:6])}.pdf"


if not SETUP:
    cfg = config.load()
    conn = index.connect(cfg)
    if not EMPTY:
        made = []
        for n, row in enumerate(P):
            st, who, year, title, venue, colls, day = row.split("|")
            colls = colls.split()
            path, _ = add(cfg, slug(who, year, title), who, year, title, venue, colls, n=n)
            made.append((st, title, colls, day, path))
        # Triage: a record to review, a file to rename, a paper stored twice.
        add(cfg, "working-paper-3.pdf", "Smith", "2019", "Household Finance and the Cost of Attention", "", ["219a"], status="needs-review", n=90)
        add(cfg, "scan0012.pdf", "Bernheim, Taubinsky", "2018", "Behavioral Public Economics", "Handbook of Behavioral Economics", ["219a"], n=91)
        first = box / "refs-library" / slug("Spence", "1973", "Job Market Signaling")
        (box / "refs-library/old").mkdir()
        shutil.copy(first, box / "refs-library/old/spence (1).pdf")
        (box / "refs-library/unknown-paper.pdf").write_bytes(pdfs.make(["Notes on an unnamed subject\n" + "words " * 80]))
        for name, text in {"nber_w28104.pdf": "Attention and Saving\nAda Byron\nAbstract. " + "We study saving. " * 60 + "\nReferences\nNBER Working Paper 28104",
                           "1-s2.0-S0304405X.pdf": "Credit Cards and Shrouding\nJane Doe\nAbstract. " + "We study cards. " * 60 + "\nReferences\nDOI 10.1016/j.jfineco.2020.01.001",
                           "boarding-pass.pdf": "Boarding pass GRU SFO"}.items():
            (ROOT / "home/Downloads" / name).write_bytes(pdfs.make([text] * (12 if "Abstract" in text else 1)))
        shutil.copy(first, ROOT / "home/Downloads/spence1973.pdf")
        # A folder to import: papers and what is not one, in folders of their own.
        for rel, title in {"Fall 2025/readings/week3.pdf": "Mental Accounting Matters\nRichard Thaler",
                           "Fall 2025/readings/week4.pdf": "Time Discounting\nShane Frederick",
                           "Spring 2026/laibson.pdf": "Hyperbolic Discounting and Pensions\nDavid Laibson"}.items():
            (box / "Coursework" / rel).parent.mkdir(parents=True, exist_ok=True)
            (box / "Coursework" / rel).write_bytes(pdfs.make([title + "\nAbstract. " + "We review what is known. " * 60 + "\nReferences\nJEL D91"] * 12))
        (box / "Coursework/Spring 2026/enrollment.pdf").write_bytes(pdfs.make(["Enrollment form. Account number 12. Payment due."]))
        shutil.copy(first, box / "Coursework/Spring 2026/spence.pdf")
        # Two papers a coauthor put in a shared folder.
        for name, title in {"handel-2015-information-frictions.pdf": "Information Frictions and Adverse Selection\nBen Handel",
                            "chetty-2014-active-passive.pdf": "Active vs. Passive Decisions\nRaj Chetty"}.items():
            (box / "Shared with Jane/lit" / name).write_bytes(pdfs.make([title + "\nAbstract. " + "We study choices. " * 60] * 9))
        # Read, and not a paper.
        form = box / "refs-library/lease.pdf"
        form.write_bytes(pdfs.make(["Lease agreement. Date of birth. Amount due."]))
        (cfg.absolute(cfg.state_dir) / "reads" / f"{hashlib.sha256(form.read_bytes()).hexdigest()}.json").write_text(json.dumps(
            {"status": "classified", "issues": [], "registry": None, "reading": {"kind": "other", "title": "Lease agreement", "authors": []}}))
        for st, title, colls, day, path in made:
            t = datetime.datetime.fromisoformat(f"2026-{day}T10:00:00").timestamp()
            os.utime(path, (t, t))
        scan.scan(cfg, conn)
        from refs.web.app import create_app
        hdr = {"X-Refs": "1"}
        c = TestClient(create_app(watch=False))
        ids = {w["meta"]["title"]: i for i, w in works.load_all(cfg).items()}
        for name in ("household-debt", "defaults", "two-sided", "220a", "219a", "240b"):
            r = c.post("/api/collections/new", json={"name": name}, headers=hdr)
            if r.status_code != 200: print("collection", name, r.status_code, r.text[:200])
        collection.register(cfg, "defaults", folder="Shared with Jane/lit", shared=True)
        cfg = config.load()                               # the shared folder is watched from now on
        scan.scan(cfg, conn)
        missing = [t for _, t, *_ in made if t not in ids]
        if missing: print("not indexed:", missing[:3], list(ids)[:3])
        by = {}
        for st, title, colls, day, path in made:
            wid = ids.get(title)
            if not wid: continue
            for x in colls: by.setdefault(x, []).append(wid)
            if st == "queued": c.post(f"/api/work/{wid}/queue", json={"on": True, "for_collection": colls[0]}, headers=hdr)
            elif st != "unread": c.post(f"/api/work/{wid}/read", json={"status": st, "context": colls[0]}, headers=hdr)
        for name, w in by.items():
            r = c.post("/api/collections/change", json={"work_ids": w, "name": name, "add": True}, headers=hdr)
            if r.status_code != 200: print("add", r.status_code, r.text[:200])
        # Tidy most names, so that only a few renames wait in Triage.
        props = c.get("/api/renames").json()["proposals"]
        c.post("/api/renames/apply", json={"paths": [p["path"] for p in props if "scan0012" not in p["path"] and "laibson-1997" not in p["path"] and "wilson" not in p["path"]]}, headers=hdr)
        w = works.load_all(cfg)[ids["When Contact Changes Minds: An Experiment on Transmission of Support for Gay Equality"]]
        notices.path(cfg).write_text(json.dumps({"papers": {w["meta"]["doi"].lower(): {
            "checked": "2026-12-24T12:00:00+00:00", "notices": [{"key": "retracted:10.1126/science.aac6638", "kind": "retracted",
            "label": "Retraction", "date": "2015-06-05", "doi": "10.1126/science.aac6638"}]}}}))
        notices.update_index(cfg, conn); conn.commit()
        k = ids["Human Decisions and Machine Predictions"]
        v = c.get(f"/api/work/{k}").json()["note"]["version"]
        c.post(f"/api/work/{k}/note", json={"version": v, "body": "Compare their selective-labels problem with the default setting in our project. Section on omitted payoffs to reread.\n"}, headers=hdr)
        c.post(f"/api/work/{k}/tags", json={"add_user": ["machine-learning"]}, headers=hdr)
if not EMPTY:
    fulltext.refresh(cfg, conn)
from refs.web.app import create_app
print(f"http://127.0.0.1:{PORT}/", flush=True)
uvicorn.run(create_app(watch=False), host="127.0.0.1", port=PORT, log_level="warning")
