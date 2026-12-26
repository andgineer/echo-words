"""The live collection: safe storage of notes and their debounced AnkiWeb synchronization."""

import asyncio
import logging
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

from anki.collection import Collection
from anki.errors import SyncError, SyncErrorKind
from anki.notes import NoteId
from anki.sync import SyncAuth
from anki.sync_pb2 import SyncCollectionResponse

from echo_words.anki_notes import (
    NOTE_TYPE_NAME,
    AnkiError,
    add_media,
    card_fields,
    created_kinds,
    ensure_note_type,
    media_is_orphaned,
    ordered_fields,
    query_value,
    trash_orphaned_media,
)
from echo_words.anki_sync import (
    FullSyncRequiredError,
    PylibSyncBackend,
    SyncBackend,
    auth_path,
    check_sync_credentials,
    follow_endpoint,
    resolve_auth,
    save_auth,
)
from echo_words.card import Note
from echo_words.config import Settings

SYNC_INTERVAL_SECONDS = 5 * 60
logger = logging.getLogger(__name__)


def collection_path(settings: Settings) -> Path:
    return settings.data_dir / "anki" / "collection.anki2"


@dataclass(frozen=True)
class Added:
    note_id: int
    media_filename: str | None
    kinds: tuple[str, ...] = ()


@dataclass(frozen=True)
class SyncState:
    enabled: bool
    last_result: str | None
    last_sync_at: datetime | None
    unsynced_changes: bool
    full_sync_required: bool


class CardStore(Protocol):
    async def add_note(
        self,
        note: Note,
        deck: str,
        audio_path: Path | None = None,
    ) -> Added: ...

    async def remove_note(self, note_id: int, media_filename: str | None = None) -> None: ...

    async def replace_note(
        self,
        note_id: int,
        note: Note,
        deck: str,
        audio_path: Path | None = None,
        old_media_filename: str | None = None,
    ) -> Added: ...


class Clock(Protocol):
    def __call__(self) -> float: ...


class Sleeper(Protocol):
    async def __call__(self, delay: float) -> None: ...


class AnkiStore:
    """Own one local collection and serialize every blocking pylib operation."""

    def __init__(
        self,
        settings: Settings,
        *,
        sync_backend: SyncBackend | None = None,
        clock: Clock = time.monotonic,
        sleep: Sleeper = asyncio.sleep,
    ) -> None:
        self.settings = settings
        self.collection_path = collection_path(settings)
        self.bootstrap_path = settings.data_dir / "anki" / "bootstrap.pending"
        self.auth_path = auth_path(settings)
        self.sync_backend = sync_backend or PylibSyncBackend()
        self.clock = clock
        self.sleep = sleep
        self.collection: Collection | None = None
        self.sync_error: str | None = None
        self._lock = asyncio.Lock()
        self._sync_task: asyncio.Task[None] | None = None
        self._sync_generation = 0
        self._synced_generation = 0
        self._last_sync_at: float | None = None
        self._last_sync_wall: datetime | None = None
        self._last_sync_result: str | None = None
        self._auth: SyncAuth | None = None

    async def open(self) -> None:
        """Open the collection and bootstrap a fresh synced copy by download."""
        if self.collection is not None:
            return
        self.collection_path.parent.mkdir(parents=True, exist_ok=True)
        fresh = not self.collection_path.exists()
        if self.settings.anki_sync:
            self._check_sync_credentials()
            if fresh:
                # Collection() creates its database before a bootstrap can run.
                # Persist the intent first so a crash or failed download retries.
                self.bootstrap_path.write_text("pending\n", encoding="utf-8")
            needs_bootstrap = fresh or self.bootstrap_path.exists()
        else:
            # Explicitly opting into a local-only collection abandons any earlier
            # incomplete download and prevents a later sync setting from treating
            # locally added notes as safe to overwrite.
            self.bootstrap_path.unlink(missing_ok=True)
            needs_bootstrap = False
        self.collection = await asyncio.to_thread(Collection, str(self.collection_path))
        try:
            if needs_bootstrap:
                async with self._lock:
                    await self._sync_with_auth_retry(bootstrap=True)
                self._last_sync_at = self.clock()
                self._last_sync_wall = datetime.now(tz=UTC)
                self._last_sync_result = "ok"
                self.bootstrap_path.unlink(missing_ok=True)
        except (Exception, asyncio.CancelledError):
            collection = self._require_collection()
            self.collection = None
            await _to_thread_uncancellable(collection.close)
            raise

    async def close(self) -> None:
        """Stop the debounce task and close the local collection."""
        if self._sync_task is not None:
            self._sync_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._sync_task
            self._sync_task = None
        async with self._lock:
            collection = self.collection
            self.collection = None
            if collection is not None:
                await _to_thread_uncancellable(collection.close)

    async def add_note(
        self,
        note: Note,
        deck: str,
        audio_path: Path | None = None,
    ) -> Added:
        """Add a rendered note to the deck of its source language."""
        async with self._lock:
            result = await _to_thread_uncancellable(
                self._add_note_blocking,
                note,
                deck,
                audio_path,
            )
        self.schedule_sync()
        return result

    async def replace_note(
        self,
        note_id: int,
        note: Note,
        deck: str,
        audio_path: Path | None = None,
        old_media_filename: str | None = None,
    ) -> Added:
        """Replace one note with a freshly built one, resetting its scheduling."""
        async with self._lock:
            result = await _to_thread_uncancellable(
                self._replace_note_blocking,
                note_id,
                note,
                deck,
                audio_path,
                old_media_filename,
            )
        self.schedule_sync()
        return result

    def schedule_sync(self) -> None:
        """Request a sync; repeated requests are coalesced into five-minute ticks."""
        if not self.settings.anki_sync:
            return
        self._sync_generation += 1
        if self._sync_task is None or self._sync_task.done():
            self._sync_task = asyncio.create_task(
                self._sync_loop(),
                name="echo-words-anki-sync",
            )

    async def wait_for_sync(self) -> None:
        """Wait for the currently scheduled sync, primarily for orderly tests."""
        if self._sync_task is not None:
            await self._sync_task

    async def _sync_loop(self) -> None:
        try:
            while self._synced_generation < self._sync_generation:
                if self._last_sync_at is not None:
                    delay = self._last_sync_at + SYNC_INTERVAL_SECONDS - self.clock()
                    if delay > 0:
                        await self.sleep(delay)
                try:
                    async with self._lock:
                        target_generation = self._sync_generation
                        await self._sync_with_auth_retry(bootstrap=False)
                        self._synced_generation = target_generation
                except FullSyncRequiredError as exc:
                    self.sync_error = str(exc)
                    self._last_sync_result = "full-sync-required"
                    logger.error("Anki sync requires manual resolution: %s", exc)
                except Exception as exc:  # noqa: BLE001 - sync never affects card delivery.
                    self.sync_error = str(exc)
                    self._last_sync_result = "error"
                    logger.warning("Anki sync failed: %s", exc)
                else:
                    self.sync_error = None
                    self._last_sync_result = "ok"
                self._last_sync_at = self.clock()
                self._last_sync_wall = datetime.now(tz=UTC)
        finally:
            self._sync_task = None

    async def remove_note(self, note_id: int, media_filename: str | None = None) -> None:
        """Remove one note and its collection media, then schedule delivery of the change."""
        async with self._lock:
            await _to_thread_uncancellable(
                self._remove_note_blocking,
                note_id,
                media_filename,
            )
        self.schedule_sync()

    def _remove_note_blocking(self, note_id: int, media_filename: str | None) -> None:
        collection = self._require_collection()
        collection.remove_notes([NoteId(note_id)])
        if media_filename:
            trash_orphaned_media(collection, media_filename)

    async def note_counts(
        self,
        decks: dict[str, str],
        *,
        now: datetime | None = None,
    ) -> dict[str, dict[str, int]]:
        """Count EchoWords note ids in creation-time windows, grouped by language."""
        current = now or datetime.now().astimezone()
        if current.tzinfo is None:
            current = current.replace(tzinfo=UTC)
        start_today = current.replace(hour=0, minute=0, second=0, microsecond=0)
        start_week = start_today - timedelta(days=6)
        async with self._lock:
            return await _to_thread_uncancellable(
                self._note_counts_blocking,
                decks,
                int(start_today.timestamp() * 1000),
                int(start_week.timestamp() * 1000),
            )

    def _note_counts_blocking(
        self,
        decks: dict[str, str],
        today_cutoff: int,
        week_cutoff: int,
    ) -> dict[str, dict[str, int]]:
        collection = self._require_collection()
        result: dict[str, dict[str, int]] = {}
        for code, deck in decks.items():
            query = f'deck:"{query_value(deck)}" note:{NOTE_TYPE_NAME}'
            note_ids = collection.find_notes(query)
            result[code] = {
                "today": sum(note_id >= today_cutoff for note_id in note_ids),
                "last_7_days": sum(note_id >= week_cutoff for note_id in note_ids),
                "all_time": len(note_ids),
            }
        return result

    async def status(self) -> SyncState:
        """Return sync state, including durable collection changes after a restart."""
        required = SyncCollectionResponse.NO_CHANGES
        if self.settings.anki_sync:
            try:
                async with self._lock:
                    required = await _to_thread_uncancellable(self._sync_status_blocking)
            except Exception as exc:  # noqa: BLE001 - status still reports its cached state.
                logger.warning("could not read Anki sync status: %s", exc)
                required = (
                    SyncCollectionResponse.NORMAL_SYNC
                    if self._synced_generation < self._sync_generation
                    else SyncCollectionResponse.NO_CHANGES
                )
        full_sync_required = required in (
            SyncCollectionResponse.FULL_SYNC,
            SyncCollectionResponse.FULL_DOWNLOAD,
            SyncCollectionResponse.FULL_UPLOAD,
        )
        return SyncState(
            enabled=self.settings.anki_sync,
            last_result=self._last_sync_result,
            last_sync_at=self._last_sync_wall,
            unsynced_changes=required != SyncCollectionResponse.NO_CHANGES,
            full_sync_required=full_sync_required
            or bool(self.sync_error and "one-way full sync" in self.sync_error),
        )

    def _sync_status_blocking(self) -> int:
        collection = self._require_collection()
        auth = self._get_auth(collection)
        response = self.sync_backend.sync_status(collection, auth)
        return response.required

    async def _sync_with_auth_retry(self, *, bootstrap: bool) -> None:
        try:
            await _to_thread_uncancellable(self._sync_blocking, bootstrap)
        except SyncError as exc:
            if exc.kind != SyncErrorKind.AUTH:
                raise
            self._auth = None
            self.auth_path.unlink(missing_ok=True)
            await _to_thread_uncancellable(self._sync_blocking, bootstrap)

    def _sync_blocking(self, bootstrap: bool) -> None:
        collection = self._require_collection()
        auth = self._get_auth(collection)
        output = self.sync_backend.sync_collection(collection, auth)
        auth = follow_endpoint(auth, output.new_endpoint)
        self._auth = auth
        save_auth(self.settings, auth)
        required = output.required
        if bootstrap:
            if required in (
                SyncCollectionResponse.FULL_DOWNLOAD,
                SyncCollectionResponse.FULL_SYNC,
            ):
                self.sync_backend.full_download(collection, auth, output.server_media_usn)
            elif required == SyncCollectionResponse.FULL_UPLOAD:
                raise FullSyncRequiredError
        elif required in (
            SyncCollectionResponse.FULL_SYNC,
            SyncCollectionResponse.FULL_DOWNLOAD,
            SyncCollectionResponse.FULL_UPLOAD,
        ):
            raise FullSyncRequiredError

    def _get_auth(self, collection: Collection) -> SyncAuth:
        if self._auth is None:
            self._auth = resolve_auth(collection, self.settings, self.sync_backend)
        return self._auth

    def _add_note_blocking(
        self,
        note_data: Note,
        deck: str,
        audio_path: Path | None,
    ) -> Added:
        collection = self._require_collection()
        model = ensure_note_type(collection)
        deck_id = collection.decks.id(deck)
        if deck_id is None:
            raise AnkiError(f"could not create Anki deck {deck!r}")
        media_filename = add_media(collection, note_data.word, audio_path)
        note = collection.new_note(model)
        note.fields = ordered_fields(card_fields(note_data, media_filename))
        collection.add_note(note, deck_id)
        return Added(note.id, media_filename, created_kinds(model, note))

    def _replace_note_blocking(
        self,
        note_id: int,
        note_data: Note,
        deck: str,
        audio_path: Path | None,
        old_media_filename: str | None,
    ) -> Added:
        collection = self._require_collection()
        model = ensure_note_type(collection)
        deck_id = collection.decks.id(deck)
        if deck_id is None:
            raise AnkiError(f"could not create Anki deck {deck!r}")
        media_filename = None
        undo_entry = collection.add_custom_undo_entry("Replace EchoWords note")
        try:
            # The product contract deliberately resets note/card identity and review
            # scheduling. Group delete + add in Anki's own undo transaction so an
            # add failure restores the old note, cards and scheduling exactly.
            collection.remove_notes([NoteId(note_id)])
            media_filename = add_media(collection, note_data.word, audio_path)
            note = collection.new_note(model)
            note.fields = ordered_fields(card_fields(note_data, media_filename))
            _wait_past_millisecond(note_id)
            collection.add_note(note, deck_id)
            collection.merge_undo_entries(undo_entry)
        except Exception:
            _rollback_note_replacement(
                collection,
                undo_entry,
                media_filename,
                old_media_filename,
            )
            raise
        if old_media_filename and old_media_filename != media_filename:
            trash_orphaned_media(collection, old_media_filename)
        return Added(note.id, media_filename, created_kinds(model, note))

    def _require_collection(self) -> Collection:
        if self.collection is None:
            raise RuntimeError("Anki collection is not open")
        return self.collection

    def _check_sync_credentials(self) -> None:
        check_sync_credentials(self.settings)


def _wait_past_millisecond(note_id: int) -> None:
    """Anki mints a note id from the millisecond clock, so a replacement that lands inside
    the same millisecond would resurrect the id it has just written to the graves table."""
    deadline = time.monotonic() + 0.1
    while int(time.time() * 1000) <= note_id and time.monotonic() < deadline:
        time.sleep(0.001)


def _rollback_note_replacement(
    collection: Collection,
    undo_entry: int,
    media_filename: str | None,
    old_media_filename: str | None,
) -> None:
    try:
        collection.merge_undo_entries(undo_entry)
        collection.undo()
    except Exception as exc:
        raise AnkiError(
            "replacement failed and the old Anki note could not be restored",
        ) from exc
    if media_filename and media_filename != old_media_filename:
        try:
            if media_is_orphaned(collection, media_filename):
                collection.media.trash_files([media_filename])
        except Exception as exc:  # noqa: BLE001 - the note rollback already succeeded.
            logger.warning("could not trash rolled-back Anki media %r: %s", media_filename, exc)


async def _to_thread_uncancellable[T](function: Callable[..., T], *args: object) -> T:
    """Let a blocking pylib call finish before cancellation closes its collection."""
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise
