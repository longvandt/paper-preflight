"""Anonymity module: things that reveal who wrote a double-blind submission."""

from __future__ import annotations

import re
from collections.abc import Iterator

from ..model import Document, Finding, Location, Severity
from ..registry import Context, rule
from . import finding_at, phrase_regex, snippet

MODULE = "anonymity"


def _non_overlapping(text: str, patterns: list[re.Pattern], gap: int = 0) -> list[re.Match]:
    """Matches of several patterns, keeping only the first of any that overlap (or sit within `gap` chars)."""
    matches = sorted((m for pat in patterns for m in pat.finditer(text)), key=lambda m: (m.start(), -m.end()))
    kept: list[re.Match] = []
    for m in matches:
        if kept and m.start() <= kept[-1].end() + gap:
            continue
        kept.append(m)
    return kept


_ANON_VALUES = {"", "anonymous", "anonymous author", "anonymous authors", "anonymous author(s)", "anon", "none", "unknown"}

# --------------------------------------------------------------------- ANON001


@rule(
    "ANON001",
    "pdf-metadata-author",
    MODULE,
    "error",
    "The PDF's Author field or XMP creator names someone. LaTeX often copies \\author into it.",
    kinds=("pdf",),
)
def pdf_metadata_author(doc: Document, ctx: Context) -> Iterator[Finding]:
    hint = (
        "In LaTeX, add \\hypersetup{pdfauthor={}} and drop the pdfusetitle option, "
        "or strip metadata after building, e.g. `exiftool -all:all= paper.pdf`."
    )
    author = doc.metadata.get("Author", "").strip()
    if author.lower() not in _ANON_VALUES:
        yield Finding(
            "ANON001",
            Severity.ERROR,
            f'PDF metadata Author is "{author}"',
            Location(doc.name, where="PDF metadata"),
            hint=hint,
        )
    if doc.xmp:
        m = re.search(r"<dc:creator>(.*?)</dc:creator>", doc.xmp, re.DOTALL)
        if m:
            names = [
                re.sub(r"<[^>]+>", "", li).strip() for li in re.findall(r"<rdf:li[^>]*>(.*?)</rdf:li>", m.group(1), re.DOTALL)
            ]
            names = [n for n in names if n and n.lower() not in _ANON_VALUES]
            if names:
                yield Finding(
                    "ANON001",
                    Severity.ERROR,
                    "XMP metadata lists creator: " + ", ".join(f'"{n}"' for n in names),
                    Location(doc.name, where="XMP metadata"),
                    hint=hint,
                )


# --------------------------------------------------------------------- ANON002

_ACK_HEADING_PDF = re.compile(
    r"^\s*(?:\d+\s+)?(?:[A-Z]?\d*\.?\s*)?(a ?cknowledge?ments?|f ?unding|f ?unding\s+statement)\s*:?\s*(?:\d{1,4})?\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_ACK_HEADING_TEX = re.compile(r"\\(?:section|subsection|paragraph)\*?\s*\{\s*(acknowledge?ments?|funding)\s*\}", re.IGNORECASE)
_FUNDING_PATTERNS = [
    re.compile(
        r"\b(?:this|the|our)\s+(?:work|research|project|study)\s+(?:was|is|has\s+been)\s+"
        r"(?:\w+\s+){0,2}(?:supported|funded|sponsored)\s+(?:in\s+part\s+)?by\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:grant|award|contract|project)\s+(?:no\.?|number|nr\.?|#)\s*:?\s*[A-Z0-9][A-Z0-9/\-.]{3,}", re.IGNORECASE),
    re.compile(r"\bwe\s+(?:would\s+like\s+to\s+|also\s+|sincerely\s+|warmly\s+)?thank\b", re.IGNORECASE),
    re.compile(
        r"\bwe\s+(?:gratefully\s+)?acknowledge\s+(?:the\s+)?(?:\w+\s+)?(?:support|funding|financial|computing|compute)\b",
        re.IGNORECASE,
    ),
]


@rule(
    "ANON002",
    "acknowledgements",
    MODULE,
    "warning",
    "An acknowledgements or funding section, a grant number, or thanks to named people. "
    "Most double-blind venues want these removed until camera-ready.",
)
def acknowledgements(doc: Document, ctx: Context) -> Iterator[Finding]:
    hint = "Remove acknowledgements and grant numbers from the submission version; add them back at camera-ready."
    if doc.kind == "pdf":
        for i, raw in enumerate(doc.pages, start=1):
            m = _ACK_HEADING_PDF.search(raw)
            if m:
                yield Finding(
                    "ANON002",
                    Severity.WARNING,
                    f'"{m.group(1).strip()}" section in the submission',
                    Location(doc.name, page=i),
                    snippet=snippet(raw, m.start(), m.end()),
                    hint=hint,
                )
    else:
        for chunk in doc.chunks():
            # NeurIPS's `ack` environment is hidden automatically in review mode, so it is not flagged.
            for m in _ACK_HEADING_TEX.finditer(chunk.text):
                yield finding_at("ANON002", "warning", f'"{m.group(1)}" section in the submission', chunk, m, hint)
    for chunk in doc.chunks(include_meta=False):
        for m in _non_overlapping(chunk.text, _FUNDING_PATTERNS, gap=80):
            yield finding_at("ANON002", "warning", "Funding or thanks that may identify the authors", chunk, m, hint)


# --------------------------------------------------------------------- ANON003

_URL_RE = re.compile(
    r"(?:https?://|www\.)[^\s<>\"'{}\\]+|(?<![\w./])(?:github|gitlab|bitbucket)\.(?:com|org)/[^\s<>\"'{}\\]+",
    re.IGNORECASE,
)
_SAFE_HOSTS = (
    "anonymous.4open.science",
    "openreview.net",
    "arxiv.org",
    "doi.org",
    "dx.doi.org",
    "aclanthology.org",
    "creativecommons.org",
    "w3.org",
    "ns.adobe.com",
    "purl.org",
)
_TRACKING_HOSTS = (
    "dropbox.com",
    "drive.google.com",
    "docs.google.com",
    "onedrive.live.com",
    "1drv.ms",
    "bit.ly",
    "tinyurl.com",
    "box.com",
)
_PERSONAL_RE = re.compile(
    r"\.github\.io\b|sites\.google\.com|/~\w|\bpeople\.|\bhomes?\.|\bwww\.\w+\.(?:me|name)\b", re.IGNORECASE
)
_CODE_HOST_RE = re.compile(r"(?:github|gitlab|bitbucket)\.(?:com|org)/([\w.-]+)", re.IGNORECASE)
_HF_RE = re.compile(r"huggingface\.co/(?:datasets/|spaces/)?([\w.-]+)/", re.IGNORECASE)
_OWN_CONTEXT_RE = re.compile(
    r"\b(?:our|code|implementation|project\s+page|available|released|release|repository|demo)\b", re.IGNORECASE
)


_OUR_RE = re.compile(r"\bour\b", re.IGNORECASE)


def _host(url: str) -> str:
    u = re.sub(r"^(?:https?://)?(?:www\.)?", "", url.lower())
    return u.split("/")[0]


# Organisations whose public repositories and models papers cite all the time. A link to them says nothing about
# who wrote the paper (unless the text calls it "our code", which is still checked).
_WELL_KNOWN_ACCOUNTS = {
    a.lower()
    for a in """
    openai google google-research google-deepmind deepmind facebookresearch facebook meta-llama metaresearch microsoft
    azure nvidia NVlabs apple amazon-science aws awslabs ibm intel huggingface pytorch tensorflow keras jax-ml
    mistralai anthropics allenai salesforce laion BAAI THUDM Qwen deepseek-ai bigscience bigcode EleutherAI
    stanford-crfm tatsu-lab lmsys open-mmlab openai-community stabilityai CompVis runwayml mosaicml databricks
    tiiuae 01-ai baichuan-inc internlm OpenGVLab microsoft-research princeton-nlp lm-sys sentence-transformers
    datasets mlfoundations openimages kaggle
    """.split()
}
_REF_HEADING_RE = re.compile(
    r"^[ \t]*(?:\d{1,4}[ \t]+)?(?:R ?EFERENCES|References|Bibliography|B ?IBLIOGRAPHY)[ \t]*\d{0,4}[ \t]*$", re.M
)
_FILE_PATH_RE = re.compile(r"/[^/]+\.(?:pdf|html?|php|txt|ps|zip|tar|gz)$", re.IGNORECASE)


_YEAR_ENTRY_RE = re.compile(r"\b(?:19|20)\d\d[a-z]?[.,)]")


def _reference_pages(doc: Document) -> tuple[int, int, set[int]] | None:
    """Where the bibliography is: (first page, offset of its heading in that page's normalized text, all its pages).

    The bibliography runs from its heading until the first page that no longer reads like a list of references
    (few "2021." style years), which is where an appendix usually starts.
    """
    from ..model import normalize_pdf_text

    for i, raw in enumerate(doc.pages, start=1):
        m = _REF_HEADING_RE.search(raw)
        if not m:
            continue
        pages = {i}
        for j in range(i + 1, len(doc.pages) + 1):
            if len(_YEAR_ENTRY_RE.findall(doc.pages[j - 1])) < 8:
                break
            pages.add(j)
        return i, len(normalize_pdf_text(raw[: m.start()])), pages
    return None


@rule(
    "ANON003",
    "identifying-links",
    MODULE,
    "warning",
    "Links that can reveal or track the authors: personal pages, named GitHub/GitLab/Hugging Face "
    "accounts, and file hosts that log downloads (Dropbox, Google Drive).",
)
def identifying_links(doc: Document, ctx: Context) -> Iterator[Finding]:
    seen: set[str] = set()
    flagged_spans: list[tuple[int | None, int, int]] = []  # printed URLs already reported: (page, start, end)
    refs = _reference_pages(doc) if doc.kind == "pdf" else None
    page_chunks = {c.page: c for c in doc.chunks(include_meta=False)} if doc.kind == "pdf" else {}
    for link_chunk in doc.chunks():
        if link_chunk.where in ("PDF metadata", "XMP metadata"):
            continue
        for m in _URL_RE.finditer(link_chunk.text):
            chunk, hidden_link = link_chunk, link_chunk.where == "hyperlink"
            url = m.group(0).rstrip(".,;:)]}")
            key = url.lower().rstrip("/")
            if key in seen:
                continue
            host = _host(url)
            if any(host == h or host.endswith("." + h) for h in _SAFE_HOSTS):
                continue
            if any(a.lower() in url.lower() for a in ctx.allow_urls):
                continue
            if hidden_link and chunk.page in page_chunks:
                # If the address is also printed on the page, judge it by the words around the printed copy. The
                # printed copy may be broken across lines ("https://github. com/x") or, in NeurIPS review mode,
                # carry line numbers ("https:85 //github.com/x"), which the plain URL pattern above misses.
                bare = re.sub(r"^(?:https?://)?(?:www\.)?", "", url.rstrip("/"))[:40]
                printed = re.compile(r"(?:\s?\d{0,4}\s?)".join(re.escape(ch) for ch in bare), re.IGNORECASE)
                pm = printed.search(page_chunks[chunk.page].text)
                if pm:
                    if any(p == chunk.page and a < pm.end() and pm.start() < b for p, a, b in flagged_spans):
                        continue
                    chunk, m, hidden_link = page_chunks[chunk.page], pm, False
            if refs is None or (chunk.page or 0) not in refs[2]:
                in_refs = False
            elif hidden_link or chunk.page != refs[0]:  # link annotations carry no position on the page
                in_refs = True
            else:
                in_refs = m.start() >= refs[1]
            # Only look back to the start of the current sentence, at most 100 characters.
            before = re.split(r"[.!?]\s", chunk.text[max(0, m.start() - 100) : m.start()])[-1]
            # In the bibliography, "available at" describes other people's work; only "our" counts there.
            own = bool((_OUR_RE if in_refs else _OWN_CONTEXT_RE).search(before))
            if any(host == h or host.endswith("." + h) for h in _TRACKING_HOSTS):
                seen.add(key)
                flagged_spans.append((chunk.page, m.start(), m.end()))
                yield finding_at(
                    "ANON003",
                    "warning",
                    f"File-sharing or short link can track reviewers: {url}",
                    chunk,
                    m,
                    "Venues such as ACL and ICLR forbid links that log visitors. Put the files in the supplementary "
                    "material or use https://anonymous.4open.science.",
                )
            elif _PERSONAL_RE.search(url) and (own or not (in_refs or _FILE_PATH_RE.search(url))):
                # Course notes, datasets and papers hosted on someone's page are cited, not owned.
                seen.add(key)
                flagged_spans.append((chunk.page, m.start(), m.end()))
                yield finding_at(
                    "ANON003",
                    "warning",
                    f"Link to what looks like a personal page: {url}",
                    chunk,
                    m,
                    "Remove it or replace it with an anonymized copy.",
                )
            elif (cm := _CODE_HOST_RE.search(url) or _HF_RE.search(url)) and (
                own or (hidden_link and not in_refs and cm.group(1).lower() not in _WELL_KNOWN_ACCOUNTS)
            ):
                seen.add(key)
                flagged_spans.append((chunk.page, m.start(), m.end()))
                yield finding_at(
                    "ANON003",
                    "warning",
                    f'Link to the "{cm.group(1)}" account may reveal who you are: {url}',
                    chunk,
                    m,
                    "Share code through https://anonymous.4open.science or the supplementary zip. "
                    "If this is someone else's project, add it to allow_urls in blindlint.toml.",
                )


# --------------------------------------------------------------------- ANON004

_W = r"\s+"
_STRONG_NOUN = r"(?:work|works|paper|papers|publication|publications|study|studies|research|article|articles)"
_WEAK_NOUN = (
    r"(?:work|works|paper|papers|study|studies|publication|publications|research|approach|method|methods|"
    r"model|models|system|framework|version|findings|results|analysis|article|articles)"
)
# Phrases that point at the authors' earlier publications whatever follows them.
_SELF_CITE_STRONG = [
    re.compile(
        r"\b(?:our|my)" + _W + r"(?:own" + _W + r")?(?:previous|prior|earlier|past|former)" + _W + _STRONG_NOUN + r"\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:conference|preliminary|short|workshop|earlier)"
        + _W
        + r"version"
        + _W
        + r"of"
        + _W
        + r"this"
        + _W
        + r"(?:paper|work|article)\b",
        re.IGNORECASE,
    ),
]
# Phrases that also describe the paper itself ("our initial analysis", "we extend our method to video",
# "we have already shown that"), so they only count when a citation follows.
_SELF_CITE_NEEDS_CITATION = [
    re.compile(r"\b(?:in|of|from)" + _W + r"our" + _W + r"(?:work|paper|study|article)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:as|which|that)"
        + _W
        + r"we"
        + _W
        + r"(?:showed|proposed|introduced|presented|demonstrated|reported|described)"
        + _W
        + r"in\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:our|my)"
        + _W
        + r"(?:own"
        + _W
        + r")?(?:previous|prior|earlier|past|recent|preliminary|former|initial)"
        + _W
        + _WEAK_NOUN
        + r"\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bwe"
        + _W
        + r"(?:have"
        + _W
        + r")?(?:previously|recently|earlier|already)"
        + _W
        + r"(?:showed|shown|proposed|introduced|presented|demonstrated|developed|studied|reported|published|released)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:extends?|extending|builds?" + _W + r"(?:up)?on|building" + _W + r"(?:up)?on)" + _W + r"our\b"
        r"(?:" + _W + r"[\w-]+){1,2}",
        re.IGNORECASE,
    ),
]
# A citation right after the phrase (within a few words, same clause): [12], [3, 4], (Smith et al., 2023), Smith et al. (2023),
# (Smith, 2023), or \cite{...} in LaTeX source.
_CITATION_AFTER = re.compile(
    r"^[^.!?,;:\n\u2014\u2013]{0,25}?(?:\[\s*\d|\\(?:cite|citep|citet|citealp|parencite|textcite)\w*\s*[\[{]|"
    r"\(\s*[A-Z][^\s(),]+(?:\s+(?:et\s+al\.?|and\s+[A-Z][^\s(),]+))?,?\s+(?:19|20)\d\d|"
    r"[A-Z][^\s(),]+\s+et\s+al\.?\s*\(\s*(?:19|20)\d\d)"
)


def _self_citations(text: str) -> list[re.Match]:
    weak = [
        m
        for pat in _SELF_CITE_NEEDS_CITATION
        for m in pat.finditer(text)
        if _CITATION_AFTER.match(re.sub(r"\s+", " ", text[m.end() : m.end() + 120]))
    ]
    matches = sorted([m for pat in _SELF_CITE_STRONG for m in pat.finditer(text)] + weak, key=lambda m: (m.start(), -m.end()))
    kept: list[re.Match] = []
    for m in matches:
        if kept and m.start() <= kept[-1].end():
            continue
        kept.append(m)
    return kept


@rule(
    "ANON004",
    "first-person-self-citation",
    MODULE,
    "warning",
    'First-person references to your own earlier work, e.g. "our previous work [12]".',
)
def first_person_self_citation(doc: Document, ctx: Context) -> Iterator[Finding]:
    for chunk in doc.chunks(include_meta=False):
        for m in _self_citations(chunk.text):
            yield finding_at(
                "ANON004",
                "warning",
                "Self-citation in the first person",
                chunk,
                m,
                'Refer to your own work in the third person: "Smith et al. [12] showed", not "our previous work [12]".',
            )


# --------------------------------------------------------------------- ANON005

_EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b", re.IGNORECASE)
_EMAIL_BRACES_RE = re.compile(r"\{[\w.,\s+-]+\}\s*@\s*[\w-]+(?:\.[\w-]+)+", re.IGNORECASE)
_PLACEHOLDER_EMAIL = re.compile(r"@(?:example\.(?:com|org|edu)|anonymous|anon\.|domain\.com|email\.com)", re.IGNORECASE)


@rule("ANON005", "email-address", MODULE, "error", "An email address in the paper or its metadata.")
def email_address(doc: Document, ctx: Context) -> Iterator[Finding]:
    for chunk in doc.chunks():
        for pat in (_EMAIL_RE, _EMAIL_BRACES_RE):
            for m in pat.finditer(chunk.text):
                if _PLACEHOLDER_EMAIL.search(m.group(0)):
                    continue
                yield finding_at(
                    "ANON005",
                    "error",
                    f"Email address: {m.group(0)}",
                    chunk,
                    m,
                    "Remove author emails from the submission version.",
                )


# --------------------------------------------------------------------- ANON006

_STYLE_NAMES = r"(?:neurips|nips|icml|iclr|cvpr|iccv|eccv|wacv|acl|naacl|emnlp|eacl|coling|colm|aaai|ijcai|corl|tmlr|aistats|uai|kdd|sigir|www|interspeech)"
_FINAL_OPTION_RE = re.compile(
    r"\\(?:usepackage|documentclass)\s*\[([^\]]*\b(?:final|preprint|accepted|camera-?ready|nonanonymous)\b[^\]]*)\]\s*\{\s*([^}]*)\}",
    re.IGNORECASE,
)
_FINAL_MACRO_RE = re.compile(r"\\(" + _STYLE_NAMES + r"finalcopy)\b", re.IGNORECASE)


@rule(
    "ANON006",
    "camera-ready-mode",
    MODULE,
    "error",
    "The LaTeX template is in final/preprint/camera-ready mode, which prints author names.",
    kinds=("tex",),
)
def camera_ready_mode(doc: Document, ctx: Context) -> Iterator[Finding]:
    hint = "Switch the style back to review/anonymous mode for submission (e.g. drop [final]/[preprint], comment out \\iclrfinalcopy)."
    for chunk in doc.chunks():
        for m in _FINAL_OPTION_RE.finditer(chunk.text):
            pkg = m.group(2)
            if re.search(_STYLE_NAMES, pkg, re.IGNORECASE) or m.group(0).lower().startswith("\\documentclass"):
                yield finding_at(
                    "ANON006", "error", f"Template option [{m.group(1).strip()}] on {pkg.strip()} reveals authors", chunk, m, hint
                )
        for m in _FINAL_MACRO_RE.finditer(chunk.text):
            yield finding_at("ANON006", "error", f"\\{m.group(1)} turns on the camera-ready author block", chunk, m, hint)


# --------------------------------------------------------------------- ANON007


@rule(
    "ANON007",
    "identity-terms",
    MODULE,
    "error",
    "Your own names, affiliations, handles or project names, listed under `identity` in blindlint.toml "
    "or with --identity, found anywhere in the paper, its links or metadata.",
)
def identity_terms(doc: Document, ctx: Context) -> Iterator[Finding]:
    terms = [t for t in ctx.identity if t.strip()]
    if not terms:
        return
    patterns = [(t, phrase_regex(t)) for t in terms]
    for chunk in doc.chunks():
        for term, pat in patterns:
            for m in pat.finditer(chunk.text):
                yield finding_at(
                    "ANON007",
                    "error",
                    f'Identifying term "{term}"',
                    chunk,
                    m,
                    "Remove or anonymize it in the submission version.",
                )


# --------------------------------------------------------------------- ANON008

_RUNNING_HEADER_RE = re.compile(
    r"under\s+review|published\s+as|preprint|proceedings|conference\s+on|workshop|camera[- ]ready|"
    r"submitted\s+to|arxiv:|^\s*\d+\s*$|copyright|©",
    re.IGNORECASE,
)
_ABSTRACT_RE = re.compile(r"^\s*(?:\d+\s+)?abstract\b", re.IGNORECASE | re.MULTILINE)
_AFFILIATION_RE = re.compile(
    r"\b(?:universit(?:y|ät|é|à|ad|eit|y\s+of)|institut(?:e|o)?|college|school\s+of|department|dept\.|"
    r"faculty|laborator(?:y|ies)|\blab\b|research\s+(?:center|centre|institute)|academy|polytechnic|"
    r"inc\.|ltd\.?|corp(?:oration)?\.?|gmbh|google|deepmind|microsoft|meta\s+ai|openai|anthropic|nvidia|"
    r"amazon|apple|ibm\s+research|alibaba|tencent|baidu|bytedance|huawei|samsung|vinai|"
    r"\bMIT\b|\bCMU\b|\bETH\b|\bEPFL\b|\bKAIST\b|\bUCL\b|\bNUS\b|\bNTU\b)",
    re.IGNORECASE,
)
_PARTICLES = {"van", "von", "de", "der", "den", "da", "di", "du", "le", "la", "del", "dos", "bin", "binti", "al"}


def _is_name(part: str) -> bool:
    """2-4 words, each capitalized (Unicode-aware, allows LeCun, O'Neil, Jean-Luc), an initial, or a particle."""
    words = part.split()
    if not 2 <= len(words) <= 4:
        return False
    for w in words:
        if w in _PARTICLES or re.fullmatch(r"(?:[^\W\d_]\.){1,3}", w):
            continue
        if not (w[0].isupper() and re.fullmatch(r"[^\W\d_]+(?:['’\-][^\W\d_]+)*", w)):
            return False
        if w.isupper() and len(w) > 1:  # acronyms such as BERT, GPT
            return False
    return True


_FUNCTION_WORDS = re.compile(
    r"\b(?:a|an|the|of|for|in|on|with|to|via|from|by|is|are|at|towards?|beyond|using|without|we|our|this)\b"
)
_SEPARATORS = re.compile(r"\s*(?:,|;|\band\b|&|\d+|[*†‡§¶♠♣♦♥⋆∗])\s*")


# Capitalized words common in titles that are rarely names; keeps a wrapped title line from looking like authors.
_TITLE_WORDS = set(
    """large language languages model models neural network networks learning deep fields field data dataset
    attention transformer transformers vision visual image images video graph graphs generative diffusion
    reinforcement agent agents policy reasoning retrieval augmented scaling efficient robust fast sparse
    representation representations training inference benchmark benchmarks analysis optimization adaptive
    multimodal contrastive self supervised unsupervised semi zero shot few federated causal probabilistic
    bayesian stochastic gradient descent kernel kernels speech text machine translation detection segmentation
    generation recognition understanding embedding embeddings memory search planning control systems system
    estimation approach method methods framework study survey towards beyond via""".split()
)


def _looks_like_author_line(line: str) -> bool:
    """A line made only of person names, separated by commas/"and"/superscript marks."""
    if len(line) > 160 or _FUNCTION_WORDS.search(line):
        return False
    if any(w.lower().strip(".-") in _TITLE_WORDS for w in re.findall(r"[A-Za-z][\w.-]*", line)):
        return False
    parts = [p for p in _SEPARATORS.split(line) if p and p.strip()]
    if not parts:
        return False
    return all(_is_name(p.strip()) for p in parts)


def front_matter_lines(first_page: str) -> list[str]:
    """Lines on page 1 above the abstract, minus running headers. The first one is assumed to be the title."""
    m = _ABSTRACT_RE.search(first_page)
    head = first_page[: m.start()] if m else "\n".join(first_page.splitlines()[:15])
    lines = [ln.strip() for ln in head.splitlines() if ln.strip()]
    return [ln for ln in lines if not _RUNNING_HEADER_RE.search(ln)]


@rule(
    "ANON008",
    "author-block",
    MODULE,
    "error",
    "Page 1 shows author names or affiliations above the abstract instead of an anonymous placeholder. "
    "Works without any --identity terms.",
    kinds=("pdf",),
)
def author_block(doc: Document, ctx: Context) -> Iterator[Finding]:
    if not doc.pages:
        return
    lines = front_matter_lines(doc.pages[0])
    if any(re.search(r"\banonymous\b|\banon\.?\s+(?:authors?|submission)", ln, re.I) for ln in lines):
        return
    body = lines[1:]  # skip the title line
    affiliations = [ln for ln in body if _AFFILIATION_RE.search(ln)]
    names = [ln for ln in body if ln not in affiliations and _looks_like_author_line(ln)]
    if not names and not affiliations:
        return
    shown = list(dict.fromkeys(names + affiliations))[:4]
    what = " and ".join(w for w, found in (("author names", names), ("affiliations", affiliations)) if found)
    yield Finding(
        "ANON008",
        Severity.ERROR,
        f"Page 1 seems to list {what} instead of an anonymous author block",
        Location(doc.name, page=1),
        snippet=" | ".join(shown),
        hint='Compile with the venue\'s review/anonymous option so the author block reads "Anonymous Authors". '
        "If these lines are not names, add ANON008 to ignore.",
    )
