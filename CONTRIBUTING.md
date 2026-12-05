# Contributing to blindlint

Thanks for helping. Bug reports, venue updates and new rules are all welcome.

## Reporting a problem

The most useful report is a false positive (a warning on something that is fine) or a miss (a leak or limit
violation that blindlint did not catch). Please include:

- the command you ran and the venue you chose,
- the output of `blindlint --version` (or the commit you installed from),
- a minimal LaTeX snippet or a one-page PDF that reproduces it.

Please do not attach a real paper under review. Cut it down to the few lines that trigger the problem, and replace
names and affiliations with placeholders.

## Proposing a change

You do not need write access to this repository. The usual GitHub flow works:

1. Fork the repository to your account and clone your fork.
2. Create a branch: `git checkout -b fix-acl-page-limit`.
3. Make the change, with a test (see below).
4. Push the branch to your fork and open a pull request against `main`.

`main` is protected: every change goes through a pull request, and CI (tests on Python 3.10 to 3.13, lint, and a run
of the GitHub Action on the demo paper) has to pass before it can merge.

## Development setup

```bash
python -m pip install -e ".[dev]"
pytest -q                                   # tests
ruff check src tests examples               # lint
ruff format src tests examples              # format (CI runs `ruff format --check`)
```

Try your change on the demo paper:

```bash
blindlint check examples/leaky-paper.pdf --venue iclr
```

Tests build small PDFs on the fly with `reportlab`, so you rarely need to commit a binary file. Look at
`tests/test_anonymity.py`, `tests/test_pages_and_cli.py`, `tests/test_venues.py`, `tests/test_numbers.py` and
`tests/test_notation.py` for examples.

## Adding or fixing a venue

Not comfortable with a pull request? Open a [venue issue](../../issues/new?template=venue.yml) with the link to
the official page, and someone will add it.

Every venue is one small TOML file in [`src/blindlint/venues/data/`](src/blindlint/venues/data/).
The file name is the key people type (`--venue iclr` reads `iclr.toml`). No Python is needed.

1. Open the official call for papers or author guide of the latest edition. Do not copy numbers from a deadline
   tracker or an older call.
2. Copy a similar venue's file, or start from this one:

   ```toml
   name = "AAAI"                       # short name shown in reports
   full_name = "AAAI Conference on Artificial Intelligence"
   fields = ["ai", "ml"]               # first one decides the group it is listed under
   rules_year = "2027"                 # edition the numbers come from
   review = "double-blind"             # double-blind, single-blind or open
   max_pages = 7                       # main text, before references; leave out if there is no page limit
   max_total_pages = 9                 # optional: cap on the whole PDF, references included
   appendix_counts = true              # optional: appendices count toward max_pages (default false)
   max_words = 3500                    # optional: words of main text, for venues that count words (journals)
   max_abstract_words = 150            # optional: words in the abstract
   exempt_headings = ["Ethics Statement"]  # optional: sections after the main text that do not count
   aliases = ["aaai-conf"]             # optional: other names people type, lowercase, no year
   source = "https://aaai.org/conference/aaai/aaai-27/submission-instructions/"
   checked = "2026-12-04"              # the day you read `source`; leave out if you did not
   archive = ""                        # optional: Wayback link if you read an archived copy of `source`
   notes = "7 pages of content and 9 in total; pages 8 and 9 may hold only references."

   [[required_sections]]               # optional, repeatable
   heading = "Limitations"
   severity = "error"                  # error, warning or info
   why = "ARR desk rejects papers without a section titled \"Limitations\"."
   ```

   Fields: `ml`, `nlp`, `cv`, `ai`, `robotics`, `speech`, `data-mining`, `ir`, `databases`, `systems`,
   `networking`, `security`, `se`, `hci`, `graphics`, `theory`, `pl`, `multimedia`, `medical`, `bio`, `society`,
   `econ`, `science`. Set `kind = "journal"` for a journal and `kind = "workshop"` for a workshop.

3. If the official page blocks scripts or is gone, read an archived copy (the Wayback Machine,
   `https://web.archive.org/web/<timestamp>/<source>`), keep `source` as the official link, put the snapshot link in
   `archive` and say so in `notes`. A copy of the official call on a mailing list may be used as `source` too; say
   where it was posted. Venues checked this way are labelled "from an archived copy".
4. If you could not read the official page or an archived copy, leave out `checked` and start `notes` with
   "Unverified:" and where the numbers came from. Unverified venues are labelled as such in the CLI, the web page and the docs.
5. A single-blind venue (`review = "single-blind"`) turns the anonymity checks off, so be sure about it.
6. Check the file and regenerate the venue list:

   ```bash
   blindlint venues --validate src/blindlint/venues/data/aaai.toml
   blindlint venues --markdown > docs/VENUES.md
   pytest tests/test_venues.py
   ```

7. Open a pull request with the link you used. One venue per pull request is easiest to review.

CI runs `blindlint venues --validate` on every file and fails if `docs/VENUES.md` is out of date.

How a limit is checked: the main text ends at the first heading, alone on its line, that the venue does not count
(References and Bibliography always; Appendix and Supplementary Material unless `appendix_counts = true`; plus
`exempt_headings`). PAGE001 compares that with `max_pages`, and PAGE003 compares the whole PDF with
`max_total_pages`. WORD001 counts the words between the abstract and that heading and compares them with
`max_words` (so a journal that does not count Methods lists "Methods" in `exempt_headings`), and WORD002 compares
the abstract with `max_abstract_words`. Word counts from a PDF include captions and equations, so a PDF up to 10%
over is a warning; from LaTeX source, figures, tables, math and citations are skipped.

## Adding a rule

A rule is a function that takes a `Document` and a `Context` and yields `Finding`s, registered with the `@rule`
decorator from `blindlint.registry`. Built-in rules live in `src/blindlint/rules/`; see `anonymity.py`
and `pages.py` for the pattern. Modules with more logic keep it in their own package (`src/blindlint/numbers/`,
`src/blindlint/notation/`) and keep only the rule functions in `rules/`.

- Rule ids are a module prefix and a number: `ANON`, `PAGE`, `NUM` and `NOT` so far, so a new anonymity rule
  would be `ANON009`. Do not reuse or renumber existing ids,
  because people disable rules by id in their config.
- Every finding should say what was found, where, and how to fix it, in plain words.
- Prefer missing a rare case to warning on correct papers. False positives are what make people stop using a linter.
- Add tests for both a case that should fire and a near miss that should not.

Larger modules can live in their own package: expose a module under the `blindlint.rules` entry-point group and
importing it will register its rules. `docs/DESIGN.md` explains the architecture.

## Licence

By contributing you agree that your contributions are released under the [MIT License](LICENSE).
