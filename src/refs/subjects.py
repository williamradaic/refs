"""The fields and methods papers are tagged with, by subject.

The model picks each paper's broad fields and its methods from two lists,
`fields` and `methods` in config.toml. The lists here are starting points,
offered in setup and on the settings page; economics is the default. Changing
the lists affects papers read from then on: a paper already read keeps its tags.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

DEFAULT = "Economics"


@dataclass(frozen=True)
class Subject:
    name: str
    fields: list[str]
    methods: list[str]


SUBJECTS = [
    Subject("Economics", [
        "microeconomic theory", "behavioral economics", "public economics",
        "industrial organization", "econometrics", "macroeconomics", "labor economics",
        "development economics", "finance", "political economy", "health economics",
        "international trade", "economic history", "experimental economics",
        "environmental economics", "urban economics", "education", "psychology",
        "law and economics", "other",
    ], [
        "theory", "structural estimation", "reduced-form", "quasi-experiment",
        "field experiment", "lab experiment", "survey", "descriptive", "simulation",
        "econometric method", "literature review",
    ]),
    Subject("Political science", [
        "american politics", "comparative politics", "international relations", "political theory",
        "political behavior", "political economy", "public policy", "public administration",
        "public law", "political methodology", "other",
    ], [
        "formal theory", "normative theory", "quasi-experiment", "field experiment",
        "survey experiment", "survey", "observational", "case study", "interviews",
        "text analysis", "literature review",
    ]),
    Subject("Sociology", [
        "stratification", "race and ethnicity", "gender", "family", "education",
        "organizations and work", "economic sociology", "political sociology", "culture",
        "demography", "urban sociology", "crime and law", "medical sociology", "migration",
        "social networks", "social theory", "other",
    ], [
        "theory", "ethnography", "interviews", "survey", "observational", "experiment",
        "network analysis", "historical-comparative", "content analysis", "literature review",
    ]),
    Subject("Psychology", [
        "cognitive psychology", "social psychology", "developmental psychology",
        "clinical psychology", "personality", "judgment and decision making",
        "behavioral neuroscience", "perception", "language", "health psychology",
        "organizational psychology", "educational psychology", "quantitative psychology", "other",
    ], [
        "theory", "lab experiment", "field experiment", "survey", "longitudinal", "neuroimaging",
        "computational modeling", "clinical trial", "qualitative", "replication", "meta-analysis",
        "literature review",
    ]),
    Subject("Computer science", [
        "machine learning", "natural language processing", "computer vision", "robotics",
        "theory of computation", "algorithms", "systems", "networking", "databases", "security",
        "programming languages", "software engineering", "human-computer interaction", "graphics",
        "other",
    ], [
        "theory", "new method", "system", "benchmark or dataset", "empirical evaluation",
        "simulation", "user study", "literature review",
    ]),
    Subject("Statistics", [
        "causal inference", "bayesian statistics", "machine learning", "high-dimensional statistics",
        "nonparametrics", "time series", "spatial statistics", "survey sampling",
        "experimental design", "biostatistics", "computational statistics", "probability",
        "applied statistics", "other",
    ], [
        "theory", "new method", "simulation", "data analysis", "software", "literature review",
    ]),
    Subject("Biology and medicine", [
        "molecular biology", "cell biology", "genetics and genomics", "neuroscience", "immunology",
        "microbiology", "ecology", "evolution", "physiology", "bioinformatics", "epidemiology",
        "public health", "clinical medicine", "pharmacology", "other",
    ], [
        "theory", "in vitro", "in vivo", "randomized trial", "cohort study", "case-control study",
        "field study", "sequencing", "imaging", "computational modeling", "new method",
        "meta-analysis", "literature review",
    ]),
    Subject("History", [
        "political history", "social history", "cultural history", "economic history",
        "intellectual history", "history of science", "military history", "diplomatic history",
        "legal history", "gender history", "environmental history", "historiography", "other",
    ], [
        "archival research", "oral history", "quantitative history", "comparative history",
        "microhistory", "textual analysis", "synthesis",
    ]),
    Subject("Several subjects", [
        "economics", "political science", "sociology", "psychology", "history", "philosophy", "law",
        "education", "linguistics", "literature and arts", "mathematics", "statistics",
        "computer science", "physics", "chemistry", "biology", "medicine", "earth and environment",
        "engineering", "other",
    ], [
        "theory", "experiment", "observational", "survey", "qualitative", "simulation",
        "new method", "case study", "literature review",
    ]),
]
BY_NAME = {s.name: s for s in SUBJECTS}


def matching(fields: list[str], methods: list[str]) -> str | None:
    """The subject whose lists these are, or None once you have changed them."""
    return next((s.name for s in SUBJECTS if (s.fields, s.methods) == (fields, methods)), None)


def economics(fields: list[str]) -> bool:
    """Is this an economics library? Yes, if it has a field that only the
    economics list has. A search then expands what economists abbreviate (query.py)."""
    others = {f for s in SUBJECTS if s.name != DEFAULT for f in s.fields}
    return any(f in BY_NAME[DEFAULT].fields and f not in others for f in fields)


def listing() -> list[dict]:
    """The subjects as the page offers them."""
    return [asdict(s) for s in SUBJECTS]


def clean(names: list[str]) -> list[str]:
    """Names trimmed, without empty ones or repeats (capitals do not count)."""
    kept: dict[str, str] = {}
    for name in names:
        if name := " ".join(name.split()):
            kept.setdefault(name.lower(), name)
    return list(kept.values())


def only_listed(tags: list[str], names: list[str]) -> list[str]:
    """The tags that are on the list, spelled as the list has them."""
    spelled = {name.lower(): name for name in names}
    return list(dict.fromkeys(spelled[t] for tag in tags if (t := tag.strip().lower()) in spelled))
