"""The EchoWords note type: its templates, the fields of a note, and the recordings notes hold."""

import hashlib
import html
import logging
import re
import shutil
from pathlib import Path

from anki.collection import Collection
from anki.models import ModelManager
from anki.notes import Note as AnkiNote

from echo_words.card import Note, joined_translations

NOTE_TYPE_NAME = "EchoWords"
FIELD_NAMES = (
    "Word",
    "Audio",
    "Label",
    "Translations",
    "Highlighted",
    "Gapped",
)
_TEMPLATES: tuple[tuple[str, str, str], ...] = (
    (
        "Recognition",
        "{{Word}}{{#Label}} ({{Label}}){{/Label}} {{Audio}}",
        "{{Translations}}",
    ),
    (
        "Recall",
        "{{Translations}}",
        "{{Word}} {{Audio}}",
    ),
    (
        "ContextRecognition",
        "{{Highlighted}}",
        "{{Translations}}<br>{{Word}} {{Audio}}",
    ),
    (
        "ContextProduction",
        "{{Translations}}<br>{{Gapped}}",
        "{{Word}} {{Audio}}",
    ),
)
TEMPLATE_NAMES = tuple(name for name, _front, _back in _TEMPLATES)
logger = logging.getLogger(__name__)


class AnkiError(RuntimeError):
    """A card could not be safely stored in the configured collection."""


class MisconfiguredNoteTypeError(AnkiError):
    """The existing EchoWords note type is incompatible with this version."""

    def __init__(self) -> None:
        super().__init__(
            "note type EchoWords is misconfigured — fix or delete it in Anki",
        )


def ensure_note_type(collection: Collection) -> dict:
    models = collection.models
    existing = models.by_name(NOTE_TYPE_NAME)
    if existing is not None:
        fields = tuple(field["name"] for field in existing["flds"])
        templates = tuple(template["name"] for template in existing["tmpls"])
        if fields != FIELD_NAMES or templates != TEMPLATE_NAMES:
            logger.warning(
                "note type %s has fields %s and templates %s; expected %s and %s",
                NOTE_TYPE_NAME,
                fields,
                templates,
                FIELD_NAMES,
                TEMPLATE_NAMES,
            )
            raise MisconfiguredNoteTypeError
        _refresh_templates(models, existing)
        return existing

    model = models.new(NOTE_TYPE_NAME)
    for name in FIELD_NAMES:
        models.add_field(model, models.new_field(name))
    for name, front, back in _TEMPLATES:
        template = models.new_template(name)
        template["qfmt"] = front
        template["afmt"] = back
        models.add_template(model, template)
    model["css"] = ".card { font-family: sans-serif; font-size: 20px; text-align: left; }"
    models.add(model)
    created = models.by_name(NOTE_TYPE_NAME)
    if created is None:
        raise RuntimeError("Anki did not create the EchoWords note type")
    return created


def _refresh_templates(models: ModelManager, model: dict) -> None:
    """Carry a change of card wording into a collection which already holds notes.

    A template body is ours rather than the reader's data, so it is rewritten in
    place; the field names are what a mismatch still refuses to touch.
    """
    changed = False
    for template, (_name, front, back) in zip(model["tmpls"], _TEMPLATES, strict=True):
        if template["qfmt"] != front or template["afmt"] != back:
            template["qfmt"] = front
            template["afmt"] = back
            changed = True
    if changed:
        models.update_dict(model)
        logger.info("rewrote the %s card templates to this version's wording", NOTE_TYPE_NAME)


def card_fields(note: Note, media_filename: str | None = None) -> dict[str, str]:
    """Render all six fields required by the note's four unconditional cards."""
    meaning = note.meaning
    example = meaning.examples[0]
    return {
        # The apostrophe of `don't` stays unescaped, as every earlier note stores it.
        "Word": html.escape(note.card_word, quote=False),
        "Audio": f"[sound:{media_filename}]" if media_filename else "",
        "Label": html.escape(meaning.label) if len(note.meanings) > 1 else "",
        "Translations": render_translations(note),
        "Highlighted": example.highlighted,
        "Gapped": example.gapped,
    }


def ordered_fields(fields: dict[str, str]) -> list[str]:
    return [fields[name] for name in FIELD_NAMES]


def created_kinds(model: dict, note: AnkiNote) -> tuple[str, ...]:
    names = [template["name"] for template in model["tmpls"]]
    return tuple(names[card.ord] for card in sorted(note.cards(), key=lambda card: card.ord))


def render_translations(note: Note) -> str:
    """Render the selected sense's target-language translations."""
    return joined_translations([html.escape(value) for value in note.meaning.translations])


def add_media(collection: Collection, word: str, audio_path: Path | None) -> str | None:
    if audio_path is None:
        return None
    slug = re.sub(r"[\W_]+", "-", word.casefold()).strip("-")
    digest = hashlib.sha1(word.encode("utf-8"), usedforsecurity=False).hexdigest()[:8]
    filename = f"echo-words-{slug}-{digest}.mp3"
    staging_dir = Path(collection.path).parent / "echo-words-staging"
    staging_dir.mkdir(exist_ok=True)
    staged = staging_dir / filename
    shutil.copyfile(audio_path, staged)
    try:
        return collection.media.add_file(str(staged))
    finally:
        staged.unlink(missing_ok=True)


def trash_orphaned_media(collection: Collection, media_filename: str) -> None:
    try:
        if media_is_orphaned(collection, media_filename):
            collection.media.trash_files([media_filename])
    except Exception as exc:  # noqa: BLE001 - the note change itself is already durable.
        logger.warning("could not trash orphaned Anki media %r: %s", media_filename, exc)


# `*` and `_` are wildcards in an Anki search, inside quotes as well as outside.
_SEARCH_WILDCARDS = str.maketrans({"*": r"\*", "_": r"\_"})


def media_is_orphaned(collection: Collection, media_filename: str) -> bool:
    """Whether no note is left holding this recording.

    A recording is named after its word, so every note ever made for that word names
    the same file — including notes from before this process started, which no state in
    memory knows about. An unreadable answer keeps the file: an orphan costs disk, a
    wrongly trashed one silences a card.
    """
    name = query_value(media_filename).translate(_SEARCH_WILDCARDS)
    try:
        return not collection.find_notes(f'note:{NOTE_TYPE_NAME} "Audio:*{name}*"')
    except Exception as exc:  # noqa: BLE001 - a search failure must not delete media.
        logger.warning("could not check who still holds Anki media %r: %s", media_filename, exc)
        return False


def query_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')
