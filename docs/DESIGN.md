# blindlint design

Status: v0.2 (numbers module), December 2026.

## Goal

A linter you run on a paper before you press Submit. It catches the mistakes that get papers desk rejected for
procedure rather than content: leaked author identity, a main text over the page limit, a missing required
section. Later modules add checks that numbers in the paper match the experiment logs and that math notation is
used consistently.

Non-goals: writing or rewriting text, grammar checking, LaTeX formatting (margins, fonts), and anything that
uploads the paper to a server. Everything runs locally.

## Prior art (checked 2026-12-04)

| Tool | What it does | Gap |
|---|---|---|
| [acl-org/aclpubcheck](https://github.com/acl-org/aclpubcheck) (≈1.1k stars) | Format checks for *CL camera-ready PDFs: margins, fonts, page limits | ACL family only, camera-ready, no anonymity checks |
| [google-research/arxiv-latex-cleaner](https://github.com/google-research/arxiv-latex-cleaner) (≈7.2k stars) | Removes comments and unused files from LaTeX before arXiv upload | Cleans source; does not report identity leaks in the PDF |
| Small 2026 projects: `papercheck` (two repos), `submission-check`, `paperkit-engines`, `Paper-Cleaner` (0–7 stars each) | LaTeX linters or Claude Code skills with some anonymity checks | No traction, mostly LaTeX-only or tied to one AI tool, no venue rules with sources |
| Citation checkers: `RefExists`, `diogenes`, `citepilot` | Detect fabricated references | Single purpose; a possible later module or integration |
| Results-into-LaTeX pipelines: [PaperOps](https://github.com/RAIL-group/paperops-demo), [Reproducible Science with LaTeX](https://arxiv.org/abs/2010.01482), the "never transcribe numbers again" macro pattern, [Re-Pro](https://github.com/FMatti/Re-Pro) | Generate `\newcommand` macros or whole tables from experiment code | Only help if the paper is written that way from the start; nothing checks a hand-edited paper, or the PDF, against the logs |
| [statcheck](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC7540394/) | Recomputes p-values from reported test statistics (psychology, APA style) | Internal statistics only; no link to result files, not for ML metrics |

Research backs the problem: [De-anonymization of authors through arXiv submissions](https://arxiv.org/abs/2007.00177)
and [Hidden Secrets in the arXiv (2026)](https://arxiv.org/abs/2604.20927) document how often submissions and
source files leak identity.

Positioning: venue-agnostic, works on the PDF reviewers actually see as well as on the LaTeX source, every venue
number links to its official source, and it runs in CI with inline annotations.

## Inputs

- **PDF** (primary). Text per page via `pypdf`, the info dictionary, the XMP packet, and link annotations (URLs
  hidden behind `\href` text are invisible in extracted text, so they are read separately).
- **LaTeX** (`main.tex` or a project folder). Follows `\input`/`\include` from the main file, strips `%` comments
  while keeping line numbers. Page rules need a PDF; template-mode rules need the source.

Both become a `Document`, which exposes `chunks()`: text units that remember their file, page or line, so a regex
match maps straight back to a location.

## Rules (v0.1)

| ID | Severity | Input | Check |
|---|---|---|---|
| ANON001 | error | PDF | Author in PDF info or XMP `dc:creator` |
| ANON002 | warning | both | Acknowledgements or funding section; "supported by…", grant numbers, "we thank" |
| ANON003 | warning | both | Links to personal pages, named GitHub/GitLab/HF accounts in a "code is available" context, tracking file hosts |
| ANON004 | warning | both | First-person self-citation ("our previous work [12]", "we previously proposed") |
| ANON005 | error | both | Email addresses, including `{a,b}@lab.org` |
| ANON006 | error | LaTeX | Template in final/preprint mode (`[final]`, `\iclrfinalcopy`, …) |
| ANON007 | error | both | User-supplied identity terms (names, affiliations, handles) anywhere, including metadata and links |
| ANON008 | error | PDF | Names or affiliations above the abstract on page 1 (no identity terms needed) |
| PAGE001 | error | PDF | Main text longer than the venue allows |
| PAGE002 | per venue | both | Required sections missing (ACL "Limitations", NeurIPS checklist) |
| PAGE003 | error | PDF | Whole PDF longer than the venue's total cap, references included |
| WORD001 | error | both | Main text (abstract to the first exempt heading) over `max_words`; PDF counts up to 10% over are warnings |
| WORD002 | error | both | Abstract over `max_abstract_words` |
| NUM001 | error | LaTeX | `\pfnum` value differs from its result at the printed precision |
| NUM002 | error | LaTeX | `\pfnum` key missing from the result files, or ambiguous |
| NUM003 | warning | LaTeX | Truncated or double-rounded value |
| NUM004 | warning | LaTeX | One key printed with values that cannot both round from the same result |
| NUM005 | warning | LaTeX | Untraced decimal numbers in tables (only once `\pfnum` is used, or `require_tables`) |
| NUM006 | warning | both | Abstract number that the body only has in a near, inconsistent form |
| NUM007 | warning | LaTeX | Table column where a few values have fewer decimals than the rest |
| NUM008 | error | LaTeX | Missing or unreadable result file, malformed `\pfnum`; warning when `\pfnum` is used with no result files |

Page counting: the main text ends at the first heading, alone on its line, that the venue exempts (References,
Appendix, plus per-venue ones like Limitations or Ethics Statement). If the text before that heading on its page
is short (under 300 letters), that page is not counted. This is a heuristic; it is reported with the heading it
used so the author can check it.

Venues are data, one TOML file per venue in `src/blindlint/venues/data/`, so people can add one without
writing Python. The loader checks each file against a strict schema (unknown keys, bad types, missing `source`,
duplicate aliases all fail), and CI runs `blindlint venues --validate` and checks that `docs/VENUES.md` matches
`blindlint venues --markdown`. Each file has `rules_year`, `review` (double-blind, single-blind or open), `source`
(official URL) and `checked` (date); a file without `checked` is shown as unverified everywhere. When the
official page blocks scripts, `archive` holds the Wayback snapshot that was read, and the venue is labelled
"from an archived copy" so readers know the rules may be older than the live page. Optional
`max_total_pages` caps the whole PDF (PAGE003), and `appendix_counts` stops appendices from ending the main text.
`max_words` and `max_abstract_words` (WORD001, WORD002) cover journals that count words: from a PDF the text
between the abstract and the first exempt heading is counted, line numbers dropped and hyphenation joined; from
LaTeX the flattened source is counted with figures, tables, math, citations and labels removed. `kind` is
conference, journal or workshop.
A single-blind venue switches off the anonymity module. Search (`blindlint venues QUERY`, the web picker, and
"did you mean" on a wrong `--venue`) ranks exact key or alias, then prefix, then phrase or all-words match over
names, full names and fields, then close spellings.

## Output

- `text` (default): grouped by file, severity, rule, location, snippet, fix hint.
- `json`: for scripts and editors.
- `github`: `::error file=…::` workflow commands, so findings show up as annotations on a PR.

Exit code 1 if anything at or above `--fail-on` (default `error`) is found, 2 for usage or load errors.

Configuration in `blindlint.toml` (searched from the current directory up): `venue`, `max_pages`, `identity`,
`allow_urls`, `ignore`. Identity terms belong in this file rather than in CI logs.

## Extending: modules and plugins

A rule is a function `(Document, Context) -> Iterable[Finding]` registered with `@rule(id, name, module, severity,
description, kinds)`. Built-in modules are imported from `blindlint.rules`. Third-party packages add modules
through the `blindlint.rules` entry-point group:

```toml
[project.entry-points."blindlint.rules"]
numbers = "my_package.numbers_rules"
```

Planned modules use the same interface:

- **numbers (NUM…)**: implemented in v0.2, see below.
- **notation (NOT…)**: implemented, see below.
- **citations (CITE…)**: implemented; see "Citations module" below.

## Citations module (CITE001–009)

The only module that uses the network, and only with `--online` (or `online = true`, or the checkbox in the
web UIs). `Context.online` is false by default and the rules return nothing without it.

Layout, in `blindlint/citations/`:

- `bibtex.py`: a dependency-free BibTeX reader (nested braces, `@string`, `#`, LaTeX accents).
- `refs.py`: turns a document into `Reference`s. LaTeX: the `.bib` files named by `\bibliography`/
  `\addbibresource`, restricted to cited keys, plus `\bibitem` lists. PDF: the text after a "References" heading,
  split into entries by `[n]`, `n.` or, for author–year styles, by "previous line ends a sentence and contains a
  year, this line starts with a name and not with In/Proceedings/arXiv…". Title, year, DOI and arXiv ID are
  pulled out with regexes; the title is a best guess and matching also searches the raw text for it.
- `sources.py`: Crossref, DBLP, Semantic Scholar, OpenAlex, arXiv and the doi.org handle API. Each source only
  builds request URLs and parses bodies; none does I/O.
- `verify.py`: `lookup(ref)` is a generator that yields `Request`s and receives `Response`s. The command line
  drives it with urllib (`http.py`: per-source spacing, Retry-After on 429/5xx, 30-day disk cache keyed by URL,
  bot-wall HTML treated as a failure). The browser demo drives the same generator from JavaScript through
  `api.CitationSession`, because Pyodide cannot open sockets and must use `fetch`, and only for sources that send
  CORS headers.
- `match.py`: normalised titles compared with `difflib` (also against every window of the raw reference text of
  about the title's length), author overlap on family names (either order, so swapped Chinese names still match),
  year within ±1.

Decisions per reference: `verified` (some record matches title, an author and the year), `bad_id`/`wrong_id`
(CITE001), `not_found` (CITE002, downgraded to a note for books, theses, reports), `authors` (CITE003: the title
exists, the authors do not), `year` (CITE004), `unchecked` when no source answered (counted in the CITE005
summary, which becomes a warning). A failed source never produces a "not found" on its own: at least one source
must have answered.

Sources and limits as observed on 2026-12-04: Crossref's public pool advertised 1 request/s in its headers (the
docs say 5; a `contact` email moves you to the polite pool), OpenAlex works without a key but meters searches
against a small daily budget, Semantic Scholar's keyless pool often answers 429, DBLP served a bot check to a
cloud IP, and arXiv asks for one request every 3 s. Hence the order Crossref → DBLP → Semantic Scholar →
OpenAlex → arXiv, stopping at the first agreeing record.

After the lookups (`pipeline.py`, one generator for the whole online run, driven the same way):

- `retractions.py` (CITE006/007): the DOIs of found references go to Crossref in batches of 40
  (`filter=doi:a,doi:b`, `select=DOI,title,updated-by`). `updated-by` lists notices with a type (retraction,
  withdrawal, removal, expression_of_concern, correction) and a source (publisher or retraction-watch).
  Corrections are ignored. A batch Crossref does not answer becomes a CITE006 warning, not silence.
- `related.py` (CITE008): found references are resolved in OpenAlex (by DOI, arXiv DOI, or the OpenAlex ID from
  the lookup), 50 per request. Co-citation counts come from their `referenced_works`; coupling counts from one
  `filter=cites:` request seeded with up to 100 references that are cited fewer than 5,000 times (Adam and ResNet
  say little about a topic). A candidate needs max(3, 8% of found references) of either; score is
  (co-citations + 0.6 × couplings) / found. Works coupled with 60% or more of the references are dropped (the
  paper itself), as are titles matching a cited reference (arXiv vs published versions are separate works) and
  errata. Leave-one-out on the eval corpus picked the 0.6 weight over 0 and 1 (eval/related.md).
  About 4 OpenAlex requests per paper, all list queries (metered at $0.0001 each in December 2026).
- `selfcite.py` (CITE009, offline; registered under its own module `self-citation` so it runs and is scored
  without `--online`): names from `identity` that look like people (2-5 capitalised tokens, no
  institution words), matched against the BibTeX author field or the author part of a printed reference, with
  accents folded. Norm and thresholds from eval/selfcite.py.

Switches: ignoring CITE008 (or both CITE006 and CITE007) with `--ignore` or `ignore = [...]` also skips their
requests.

## Numbers with provenance (v0.2)

Convention: `\pfnum[scale=100,tol=…]{key}{printed}` typesets `printed` (`\providecommand{\pfnum}[3][]{#3}`), and
`\pfresults[prefix]{path}` names result files relative to the main .tex folder. Result files may also come from
`--results` or `[numbers] results` in blindlint.toml (paths relative to that file). Writing the printed value in the
source, instead of generating it, keeps the paper compilable without blindlint and lets the check say exactly
what is wrong.

- `numbers/results.py` flattens JSON, JSONL, CSV/TSV and TensorBoard event files into `prefix.key → Decimal`.
  Series (JSONL, CSV with a step column, event files) give `key` (last) plus `.last/.max/.min/.first`. Lookup
  tries the full key, then the key without prefix, then case-insensitive, then a unique dotted suffix.
- `numbers/tfevents.py` decodes TFRecord framing and the few protobuf fields that hold scalars (`simple_value`,
  and TF2 tensors via `float_val`/`double_val`/`tensor_content`). No TensorFlow, TensorBoard or protobuf
  dependency, so it also runs in Pyodide. float32 values are read back as the shortest decimal that round-trips.
- `numbers/values.py` compares with `Decimal`: the printed string sets the precision (`93.40` means two decimals),
  both half-up and half-even rounding are accepted, and truncation and double rounding get their own warning.
  Two printed numbers are consistent when their rounding intervals overlap.
- Consistency checks need no setup. NUM006 extracts the abstract (LaTeX `abstract` environment; in PDFs the text
  between "Abstract" and "Introduction" on page 1 or 2), keeps numbers with a decimal point and at least three
  digits that are not relative changes ("by 2.3", "4.7x"), and warns only if no equally precise body number is
  consistent with it and one lies within three units of its last digit (fractions and percentages are compared
  both ways). NUM007 only flags values with fewer decimals than the column majority (at least 4 values, 75%
  agreement), skips header rows above the first `\midrule`/`\hline`, cells that are not a bare number, columns
  spanning more than two orders of magnitude, and tables that mention hyperparameters.
- Measured on the 59-paper corpus (camera-ready PDFs and arXiv sources): NUM006 0 warnings from 15 candidate
  abstract numbers; NUM007 17 warnings in 10 papers, all real mixed-precision values on manual reading.
- Web UI: result files are sent with the paper (Pyodide: in the options; local server: JSON in front of the file,
  length in `X-Results-Length`) and `\pfresults` paths are matched to them by file name.

## Notation module (NOT001-NOT008)

Implemented in `src/blindlint/notation/` (analysis) and `rules/notation.py` (rules).

1. **Flatten.** Starting from the main file, follow `\input`, `\include`, `\subfile` and `\import` in reading order
   into one string, with a segment map from offsets back to `file:line`. Comments, verbatim, TikZ and `\iffalse`
   blocks are blanked so offsets stay aligned.
2. **Macros.** Collect `\newcommand`, `\def`, `\let`, `\DeclareMathOperator` and `\NewDocumentCommand` from the
   sources and local `.sty` files, and expand them inside math (with depth and size limits).
3. **Symbols.** A small math tokenizer turns each math span into atoms keyed by style, base letter, accent and
   textual subscript (`\mathcal{L}_{\text{CE}}`). Bound variables (sums, integrals, `\forall`, set builders) and
   compound terms (`$k$-means`, `top-$k$`) are not uses.
4. **Definitions.** Prose around each span gives a definition and a meaning noun phrase: strong patterns ("let",
   "denote … by", "where $x$ is the", `:=`, notation tables, `\nomenclature`) and weak ones (appositives,
   "$n$ samples").
5. **Rules.** NOT001 used before defined, NOT002 never defined (one info note), NOT003 one symbol with two meanings,
   NOT004 one meaning with two symbols, NOT005 mixed bold or operator fonts, NOT006 mixed transpose or variant Greek
   letters, NOT007 macro redefined mid-document, NOT008 `\mathbf` on lowercase Greek.
6. **Table.** `blindlint notation` prints the symbol table as Markdown, LaTeX (`longtable`), CSV or JSON.

PDF input gets NOT003/NOT004 only, from "let x denote" sentences, because extracted PDF text loses the maths.

Measured on 60 accepted papers and 3 PhD theses from arXiv (`eval/notation.py`, results in
`eval/notation_results.md`). Known limits: meanings are compared by words, so synonyms the list does not know can
cause NOT003 false positives; NOT001 cannot tell a symbol defined informally in a figure caption; macros defined by
packages (not local files) are not expanded.

## Known limits in v0.1

- PDF text extraction loses layout, so headings are found by "alone on a line" matching; two-column papers and
  small caps can defeat it.
- ANON003 cannot know whether a GitHub account is yours; it flags code links in an "our code is available" context
  and links behind `\href`, and accepts `allow_urls` for false positives.
- It was tested on synthetic PDFs and LaTeX fixtures. Validation on a corpus of real submissions is the next step.
