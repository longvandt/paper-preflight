"""Find where symbols are defined and what they mean, from the prose around math.

Strong definitions name the symbol on purpose: "let $x$ denote the input", "where $\\eta$ is the learning rate",
"we denote the loss by $L$", "$f$ stands for", `x := ...`, a row of a notation table. Weak ones introduce it in
passing: "the learning rate $\\eta$", "$x \\in \\mathbb{R}^d$", a display equation `L = ...`. All of them count as
"defined" for the before/without-definition checks, but only strong ones are compared for two meanings, because
casual mentions ("the weights $\\theta$", "the parameters $\\theta$") vary on purpose.
"""

from __future__ import annotations

import re

_CMD_KEEP_RE = re.compile(r"\\(?:emph|textit|textbf|textsc|textrm|textsf|texttt|text|mbox|underline|textnormal)\s*\{([^{}]*)\}")
_CMD_DROP_RE = re.compile(r"\\[A-Za-z@]+\*?|\\.")


def clean_prose(s: str) -> str:
    s = _CMD_KEEP_RE.sub(r"\1", s)
    s = _CMD_KEEP_RE.sub(r"\1", s)
    s = s.replace("~", " ").replace("``", '"').replace("''", '"')
    s = _CMD_DROP_RE.sub(" ", s)
    s = s.replace("{", " ").replace("}", " ")
    return re.sub(r"\s+", " ", s)


# ---------------------------------------------------------------------------- noun phrases

DETERMINERS = r"(?:the|a|an|our|its|their|this|that|each|every|some|any|his|her|one|two|all|both)"
STOP_AFTER = {
    "which", "that", "where", "when", "with", "and", "such", "while", "whose", "i.e", "e.g", "if", "because", "so",
    "as", "is", "are", "was", "were", "be", "being", "has", "have", "can", "will", "should", "must", "may", "might",
    "would", "could", "we", "it", "they", "then", "thus", "hence", "using", "via", "by", "from", "at", "on", "after",
    "before", "until", "since", "or", "but", "than", "respectively", "see", "following", "follows", "here", "there",
    "into", "onto", "between", "within", "without", "under", "over", "against", "through", "per", "denotes",
    "denote", "represents", "including", "given", "defined", "obtained", "computed", "used", "learned", "induced",
    "parameterized", "parametrized", "generated", "produced", "sampled", "drawn", "associated", "corresponding",
    "for", "to", "in", "of",
}  # fmt: skip
# Words that can carry a meaning past "of"/"for"/"in": "number of layers", "weight for class", "set of nodes".
CARRY = {"number", "set", "sequence", "distribution", "dimension", "dimensionality", "size", "probability", "space",
         "collection", "matrix", "vector", "family", "class", "subset", "length", "rate", "ratio", "fraction",
         "proportion", "degree", "order", "index", "rank", "variance", "mean", "norm", "weight", "weights",
         "parameters", "parameter", "embedding", "embeddings", "representation", "representations", "density",
         "measure", "list", "tuple", "pair", "batch", "loss", "gradient", "estimate", "estimator", "function",
         "amount", "total", "count", "kind", "type", "domain", "range", "support", "law", "value", "values", "time",
         "width", "depth", "height", "power", "radius", "temperature", "coefficient", "cost", "entropy", "average"}  # fmt: skip
GENERIC = {
    "function", "functions", "constant", "constants", "vector", "vectors", "matrix", "matrices", "set", "sets",
    "number", "numbers", "variable", "variables", "value", "values", "parameter", "parameters", "element",
    "elements", "scalar", "scalars", "integer", "integers", "real", "positive", "negative", "arbitrary", "some",
    "fixed", "given", "small", "large", "universal", "absolute", "generic", "random", "point", "points", "index",
    "indices", "term", "terms", "quantity", "quantities", "map", "mapping", "operator", "sequence", "tensor",
    "tensors", "input", "output", "inputs", "outputs", "sample", "samples", "example", "examples", "model",
    "models", "constant.", "notation", "shorthand", "placeholder", "dummy", "abbreviation", "symbol", "case",
    "cases", "method", "result", "results", "step", "steps", "one", "same", "other", "new", "first", "second",
    "third", "last", "final", "current", "previous", "next", "corresponding", "respective", "certain", "such",
    "simple", "general", "specific", "standard", "usual", "unit", "known", "unknown", "true", "dimensional",
    "valued", "real-valued", "nonnegative", "non-negative", "natural", "space", "distribution", "probability", "measure",
}  # fmt: skip
STOPWORDS = {
    "the", "a", "an", "of", "in", "on", "for", "to", "our", "its", "their", "this", "that", "each", "every", "is",
    "are", "be", "by", "with", "at", "as", "and", "or", "all", "any", "some", "given", "which", "from", "his", "her",
}  # fmt: skip
VERBISH = re.compile(r"(?:ed|ing|ly)$")
NOT_NOUN = STOP_AFTER | {"the", "a", "an", "of", "in", "on", "for", "to", "about", "like", "than", "also", "only",
                         "not", "no", "both", "either", "neither", "more", "less", "most", "least", "very",
                         "how", "what", "why", "who", "whom", "do", "does", "did", "let", "set", "fix", "consider",
                         "suppose", "assume", "use", "uses", "take", "takes", "apply", "applies", "compute",
                         "computes", "define", "defines", "write", "call", "same", "different", "other", "new",
                         "therefore", "thus", "hence", "then", "now", "still", "always", "again",
                         "typically", "usually", "often", "further", "furthermore", "moreover", "simply", "just",
                         "itself", "themselves", "it", "them", "these", "those", "this", "that", "one", "ones"}  # fmt: skip


def noun_phrase(after: str, max_words: int = 8) -> str | None:
    """The noun phrase at the start of `after` ("the learning rate, which..." -> "learning rate")."""
    s = clean_prose(after).strip()
    s = re.sub(r"^(?:by|as|to be|to|be|is|are|the set of all)\s+", lambda m: "set of " if "set of" in m.group(0) else "", s)
    words = re.findall(r"[A-Za-z][A-Za-z0-9'-]*|[^\sA-Za-z]", s)
    out: list[str] = []
    for w in words:
        lw = w.lower()
        if not re.match(r"[A-Za-z]", w):
            if w in ("-", "'", "/") and out:
                continue
            break
        if not out and re.fullmatch(DETERMINERS, lw):
            continue
        if lw in STOP_AFTER and out:
            if lw in ("of", "for", "in", "on", "to") and out[-1].lower() in CARRY and len(out) < max_words - 1:
                out.append(w)
                continue
            break
        if lw in STOP_AFTER:
            break
        out.append(w)
        if len(out) >= max_words:
            break
    while out and out[-1].lower() in ("of", "for", "in", "on", "to", "the", "a", "an"):
        out.pop()
    if out and out[0].lower() in ("same", "corresponding", "respective"):
        return None
    if out and out[-1].lower() in PRONOUNS:
        return None
    return " ".join(out) or None


PRONOUNS = {"one", "ones", "itself", "themselves", "it", "them", "this", "these", "those", "that", "former", "latter"}


def trailing_noun_phrase(before: str, max_words: int = 6, strict: bool = False) -> str | None:
    """The noun phrase that ends `before`: "we use the learning rate" -> "learning rate"."""
    s = clean_prose(before).rstrip(" ,")
    s = re.sub(
        r"(?:,?\s+(?:also|often|usually|simply|commonly|hereafter|henceforth|hence|thus|then|now|again|sometimes|typically|generally))+\s*,?$",
        "",
        s,
        flags=re.I,
    )
    s = s.rstrip(" ,")
    m = re.search(r"\b" + DETERMINERS + r"\s+((?:[A-Za-z][\w'-]*\s+){0," + str(max_words - 1) + r"}[A-Za-z][\w'-]*)$", s, re.I)
    if not m:
        return None
    prev = re.search(r"(\S+)\s*$", s[: m.start()])
    if strict and prev and prev.group(1).lower() in ("by", "from", "via", "using", "to", "of", "with", "under", "w.r.t.", "than"):
        return None  # "obtained by the theorem, denoted as $x$": the theorem is not what x denotes
    words = m.group(1).split()
    # Keep only the part after the last determiner or preposition: "gradient of the loss" -> "loss".
    for i in range(len(words) - 1, -1, -1):
        if re.fullmatch(DETERMINERS, words[i].lower()) or words[i].lower() in (
            "of",
            "in",
            "on",
            "for",
            "to",
            "by",
            "with",
            "from",
            "and",
            "or",
        ):
            words = words[i + 1 :]
            break
    if not words:
        return None
    last = words[-1].lower()
    if last in NOT_NOUN or (
        VERBISH.search(last)
        and last
        not in (
            "embedding",
            "encoding",
            "setting",
            "training",
            "learning",
            "padding",
            "pooling",
            "scaling",
            "smoothing",
            "sampling",
            "labeling",
            "mapping",
            "ranking",
            "routing",
            "matching",
            "clustering",
            "binding",
            "spacing",
        )
    ):
        return None
    if any(w.lower() in NOT_NOUN for w in words):
        return None
    return " ".join(words)


def normalize(meaning: str) -> tuple[str, ...]:
    words = []
    for w in re.findall(r"[a-z][a-z0-9-]*", meaning.lower()):
        if w in STOPWORDS:
            continue
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        words.append(w)
    return tuple(words)


# Words that name the same idea, so "ratio of kept tokens" and "proportion of remaining tokens" are not a clash.
SYNONYMS = [
    {"embedding", "representation", "feature", "encoding", "latent", "code"},
    {"ratio", "proportion", "fraction", "percentage", "rate", "share"},
    {"distance", "metric", "dissimilarity", "divergence"},
    {"risk", "loss", "error", "cost", "objective"},
    {"probability", "likelihood", "frequency", "distribution", "density", "law", "chance"},
    {"network", "model", "net", "classifier", "predictor", "estimator", "encoder", "decoder"},
    {"weight", "coefficient", "parameter"},
    {"set", "collection", "space", "family", "class", "group"},
    {"dimension", "dimensionality", "size", "length", "width"},
    {"number", "count", "amount", "total"},
    {"step", "iteration", "epoch", "round", "time", "timestep"},
    {"label", "target", "class", "category", "annotation"},
    {"state", "observation"},
    {"policy", "agent", "controller"},
    {"mean", "average", "expectation", "centroid", "center", "prototype"},
    {"variance", "noise", "std", "deviation"},
    {"graph", "network"},
    {"token", "word", "vocabulary"},
]
_SYN = {}
for _i, _group in enumerate(SYNONYMS):
    for _w in _group:
        _SYN.setdefault(_w, set()).add(_i)
GENERIC |= {"linear", "nonlinear", "convex", "continuous", "differentiable", "smooth", "bounded", "finite", "infinite",
            "discrete", "optimal", "unique", "lipschitz", "measurable", "symmetric", "orthogonal", "diagonal"}  # fmt: skip


def content(meaning: str) -> set[str]:
    raw = {w for w in re.findall(r"[a-z][a-z0-9-]*", meaning.lower().replace("/", " ")) if w not in STOPWORDS}
    keep = {w for w in raw if w not in GENERIC}
    return {w for w in normalize(" ".join(keep)) if w not in GENERIC}


def _syn(x: str, y: str) -> bool:
    return bool(_SYN.get(x, set()) & _SYN.get(y, set()))


def _acronym(word: str, other: str) -> bool:
    letters = "".join(w[0] for w in re.findall(r"[A-Za-z]+", other)).lower()
    return len(word) >= 2 and word.isupper() and word.lower() in letters


def same_meaning(a: str, b: str) -> bool:
    na, nb = set(normalize(a)), set(normalize(b))
    if not na or not nb:
        return True
    return na <= nb or nb <= na or len(na & nb) / len(na | nb) >= 0.5


def clearly_different(a: str, b: str) -> bool:
    """Two meanings that share no content word ("dimension" vs "distance"), ignoring generic words."""
    ca, cb = content(a), content(b)
    if not ca or not cb:
        return False
    na, nb = set(normalize(a)), set(normalize(b))
    if na & nb - {"the"} and (ca & cb or len(na & nb) >= 2):
        return False
    for x in ca:
        for y in cb:
            if x[:5] == y[:5] or (len(x) >= 3 and y.startswith(x)) or (len(y) >= 3 and x.startswith(y)) or _syn(x, y):
                return False
    for w in re.findall(r"[A-Za-z]+", a):
        if _acronym(w, b):
            return False
    for w in re.findall(r"[A-Za-z]+", b):
        if _acronym(w, a):
            return False
    return True


# ---------------------------------------------------------------------------- patterns around a math span

LET_BEFORE = re.compile(
    r"(?:\blet(?:ting)?|\blet us denote|\bwe denote|\bdenote\s+by|\bwe write|\bwe use|\bwe define|\bdefine)\s*$", re.I
)
DENOTE_BY_BEFORE = re.compile(
    r"\b(?:we\s+)?(?:denote|denoting|write|writing|represent|representing|call|refer to|notate|symbolize)s?\s+([^.;:]{2,80}?)\s+(?:by|as|with|using)\s*$",
    re.I,
)
DENOTED_BEFORE = re.compile(
    r"(.{0,80}?)\s*,?\s*(?:\(|\b)(?:denoted|represented|written|indicated|referred to|abbreviated|parameteri[sz]ed|named|called|termed|symboli[sz]ed|notated|labell?ed|expressed)\s+(?:by|as|with)?\s*$",
    re.I,
)
WEAK_INTRO_BEFORE = re.compile(
    r"\b(?:suppose|assume|consider|given|fix|for (?:any|all|every|each|some)|there (?:is|exists?|are))\s*$", re.I
)
CONTEXT_BEFORE = re.compile(
    r"(?:^|(?<!\be\.g)(?<!\bi\.e)(?<!w\.r\.t)(?<!\bcf)(?<!\betc)(?<!\bresp)(?<!\bvs)(?<!\bwrt)[.;:]\s*|\bwhere\s*,?\s*|\bwith\s*|\band\s*|\bhere\s*,?\s*|,\s*|\bwhile\s*|\bwhereas\s*|\bin which\s*|\bwhen\s*)$",
    re.I,
)
APPOSITIVE_BEFORE = re.compile(r"\b" + DETERMINERS + r"\s+((?:[A-Za-z][\w'-]*\s+){0,4}[A-Za-z][\w'-]*)\s*,?\s*$", re.I)

DEFINE_AFTER = re.compile(
    r"^\s*,?\s*(?:which\s+)?(?:denotes?|denoting|represents?|representing|stands? for|refers? to|indicates?|signif(?:y|ies)|is short for"
    r"|is defined as|are defined as|is called|are called|is termed|are termed|is known as|is referred to as|is named"
    r"|is used to denote|are used to denote|is the notation for|be|to be|to denote|to represent|to indicate|is the set of|are the set of)\b\s*(.*)",
    re.I | re.S,
)
IS_AFTER = re.compile(r"^\s*,?\s*(?:is|are|was|were)\s+(?:(?:an?|the|our|its|their|some|any)\s+)(.*)", re.I | re.S)
FORMULA_AFTER = re.compile(r"^\s*(?:is|are)\s+(?:defined|given|computed|calculated|obtained)\s+(?:as|by)\b", re.I)
APPOSITIVE_AFTER = re.compile(r"^\s*,\s*(?:the|an?|our)\s+(.*)", re.I | re.S)
RESPECTIVELY = re.compile(r"\brespectively\b", re.I)


def split_meanings(phrase_text: str, n: int) -> list[str | None]:
    """'the input and output, respectively' with n=2 -> ['input', 'output']."""
    s = clean_prose(phrase_text)
    s = re.split(r"[.;:()]|\$", s)[0]
    s = RESPECTIVELY.sub("", s)
    parts = [p for p in re.split(r",\s*(?:and\s+)?|\s+and\s+", s) if p.strip()]
    if len(parts) < n:
        return [None] * n
    return [noun_phrase(p) for p in parts[:n]]


_PREPOSITIONS = {"of", "from", "by", "in", "on", "to", "with", "for", "over", "under", "at", "into", "between", "among",
                 "than", "w.r.t", "wrt", "about", "across", "through", "via", "within", "without", "along", "onto",
                 "towards", "toward", "against", "after", "before", "per", "except", "besides", "including", "like",
                 "unlike", "beyond", "around", "near", "upon", "inside", "outside", "throughout", "during"}  # fmt: skip


def is_subject(before: str) -> bool:
    """Is a math span that follows `before` the subject of the next verb? ("where $x$ denotes": yes;
    "the output of the distribution $G$ represents": no, the subject is "the output")."""
    if CONTEXT_BEFORE.search(before) or LET_BEFORE.search(before):
        return True
    m = re.search(r"(\S+)\s+" + DETERMINERS + r"\s+(?:[A-Za-z][\w'-]*\s+){0,3}[A-Za-z][\w'-]*\s*,?\s*$", before, re.I)
    if m:
        return m.group(1).lower().rstrip(".,") not in _PREPOSITIONS
    return bool(re.search(r"(?:^|[.;:!?]\s*)" + DETERMINERS + r"\s+(?:[A-Za-z][\w'-]*\s+){0,3}[A-Za-z][\w'-]*\s*$", before, re.I))


_ABBREV_END = re.compile(r"(?:\be\.g|\bi\.e|w\.r\.t|\bcf|\betc|\bresp|\bvs|\bEq|\bSec|\bFig|\bal)\.\s*$", re.I)


def sentence_start(before: str) -> bool:
    return bool(re.search(r"(?:^|[.;:!?])\s*$", before)) and not _ABBREV_END.search(before)


_VERBS_S = set(
    """appears means holds follows satisfies denotes represents is has contains maps takes gives becomes remains
depends increases decreases converges equals exists varies grows goes changes indicates corresponds refers belongs lies
tends uses makes yields returns outputs produces computes controls determines measures captures encodes defines includes
consists does needs requires reaches achieves gets shows sets stays approaches serves acts plays lets allows ensures
implies exceeds matches scales runs works stands describes specifies""".split()
)
_SUBJECTS = {
    "we",
    "i",
    "you",
    "they",
    "it",
    "one",
    "he",
    "she",
    "to",
    "can",
    "will",
    "may",
    "must",
    "should",
    "would",
    "could",
    "might",
    "shall",
    "also",
    "then",
    "not",
    "first",
    "now",
    "simply",
    "further",
    "only",
    "please",
}
_ING_NOUNS = {"embedding", "encoding", "setting", "training", "learning", "padding", "pooling", "scaling", "smoothing",
              "sampling", "labeling", "mapping", "ranking", "routing", "matching", "clustering", "binding", "spacing",
              "string", "rating", "ring", "thing", "king", "wing", "ceiling"}  # fmt: skip


def bare_noun_before(before: str) -> str | None:
    """'selects action' -> 'action', 'worst-case perturbations' -> 'worst-case perturbations' (no determiner)."""
    s = clean_prose(before).rstrip(" ,")
    m = re.search(r"((?:[A-Za-z][\w'-]*\s+){0,2}[A-Za-z][\w'-]{2,})$", s)
    if not m:
        return None
    words = m.group(1).split()
    head = s[: m.start()].split()[-1:] + words
    for i in range(len(head) - 1):  # "we optimize $x$": a verb after a subject, not a noun
        if head[i].lower() in _SUBJECTS:
            words = head[i + 2 :] if i + 1 < len(head) else []
    if not words:
        return None
    for i in range(len(words) - 1, -1, -1):  # "data over time" -> "time"
        if words[i].lower() in _PREPOSITIONS:
            words = words[i + 1 :]
            break
    while words and (
        words[0].lower() in NOT_NOUN
        or words[0].lower() in _PREPOSITIONS
        or VERBISH.search(words[0].lower())
        and words[0].lower() not in _ING_NOUNS
    ):
        words = words[1:]
    if not words:
        return None
    last = words[-1].lower()
    if last in NOT_NOUN or last in _PREPOSITIONS or last in ("all", "any", "every", "each", "some", "no", "and", "or"):
        return None
    if VERBISH.search(last) and last not in _ING_NOUNS:
        return None
    if re.fullmatch(
        r"(?:eq|eqs|equation|fig|figure|table|section|sec|appendix|theorem|lemma|step|line|algorithm|page|ref)s?", last
    ):
        return None
    return " ".join(words)


COUNT_AFTER = re.compile(r"^\s*(?:-?\s*)?((?:[a-z][\w-]*\s+){0,2}[a-z][\w-]*s)\b", re.I)


def count_noun_after(after: str) -> str | None:
    """'$n$ samples' -> 'number of samples', '$K$ classes' -> 'number of classes'."""
    m = COUNT_AFTER.match(clean_prose(after))
    if not m:
        return None
    words = m.group(1).split()
    if any(w.lower() in NOT_NOUN or w.lower() in _PREPOSITIONS or w.lower() in _VERBS_S for w in words):
        return None
    nxt = clean_prose(after)[m.end() :].split()[:1]
    if nxt and nxt[0].lower() in (
        "the",
        "a",
        "an",
        "that",
        "to",
        "this",
        "these",
        "our",
        "its",
        "their",
        "it",
        "us",
        "how",
        "whether",
    ):
        return None  # "$f$ maps the input": a verb
    if words[-1].lower() in ("is", "has", "was", "does", "its", "this", "thus", "times", "steps?"):
        return None
    return "number of " + " ".join(words)
