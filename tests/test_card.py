import json
from pathlib import Path

import pytest
from fakes import as_not_a_noun

from echo_words.card import (
    CardParseError,
    Example,
    ParsedText,
    ParsedUnit,
    context_sentence_forms,
    joined_translations,
    parse_answer_payload,
    same_wording,
)
from echo_words.languages import Language, unit_context
from echo_words.prompt import extract_answer

# Every distinct answer the pool gave in production to the chip `bis gleich` tapped under
# the text `Bis gleich!`, each of which the card refused while that text was its context.
WHOLE_TEXT_CHIP = json.loads(
    (Path(__file__).parent / "data" / "bis_gleich_recorded.json").read_text(encoding="utf-8"),
)


def example(word="bank"):
    return {
        "text": f"The {word} opens.",
        "translation": "Перевод.",
        "highlighted": f"The <b>{word}</b> opens.",
        "gapped": "The ___ opens.",
    }


def meaning(label="", **changes):
    # A German answer says of each meaning whether its unit is a noun; these fixtures
    # are about other units unless they say otherwise.
    value = {"noun": False, "label": label, "translations": ["банк"], "examples": [example()]}
    value.update(changes)
    return value


def payload(**changes):
    value = {
        "kind": "unit",
        "word": "bank",
        "word_relation": "same",
        "suggestion": "",
        "meanings": [meaning()],
        "segments": [],
    }
    value.update(changes)
    return json.dumps(value)


def test_a_unit_uses_the_validated_returned_dictionary_headword(languages):
    parsed = parse_answer_payload(
        payload(
            word="give up",
            word_relation="morphology",
            meanings=[meaning(examples=[example("gave up")])],
        ),
        "gave up",
        languages["en"],
        unit_intent=True,
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.word == "give up"
    assert parsed.note.meaning.examples[0] == Example(
        "The gave up opens.",
        "Перевод.",
        "The <b>gave up</b> opens.",
        "The ___ opens.",
        marked_by_answer=True,
    )


def test_unit_and_text_branches_cannot_mix(languages):
    with pytest.raises(CardParseError, match="text answer contains unit fields"):
        parse_answer_payload(
            json.dumps({"kind": "text", "combinations": [], "word": "bank"}),
            "The bank opens.",
            languages["en"],
        )
    with pytest.raises(CardParseError, match="unit answer contains text combinations"):
        parse_answer_payload(
            payload(combinations=[{"surface": "bank opens"}]),
            "bank",
            languages["en"],
        )


def test_explicit_unit_intent_refuses_a_text_verdict(languages):
    with pytest.raises(CardParseError, match="unit-intent"):
        parse_answer_payload(
            json.dumps({"kind": "text", "combinations": []}),
            "Rad fahren",
            languages["de"],
            unit_intent=True,
        )


def test_singular_keys_and_singletons_are_normalized(languages):
    parsed = parse_answer_payload(
        payload(
            meanings=[
                {
                    "label": "",
                    "translation": "банк",
                    "examples": example(),
                },
            ],
        ),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.translations == ["банк"]
    assert len(parsed.note.meaning.examples) == 1


def test_bad_meanings_are_dropped_and_context_sense_is_remapped(languages):
    parsed = parse_answer_payload(
        payload(
            meanings=[
                meaning("money"),
                meaning("сломано", translations=[]),
                meaning("river", translations=["берег"]),
            ],
            context_sense=2,
        ),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert [item.label for item in parsed.note.meanings] == ["money", "river"]
    assert parsed.note.sense == 1


def test_an_empty_singleton_label_survives_after_a_malformed_sibling_is_dropped(
    languages,
):
    parsed = parse_answer_payload(
        payload(
            meanings=[
                meaning("broken", translations=[]),
                meaning("", translations=["банк"]),
            ],
            context_sense=1,
        ),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert [item.label for item in parsed.note.meanings] == [""]
    assert parsed.note.sense == 0


def test_a_dropped_or_unusable_context_sense_falls_back_to_the_first(languages):
    parsed = parse_answer_payload(
        payload(
            meanings=[meaning("first"), meaning("bad", examples=[])],
            context_sense=1,
        ),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.sense == 0


def test_a_dropped_context_sense_is_named_rather_than_read_as_a_wrong_sentence(languages):
    """Falling back to the first sense cards one the answer did not choose for this
    sentence, and then fails the context check — which reports the sentence. The log is
    the only record of why a payload was refused, so it must not name the wrong fault."""
    context = "The bank opens at nine."
    contextual = {
        "text": context,
        "translation": "Банк открывается в девять.",
        "highlighted": "The <b>bank</b> opens at nine.",
        "gapped": "The ___ opens at nine.",
    }
    with pytest.raises(CardParseError, match="the sense the answer chose for the context"):
        parse_answer_payload(
            payload(
                meanings=[meaning("first", examples=[contextual]), meaning("bad", examples=[])],
                context_sense=1,
            ),
            "bank",
            languages["en"],
            context=context,
        )


def test_an_answer_with_no_usable_meaning_fails(languages):
    with pytest.raises(CardParseError, match="no usable meaning"):
        parse_answer_payload(
            payload(meanings=[meaning(translations=[]), meaning(examples=[])]),
            "bank",
            languages["en"],
        )


def test_invalid_examples_do_not_spend_the_two_retained_example_slots(languages):
    valid = example()
    parsed = parse_answer_payload(
        payload(
            meanings=[
                meaning(
                    examples=[
                        {"text": "broken"},
                        {"translation": "broken"},
                        valid,
                    ],
                ),
            ],
        ),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.examples == [
        Example(
            valid["text"],
            valid["translation"],
            valid["highlighted"],
            valid["gapped"],
            marked_by_answer=True,
        ),
    ]


def test_no_sense_count_ceiling_rejects_a_bounded_answer(languages):
    meanings = [meaning(f"sense {index}") for index in range(9)]
    parsed = parse_answer_payload(payload(meanings=meanings), "bank", languages["en"])

    assert isinstance(parsed, ParsedUnit)
    assert len(parsed.note.meanings) == 9


def test_markup_leaking_into_the_plain_example_is_unwrapped(languages):
    marked = example()
    marked["text"] = "The <b>bank</b> opens."

    parsed = parse_answer_payload(
        payload(meanings=[meaning(examples=[marked])]),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.examples[0].text == "The bank opens."
    assert parsed.note.meaning.examples[0].gapped == "The ___ opens."


@pytest.mark.parametrize(
    "changes",
    [
        {"highlighted": ""},
        {"highlighted": 4},
    ],
)
def test_an_unmarked_or_unprintable_highlight_sinks_its_example(languages, changes):
    broken = example()
    broken.update(changes)
    with pytest.raises(CardParseError, match="no usable meaning"):
        parse_answer_payload(
            payload(meanings=[meaning(examples=[broken])]),
            "bank",
            languages["en"],
        )


@pytest.mark.parametrize("gapped", ["", 4, "The ___ closes.", "The <b>___</b> opens."])
def test_the_blanked_form_is_derived_and_a_returned_one_is_ignored(languages, gapped):
    supplied = example()
    supplied["gapped"] = gapped

    parsed = parse_answer_payload(
        payload(meanings=[meaning(examples=[supplied])]),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.examples[0].gapped == "The ___ opens."


def test_the_plain_sentence_comes_from_the_highlight_not_from_a_returned_field(languages):
    varied = example()
    varied["highlighted"] = "Yesterday, the <b>bank</b> opened!"
    varied["text"] = "Something else entirely."

    parsed = parse_answer_payload(
        payload(meanings=[meaning(examples=[varied])]),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.examples[0].text == "Yesterday, the bank opened!"
    assert parsed.note.meaning.examples[0].gapped == "Yesterday, the ___ opened!"


def test_a_context_answer_that_translates_nothing_still_cards(languages):
    """The translation is asked for and is not a condition of the card: no card field
    carries an example's translation, so rejecting the answer over a missing one would
    be the same kind of rejection this contract was changed to remove."""
    parsed = parse_answer_payload(
        payload(context_sense=0),
        "bank",
        languages["en"],
        unit_intent=True,
        context="We sat on the bank.",
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.examples[0].text == "We sat on the bank."
    assert parsed.note.meaning.examples[0].gapped == "We sat on the ___."


def test_the_context_example_is_built_from_our_sentence_whatever_the_answer_wrote(
    languages,
):
    """Nothing is compared, because nothing is copied. The answer writes ordinary
    examples; the reader's own sentence is put in front of them by the backend."""
    context = "We sat on the bank."
    parsed = parse_answer_payload(
        payload(
            context_sense=0,
            context_translation="Мы сидели на берегу.",
        ),
        "bank",
        languages["en"],
        unit_intent=True,
        context=context,
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.examples[0] == Example(
        context,
        "Мы сидели на берегу.",
        "We sat on the <b>bank</b>.",
        "We sat on the ___.",
    )
    # The answer's own example is kept behind it rather than replaced.
    assert parsed.note.meaning.examples[1].text == "The bank opens."


def test_a_lemma_is_carded_from_the_words_the_answer_says_stand_in_the_sentence(languages):
    """The one case the backend cannot do alone. A card rebuilt from an existing note is
    asked for under that note's headword — `aufstehen` — while the sentence carries it
    as `steht … auf`. No rule of ours finds those two pieces from the lemma, so the
    answer names them and the backend marks its own sentence with them."""
    context = "Er steht jeden Morgen um sechs auf."
    parsed = parse_answer_payload(
        payload(
            word="aufstehen",
            word_relation="same",
            meanings=[meaning(translations=["вставать"], examples=[example("aufstehen")])],
            context_sense=0,
            context_translation="Он встаёт каждое утро в шесть.",
            context_surface="steht auf",
        ),
        "aufstehen",
        languages["de"],
        unit_intent=True,
        context=context,
    )

    assert isinstance(parsed, ParsedUnit)
    first = parsed.note.meaning.examples[0]
    assert first.highlighted == "Er <b>steht</b> jeden Morgen um sechs <b>auf</b>."
    assert first.gapped == "Er ___ jeden Morgen um sechs ___."


def test_a_lemma_with_no_words_named_has_no_contextual_card_to_build(languages):
    """Without them there is nothing to mark: the lemma is not in the sentence, and
    guessing which words it became is exactly what cannot be done here."""
    with pytest.raises(CardParseError, match="does not occur in the supplied context"):
        parse_answer_payload(
            payload(
                word="aufstehen",
                word_relation="same",
                meanings=[meaning(translations=["вставать"], examples=[example("aufstehen")])],
                context_sense=0,
                context_translation="Он встаёт каждое утро в шесть.",
            ),
            "aufstehen",
            languages["de"],
            unit_intent=True,
            context="Er steht jeden Morgen um sechs auf.",
        )


def test_a_unit_that_is_not_in_the_context_it_came_from_cannot_be_carded(languages):
    with pytest.raises(CardParseError, match="does not occur in the supplied context"):
        parse_answer_payload(
            payload(context_sense=0, context_translation="Перевод."),
            "bank",
            languages["en"],
            unit_intent=True,
            context="There is no such word here.",
        )


def test_the_recorded_answers_are_the_thirteen_the_pool_sent_decoded_exactly():
    payloads = [answer["payload"] for answer in WHOLE_TEXT_CHIP["answers"]]

    assert len(set(payloads)) == len(payloads) == 13
    assert not any("\ufffd" in payload for payload in payloads)


@pytest.mark.parametrize(
    "answer",
    WHOLE_TEXT_CHIP["answers"],
    ids=[str(index) for index in range(len(WHOLE_TEXT_CHIP["answers"]))],
)
def test_every_recorded_answer_to_a_chip_that_is_its_whole_text_cards_as_a_bare_lookup(
    languages,
    answer,
):
    submitted = WHOLE_TEXT_CHIP["submitted"]

    parsed = parse_answer_payload(
        as_not_a_noun(answer["payload"]),
        submitted,
        languages[WHOLE_TEXT_CHIP["lang"]],
        unit_intent=True,
        context=unit_context(
            WHOLE_TEXT_CHIP["context"],
            submitted,
            languages[WHOLE_TEXT_CHIP["lang"]],
        ),
        target="Russian",
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.word == "bis gleich"
    first = parsed.note.meaning.examples[0]
    # The card's sentence is the answer's own, with words of its own around the unit.
    assert first.text != WHOLE_TEXT_CHIP["context"]
    assert "<b>" in first.highlighted
    assert "___" in first.gapped
    assert parsed.note.meaning.translations


def test_context_forms_are_built_from_the_exact_selected_surface(languages):
    context = "We sat on the bank."
    contextual = example()
    contextual.update(highlighted="<b>We sat</b> on the <b>bank</b>.")

    parsed = parse_answer_payload(
        payload(
            meanings=[meaning(examples=[contextual])],
            context_sense=0,
            context_translation="Перевод.",
        ),
        "bank",
        languages["en"],
        unit_intent=True,
        context=context,
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.examples[0] == Example(
        context,
        "Перевод.",
        "We sat on the <b>bank</b>.",
        "We sat on the ___.",
    )


def test_separated_context_surface_is_marked_in_source_order(languages):
    context = "Er steht jeden Morgen um sechs auf."
    contextual = {
        "text": context,
        "translation": "Он встаёт каждое утро в шесть.",
        "highlighted": f"<b>{context}</b>",
        "gapped": "___",
    }

    parsed = parse_answer_payload(
        payload(
            word="aufstehen",
            word_relation="morphology",
            meanings=[meaning(examples=[contextual])],
            context_sense=0,
            context_translation="Он встаёт каждое утро в шесть.",
        ),
        "steht auf",
        languages["de"],
        unit_intent=True,
        context=context,
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.examples[0].highlighted == (
        "Er <b>steht</b> jeden Morgen um sechs <b>auf</b>."
    )
    assert parsed.note.meaning.examples[0].gapped == "Er ___ jeden Morgen um sechs ___."


def test_invalid_returned_headword_fails_instead_of_using_the_submission(languages):
    with pytest.raises(CardParseError, match="dictionary headword"):
        parse_answer_payload(payload(word="bank; banks"), "banked", languages["en"])


# Formulas whose answer kept punctuation at the headword's edges, refused a card while
# any punctuation in a headword was.
HEADWORD_PUNCTUATION = json.loads(
    (Path(__file__).parent / "data" / "headword_punctuation_recorded.json").read_text(
        encoding="utf-8",
    ),
)
_CARDED_WITH_THEIR_MARKS = {
    "formula-de-gute-nacht": (
        "Gute Nacht!",
        ["Спокойной ночи!"],
        "Die Mutter sagte ___ und ging.",
    ),
    "formula-en-happy-birthday": (
        "Happy birthday!",
        ["С днем рождения!"],
        "___ I hope you have a wonderful day.",
    ),
    "formula-en-thank-you": (
        "Thank you very much.",
        ["Большое спасибо", "Премного благодарен"],
        "___ for your kind help.",
    ),
}


@pytest.mark.parametrize(
    "recorded",
    HEADWORD_PUNCTUATION["answers"],
    ids=[answer["shot_id"] for answer in HEADWORD_PUNCTUATION["answers"]],
)
def test_a_headword_keeps_the_punctuation_its_answer_gave_it(languages, recorded):
    """Which mark belongs to a chunk is the answer's judgement, so the card carries the
    headword as written and judges it by its words."""
    parsed = parse_answer_payload(
        _recorded_payload(recorded),
        recorded["submitted"],
        languages[recorded["lang"]],
    )

    word, translations, gapped = _CARDED_WITH_THEIR_MARKS[recorded["shot_id"]]
    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.word == word
    assert parsed.note.meaning.translations == translations
    assert parsed.note.meaning.examples[0].gapped == gapped
    assert parsed.word_relation == "same"


INNER_COMMA = json.loads(
    (Path(__file__).parent / "data" / "inner_comma_recorded.json").read_text(encoding="utf-8"),
)
_CARDED_WITH_THEIR_COMMA = {
    "inner-de-nein-danke": ("nein, danke", "— Möchten Sie Kaffee? — ___."),
    "inner-de-auf-die-plaetze": ("Auf die Plätze, fertig, los!", "___ rief der Schiedsrichter."),
    "inner-en-no-thanks": ("no, thanks", "— Would you like some more coffee? — ___."),
    "inner-en-oh-well": ("oh, well", "___, we will just have to try again tomorrow."),
    "inner-en-well-well-well": (
        "Well, well, well",
        "___, look who decided to show up on time today.",
    ),
    # Its first example is the formula alone, which leaves the card no word beside it.
    "inner-sr-ne-hvala": ("ne, hvala", "— Želite li još kave? — ___"),
    "whole-chip-de-danke-gleichfalls": ("danke, gleichfalls", "Schönen Feierabend! — ___."),
    "whole-chip-en-no-thanks": ("no, thanks", "___, I've had enough."),
    "whole-chip-sr-ne-hvala": ("ne, hvala", "Želite li još malo kafe? — ___, već sam popio."),
}


def _recorded_payload(recorded: dict) -> str:
    payload = recorded["answer"].split("===CARD===", 1)[1]
    return as_not_a_noun(payload) if recorded["lang"] == "de" else payload


def _recorded_card(recorded: dict, languages: dict[str, Language], **request):
    return parse_answer_payload(
        _recorded_payload(recorded),
        request.get("submitted", recorded["submitted"]),
        languages[recorded["lang"]],
        unit_intent=recorded["unit_intent"],
        context=request.get("context", recorded["context"]),
    )


@pytest.mark.parametrize(
    "recorded",
    INNER_COMMA["carded_with_their_comma"],
    ids=[answer["shot_id"] for answer in INNER_COMMA["carded_with_their_comma"]],
)
def test_a_formula_s_own_comma_between_its_words_is_carded(languages, recorded):
    parsed = _recorded_card(recorded, languages)

    word, gapped = _CARDED_WITH_THEIR_COMMA[recorded["shot_id"]]
    assert isinstance(parsed, ParsedUnit)
    assert (parsed.note.word, parsed.word_relation) == (word, "same")
    assert parsed.note.meaning.examples[0].gapped == gapped


def test_a_chip_in_a_sentence_cards_a_formula_its_answer_marks_with_the_comma(languages):
    """The reader's sentence leads the card, and a comma alone is no different spelling."""
    recorded = next(
        answer
        for answer in INNER_COMMA["carded_with_their_comma"]
        if answer["shot_id"] == "whole-chip-de-danke-gleichfalls"
    )

    parsed = _recorded_card(
        recorded,
        languages,
        submitted="danke gleichfalls",
        context="Sie lächelte: Danke, gleichfalls! Dann ging sie.",
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.note.word, parsed.word_relation) == ("danke, gleichfalls", "same")
    assert [example.highlighted for example in parsed.note.meaning.examples] == [
        "Sie lächelte: <b>Danke</b>, <b>gleichfalls</b>! Dann ging sie.",
        "Schönen Feierabend! — <b>Danke, gleichfalls</b>.",
    ]


def test_the_reader_s_sentence_is_no_evidence_of_a_comma_the_answer_never_marked(languages):
    with pytest.raises(CardParseError, match="comma between words no example marks"):
        parse_answer_payload(
            payload(
                word="danke, gleichfalls",
                meanings=[
                    meaning(examples=[_marked("Guten Appetit! — <b>Danke</b>, gleichfalls.")])
                ],
                context_sense=0,
                context_translation="Она улыбнулась: спасибо, взаимно!",
            ),
            "danke gleichfalls",
            languages["de"],
            unit_intent=True,
            context="Sie lächelte: Danke, gleichfalls! Dann ging sie.",
        )


def _marked(highlighted: str) -> dict[str, str]:
    return {"highlighted": highlighted, "translation": "Перевод."}


@pytest.mark.parametrize(
    ("word", "marked", "submitted", "code"),
    [
        ("Hund, der", "Der <b>Hund</b> schläft.", "Hund", "de"),
        # A relative clause writes the notation's letters, and still marks only the noun.
        ("Hund, der", "Das ist der <b>Hund</b>, der immer bellt.", "Hund", "de"),
        ("laufen, lief, gelaufen", "Ich <b>laufe</b> jeden Morgen.", "Hund", "de"),
        ("run, ran, run", "I <b>run</b> every day.", "run, ran, run", "en"),
        # Marks the backend redid from the notation the reader pasted are not the answer's.
        ("Hund, der", "Das ist der <b>Hund</b>, der immer bellt.", "Hund, der", "de"),
        ("Haus, das", "Das ist das <b>Haus</b>, das ich kaufe.", "Haus, das", "de"),
        ("Frau, die", "Ich kenne die <b>Frau</b>, die dort wohnt.", "Frau, die", "de"),
        (
            "go, went, gone",
            "We go, went, gone — he <b>listed</b> the forms.",
            "go, went, gone",
            "en",
        ),
        # Words between two marks are not marked.
        (
            "Hund, der",
            "Der <b>Hund</b>, der bellt, beißt den <b>Hund</b> des Nachbarn.",
            "Hund",
            "de",
        ),
    ],
)
def test_dictionary_notation_a_comma_runs_through_is_no_headword(
    languages,
    word,
    marked,
    submitted,
    code,
):
    with pytest.raises(CardParseError, match="comma between words no example marks"):
        parse_answer_payload(
            payload(word=word, meanings=[meaning(examples=[_marked(marked)])]),
            submitted,
            languages[code],
        )


def test_notation_the_sentence_cannot_be_marked_for_is_no_card(languages):
    with pytest.raises(CardParseError, match="no usable meaning"):
        parse_answer_payload(
            payload(
                word="Hund, der", meanings=[meaning(examples=[_marked("Der <b>Hund</b> bellt.")])]
            ),
            "Hund, der",
            languages["de"],
        )


@pytest.mark.parametrize(
    "word",
    [
        "bank; banks",
        "give up / give in",
        "der Hund, -e",
        "Gute.Nacht",
        "Gute,Nacht",
        "Gute ,Nacht",
        "bis gleich!!bis bald",
    ],
)
def test_any_other_mark_inside_a_headword_is_still_refused(languages, word):
    """Even where an example marks exactly that wording: a semicolon or slash joins
    alternatives, and a mark glued to a letter is notation or a slip."""
    marked = _marked(f"Er sagte <b>{word}</b> und ging.")
    with pytest.raises(CardParseError, match="dictionary headword"):
        parse_answer_payload(
            payload(word=word, meanings=[meaning(examples=[marked])]),
            "Gute Nacht",
            languages["de"],
        )


def test_a_correction_written_as_notation_is_not_offered(languages):
    parsed = parse_answer_payload(
        payload(
            word="Hund",
            word_relation="typo",
            suggestion="Hund, der",
            meanings=[meaning(examples=[_marked("Der <b>Hund</b> bellt.")])],
        ),
        "Hnud",
        languages["de"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.note.word, parsed.word_relation, parsed.suggestion) == ("Hund", "typo", None)


def test_a_typo_claim_about_a_missing_comma_is_no_typo(languages):
    parsed = parse_answer_payload(
        payload(
            word="no, thanks",
            word_relation="typo",
            suggestion="no, thanks",
            meanings=[meaning(examples=[_marked("<b>No, thanks</b>, I'm full.")])],
        ),
        "No thanks",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.word_relation, parsed.suggestion) == ("same", None)


@pytest.mark.parametrize("word", ["!", "?!", "„“"])
def test_a_headword_of_punctuation_alone_is_refused(languages, word):
    with pytest.raises(CardParseError, match="dictionary headword"):
        parse_answer_payload(payload(word=word), "Na und?", languages["de"])


def test_a_typo_claim_about_punctuation_alone_is_no_typo(languages):
    """`Gute Nacht.` and `Gute Nacht!` are one spelling: a mark is no letter, so an
    answer calling the difference a misspelling has declared nothing."""
    parsed = parse_answer_payload(
        payload(
            word="Gute Nacht",
            word_relation="typo",
            suggestion="Gute Nacht!",
            meanings=[meaning(examples=[example("Gute Nacht")])],
        ),
        "Gute Nacht.",
        languages["de"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.word_relation, parsed.suggestion) == ("same", None)


def test_a_typo_claim_left_in_the_headword_is_no_typo_where_only_marks_differ(languages):
    parsed = parse_answer_payload(
        payload(
            word="Gute Nacht",
            word_relation="typo",
            meanings=[meaning(examples=[example("Gute Nacht")])],
        ),
        "Gute Nacht!",
        languages["de"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.word_relation, parsed.suggestion) == ("same", None)


def test_a_correction_may_keep_the_mark_of_its_chunk(languages):
    parsed = parse_answer_payload(
        payload(
            word="Gute Nact",
            word_relation="typo",
            suggestion="Gute Nacht!",
            meanings=[meaning(examples=[example("Gute Nact")])],
        ),
        "Gute Nact!",
        languages["de"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.word_relation, parsed.suggestion) == ("typo", "Gute Nacht!")


def test_a_correction_repeating_the_headword_but_for_its_mark_is_not_offered(languages):
    parsed = parse_answer_payload(
        payload(
            word="Gute Nacht!",
            word_relation="typo",
            suggestion="Gute Nacht",
            meanings=[meaning(examples=[example("Gute Nacht")])],
        ),
        "Gute Nact!",
        languages["de"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.word == "Gute Nacht!"
    assert (parsed.word_relation, parsed.suggestion) == ("typo", None)


def test_a_correct_spelling_suggestion_retains_the_submitted_word(languages):
    parsed = parse_answer_payload(
        payload(word="recieve", word_relation="typo", suggestion="receive"),
        "  recieve  ",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.word == "recieve"
    assert parsed.word_relation == "typo"
    assert parsed.suggestion == "receive"


def test_a_corrected_headword_is_kept_so_the_note_is_one_word_throughout(languages):
    """The meanings, examples and gap under this headword describe the corrected
    word, so the note carries that word too — and the reader is told it did."""
    parsed = parse_answer_payload(
        payload(word="receive", word_relation="typo", suggestion=""),
        "recieve",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.word == "receive"
    assert parsed.word_relation == "typo"
    # Naming "receive" as the suggestion would offer the reader the word already carded.
    assert parsed.suggestion is None


@pytest.mark.parametrize(
    ("word", "suggestion", "expected_suggestion"),
    [
        ("receive", "receive", None),
        ("receiving", "receive", "receive"),
        ("receive", "", None),
    ],
)
def test_the_analysed_headword_is_the_one_carded(
    languages,
    word,
    suggestion,
    expected_suggestion,
):
    """However the answer names the correction, the note is built from the word the
    answer described — never from a spelling nothing under the heading is about."""
    parsed = parse_answer_payload(
        payload(word=word, word_relation="typo", suggestion=suggestion),
        "recieve",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.word == word
    assert parsed.word_relation == "typo"
    assert parsed.suggestion == expected_suggestion


def test_a_same_relation_contradicted_by_the_word_is_not_read_as_a_correction(languages):
    """The answer analysed another spelling while calling it the same word, and that
    contradiction says nothing about the learner's spelling. Reading it as a correction
    would call a dictionary form for an inflected submission a typo — which is what the
    submissions of a learner mostly are — so the card is made and no accusation with it.
    """
    parsed = parse_answer_payload(
        payload(word="можда", word_relation="same", suggestion=""),
        "мозда",
        languages["sr"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.word == "можда"
    assert parsed.word_relation == "morphology"
    assert parsed.suggestion is None


def test_a_headword_differing_from_the_submission_only_in_case_stays_the_same_word(
    languages,
):
    parsed = parse_answer_payload(
        payload(word="он", word_relation="same", suggestion=""),
        "Он",
        languages["sr"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.word == "он"
    assert parsed.word_relation == "same"
    assert parsed.suggestion is None


def test_a_headword_transliterated_into_the_other_serbian_script_is_not_a_typo(languages):
    parsed = parse_answer_payload(
        payload(word="можда", word_relation="same", suggestion=""),
        "možda",
        languages["sr"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.word_relation == "same"
    assert parsed.suggestion is None


def test_a_decomposed_accent_is_part_of_the_wording_not_an_edge_mark(languages):
    decomposed = "cafe\N{COMBINING ACUTE ACCENT}"
    composed = "caf\N{LATIN SMALL LETTER E WITH ACUTE}"

    assert same_wording(decomposed, composed, languages["en"])
    assert same_wording(f"{decomposed}!", composed, languages["en"])
    assert not same_wording(decomposed, "cafe", languages["en"])


def test_translations_are_parted_by_semicolons_only_where_one_holds_a_comma():
    assert joined_translations(["банк", "берег"]) == "банк, берег"
    assert joined_translations(["нет, спасибо", "спасибо, не надо"]) == (
        "нет, спасибо; спасибо, не надо"
    )
    assert joined_translations(["взаимно", "спасибо, и вам того же"]) == (
        "взаимно; спасибо, и вам того же"
    )


def test_a_comma_between_two_words_is_no_part_of_a_spelling(languages):
    assert same_wording("No thanks", "no, thanks.", languages["en"])
    assert same_wording("Hvala, takođe", "хвала такође", languages["sr"])
    assert not same_wording("No thanks", "Not hanks", languages["en"])
    assert not same_wording("Gute Nacht", "Gute.Nacht", languages["de"])


def test_morphology_can_change_the_headword_without_a_spelling_suggestion(languages):
    parsed = parse_answer_payload(
        payload(word="receive", word_relation="morphology", suggestion=""),
        "received",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.word == "receive"
    assert parsed.word_relation == "morphology"
    assert parsed.suggestion is None


def test_a_correction_that_repeats_the_headword_offers_nothing(languages):
    """The correction is the headword here, so offering it would hand the reader back
    the word already being carded."""
    parsed = parse_answer_payload(
        payload(word="receive", word_relation="typo", suggestion="receive"),
        "recieve",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.word_relation == "typo"
    assert parsed.suggestion is None


def test_a_field_the_contract_no_longer_carries_is_ignored(languages):
    """The near-spelling offer is gone from the prompt; an answer that still fills it
    must not thereby put a second word in front of the reader."""
    parsed = parse_answer_payload(
        payload(word="causal", word_relation="same", suggestion="", also_common="casual"),
        "causal",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.word == "causal"
    assert parsed.suggestion is None


@pytest.mark.parametrize("word_relation", [None, "", "correction", 4])
def test_an_unusable_relation_label_falls_back_to_the_spellings(languages, word_relation):
    parsed = parse_answer_payload(
        payload(word_relation=word_relation),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.word_relation == "same"
    assert parsed.suggestion is None


@pytest.mark.parametrize(
    ("word_relation", "word", "suggestion", "expected"),
    [
        ("same", "banks", "", ("morphology", "banks", None)),
        # An answer that analysed the submitted spelling and names another one is not
        # calling it a misspelling: the suggestion stands as advice beside the card.
        ("same", "bank", "banks", ("same", "bank", "banks")),
        ("morphology", "bank", "banks", ("same", "bank", "banks")),
        ("typo", "bank", "", ("same", "bank", None)),
        ("typo", "banks", "bank", ("typo", "banks", None)),
        ("morphology", "banks", "", ("morphology", "banks", None)),
    ],
)
def test_inconsistent_word_and_suggestion_combinations_are_reconciled(
    languages,
    word_relation,
    word,
    suggestion,
    expected,
):
    parsed = parse_answer_payload(
        payload(word_relation=word_relation, word=word, suggestion=suggestion),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.word_relation, parsed.note.word, parsed.suggestion) == expected


def test_a_partly_marked_submitted_unit_is_marked_again_from_our_own_tokens(languages):
    """The model marked `Rad zu` of a separable `Rad fahren`, which would card a blank
    the answer is not about. The sentence and the wording asked about are both ours, so
    the marking is redone from them rather than costing the reader the example."""
    incomplete = {
        "text": "Es macht Spaß, Rad zu fahren.",
        "translation": "Ездить на велосипеде весело.",
        "highlighted": "Es macht Spaß, <b>Rad zu</b> fahren.",
        "gapped": "Es macht Spaß, ___ fahren.",
    }

    parsed = parse_answer_payload(
        payload(
            word="Rad fahren",
            meanings=[meaning(examples=[incomplete])],
        ),
        "Rad fahren",
        languages["de"],
    )

    assert isinstance(parsed, ParsedUnit)
    example_ = parsed.note.meaning.examples[0]
    assert example_.highlighted == "Es macht Spaß, <b>Rad</b> zu <b>fahren</b>."
    assert example_.gapped == "Es macht Spaß, ___ zu ___."


def test_generated_example_token_check_does_not_assume_matching_morphology(languages):
    inflected = {
        "text": "Ich fahre jeden Tag Rad.",
        "translation": "Я каждый день езжу на велосипеде.",
        "highlighted": "Ich <b>fahre</b> jeden Tag <b>Rad</b>.",
        "gapped": "Ich ___ jeden Tag ___.",
    }

    parsed = parse_answer_payload(
        payload(word="Rad fahren", meanings=[meaning(examples=[inflected])]),
        "Rad fahren",
        languages["de"],
    )

    assert isinstance(parsed, ParsedUnit)


def test_adjacent_bold_target_spans_are_normalized_for_one_blank(languages):
    split = example("give up")
    split["highlighted"] = "The <b>give</b> <b>up</b> opens."
    split["gapped"] = "The ___ opens."

    parsed = parse_answer_payload(
        payload(word="give up", meanings=[meaning(examples=[split])]),
        "give up",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.examples[0].highlighted == "The <b>give up</b> opens."


def test_a_sentence_marked_word_by_word_is_marked_again_around_the_unit(languages):
    split = example()
    split["highlighted"] = "<b>The</b> <b>bank</b> <b>opens</b>."
    split["gapped"] = "___."

    parsed = parse_answer_payload(
        payload(meanings=[meaning(examples=[split])]),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.examples[0].highlighted == "The <b>bank</b> opens."


def test_a_bracket_doubling_the_unit_mark_is_dropped_from_the_card():
    bulgarian = Language(
        code="bg",
        name="Български",
        deck="Bulgarian::Vocabulary",
        script="cyrillic",
    )
    sentence = example()
    sentence.update(highlighted="<<b>разказвам</b>> ти интересна история.")

    parsed = parse_answer_payload(
        payload(word="разказвам", meanings=[meaning(examples=[sentence])]),
        "разказвам",
        bulgarian,
        unit_intent=True,
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.examples[0] == Example(
        "разказвам ти интересна история.",
        "Перевод.",
        "<b>разказвам</b> ти интересна история.",
        "___ ти интересна история.",
        marked_by_answer=True,
    )


def test_a_bracket_the_answer_wrote_beside_a_markdown_bold_is_kept_on_the_card(languages):
    # Kept, it is a `<` of the sentence, and that leaves the example unusable.
    arrow = example()
    arrow.update(highlighted="The 2 <**bank** opens.")

    with pytest.raises(CardParseError, match="no usable meaning"):
        parse_answer_payload(
            payload(meanings=[meaning(examples=[arrow])]),
            "bank",
            languages["en"],
        )


def test_markdown_bold_in_an_example_is_the_unit_mark(languages):
    sentence = example()
    sentence.update(highlighted="The **bank** opens.")

    parsed = parse_answer_payload(
        payload(meanings=[meaning(examples=[sentence])]),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.examples[0] == Example(
        "The bank opens.",
        "Перевод.",
        "The <b>bank</b> opens.",
        "The ___ opens.",
        marked_by_answer=True,
    )


def test_markup_other_than_the_unit_mark_makes_the_example_unusable(languages):
    varied = example()
    varied["highlighted"] = "<script>x</script>The <b>bank</b> opens."

    with pytest.raises(CardParseError, match="no usable meaning"):
        parse_answer_payload(
            payload(meanings=[meaning(examples=[varied])]),
            "bank",
            languages["en"],
        )


@pytest.mark.parametrize(
    "highlighted",
    [
        "<b>The bank opens.</b>",
        "<b>The</b> <b>bank</b> <b>opens</b>.",
        "The bank opens.",
    ],
)
def test_a_highlight_covering_the_whole_sentence_is_marked_again(languages, highlighted):
    """A card front gapped to `___` teaches nothing, and it is the commonest way a
    sound answer failed: the content is faultless and only the marking is not. Our own
    tokens are what the blank is cut from, so the model's marking is simply replaced."""
    broken = example()
    broken.update(highlighted=highlighted)

    parsed = parse_answer_payload(
        payload(meanings=[meaning(examples=[broken])]),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    example_ = parsed.note.meaning.examples[0]
    assert example_.highlighted == "The <b>bank</b> opens."
    assert example_.gapped == "The ___ opens."


def test_text_answer_is_structurally_distinct(languages):
    parsed = parse_answer_payload(
        json.dumps({"kind": "text", "combinations": []}),
        "The bank opens.",
        languages["en"],
    )
    assert isinstance(parsed, ParsedText)
    assert [segment.label for segment in parsed.segments] == ["The", "bank", "opens"]


def test_a_bare_string_value_is_requoted(languages):
    broken = payload().replace('"word_relation": "same"', '"word_relation": same')

    parsed = parse_answer_payload(broken, "bank", languages["en"])

    assert isinstance(parsed, ParsedUnit)
    assert parsed.word_relation == "same"


def test_a_full_stop_between_two_items_is_read_as_a_comma(languages):
    broken = payload().replace('], "segments"', ']. "segments"')

    parsed = parse_answer_payload(broken, "bank", languages["en"])

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.word == "bank"


def test_a_backslash_escaping_nothing_is_dropped(languages):
    value = json.loads(payload(meanings=[meaning(translations=["прекратить"])]))
    broken = json.dumps(value, ensure_ascii=False).replace(
        '"прекратить"',
        r'"\прекратить"',
    )

    parsed = parse_answer_payload(broken, "bank", languages["en"])

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.translations == ["прекратить"]


def test_a_payload_no_repair_can_decode_still_fails(languages):
    with pytest.raises(CardParseError, match="not valid JSON"):
        parse_answer_payload('{"kind": "unit", "word"', "bank", languages["en"])


def test_a_repair_which_does_not_apply_cannot_corrupt_the_one_which_does(languages):
    value = json.loads(payload(meanings=[meaning(translations=["прекратить"])]))
    value["meanings"][0]["examples"][0]["translation"] = "значит: остановить"
    broken = json.dumps(value, ensure_ascii=False).replace(
        '"прекратить"',
        r'"\прекратить"',
    )

    parsed = parse_answer_payload(broken, "bank", languages["en"])

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.translations == ["прекратить"]
    assert parsed.note.meaning.examples[0].translation == "значит: остановить"


def test_senses_that_all_lack_a_label_are_kept_rather_than_dropped(languages):
    parsed = parse_answer_payload(
        payload(meanings=[meaning(), meaning(translations=["берег"])]),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert [item.translations for item in parsed.note.meanings] == [["банк"], ["берег"]]


def test_an_unlabelled_sense_is_kept_beside_a_labelled_one_and_still_cards(languages):
    # Measured cost of dropping it: Serbian `клупа` returned "скамейка" unlabelled and
    # "тиски" under `техника`, and the note went out teaching the vise.
    parsed = parse_answer_payload(
        payload(meanings=[meaning(), meaning("river", translations=["берег"])]),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert [item.label for item in parsed.note.meanings] == ["", "river"]
    assert parsed.note.meaning.translations == ["банк"]


def test_a_target_language_label_is_dropped_from_the_bare_front(languages):
    parsed = parse_answer_payload(
        payload(
            meanings=[
                meaning("финансовое учреждение"),
                meaning("river", translations=["берег"]),
            ],
        ),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert [item.label for item in parsed.note.meanings] == ["", "river"]


def test_a_label_repeating_its_own_translation_is_dropped(languages):
    parsed = parse_answer_payload(
        payload(
            meanings=[
                meaning("bank building", translations=["банк", "bank"]),
                meaning("river", translations=["берег"]),
            ],
        ),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert [item.label for item in parsed.note.meanings] == ["", "river"]


def test_a_sense_without_a_label_key_is_still_carded(languages):
    bare = meaning()
    del bare["label"]

    parsed = parse_answer_payload(
        payload(meanings=[bare, meaning("river", translations=["берег"])]),
        "bank",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert [item.label for item in parsed.note.meanings] == ["", "river"]
    assert parsed.note.meaning.translations == ["банк"]


def test_an_example_that_wanders_from_the_context_costs_the_answer_nothing(languages):
    """The answer is no longer asked to reproduce the sentence, so an example that is
    near it, or nothing like it, is just another example. The card's context sentence
    is the reader's own either way, and there is no comparison left to fail."""
    context = "We sat on the bank."
    for wandered in (
        "We sat on the <b>bank</b>",
        "We sat on the <b>bank</b> today.",
        "We sat near the <b>bank</b>.",
    ):
        contextual = example()
        contextual.update(highlighted=wandered)

        parsed = parse_answer_payload(
            payload(
                meanings=[meaning(examples=[contextual])],
                context_sense=0,
                context_translation="Мы сидели на берегу.",
            ),
            "bank",
            languages["en"],
            unit_intent=True,
            context=context,
        )

        assert isinstance(parsed, ParsedUnit)
        assert parsed.note.meaning.examples[0] == Example(
            context,
            "Мы сидели на берегу.",
            "We sat on the <b>bank</b>.",
            "We sat on the ___.",
        )


def test_a_target_language_sentence_is_not_a_card_front(languages):
    """The card front must be a sentence in the language being learned. A Russian
    sentence with the English word wedged into it teaches nothing, and the guard that
    only asked for letters counted its Cyrillic as sentence context."""
    russian = example()
    russian.update(highlighted="Мы должны <b>receive</b> письмо до конца недели.")

    with pytest.raises(CardParseError, match="no usable meaning"):
        parse_answer_payload(
            payload(word="receive", meanings=[meaning(examples=[russian])]),
            "recieve",
            languages["en"],
            unit_intent=True,
        )


def test_a_serbian_sentence_survives_the_russian_letters_it_does_not_share(languages):
    serbian = example()
    serbian.update(
        text="Деца се играју напољу цео дан.",
        highlighted="Деца <b>се играју</b> напољу цео дан.",
    )

    parsed = parse_answer_payload(
        payload(word="играти се", meanings=[meaning(examples=[serbian])]),
        "се играју",
        languages["sr"],
        unit_intent=True,
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.examples[0].text == "Деца се играју напољу цео дан."


def test_a_russian_sentence_is_rejected_even_where_the_source_shares_its_script(languages):
    russian = example()
    russian.update(highlighted="Он <b>вратио</b> домой поздно вечером.")

    with pytest.raises(CardParseError, match="no usable meaning"):
        parse_answer_payload(
            payload(word="вратити се", meanings=[meaning(examples=[russian])]),
            "вратио",
            languages["sr"],
            unit_intent=True,
        )


def test_a_bulgarian_sentence_is_a_card_front_of_its_own():
    """A source language written in Cyrillic is not the target language: only the
    letters Russian has and it does not can tell the two apart, and a sentence using
    none of them is the language being learned."""
    bulgarian = Language(
        code="bg",
        name="Български",
        deck="Bulgarian::Vocabulary",
        script="cyrillic",
    )
    sentence = example()
    sentence.update(
        text="Той чете книга.",
        highlighted="Той <b>чете</b> книга.",
    )

    parsed = parse_answer_payload(
        payload(word="чета", meanings=[meaning(examples=[sentence])]),
        "чете",
        bulgarian,
        unit_intent=True,
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.meaning.examples[0].text == "Той чете книга."


def test_a_russian_sentence_is_rejected_for_a_cyrillic_source_language():
    ukrainian = Language(
        code="uk",
        name="Українська",
        deck="Ukrainian::Vocabulary",
        script="cyrillic",
    )
    russian = example()
    russian.update(highlighted="Она <b>читає</b> книгу каждый вечер.")

    with pytest.raises(CardParseError, match="no usable meaning"):
        parse_answer_payload(
            payload(word="читати", meanings=[meaning(examples=[russian])]),
            "читає",
            ukrainian,
            unit_intent=True,
        )


def test_the_card_front_is_tested_against_the_configured_target_language():
    """With an English target, an English sentence is what may not be wedged into a
    Russian card front — and the letters that catch it are Latin ones."""
    russian = Language(code="ru", name="Русский", deck="Russian::Vocabulary", script="cyrillic")
    english = example()
    english.update(highlighted="He <b>читает</b> a book every evening.")

    with pytest.raises(CardParseError, match="no usable meaning"):
        parse_answer_payload(
            payload(word="читать", meanings=[meaning(examples=[english])]),
            "читает",
            russian,
            unit_intent=True,
            target="English",
        )


def test_a_sentence_is_marked_at_the_form_it_spells_the_word_in():
    german = Language(code="de", name="Deutsch", deck="d", script="latin")

    assert context_sentence_forms("Die Stühle sind neu.", "Stühle", german) == (
        "Die <b>Stühle</b> sind neu.",
        "Die ___ sind neu.",
    )
    assert context_sentence_forms("Ich stehe früh auf.", "stehe … auf", german) == (
        "Ich <b>stehe</b> früh <b>auf</b>.",
        "Ich ___ früh ___.",
    )


def test_a_sentence_is_not_marked_inside_a_longer_word_or_in_the_target_language():
    serbian = Language(code="sr", name="Српски", deck="d", script="latin+cyrillic")
    german = Language(code="de", name="Deutsch", deck="d", script="latin")

    assert context_sentence_forms("Ово место је слободно.", "сто", serbian) is None
    assert context_sentence_forms("Он liest книгу.", "liest", german) is None
    assert context_sentence_forms("Stühle", "Stühle", german) is None


def noun(*articles, form="", **changes):
    return meaning(noun=True, articles=list(articles), noun_form=form, **changes)


def german(word, *meanings, submitted=None, context="", **fields):
    return parse_answer_payload(
        payload(word=word, meanings=list(meanings) or [noun("der")], **fields),
        word if submitted is None else submitted,
        _GERMAN,
        unit_intent=True,
        context=context,
    )


_GERMAN = Language(code="de", name="Deutsch", deck="EchoWords: German", script="latin")


@pytest.mark.parametrize(
    ("word", "article"),
    [("Hund", "der"), ("Katze", "die"), ("Haus", "das")],
)
def test_a_german_noun_is_carded_with_its_article_and_stays_its_lemma(word, article):
    parsed = german(
        word,
        noun(article, examples=[_marked(f"Das ist mein <b>{word}</b>.")]),
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.word == word
    assert parsed.note.card_word == f"{article} {word}"
    assert parsed.word_relation == "same"


def test_a_plural_headword_is_carded_with_plural_die():
    parsed = german("Ferien", noun("die", examples=[_marked("Die <b>Ferien</b> beginnen.")]))

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.card_word == "die Ferien"


@pytest.mark.parametrize(
    ("word", "article", "form", "carded"),
    [
        ("schwarzes Brett", "das", "schwarze Brett", "das schwarze Brett"),
        ("Gelbe Seiten", "die", "Gelben Seiten", "die Gelben Seiten"),
        ("Bekannter", "der", "Bekannte", "der Bekannte"),
        ("erste Hilfe", "die", "", "die erste Hilfe"),
    ],
)
def test_an_adjective_agrees_with_the_article_and_the_lemma_keeps_its_own_ending(
    word,
    article,
    form,
    carded,
):
    parsed = german(word, noun(article, form=form, examples=[_marked(f"Hier ist <b>{word}</b>.")]))

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.word == word
    assert parsed.note.card_word == carded


def test_a_noun_typed_with_its_article_is_no_misspelling_and_never_doubles_it():
    parsed = german(
        "Hund",
        noun("der", form="der Hund", examples=[_marked("Der <b>Hund</b> bellt.")]),
        submitted="der Hund",
        word_relation="typo",
        suggestion="Hund",
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.word_relation, parsed.suggestion) == ("same", None)
    assert parsed.note.card_word == "der Hund"


@pytest.mark.parametrize("submitted", ["der Hund", "Hund"])
def test_a_headword_that_already_carries_its_article_is_carded_with_it_once(submitted):
    parsed = german(
        "der Hund",
        noun("der", examples=[_marked("Der <b>Hund</b> bellt.")]),
        submitted=submitted,
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.note.word, parsed.word_relation) == ("Hund", "same")
    assert parsed.note.card_word == "der Hund"


@pytest.mark.parametrize(
    ("submitted", "word_relation", "suggestion", "relation"),
    [
        ("See", "same", "der See", "same"),
        ("Hunt", "typo", "der Hund", "typo"),
        ("Hunt", "typo", "Hund", "typo"),
    ],
)
def test_a_suggestion_repeating_the_article_headed_headword_is_dropped(
    submitted,
    word_relation,
    suggestion,
    relation,
):
    word = "der See" if submitted == "See" else "der Hund"
    bare = word.split()[1]
    parsed = german(
        word,
        noun("der", examples=[_marked(f"Der <b>{bare}</b> ist hier.")]),
        submitted=submitted,
        word_relation=word_relation,
        suggestion=suggestion,
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.note.word, parsed.note.card_word) == (bare, word)
    assert (parsed.word_relation, parsed.suggestion) == (relation, None)


def test_a_different_noun_suggested_for_an_article_headed_headword_is_kept():
    parsed = german(
        "der See",
        noun("der", examples=[_marked("Der <b>See</b> ist tief.")]),
        submitted="See",
        word_relation="same",
        suggestion="der Teich",
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.word_relation, parsed.suggestion) == ("same", "der Teich")


def test_a_headword_opening_with_an_article_that_is_no_noun_keeps_it():
    parsed = german(
        "die Wahrheit sagen",
        meaning(examples=[_marked("Du musst <b>die Wahrheit sagen</b>.")]),
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.note.word, parsed.note.card_word) == ("die Wahrheit sagen",) * 2
    assert parsed.word_relation == "same"


def test_a_misspelled_noun_typed_with_its_article_is_still_a_misspelling():
    parsed = german(
        "Hund",
        noun("der", examples=[_marked("Der <b>Hund</b> bellt.")]),
        submitted="der Hnud",
        word_relation="typo",
        suggestion="Hund",
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.word_relation == "typo"


@pytest.mark.parametrize(
    ("word", "relation", "suggestion"),
    [
        ("der Hund", "typo", "der Hund"),
        ("der Hund", "morphology", "der Hund"),
        ("Hund", "same", ""),
    ],
)
def test_a_noun_typed_with_the_wrong_gender_is_the_same_word_carded_with_the_right_one(
    word,
    relation,
    suggestion,
):
    parsed = german(
        word,
        noun("der", examples=[_marked("Das ist mein <b>Hund</b>.")]),
        submitted="die Hund",
        word_relation=relation,
        suggestion=suggestion,
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.note.word, parsed.note.card_word, parsed.typed) == ("Hund", "der Hund", "Hund")
    assert (parsed.word_relation, parsed.suggestion) == ("same", None)


@pytest.mark.parametrize("word", ["die Strase", "Strase"])
def test_a_misspelling_typed_with_its_article_is_compared_bare_and_offered_with_it(word):
    parsed = german(
        word,
        noun("die", examples=[_marked("Die <b>Strase</b> ist lang.")]),
        submitted="die Strase",
        word_relation="typo",
        suggestion="die Straße",
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.note.word, parsed.typed) == ("Strase", "Strase")
    assert (parsed.word_relation, parsed.suggestion) == ("typo", "die Straße")


def test_a_unit_that_is_no_noun_is_compared_with_its_article_as_typed():
    parsed = german(
        "das heißt",
        meaning(examples=[_marked("Morgen, <b>das heißt</b> am Montag.")]),
        submitted="das heisst",
        word_relation="typo",
        suggestion="das heißt",
    )

    assert isinstance(parsed, ParsedUnit)
    assert (parsed.note.word, parsed.typed) == ("das heißt", "das heisst")


_LAKE = noun(
    "der",
    label="schwimmen",
    translations=["озеро"],
    examples=[_marked("Wir schwimmen im <b>See</b>.")],
)
_SEA = noun(
    "die",
    label="Schiff",
    translations=["море"],
    examples=[_marked("Das Schiff fährt auf die <b>See</b> hinaus.")],
)


def test_a_spelling_whose_genders_mean_different_things_is_carded_by_the_selected_sense():
    bare = german("See", _LAKE, _SEA)
    in_context = german(
        "See",
        _LAKE,
        _SEA,
        context="Der Sturm überraschte die Fischer auf hoher See.",
        context_sense=1,
        context_translation="Шторм застал рыбаков в открытом море.",
    )

    assert isinstance(bare, ParsedUnit)
    assert isinstance(in_context, ParsedUnit)
    assert bare.note.card_word == "der See"
    assert in_context.note.card_word == "die See"
    assert in_context.note.word == "See"
    assert in_context.note.meaning.examples[0].highlighted == (
        "Der Sturm überraschte die Fischer auf hoher <b>See</b>."
    )


@pytest.mark.parametrize("articles", [["der", "das"], "der/das", ["der", "das", "der"]])
def test_a_meaning_used_with_either_gender_is_carded_with_both(articles):
    parsed = german(
        "Joghurt",
        meaning(noun=True, articles=articles, examples=[_marked("Ich esse <b>Joghurt</b>.")]),
    )

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.card_word == "der/das Joghurt"


@pytest.mark.parametrize(
    ("word", "marked"),
    [
        ("laufen", "Wir <b>laufen</b> jeden Morgen."),
        ("das", "Ich weiß, <b>das</b> ist gut."),
        ("das heißt", "Morgen, <b>das heißt</b> am Freitag."),
        ("der", "Ist es <b>der</b> da?"),
    ],
)
def test_a_unit_that_is_no_noun_is_carded_as_it_is_headed(word, marked):
    parsed = german(word, meaning(examples=[_marked(marked)]))

    assert isinstance(parsed, ParsedUnit)
    assert parsed.note.card_word == word


@pytest.mark.parametrize(
    "grammar",
    [
        {},
        {"noun": "yes", "articles": ["der"]},
        {"noun": True, "articles": []},
        {"noun": True},
        {"noun": True, "articles": ["ein"]},
        {"noun": True, "articles": "der Hund"},
        {"noun": True, "articles": [1]},
        {"noun": False, "articles": ["der"]},
        {"noun": True, "articles": ["der"], "noun_form": "Hunde"},
        {"noun": True, "articles": ["der"], "noun_form": "die Hund"},
        {"noun": True, "articles": ["der"], "noun_form": "Katze"},
        {"noun": True, "articles": ["der"], "noun_form": "der"},
    ],
)
def test_a_carded_german_meaning_without_sound_noun_grammar_makes_no_card(grammar):
    raw = {"label": "", "translations": ["собака"], "examples": [_marked("Der <b>Hund</b> bellt.")]}

    with pytest.raises(CardParseError, match="carded meaning"):
        parse_answer_payload(
            json.dumps(
                {
                    "kind": "unit",
                    "word": "Hund",
                    "word_relation": "same",
                    "suggestion": "",
                    "meanings": [{**raw, **grammar}],
                    "segments": [],
                },
            ),
            "Hund",
            _GERMAN,
        )


def test_a_headword_that_is_nothing_but_an_article_is_no_noun():
    with pytest.raises(CardParseError, match="carded meaning"):
        german("das", noun("das", examples=[_marked("Ich nehme <b>das</b>.")]))


def test_unsound_grammar_on_a_sense_the_note_does_not_card_costs_nothing():
    parsed = german("See", _LAKE, {**_SEA, "noun": "maybe"})

    assert isinstance(parsed, ParsedUnit)
    assert len(parsed.note.meanings) == 2
    assert parsed.note.card_word == "der See"


def test_the_noun_claim_is_asked_of_german_alone(languages):
    parsed = parse_answer_payload(
        payload(
            word="dog",
            meanings=[{"noun": True, "articles": ["der"], **meaning(examples=[example("dog")])}],
        ),
        "dog",
        languages["en"],
    )
    unclaimed = parse_answer_payload(
        payload(word="dog", meanings=[{"translations": ["собака"], "examples": [example("dog")]}]),
        "dog",
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert isinstance(unclaimed, ParsedUnit)
    assert parsed.note.card_word == unclaimed.note.card_word == "dog"


def test_the_card_sentences_keep_their_own_articles_and_endings():
    parsed = german(
        "Hund",
        noun("der", examples=[_marked("Ich gehe mit dem <b>Hund</b> spazieren.")]),
    )

    assert isinstance(parsed, ParsedUnit)
    example_ = parsed.note.meaning.examples[0]
    assert example_.highlighted == "Ich gehe mit dem <b>Hund</b> spazieren."
    assert example_.gapped == "Ich gehe mit dem ___ spazieren."


# Free-pool answers to the German noun prompt, each with the word its card printed.
NOUN_ARTICLES = json.loads(
    (Path(__file__).parent / "data" / "noun_articles_recorded.json").read_text(encoding="utf-8"),
)


def _carded(recorded: dict, languages: dict[str, Language]) -> ParsedUnit | None:
    parsed = extract_answer(
        recorded["answer"],
        recorded["submitted"],
        languages[recorded["lang"]],
        unit_intent=recorded["unit_intent"],
        context=recorded["context"],
        target="Russian",
    )
    assert parsed is None or isinstance(parsed, ParsedUnit)
    return parsed


@pytest.mark.parametrize(
    "recorded",
    NOUN_ARTICLES["answers"],
    ids=[answer["shot_id"] for answer in NOUN_ARTICLES["answers"]],
)
def test_a_recorded_answer_is_carded_with_the_word_and_article_it_claims(languages, recorded):
    parsed = _carded(recorded, languages)

    if recorded["carded"] is None:
        assert parsed is None
        return
    assert parsed is not None
    assert parsed.note.card_word == recorded["carded"]
    if recorded["context"]:
        assert parsed.note.meaning.examples[0].text == recorded["context"]


def test_the_recorded_answers_card_what_a_reader_should_see_where_the_answer_says_it(languages):
    parsed = {answer["shot_id"]: _carded(answer, languages) for answer in NOUN_ARTICLES["answers"]}
    carded = {
        shot_id: unit.note.card_word if unit is not None else None
        for shot_id, unit in parsed.items()
    }

    assert carded["article-de-hund"] == "der Hund"
    assert carded["article-de-katze"] == "die Katze"
    assert carded["article-de-haus"] == "das Haus"
    assert carded["article-de-ferien"] == "die Ferien"
    assert carded["article-de-der-hund"] == "der Hund"
    assert (carded["article-de-see-lake"], carded["article-de-see-sea"]) == ("der See", "die See")
    assert carded["article-de-laufen"] == "laufen"
    assert carded["article-de-das"] == "das"
    assert carded["article-de-das-heisst"] == "das heißt"
    assert (carded["article-en-house"], carded["article-sr-kuca"]) == ("house", "kuća")
    assert (carded["bare-de-bank"], carded["typo-de-strase"]) == ("die Bank", "die Straße")
    assert (carded["article-de-kindern"], carded["article-de-buechern"]) == ("das Kind", "das Buch")
    assert carded["article-de-maenner"] == "der Mann"
    assert carded["article-de-schwarzes-brett"] == "das schwarze Brett"
    # Pins these recorded answers' current outcome, a known defect: the answer left the
    # adjective's ending unagreed, and the card prints it so.
    assert carded["article-de-offenes-geheimnis"] == "das offenes Geheimnis"
    assert carded["article-de-kalter-krieg"] == "der Kalter Krieg"
    # A noun typed with its article is no other form of it, and the lemma stays unarticled.
    der_hund = parsed["article-de-der-hund"]
    assert der_hund is not None
    assert (der_hund.note.word, der_hund.word_relation) == ("Hund", "same")


def test_a_recorded_answer_headed_with_its_own_article_keeps_a_bare_lemma(languages):
    (recorded,) = [
        a for a in NOUN_ARTICLES["answers"] if a["shot_id"] == "article-de-see-lake-headed"
    ]

    parsed = _carded(recorded, languages)

    assert parsed is not None
    assert (parsed.note.word, parsed.word_relation, parsed.suggestion) == ("See", "same", None)
    assert parsed.note.card_word == "der See"
