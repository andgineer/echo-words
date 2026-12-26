import asyncio
import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from anki.sync_pb2 import SyncCollectionResponse
from fakes import (
    FakeClock,
    FakeSyncBackend,
    local_settings,
    make_note,
    synced_settings,
    two_meanings,
)

from echo_words.anki_notes import TEMPLATE_NAMES
from echo_words.anki_store import (
    SYNC_INTERVAL_SECONDS,
    Added,
    AnkiStore,
    _wait_past_millisecond,
)

pytestmark = pytest.mark.anyio


def test_a_replacement_never_reuses_the_millisecond_of_the_note_it_buried():
    buried = int(time.time() * 1000)
    _wait_past_millisecond(buried)
    assert int(time.time() * 1000) > buried


def test_an_unreachable_millisecond_gives_up_instead_of_hanging():
    started = time.monotonic()
    _wait_past_millisecond(int(time.time() * 1000) + 60_000)
    assert time.monotonic() - started < 1


async def test_decks_are_created_per_language(tmp_path):
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    try:
        english = await store.add_note(make_note("Hand"), "English::Vocabulary")
        german = await store.add_note(make_note("Hand"), "German::Vocabulary")

        assert isinstance(english, Added)
        assert isinstance(german, Added)
        assert store.collection.note_count() == 2
        deck_names = {deck.name for deck in store.collection.decks.all_names_and_ids()}
        assert {"English::Vocabulary", "German::Vocabulary"} <= deck_names
    finally:
        await store.close()


async def test_the_same_word_twice_makes_two_notes_and_leaves_the_first_alone(tmp_path):
    """A second submission is how a second sense reaches the deck, so it is never refused."""
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    try:
        first = await store.add_note(make_note("bank"), "English::Vocabulary")
        second = await store.add_note(
            make_note(
                "bank",
                meanings=two_meanings(),
                sense=1,
            ),
            "English::Vocabulary",
        )

        assert isinstance(first, Added)
        assert isinstance(second, Added)
        assert second.note_id != first.note_id
        assert store.collection.note_count() == 2
        assert store.collection.get_note(first.note_id)["Translations"] != ""
        assert len(store.collection.find_cards(f"nid:{first.note_id}")) == 4
    finally:
        await store.close()


async def test_a_colon_in_a_deck_name_keeps_counts_deck_scoped(tmp_path):
    # ":" is Anki search syntax, and the shipped deck names ("EchoWords: Serbian") carry one.
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    try:
        serbian = await store.add_note(make_note("kuća"), "EchoWords: Serbian")
        german = await store.add_note(make_note("kuća"), "EchoWords: German")
        counts = await store.note_counts({"sr": "EchoWords: Serbian"})

        assert isinstance(serbian, Added)
        assert isinstance(german, Added)
        assert counts["sr"]["all_time"] == 1
    finally:
        await store.close()


async def test_replacement_deletes_then_adds_a_fresh_note(tmp_path):
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    try:
        original = await store.add_note(make_note("recieve"), "English::Vocabulary")
        assert isinstance(original, Added)

        replaced = await store.replace_note(
            original.note_id,
            make_note("receive"),
            "English::Vocabulary",
            old_media_filename=original.media_filename,
        )

        assert isinstance(replaced, Added)
        assert replaced.note_id != original.note_id
        assert store.collection.note_count() == 1
        assert store.collection.get_note(replaced.note_id)["Word"] == "receive"
        assert store.collection.find_notes(f"nid:{original.note_id}") == []
    finally:
        await store.close()


async def test_a_replacement_carries_the_card_set_and_reports_the_kinds(tmp_path):
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    try:
        original = await store.add_note(make_note("bank"), "English::Vocabulary")
        assert isinstance(original, Added)
        assert original.kinds == TEMPLATE_NAMES

        replaced = await store.replace_note(
            original.note_id,
            make_note(
                "bank",
                meanings=two_meanings(),
                sense=0,
            ),
            "English::Vocabulary",
            old_media_filename=original.media_filename,
        )

        assert isinstance(replaced, Added)
        assert replaced.kinds == TEMPLATE_NAMES
        assert len(store.collection.find_cards(f"nid:{replaced.note_id}")) == 4
        stored = store.collection.get_note(replaced.note_id)
        assert stored["Highlighted"] == "The <b>bank</b> opens at nine."
    finally:
        await store.close()


async def test_failed_replacement_leaves_the_existing_note_intact(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
):
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    try:
        old_audio = tmp_path / "old.mp3"
        old_audio.write_bytes(b"old audio")
        original = await store.add_note(
            make_note("recieve"),
            "English::Vocabulary",
            old_audio,
        )
        assert isinstance(original, Added)
        assert original.media_filename is not None
        old_media = Path(store.collection.media.dir()) / original.media_filename
        old_cards = list(store.collection.find_cards(f"nid:{original.note_id}"))
        new_audio = tmp_path / "new.mp3"
        new_audio.write_bytes(b"new audio")

        def fail_add(_note, _deck_id):
            raise RuntimeError("write failed")

        monkeypatch.setattr(store.collection, "add_note", fail_add)
        with pytest.raises(RuntimeError, match="write failed"):
            await store.replace_note(
                original.note_id,
                make_note("receive"),
                "English::Vocabulary",
                new_audio,
                old_media_filename=original.media_filename,
            )

        assert store.collection.note_count() == 1
        assert store.collection.get_note(original.note_id)["Word"] == "recieve"
        assert list(store.collection.find_cards(f"nid:{original.note_id}")) == old_cards
        assert old_media.read_bytes() == b"old audio"
        media_files = {path.name for path in Path(store.collection.media.dir()).iterdir()}
        assert media_files == {original.media_filename}
    finally:
        await store.close()


async def test_remove_note_trashes_its_collection_media(tmp_path):
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    audio = tmp_path / "audio.mp3"
    audio.write_bytes(b"audio")
    try:
        added = await store.add_note(make_note(), "English::Vocabulary", audio)
        assert isinstance(added, Added)
        assert added.media_filename is not None
        media = Path(store.collection.media.dir()) / added.media_filename
        assert media.exists()

        await store.remove_note(added.note_id, added.media_filename)

        assert store.collection.note_count() == 0
        assert not media.exists()
    finally:
        await store.close()


async def test_a_trash_error_neither_hides_the_deletion_nor_skips_its_sync(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    caplog,
):
    clock = FakeClock()
    backend = FakeSyncBackend([])
    store = AnkiStore(
        synced_settings(tmp_path),
        sync_backend=backend,
        clock=clock,
        sleep=clock.sleep,
    )
    await store.open()
    audio = tmp_path / "audio.mp3"
    audio.write_bytes(b"audio")

    def fail_trash(_filenames):
        raise OSError("trash is unavailable")

    try:
        added = await store.add_note(make_note(), "English::Vocabulary", audio)
        assert isinstance(added, Added)
        assert added.media_filename is not None
        await store.wait_for_sync()
        synced = backend.calls.count("sync")
        monkeypatch.setattr(store.collection.media, "trash_files", fail_trash)

        await store.remove_note(added.note_id, added.media_filename)
        await store.wait_for_sync()

        assert store.collection.note_count() == 0
        assert backend.calls.count("sync") == synced + 1
        assert "trash is unavailable" in caplog.text
    finally:
        await store.close()


async def test_note_counts_are_broken_down_by_deck_and_creation_window(tmp_path, monkeypatch):
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    now = datetime(2026, 8, 19, 12, tzinfo=UTC)
    today = int((now - timedelta(hours=1)).timestamp() * 1000)
    this_week = int((now - timedelta(days=3)).timestamp() * 1000)
    old = int((now - timedelta(days=20)).timestamp() * 1000)
    try:

        def note_ids(query):
            return [today, this_week, old] if "English" in query else [today]

        monkeypatch.setattr(store.collection, "find_notes", note_ids)
        counts = await store.note_counts(
            {"en": "English::Vocabulary", "de": "German::Vocabulary"},
            now=now,
        )

        assert counts == {
            "en": {"today": 1, "last_7_days": 2, "all_time": 3},
            "de": {"today": 1, "last_7_days": 1, "all_time": 1},
        }
    finally:
        await store.close()


async def test_failed_bootstrap_is_retried_after_restart_despite_collection_file(tmp_path):
    settings = synced_settings(tmp_path)
    first_backend = FakeSyncBackend(
        [SyncCollectionResponse.FULL_SYNC],
        full_download_error=RuntimeError("temporary download failure"),
    )
    first = AnkiStore(settings, sync_backend=first_backend)

    with pytest.raises(RuntimeError, match="temporary download failure"):
        await first.open()

    assert first.collection is None
    assert first.collection_path.exists()
    assert first.bootstrap_path.exists()

    second_backend = FakeSyncBackend([SyncCollectionResponse.FULL_SYNC])
    second = AnkiStore(settings, sync_backend=second_backend)
    await second.open()
    try:
        assert second_backend.full_downloads == [("https://shard/", 42)]
        assert not second.bootstrap_path.exists()
    finally:
        await second.close()

    established_backend = FakeSyncBackend([])
    established = AnkiStore(settings, sync_backend=established_backend)
    await established.open()
    try:
        assert established_backend.auths == []
        assert established_backend.full_downloads == []
    finally:
        await established.close()


async def test_local_initialization_is_not_later_overwritten_as_a_fresh_bootstrap(tmp_path):
    local = AnkiStore(local_settings(tmp_path))
    await local.open()
    await local.close()

    backend = FakeSyncBackend([])
    synced = AnkiStore(synced_settings(tmp_path), sync_backend=backend)
    await synced.open()
    try:
        assert backend.auths == []
        assert backend.full_downloads == []
    finally:
        await synced.close()


async def test_sync_is_debounced_and_reuses_the_persisted_hkey(tmp_path):
    clock = FakeClock()
    first_backend = FakeSyncBackend([SyncCollectionResponse.NO_CHANGES] * 2)
    settings = synced_settings(tmp_path)
    first = AnkiStore(
        settings,
        sync_backend=first_backend,
        clock=clock,
        sleep=clock.sleep,
    )
    await first.open()
    try:
        await first.add_note(make_note("one"), "English::Vocabulary")
        await first.add_note(make_note("two"), "English::Vocabulary")
        await first.wait_for_sync()
        assert len(first_backend.auths) == 2  # bootstrap plus one coalesced trailing sync
        assert clock.delays == [SYNC_INTERVAL_SECONDS]
    finally:
        await first.close()

    second_backend = FakeSyncBackend([SyncCollectionResponse.NO_CHANGES])
    second = AnkiStore(settings, sync_backend=second_backend)
    await second.open()
    try:
        await second.add_note(make_note("three"), "English::Vocabulary")
        await second.wait_for_sync()
        assert second_backend.login_calls == []
        assert [auth.hkey for auth in second_backend.auths] == ["persisted-key"]
        assert [auth.endpoint for auth in second_backend.auths] == ["https://shard/"]
    finally:
        await second.close()


async def test_transient_sync_failure_retries_on_the_next_debounce_tick(tmp_path, caplog):
    clock = FakeClock()
    backend = FakeSyncBackend(
        [
            SyncCollectionResponse.NO_CHANGES,
            RuntimeError("temporary outage"),
            SyncCollectionResponse.NO_CHANGES,
        ],
    )
    store = AnkiStore(
        synced_settings(tmp_path),
        sync_backend=backend,
        clock=clock,
        sleep=clock.sleep,
    )
    await store.open()
    try:
        with caplog.at_level(logging.WARNING, logger="echo_words.anki_store"):
            await store.add_note(make_note(), "English::Vocabulary")
            await store.wait_for_sync()
        assert len(backend.auths) == 3
        assert clock.delays == [SYNC_INTERVAL_SECONDS, SYNC_INTERVAL_SECONDS]
        assert "temporary outage" in caplog.text
        assert store.sync_error is None
    finally:
        await store.close()


async def test_sync_off_never_calls_the_sync_boundary(tmp_path):
    backend = FakeSyncBackend([])
    store = AnkiStore(local_settings(tmp_path), sync_backend=backend)
    await store.open()
    try:
        await store.add_note(make_note(), "English::Vocabulary")
        assert backend.login_calls == []
        assert backend.auths == []
    finally:
        await store.close()


async def test_local_sync_status_distinguishes_ok_unsynced_and_full_sync(tmp_path):
    store = AnkiStore(local_settings(tmp_path))
    assert (await store.status()).unsynced_changes is False
    assert (await store.status()).full_sync_required is False

    store._sync_generation = 2
    store._synced_generation = 1
    assert (await store.status()).unsynced_changes is False

    store.sync_error = "Anki requires a one-way full sync — resolve it manually"
    assert (await store.status()).full_sync_required is True


async def test_sync_status_reads_collection_state_after_a_restart(tmp_path):
    backend = FakeSyncBackend(
        [],
        status_required=SyncCollectionResponse.NORMAL_SYNC,
    )
    store = AnkiStore(synced_settings(tmp_path), sync_backend=backend)
    await store.open()
    try:
        store._sync_generation = 0
        store._synced_generation = 0
        assert (await store.status()).unsynced_changes is True
    finally:
        await store.close()


class BlockingRetryClock(FakeClock):
    def __init__(self) -> None:
        super().__init__()
        self.second_sleep = asyncio.Event()

    async def sleep(self, delay: float) -> None:
        await super().sleep(delay)
        if len(self.delays) > 1:
            await self.second_sleep.wait()


async def test_a_required_full_sync_is_surfaced_and_never_auto_resolved(tmp_path, caplog):
    clock = BlockingRetryClock()
    backend = FakeSyncBackend(
        [SyncCollectionResponse.NO_CHANGES, SyncCollectionResponse.FULL_SYNC],
    )
    store = AnkiStore(
        synced_settings(tmp_path),
        sync_backend=backend,
        clock=clock,
        sleep=clock.sleep,
    )
    await store.open()
    try:
        with caplog.at_level(logging.ERROR, logger="echo_words.anki_store"):
            await store.add_note(make_note(), "English::Vocabulary")
            while store.sync_error is None:
                await asyncio.sleep(0)
        assert "one-way full sync" in store.sync_error
        assert "requires manual resolution" in caplog.text
        assert backend.full_downloads == []
    finally:
        await store.close()


async def test_collection_errors_propagate_to_the_caller(tmp_path, monkeypatch):
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    try:

        def fail(_note, _deck_id):
            raise RuntimeError("collection broke")

        monkeypatch.setattr(store.collection, "add_note", fail)
        with pytest.raises(RuntimeError, match="collection broke"):
            await store.add_note(make_note(), "English::Vocabulary")
    finally:
        await store.close()


async def test_cancelled_add_finishes_its_writer_before_collection_close(tmp_path, monkeypatch):
    store = AnkiStore(local_settings(tmp_path))
    await store.open()
    original_add = store._add_note_blocking
    writer_started = threading.Event()
    release_writer = threading.Event()
    writer_finished = threading.Event()

    def blocked_add(*args):
        writer_started.set()
        release_writer.wait()
        try:
            return original_add(*args)
        finally:
            writer_finished.set()

    monkeypatch.setattr(store, "_add_note_blocking", blocked_add)
    add_task = asyncio.create_task(store.add_note(make_note(), "English::Vocabulary"))
    while not writer_started.is_set():
        await asyncio.sleep(0)

    add_task.cancel()
    close_task = asyncio.create_task(store.close())
    await asyncio.sleep(0)
    assert not add_task.done()
    assert not close_task.done()
    assert store.collection is not None

    release_writer.set()
    with pytest.raises(asyncio.CancelledError):
        await add_task
    await close_task

    assert writer_finished.is_set()
    assert store.collection is None
