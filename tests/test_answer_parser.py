import json
import logging
from pathlib import Path

import pytest

from echo_words.answer_parser import (
    MAX_COMPLETE_ANSWER_CHARS,
    MAX_EQUIVALENTS,
    PAYLOAD_LOG_LIMIT,
    Equivalent,
    ReverseAnswer,
    Verdict,
    extract_answer,
    json_object,
    parse_attestation,
    parse_reverse,
    parse_submission_language,
    reverse_example_issue,
)
from echo_words.card import ParsedText, ParsedUnit

NAMED_LANGUAGE = json.loads(
    (Path(__file__).parent / "data" / "named_language_recorded.json").read_text(encoding="utf-8"),
)["answers"]


def unit_json():
    return json.dumps(
        {
            "kind": "unit",
            "word": "bank",
            "word_relation": "same",
            "suggestion": "",
            "meanings": [
                {
                    "label": "",
                    "translations": ["банк"],
                    "examples": [
                        {
                            "text": "The bank opens.",
                            "translation": "Банк открыт.",
                            "highlighted": "The <b>bank</b> opens.",
                            "gapped": "The ___ opens.",
                        },
                    ],
                },
            ],
            "segments": [],
        },
    )


def test_answer_extraction_returns_the_discriminated_branch(languages):
    unit = extract_answer(f"article===CARD==={unit_json()}", "bank", languages["en"])
    text = extract_answer(
        'translation===CARD==={"kind":"text","combinations":[]}',
        "The bank opens.",
        languages["en"],
    )

    assert isinstance(unit, ParsedUnit)
    assert isinstance(text, ParsedText)


def test_rejected_payload_is_logged_bounded(languages, caplog):
    payload = '{"kind":"unit","junk":"' + "x" * (PAYLOAD_LOG_LIMIT * 2)
    with caplog.at_level(logging.WARNING, logger="echo_words.answer_parser"):
        assert extract_answer(f"article===CARD==={payload}", "word", languages["en"]) is None
    assert f"({len(payload)} chars)" in caplog.text


def test_a_rejected_payload_is_logged_beside_the_context_it_was_asked_about(
    languages,
    caplog,
):
    """Most rejections are the answer and the context disagreeing, and a copy that
    missed the sentence by one word is indistinguishable from an invented one unless
    the sentence is there to compare it against."""
    payload = '{"kind":"unit","word":"Treppe","meanings":[]}'
    with caplog.at_level(logging.WARNING, logger="echo_words.answer_parser"):
        assert (
            extract_answer(
                f"article===CARD==={payload}",
                "Treppe",
                languages["de"],
                context="Wir nehmen die Treppe.",
            )
            is None
        )
    assert "in context 'Wir nehmen die Treppe.'" in caplog.text


def test_oversized_complete_answer_is_rejected_before_payload_parsing(
    languages,
    monkeypatch,
):
    def should_not_parse(*_args, **_kwargs):
        raise AssertionError("oversized answers must stop before JSON decoding")

    monkeypatch.setattr("echo_words.answer_parser.parse_answer_payload", should_not_parse)
    raw = "x" * (MAX_COMPLETE_ANSWER_CHARS + 1)

    assert extract_answer(raw, "bank", languages["en"]) is None


def _reverse(*equivalents: dict, verdict: str = "word", read_as: str = "стул") -> str:
    return json.dumps(
        {"verdict": verdict, "read_as": read_as, "equivalents": list(equivalents)},
        ensure_ascii=False,
    )


def _equivalent(word: str, example: str, form: str) -> dict:
    return {"word": word, "example": example, "form": form}


def test_a_string_value_missing_its_opening_quote_is_still_read(languages):
    raw = (
        '{"verdict": "word", "read_as": "мир", "equivalents": [{"word": "mir", '
        '"example": Potpisali su mirovni sporazum i nastupio je mir.", "form": "mir"}]}'
    )

    answer = parse_reverse(raw, languages["sr"], "Russian")

    assert answer == ReverseAnswer(
        "word",
        "мир",
        (Equivalent("mir", "Potpisali su mirovni sporazum i nastupio je mir."),),
    )


def test_a_string_value_in_typographic_quotes_is_read(languages):
    raw = (
        '{"verdict": "word", "read_as": "мир", "equivalents": [{"word": "mir", '
        '"example": „Posle dugih pregovora konačno je sklopljen mir između dve zemlje.”, '
        '"form": "mir"}, {"word": "svet", '
        '"example": „Ovaj čovek želi da promeni svet na bolje.”, "form": "svet"}]}'
    )

    answer = parse_reverse(raw, languages["sr"], "Russian")

    assert answer == ReverseAnswer(
        "word",
        "мир",
        (
            Equivalent("mir", "Posle dugih pregovora konačno je sklopljen mir između dve zemlje."),
            Equivalent("svet", "Ovaj čovek želi da promeni svet na bolje."),
        ),
    )


@pytest.mark.parametrize(
    ("raw", "example"),
    [
        ('{"example": “Peace came at last.”}', "Peace came at last."),
        ('{"example": „Endlich Frieden.“}', "Endlich Frieden."),
    ],
)
def test_a_string_value_in_english_or_german_typographic_quotes_is_read(raw, example):
    assert json_object(raw) == {"example": example}


def test_a_straight_quoted_value_holding_typographic_quotes_is_read_as_written(languages):
    sentence = "Na zidu je pisalo „mir” velikim slovima."
    raw = _reverse(_equivalent("mir", sentence, "mir"), read_as="мир")

    answer = parse_reverse(raw, languages["sr"], "Russian")

    assert answer == ReverseAnswer("word", "мир", (Equivalent("mir", sentence),))


def test_a_bare_literal_is_not_taken_for_a_missing_quote():
    # Repairing the note must leave the literal before it alone.
    assert parse_attestation('{"used": true, "note": rare but attested"}') == Verdict(True)


def test_a_reverse_answer_carries_its_equivalents_and_the_reading(languages):
    raw = _reverse(
        _equivalent("Stuhl", "Die Stühle stehen im Garten.", "Stühle"),
        _equivalent("Hocker", "Er sitzt auf einem Hocker.", "Hocker"),
        read_as="стул",
    )

    answer = parse_reverse("```json\n" + raw + "\n```", languages["de"], "Russian")

    # The inflected example is kept: the card marks the word by the form it is spelled in.
    assert answer == ReverseAnswer(
        "word",
        "стул",
        (
            Equivalent("Stuhl", "Die Stühle stehen im Garten."),
            Equivalent("Hocker", "Er sitzt auf einem Hocker."),
        ),
    )


def test_an_equivalent_with_any_mark_between_its_words_is_dropped(languages):
    raw = _reverse(
        _equivalent("Hund, der", "Der Hund bellt laut.", "Hund"),
        _equivalent("laufen, lief, gelaufen", "Ich laufe gern.", "laufe"),
        _equivalent("Gleichfalls; Ebenso", "Schönes Wochenende! — Ebenso!", "Ebenso"),
        _equivalent("Hündin", "Die Hündin schläft.", "Hündin"),
        read_as="собака",
    )

    answer = parse_reverse(raw, languages["de"], "Russian")

    assert answer == ReverseAnswer(
        "word",
        "собака",
        (Equivalent("Hündin", "Die Hündin schläft."),),
    )


def test_a_word_that_is_none_carries_no_equivalents(languages):
    raw = _reverse(_equivalent("Stuhl", "Der Stuhl ist neu.", "Stuhl"), verdict="not_a_word")

    assert parse_reverse(raw, languages["de"], "Russian") == ReverseAnswer("not_a_word", "", ())


def test_a_sentence_carries_its_translation_and_no_equivalents(languages):
    raw = json.dumps(
        {
            "verdict": "sentence",
            "read_as": "",
            "equivalents": [],
            "translation": "  Kommen wir  zu spät zum Zug? ",
        }
    )

    assert parse_reverse(raw, languages["de"], "Russian") == ReverseAnswer(
        "sentence", "", (), "Kommen wir zu spät zum Zug?"
    )


@pytest.mark.parametrize("translation", [None, "", "Не опаздываем ли мы на поезд?"])
def test_a_sentence_without_a_usable_translation_is_unusable(languages, translation):
    answer = {"verdict": "sentence", "read_as": "", "equivalents": []}
    if translation is not None:
        answer["translation"] = translation

    assert parse_reverse(json.dumps(answer), languages["de"], "Russian") is None


@pytest.mark.parametrize(
    ("example", "form", "issue"),
    [
        ("Er kauft einen Tisch.", "Stuhl", "form"),
        ("Der Stuhl ist " + "sehr " * 100 + "alt.", "Stuhl", "too_long"),
        ("Он купил новый Stuhl.", "Stuhl", "script"),
        ("", "Stuhl", "missing"),
    ],
)
def test_an_example_the_card_could_not_use_leaves_a_bare_chip(languages, example, form, issue):
    raw = _reverse(
        _equivalent("Stuhl", example, form),
        _equivalent("Hocker", "Er sitzt auf einem Hocker.", "Hocker"),
    )

    answer = parse_reverse(raw, languages["de"], "Russian")

    assert reverse_example_issue(example, form, "Stuhl", languages["de"], "Russian") == issue
    assert answer is not None
    assert answer.equivalents[0] == Equivalent("Stuhl", "")
    assert answer.equivalents[1].example == "Er sitzt auf einem Hocker."


def test_a_serbian_answer_written_in_cyrillic_is_read_as_written(languages):
    serbian = languages["sr"]
    raw = _reverse(_equivalent("књига", "Читам ову књигу.", "књигу"), read_as="книга")

    assert parse_reverse(raw, serbian, "Russian") == ReverseAnswer(
        "word", "книга", (Equivalent("књига", "Читам ову књигу."),)
    )


def test_a_target_language_sentence_is_no_example_where_the_scripts_are_shared(languages):
    """Serbian writes Cyrillic, so only the letters Russian alone writes give it away."""
    serbian = languages["sr"]
    raw = _reverse(_equivalent("књига", "Я читаю эту книгу.", "книгу"), read_as="книга")

    answer = parse_reverse(raw, serbian, "Russian")

    assert reverse_example_issue("Я читаю эту книгу.", "книгу", "књига", serbian) == "letters"
    assert answer == ReverseAnswer("word", "книга", (Equivalent("књига", ""),))


def test_a_number_is_never_found_inside_a_longer_word(languages):
    serbian = languages["sr"]

    assert reverse_example_issue("Ovo mesto je slobodno.", "sto", "sto", serbian) == "form"
    assert reverse_example_issue("Sto ljudi je došlo.", "sto", "sto", serbian) is None


def test_a_missing_or_wrong_form_falls_back_to_the_word_itself(languages):
    german = languages["de"]

    assert reverse_example_issue("Der Stuhl ist neu.", "", "Stuhl", german) is None
    assert reverse_example_issue("Der Stuhl ist neu.", "Stühle", "Stuhl", german) is None


def test_a_separated_expression_is_found_piece_by_piece(languages):
    german = languages["de"]

    assert (
        reverse_example_issue("Ich stehe um sieben auf.", "stehe … auf", "aufstehen", german)
        is None
    )


def test_an_equivalent_the_source_language_refuses_is_dropped(languages):
    raw = _reverse(
        _equivalent("стул", "Der Stuhl ist neu.", "Stuhl"),
        _equivalent("Stuhl", "Der Stuhl ist neu.", "Stuhl"),
        _equivalent("Stuhl.", "Der Stuhl ist alt.", "Stuhl"),
    )

    answer = parse_reverse(raw, languages["de"], "Russian")

    # The Cyrillic word is no German word, and the trailing stop is punctuation off
    # the edge of a repeat.
    assert answer == ReverseAnswer("word", "стул", (Equivalent("Stuhl", "Der Stuhl ist neu."),))


def test_the_equivalents_are_capped(languages):
    words = ["Stuhl", "Hocker", "Sessel", "Sitz", "Bank", "Thron", "Schemel"]
    raw = _reverse(*(_equivalent(word, f"Das ist ein {word}.", word) for word in words))

    answer = parse_reverse(raw, languages["de"], "Russian")

    assert answer is not None
    assert [item.word for item in answer.equivalents] == words[:MAX_EQUIVALENTS]


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "not json",
        '{"verdict": "word", "read_as": "стул", "equivalents": [',
        '["word"]',
        '{"verdict": "maybe", "read_as": "", "equivalents": []}',
        '{"verdict": "word", "read_as": "стул", "equivalents": []}',
        '{"verdict": "word", "read_as": "стул"}',
        '{"verdict": "word", "read_as": "стул", "equivalents": [{"word": "стул"}]}',
        '{"verdict": "word", "read_as": "стул", "equivalents": ["Stuhl"]}',
    ],
)
def test_an_unusable_reverse_answer_is_none(languages, raw):
    assert parse_reverse(raw, languages["de"], "Russian") is None


def test_a_sentence_written_around_another_word_is_no_example_of_it(languages):
    german = languages["de"]
    raw = _reverse(
        _equivalent("Fenster", "Ich öffne das Fenster.", "Fenster"),
        _equivalent("Schiebefenster", "Das Schalterfenster ist zu.", "Schalterfenster"),
    )

    answer = parse_reverse(raw, german, "Russian")

    assert reverse_example_issue(
        "Das Schalterfenster ist zu.", "Schalterfenster", "Schiebefenster", german
    ) == ("unrelated")
    assert answer is not None
    assert answer.equivalents[1] == Equivalent("Schiebefenster", "")


@pytest.mark.parametrize(
    ("code", "example", "form", "word"),
    [
        ("de", "Ich freue mich sehr.", "freue mich", "sich freuen"),
        ("en", "He gave up smoking.", "gave up", "give up"),
        ("sr", "Nadam se da će doći.", "Nadam se", "nadati se"),
        ("sr", "Za stolom je sedeo prijatelj.", "stolom", "sto"),
        ("sr", "Za stolom je sedeo prijatelj.", "stolom", "сто"),
    ],
)
def test_a_form_sharing_a_stem_with_its_word_marks_the_sentence(
    languages, code, example, form, word
):
    assert reverse_example_issue(example, form, word, languages[code]) is None


def test_a_suppletive_form_costs_the_sentence_unless_the_word_itself_is_in_it(languages):
    english = languages["en"]

    assert reverse_example_issue("She went home early.", "went", "go", english) == "unrelated"
    assert reverse_example_issue("Let us go, she went on.", "went", "go", english) is None


@pytest.mark.parametrize(
    ("code", "word", "example", "form", "carded"),
    [
        # A German noun lowered, an English word and a Serbian one in dictionary capitals.
        ("de", "tisch", "Das Buch liegt auf dem Tisch.", "Tisch", "Tisch"),
        ("de", "stuhl", "Die Stühle stehen im Garten.", "Stühle", "Stuhl"),
        ("en", "World", "She travelled around the world.", "world", "world"),
        ("sr", "SVET", "Ceo svet to zna.", "svet", "svet"),
        ("sr", "STO", "Sedeli smo za stolom.", "stolom", "sto"),
        # Opening the sentence hides the case, short of the form as the answer copied it.
        ("en", "Peace", "Peace is essential for happiness.", "peace", "peace"),
        ("sr", "Luk", "Luk sam kupio na pijaci.", "Luk", "Luk"),
        ("sr", "LUK", "Luk sam kupio na pijaci.", "Luk", "luk"),
        ("de", "vielleicht", "Vielleicht klappt es doch.", "Vielleicht", "vielleicht"),
        # Several words are left as written: their pieces need not stand together.
        (
            "de",
            "Hals über Kopf",
            "Er rannte Hals über Kopf davon.",
            "Hals über Kopf",
            "Hals über Kopf",
        ),
    ],
)
def test_a_headword_takes_the_case_its_own_sentence_writes_it_in(
    languages, code, word, example, form, carded
):
    raw = _reverse(_equivalent(word, example, form))

    answer = parse_reverse(raw, languages[code], "Russian")

    assert answer is not None
    assert answer.equivalents[0] == Equivalent(carded, example)


def test_a_bare_chip_in_capitals_is_lowered(languages):
    raw = _reverse(
        _equivalent("Hund", "Der Hund bellt.", "Hund"),
        _equivalent("KÖTER", "", ""),
    )

    answer = parse_reverse(raw, languages["de"], "Russian")

    assert answer is not None
    assert answer.equivalents[1] == Equivalent("köter", "")


@pytest.mark.parametrize(
    ("named", "read_as"),
    [
        ('"submission_language": "de"', "de"),
        ('"submission_language": "DE "', "de"),
        ('"submission_language": "ru"', "target"),
        ('"submission_language": "target"', "target"),
        ('"submission_language": "en"', "source"),
        ('"submission_language": "source"', "source"),
        ('"submission_language": "German"', "source"),
        ('"submission_language": 7', "source"),
        ('"kind": "text"', "source"),
    ],
)
def test_the_language_an_answer_names_is_read_relative_to_its_tab(languages, named, read_as):
    raw = f'<b>article</b>\n===CARD===\n{{{named}, "kind": "text", "combinations": []}}'

    assert parse_submission_language(raw, languages["en"], "Russian") == read_as


@pytest.mark.parametrize("recorded", NAMED_LANGUAGE, ids=lambda item: item["shot_id"])
def test_the_named_language_is_read_from_a_block_only_the_card_s_repairs_can_read(
    languages,
    recorded,
):
    language = languages[recorded["lang"]]
    raw = recorded["answer"]

    card = extract_answer(raw, recorded["submitted"], language)

    assert isinstance(card, ParsedUnit)
    assert card.note.word == "на крају крајева"
    assert parse_submission_language(raw, language, "Russian") == "target"


def test_an_answer_without_a_card_block_leaves_the_input_in_its_tab(languages):
    assert parse_submission_language("<b>article only</b>", languages["de"], "Russian") == "source"
