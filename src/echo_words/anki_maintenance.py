"""The two offline commands that change notes already stored, and their previews."""

import html
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from anki.collection import Collection
from anki.notes import Note as AnkiNote
from anki.notes import NoteId
from anki.sync_pb2 import SyncCollectionResponse

from echo_words.anki_notes import NOTE_TYPE_NAME, AnkiError
from echo_words.anki_store import collection_path
from echo_words.anki_sync import (
    PylibSyncBackend,
    SyncBackend,
    check_sync_credentials,
    sync_retrying_login,
)
from echo_words.card_parser import usable_sense_label
from echo_words.config import Settings
from echo_words.languages import Language, load_languages

_NOTE_TYPE_ABSENT = f"note type {NOTE_TYPE_NAME} is absent; the next add creates it"


class CollectionAbsentError(AnkiError):
    """There is no collection where the settings point."""

    def __init__(self, path: Path) -> None:
        super().__init__(f"no collection at {path} — nothing to rebuild")


class MergeFailedError(AnkiError):
    """AnkiWeb could not be merged in, so the rebuild deleted nothing."""

    def __init__(self, reason: object) -> None:
        super().__init__(
            f"could not sync with AnkiWeb before deleting: {reason} — nothing was changed",
        )


class UploadFailedError(AnkiError):
    """The rebuild changed the collection but could not carry that change to AnkiWeb."""

    def __init__(self, reason: object) -> None:
        super().__init__(
            f"the note type was deleted here but the AnkiWeb upload failed: {reason} — "
            "run the rebuild again to retry the upload",
        )


@contextmanager
def _read_only_copy(path: Path) -> Iterator[Collection]:
    """A throwaway copy to read: closing a collection saves it, so the pass that
    reports what would change must not be the one that changes it."""
    with tempfile.TemporaryDirectory() as workspace:
        copy = Path(workspace) / path.name
        shutil.copy2(path, copy)
        # An unclean stop leaves notes in a write-ahead log the main file does not hold.
        for sidecar in path.parent.glob(f"{path.name}-*"):
            shutil.copy2(sidecar, copy.parent / sidecar.name)
        collection = Collection(str(copy))
        try:
            yield collection
        finally:
            collection.close()


def _would_delete(path: Path, settings: Settings) -> str:
    with _read_only_copy(path) as collection:
        absent = collection.models.by_name(NOTE_TYPE_NAME) is None
        summary = "" if absent else _note_type_summary(collection, path)
    # A confirmed run always syncs, so a pass that deletes nothing still changes what
    # AnkiWeb holds, and the operator has to be able to confirm knowing that.
    if absent:
        if not settings.anki_sync:
            return _NOTE_TYPE_ABSENT
        return f"{_NOTE_TYPE_ABSENT}; a confirmed run still settles the sync with AnkiWeb"
    plan = "would delete" if not settings.anki_sync else "would merge AnkiWeb in, delete"
    tail = "" if not settings.anki_sync else " and upload the result to AnkiWeb"
    return f"{plan} {summary}{tail}; nothing was changed — pass --yes to delete"


def _note_type_summary(collection: Collection, path: Path) -> str:
    notes = len(collection.find_notes(f"note:{NOTE_TYPE_NAME}"))
    cards = len(collection.find_cards(f"note:{NOTE_TYPE_NAME}"))
    return f"note type {NOTE_TYPE_NAME} in {path} with {notes} notes and {cards} cards"


def rebuild_note_type(
    settings: Settings,
    *,
    confirmed: bool,
    sync_backend: SyncBackend | None = None,
) -> str:
    """Merge AnkiWeb in, delete the EchoWords note type with its notes, upload the result.

    Deleting a note type deletes its notes, which makes this the only operation in
    the codebase that destroys anything. It is reachable from the console command
    alone: no startup path, and nothing the running app can call.
    """
    path = collection_path(settings)
    if not path.exists():
        raise CollectionAbsentError(path)
    if settings.anki_sync:
        check_sync_credentials(settings)
    if not confirmed:
        return _would_delete(path, settings)
    collection = Collection(str(path))
    try:
        if not settings.anki_sync:
            deleted = _delete_note_type(collection, path)
            return f"{deleted}; sync is off, so AnkiWeb keeps the note type it has"
        backend = sync_backend or PylibSyncBackend()
        # Everything AnkiWeb knows has to be in this copy before the upload replaces
        # AnkiWeb with it, and nothing may be deleted until that has succeeded.
        _merge(collection, settings, backend)
        deleted = _delete_note_type(collection, path)
        return f"{deleted}; {_upload(collection, settings, backend)}"
    finally:
        collection.close()


@dataclass(frozen=True)
class StaleLabel:
    """A stored cue the current rule would not print, and the note carrying it."""

    note_id: NoteId
    word: str
    label: str


@dataclass(frozen=True)
class _Sweep:
    stale: list[StaleLabel]
    read: int
    unclaimed: int


def clear_sense_labels(
    settings: Settings,
    *,
    confirmed: bool,
    sync_backend: SyncBackend | None = None,
) -> str:
    """Empty every stored sense label the current rule would not print on a bare front.

    A note keeps the field content it was made with, so a cue written under an older
    rule stays on that note's own card until something clears it. This is the one-off
    that does: it changes nothing else about a note, and no startup path reaches it.
    """
    path = collection_path(settings)
    if not path.exists():
        raise CollectionAbsentError(path)
    if settings.anki_sync:
        check_sync_credentials(settings)
    by_deck = {
        language.deck: language for language in load_languages(settings.languages_config).values()
    }
    target = settings.target_lang
    if not confirmed:
        with _read_only_copy(path) as collection:
            return _would_clear(_stale_labels(collection, by_deck, target))
    collection = Collection(str(path))
    try:
        sweep = _stale_labels(collection, by_deck, target)
        for item in sweep.stale:
            note = collection.get_note(item.note_id)
            note["Label"] = ""
            collection.update_note(note)
        delivered = _deliver(collection, settings, sync_backend)
    finally:
        collection.close()
    return f"{_cleared(sweep)}; {delivered}"


def _deliver(collection: Collection, settings: Settings, backend: SyncBackend | None) -> str:
    """Put the change where the reader's own Anki will find it.

    Nothing else would: the service syncs off its own adds, so an edit made while it
    is stopped sits in the server's collection until the reader happens to add a
    word. A field edit is no schema change, so an ordinary merging sync carries it,
    and a run whose sync failed is repeated to deliver it — which is why this syncs
    whether or not the pass changed anything.
    """
    if not settings.anki_sync:
        return "sync is off, so AnkiWeb still holds what this changed"
    try:
        _auth, output = sync_retrying_login(collection, settings, backend or PylibSyncBackend())
    except Exception as exc:
        raise AnkiError(
            f"the collection was changed, but AnkiWeb was not reached: {exc}. "
            "Run this again to deliver them.",
        ) from exc
    if output.required in (
        SyncCollectionResponse.FULL_SYNC,
        SyncCollectionResponse.FULL_DOWNLOAD,
        SyncCollectionResponse.FULL_UPLOAD,
    ):
        # Choosing a one-way direction is how a device's unsynced reviews are lost,
        # and emptying a field never needs one.
        return (
            "but AnkiWeb asks for a one-way full sync, which this does not choose: "
            "resolving that in Anki is what delivers them"
        )
    return "synced to AnkiWeb"


def _stale_labels(
    collection: Collection,
    by_deck: dict[str, Language],
    target: str,
) -> _Sweep:
    if collection.models.by_name(NOTE_TYPE_NAME) is None:
        return _Sweep([], 0, 0)
    stale: list[StaleLabel] = []
    read = 0
    unclaimed = 0
    for note_id in collection.find_notes(f'note:"{NOTE_TYPE_NAME}"'):
        note = collection.get_note(note_id)
        label = html.unescape(note["Label"]).strip()
        if not label:
            continue
        language = by_deck.get(_note_deck(collection, note))
        if language is None:
            # Its source language is what the rule is applied in, and the deck is the
            # only record of it a note carries.
            unclaimed += 1
            continue
        read += 1
        translations = html.unescape(note["Translations"])
        if not usable_sense_label(label, [translations], language, target):
            stale.append(StaleLabel(note_id, html.unescape(note["Word"]), label))
    return _Sweep(stale, read, unclaimed)


def _note_deck(collection: Collection, note: AnkiNote) -> str:
    cards = note.cards()
    if not cards:
        return ""
    card = cards[0]
    # A card sitting in a filtered deck reports that deck, and its home is `odid`.
    return collection.decks.name(card.odid or card.did)


def _named(stale: list[StaleLabel], limit: int = 10) -> str:
    shown = ", ".join(f"{item.word} ({item.label})" for item in stale[:limit])
    rest = len(stale) - limit
    return shown if rest <= 0 else f"{shown} and {rest} more"


def _unclaimed_note(sweep: _Sweep) -> str:
    if not sweep.unclaimed:
        return ""
    return (
        f"; {sweep.unclaimed} labelled note(s) sit in a deck no configured language "
        "claims and were left alone"
    )


def _would_clear(sweep: _Sweep) -> str:
    if not sweep.stale:
        return f"no stored sense label of {sweep.read} contradicts the rule{_unclaimed_note(sweep)}"
    return (
        f"would empty {len(sweep.stale)} of {sweep.read} stored sense labels: "
        f"{_named(sweep.stale)}{_unclaimed_note(sweep)}; nothing was changed — "
        "pass --yes to empty them"
    )


def _cleared(sweep: _Sweep) -> str:
    if not sweep.stale:
        return f"no stored sense label of {sweep.read} contradicts the rule{_unclaimed_note(sweep)}"
    return (
        f"emptied {len(sweep.stale)} of {sweep.read} stored sense labels: "
        f"{_named(sweep.stale)}{_unclaimed_note(sweep)}"
    )


def _delete_note_type(collection: Collection, path: Path) -> str:
    model = collection.models.by_name(NOTE_TYPE_NAME)
    if model is None:
        return _NOTE_TYPE_ABSENT
    summary = _note_type_summary(collection, path)
    collection.models.remove(model["id"])
    return f"deleted {summary}"


def _merge(collection: Collection, settings: Settings, backend: SyncBackend) -> None:
    """Take everything AnkiWeb holds, so the upload that follows only removes a note type.

    A one-way upload replaces every deck on AnkiWeb, which would silently undo work
    done on other devices since this copy last synced. A normal sync merges it in
    first, and where AnkiWeb refuses to merge, its copy is taken outright: all this
    collection can hold that AnkiWeb does not is EchoWords notes, their note type and
    their media — exactly what is about to be deleted. Nothing here is destructive,
    so a failure leaves the collection untouched.
    """
    try:
        auth, output = sync_retrying_login(collection, settings, backend)
        if output.required in (
            SyncCollectionResponse.FULL_SYNC,
            SyncCollectionResponse.FULL_DOWNLOAD,
        ):
            backend.full_download(collection, auth, output.server_media_usn)
    except Exception as exc:
        raise MergeFailedError(exc) from exc


def _upload(collection: Collection, settings: Settings, backend: SyncBackend) -> str:
    """Send this collection to AnkiWeb one way, the only direction a rebuild can mean.

    The deletion exists in no other copy, so the running app's refusal to choose a
    sync direction would strand it here forever. The operator has just confirmed
    it, and every other device still answers the download prompt Anki raises there.
    """
    try:
        auth, output = sync_retrying_login(collection, settings, backend)
        if output.required not in (
            SyncCollectionResponse.FULL_SYNC,
            SyncCollectionResponse.FULL_DOWNLOAD,
            SyncCollectionResponse.FULL_UPLOAD,
        ):
            return "AnkiWeb took the deletion without a one-way sync"
        backend.full_upload(collection, auth, output.server_media_usn)
    except Exception as exc:
        raise UploadFailedError(exc) from exc
    return "uploaded the collection to AnkiWeb — confirm the download in every Anki app"
