"""What an answer decides: the chips, the wording the entry is about, and the misspellings."""

import json
from pathlib import Path

import pytest
from fakes import (
    AUFSTEHEN,
    REFUSED,
    SENTENCE,
    TWO_MEANINGS,
    Completion,
    MutableAnki,
    RecordingAnki,
    ScriptedCascade,
    card_with,
    cited_card,
    corrected_card,
    drain,
    example,
    stored_note,
    text_answer,
    typo_card,
    valid_card,
)

from echo_words.anki_store import Added
from echo_words.events import EventHub
from echo_words.jobs import ADDED_STATUS, LOOKUP_ONLY_STATUS, MISSPELLED_STATUS, TEXT_STATUS
from echo_words.languages import Language
from echo_words.pipeline import WordPipeline

pytestmark = pytest.mark.anyio


async def test_an_answer_that_kept_the_misspelling_it_declared_cards_nothing(languages):
    """The answer called the submission misspelled and still headed itself with it.
    Its card would teach the spelling the same answer calls wrong, so there is none —
    and the correction stays on offer beside the entry."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade([Completion([corrected_card("recieve", "receive")])])
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "recieve", False)
        await pipeline.join()

        assert (entry.answer.card_status, entry.answer.action) == (MISSPELLED_STATUS, "misspelled")
        assert anki.calls == []
        assert entry.answer.suggestion == "receive"
        assert entry.answer.analysed_as is None
    finally:
        await pipeline.close()


async def test_a_more_usual_spelling_beside_a_vouched_word_cards_the_learners_own(languages):
    """The answer analysed exactly what was typed and merely names a commoner spelling.
    That is advice, not a correction: the card is the learner's, with the offer beside
    it (spec/functional-description.md)."""
    cascade = ScriptedCascade(
        [
            Completion(
                [
                    card_with("colour", word_relation="same", suggestion="color"),
                ],
            ),
        ],
    )
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "colour", False, intent="unit")
        await pipeline.join()

        assert entry.answer.card_status == ADDED_STATUS
        assert entry.answer.suggestion == "color"
        assert entry.answer.typo_suspected is False
    finally:
        await pipeline.close()


@pytest.mark.parametrize(
    ("lang", "submitted", "headword", "suggestion"),
    [("de", "strase", "Strase", "Straße"), ("sr", "mozda", "мозда", "можда")],
)
async def test_a_kept_misspelling_is_caught_however_its_case_or_script_is_written(
    languages,
    lang,
    submitted,
    headword,
    suggestion,
):
    """The guard folds exactly as the relation itself was decided. Comparing the two
    spellings literally would let a capital letter or the other Serbian script carry a
    misspelling onto a card — and German nouns are always capitalized, while Serbian is
    typed in either script by design."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade([Completion([corrected_card(headword, suggestion)])])
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages[lang], submitted, False)
        await pipeline.join()

        assert entry.answer.card_status == MISSPELLED_STATUS
        assert anki.calls == []
    finally:
        await pipeline.close()


async def test_a_kept_misspelling_is_caught_however_its_marks_differ(languages):
    """`Gute Nact!` typed and `Gute Nact` carded is the misspelling kept: the mark a
    submission was copied with is no part of its spelling, so neither its card nor a
    notice reading "Gute Nact instead of Gute Nact!" is made."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade([Completion([corrected_card("Gute Nact", "Gute Nacht")])])
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Gute Nact!", False)
        await pipeline.join()

        assert entry.answer.card_status == MISSPELLED_STATUS
        assert anki.calls == []
        assert entry.answer.analysed_as is None
        assert entry.answer.suggestion == "Gute Nacht"
    finally:
        await pipeline.close()


async def test_a_lemma_for_an_inflected_form_is_not_called_a_typo(languages):
    """The card carries the dictionary form of what was typed, which is normalization
    and not a correction. Telling the reader their word does not exist would be a lie
    on every inflected submission, and on every Serbian word typed in Latin."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    pipeline = WordPipeline(
        ScriptedCascade(
            [Completion([valid_card("receive", word_relation="morphology")])],
        ),
        target_lang="ru",
        anki=anki,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "received", False)
        await pipeline.join()

        assert entry.answer.card_status == ADDED_STATUS
        assert [note.word for note, _deck, _audio in anki.calls] == ["receive"]
        # Named, because the card is not about the wording that was typed — but not
        # named as a misspelling, which is the lie this test exists to prevent.
        # A lemma given for an inflected form is the answer doing its job, not an event
        # to announce: nothing is said above the analysis about it.
        assert entry.answer.analysed_as is None
        assert entry.answer.typo_suspected is False
    finally:
        await pipeline.close()


async def test_a_corrected_misspelling_names_the_word_the_card_is_for(languages):
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    pipeline = WordPipeline(
        ScriptedCascade([Completion([typo_card("envy")])]),
        target_lang="ru",
        anki=anki,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "envi", False)
        await pipeline.join()

        assert entry.answer.card_status == ADDED_STATUS
        assert entry.answer.analysed_as == "envy"
        assert [note.word for note, _deck, _audio in anki.calls] == ["envy"]
    finally:
        await pipeline.close()


_INNER_COMMA = {
    answer["shot_id"]: answer
    for answer in json.loads(
        (Path(__file__).parent / "data" / "inner_comma_recorded.json").read_text(encoding="utf-8"),
    )["carded_with_their_comma"]
}


_NEIN_DANKE = _INNER_COMMA["inner-de-nein-danke"]


async def test_a_typed_formula_is_carded_and_looked_up_with_the_comma_between_its_words(
    languages,
):
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    asked = []

    async def dictionary(word, _language):
        asked.append(word)
        return True

    cascade = ScriptedCascade([Completion([_NEIN_DANKE["answer"]])])
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki, dictionary=dictionary)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Nein, danke.", False)
        await pipeline.join()

        assert [note.word for note, _deck, _audio in anki.calls] == ["nein, danke"]
        assert asked == ["nein, danke"]
        assert (entry.answer.card_status, entry.answer.suggestion) == (ADDED_STATUS, None)
    finally:
        await pipeline.close()


async def test_a_sense_chip_parts_translations_a_comma_runs_through_with_semicolons(languages):
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    recorded = _INNER_COMMA["whole-chip-en-no-thanks"]
    cascade = ScriptedCascade([Completion([recorded["answer"]])])
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "no, thanks", False, intent="unit")
        await pipeline.join()

        assert [segment["reason"] for segment in entry.answer.segments] == [
            "нет, спасибо; спасибо, не надо",
        ]
    finally:
        await pipeline.close()


async def test_context_sense_identifies_the_carded_chip_for_display(languages):
    kinds = ("Recognition", "Recall", "ContextRecognition", "ContextProduction")
    anki = RecordingAnki(Added(1, None, kinds))
    answer = card_with("bank", meanings=TWO_MEANINGS, context_sense=1)

    entry = await stored_note(
        languages,
        answer,
        anki,
        context="We sat on the bank.",
        intent="unit",
    )

    note = anki.calls[0][0]
    assert note.word == "bank"
    assert note.sense == 1
    assert note.meaning.translations == ["берег"]
    assert entry.answer.segment_kind == "senses"
    assert entry.answer.carded_sense == 1
    assert entry.public()["carded_sense"] == 1
    assert entry.answer.segments == [
        {
            "label": "bank",
            "reason": "банк",
            "context": "The bank opens at nine.",
            "surface": "",
        },
        {
            "label": "bank",
            "reason": "берег",
            "context": "We sat on the bank.",
            "surface": "",
        },
    ]


async def test_a_sense_sentence_within_the_context_bound_is_kept_exactly(languages):
    long_example = "The bank opens at nine " + " ".join(["and closes at five"] * 10)
    meanings = [
        {
            "label": "учреждение",
            "translations": ["банк"],
            "examples": [
                {
                    "text": long_example,
                    "translation": "Банк.",
                    "highlighted": long_example.replace("bank", "<b>bank</b>", 1),
                    "gapped": long_example.replace("bank", "___", 1),
                },
            ],
        },
        TWO_MEANINGS[1],
    ]
    anki = RecordingAnki(Added(1, None))
    answer = card_with("bank", meanings=meanings, context_sense=1)

    entry = await stored_note(languages, answer, anki, intent="unit")

    assert 120 < len(long_example) <= 500
    assert entry.answer.segments[0]["context"] == long_example
    assert entry.answer.segments[1]["context"] == "We sat on the bank."


async def test_a_sense_sentence_beyond_the_context_bound_falls_back_to_bare_lookup(
    languages,
):
    long_example = "The bank " + "stays open " * 50
    answer = card_with(
        "bank",
        meanings=[
            {
                "label": "",
                "translations": ["банк"],
                "examples": [
                    {
                        "text": long_example,
                        "translation": "Банк.",
                        "highlighted": long_example.replace("bank", "<b>bank</b>", 1),
                        "gapped": long_example.replace("bank", "___", 1),
                    },
                ],
            },
        ],
    )

    entry = await stored_note(
        languages,
        answer,
        RecordingAnki(Added(1, None)),
        intent="unit",
    )

    assert len(long_example) > 500
    assert entry.answer.segments[0]["context"] == ""


async def test_a_set_expression_makes_one_note_and_offers_its_component_words(languages):
    anki = RecordingAnki(Added(1, None))
    answer = valid_card(
        "kick the bucket",
        segments=[
            {"label": "kick", "surface": "kick", "why": "глагол"},
            {"label": "the", "surface": "the", "why": "артикль"},
            {"label": "bucket", "surface": "bucket", "why": "существительное"},
        ],
    )
    pipeline = WordPipeline(ScriptedCascade([Completion([answer])]), target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "kick the bucket", False)
        await pipeline.join()
    finally:
        await pipeline.close()

    assert len(anki.calls) == 1
    assert entry.answer.segment_kind == "expression"
    assert [segment["label"] for segment in entry.answer.segments] == ["kick", "the", "bucket"]
    assert {segment["context"] for segment in entry.answer.segments} == {"Use kick the bucket now."}


async def test_a_corrected_lookup_still_says_which_word_it_analysed(languages):
    """A lookup stores nothing, but the reader typed one word and is reading about
    another, and that is said above the analysis either way."""
    cascade = ScriptedCascade([Completion([typo_card("receive")])])
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=MutableAnki([]))
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "recieve", True)
        await pipeline.join()

        assert entry.answer.card_status == LOOKUP_ONLY_STATUS
        assert entry.answer.analysed_as == "receive"
    finally:
        await pipeline.close()


def voiced_by(directory):
    """An audio fetcher that always succeeds, one cached file per text."""
    audio = directory / "pronunciation-1122334455667788990a.mp3"
    audio.write_bytes(b"audio")

    async def fetch_audio(_word, _language):
        return audio

    return fetch_audio


async def test_segments_reach_the_done_event_and_the_history(languages):
    hub = EventHub()
    pipeline = WordPipeline(
        ScriptedCascade([Completion([text_answer(AUFSTEHEN)])]),
        target_lang="ru",
        events=hub,
    )
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["de"], SENTENCE, False)
            await pipeline.join()
            events = drain(subscriber)
        suggested = [
            {"label": "Er", "reason": "", "context": SENTENCE, "surface": ""},
            {
                # Named by the answer, and carrying the words it spans for whoever
                # needs to find it back in the sentence.
                "label": "aufstehen",
                "reason": "Trennbares Verb.",
                "context": SENTENCE,
                "surface": "steht auf",
            },
            {"label": "steht", "reason": "", "context": SENTENCE, "surface": ""},
            {"label": "jeden", "reason": "", "context": SENTENCE, "surface": ""},
            {"label": "Morgen", "reason": "", "context": SENTENCE, "surface": ""},
            {"label": "um", "reason": "", "context": SENTENCE, "surface": ""},
            {"label": "sechs", "reason": "", "context": SENTENCE, "surface": ""},
            {"label": "auf", "reason": "", "context": SENTENCE, "surface": ""},
        ]
        assert entry.answer.segments == suggested
        assert events[-1].data["segments"] == suggested
        assert entry.public()["segments"] == suggested
        assert entry.public()["segment_kind"] == "text"
        assert entry.public()["shape"] == "text"
    finally:
        await pipeline.close()


async def test_a_trap_free_text_offers_every_word_and_still_rates_as_good(
    languages,
    tmp_path,
):
    completion = Completion([text_answer()])
    pipeline = WordPipeline(
        ScriptedCascade([completion]),
        target_lang="ru",
        audio=voiced_by(tmp_path),
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["de"],
            "Heute ist das Wetter schön.",
            False,
        )
        await pipeline.join()

        assert [segment["label"] for segment in entry.answer.segments] == [
            "Heute",
            "ist",
            "das",
            "Wetter",
            "schön",
        ]
        assert entry.answer.card_status == TEXT_STATUS
        assert completion.scores == [1.0]
    finally:
        await pipeline.close()


async def test_an_unusable_internal_label_does_not_erase_a_surface_combination(languages):
    completion = Completion(
        [
            text_answer(
                '{"label":"vratiti се","surface":"се … вратио","why":"Повратна речца."}',
                '{"label":"јавити се","surface":"ми се … јавио","why":"Повратни глагол."}',
            ),
        ],
    )
    pipeline = WordPipeline(ScriptedCascade([completion]), target_lang="ru")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["sr"],
            "Он ми се јуче јавио телефоном.",
            False,
        )
        await pipeline.join()

        assert [segment["label"] for segment in entry.answer.segments] == [
            "Он",
            "јавити се",
            "ми",
            "се",
            "јуче",
            "јавио",
            "телефоном",
        ]
    finally:
        await pipeline.close()


async def test_a_corrected_noun_is_named_as_its_card_prints_it(languages):
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    answer = cited_card("Hund", "der Hund", word_relation="typo", suggestion="Hund")
    pipeline = WordPipeline(ScriptedCascade([Completion([answer])]), target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Hnud", False)
        await pipeline.join()
    finally:
        await pipeline.close()

    assert entry.answer.card_status == ADDED_STATUS
    assert (entry.answer.analysed_as, entry.answer.analysed_as_card) == ("Hund", "der Hund")
    assert [note.card_word for note, _deck, _audio in anki.calls] == ["der Hund"]


@pytest.mark.parametrize("headed", ["die Strase", "Strase"])
async def test_a_misspelled_noun_typed_with_its_article_is_kept_off_the_deck(
    languages,
    headed,
):
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    answer = cited_card(headed, "die Strase", word_relation="typo", suggestion="die Straße")
    cascade = ScriptedCascade([Completion([answer])], attestations=[REFUSED])
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "die Strase", False, intent="unit")
        await pipeline.join()
    finally:
        await pipeline.close()

    assert (entry.answer.card_status, entry.answer.action) == (MISSPELLED_STATUS, "misspelled")
    assert anki.calls == []
    assert entry.answer.suggestion == "die Straße"
    assert (entry.answer.analysed_as, entry.answer.analysed_as_card) == (None, None)
    assert len(cascade.attested) == 1


@pytest.mark.parametrize(
    ("relation", "suggestion"),
    [("typo", "der Hund"), ("morphology", "der Hund"), ("same", "")],
)
async def test_a_noun_typed_with_the_wrong_gender_is_carded_with_the_right_one(
    languages,
    relation,
    suggestion,
):
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    answer = cited_card("Hund", "der Hund", word_relation=relation, suggestion=suggestion)
    pipeline = WordPipeline(ScriptedCascade([Completion([answer])]), target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "die Hund", False, intent="unit")
        await pipeline.join()
    finally:
        await pipeline.close()

    assert entry.answer.card_status == ADDED_STATUS
    assert [(note.word, note.card_word) for note, *_ in anki.calls] == [("Hund", "der Hund")]
    assert (entry.answer.suggestion, entry.answer.analysed_as, entry.answer.typo_suspected) == (
        None,
        None,
        False,
    )


async def test_a_french_noun_typed_with_its_article_is_carded_once_and_announced_nowhere(
    languages,
):
    french = Language(code="fr", name="Français", deck="EchoWords: French", script="latin")
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    answer = card_with(
        "maison",
        word_relation="morphology",
        meanings=[
            {
                "citation": "la maison",
                "label": "",
                "translations": ["дом"],
                "examples": [example("maison")],
            },
        ],
    )
    pipeline = WordPipeline(ScriptedCascade([Completion([answer])]), target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(french, "la maison", False, intent="unit")
        await pipeline.join()
    finally:
        await pipeline.close()

    assert entry.answer.card_status == ADDED_STATUS
    assert [(note.word, note.card_word) for note, *_ in anki.calls] == [("maison", "la maison")]
    assert (entry.answer.analysed_as, entry.answer.typo_suspected) == (None, False)


async def test_a_recorded_noun_typed_with_its_article_is_about_its_bare_headword(languages):
    recorded = json.loads(
        (Path(__file__).parent / "data" / "citation_forms_recorded.json").read_text(
            encoding="utf-8",
        ),
    )
    (hund,) = [a for a in recorded["answers"] if a["shot_id"] == "article-de-der-hund"]
    anki = RecordingAnki(Added(1, None))
    cascade = ScriptedCascade([Completion([hund["answer"]])])
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], hund["submitted"], False)
        await pipeline.join()
    finally:
        await pipeline.close()

    ((note, _deck, _audio),) = anki.calls
    assert (note.word, note.card_word) == ("Hund", "der Hund")
    assert (entry.answer.analysed_as, entry.answer.typo_suspected) == (None, False)
