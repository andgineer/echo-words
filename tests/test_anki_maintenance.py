import hashlib
from dataclasses import dataclass

import pytest
from anki.collection import Collection
from anki.errors import SyncError, SyncErrorKind
from anki.models import ModelManager
from anki.sync_pb2 import SyncCollectionResponse
from fakes import FakeSyncBackend, local_settings, make_note, synced_settings, two_meanings

from echo_words.anki_maintenance import (
    CollectionAbsentError,
    MergeFailedError,
    UploadFailedError,
    clear_sense_labels,
    rebuild_note_type,
)
from echo_words.anki_notes import NOTE_TYPE_NAME, AnkiError
from echo_words.anki_store import Added, AnkiStore, collection_path
from echo_words.card import Meaning, Note
from echo_words.config import Settings

pytestmark = pytest.mark.anyio


ENGLISH_DECK = "EchoWords: English"


def with_language_table(settings: Settings) -> Settings:
    settings.languages_config.write_text(
        '[languages.en]\nname = "English"\ndeck = "EchoWords: English"\nscript = "latin"\n',
        encoding="utf-8",
    )
    return settings


def labelled(label: str) -> Note:
    return make_note(
        "bank",
        meanings=[
            Meaning(label, ["банк"], two_meanings()[0].examples),
            two_meanings()[1],
        ],
    )


async def stored(settings: Settings, *notes: tuple[Note, str]) -> None:
    # A fresh synced collection bootstraps by download, which is a boundary, not a test.
    backend = FakeSyncBackend([SyncCollectionResponse.NO_CHANGES]) if settings.anki_sync else None
    store = AnkiStore(settings, sync_backend=backend)
    await store.open()
    try:
        for note, deck in notes:
            assert isinstance(await store.add_note(note, deck), Added)
    finally:
        await store.close()


def stored_labels(settings: Settings) -> list[str]:
    collection = Collection(str(collection_path(settings)))
    try:
        return sorted(
            collection.get_note(note_id)["Label"]
            for note_id in collection.find_notes(f'note:"{NOTE_TYPE_NAME}"')
        )
    finally:
        collection.close()


async def test_a_stored_label_the_rule_would_not_print_is_named_then_emptied(tmp_path):
    settings = with_language_table(local_settings(tmp_path))
    await stored(
        settings, (labelled("учреждение"), ENGLISH_DECK), (labelled("money"), ENGLISH_DECK)
    )

    named = clear_sense_labels(settings, confirmed=False)

    assert "would empty 1 of 2" in named
    assert "bank (учреждение)" in named
    # Reading must not be writing: closing a collection saves it.
    assert clear_sense_labels(settings, confirmed=False) == named
    assert stored_labels(settings) == ["money", "учреждение"]

    assert "emptied 1 of 2" in clear_sense_labels(settings, confirmed=True)
    assert stored_labels(settings) == ["", "money"]


async def test_emptying_a_label_leaves_every_other_field_of_the_note_alone(tmp_path):
    settings = with_language_table(local_settings(tmp_path))
    await stored(settings, (labelled("учреждение"), ENGLISH_DECK))

    clear_sense_labels(settings, confirmed=True)

    collection = Collection(str(collection_path(settings)))
    try:
        note = collection.get_note(collection.find_notes(f'note:"{NOTE_TYPE_NAME}"')[0])
        assert (note["Word"], note["Translations"]) == ("bank", "банк")
        assert note["Highlighted"] == "The <b>bank</b> opens at nine."
        assert len(note.cards()) == 4
    finally:
        collection.close()


async def test_a_note_in_a_deck_no_language_claims_is_left_alone_and_counted(tmp_path):
    settings = with_language_table(local_settings(tmp_path))
    await stored(settings, (labelled("учреждение"), "Someone else::Vocabulary"))

    reported = clear_sense_labels(settings, confirmed=True)

    assert "no stored sense label of 0 contradicts the rule" in reported
    assert "1 labelled note(s) sit in a deck no configured language claims" in reported
    assert stored_labels(settings) == ["учреждение"]


async def test_the_sweep_delivers_what_it_emptied_to_ankiweb(tmp_path):
    """Nothing else would: the service syncs off its own adds, so an edit made with it
    stopped would sit on the server until the reader happened to add a word."""
    settings = with_language_table(synced_settings(tmp_path))
    backend = FakeSyncBackend([SyncCollectionResponse.NORMAL_SYNC])
    await stored(settings, (labelled("учреждение"), ENGLISH_DECK))

    reported = clear_sense_labels(settings, confirmed=True, sync_backend=backend)

    assert "emptied 1 of 1" in reported
    assert "synced to AnkiWeb" in reported
    assert backend.calls == ["sync"]
    assert stored_labels(settings) == [""]


async def test_a_sweep_that_could_not_reach_ankiweb_says_so_and_can_be_repeated(tmp_path):
    settings = with_language_table(synced_settings(tmp_path))
    await stored(settings, (labelled("учреждение"), ENGLISH_DECK))

    with pytest.raises(AnkiError, match="Run this again"):
        clear_sense_labels(
            settings,
            confirmed=True,
            sync_backend=FakeSyncBackend([RuntimeError("no route to AnkiWeb")]),
        )

    assert stored_labels(settings) == [""]
    backend = FakeSyncBackend([SyncCollectionResponse.NORMAL_SYNC])
    # The retry has nothing left to empty, and must still deliver the first pass.
    assert "synced to AnkiWeb" in clear_sense_labels(
        settings,
        confirmed=True,
        sync_backend=backend,
    )
    assert backend.calls == ["sync"]


async def test_a_sweep_never_chooses_a_one_way_sync_direction(tmp_path):
    settings = with_language_table(synced_settings(tmp_path))
    backend = FakeSyncBackend([SyncCollectionResponse.FULL_SYNC])
    await stored(settings, (labelled("учреждение"), ENGLISH_DECK))

    reported = clear_sense_labels(settings, confirmed=True, sync_backend=backend)

    assert "one-way full sync" in reported
    assert backend.calls == ["sync"]
    assert not backend.full_uploads and not backend.full_downloads


async def test_a_local_only_sweep_says_ankiweb_still_holds_the_labels(tmp_path):
    settings = with_language_table(local_settings(tmp_path))
    await stored(settings, (labelled("учреждение"), ENGLISH_DECK))

    assert "sync is off" in clear_sense_labels(settings, confirmed=True)


async def test_the_sweep_of_a_collection_that_is_not_there_fails_rather_than_reporting_success(
    tmp_path,
):
    settings = with_language_table(local_settings(tmp_path))

    with pytest.raises(CollectionAbsentError):
        clear_sense_labels(settings, confirmed=False)


# The collection syncs from AnkiWeb, so anything destructive runs beside decks and
# note types this project never wrote. "Basic" is one Anki ships with.
FOREIGN_NOTE_TYPE = "Basic"


@dataclass(frozen=True)
class Survivors:
    note_type: object | None
    notes: int
    foreign_note_type: object | None
    foreign_notes: int


async def with_one_note(tmp_path) -> Settings:
    settings = local_settings(tmp_path)
    store = AnkiStore(settings)
    await store.open()
    try:
        await store.add_note(make_note("bank"), "English::Vocabulary")
        collection = store.collection
        foreign = collection.new_note(collection.models.by_name(FOREIGN_NOTE_TYPE))
        foreign["Front"] = "Vorlesung"
        foreign["Back"] = "лекция"
        collection.add_note(foreign, collection.decks.id("German::Own"))
    finally:
        await store.close()
    return settings


async def surviving_note_types(settings: Settings) -> Survivors:
    store = AnkiStore(settings)
    await store.open()
    try:
        collection = store.collection
        return Survivors(
            collection.models.by_name(NOTE_TYPE_NAME),
            len(collection.find_notes(f"note:{NOTE_TYPE_NAME}")),
            collection.models.by_name(FOREIGN_NOTE_TYPE),
            len(collection.find_notes(f"note:{FOREIGN_NOTE_TYPE}")),
        )
    finally:
        await store.close()


async def test_a_rebuild_names_what_it_would_delete_and_changes_nothing_unconfirmed(tmp_path):
    settings = await with_one_note(tmp_path)

    summary = rebuild_note_type(settings, confirmed=False)

    assert "would delete" in summary
    assert NOTE_TYPE_NAME in summary
    assert "1 notes and 4 cards" in summary
    assert "--yes" in summary
    survivors = await surviving_note_types(settings)
    assert survivors.note_type is not None
    assert survivors.notes == 1


async def test_a_confirmed_rebuild_deletes_the_note_type_with_its_notes(tmp_path):
    settings = await with_one_note(tmp_path)

    summary = rebuild_note_type(settings, confirmed=True)

    assert summary.startswith("deleted")
    assert "1 notes and 4 cards" in summary
    survivors = await surviving_note_types(settings)
    assert survivors.note_type is None
    assert survivors.notes == 0
    # The blast radius is one note type: what the user built stays where it is.
    assert survivors.foreign_note_type is not None
    assert survivors.foreign_notes == 1


def test_a_rebuild_finding_no_collection_fails_rather_than_reporting_success(tmp_path):
    """A rebuild that quietly did nothing is indistinguishable from one that worked."""
    with pytest.raises(CollectionAbsentError):
        rebuild_note_type(local_settings(tmp_path), confirmed=True)


async def test_the_pass_that_changes_nothing_does_not_touch_the_collection(tmp_path):
    settings = await with_one_note(tmp_path)
    path = collection_path(settings)
    before = (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)

    summary = rebuild_note_type(settings, confirmed=False)

    # Counted off a copy, so the count has to be the real collection's all the same.
    assert "1 notes and 4 cards" in summary
    assert str(path) in summary
    assert (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns) == before


async def test_no_startup_path_removes_a_note_type_or_a_note(tmp_path, monkeypatch):
    """A startup that silently drops notes would one day meet a collection that mattered."""
    settings = await with_one_note(tmp_path)
    removed_types = []
    removed_notes = []
    monkeypatch.setattr(ModelManager, "remove", lambda _self, ntid: removed_types.append(ntid))
    monkeypatch.setattr(
        Collection,
        "remove_notes",
        lambda _self, ids: removed_notes.append(list(ids)),
    )

    store = AnkiStore(settings)
    await store.open()
    try:
        await store.add_note(make_note("Kuchen"), "German::Vocabulary")
        assert store.collection.note_count() == 3
    finally:
        await store.close()

    assert (removed_types, removed_notes) == ([], [])


async def test_a_rebuild_of_a_collection_without_the_note_type_deletes_nothing(tmp_path):
    settings = local_settings(tmp_path)
    store = AnkiStore(settings)
    await store.open()
    await store.close()

    assert "is absent" in rebuild_note_type(settings, confirmed=True)


async def test_a_confirmed_rebuild_merges_ankiweb_in_before_it_deletes_and_uploads(tmp_path):
    """The upload replaces every deck on AnkiWeb, so this copy has to hold everything
    AnkiWeb knows before it is sent — and the deletion has to happen after that."""
    await with_one_note(tmp_path)
    backend = FakeSyncBackend(
        [SyncCollectionResponse.NO_CHANGES, SyncCollectionResponse.FULL_SYNC],
    )

    summary = rebuild_note_type(
        synced_settings(tmp_path),
        confirmed=True,
        sync_backend=backend,
    )

    assert summary.startswith("deleted")
    assert "uploaded the collection to AnkiWeb" in summary
    assert backend.calls == ["sync", "sync", "upload"]
    assert backend.full_uploads == [("https://shard/", 42)]


async def test_a_rebuild_that_cannot_merge_takes_the_ankiweb_copy_first(tmp_path):
    """All this collection can hold that AnkiWeb does not is what is being deleted, so
    where a merge is refused the remote copy wins and no review history is rolled back."""
    await with_one_note(tmp_path)
    backend = FakeSyncBackend(
        [SyncCollectionResponse.FULL_SYNC, SyncCollectionResponse.FULL_SYNC],
    )

    rebuild_note_type(synced_settings(tmp_path), confirmed=True, sync_backend=backend)

    assert backend.calls == ["sync", "download", "sync", "upload"]


@pytest.mark.parametrize(
    "settled",
    [SyncCollectionResponse.NO_CHANGES, SyncCollectionResponse.NORMAL_SYNC],
)
async def test_a_rebuild_uploads_nothing_ankiweb_did_not_ask_for(tmp_path, settled):
    """A full upload replaces every deck on AnkiWeb, so nothing but a demanded
    one-way sync may trigger one."""
    await with_one_note(tmp_path)
    backend = FakeSyncBackend([SyncCollectionResponse.NO_CHANGES, settled])

    summary = rebuild_note_type(
        synced_settings(tmp_path),
        confirmed=True,
        sync_backend=backend,
    )

    assert "without a one-way sync" in summary
    assert backend.full_uploads == []


async def test_a_rebuild_that_cannot_reach_ankiweb_deletes_nothing(tmp_path):
    """Deleting first and discovering the network second is what strands a collection."""
    await with_one_note(tmp_path)
    backend = FakeSyncBackend([RuntimeError("AnkiWeb is unreachable")])

    with pytest.raises(MergeFailedError, match="AnkiWeb is unreachable") as failure:
        rebuild_note_type(synced_settings(tmp_path), confirmed=True, sync_backend=backend)

    assert "nothing was changed" in str(failure.value)
    survivors = await surviving_note_types(local_settings(tmp_path))
    assert survivors.note_type is not None
    assert survivors.notes == 1


async def test_a_rebuild_whose_upload_fails_says_the_collection_already_changed(tmp_path):
    await with_one_note(tmp_path)
    backend = FakeSyncBackend(
        [SyncCollectionResponse.NO_CHANGES, SyncCollectionResponse.FULL_SYNC],
        full_upload_error=RuntimeError("AnkiWeb is unreachable"),
    )

    with pytest.raises(UploadFailedError, match="AnkiWeb is unreachable") as failure:
        rebuild_note_type(synced_settings(tmp_path), confirmed=True, sync_backend=backend)

    assert "run the rebuild again" in str(failure.value)
    survivors = await surviving_note_types(local_settings(tmp_path))
    assert survivors.note_type is None


async def test_a_rebuild_after_a_failed_upload_finishes_it_without_deleting_twice(tmp_path):
    await with_one_note(tmp_path)
    with pytest.raises(UploadFailedError):
        rebuild_note_type(
            synced_settings(tmp_path),
            confirmed=True,
            sync_backend=FakeSyncBackend(
                [SyncCollectionResponse.NO_CHANGES, SyncCollectionResponse.FULL_SYNC],
                full_upload_error=RuntimeError("AnkiWeb is unreachable"),
            ),
        )
    backend = FakeSyncBackend(
        [SyncCollectionResponse.FULL_SYNC, SyncCollectionResponse.FULL_SYNC],
    )

    summary = rebuild_note_type(
        synced_settings(tmp_path),
        confirmed=True,
        sync_backend=backend,
    )

    assert "uploaded the collection to AnkiWeb" in summary
    assert backend.full_uploads == [("https://shard/", 42)]


async def test_a_rebuild_relogs_in_when_the_persisted_key_expired(tmp_path):
    await with_one_note(tmp_path)
    backend = FakeSyncBackend(
        [
            SyncError("expired", None, None, None, SyncErrorKind.AUTH),
            SyncCollectionResponse.NO_CHANGES,
            SyncCollectionResponse.FULL_SYNC,
        ],
    )

    summary = rebuild_note_type(
        synced_settings(tmp_path),
        confirmed=True,
        sync_backend=backend,
    )

    assert "uploaded the collection to AnkiWeb" in summary
    assert len(backend.login_calls) == 2


async def test_a_rebuild_without_ankiweb_credentials_deletes_nothing(tmp_path):
    """With no way to upload it, a deletion only strands the collection."""
    await with_one_note(tmp_path)
    settings = synced_settings(tmp_path, ankiweb_password="")

    with pytest.raises(AnkiError, match="ECHOWORDS_ANKIWEB"):
        rebuild_note_type(settings, confirmed=True)

    survivors = await surviving_note_types(local_settings(tmp_path))
    assert survivors.note_type is not None
    assert survivors.notes == 1


async def test_a_rebuild_with_sync_off_changes_this_collection_alone(tmp_path):
    settings = await with_one_note(tmp_path)

    summary = rebuild_note_type(settings, confirmed=True)

    assert summary.startswith("deleted")
    assert "sync is off" in summary


async def test_the_pass_that_changes_nothing_names_the_sync_it_would_do(tmp_path):
    """A confirmed run syncs even when it deletes nothing, so the operator confirms
    a sync as well as a deletion."""
    settings = synced_settings(tmp_path)
    await with_one_note(tmp_path)

    summary = rebuild_note_type(settings, confirmed=False)

    assert "would merge AnkiWeb in, delete" in summary
    assert "upload the result to AnkiWeb" in summary

    rebuild_note_type(
        settings,
        confirmed=True,
        sync_backend=FakeSyncBackend(
            [SyncCollectionResponse.NO_CHANGES, SyncCollectionResponse.FULL_SYNC],
        ),
    )

    assert "a confirmed run still settles the sync" in rebuild_note_type(
        settings,
        confirmed=False,
    )
