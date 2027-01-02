import argparse
import asyncio
import json
import unicodedata
from dataclasses import replace
from email.utils import formatdate
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fakes import Completion, RecordingAnki, ScriptedCascade, drain
from one_note.fixtures import initial_jobs_for_tier
from one_note.gates import quality_counts, quality_gates, withheld_in_production
from one_note.interpretation_cases import reading_shots
from one_note.recordings import append, read
from one_note.recovery import measure_recovery, replay_recovery
from one_note.refused_morphology import check_refused_morphology
from one_note.reports import report
from one_note.shots import inquiry, prompt_fingerprint
from one_note.tier_cases import IMPERATIVE_CASES

from echo_words import definitions
from echo_words.__about__ import USER_AGENT
from echo_words.anki_store import Added
from echo_words.answer_parser import extract_answer, parse_attestation
from echo_words.definitions import UNKNOWN, Evidence, read_definitions
from echo_words.dictionary import (
    CONCURRENCY,
    MAX_BYTES,
    Dictionary,
    Headword,
    Reading,
    Recovery,
    Suggestions,
)
from echo_words.jobs import Job
from echo_words.language_catalog import CATALOG, catalog_language
from echo_words.languages import Language
from echo_words.pipeline import WordPipeline
from echo_words.speller import Guesses, Speller
from echo_words.spellings import TextMatch, rank_matches, rank_titles
from echo_words.wording import MAX_WORD_LENGTH, validate_word

pytestmark = pytest.mark.anyio


@pytest.fixture
def entries():
    path = Path(__file__).parent / "data" / "wiktionary.json"
    return json.loads(path.read_text(encoding="utf-8"))["articles"]


def batch(request, entries):
    pages = []
    for title in reversed(request.url.params["titles"].split("|")):
        page = {"ns": 0, "title": title}
        if title in entries:
            entry = entries[title]
            slot = {"contentmodel": "wikitext", "content": entry["content"]}
            page["revisions"] = [{"revid": entry["revision"], "slots": {"main": slot}}]
        else:
            page["missing"] = True
        pages.append(page)
    return {"batchcomplete": True, "query": {"pages": pages}}


@pytest.fixture
async def timers(monkeypatch):
    """Waits end at once, in their order, and only move the loop's clock."""
    loop = asyncio.get_running_loop()
    ready = loop._selector.select
    now = SimpleNamespace(seconds=0.0)

    def select(timeout):
        events = ready(0 if timeout else timeout)
        if timeout and not events:
            now.seconds += timeout
        return events

    # The loop's own timers must not outlive the clock they were set by.
    with monkeypatch.context() as clock:
        clock.setattr(loop, "time", lambda: now.seconds)
        clock.setattr(loop._selector, "select", select)
        yield now


@pytest.fixture
def titles():
    path = Path(__file__).parent / "data" / "wiktionary_titles.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def wiki(monkeypatch, entries, titles):
    requests = []
    path = Path(__file__).parent / "data" / "wiktionary.json"
    serbian = json.loads(path.read_text(encoding="utf-8"))["serbian"]

    async def handle(request):
        requests.append(request)
        return await handle.every(request)

    async def every(request):
        assert request.headers["User-Agent"] == USER_AGENT
        if "srsearch" in request.url.params:
            assert request.url.params["list"] == "search"
            assert request.url.params["srlimit"] == "10"
            assert request.url.params["formatversion"] == "2"
            return await handle.text(request)
        if "pssearch" in request.url.params:
            wiki = request.url.host.split(".")[0]
            assert request.url.params["list"] == "prefixsearch"
            assert request.url.params["psprofile"] == "fuzzy"
            assert request.url.params["pslimit"] == "10"
            words = titles[wiki][request.url.params["pssearch"]]
            results = [{"ns": 0, "title": word} for word in words]
            return httpx.Response(
                200, json={"batchcomplete": True, "query": {"prefixsearch": results}}
            )
        if request.url.host == "sr.wiktionary.org":
            if handle.serbian_reply:
                return await handle.serbian_reply(request)
            return httpx.Response(200, json=batch(request, serbian))
        assert request.url.host == "en.wiktionary.org"
        assert request.url.params["prop"] == "revisions"
        assert request.url.params["rvprop"] == "ids|content"
        assert request.url.params["rvslots"] == "main"
        assert "redirects" not in request.url.params
        if handle.reply:
            return await handle.reply(request)
        return httpx.Response(200, json=batch(request, entries))

    handle.every = every
    handle.reply = None
    handle.serbian_reply = None

    async def empty_search(request):
        return httpx.Response(200, json={"query": {"search": []}})

    handle.text = empty_search
    handle.requests = requests
    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handle), **kwargs),
    )
    return handle


@pytest.mark.parametrize("key", IMPERATIVE_CASES)
async def test_recorded_article_and_independent_judgement(
    languages, recorded_imperatives, wiki, key
):
    word, lemma = IMPERATIVE_CASES[key]
    de = languages["de"]
    article = recorded_imperatives[key]
    assert article["submitted"] == word
    answer = extract_answer(article["answer"], word, de, unit_intent=True)
    verdict = parse_attestation(recorded_imperatives[f"attestation-{key}"]["answer"])
    assert verdict.used == (word != "Wähl")
    assert answer.word_relation == "morphology"
    assert answer.suggestion is None
    assert answer.note.word == lemma

    evidence = (await Dictionary().lookup(word, de)).submitted
    assert evidence.links_to(answer.note.word)
    assert not evidence.links_to("auswählen")
    assert not evidence.links_to("wahlen")
    assert evidence.title == word.lower()
    assert len(wiki.requests) == 1
    assert wiki.requests[0].url.params["titles"] == f"{word}|{word[0].swapcase()}{word[1:]}"


async def test_only_an_otherwise_refused_typed_german_form_can_be_confirmed(
    languages,
    recorded_imperatives,
    wiki,
):
    de = languages["de"]
    job = Job("entry", 1, de, "Wähl", False, "", intent="unit", typed=True)
    text = recorded_imperatives["imperative-de-waehl-capital"]["answer"]
    parsed = extract_answer(text, job.asked, de, unit_intent=True)
    dictionary = Dictionary()
    for excluded in (
        replace(job, typed=False),
        replace(job, reverse="forced"),
        replace(job, language=languages["en"]),
        replace(job, word="Wähl aus"),
        replace(job, intent=None),
        replace(job, kind="switch"),
        replace(job, kind="rebuild"),
    ):
        assert await check_refused_morphology(excluded, parsed, dictionary) is None
    for excluded in (
        None,
        replace(parsed, word_relation="same"),
        replace(parsed, word_relation="typo"),
    ):
        assert await check_refused_morphology(job, excluded, dictionary) is None
    assert not wiki.requests
    wrong = replace(parsed, note=replace(parsed.note, word="auswählen"))
    assert not (await check_refused_morphology(job, wrong, dictionary)).confirmed
    assert (await check_refused_morphology(job, parsed, dictionary)).confirmed
    advice = replace(parsed, suggestion="Wähle")
    assert (await check_refused_morphology(job, advice, dictionary)).confirmed
    assert (
        await check_refused_morphology(replace(job, lookup_only=True), parsed, dictionary)
    ).confirmed
    for word in ("Wahl", "Löffelangst"):
        assert not (
            await check_refused_morphology(replace(job, word=word), parsed, dictionary)
        ).confirmed


@pytest.mark.parametrize("available", [True, False])
async def test_measure_recorded_refusal_then_replay_the_dictionary_offline(
    tmp_path,
    recorded_imperatives,
    wiki,
    entries,
    available,
):
    if not available:
        entries.clear()
    for shot in initial_jobs_for_tier("full"):
        if shot.shot_id in recorded_imperatives:
            shot.text = recorded_imperatives[shot.shot_id]["answer"]
            shot.prompt_hash = prompt_fingerprint(shot)
            append(tmp_path, shot)
    args = argparse.Namespace(tier="full", paid="", resume=True)
    await measure_recovery(args, tmp_path)
    await measure_recovery(args, tmp_path)
    rows = read(tmp_path)
    replay_recovery(tmp_path, rows)
    counts = quality_counts(list(rows.values()), [])
    assert counts["imperatives_positive"] == counts["imperatives_kept"] == 3
    assert counts["imperatives_usable"] == 4
    assert counts["dictionary_confirmed_refusals"] == int(available)
    assert withheld_in_production(list(rows.values())) == {"imperative-de-waehl-capital"}
    assert counts["imperatives_final"] == 3
    assert not quality_gates(counts, "full")["correct final imperative notes"]
    with pytest.raises(SystemExit, match="all tier manifest fixtures attempted"):
        report(tmp_path, "full")
    packet = json.loads((tmp_path / "review-packet-full.json").read_text())
    item = next(i for i in packet["items"] if i["fixture_id"] == "imperative-de-waehl-capital")
    assert item["actual"]["positive_judgement"] is False
    assert item["actual"]["usable_morphology"] is True
    assert item["actual"]["success"] is False
    check = item["actual"]["dictionary_diagnostic"]
    assert check["confirms_refused_form"] is available
    assert check["delivered"] is False
    assert check["evidence"]["revision"] == (86954046 if available else None)
    assert check["requests"] == len(wiki.requests) == 1
    assert check["seconds"] >= 0
    assert wiki.requests[0].url.params["titles"] == "Wähl|wähl"


async def test_a_missing_article_cannot_supply_a_lemma(languages, wiki):
    de = languages["de"]
    assert extract_answer("", "Wähl", de, unit_intent=True) is None
    result = await Dictionary().lookup("Wähl", de)
    assert result.submitted == Evidence("form", "wähl", 86954046, "wählen")
    assert not result.submitted.links_to("")


async def test_nfc_preserves_accents_and_sharp_s(languages, wiki):
    de = languages["de"]
    reader = Dictionary()
    assert (await reader.lookup("Wa\u0308hl", de)).submitted.links_to("wa\u0308hlen")
    assert (await reader.lookup("Wahl", de)).submitted == Evidence("headword", "Wahl", 96663274)
    assert (await reader.lookup("Straße", de)).submitted.kind == "headword"
    assert (await reader.lookup("Strasse", de)).submitted == UNKNOWN
    assert [r.url.params["titles"] for r in wiki.requests] == [
        "Wähl|wähl",
        "Wahl|wahl",
        "Straße|straße",
        "Strasse|strasse",
    ]


async def test_only_bounded_dictionary_candidates_are_normalized(
    languages, wiki, entries, monkeypatch
):
    normalize = unicodedata.normalize

    def bounded(form, value):
        assert len(value) <= 4 * MAX_WORD_LENGTH
        return normalize(form, value)

    monkeypatch.setattr(unicodedata, "normalize", bounded)
    marks = "\u0301" * 36_000 + "\u0316" * 36_000
    de = languages["de"]
    entry = entries["wähl"]
    original = entry["content"]
    entry["content"] += "\n" + original.splitlines()[-1].replace("ä", "a\u0308") + "\n" + marks
    result = await Dictionary().lookup("Wähl", de)
    assert result.submitted.links_to("wählen")
    assert not result.submitted.links_to(marks)
    assert await Dictionary().lookup(marks, de) == Reading()
    entry["content"] = original.replace("wählen", marks)
    assert await Dictionary().lookup("Wähl", de) == Reading()
    assert len(wiki.requests) == 2


async def test_supported_exact_noun_takes_priority_over_a_lowercase_form(languages, wiki, entries):
    entries["Wähl"] = entries["Wahl"]
    reader = Dictionary()
    assert (await reader.lookup("Wähl", languages["de"])).submitted.kind == "headword"
    assert (await reader.lookup("wähl", languages["de"])).submitted.links_to("wählen")


async def test_script_conversion_cannot_expand_sharp_s(languages, wiki):
    result = await Dictionary().lookup("Straße", languages["sr"])
    assert result == Reading()
    assert wiki.requests[0].url.params["titles"] == "Straße|straße"


@pytest.mark.parametrize(
    ("code", "title"),
    [
        ("de", "Strafe"),
        ("de", "vielleicht"),
        ("de", "wählen"),
        ("de", "holen"),
        ("sr", "sveštenik"),
        ("sr", "свештеник"),
        ("sr", "podrška"),
        ("sr", "подршка"),
        ("sr", "мода"),
        ("sr", "можда"),
    ],
)
async def test_headword_has_its_own_definition_in_the_selected_language(
    languages, wiki, entries, code, title
):
    result = await Dictionary().lookup(title, languages[code])
    assert result.submitted == Evidence("headword", title, entries[title]["revision"])
    assert not result.submitted.links_to(title)


@pytest.mark.parametrize(
    ("code", "titles"),
    [
        ("en", "friend Thursday beautiful choose tomorrow although their herself hello colour"),
        ("de", "Ärztin Januar glücklich zuhause obwohl für mit jemand dreißig der"),
        ("sr", "Srbija lep леп srećan срећан zaboraviti заборавити stići iako иако"),
        ("sr", "između koji trideset neka"),
    ],
)
def test_every_part_of_speech_can_be_a_headword(languages, entries, code, titles):
    for title in titles.split():
        entry = entries[title]
        evidence = read_definitions(title, entry["revision"], entry["content"], languages[code])
        assert evidence == Evidence("headword", title, entry["revision"]), title


def learned(code):
    entry = catalog_language(code)
    return Language(code, entry.name, entry.deck, entry.script)


@pytest.mark.parametrize(
    ("code", "title"),
    [
        ("af", "altyd"),
        ("az", "işıq"),
        ("bg", "щастлив"),
        ("bg", "щастие"),
        ("eo", "domo"),
        ("eo", "kafeino"),
        ("fr", "écrire"),
        ("mk", "ќерка"),
        ("nl", "gelukkig"),
        ("no", "hus"),
        ("no", "ikkje"),
        ("no", "kabal"),
        ("sv", "skriva"),
        ("tt", "язу"),
        ("uk", "здоров'я"),
        ("uk", "кавунець"),
        ("uk", "кавунище"),
        ("uz", "maʼno"),
        ("uz", "oʻqituvchi"),
    ],
)
def test_headwords_are_read_in_every_directory_language(entries, code, title):
    entry = entries[title]
    for other in ("de", code):
        evidence = read_definitions(title, entry["revision"], entry["content"], learned(other))
        expected = Evidence("headword", title, entry["revision"]) if other == code else UNKNOWN
        assert evidence == expected


@pytest.mark.parametrize("language", CATALOG, ids=lambda entry: entry.code)
def test_every_directory_language_has_a_wiktionary_section(language):
    found = definitions.sections(learned(language.code))
    if language.code in {"sr", "hr", "bs"}:
        assert found == {"Serbo-Croatian": "sh"}
    elif language.code == "no":
        assert found == {"Norwegian": "no", "Norwegian Bokmål": "nb", "Norwegian Nynorsk": "nn"}
    else:
        assert found == {language.english: language.code}


@pytest.mark.parametrize(
    ("code", "title"),
    [("cy", "bob"), ("eo", "domoj"), ("id", "melupakan"), ("sv", "domo"), ("bg", "ќерка")],
)
def test_forms_and_foreign_words_are_not_headwords_in_added_languages(entries, code, title):
    entry = entries[title]
    assert read_definitions(title, entry["revision"], entry["content"], learned(code)) == UNKNOWN


@pytest.mark.parametrize("name", ["sv-verb-form", "sv-verb-form-past", "sv-verb form", "sv-decl"])
def test_an_inflected_headword_line_is_not_a_headword(entries, name):
    text = entries["skriva"]["content"].replace("sv-verb-irr", name)
    assert read_definitions("skriva", 1, text, learned("sv")) == UNKNOWN


@pytest.mark.parametrize(
    ("title", "varieties"),
    [
        ("sretan", "hr bs"),
        ("srećan", "sr"),
        ("vlak", "hr"),
        ("mlijeko", "hr bs"),
        ("lep", "sr"),
        ("kahva", "bs"),
        ("hljeb", "hr bs"),
        ("iako", "sr hr bs"),
        ("đevojka", ""),
    ],
)
def test_regional_labels_depend_on_the_variety_being_learned(entries, title, varieties):
    text = entries[title]["content"]
    counted = {
        code
        for code in ("sr", "hr", "bs")
        if read_definitions(title, 1, text, learned(code)).kind == "headword"
    }
    assert counted == set(varieties.split())


async def test_a_cyrillic_page_vouches_for_a_latin_word_in_serbian_alone(wiki, entries):
    girl = Evidence("headword", "ђевојка", entries["ђевојка"]["revision"])
    found = {
        code: await Dictionary().lookup("đevojka", learned(code)) for code in ("sr", "hr", "bs")
    }
    assert found == {"sr": Reading(girl), "hr": Reading(), "bs": Reading()}


async def test_a_misspelling_leads_to_its_correction_in_an_added_language(wiki):
    assert await Dictionary().recover("керка", learned("mk")) == Recovery(["ќерка"])


@pytest.mark.parametrize(
    ("code", "word", "choices", "edition"),
    [
        ("bg", "щаслив", ["щастлив", "щастие"], "bg"),
        ("uk", "здоровя", ["здоров'я"], "uk"),
        ("bs", "hljebb", ["hljeb"], "sh"),
    ],
)
async def test_typos_recover_headwords_in_added_languages(wiki, code, word, choices, edition):
    result = await Dictionary().recover(word, learned(code))
    assert result.choices == choices
    assert result.search_url.startswith("https://duckduckgo.com/")
    (titles,) = [r for r in wiki.requests if "pssearch" in r.url.params]
    assert titles.url.host == f"{edition}.wiktionary.org"
    assert [r.url.host for r in wiki.requests if "srsearch" in r.url.params] == [
        f"{code}.wikipedia.org"
    ]


@pytest.mark.parametrize("apostrophe", "'’ʼ")
async def test_an_apostrophe_belongs_to_the_word_it_divides(wiki, apostrophe):
    reader = Dictionary()
    uk = learned("uk")
    word = f"здоров{apostrophe}я"
    assert await reader.headwords(["здоров'я"], uk)
    assert (await reader.lookup(word, uk)).submitted.title == "здоров'я"
    assert wiki.requests[-1].url.params["titles"] == "здоров'я|Здоров'я"
    for broken in (f"{apostrophe}здоровя", f"здоровя{apostrophe}", f"здоров{apostrophe * 2}я"):
        assert await reader.recover(broken, uk) == Recovery([])


@pytest.mark.parametrize(
    ("typed", "title", "choice"),
    [("oqituvchi", "oʻqituvchi", "o'qituvchi"), ("manoo", "maʼno", "ma'no")],
)
async def test_an_uzbek_choice_uses_the_apostrophe_a_reader_can_type(
    wiki, titles, typed, title, choice
):
    titles["uz"] = {typed: []}
    uz = learned("uz")
    reader = Dictionary(guess=guessing(title))
    assert (await reader.recover(typed, uz)).choices == [choice]
    assert validate_word(choice, uz) is None
    for spelling in (choice, choice.replace("'", "’")):
        assert (await reader.lookup(spelling, uz)).submitted.title == title


async def test_a_language_without_a_section_keeps_article_matches_and_the_web_link(wiki):
    async def text(request):
        snippet = '<span class="searchmatch">Zagreb</span>'
        page = {"ns": 0, "pageid": 7, "snippet": snippet}
        return httpx.Response(200, json={"query": {"search": [page]}})

    wiki.text = text
    kajkavian = Language("kaj", "Kajkavski", "Kajkavski", "latin")
    result = await Dictionary().recover("Zagrebb", kajkavian)
    assert not result.choices
    (match,) = result.matches
    assert (match.word, match.edition) == ("Zagreb", "kaj")
    assert result.search_url.endswith("%22Zagrebb%22")
    assert [r.url.host for r in wiki.requests] == ["kaj.wikipedia.org"]


@pytest.mark.parametrize(
    ("code", "title"),
    [
        ("en", "occurred"),
        ("de", "liebe"),
        ("sr", "mali"),
        ("de", "daß"),
        ("de", "Strasse"),
        ("de", "Kafka"),
        ("sr", "vlak"),
        ("sr", "mlijeko"),
        ("de", "friend"),
        ("sr", "Januar"),
        ("en", "lep"),
    ],
)
def test_forms_outdated_spellings_names_and_other_varieties_are_not_headwords(
    languages, entries, code, title
):
    entry = entries[title]
    text = entry["content"]
    assert read_definitions(title, entry["revision"], text, languages[code]) == UNKNOWN
    quoted = text + "\n##* 1920, a quotation under a deeper definition"
    assert read_definitions(title, entry["revision"], quoted, languages[code]) == UNKNOWN


@pytest.mark.parametrize(
    ("code", "title"),
    [("de", "bitte"), ("de", "sie"), ("de", "Buchse"), ("en", "advice"), ("en", "are")],
)
def test_a_word_survives_its_other_readings(languages, entries, code, title):
    entry = entries[title]
    evidence = read_definitions(title, entry["revision"], entry["content"], languages[code])
    assert evidence == Evidence("headword", title, entry["revision"])


@pytest.mark.parametrize("title", ["grammer", "gimmie"])
def test_a_spelling_first_recorded_as_an_error_is_not_a_headword(languages, entries, title):
    entry = entries[title]
    evidence = read_definitions(title, entry["revision"], entry["content"], languages["en"])
    assert evidence == Evidence("conflict", title, entry["revision"])


def test_an_unreadable_correction_is_still_an_error(languages, entries):
    entry = entries["grammer"]
    spaced = entry["content"].replace("|grammar}}.", "|a grammar}}.")
    evidence = read_definitions("grammer", entry["revision"], spaced, languages["en"])
    assert evidence.kind == "conflict"


async def test_a_misspelling_can_point_to_any_part_of_speech(languages, wiki, entries):
    result = await Dictionary().lookup("thier", languages["en"])
    assert result.submitted == Evidence(
        "misspelling", "thier", entries["thier"]["revision"], "their"
    )
    assert result.correction == Evidence("headword", "their", entries["their"]["revision"])


@pytest.mark.parametrize(
    "relation",
    [
        "alt form",
        "alt form of",
        "alt sp",
        "altform",
        "alternative form of",
        "alternative spelling of",
        "clip of",
        "clipping of",
        "diminutive of",
        "ellipsis of",
        "female equivalent of",
        "femeq",
        "standard spelling of",
        "syn of",
        "synonym of",
        "verbal noun of",
    ],
)
def test_a_word_may_be_defined_through_another(languages, entries, relation):
    entry = entries["stići"]
    text = entry["content"].replace("alt form", relation)
    assert read_definitions("stići", 1, text, languages["sr"]).kind == "headword"
    outdated = text.replace("|stȉgnuti", "|stȉgnuti|from=obsolete and rare")
    assert read_definitions("stići", 1, outdated, languages["sr"]) == UNKNOWN


@pytest.mark.parametrize(
    "part",
    [
        "adj",
        "adjective",
        "adjectives",
        "adv",
        "adverb",
        "art",
        "article",
        "circumposition",
        "con",
        "conj",
        "conjunction",
        "det",
        "determiner",
        "int",
        "interj",
        "interjection",
        "intj",
        "noun",
        "num",
        "numeral",
        "particle",
        "pcl",
        "postp",
        "postposition",
        "prep",
        "preposition",
        "pron",
        "pronoun",
        "prop",
        "propn",
        "verb",
    ]
    + ["proper noun"],
)
def test_headword_lines_name_the_part_of_speech_in_several_ways(languages, entries, part):
    text = entries["obwohl"]["content"]
    for line in (f"{{{{head|de|{part}}}}}", f"{{{{de-head|{part}|x}}}}", f"{{{{de-{part}|x}}}}"):
        changed = text.replace("{{head|de|conjunctions}}", line)
        assert read_definitions("obwohl", 1, changed, languages["de"]).kind == "headword"
    for line in (f"{{{{head|nl|{part}}}}}", f"{{{{de-{part} form|x}}}}", "{{wp|obwohl}}"):
        changed = text.replace("{{head|de|conjunctions}}", line)
        assert read_definitions("obwohl", 1, changed, languages["de"]) == UNKNOWN


@pytest.mark.parametrize("heading", ["Circumposition", "Postposition", "Proper noun"])
def test_rarer_parts_of_speech_are_read_too(languages, entries, heading):
    text = entries["obwohl"]["content"].replace("Conjunction", heading)
    assert read_definitions("obwohl", 1, text, languages["de"]).kind == "headword"


def test_other_templates_may_follow_the_headword_line(languages, entries):
    text = entries["obwohl"]["content"]
    beside = text.replace("\n#", "\n{{wp|obwohl}}\n#")
    assert read_definitions("obwohl", 1, beside, languages["de"]).kind == "headword"
    second = entries["thier"]["content"].replace("\n#", "\n{{en-pron}}\n#")
    assert read_definitions("thier", 1, second, languages["en"]).kind == "misspelling"


@pytest.mark.parametrize(
    ("labels", "counts"),
    [
        ("transitive|figurative", True),
        ("Serbo-Croatian", True),
        ("regional|Torlakian", True),
        ("Bosnia|regional|_|Croatia|Serbia", True),
        ("Ijekavian Serbian", True),
        ("Croatia|Vojvodina", True),
        ("Ekavian|Ijekavian", True),
        ("Croatia|Herzegovina|Montenegro", False),
        ("regional|[[Istria]]", False),
        ("Kajkavian, but also in Slavonia", False),
    ],
)
@pytest.mark.parametrize("line", ["head", "definition"])
def test_only_labels_excluding_serbia_exclude_a_definition(
    languages, entries, labels, counts, line
):
    text = entries["iako"]["content"]
    if line == "head":
        text = text.replace("{{sh-con|ȉako}}", f"{{{{sh-con|ȉako}}}} {{{{tlb|sh|{labels}}}}}")
    else:
        text = text.replace("# ", f"# {{{{lb|sh|{labels}}}}} ")
    evidence = read_definitions("iako", 1, text, languages["sr"])
    assert evidence.kind == ("headword" if counts else "unknown")


@pytest.mark.parametrize("template", ["lb", "lbl", "label"])
@pytest.mark.parametrize(
    "variety",
    [
        "Bosnia",
        "Bosnian",
        "bs",
        "Herzegovina",
        "Croatia",
        "Croatian",
        "hr",
        "Dalmatia",
        "Dalmatian",
        "Istria",
        "Slavonia",
        "Montenegro",
        "Montenegrin",
        "cnr",
        "Ijekavian",
        "Jekavian",
        "Ikavian",
        "Kajkavian",
        "Chakavian",
        "Čakavian",
    ],
)
def test_each_variety_outside_serbia_is_recognised(languages, entries, template, variety):
    text = entries["iako"]["content"].replace("# ", f"# {{{{{template}|sh|{variety}}}}} ")
    assert read_definitions("iako", 1, text, languages["sr"]) == UNKNOWN


@pytest.mark.parametrize("template", ["n-g", "ng", "non-gloss", "non-gloss definition", "tcl"])
def test_a_definition_may_be_printed_by_a_template(languages, entries, template):
    text = entries["obwohl"]["content"].split("# ")[0] + f"# {{{{{template}|de|used so}}}}"
    assert read_definitions("obwohl", 1, text, languages["de"]).kind == "headword"


@pytest.mark.parametrize(
    "definition",
    [
        "{{lb|nl|formal}} [[although]]",
        "{{rfdef|de}}",
        "(''dated'')",
        "[[although]], {{plural of|de|x}}",
        "}}[[although]]{{",
    ],
)
def test_a_line_without_a_definition_of_this_word_is_not_evidence(languages, entries, definition):
    text = entries["obwohl"]["content"].split("# ")[0] + "# " + definition
    assert read_definitions("obwohl", 1, text, languages["de"]) == UNKNOWN


@pytest.mark.parametrize("tag", ["nowiki", "pre", "code", "gallery", "math", "ref", "NOWIKI"])
def test_literal_markup_hides_only_what_it_encloses(languages, entries, tag):
    de = languages["de"]
    entry = entries["wähl"]["content"]

    def read(text):
        return read_definitions("wähl", 1, text, de)

    block = f'<{tag} class="a">\n# [[x]] {{{{\n</{tag.lower()} >'
    assert read(f"{block}\n{entry}\n{block}").links_to("wählen")
    assert read(f"<{tag} />\n{entry}").links_to("wählen")
    assert read(f"{entry}\n<{tag}>") == UNKNOWN
    assert read(f"{entry}\n</{tag}>") == UNKNOWN
    assert read(f"{entry}\n<{tag} <b>") == UNKNOWN
    # Removal must not join its surroundings into a definition.
    assert read(entry.replace("# ", f"<{tag}/># ")) == UNKNOWN
    assert read(entry.replace("wählen", f"wäh<{tag}>x</{tag}>len")) == UNKNOWN


def test_tags_inside_literal_text_are_text_but_end_an_uncertain_reference(languages, entries):
    entry = entries["wähl"]["content"]
    literal = "<nowiki><ref><pre></nowiki>\n" + entry
    assert read_definitions("wähl", 1, literal, languages["de"]).links_to("wählen")
    for opening in ("<ref><nowiki></ref>", "<ref><ref>", "<nowiki <b></nowiki>"):
        assert read_definitions("wähl", 1, f"{opening}\n{entry}", languages["de"]) == UNKNOWN


async def test_scripts_checked_together_with_only_the_serbian_sense_counted(
    languages, wiki, entries
):
    entries["свештеник"]["content"] = entries["свештеник"]["content"].split("==Serbo-Croatian==")[0]
    word = "свештеник"
    sr = languages["sr"]
    result = await Dictionary().lookup(word, sr)
    assert result.submitted.title == "sveštenik"
    assert wiki.requests[0].url.params["titles"] == "свештеник|sveštenik|Свештеник|Sveštenik"
    latin = entries["sveštenik"]
    latin["content"] = latin["content"].replace("Serbian", "Croatian")
    assert (await Dictionary().lookup(word, sr)).submitted == UNKNOWN


@pytest.mark.parametrize(("word", "target"), [("recieve", "receive"), ("definatly", "definitely")])
async def test_spelling_error_is_only_a_pointer_to_a_separately_checked_word(
    languages, wiki, entries, word, target
):
    en = languages["en"]
    result = await Dictionary().lookup(word, en)
    assert result.submitted == Evidence("misspelling", word, entries[word]["revision"], target)
    assert not result.submitted.links_to(target)
    assert result.correction == Evidence("headword", target, entries[target]["revision"])
    del entries[target]
    missing = await Dictionary().lookup(word, en)
    assert missing.submitted == result.submitted
    assert missing.correction == UNKNOWN


@pytest.mark.parametrize(
    ("spacing", "suffix"),
    [("", ""), (" ", ""), ("  ", ""), ("\t", ""), (" ", "<ref>citation</ref>")],
)
async def test_conflicting_definitions_cannot_select_a_target(
    languages, wiki, entries, spacing, suffix
):
    spelling = entries["definately"]
    first, second = spelling["content"].rsplit("# ", 1)
    spelling["content"] = first + "#" + spacing + second + suffix
    conflict = await Dictionary().lookup("definately", languages["en"])
    assert conflict == Reading(Evidence("conflict", "definately", 85177833))
    entries["wähl"]["content"] += "\n#" + spacing + "{{verb form of|de|holen||s|imp}}" + suffix
    conflict = await Dictionary().lookup("Wähl", languages["de"])
    assert conflict.submitted.kind == "conflict"
    assert not conflict.submitted.links_to("wählen")
    assert len(wiki.requests) == 2


@pytest.mark.parametrize(
    "other",
    [
        "# {{verb form of|de|holen||s|imp}} {{q|rare}}",
        "# {{verb form of|de|holen||s|imp|unsupported}}",
        "# {{verb form of|de|holen||s|imp\n}}",
    ],
)
async def test_unreadable_competing_definition_prevents_a_unique_link(
    languages, wiki, entries, other
):
    entries["wähl"]["content"] += "\n" + other
    assert await Dictionary().lookup("Wähl", languages["de"]) == Reading()


async def test_unreadable_competing_spelling_prevents_a_correction_lookup(languages, wiki, entries):
    entries["definately"]["content"] += " {{q|rare}}"
    assert await Dictionary().lookup("definately", languages["en"]) == Reading()
    assert len(wiki.requests) == 1


@pytest.mark.parametrize(
    "transform",
    [
        lambda s: s.replace("German", "Dutch"),
        lambda s: s.replace("of|de|", "of|nl|"),
        lambda s: s.replace("===Verb===", "===Usage notes==="),
        lambda s: s.replace("verb form of", "obscure form of"),
        lambda s: s.replace("# ", "#: "),
        lambda s: s.replace("# ", "#*  "),
        lambda s: s.split("#")[0] + "# see [[wählen]]",
        lambda s: s.replace("wählen", "<i>wählen</i>"),
        lambda s: s.replace("wählen", "[[wählen]]"),
        lambda s: "#REDIRECT [[wählen]]\n" + s,
        lambda s: "<!--\n" + s + "\n-->",
        lambda s: "<nowiki>\n" + s + "\n</nowiki>",
        lambda s: "<includeonly>\n" + s + "\n</includeonly>",
        lambda s: "<ref>\n" + s + "\n</ref>",
        lambda s: "<ref>\u2028" + s.replace("\n", "\u2028") + "\u2028</ref>",
        lambda s: '<source lang="text">\n' + s + "\n</source>",
        lambda s: "{{unsupported|\n" + s + "\n}}",
        lambda s: s[:-1],
    ],
)
async def test_only_an_explicit_definition_confirms_a_form(languages, wiki, entries, transform):
    entries["wähl"]["content"] = transform(entries["wähl"]["content"])
    assert await Dictionary().lookup("Wähl", languages["de"]) == Reading()


@pytest.mark.parametrize(
    "markers",
    ["-->" * 16_000 + "<!--" * 16_000, "-->\n<!--<!-- -->", "<!--", "<!--<!-- -->-->"],
    ids=["reversed", "stray-end", "unclosed", "nested"],
)
def test_misordered_comment_markers_are_rejected(languages, entries, markers):
    entry = entries["wähl"]
    text = markers + "\n" + entry["content"]
    assert read_definitions("wähl", entry["revision"], text, languages["de"]) == UNKNOWN


def test_visible_form_survives_comments(languages, entries):
    entry = entries["wähl"]
    text = "<!--\n==English==\n-->\n" + entry["content"] + "<!-- 14th c. -->"
    assert read_definitions("wähl", entry["revision"], text, languages["de"]).links_to("wählen")


def test_long_head_is_matched_only_once_across_many_definitions(languages, entries, monkeypatch):
    head = Mock(wraps=definitions._HEAD)
    monkeypatch.setattr(definitions, "_HEAD", head)
    entry = entries["Wahl"]
    text = entry["content"].replace("|f}}", "|" + "a" * 32_000 + "}}")
    text = text.replace("# ", "#\n" * 128 + "# ")
    result = read_definitions("Wahl", entry["revision"], text, languages["de"])
    assert result.kind == "headword"
    assert head.match.call_count == 1


@pytest.mark.parametrize("link", ["Category:German nouns", "File:Wahl.jpg|choice"])
def test_namespace_links_are_not_glosses(languages, entries, link):
    entry = entries["Wahl"]
    text = entry["content"].split("#")[0] + f"# [[{link}]]"
    assert read_definitions("Wahl", entry["revision"], text, languages["de"]) == UNKNOWN


def test_repeated_unclosed_reference_tags_cannot_share_one_terminator(languages, entries):
    entry = entries["wähl"]
    text = "<ref " * 12_000 + "/>\n" + entry["content"]
    assert read_definitions("wähl", entry["revision"], text, languages["de"]) == UNKNOWN


async def test_inline_references_allow_visible_definitions(languages, wiki, entries):
    entry = entries["wähl"]
    entry["content"] = '<ref name="a">source</ref><ref name="a" />\n' + entry["content"]
    result = await Dictionary().lookup("Wähl", languages["de"])
    assert result.submitted.links_to("wählen")


async def test_invalid_words_and_unsupported_languages_make_no_requests(languages, wiki):
    reader = Dictionary()
    for word in ["", "wähl|holen", "Wähl aus", "w" * 51, "хоl"]:
        assert await reader.lookup(word, languages["de"]) == Reading()
    assert await reader.lookup("wähl", replace(languages["de"], code="xx")) == Reading()
    assert not wiki.requests


@pytest.mark.parametrize(
    "damage",
    [
        lambda d: d.update(batchcomplete=False),
        lambda d: d["query"].update(redirects=[{"from": "Wähl", "to": "wähl"}]),
        lambda d: d["query"]["pages"].pop(),
        lambda d: d["query"]["pages"][0].update(title="wahl"),
        lambda d: d["query"]["pages"][0].update(redirect=True),
        lambda d: d["query"]["pages"][0]["revisions"][0].update(revid=True),
        lambda d: d["query"]["pages"][0]["revisions"][0].update(slots={}),
        lambda d: d["query"]["pages"][0]["revisions"][0]["slots"]["main"].update(content=None),
        lambda d: d.update(query=[]),
    ],
)
async def test_malformed_or_incomplete_results_are_not_cached(languages, wiki, entries, damage):
    async def damaged(request):
        data = batch(request, entries)
        damage(data)
        return httpx.Response(200, json=data)

    wiki.reply = damaged
    reader = Dictionary()
    assert await reader.lookup("Wähl", languages["de"]) == Reading()
    wiki.reply = None
    assert (await reader.lookup("Wähl", languages["de"])).submitted.links_to("wählen")


async def test_a_response_as_large_as_real_ones_get_is_read(languages, wiki, entries):
    # The pages asked about for the Serbian `dna` came to 357 KiB.
    entries["wähl"]["content"] += "\n" + " " * 357 * 1024
    assert (await Dictionary().lookup("Wähl", languages["de"])).submitted.links_to("wählen")


async def test_oversized_result_is_not_evidence(languages, wiki, entries):
    entries["wähl"]["content"] += "\n" + " " * MAX_BYTES
    assert await Dictionary().lookup("Wähl", languages["de"]) == Reading()


@pytest.mark.parametrize("outage", ["network", "json", "timeout", "server"])
async def test_outage_is_unknown_and_the_next_job_can_try_again(languages, wiki, outage):
    async def fail(request):
        if outage == "network":
            raise httpx.ConnectError("offline")
        if outage == "timeout":
            raise httpx.ReadTimeout("timeout")
        if outage == "server":
            return httpx.Response(502)
        return httpx.Response(200, content=b"{")

    wiki.reply = fail
    reader = Dictionary()
    assert await reader.lookup("Wähl", languages["de"]) == Reading()
    wiki.reply = None
    assert (await reader.lookup("Wähl", languages["de"])).submitted.links_to("wählen")


@pytest.mark.parametrize("status", [429, 503, 200])
async def test_backoff_applies_across_words(languages, wiki, status):
    async def busy(request):
        if status == 200:
            return httpx.Response(200, json={"error": {"code": "maxlag"}})
        retry = "60" if status == 429 else formatdate(4102444800, usegmt=True)
        return httpx.Response(status, headers={"Retry-After": retry})

    wiki.reply = busy
    reader = Dictionary()
    for word in ("Hol", "Wähl"):
        assert await reader.lookup(word, languages["de"]) == Reading()
    assert len(wiki.requests) == 1


async def test_shared_work_survives_one_cancellation_and_the_cache_is_bounded(
    languages, wiki, entries, monkeypatch
):
    monkeypatch.setattr("echo_words.dictionary.CACHE_LIMIT", 1)
    gate = asyncio.Event()
    started = asyncio.Event()

    async def hold(request):
        started.set()
        await gate.wait()
        return httpx.Response(200, json=batch(request, entries))

    wiki.reply = hold
    reader = Dictionary()
    de = languages["de"]
    first = asyncio.create_task(reader.lookup("Wähl", de))
    second = asyncio.create_task(reader.lookup("Wa\u0308hl", de))
    await started.wait()
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    gate.set()
    assert (await second).submitted.links_to("wählen")
    assert (await reader.lookup("Wähl", de)).submitted.links_to("wählen")
    assert len(wiki.requests) == 1
    assert await reader.lookup("Wähl", languages["en"]) == Reading()
    await reader.lookup("Hol", de)
    await reader.lookup("Wähl", de)
    assert len(wiki.requests) == 4


async def test_cancellation_stops_obsolete_requests_and_queued_jobs(languages, wiki):
    full = asyncio.Event()
    cancelled = []

    async def hold(request):
        if len(wiki.requests) == CONCURRENCY:
            full.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(request)

    wiki.reply = hold
    reader = Dictionary()
    jobs = [
        asyncio.create_task(reader.lookup(word, languages["de"]))
        for word in ("Wähl", "Hol", "Wähle", "Straße")
    ]
    await full.wait()
    for job in jobs:
        job.cancel()
    await asyncio.gather(*jobs, return_exceptions=True)
    assert len(wiki.requests) == len(cancelled) == CONCURRENCY


async def test_deadline_also_cancels_a_stalled_correction(languages, wiki, entries):
    cancelled = asyncio.Event()

    async def stall(request):
        if request.url.params["titles"].startswith("recieve|"):
            return httpx.Response(200, json=batch(request, entries))
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    wiki.reply = stall
    reader = Dictionary(budget=0.1)
    result = await reader.lookup("recieve", languages["en"])
    assert result.submitted.kind == "misspelling"
    assert result.correction == UNKNOWN
    await asyncio.wait_for(cancelled.wait(), timeout=1)


_CASES = [
    ("sr", "свештаник", ["свештеник"]),
    ("sr", "sveštanik", ["sveštenik"]),
    ("sr", "svestenik", ["sveštenik"]),
    ("sr", "svestanik", ["sveštenik"]),
    ("sr", "мозда", ["можда", "мода"]),
    ("sr", "podrska", ["podrška"]),
    ("sr", "zvizdovki", ["zviždovka"]),
    ("sr", "звиздовки", ["звиждовка"]),
    ("de", "Strase", ["Straße", "Strafe", "Strand"]),
    ("de", "vieleicht", ["vielleicht"]),
    ("en", "recieve", ["receive"]),
    ("en", "definately", ["definitely"]),
    ("de", "Löffelangst", []),
    ("en", "blorptium", []),
    ("sr", "змркалица", []),
    ("sr", "приоратска", []),
    ("sr", "prioratska", []),
]


@pytest.mark.parametrize(("code", "word", "expected"), _CASES)
def test_rank_unfiltered_wiktionary_titles_without_model_or_definition_checks(
    languages, titles, code, word, expected
):
    ranked = rank_titles(word, titles[code][word], languages[code])
    if word == "svestanik":
        assert ranked[:2] == ["svestan", "sveštenik"]
    elif word == "Strase":
        assert ranked[:4] == ["Straße", "Strafe", "strand", "Strand"]
    elif word == "змркалица":
        assert ranked == ["зукалица"]
    elif expected:
        assert ranked[: len(expected)] == expected
    else:
        assert ranked == []
    if word == "definately":
        assert ranked[:3] == ["definitely", "definatly", "definatory"]


def test_serbian_converts_either_script_and_preserves_ties(languages):
    sr = languages["sr"]
    assert rank_titles("мозда", ["мода", "možda", "Можда", "moзda", "мозда", "мо зда"], sr) == [
        "мода",
        "можда",
        "Можда",
    ]
    assert rank_titles("zvizdovki", ["звиждовка"], sr) == ["zviždovka"]
    assert rank_titles("звиздовки", ["zviždovka"], sr) == ["звиждовка"]


@pytest.mark.parametrize(
    ("code", "word", "expected"),
    _CASES
    + [
        ("de", "Wähl", ["wählen"]),
        ("de", "Hol", ["holen"]),
        ("de", "Wahl", []),
    ],
)
async def test_only_defined_choices_survive_with_a_separate_check_of_linked_words(
    languages, wiki, code, word, expected
):
    assert (await Dictionary().choices(word, languages[code])).titles == tuple(expected)
    if word in {"Wähl", "Hol", "recieve"}:
        assert len(wiki.requests) == 2
        assert wiki.requests[-1].url.params["titles"] == expected[0]
    if word == "Strase":
        assert len(wiki.requests) == 3
        assert wiki.requests[-1].url.params["titles"].startswith("Straße|Strafe|strand|Strand|")
    if word == "Wahl":
        assert len(wiki.requests) == 1


async def test_choices_exclude_unsupported_titles_and_keep_every_verified_tie(
    languages, wiki, titles, entries
):
    titles["de"]["Strase"] = [
        "StraSe",
        "Strasé",
        "Strase!",
        "Strаse",
        "Straße",
        "Strafe",
        "Straze",
        "straze",
        "Straye",
    ]
    entries["Strasé"] = entries["Hol"]
    entries["Straze"] = entries["straze"] = entries["Straye"] = entries["Strafe"]
    assert (await Dictionary().choices("Strase", languages["de"])).titles == (
        "Straße",
        "Strafe",
        "Straze",
        "Straye",
    )
    assert wiki.requests[-1].url.params["titles"] == "Strasé|Straße|Strafe|Straze|straze|Straye"


async def test_unverified_lemma_for_short_word_gets_no_link(languages, wiki, entries):
    del entries["wählen"]
    assert await Dictionary().choices("Wähl", languages["de"]) == Suggestions()
    assert len(wiki.requests) == 2


async def test_unverified_correction_still_allows_fuzzy_dictionary_and_text_search(
    languages, wiki, entries
):
    entries["receive"] = entries["recieve"]
    result = await Dictionary().recover("recieve", languages["en"])
    assert result.choices == ["recite"]
    assert wiki.requests[1].url.params["titles"] == "receive"
    assert wiki.requests[2].url.params["pssearch"] == "recieve"
    assert "receive" not in wiki.requests[3].url.params["titles"].split("|")
    assert wiki.requests[-1].url.params["srsearch"] == "recieve~1"


async def test_fuzzy_fallback_does_not_mask_a_recovered_submission(languages, wiki):
    async def fail_submission(request):
        assert request.url.params["titles"] == "recieve|Recieve"
        wiki.reply = None
        return httpx.Response(502)

    reader = Dictionary()
    wiki.reply = fail_submission
    first = await reader.recover("recieve", languages["en"])
    assert first.choices == ["receive", "recite"]
    assert first.search_url
    assert await reader.recover("recieve", languages["en"]) == Recovery(["receive"])


async def test_fuzzy_fallback_does_not_mask_a_recovered_direct_check(languages, wiki, entries):
    async def fail_target(request):
        if request.url.params["titles"] == "receive":
            return httpx.Response(502)
        return httpx.Response(200, json=batch(request, entries))

    reader = Dictionary()
    wiki.reply = fail_target
    assert await reader.choices("recieve", languages["en"]) == Suggestions(("recite",))
    wiki.reply = None
    assert await reader.choices("recieve", languages["en"]) == Suggestions(
        ("receive",), direct=True
    )


async def test_failed_candidate_check_is_retried_and_success_shared(languages, wiki, entries):
    async def fail_batch(request):
        if request.url.params["titles"].startswith("Straße|Strafe|"):
            return httpx.Response(502)
        return httpx.Response(200, json=batch(request, entries))

    wiki.reply = fail_batch
    reader = Dictionary()
    de = languages["de"]
    assert await reader.choices("Strase", de) == Suggestions()
    wiki.reply = None
    first, second = await asyncio.gather(reader.choices("Strase", de), reader.choices("Strase", de))
    assert first == second == Suggestions(("Straße", "Strafe", "Strand"))
    assert await reader.choices("Strase", de) == first
    assert len(wiki.requests) == 6


def guessing(*words, complete=True):
    async def guess(word, language):
        guess.asked.append(word)
        return Guesses(words, complete)

    guess.asked = []
    return guess


async def test_guesses_are_checked_beside_the_fuzzy_titles(languages, wiki, titles):
    titles["de"]["Strase"] = ["Strafe", "Strase"]
    guess = guessing("Straße", "Rotmus", "Stra se", "Stra-se", "Strase", "Strafe")
    reader = Dictionary(guess=guess)
    result = await reader.choices("Strase", languages["de"])
    assert result == Suggestions(("Strafe", "Straße"))
    assert guess.asked == ["Strase"]
    assert wiki.requests[-1].url.params["titles"] == "Strafe|Straße|Rotmus"
    count = len(wiki.requests)
    assert await reader.choices("Strase", languages["de"]) == result
    assert len(wiki.requests) == count and guess.asked == ["Strase"]


async def test_a_title_wins_a_tie_but_a_nearer_guess_precedes_it(languages, wiki, titles):
    titles["de"]["Strase"] = ["Strand", "Straße"]
    reader = Dictionary(guess=guessing("Strafe"))
    assert (await reader.choices("Strase", languages["de"])).titles == (
        "Straße",
        "Strafe",
        "Strand",
    )


@pytest.mark.parametrize("failure", ["error", "deadline"])
async def test_guesses_are_checked_when_the_title_search_fails(
    languages, wiki, titles, timers, failure
):
    async def unavailable(request):
        if "pssearch" in request.url.params:
            if failure == "deadline":
                await asyncio.Event().wait()
            return httpx.Response(502)
        return await original(request)

    guess = guessing("tomorrow")
    reader = Dictionary(guess=guess)
    original, wiki.every = wiki.every, unavailable
    en = languages["en"]
    assert await reader.choices("tommorow", en) == Suggestions(("tomorrow",))
    assert timers.seconds == pytest.approx(1.2 if failure == "deadline" else 0)
    wiki.every = original
    titles["en"]["tommorow"] = ["friend"]
    assert await reader.choices("tommorow", en) == Suggestions(("tomorrow", "friend"))
    assert guess.asked == ["tommorow", "tommorow"]


async def test_fuzzy_titles_are_checked_without_guesses_and_retried(languages, wiki):
    guess = guessing(complete=False)
    reader = Dictionary(guess=guess)
    for _ in range(2):
        result = await reader.choices("Strase", languages["de"])
        assert result.titles == ("Straße", "Strafe", "Strand")
    assert len(guess.asked) == 2


@pytest.mark.parametrize(
    ("hunspell", "total", "found"),
    [(0.3, 1.5, ("Strafe", "Straße")), (2.4, 2.9, ("Strafe", "Straße")), (2.6, 3.0, ("Strafe",))],
    ids=["fast", "slow", "stuck"],
)
async def test_a_slow_hunspell_is_awaited_within_its_limit_and_the_rest_still_checked(
    languages, wiki, titles, timers, monkeypatch, tmp_path, hunspell, total, found
):
    async def ask(word, names):
        await asyncio.sleep(hunspell)
        return [["Straße"]]

    async def slow(request):
        await asyncio.sleep(0.5)
        return await original(request)

    titles["de"]["Strase"] = ["Strafe"]
    original, wiki.every = wiki.every, slow
    speller = Speller(tmp_path)
    speller._ready.add("de")
    monkeypatch.setattr(speller, "_ask", ask)
    result = await Dictionary(guess=speller.suggest).choices("Strase", languages["de"])
    assert result.titles == found
    assert timers.seconds == pytest.approx(total)


async def test_a_check_that_never_answers_ends_with_the_whole_budget(
    languages, wiki, titles, timers
):
    async def stall(request):
        if "Strafe" in request.url.params.get("titles", ""):
            await asyncio.Event().wait()
        return await original(request)

    titles["de"]["Strase"] = ["Strafe"]
    original, wiki.every = wiki.every, stall
    assert await Dictionary().choices("Strase", languages["de"]) == Suggestions()
    assert timers.seconds == pytest.approx(3.5)


async def test_a_short_word_gets_only_checked_guesses(wiki):
    guess = guessing("hus", "hsv")
    result = await Dictionary(guess=guess).recover("hsu", learned("no"))
    assert result.choices == ["hus"] and not result.matches
    assert result.search_url.endswith("%22hsu%22")
    assert all("titles" in r.url.params for r in wiki.requests)
    assert (await Dictionary(guess=guess).recover("hu", learned("no"))).choices == []
    assert guess.asked == ["hsu"]


async def test_a_dictionary_correction_does_not_wait_for_guesses(languages, wiki):
    stopped = []

    async def guess(word, language):
        try:
            await asyncio.Event().wait()
        finally:
            stopped.append(word)

    result = await asyncio.wait_for(
        Dictionary(budget=10, guess=guess).recover("recieve", languages["en"]), 5
    )
    assert result == Recovery(["receive"])
    assert stopped == ["recieve"]


async def test_every_title_fits_in_one_request(languages, wiki, titles):
    letters = "абвгдежзик"
    titles["sr"]["podrska"] = [f"подршк{letter}" for letter in letters]
    guess = guessing(*(f"podrsk{letter}" for letter in "bcdfghklmn"))
    await Dictionary(guess=guess).choices("podrska", languages["sr"])
    asked = [r.url.params["titles"].split("|") for r in wiki.requests if "titles" in r.url.params]
    assert max(map(len, asked)) == 40


@pytest.mark.parametrize("failure", ["error", "deadline"])
async def test_partial_dictionary_choices_survive_and_retry_the_missing_edition(
    languages, wiki, titles, failure
):
    attempts = []

    async def unavailable(request):
        attempts.append(request)
        if failure == "deadline":
            await asyncio.Event().wait()
        return httpx.Response(502)

    # Only the Serbian edition defines the bird, so recovery adds a visible choice.
    titles["sr"]["podrska"][-1] = "звиждовка"
    wiki.serbian_reply = unavailable
    reader = Dictionary(budget=0.25)
    sr = languages["sr"]
    first, second = await asyncio.wait_for(
        asyncio.gather(reader.recover("podrska", sr), reader.recover("podrska", sr)),
        timeout=1,
    )
    assert first == second and first.choices == ["podrška"]
    assert len(attempts) == 1
    assert "звиждовка" in attempts[0].url.params["titles"].split("|")

    wiki.serbian_reply = None
    recovered = await reader.choices("podrska", sr)
    assert recovered == Suggestions(("podrška", "zviždovka"))
    count = len(wiki.requests)
    assert await reader.choices("podrska", sr) == recovered
    assert len(wiki.requests) == count


async def test_one_deadline_covers_the_entire_choice_search(languages, wiki, entries):
    async def stall(request):
        if request.url.params["titles"].startswith("Straße|Strafe|"):
            await asyncio.Event().wait()
        return httpx.Response(200, json=batch(request, entries))

    wiki.reply = stall
    reader = Dictionary(budget=0.3)
    assert (
        await asyncio.wait_for(reader.choices("Strase", languages["de"]), timeout=1)
        == Suggestions()
    )
    assert len(wiki.requests) == 3


async def test_ineligible_input_never_goes_to_a_dictionary(languages, wiki):
    reader = Dictionary()
    assert await reader.choices("bonjour", replace(languages["de"], code="xx")) == Suggestions()
    for word in ["", "z" * 51, "A B", "аb", "A+B"]:
        assert await reader.choices(word, languages["sr"]) == Suggestions()
    assert not wiki.requests


@pytest.mark.parametrize("accept_correction", [True, False])
async def test_approved_mozda_correction_and_forced_refusal_are_separate_paths(
    languages,
    wiki,
    accept_correction,
):
    path = Path(__file__).parent / "data" / "mozda_recorded.json"
    answers = json.loads(path.read_text(encoding="utf-8"))["answers"]
    second = answers["correction" if accept_correction else "attestation"]
    cascade = ScriptedCascade(
        [Completion([answers["typo"]])], attestations=[answers["attestation"], second]
    )
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki, choices=Dictionary().recover)
    pipeline.start()
    try:
        async with pipeline.events.subscribe() as events:
            entry = await pipeline.enqueue(
                languages["sr"],
                "мозда",
                False,
                intent="unit",
                typed=True,
                shared_script=True,
                offers_reverse=True,
            )
            await pipeline.join()
            assert len(cascade.attested) == 2
            assert "можда" in cascade.attested[-1]
            assert len(cascade.calls) == 1
            final = drain(events)[-1]
            assert final.name == "done"
            assert final.data["word_choices"] == pipeline.recent()[0]["word_choices"]
            if accept_correction:
                assert final.data["word_choices"] == []
                assert not wiki.requests
                assert [call[0].word for call in anki.calls] == ["можда"]
                assert entry.answer.card_status == "added"
            else:
                assert final.data["word_choices"] == ["можда", "мода"]
                assert entry.answer.reverse_offered
                assert entry.answer.card_status == "unattested"
                assert entry.answer.suggestion is None
                assert not entry.answer.text and not entry.answer.audio_url
                assert not anki.calls
    finally:
        await pipeline.close()


@pytest.mark.parametrize("typed", [True, False])
async def test_refused_imperative_offers_the_lemma_only_for_the_original_typed_word(
    languages,
    recorded_imperatives,
    wiki,
    typed,
):
    key = "imperative-de-waehl-capital"
    cascade = ScriptedCascade(
        [Completion([recorded_imperatives[key]["answer"]])],
        attestations=[recorded_imperatives[f"attestation-{key}"]["answer"]],
    )
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki, choices=Dictionary().recover)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Wähl", False, intent="unit", typed=typed)
        await pipeline.join()
        assert entry.answer.card_status == "unattested"
        assert entry.answer.word_choices == (["wählen"] if typed else [])
        assert bool(wiki.requests) == typed
        assert not entry.answer.typo_suspected
        assert not entry.answer.text and not entry.answer.audio_url
        assert not anki.calls
    finally:
        await pipeline.close()


async def test_independent_headwords_are_batched_and_keep_their_own_provenance(languages, wiki):
    dictionary = Dictionary()
    verified = await dictionary.headwords(["Straße", "Strafe", "wähl"], languages["de"])
    assert verified == {
        "Straße": Headword("en", "Straße", 96655726),
        "Strafe": Headword("en", "Strafe", 96659265),
    }
    assert [r.url.params["titles"] for r in wiki.requests] == ["Straße|Strafe|wähl"]
    assert await dictionary.headwords(["Strafe"], languages["en"]) == {}
    assert await dictionary.headwords(["definately", "definatly"], languages["en"]) == {}
    assert await dictionary.headwords(["zviždovka"], languages["sr"]) == {
        "zviždovka": Headword("sr", "звиждовка", 251662)
    }


async def test_independent_headwords_stop_on_bad_input_timeout_or_unavailable(languages, wiki):
    language = languages["de"]
    for words in ([], ["а"], ["a|b"], ["a", "b", "c", "d"]):
        assert await Dictionary().headwords(words, language) == {}
    assert not wiki.requests

    async def stall(request):
        await asyncio.Event().wait()

    wiki.reply = stall
    assert await Dictionary(budget=0.01).headwords(["Straße"], language) == {}

    async def unavailable(request):
        return httpx.Response(503)

    wiki.reply = unavailable
    assert await Dictionary().headwords(["Straße"], language) == {}


async def test_refinement_verifies_only_the_proposed_headword_and_survives_a_dictionary_outage(
    wiki,
):
    shot = next(job for job in reading_shots() if job.shot_id == "reading-refine")
    recorded = json.loads((Path(__file__).parent / "data" / "readings_recorded.json").read_text())
    question = inquiry(shot)
    readings = question.parse(recorded[shot.shot_id]["answer"])
    (checked,) = await question.verify(readings, Dictionary())
    assert checked.headword == "Strafe"
    assert checked.evidence == Headword("en", "Strafe", 96659265)
    assert [r.url.params["titles"] for r in wiki.requests] == ["Strafe"]
    assert all(shot.context not in str(r.url) for r in wiki.requests)

    async def unavailable(request):
        return httpx.Response(503)

    wiki.reply = unavailable
    assert await question.verify(readings, Dictionary()) == readings


@pytest.fixture
def wikipedia(wiki, titles):
    titles["sr"].update({"priaratska": [], "приаратска": []})
    titles["en"]["Hamlet"] = []
    recorded = {
        "hr": [(343139, "prioratska"), (564187, "prioratska"), (254926, "prigratska")],
        "sr": [(1345077, "пригратских"), (2552, "Приоратски"), (614919, "Приоратски")],
        "de": [(5238007, "Faustner"), (664646, "Fausts"), (17095, "Faust")],
        "en": [
            (396395, "hamlet"),
            (13554, "Hamlet"),
            (396466, "hamelet"),
            (27937164, "Hamleta"),
            (7796320, "Hamnet"),
        ],
    }

    async def text(request):
        edition, domain = request.url.host.split(".", 1)
        assert domain == "wikipedia.org"
        hits = recorded[edition]
        if request.url.params["srsearch"] in {
            "blorptium~1",
            "Löffelangst~1",
            "змркалица~1",
            "zmrkalica~1",
        }:
            hits = []
        pages = [
            {"ns": 0, "pageid": page, "snippet": f'<span class="searchmatch">{word}</span>'}
            for page, word in hits
        ]
        return httpx.Response(200, json={"query": {"search": pages}})

    wiki.text = text
    return wiki


@pytest.mark.parametrize(
    ("word", "highlight", "page", "expected"),
    [
        ("Љубкана", "Љубљана", 7750, "Љубљана"),
        ("Бакалука", "Бањалука", 133203, "Бањалука"),
        ("ljubkana", "Љубљана", 7750, "Ljubljana"),
        ("bakaluka", "Бањалука", 133203, "Banjaluka"),
    ],
)
def test_serbian_article_matches_survive_script_conversion(
    languages, word, highlight, page, expected
):
    hits = {"sr": ((highlight, page),)}
    assert rank_matches(word, languages["sr"], hits) == [
        TextMatch(expected, "sr", f"https://sr.wikipedia.org/?curid={page}", False)
    ]


@pytest.mark.parametrize(
    ("word", "first", "second"),
    [
        ("priaratska", "prioratska", "prigratska"),
        ("приаратска", "приоратска", "пригратска"),
        ("prioratska", "prioratska", "Prioratski"),
        ("приоратска", "приоратска", "Приоратски"),
    ],
)
async def test_refused_spelling_with_no_headword_keeps_text_sources_in_either_script(
    languages, wikipedia, word, first, second
):
    result = await Dictionary().recover(word, languages["sr"])
    assert not result.choices
    assert result.matches[0] == TextMatch(
        first, "hr", "https://hr.wikipedia.org/?curid=343139", first == word
    )
    assert result.matches[1].word == second
    if first == word:
        assert result.matches[1] == TextMatch(
            second, "sr", "https://sr.wikipedia.org/?curid=2552", False, 1
        )
    assert len({hit.word for hit in result.matches}) == len(result.matches)
    assert parse_qs(urlsplit(result.search_url).query) == {"q": [f'"{word}"']}
    searches = {
        r.url.host: r.url.params["srsearch"]
        for r in wikipedia.requests
        if "srsearch" in r.url.params
    }
    assert searches == {
        "sr.wikipedia.org": "приоратска~1" if first == word else "приаратска~1",
        "hr.wikipedia.org": "prioratska~1" if first == word else "priaratska~1",
    }


@pytest.mark.parametrize(
    ("code", "word", "expected"),
    [
        ("en", "Hamlet", ["hamlet", "hamelet", "Hamleta", "Hamnet"]),
        ("de", "Faust", ["Faust", "Fausts", "Faustner"]),
        ("en", "blorptium", []),
        ("de", "Löffelangst", []),
        ("sr", "змркалица", []),
    ],
)
async def test_full_text_prefers_exact_then_nearby_matches_or_just_the_web_link(
    languages, wikipedia, code, word, expected
):
    result = await Dictionary().recover(word, languages[code])
    assert [match.word for match in result.matches] == expected
    assert all(match.edition == code for match in result.matches)
    assert result.search_url.startswith("https://duckduckgo.com/?q=")
    if word == "Faust":
        assert result.choices == ["Faustkampf"]
        assert [match.position for match in result.matches] == [0, 1, 2]
    else:
        assert not result.choices


def test_combined_order_keeps_the_verified_spelling_and_first_source_for_ties(languages):
    hits = {"sr": (("Мозча", 1153692), ("можда", 1), ("мозга", 57865)), "hr": (("Mozga", 2),)}
    matches = rank_matches("мозда", languages["sr"], hits, ("можда", "мода", "мозак"))
    assert matches == [
        TextMatch("Мозча", "sr", "https://sr.wikipedia.org/?curid=1153692", False, 2),
        TextMatch("мозга", "sr", "https://sr.wikipedia.org/?curid=57865", False, 3),
    ]


async def test_no_text_search_for_explicit_corrections_short_or_invalid_words(languages, wiki):
    reader = Dictionary()
    sr = languages["sr"]
    for word in ["", "z" * 51, "A B", "аb", "A+B"]:
        assert await reader.recover(word, sr) == Recovery([])
    assert not wiki.requests
    assert await reader.recover("Wähl", languages["de"]) == Recovery(["wählen"])
    assert await reader.recover("recieve", languages["en"]) == Recovery(["receive"])
    assert (await reader.recover("Wahl", languages["de"])).search_url.endswith("%22Wahl%22")
    assert all("srsearch" not in r.url.params for r in wiki.requests)


async def test_malformed_pages_and_snippet_markup_are_never_links_or_suggestions(
    languages, wikipedia
):
    span = '<span class="searchmatch">Faust</span>'
    page = {"ns": 0, "pageid": 1, "snippet": span, "title": "Faust", "url": "javascript:bad"}
    pages = [
        {**page, "pageid": True},
        {**page, "pageid": -1},
        {**page, "pageid": "javascript:bad"},
        {**page, "ns": 1},
        {**page, "snippet": "Faust"},
        {**page, "snippet": span.replace("Faust", "Fau<b>st</b>")},
        {**page, "snippet": span.replace("Faust", "Fau st")},
        {**page, "snippet": span.replace("Faust", "Fаust")},
        {**page, "snippet": span + "ner"},
        {**page, "snippet": span.replace("Faust", "Faust!")},
    ]

    async def hostile(request):
        return httpx.Response(200, json={"query": {"search": pages}})

    wikipedia.text = hostile
    result = await Dictionary().recover("Faust", languages["de"])
    assert result.matches == ()
    assert result.search_url.endswith("%22Faust%22")


async def test_full_text_shares_work_keeps_success_on_timeout_and_retries_only_failed_edition(
    languages, wikipedia, timers
):
    respond = wikipedia.text
    cancelled = asyncio.Event()

    async def stall(request):
        if request.url.host == "sr.wikipedia.org":
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        return await respond(request)

    wikipedia.text = stall
    reader = Dictionary()
    sr = languages["sr"]
    first, second = await asyncio.gather(
        reader.recover("prioratska", sr), reader.recover("prioratska", sr)
    )
    assert timers.seconds == pytest.approx(2)
    assert first == second and {hit.edition for hit in first.matches} == {"hr"}
    await asyncio.wait_for(cancelled.wait(), timeout=1)
    wikipedia.text = respond
    assert (await reader.recover("приоратска", sr)).matches[1].word == "Приоратски"
    assert (await reader.recover("prioratska", sr)).matches[1].word == "Prioratski"
    assert [r.url.host for r in wikipedia.requests if "srsearch" in r.url.params].count(
        "hr.wikipedia.org"
    ) == 1
    assert len([r for r in wikipedia.requests if r.url.host == "sr.wikipedia.org"]) == 2


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(429, headers={"Retry-After": "30"}),
        httpx.Response(200, json={"error": {"code": "maxlag"}}),
        httpx.Response(200, content=b"x" * (MAX_BYTES + 1)),
        httpx.Response(200, json={"query": {"search": [{}] * 11}}),
    ],
)
async def test_text_search_limits_fail_open_to_the_web_link(languages, wikipedia, failure):
    async def unavailable(request):
        return failure

    wikipedia.text = unavailable
    reader = Dictionary()
    assert not (await reader.recover("Faust", languages["de"])).matches
    requests = len(wikipedia.requests)
    again = await reader.recover("Faust", languages["de"])
    assert again.search_url.endswith("%22Faust%22")
    assert (len(wikipedia.requests) == requests) == (
        failure.status_code == 429 or b"maxlag" in failure.content
    )


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(seconds=1000.0)
    monkeypatch.setattr(
        "echo_words.dictionary.time", SimpleNamespace(monotonic=lambda: now.seconds)
    )
    return now


async def busy(request):
    return httpx.Response(429, headers={"Retry-After": "30"})


async def lagged(request):
    return httpx.Response(200, json={"error": {"code": "maxlag"}})


async def busy_and_lagged(request):
    return httpx.Response(200, headers={"Retry-After": "30"}, json={"error": {"code": "maxlag"}})


def asked(wiki, host):
    return sum(request.url.host == host for request in wiki.requests)


async def test_busy_wiktionary_is_left_alone_while_wikipedia_still_answers(
    languages, wikipedia, clock
):
    wikipedia.reply = busy
    reader = Dictionary()
    de = languages["de"]
    for word in ("Faust", "Strase"):
        result = await reader.recover(word, de)
        assert not result.choices
        assert {match.word for match in result.matches} == {"Faust", "Fausts", "Faustner"}
    clock.seconds += 29
    assert not (await reader.recover("Faust", de)).choices
    assert asked(wikipedia, "en.wiktionary.org") == 1

    wikipedia.reply = None
    clock.seconds += 2
    assert (await reader.recover("Faust", de)).choices == ["Faustkampf"]


@pytest.mark.parametrize(("reply", "pause"), [(busy, 30), (lagged, 5), (busy_and_lagged, 30)])
async def test_busy_wikipedia_is_left_alone_while_dictionary_choices_still_arrive(
    languages, wikipedia, clock, reply, pause
):
    answer = wikipedia.text
    wikipedia.text = reply
    reader = Dictionary()
    de = languages["de"]
    first = await reader.recover("Strase", de)
    assert first.choices == ["Straße", "Strafe", "Strand"]
    second = await reader.recover("vieleicht", de)
    assert second.choices == ["vielleicht"]
    assert not first.matches and not second.matches

    wikipedia.text = answer
    clock.seconds += pause - 1
    assert not (await reader.recover("vieleicht", de)).matches
    assert asked(wikipedia, "de.wikipedia.org") == 1
    clock.seconds += 2
    assert (await reader.recover("vieleicht", de)).matches
    assert asked(wikipedia, "de.wikipedia.org") == 2


async def test_busy_serbian_wikipedia_does_not_silence_the_croatian_one(
    languages, wikipedia, clock
):
    answer = wikipedia.text

    async def serbian_busy(request):
        reply = busy if request.url.host == "sr.wikipedia.org" else answer
        return await reply(request)

    wikipedia.text = serbian_busy
    reader = Dictionary()
    sr = languages["sr"]
    for word in ("priaratska", "prioratska"):
        result = await reader.recover(word, sr)
        assert {match.edition for match in result.matches} == {"hr"}
    assert asked(wikipedia, "sr.wikipedia.org") == 1
    assert asked(wikipedia, "hr.wikipedia.org") == 2

    wikipedia.text = answer
    clock.seconds += 31
    result = await reader.recover("prioratska", sr)
    assert {match.edition for match in result.matches} == {"hr", "sr"}
    assert asked(wikipedia, "hr.wikipedia.org") == 2


async def test_busy_serbian_wiktionary_leaves_the_english_one_and_is_retried(
    languages, wiki, titles, clock
):
    titles["sr"]["podrska"][-1] = "звиждовка"
    wiki.serbian_reply = busy
    reader = Dictionary()
    sr = languages["sr"]
    assert await reader.choices("podrska", sr) == Suggestions(("podrška",))
    assert (await reader.recover("Wähl", languages["de"])).choices == ["wählen"]
    requests = asked(wiki, "sr.wiktionary.org")
    assert await reader.choices("podrska", sr) == Suggestions()
    assert asked(wiki, "sr.wiktionary.org") == requests

    wiki.serbian_reply = None
    clock.seconds += 31
    assert await reader.choices("podrska", sr) == Suggestions(("podrška", "zviždovka"))


def busy_after(wiki, entries, answered):
    async def reply(request):
        if asked(wiki, "en.wiktionary.org") > answered:
            return await busy(request)
        return httpx.Response(200, json=batch(request, entries))

    return reply


@pytest.mark.parametrize("answered", [0, 1])
async def test_busy_english_wiktionary_leaves_the_serbian_one_and_is_retried(
    languages, wiki, entries, titles, clock, answered
):
    titles["sr"]["podrska"][-1] = "звиждовка"
    wiki.reply = busy_after(wiki, entries, answered)
    reader = Dictionary()
    sr = languages["sr"]
    for _ in range(2):
        assert await reader.choices("podrska", sr) == Suggestions(("zviždovka",))
    assert asked(wiki, "en.wiktionary.org") == answered + 1

    wiki.reply = None
    clock.seconds += 31
    complete = Suggestions(("podrška", "zviždovka"))
    assert await reader.choices("podrska", sr) == complete
    requests = len(wiki.requests)
    assert await reader.choices("podrska", sr) == complete
    assert len(wiki.requests) == requests


@pytest.mark.parametrize("answered", [0, 1])
@pytest.mark.parametrize(
    ("code", "word", "choice"),
    [("de", "vieleicht", "vielleicht"), ("en", "definately", "definitely")],
)
async def test_busy_english_wiktionary_leaves_other_languages_to_the_next_lookup(
    languages, wiki, entries, clock, code, word, choice, answered
):
    wiki.reply = busy_after(wiki, entries, answered)
    reader = Dictionary()
    language = languages[code]
    assert await reader.choices(word, language) == Suggestions()
    assert asked(wiki, "sr.wiktionary.org") == 0

    wiki.reply = None
    clock.seconds += 31
    assert (await reader.choices(word, language)).titles == (choice,)
