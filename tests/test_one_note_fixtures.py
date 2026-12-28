import unicodedata

import pytest
from one_note.article_cases import ARTICLE_IDS, ArticleCase
from one_note.fixtures import (
    FIXTURE_GROUPS,
    article_shots,
    attestation_id,
    attestation_ids_for_tier,
    attestation_shots,
    attested_ids_for_tier,
    canonical_ids_for_tier,
    cyrillic_ids_for_tier,
    follow_up_first_turns,
    initial_jobs_for_tier,
    typed_verdict_shots,
    typo_shots,
    whole_text_chip_shots,
    whole_text_judgement_shots,
    wordlist_ids_for_tier,
)
from one_note.follow_up_cases import (
    BASE_ONLY,
    DEEPER_ONLY,
    FOLLOW_UP_BY_ID,
    FOLLOW_UP_CASES,
    FOLLOW_UP_REQUIREMENTS,
    NEW_SENTENCE,
    SENTENCE_FOLLOW_UP_CASES,
    FollowUpCase,
    follow_up_entries,
    sentence_entries,
)
from one_note.languages import LANGUAGES, TARGET_NAME
from one_note.reports import FAMILY_REPORTS
from one_note.running import COMMANDS, click_jobs, registered_jobs
from one_note.shots import SENTENCE_FOLLOW_UP_KIND, Shot, prompt_for
from one_note.tier_cases import (
    ATTESTED_BY_ID,
    ATTESTED_IDS,
    CLICK_IDS,
    CONFIRMATION_ANCHOR_IDS,
    CYRILLIC_BY_ID,
    CYRILLIC_IDS,
    HISTORICAL_HARD_IDS,
    IMPERATIVE_CASES,
    IMPERATIVE_CLICK,
    ORDINARY_ATTESTED_IDS,
    SMOKE_ATTESTED_IDS,
    SMOKE_CANONICAL_IDS,
    TIER_NAMES,
    TYPO_IDS,
    clicks_for_tier,
)
from one_note.typed_cases import (
    TYPED_BY_ID,
    TYPED_IDS,
    TYPED_VERDICT_CASES,
    WHOLE_TEXT_CHIP_BY_ID,
    WHOLE_TEXT_CHIP_IDS,
    TypedVerdictCase,
    closing_mark,
    has_word_comma,
)

from echo_words.follow_up import follow_up_material, follow_up_prompt, reading_text
from echo_words.prompt import Chip, build_attestation_prompt, build_prompt
from echo_words.wording import unit_context


def test_tier_manifests_have_frozen_non_overlapping_counts():
    assert len(SMOKE_CANONICAL_IDS) == 31
    assert len(HISTORICAL_HARD_IDS) == 38
    assert len(CONFIRMATION_ANCHOR_IDS) == 8
    assert len(canonical_ids_for_tier("confirmation")) == 82
    assert len(canonical_ids_for_tier("full")) == 159
    assert len(initial_jobs_for_tier("smoke")) + len(CLICK_IDS) == 62
    assert len(initial_jobs_for_tier("confirmation")) + len(CLICK_IDS) == 132
    assert len(initial_jobs_for_tier("full")) + len(clicks_for_tier("full")) == 234
    # A source language written in the target language's script is six calls on every
    # tier: no other fixture exercises the card path where the two scripts are shared.
    assert len(cyrillic_ids_for_tier("smoke")) == 6
    assert {CYRILLIC_BY_ID[i].lang for i in CYRILLIC_IDS} == {"bg", "uk"}
    # A word list is measured on the full tier only, at three calls.
    assert len(wordlist_ids_for_tier("full")) == 3
    assert wordlist_ids_for_tier("confirmation") == frozenset()
    assert len(attested_ids_for_tier("smoke")) == 5
    assert len(attested_ids_for_tier("confirmation")) == 10
    assert len(attested_ids_for_tier("full")) == 16
    # Every attested fixture is judged twice, as production judges it.
    assert len(attestation_ids_for_tier("full")) == 26
    # The ordinary-word class is measured on the full tier and gates nothing there.
    assert len(ORDINARY_ATTESTED_IDS) == 6
    assert not ORDINARY_ATTESTED_IDS & attested_ids_for_tier("confirmation")
    assert all(ATTESTED_BY_ID[i].attested for i in ORDINARY_ATTESTED_IDS)
    assert all("Do not write an article" in prompt_for(shot) for shot in attestation_shots())
    assert not ATTESTED_IDS & TYPO_IDS
    # Both classes are represented at every tier, or the arm measures only one error.
    assert {ATTESTED_BY_ID[i].attested for i in SMOKE_ATTESTED_IDS} == {True, False}
    assert "verdict:clauses:sr:0" in HISTORICAL_HARD_IDS
    assert "verdict:fragments:en:1" in CONFIRMATION_ANCHOR_IDS


def test_every_group_has_its_command_and_only_one_outside_the_tiers_its_own_report():
    screened = frozenset().union(*(kinds for kinds, _screen in FAMILY_REPORTS))

    for group in FIXTURE_GROUPS:
        kinds = {shot.kind for shot in group.shots()}
        assert kinds
        assert group.command in COMMANDS
        if group.ids_for_tier is None:
            assert kinds <= screened
        else:
            assert not kinds & screened


def test_full_tier_pairs_each_imperative_with_its_own_standalone_judgement():
    jobs = {shot.shot_id: shot for shot in initial_jobs_for_tier("full")}
    assert dict(IMPERATIVE_CASES.values()) == {
        "Wähl": "wählen",
        "wähl": "wählen",
        "Wähle": "wählen",
        "Hol": "holen",
    }
    for key, (source, _lemma) in IMPERATIVE_CASES.items():
        article, judgement = jobs[key], jobs[attestation_id(key)]
        assert article.source == judgement.source == source
        assert prompt_for(article) == build_prompt(
            LANGUAGES["de"],
            source,
            TARGET_NAME,
            unit_intent=True,
            typed=True,
        )
        assert prompt_for(judgement) == build_attestation_prompt(LANGUAGES["de"], source)
    assert jobs[IMPERATIVE_CLICK.text_id].source == "Wähl alle richtigen Lösungen aus."
    assert IMPERATIVE_CLICK in clicks_for_tier("full")
    for tier in ("smoke", "confirmation"):
        assert IMPERATIVE_CLICK not in clicks_for_tier(tier)
        assert not set(IMPERATIVE_CASES).intersection(
            shot.shot_id for shot in initial_jobs_for_tier(tier)
        )


def test_registered_typo_inputs_are_valid_unit_intent_cases():
    rows = typo_shots()

    assert [row.source for row in rows] == [
        "recieve",
        "Strase",
        "мозда",
        "definately",
        "vieleicht",
        "podrska",
    ]
    assert all("The learner selected this unit" in prompt_for(row) for row in rows)
    assert all('"kind": "text"' not in prompt_for(row) for row in rows)


def test_typed_fixtures_ask_for_the_language_and_chips_do_not():
    typed = next(shot for shot in initial_jobs_for_tier("full") if shot.kind == "bare")
    chip = Shot("click-x", "context", "de", "steht auf", context="Er steht auf.")

    assert "submission_language" in prompt_for(typed)
    assert "submission_language" not in prompt_for(chip)


def test_a_whole_text_chip_is_asked_exactly_as_a_bare_lookup_of_its_wording():
    for shot in whole_text_chip_shots():
        case = WHOLE_TEXT_CHIP_BY_ID[shot.shot_id]

        # The fixture carries the whole text its chip came from, and the endpoint's own
        # decision is what leaves it no context.
        assert case.carried != case.label
        assert unit_context(case.carried, case.label, LANGUAGES[shot.lang]) == ""
        assert shot.context == ""
        assert prompt_for(shot) == build_prompt(
            LANGUAGES[shot.lang],
            case.label,
            TARGET_NAME,
            unit_intent=True,
        )


def test_the_chip_named_in_latin_under_cyrillic_text_is_asked_the_measured_prompt():
    serbian = LANGUAGES["sr"]
    measured = next(
        shot for shot in whole_text_chip_shots() if shot.shot_id == "whole-chip-sr-laku-noc"
    )

    asked = build_prompt(
        serbian,
        "laku noć",
        TARGET_NAME,
        context=unit_context("Лаку ноћ!", "laku noć", serbian),
        unit_intent=True,
    )

    assert asked == prompt_for(measured)


def _alphabet(text: str) -> str:
    (alphabet,) = {unicodedata.name(char).split()[0] for char in text if char.isalpha()}
    return alphabet


def test_every_typed_class_is_instantiated_in_every_language():
    by_class: dict[str, dict[str, list[TypedVerdictCase]]] = {}
    for case in TYPED_VERDICT_CASES:
        by_class.setdefault(case.klass, {}).setdefault(case.lang, []).append(case)

    assert {lang: len(rows) for lang, rows in by_class["formula"].items()} == {
        "de": 7,
        "en": 5,
        "sr": 4,
    }
    assert all(len(rows) >= 2 for rows in by_class["guard"].values())
    for klass in ("guard", "expression", "chunk", "kept", "free", "inner", "comma"):
        assert set(by_class[klass]) == {"de", "en", "sr"}
    # Each copied mark the instruction names reaches the answer at least once.
    punctuated = [
        case.typed
        for case in TYPED_VERDICT_CASES
        if case.klass not in {"unpunctuated", "free", "inner", "comma"}
    ]
    assert all(any(text.endswith(mark) for text in punctuated) for mark in ("!", "?", ".", ","))
    assert any(text.startswith(("„", '"')) for text in punctuated)
    assert all(
        case.typed.endswith(("!", "?")) for rows in by_class["guard"].values() for case in rows
    )
    # A chunk is copied with each mark, and a formula keeps each of its own.
    chunks = [case.typed for rows in by_class["chunk"].values() for case in rows]
    assert all(any(text.endswith(mark) for text in chunks) for mark in ("!", ".", ","))
    kept = [case.typed for rows in by_class["kept"].values() for case in rows]
    assert all(any(text.endswith(mark) for text in kept) for mark in ("!", "?"))
    # A free combination in each language, and a list of two words.
    assert any(", " in case.typed for rows in by_class["free"].values() for case in rows)
    # A formula's own comma, with and without a mark copied after it, in both of
    # Serbian's alphabets; and clauses and free combinations a comma runs through.
    inner = [case.typed for rows in by_class["inner"].values() for case in rows]
    assert any(text.endswith(".") for text in inner)
    assert any(text[-1].isalpha() for text in inner)
    assert any(text.count(", ") > 1 for text in inner)
    for klass in ("inner", "comma"):
        scripts = {_alphabet(case.typed) for case in by_class[klass]["sr"]}
        assert scripts == {"LATIN", "CYRILLIC"}
    assert all(
        has_word_comma(case.typed)
        for klass in ("inner", "comma")
        for rows in by_class[klass].values()
        for case in rows
    )
    assert {
        case.shot_id: case.expected_kind
        for case in TYPED_VERDICT_CASES
        if case.expected_kind == "text"
    } == {
        case.shot_id: "text"
        for klass in ("guard", "free", "comma")
        for rows in by_class[klass].values()
        for case in rows
    }


@pytest.mark.parametrize(
    ("shot_id", "expected"),
    [
        ("kept-de-na-und", "kept"),
        ("chunk-en-out-of-the-blue", "dropped"),
        ("expression-en-other-hand", "dropped"),
        ("formula-de-gern-geschehen", "dropped"),
        ("formula-de-bis-gleich", ""),
        ("formula-de-vielen-dank", ""),
        ("guard-en-keys", ""),
        ("unpunctuated-de-bis-gleich", ""),
    ],
)
def test_a_headword_is_expected_to_keep_only_a_mark_that_is_its_chunk_s_own(shot_id, expected):
    assert TYPED_BY_ID[shot_id].headword_mark == expected


@pytest.mark.parametrize(
    ("typed", "mark"),
    [("„Vielen Dank!“", "!"), ('"Happy birthday!"', "!"), ("Na und?", "?"), ("Bis gleich", "")],
)
def test_a_closing_mark_is_read_past_the_quotation_marks_around_it(typed, mark):
    assert closing_mark(typed) == mark


@pytest.mark.parametrize(
    ("klass", "typed"),
    [
        ("kept", "Na und."),
        ("kept", "Na und"),
        ("free", "gave up far too easily!"),
        ("inner", "Nein danke."),
        ("comma", "Nein ich habe keine Zeit."),
    ],
)
def test_a_new_class_s_fixture_must_carry_the_punctuation_it_names(monkeypatch, klass, typed):
    stray = TypedVerdictCase(f"{klass}-de-stray", "de", typed, klass)
    monkeypatch.setattr("one_note.fixtures.TYPED_VERDICT_CASES", (*TYPED_VERDICT_CASES, stray))

    with pytest.raises(RuntimeError, match=f"{klass}-de-stray does not carry the punctuation"):
        typed_verdict_shots()


def test_a_formula_without_punctuation_must_be_a_measured_formula_s_own_wording(monkeypatch):
    stray = TypedVerdictCase("unpunctuated-de-guten-abend", "de", "Guten Abend", "unpunctuated")
    monkeypatch.setattr("one_note.fixtures.TYPED_VERDICT_CASES", (*TYPED_VERDICT_CASES, stray))

    with pytest.raises(RuntimeError, match="unpunctuated-de-guten-abend is no punctuated formula"):
        typed_verdict_shots()


def test_a_fixture_must_carry_the_punctuation_its_class_names(monkeypatch):
    bare = TypedVerdictCase("formula-de-guten-abend", "de", "Guten Abend", "formula")
    monkeypatch.setattr("one_note.fixtures.TYPED_VERDICT_CASES", (*TYPED_VERDICT_CASES, bare))

    with pytest.raises(RuntimeError, match="formula-de-guten-abend does not carry the punctuation"):
        typed_verdict_shots()


def test_a_typed_verdict_is_asked_exactly_as_typed_with_the_branch_left_to_the_answer():
    for shot in typed_verdict_shots():
        prompt = prompt_for(shot)

        assert prompt == build_prompt(
            LANGUAGES[shot.lang],
            shot.source,
            TARGET_NAME,
            typed=True,
        )
        assert f'Analyse this submitted text: "{shot.source}"' in prompt


def test_the_extras_are_asked_on_demand_and_sit_outside_every_tier():
    judgements = {shot.shot_id for shot in whole_text_judgement_shots()}
    extras = WHOLE_TEXT_CHIP_IDS | TYPED_IDS | judgements

    for tier in TIER_NAMES:
        assert not extras & {shot.shot_id for shot in initial_jobs_for_tier(tier)}
    assert not extras & CLICK_IDS
    assert click_jobs({}, []) == []
    chosen = click_jobs({}, ["whole-chip-de-bis-gleich"])
    assert [shot.shot_id for shot in chosen] == ["whole-chip-de-bis-gleich"]
    with pytest.raises(SystemExit, match="unknown click ids: formula-de-bis-gleich"):
        click_jobs({}, ["formula-de-bis-gleich"])
    assert {shot.shot_id for shot in registered_jobs("run-typed", [], "typed")} == TYPED_IDS
    assert [shot.shot_id for shot in registered_jobs("run-typed", ["guard-en-keys"], "typed")] == [
        "guard-en-keys"
    ]
    with pytest.raises(SystemExit, match="unknown typed ids: whole-chip-de-bis-gleich"):
        registered_jobs("run-typed", ["whole-chip-de-bis-gleich"], "typed")


def _follow_up_texts(case: "FollowUpCase") -> tuple[str, str]:
    entry = follow_up_entries()[case.entry]
    return reading_text(entry["analysis"]), reading_text(entry["detail"])


def test_every_follow_up_requirement_has_a_fixture():
    assert {case.requirement for case in FOLLOW_UP_CASES} == set(
        FOLLOW_UP_REQUIREMENTS,
    )


@pytest.mark.parametrize("case", FOLLOW_UP_CASES, ids=lambda case: case.shot_id)
def test_each_follow_up_fixture_instantiates_its_requirement(case: "FollowUpCase"):
    analysis, detail = _follow_up_texts(case)
    if case.requirement == BASE_ONLY:
        assert all(passage in analysis and passage not in detail for passage in case.passages)
    elif case.requirement == DEEPER_ONLY:
        assert all(passage in detail and passage not in analysis for passage in case.passages)
    elif case.requirement == NEW_SENTENCE:
        assert all(passage not in analysis + detail for passage in case.passages)
    else:
        earlier = FOLLOW_UP_BY_ID[case.follows]
        assert (earlier.entry, earlier.follows) == (case.entry, "")
    assert case.passages or case.follows


def test_a_follow_up_is_asked_with_the_production_prompt_built_from_the_entrys_markup():
    case = FOLLOW_UP_BY_ID["follow-up-deeper-de-aufheben"]
    entry = follow_up_entries()[case.entry]
    (shot,) = [shot for shot in follow_up_first_turns() if shot.shot_id == case.shot_id]

    material = follow_up_material(
        submitted=entry["word"],
        question=case.question,
        analysis_html=entry["analysis"],
        analysed_as=entry["analysed_as"],
        context=entry["context"],
        chips=[Chip(chip["label"], chip["note"]) for chip in entry["chips"]],
        detail_html=entry["detail"],
    )
    prompt = prompt_for(shot)
    assert prompt == follow_up_prompt(LANGUAGES["de"], "Russian", material, locale="ru")
    assert "=== Полная статья ===" in prompt


def test_the_article_fixtures_are_asked_as_the_app_asks_them_and_outside_every_tier():
    shots = {shot.shot_id: shot for shot in article_shots()}

    assert set(shots) == ARTICLE_IDS
    for tier in TIER_NAMES:
        assert not ARTICLE_IDS & {shot.shot_id for shot in initial_jobs_for_tier(tier)}
    sea = shots["article-de-see-sea"]
    assert prompt_for(sea) == build_prompt(
        LANGUAGES["de"],
        "See",
        "Russian",
        context=sea.context,
        unit_intent=True,
    )
    assert prompt_for(shots["article-de-der-hund"]) == build_prompt(
        LANGUAGES["de"],
        "der Hund",
        "Russian",
        typed=True,
    )
    assert prompt_for(shots["article-de-hund"]) == build_prompt(
        LANGUAGES["de"],
        "Hund",
        "Russian",
        unit_intent=True,
        typed=True,
    )
    assert [
        shot.shot_id for shot in registered_jobs("run-articles", ["article-de-hund"], "article")
    ] == ["article-de-hund"]
    with pytest.raises(SystemExit, match="unknown article ids: guard-en-keys"):
        registered_jobs("run-articles", ["guard-en-keys"], "article")


def test_an_article_fixture_whose_sentence_names_the_gender_is_refused(monkeypatch):
    told = ArticleCase(
        "article-de-told",
        "de",
        "See",
        "die See",
        "a sentence that gives the article away",
        context="Wir fahren auf die See hinaus.",
    )
    monkeypatch.setattr("one_note.fixtures.ARTICLE_CASES", (told,))

    with pytest.raises(RuntimeError, match="hands the article over"):
        article_shots()


def test_sentence_follow_up_can_ask_about_a_passage_unique_to_recorded_deep_translation():
    cases = SENTENCE_FOLLOW_UP_CASES
    case = next(case for case in cases if case.requirement == DEEPER_ONLY)
    entry = sentence_entries()[case.entry]
    analysis = reading_text(entry["analysis"])
    detail = reading_text(entry["detail"])

    assert all(passage in detail and passage not in analysis for passage in case.passages)
    [shot] = [shot for shot in follow_up_first_turns(cases) if shot.shot_id == case.shot_id]
    prompt = prompt_for(shot)
    assert shot.kind == SENTENCE_FOLLOW_UP_KIND
    assert entry["word"] in prompt
    assert f"=== Подробный перевод ===\n{detail}\n" in prompt
