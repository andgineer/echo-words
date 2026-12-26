import hashlib
import json
import logging
import re
from pathlib import Path

import pytest
from fakes import local_settings, make_note, two_meanings

from echo_words.anki_notes import (
    FIELD_NAMES,
    NOTE_TYPE_NAME,
    TEMPLATE_NAMES,
    MisconfiguredNoteTypeError,
    card_fields,
    render_translations,
)
from echo_words.anki_store import Added, AnkiStore
from echo_words.card import Example, Meaning, Note, ParsedUnit
from echo_words.card_parser import parse_answer_payload
from echo_words.languages import Language

pytestmark = pytest.mark.anyio


async def test_note_type_bootstrap_creates_every_field_and_template(tmp_path):
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    try:
        result = await store.add_note(make_note(), "English::Vocabulary")
        assert isinstance(result, Added)
        model = store.collection.models.by_name(NOTE_TYPE_NAME)
        assert tuple(field["name"] for field in model["flds"]) == FIELD_NAMES
        assert tuple(template["name"] for template in model["tmpls"]) == TEMPLATE_NAMES
        fronts = {template["name"]: template["qfmt"] for template in model["tmpls"]}
        backs = {template["name"]: template["afmt"] for template in model["tmpls"]}
        assert fronts == {
            "Recognition": "{{Word}}{{#Label}} ({{Label}}){{/Label}} {{Audio}}",
            "Recall": "{{Translations}}",
            "ContextRecognition": "{{Highlighted}}",
            "ContextProduction": "{{Translations}}<br>{{Gapped}}",
        }
        assert backs == {
            "Recognition": "{{Translations}}",
            "Recall": "{{Word}} {{Audio}}",
            "ContextRecognition": "{{Translations}}<br>{{Word}} {{Audio}}",
            "ContextProduction": "{{Word}} {{Audio}}",
        }
    finally:
        await store.close()


async def stored_kinds(store, note: Note) -> tuple[tuple[str, ...], int]:
    """The kinds the store reports, and the cards Anki actually made for that note."""
    result = await store.add_note(note, "English::Vocabulary")
    assert isinstance(result, Added)
    return result.kinds, len(store.collection.find_cards(f"nid:{result.note_id}"))


@pytest.mark.parametrize(
    "note",
    [
        make_note("bank"),
        make_note("bank", meanings=two_meanings()),
        make_note("bank", meanings=two_meanings(), sense=1),
    ],
)
async def test_every_accepted_note_makes_exactly_all_four_cards(tmp_path, note):
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    try:
        kinds, cards = await stored_kinds(store, note)
        assert kinds == TEMPLATE_NAMES
        assert cards == 4
    finally:
        await store.close()


async def test_separable_verb_uses_the_model_finished_sentence_forms(tmp_path):
    note = Note(
        "aufstehen",
        [
            Meaning(
                "",
                ["вставать"],
                [
                    Example(
                        "Er steht jeden Morgen um sechs auf.",
                        "Он встаёт каждое утро в шесть.",
                        "Er <b>steht</b> jeden Morgen um sechs <b>auf</b>.",
                        "Er ___ jeden Morgen um sechs ___.",
                    ),
                ],
            ),
        ],
    )
    fields = card_fields(note)

    assert fields["Highlighted"] == "Er <b>steht</b> jeden Morgen um sechs <b>auf</b>."
    assert fields["Gapped"] == "Er ___ jeden Morgen um sechs ___."

    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    try:
        kinds, cards = await stored_kinds(store, note)
        assert kinds == TEMPLATE_NAMES
        assert cards == 4
    finally:
        await store.close()


def test_label_is_filled_only_when_the_answer_has_several_senses():
    assert card_fields(make_note("bank"))["Label"] == ""
    assert card_fields(make_note("bank", meanings=two_meanings()))["Label"] == "money"


def test_a_headword_s_marks_reach_the_card_as_text_and_never_as_markup():
    """The answer keeps whatever marks its chunk carries, and `<<Na und?>>` written raw
    would open a tag on the card that hides the words."""
    assert card_fields(make_note("<<Na und?>>"))["Word"] == "&lt;&lt;Na und?&gt;&gt;"
    assert card_fields(make_note("Happy birthday!"))["Word"] == "Happy birthday!"
    assert card_fields(make_note("don't"))["Word"] == "don't"


def test_the_selected_sense_alone_populates_every_card_field():
    fields = card_fields(make_note("bank", meanings=two_meanings(), sense=1))

    assert fields == {
        "Word": "bank",
        "Audio": "",
        "Label": "river",
        "Translations": "берег",
        "Highlighted": "We sat on the <b>bank</b>.",
        "Gapped": "We sat on the ___.",
    }
    assert "банк" not in "".join(fields.values())


_GERMAN = Language(code="de", name="Deutsch", deck="EchoWords: German", script="latin")


def german_noun(word: str, citation: str, highlighted: str) -> Note:
    parsed = parse_answer_payload(
        json.dumps(
            {
                "kind": "unit",
                "word": word,
                "word_relation": "same",
                "suggestion": "",
                "meanings": [
                    {
                        "citation": citation,
                        "label": "",
                        "translations": ["перевод"],
                        "examples": [{"highlighted": highlighted, "translation": "Перевод."}],
                    },
                ],
                "segments": [],
            },
        ),
        word,
        _GERMAN,
        unit_intent=True,
    )
    assert isinstance(parsed, ParsedUnit)
    return parsed.note


@pytest.mark.parametrize(
    ("note", "word", "sentence", "gapped"),
    [
        (
            german_noun("Hund", "der Hund", "Ich gehe mit dem <b>Hund</b> spazieren."),
            "der Hund",
            "Ich gehe mit dem <b>Hund</b> spazieren.",
            "Ich gehe mit dem ___ spazieren.",
        ),
        (
            german_noun("Katze", "die Katze", "Wir füttern die <b>Katze</b>."),
            "die Katze",
            "Wir füttern die <b>Katze</b>.",
            "Wir füttern die ___.",
        ),
        (
            german_noun("Haus", "das Haus", "Sie wohnen im <b>Haus</b> am See."),
            "das Haus",
            "Sie wohnen im <b>Haus</b> am See.",
            "Sie wohnen im ___ am See.",
        ),
        (
            german_noun("Ferien", "die Ferien", "In den <b>Ferien</b> fahren wir weg."),
            "die Ferien",
            "In den <b>Ferien</b> fahren wir weg.",
            "In den ___ fahren wir weg.",
        ),
        (
            german_noun(
                "schwarzes Brett",
                "das schwarze Brett",
                "Der Zettel hängt am <b>schwarzen Brett</b>.",
            ),
            "das schwarze Brett",
            "Der Zettel hängt am <b>schwarzen Brett</b>.",
            "Der Zettel hängt am ___.",
        ),
        (
            german_noun("Joghurt", "der/das Joghurt", "Ich esse gern <b>Joghurt</b>."),
            "der/das Joghurt",
            "Ich esse gern <b>Joghurt</b>.",
            "Ich esse gern ___.",
        ),
    ],
)
async def test_a_noun_s_citation_is_on_every_side_that_shows_the_word(
    tmp_path,
    note,
    word,
    sentence,
    gapped,
):
    """Rendered by Anki itself: the word sides carry the article, and the sentences keep
    the article, case and ending they were written with."""
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    try:
        result = await store.add_note(note, "EchoWords: German")
        assert isinstance(result, Added)
        cards = {
            TEMPLATE_NAMES[card.ord]: (_shown(card.question()), _shown(card.answer()))
            for card in store.collection.get_note(result.note_id).cards()
        }
    finally:
        await store.close()

    assert cards == {
        "Recognition": (word, "перевод"),
        "Recall": ("перевод", word),
        "ContextRecognition": (sentence, f"перевод<br>{word}"),
        "ContextProduction": (f"перевод<br>{gapped}", word),
    }


def _shown(side: str) -> str:
    return re.sub(r"<style>.*?</style>", "", side, flags=re.DOTALL).strip()


def test_rendered_translations_use_only_the_selected_sense_and_escape_them():
    note = Note(
        "a&b",
        [
            Meaning(
                "<finance>",
                ["x < y", 'say "yes" & go'],
                [
                    Example(
                        "Use a&b <now>.",
                        "A & B <сейчас>.",
                        "Use <b>a&amp;b</b> &lt;now&gt;.",
                        "Use ___ &lt;now&gt;.",
                    ),
                ],
            ),
            *two_meanings(),
        ],
        sense=0,
    )

    assert render_translations(note) == "x &lt; y, say &quot;yes&quot; &amp; go"


def test_translations_a_comma_runs_through_are_parted_by_semicolons(languages):
    recorded = next(
        answer
        for answer in json.loads(
            (Path(__file__).parent / "data" / "inner_comma_recorded.json").read_text(
                encoding="utf-8",
            ),
        )["carded_with_their_comma"]
        if answer["shot_id"] == "inner-en-no-thanks"
    )
    parsed = parse_answer_payload(
        recorded["answer"].split("===CARD===", 1)[1],
        recorded["submitted"],
        languages["en"],
    )

    assert isinstance(parsed, ParsedUnit)
    assert render_translations(parsed.note) == "нет, спасибо; спасибо, не надо"


@pytest.mark.parametrize("wrong_part", ["fields", "templates"])
async def test_a_preexisting_incompatible_note_type_fails_without_adding(
    tmp_path,
    wrong_part,
    caplog,
):
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    try:
        models = store.collection.models
        model = models.new(NOTE_TYPE_NAME)
        fields = FIELD_NAMES if wrong_part == "templates" else ("Word", "Wrong")
        for name in fields:
            models.add_field(model, models.new_field(name))
        templates = TEMPLATE_NAMES if wrong_part == "fields" else ("Recognition", "Wrong")
        second_field = "Wrong" if wrong_part == "fields" else "Translations"
        for index, name in enumerate(templates):
            template = models.new_template(name)
            # Anki refuses two templates with the same front, so each names itself.
            template["qfmt"] = "{{Word}}" if index == 0 else f"{name} {{{{{second_field}}}}}"
            models.add_template(model, template)
        models.add(model)

        with (
            caplog.at_level(logging.WARNING, logger="echo_words.anki_notes"),
            pytest.raises(MisconfiguredNoteTypeError, match="fix or delete it in Anki"),
        ):
            await store.add_note(make_note(), "English::Vocabulary")
        assert store.collection.note_count() == 0
        assert "Wrong" in caplog.text and "expected" in caplog.text
    finally:
        await store.close()


async def test_an_older_collection_gets_this_version_card_wording(tmp_path, caplog):
    settings = local_settings(tmp_path)
    store = AnkiStore(settings)
    await store.open()
    try:
        await store.add_note(make_note(), "English::Vocabulary")
        models = store.collection.models
        model = models.by_name(NOTE_TYPE_NAME)
        model["tmpls"][1]["qfmt"] = "{{Translations}}{{#Label}} ({{Label}}){{/Label}}"
        models.update_dict(model)

        with caplog.at_level(logging.INFO, logger="echo_words.anki_notes"):
            await store.add_note(make_note("receive"), "English::Vocabulary")

        refreshed = models.by_name(NOTE_TYPE_NAME)
        assert refreshed["tmpls"][1]["qfmt"] == "{{Translations}}"
        assert store.collection.note_count() == 2
        assert "card templates" in caplog.text
    finally:
        await store.close()


async def test_media_name_uses_slug_hash_and_the_name_returned_by_anki(tmp_path):
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    try:
        word = "go over"
        digest = hashlib.sha1(word.encode(), usedforsecurity=False).hexdigest()[:8]
        requested = f"echo-words-go-over-{digest}.mp3"
        media_dir = Path(store.collection.media.dir())
        (media_dir / requested).write_bytes(b"old file")
        audio = tmp_path / "audio.mp3"
        audio.write_bytes(b"new audio")

        result = await store.add_note(make_note(word), "English::Vocabulary", audio)

        assert isinstance(result, Added)
        assert result.media_filename != requested
        assert result.media_filename.startswith(f"echo-words-go-over-{digest}")
        stored = store.collection.get_note(result.note_id)
        assert stored["Audio"] == f"[sound:{result.media_filename}]"
        assert (media_dir / result.media_filename).read_bytes() == b"new audio"
        assert (media_dir / requested).read_bytes() == b"old file"
    finally:
        await store.close()


async def test_a_recording_two_notes_share_outlives_the_first_of_them(tmp_path):
    """A recording is named after its word, so the same word carded twice is one file
    in the collection — and the second note keeps it after the first one goes. Nothing
    in memory can answer this: the other note may predate the process."""
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    audio = tmp_path / "audio.mp3"
    audio.write_bytes(b"audio")
    try:
        first = await store.add_note(make_note(), "English::Vocabulary", audio)
        second = await store.add_note(make_note(), "English::Vocabulary", audio)
        assert isinstance(first, Added)
        assert isinstance(second, Added)
        assert first.media_filename == second.media_filename
        media = Path(store.collection.media.dir()) / first.media_filename

        await store.remove_note(first.note_id, first.media_filename)
        assert media.exists()

        await store.remove_note(second.note_id, second.media_filename)
        assert not media.exists()
    finally:
        await store.close()


async def test_equal_slugs_get_distinct_hashes_in_their_media_names(tmp_path):
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    audio = tmp_path / "audio.mp3"
    audio.write_bytes(b"audio")
    try:
        spaced = await store.add_note(make_note("go over"), "English::Vocabulary", audio)
        hyphenated = await store.add_note(make_note("go-over"), "English::Vocabulary", audio)
        assert isinstance(spaced, Added)
        assert isinstance(hyphenated, Added)
        assert spaced.media_filename != hyphenated.media_filename
        assert spaced.media_filename.startswith("echo-words-go-over-")
        assert hyphenated.media_filename.startswith("echo-words-go-over-")
    finally:
        await store.close()
