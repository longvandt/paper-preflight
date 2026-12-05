import json

import pytest
from conftest import FILLER

from blindlint.cli import main
from blindlint.engine import check_document
from blindlint.registry import Context
from blindlint.venues import DATA_DIR, VENUES, VenueFileError, get_venue, load_venues, parse_venue, search_venues

GOOD = {"name": "Test", "full_name": "Test Conference", "fields": ["ml"], "review": "double-blind", "source": "https://x.org/cfp"}


def test_builtin_files_load_and_keys_match_file_names():
    venues = load_venues(DATA_DIR)
    assert len(venues) >= 60
    assert {p.stem for p in DATA_DIR.glob("*.toml")} == set(venues)


def test_every_venue_is_findable_by_key_and_alias():
    for v in VENUES.values():
        assert search_venues(v.key)[0].key == v.key
        for a in v.aliases:
            assert get_venue(a).key == v.key


@pytest.mark.parametrize(
    "change, message",
    [
        ({"review": "triple-blind"}, "review must be one of"),
        ({"fields": ["cooking"]}, "fields must be"),
        ({"source": "http://x.org"}, "https://"),
        ({"max_pages": "eight"}, "'max_pages' must be a int"),
        ({"max_pages": 9, "max_total_pages": 8}, "must not be smaller"),
        ({"checked": "Dec 4"}, "checked must be a date"),
        ({"max_words": 0}, "max_words must be positive"),
        ({"kind": "poster"}, "kind must be one of"),
        ({"archive": "http://web.archive.org/x", "checked": "2026-12-05"}, "archive must be an https"),
        ({"archive": "https://web.archive.org/web/2026/https://x.org/cfp"}, "archive needs checked"),
        ({"pages": 8}, "unknown field 'pages'"),
        ({"aliases": ["ICLR 2027"]}, "must be lowercase"),
        ({"required_sections": [{"heading": "Limitations"}]}, "needs exactly heading, severity and why"),
    ],
)
def test_schema_rejects_bad_files(change, message):
    with pytest.raises(VenueFileError, match=message):
        parse_venue("test", GOOD | change)


def test_archive_copy_is_kept_and_labelled():
    v = parse_venue("test", GOOD | {"archive": "https://web.archive.org/web/2026/https://x.org/cfp", "checked": "2026-12-05"})
    assert v.archive.startswith("https://web.archive.org/")
    assert v.to_dict()["archive"] == v.archive


def test_schema_requires_core_fields():
    with pytest.raises(VenueFileError, match="missing required field 'source'"):
        parse_venue("test", {k: v for k, v in GOOD.items() if k != "source"})
    with pytest.raises(VenueFileError, match="file name"):
        parse_venue("Bad_Name", GOOD)


def test_duplicate_alias_is_rejected(tmp_path):
    (tmp_path / "a.toml").write_text('name="A"\nfull_name="A"\nfields=["ml"]\nreview="open"\nsource="https://a"\naliases=["x"]\n')
    (tmp_path / "b.toml").write_text('name="B"\nfull_name="B"\nfields=["ml"]\nreview="open"\nsource="https://b"\naliases=["x"]\n')
    with pytest.raises(VenueFileError, match="already used"):
        load_venues(tmp_path)


def test_search_exact_prefix_fullname_field_and_typo():
    assert search_venues("ICLR 2027")[0].key == "iclr"
    assert search_venues("neurps")[0].key == "neurips"  # typo
    assert search_venues("learning representations")[0].key == "iclr"
    assert search_venues("web conference")[0].key == "www"
    assert {v.key for v in search_venues("robotics")} >= {"icra", "iros", "rss", "corl"}
    assert all("theory" in v.fields for v in search_venues("", field="theory"))
    assert search_venues("zzzzqqq") == []


def test_unknown_venue_suggests_close_names():
    with pytest.raises(KeyError, match="did you mean cvpr"):
        get_venue("cvrp")


def test_labels():
    assert get_venue("aaai").label == "AAAI (7 pages, 9 in total, 2027 rules)"
    assert get_venue("icra").label == "ICRA (8 pages in total, 2027 rules)"
    assert get_venue("chi").label == "CHI (12,000 words, 2027 rules)"
    assert get_venue("jair").label.startswith("JAIR (no page limit")


def test_total_page_limit(pdf):
    # AAAI: 7 pages of content, 9 in total. 7 content pages + 3 pages of references = 10 pages.
    pages = [list(FILLER) for _ in range(7)] + [["References", "[1] A. 2020."], ["[2] B. 2021."], ["[3] C. 2022."]]
    f = [x for x in check_document(pdf(pages), Context(venue=get_venue("aaai"))) if x.rule_id.startswith("PAGE")]
    assert any(x.rule_id == "PAGE003" and x.severity.value == "error" for x in f)
    assert not any(x.rule_id == "PAGE001" and x.severity.value == "error" for x in f)


def test_appendix_counts_when_venue_says_so(pdf):
    # SIGIR counts appendices: 8 pages + an appendix page before the references is 9+ pages of main text.
    pages = [list(FILLER) for _ in range(9)] + [["Appendix", "More results."], ["References", "[1] A. 2020."]]
    sigir = [x for x in check_document(pdf(pages), Context(venue=get_venue("sigir"))) if x.rule_id == "PAGE001"]
    iclr = [x for x in check_document(pdf(pages), Context(venue=get_venue("iclr"))) if x.rule_id == "PAGE001"]
    assert sigir[0].severity.value == "error" and iclr[0].severity.value == "info"


def test_no_page_limit_venue_skips_page_check(pdf):
    f = check_document(pdf([list(FILLER)] * 30), Context(venue=get_venue("chi")))
    assert not any(x.rule_id in ("PAGE001", "PAGE003") for x in f)


def test_single_blind_venue_skips_anonymity(pdf):
    p = pdf([["Jane Doe, Example University", "Contact jane@uni.edu"], ["References"]], author="Jane Doe")
    blind = {f.rule_id for f in check_document(p, Context(venue=get_venue("iclr")))}
    single = {f.rule_id for f in check_document(p, Context(venue=get_venue("vldb")))}
    assert any(r.startswith("ANON") for r in blind) and not any(r.startswith("ANON") for r in single)


def test_cli_venues_search_json_and_validate(capsys, tmp_path):
    assert main(["venues", "--search", "robot"]) == 0
    out = capsys.readouterr().out
    assert "icra" in out and "iclr " not in out
    assert main(["venues", "acl", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data[0]["key"] == "acl" and data[0]["verified"] is True
    assert main(["venues", "--field", "security"]) == 0
    assert "ndss" in capsys.readouterr().out
    assert main(["venues", "nothing-like-this"]) == 1
    assert main(["venues", "--validate"]) == 0
    bad = tmp_path / "bad.toml"
    bad.write_text('name = "Bad"\n')
    assert main(["venues", "--validate", str(bad)]) == 1
    assert "missing required field" in capsys.readouterr().err
