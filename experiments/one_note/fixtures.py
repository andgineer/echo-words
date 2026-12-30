"""Every registered fixture as the shot that asks it, and which of them each tier holds."""

from collections.abc import Callable
from dataclasses import dataclass
from bench_items import SENTENCES
from echo_words.wording import (
    plain_text,
    plain_unit,
    split_words,
    unit_context,
    validate_text,
    validate_word,
)
from language_items import LANGUAGE_CASES
from reverse_items import OFFER_WORDS, REVERSE_CASES
from unit_verdict_bench import FIXTURES as VERDICT_FIXTURES

from one_note.article_cases import ARTICLE_CASES, ARTICLE_BEFORE
from one_note.follow_up_cases import (
    DEEP_TRANSLATION_EXPECTATIONS,
    FOLLOW_UP_CASES,
    SENTENCE_FOLLOW_UP_BY_ID,
    FollowUpCase,
    follow_up_entries,
    sentence_entries,
)
from one_note.interpretation_cases import reading_shots
from one_note.languages import LANGUAGES, tokens
from one_note.shots import (
    ARTICLE_KIND,
    DEEP_TRANSLATION_KIND,
    FOLLOW_UP_KIND,
    LANGUAGE_KIND,
    OFFER_ARTICLE_KIND,
    OFFER_KIND,
    REVERSE_KIND,
    SENTENCE_FOLLOW_UP_KIND,
    TYPED_KIND,
    WHOLE_CHIP_JUDGEMENT_KIND,
    WHOLE_CHIP_KIND,
    Shot,
    language_id,
)
from one_note.tier_cases import (
    ATTESTED_CASES,
    ATTESTED_IDS,
    BARE_CASES,
    CONFIRMATION_ANCHOR_IDS,
    CYRILLIC_CASES,
    CYRILLIC_IDS,
    EN_TEXT,
    EXPECTED_UNIT_OVERRIDES,
    HISTORICAL_HARD_IDS,
    IMPERATIVE_CASES,
    IMPERATIVE_CLICK,
    NEIGHBOUR_CASES,
    NEIGHBOUR_IDS,
    ORDINARY_ATTESTED_IDS,
    SMOKE_ATTESTED_IDS,
    SMOKE_CANONICAL_IDS,
    SMOKE_NEIGHBOUR_IDS,
    SMOKE_TYPO_IDS,
    TYPO_CASES,
    TYPO_IDS,
    WORDLIST_CASES,
    WORDLIST_IDS,
)
from one_note.typed_cases import (
    COMMA_GUARD,
    FREE_GUARD,
    INNER_COMMA,
    KEPT_PUNCTUATION,
    PUNCTUATED_FORMULA,
    TYPED_VERDICT_CASES,
    UNPUNCTUATED_FORMULA,
    WHOLE_TEXT_CHIP_CASES,
    closing_mark,
    has_word_comma,
)


def text_shots() -> list[Shot]:
    rows: list[Shot] = []
    for lang, fixtures in SENTENCES.items():
        for index, (source, expected, _fixture_kind) in enumerate(fixtures):
            rows.append(
                Shot(
                    f"text-{lang}-{index}",
                    "text",
                    lang,
                    source,
                    expected_groups=[list(group) for group in expected],
                    expected_kind="text",
                ),
            )
    for index, (source, expected) in enumerate(EN_TEXT):
        rows.append(
            Shot(
                f"text-en-{index}",
                "text",
                "en",
                source,
                expected_groups=[list(group) for group in expected],
                expected_kind="text",
            ),
        )
    return rows


def bare_shots() -> list[Shot]:
    return [
        Shot(
            shot_id,
            "bare",
            lang,
            source,
            expects_morphology=expects_morphology,
            expression=expression,
            expected_kind="unit",
        )
        for shot_id, lang, source, expects_morphology, expression in BARE_CASES
    ]


def verdict_shots() -> list[Shot]:
    return [
        Shot(
            f"verdict:{fixture.fixture_id}",
            "verdict",
            fixture.lang,
            fixture.text,
            expected_kind=(
                "unit"
                if fixture.expected_unit
                or f"verdict:{fixture.fixture_id}" in EXPECTED_UNIT_OVERRIDES
                else "text"
            ),
            accepted=list(fixture.accepted),
        )
        for fixture in VERDICT_FIXTURES
    ]


def typo_shots() -> list[Shot]:
    rows = [
        Shot(
            case.shot_id,
            "typo",
            case.lang,
            case.submitted,
            expected_kind="unit",
            expected_suggestion=case.suggestion,
        )
        for case in TYPO_CASES
    ]
    invalid = [
        shot.shot_id
        for shot in rows
        if validate_word(shot.source, LANGUAGES[shot.lang]) is not None
    ]
    if invalid:
        raise RuntimeError("invalid registered typo inputs: " + ", ".join(invalid))
    return rows


def neighbour_shots() -> list[Shot]:
    rows = [
        Shot(
            case.shot_id,
            "neighbour",
            case.lang,
            case.submitted,
            expected_kind="unit",
            expected_suggestion=case.neighbour,
        )
        for case in NEIGHBOUR_CASES
    ]
    invalid = [
        shot.shot_id
        for shot in rows
        if validate_word(shot.source, LANGUAGES[shot.lang]) is not None
    ]
    if invalid:
        raise RuntimeError("invalid registered neighbour inputs: " + ", ".join(invalid))
    return rows


def whole_text_chip_shots() -> list[Shot]:
    """Each tap as production asks it: the carried text decided as the endpoint decides
    it, which for these chips leaves no context at all."""
    for case in WHOLE_TEXT_CHIP_CASES:
        language = LANGUAGES[case.lang]
        whole = tokens(case.carried, case.lang) == tokens(case.label, case.lang)
        if not whole or validate_word(case.label, language, comma_between_words=True) is not None:
            raise RuntimeError(f"{case.shot_id} is not a chip for its whole carried text")
        if validate_text(case.carried, language) is not None or len(split_words(case.carried)) < 2:
            raise RuntimeError(f"{case.shot_id} carries no text the answer could read as text")
    return [
        Shot(
            case.shot_id,
            WHOLE_CHIP_KIND,
            case.lang,
            case.label,
            context=unit_context(case.carried, case.label, LANGUAGES[case.lang]),
            expected_kind="unit",
        )
        for case in WHOLE_TEXT_CHIP_CASES
    ]


def whole_text_judgement_shots() -> list[Shot]:
    """The judgement a tap asks beside the article: whether the chip's wording is used."""
    return [
        Shot(attestation_id(case.shot_id), WHOLE_CHIP_JUDGEMENT_KIND, case.lang, case.label)
        for case in WHOLE_TEXT_CHIP_CASES
    ]


def typed_verdict_shots() -> list[Shot]:
    formulas = {
        (case.lang, " ".join(split_words(case.typed)))
        for case in TYPED_VERDICT_CASES
        if case.klass == PUNCTUATED_FORMULA
    }
    for case in TYPED_VERDICT_CASES:
        words = " ".join(split_words(case.typed))
        # What the submit box sends: unchanged by normalization, and more than one word,
        # so the prompt leaves the branch to the answer.
        typed = plain_text(case.typed) == case.typed and len(split_words(case.typed)) > 1
        if not typed or validate_text(case.typed, LANGUAGES[case.lang]) is not None:
            raise RuntimeError(f"{case.shot_id} is not a submission the answer decides")
        unpunctuated = case.klass == UNPUNCTUATED_FORMULA
        mark = closing_mark(case.typed)
        carries = {
            UNPUNCTUATED_FORMULA: words == case.typed,
            # A list keeps the comma between its words; neither class closes on a mark.
            FREE_GUARD: plain_unit(case.typed) == case.typed,
            KEPT_PUNCTUATION: mark in {"!", "?"},
            INNER_COMMA: has_word_comma(case.typed),
            COMMA_GUARD: has_word_comma(case.typed),
        }.get(case.klass, bool(mark))
        if not carries:
            raise RuntimeError(f"{case.shot_id} does not carry the punctuation its class names")
        if unpunctuated and (case.lang, words) not in formulas:
            raise RuntimeError(f"{case.shot_id} is no punctuated formula's own wording")
    return [
        Shot(case.shot_id, TYPED_KIND, case.lang, case.typed, expected_kind=case.expected_kind)
        for case in TYPED_VERDICT_CASES
    ]


def article_shots() -> list[Shot]:
    """Each fixture as production asks it: a word typed into the box, or a chip tapped in a
    sentence whose own words give no article away before the unit."""
    for case in ARTICLE_CASES:
        language = LANGUAGES[case.lang]
        if validate_word(case.submitted, language) is not None:
            raise RuntimeError(f"{case.shot_id} is not a wording the box accepts")
        # A noun's card adds an article to what was typed, or keeps the one typed with it.
        expected = (
            case.carded.casefold() != case.submitted.casefold() or len(case.carded.split()) > 1
            if case.noun
            else case.carded == case.submitted
        )
        if not expected:
            raise RuntimeError(f"{case.shot_id} expects a card its requirement does not name")
        if case.context:
            if not unit_context(case.context, case.submitted, language):
                raise RuntimeError(f"{case.shot_id} carries no context the app would keep")
            told = [match.group(1) for match in ARTICLE_BEFORE.finditer(case.context)]
            if case.submitted in told:
                raise RuntimeError(f"{case.shot_id} hands the article over in its sentence")
    return [
        Shot(
            case.shot_id,
            ARTICLE_KIND,
            case.lang,
            case.submitted,
            context=(
                unit_context(case.context, case.submitted, LANGUAGES[case.lang])
                if case.context
                else ""
            ),
            expected_kind="unit",
        )
        for case in ARTICLE_CASES
    ]


def neighbour_ids_for_tier(tier: str) -> frozenset[str]:
    return SMOKE_NEIGHBOUR_IDS if tier == "smoke" else NEIGHBOUR_IDS


def attestation_id(shot_id: str) -> str:
    return f"attestation-{shot_id}"


def correction_id(shot_id: str) -> str:
    return f"correction-{shot_id}"


def attestation_shots() -> list[Shot]:
    """The standalone judgement, which production asks in parallel with the article.

    Asked for the misspellings too: it refuses most of them, and what production does
    with that refusal — nothing, when the article corrected the spelling — is the
    behaviour those fixtures exist to hold.
    """
    return [
        Shot(
            attestation_id(case.shot_id),
            "attestation",
            case.lang,
            case.submitted,
            expected_kind=None,
        )
        for case in (*ATTESTED_CASES, *TYPO_CASES)
    ] + [
        Shot(attestation_id(shot_id), "attestation", "de", source)
        for shot_id, (source, _lemma) in IMPERATIVE_CASES.items()
    ]


def imperative_shots() -> list[Shot]:
    rows = [
        Shot(shot_id, "imperative", "de", source, expected_kind="unit", expects_morphology=True)
        for shot_id, (source, _lemma) in IMPERATIVE_CASES.items()
    ]
    rows.append(
        Shot(
            IMPERATIVE_CLICK.text_id, "text", "de", "Wähl alle richtigen Lösungen aus.",
            expected_kind="text", expected_groups=[["Wähl", "aus"]],
        ),
    )
    return rows


def imperative_ids_for_tier(tier: str) -> frozenset[str]:
    return frozenset((*IMPERATIVE_CASES, IMPERATIVE_CLICK.text_id)) if tier == "full" else frozenset()


def wordlist_shots() -> list[Shot]:
    return [
        Shot(case.shot_id, "wordlist", case.lang, case.submitted, expected_kind="text")
        for case in WORDLIST_CASES
    ]


def cyrillic_shots() -> list[Shot]:
    rows = [
        Shot(case.shot_id, "cyrillic", case.lang, case.submitted, expected_kind="unit")
        for case in CYRILLIC_CASES
    ]
    invalid = [
        shot.shot_id
        for shot in rows
        if validate_word(shot.source, LANGUAGES[shot.lang]) is not None
    ]
    if invalid:
        raise RuntimeError("invalid Cyrillic inputs: " + ", ".join(invalid))
    return rows


def attested_shots() -> list[Shot]:
    return [
        Shot(
            case.shot_id,
            "attested",
            case.lang,
            case.submitted,
            expected_kind="unit" if case.attested else None,
        )
        for case in ATTESTED_CASES
    ]


def canonical_ids_for_tier(tier: str) -> frozenset[str]:
    if tier == "smoke":
        return SMOKE_CANONICAL_IDS
    if tier == "confirmation":
        downstream = {shot.shot_id for shot in (*text_shots(), *bare_shots())}
        return frozenset(downstream | HISTORICAL_HARD_IDS | CONFIRMATION_ANCHOR_IDS)
    if tier == "full":
        return frozenset(shot.shot_id for shot in initial_shots())
    raise ValueError(f"unknown benchmark tier: {tier}")


def typo_ids_for_tier(tier: str) -> frozenset[str]:
    return SMOKE_TYPO_IDS if tier == "smoke" else TYPO_IDS


def attested_ids_for_tier(tier: str) -> frozenset[str]:
    if tier == "smoke":
        return SMOKE_ATTESTED_IDS
    # The ordinary-word class is a measurement, and it is taken on the full tier only:
    # twelve calls is a real share of a smaller tier's budget.
    return ATTESTED_IDS if tier == "full" else ATTESTED_IDS - ORDINARY_ATTESTED_IDS


def attestation_ids_for_tier(tier: str) -> frozenset[str]:
    judged = attested_ids_for_tier(tier) | typo_ids_for_tier(tier)
    if tier == "full":
        judged = judged.union(IMPERATIVE_CASES)
    return frozenset(attestation_id(shot_id) for shot_id in judged)


def cyrillic_ids_for_tier(_tier: str) -> frozenset[str]:
    # Six calls on every tier: a source language sharing the target's script is a
    # path no other fixture covers, and no tier is worth running blind to it.
    return CYRILLIC_IDS


def wordlist_ids_for_tier(tier: str) -> frozenset[str]:
    # Three calls, on the full tier only: the class exists to be measured, not gated.
    return WORDLIST_IDS if tier == "full" else frozenset()


def initial_shots() -> list[Shot]:
    return [*text_shots(), *bare_shots(), *verdict_shots()]


def reverse_id(lang: str, case_id: str) -> str:
    return f"reverse-{lang}-{case_id}"


def offer_id(slug: str) -> str:
    return f"offer-sr-{slug}"


def offer_article_id(slug: str) -> str:
    return f"offer-article-sr-{slug}"


def offer_correction_id(slug: str) -> str:
    return f"offer-correction-sr-{slug}"


REVERSE_BY_ID = {
    reverse_id(lang, case.case_id): case for case in REVERSE_CASES for lang in case.langs
}


def reverse_shots() -> list[Shot]:
    return [
        Shot(reverse_id(lang, case.case_id), REVERSE_KIND, lang, case.word, expected_kind=case.verdict)
        for case in REVERSE_CASES
        for lang in case.langs
    ]


def language_shots() -> list[Shot]:
    return [Shot(language_id(case), LANGUAGE_KIND, case.lang, case.text) for case in LANGUAGE_CASES]


def offer_shots() -> list[Shot]:
    """What the Serbian tab does with a typed Russian word Serbian could also spell.

    The offer follows only an entry that ends refused, and the article answering beside
    the judgement can overrule a refusal by correcting the word, so both are asked.
    """
    rows: list[Shot] = []
    for slug, word in OFFER_WORDS:
        rows.append(Shot(offer_id(slug), OFFER_KIND, "sr", word))
        rows.append(Shot(offer_article_id(slug), OFFER_ARTICLE_KIND, "sr", word, expected_kind="unit"))
    return rows


def follow_up_shot(case: FollowUpCase, exchanges: list[dict]) -> Shot:
    sentence = case.shot_id in SENTENCE_FOLLOW_UP_BY_ID
    kind = SENTENCE_FOLLOW_UP_KIND if sentence else FOLLOW_UP_KIND
    entries = sentence_entries() if sentence else follow_up_entries()
    lang = entries[case.entry]["lang"]
    return Shot(case.shot_id, kind, lang, case.question, exchanges=exchanges)


def follow_up_first_turns(cases: tuple[FollowUpCase, ...] = FOLLOW_UP_CASES) -> list[Shot]:
    return [follow_up_shot(case, []) for case in cases if not case.follows]


def deep_translation_shots() -> list[Shot]:
    return [
        Shot(f"deep-translation-{lang}", DEEP_TRANSLATION_KIND, lang, entry["word"])
        for lang, entry in sentence_entries().items()
        if lang in DEEP_TRANSLATION_EXPECTATIONS
    ]


@dataclass(frozen=True)
class FixtureGroup:
    """A group of fixtures, the command that asks them, and what each tier holds of them.

    Registering a group here is what gets it asked, read back and, for a tier, counted. One
    with no tier is asked on demand and needs a report of its own in `reports.py`.
    """

    command: str
    shots: Callable[[], list[Shot]]
    ids_for_tier: Callable[[str], frozenset[str]] | None = None


FIXTURE_GROUPS = (
    FixtureGroup("run-readings", reading_shots),
    FixtureGroup("run", imperative_shots, imperative_ids_for_tier),
    FixtureGroup("run", initial_shots, canonical_ids_for_tier),
    FixtureGroup("run", typo_shots, typo_ids_for_tier),
    FixtureGroup("run", attested_shots, attested_ids_for_tier),
    FixtureGroup("run", attestation_shots, attestation_ids_for_tier),
    FixtureGroup("run", neighbour_shots, neighbour_ids_for_tier),
    FixtureGroup("run", wordlist_shots, wordlist_ids_for_tier),
    FixtureGroup("run", cyrillic_shots, cyrillic_ids_for_tier),
    FixtureGroup("run-clicks", whole_text_chip_shots),
    FixtureGroup("run-clicks", whole_text_judgement_shots),
    FixtureGroup("run-typed", typed_verdict_shots),
    FixtureGroup("run-articles", article_shots),
    FixtureGroup("run-reverse", reverse_shots),
    FixtureGroup("run-reverse", offer_shots),
)


def registered_shots(command: str | None = None) -> list[Shot]:
    """Every registered fixture, or those one command asks, in the order they are asked."""
    return [
        shot
        for group in FIXTURE_GROUPS
        if command is None or group.command == command
        for shot in group.shots()
    ]


def initial_jobs_for_tier(tier: str) -> list[Shot]:
    jobs = []
    for group in FIXTURE_GROUPS:
        if group.ids_for_tier is not None:
            wanted = group.ids_for_tier(tier)
            jobs += [shot for shot in group.shots() if shot.shot_id in wanted]
    return jobs
