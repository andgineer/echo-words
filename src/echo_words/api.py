"""The FastAPI application: health, the languages table, word submission, and the built PWA."""

import asyncio
import json
import logging
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime
from functools import partial
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from echo_words import __version__
from echo_words.anki_store import AnkiStore
from echo_words.audio import (
    fetch_pronunciation,
    is_audio_filename,
    prepare_configured_voices,
)
from echo_words.backend import Cascade, PaidRefusedError
from echo_words.broker import BackendError, create_broker
from echo_words.card import AnswerKind
from echo_words.config import Settings
from echo_words.config import settings as default_settings
from echo_words.events import EventHub
from echo_words.follow_up import (
    MAX_QUESTION_CHARS,
    FollowUpRefusedError,
    ReplyEvent,
    ReplyPump,
    follow_up_material,
    follow_up_prompt,
    reply_events,
)
from echo_words.history import Entry
from echo_words.i18n import message, pick_locale
from echo_words.jobs import DetailSubject
from echo_words.language_catalog import CATALOG, catalog_language_named
from echo_words.languages import (
    MAX_CONTEXT_LENGTH,
    MAX_TEXT_LENGTH,
    Language,
    LanguageValidationError,
    load_languages,
    normalize_submission,
    plain_text,
    plain_unit,
    sanitize_context,
    save_languages,
    script_route,
    split_words,
    unit_context,
    unknown_language_hint,
    validate_text,
    validate_word,
    validated_language,
)
from echo_words.lexicon import Wikipedia, Wiktionary
from echo_words.logs import configure_logging
from echo_words.pipeline import WordPipeline
from echo_words.prompt import MAX_COMPLETE_ANSWER_CHARS, Chip, Exchange
from echo_words.voices import installable_piper_voices

# Transport guards only, kept far above the real limits so that the short
# localized hints stay the rejection a user actually meets.
_MAX_WORD_INPUT = MAX_TEXT_LENGTH * 4
_MAX_CONTEXT_INPUT = MAX_CONTEXT_LENGTH * 4
_MAX_LANG_INPUT = 32
_MAX_FIELD_INPUT = 200
_MAX_ANSWER_INPUT = MAX_COMPLETE_ANSWER_CHARS * 4
_MAX_QUESTION_INPUT = MAX_QUESTION_CHARS * 20
_MAX_CHIPS_INPUT = 200
_MAX_EXCHANGES_INPUT = 200

logger = logging.getLogger(__name__)
SSE_KEEP_ALIVE_SECONDS = 15
SUBMISSION_RECEIPT_TTL_SECONDS = 7 * 24 * 60 * 60
SUBMISSION_RECEIPT_LIMIT = 4096
SubmissionFingerprint = tuple[str, str, bool, str, Literal["unit"] | None, str | None, bool]
Clock = Callable[[], float]
SubmissionReceipt = tuple[SubmissionFingerprint, str, float]


class SubmissionRegistry:
    """Bounded process-local receipts for idempotent offline resends."""

    def __init__(
        self,
        *,
        ttl_seconds: float = SUBMISSION_RECEIPT_TTL_SECONDS,
        max_entries: int = SUBMISSION_RECEIPT_LIMIT,
        clock: Clock = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0 or max_entries <= 0:
            raise ValueError("receipt TTL and limit must be positive")
        self._lock = asyncio.Lock()
        self._accepted: OrderedDict[UUID, SubmissionReceipt] = OrderedDict()
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._clock = clock

    def _expire(self, now: float) -> None:
        cutoff = now - self._ttl_seconds
        while self._accepted:
            _request_id, (_fingerprint, _entry_id, accepted_at) = next(
                iter(self._accepted.items()),
            )
            if accepted_at > cutoff:
                return
            self._accepted.popitem(last=False)

    async def accept(
        self,
        request_id: UUID | None,
        fingerprint: SubmissionFingerprint,
        enqueue: Callable[[], Awaitable[Entry]],
    ) -> str:
        if request_id is None:
            return (await enqueue()).entry_id
        async with self._lock:
            now = self._clock()
            self._expire(now)
            accepted = self._accepted.get(request_id)
            if accepted is not None:
                accepted_fingerprint, entry_id, _accepted_at = accepted
                if accepted_fingerprint != fingerprint:
                    raise ValueError("request_id was already used for another submission")
                return entry_id
            entry = await enqueue()
            while len(self._accepted) >= self._max_entries:
                self._accepted.popitem(last=False)
            self._accepted[request_id] = (fingerprint, entry.entry_id, self._clock())
            return entry.entry_id


def _report_voice_task(task: asyncio.Task[None]) -> None:
    try:
        task.result()
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001 - background provisioning cannot break the app.
        logger.exception("Piper voice provisioning failed unexpectedly")


def _provision_voices(app: FastAPI, settings: Settings, languages: list[Language]) -> None:
    """Download any missing Piper voice off the request, tracked so shutdown cancels it."""
    task = asyncio.create_task(
        prepare_configured_voices(languages, settings),
        name="echo-words-piper-voices",
    )
    app.state.voice_tasks.add(task)
    task.add_done_callback(app.state.voice_tasks.discard)
    task.add_done_callback(_report_voice_task)


async def _event_messages(events: EventHub) -> AsyncIterator[str]:
    async with events.subscribe() as subscriber:
        while True:
            try:
                event = await asyncio.wait_for(
                    subscriber.get(),
                    timeout=SSE_KEEP_ALIVE_SECONDS,
                )
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue
            if event.name == "_disconnect":
                return
            data = json.dumps(event.data, ensure_ascii=False, separators=(",", ":"))
            yield f"event: {event.name}\ndata: {data}\n\n"


async def _reply_messages(first: ReplyEvent, reply: ReplyPump) -> AsyncIterator[str]:
    try:
        event: ReplyEvent | None = first
        while event is not None:
            data = json.dumps(event.data, ensure_ascii=False, separators=(",", ":"))
            yield f"event: {event.name}\ndata: {data}\n\n"
            event = await reply.next()
    finally:
        await reply.aclose()


def _audio_response(settings: Settings, name: str) -> FileResponse:
    if not is_audio_filename(name):
        raise HTTPException(status_code=404, detail="audio not found")
    path = settings.data_dir / "audio" / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="audio not found")
    return FileResponse(path, media_type="audio/mpeg")


def _lifespan(settings: Settings):
    @asynccontextmanager
    async def manage(app: FastAPI) -> AsyncIterator[None]:
        app.state.languages = load_languages(settings.languages_config)
        app.state.anki = AnkiStore(settings)
        await app.state.anki.open()
        app.state.voice_tasks = set()
        _provision_voices(app, settings, list(app.state.languages.values()))
        app.state.cascade = None
        app.state.events = EventHub()
        broker = None
        try:
            broker = create_broker(settings, app.state.languages)
        except Exception as exc:  # noqa: BLE001
            logger.error("no LLM backend: %s: %s", type(exc).__name__, exc)
        else:
            app.state.cascade = Cascade(broker, settings)
        app.state.pipeline = WordPipeline(
            app.state.cascade,
            target_lang=settings.target_lang,
            languages=lambda: app.state.languages,
            events=app.state.events,
            anki=app.state.anki,
            audio=partial(fetch_pronunciation, settings=settings),
            dictionary=Wiktionary().documents,
            usage=Wikipedia().usage,
            audio_timeout=settings.audio_timeout,
            reverse_pool_models=settings.reverse_pool_models,
        )
        app.state.submissions = SubmissionRegistry()
        app.state.pipeline.start()
        try:
            yield
        finally:
            await app.state.pipeline.close()
            for task in list(app.state.voice_tasks):
                task.cancel()
            await app.state.anki.close()
            if broker is not None:
                await broker.aclose()

    return manage


class WordSubmission(BaseModel):
    word: str = Field(max_length=_MAX_WORD_INPUT)
    lang: str = Field(max_length=_MAX_LANG_INPUT)
    lookup_only: bool = False
    # Only a chip may force the unit branch; ordinary submissions leave it undecided.
    shape: Literal["unit"] | None = None
    context: str = Field(default="", max_length=_MAX_CONTEXT_INPUT)
    request_id: UUID | None = None


class DetailRequest(BaseModel):
    lang: str = Field(max_length=_MAX_LANG_INPUT)
    word: str = Field(max_length=_MAX_WORD_INPUT)
    context: str = Field(default="", max_length=_MAX_CONTEXT_INPUT)
    shape: AnswerKind = "unit"


class FollowUpChip(BaseModel):
    label: str = Field(max_length=_MAX_WORD_INPUT)
    note: str = Field(default="", max_length=_MAX_WORD_INPUT)


class FollowUpExchange(BaseModel):
    question: str = Field(max_length=_MAX_WORD_INPUT)
    answer: str = Field(max_length=_MAX_ANSWER_INPUT)


class FollowUpQuestion(BaseModel):
    shape: AnswerKind = "unit"
    lang: str = Field(max_length=_MAX_LANG_INPUT)
    word: str = Field(max_length=_MAX_WORD_INPUT)
    analysed_as: str = Field(default="", max_length=_MAX_WORD_INPUT)
    context: str = Field(default="", max_length=_MAX_CONTEXT_INPUT)
    analysis: str = Field(max_length=_MAX_ANSWER_INPUT)
    chips: list[FollowUpChip] = Field(default_factory=list, max_length=_MAX_CHIPS_INPUT)
    detail: str = Field(default="", max_length=_MAX_ANSWER_INPUT)
    exchanges: list[FollowUpExchange] = Field(
        default_factory=list,
        max_length=_MAX_EXCHANGES_INPUT,
    )
    question: str = Field(max_length=_MAX_QUESTION_INPUT)


class SubmissionAccepted(BaseModel):
    entry_id: str
    # What the submission became: the `?` shortcut and the normalization are the
    # server's, so the page has nothing to mirror while it waits for the answer.
    word: str
    lookup_only: bool
    # The submission is read as the target language before anything else: because the
    # reader asked with `!`, or because the tab's language does not write its alphabet.
    reverse: Literal["forced", "script"] | None = None


class LanguageOption(BaseModel):
    code: str
    name: str


class LanguageConfig(BaseModel):
    """One language as the editor reads and writes it.

    `name`, `script`, `api_model` and `prompt_hints` are absent on purpose and refused
    rather than ignored. The name and the script are the language directory's — one is
    what the prompt calls the source language, the other the alphabet its answers are
    tested against; the other two reach machinery the editor can neither show nor check
    (`languages.FILE_ONLY_FIELDS`).
    """

    model_config = ConfigDict(extra="forbid")

    deck: str = Field(max_length=_MAX_FIELD_INPUT)
    recordings: str | None = Field(default=None, max_length=_MAX_FIELD_INPUT)
    tts: str | None = Field(default=None, max_length=_MAX_FIELD_INPUT)
    tts_voice: str | None = Field(default=None, max_length=_MAX_FIELD_INPUT)
    edge_tts_voice: str | None = Field(default=None, max_length=_MAX_FIELD_INPUT)


def create_app(settings: Settings | None = None) -> FastAPI:  # noqa: C901, PLR0915
    configure_logging()
    settings = settings or default_settings
    app = FastAPI(title="echo-words", version=__version__, lifespan=_lifespan(settings))
    # Every write reads the whole table, changes one entry and writes it back, so two
    # of them at once would lose one of the changes.
    app.state.languages_lock = asyncio.Lock()

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/languages")
    async def languages(request: Request) -> list[LanguageOption]:
        return [
            LanguageOption(code=language.code, name=language.name)
            for language in request.app.state.languages.values()
        ]

    @app.get("/api/languages/catalog")
    async def languages_catalog() -> list[dict[str, object]]:
        return [
            {
                **asdict(entry),
                "deck": entry.deck,
                "piper_voices": installable_piper_voices(entry.code),
            }
            for entry in CATALOG
        ]

    @app.get("/api/languages/config")
    async def languages_config(request: Request) -> list[dict[str, object]]:
        return [asdict(language) for language in request.app.state.languages.values()]

    @app.put("/api/languages/{code}")
    async def save_language(
        request: Request,
        code: str,
        submission: LanguageConfig,
    ) -> dict[str, object]:
        locale = pick_locale(request.headers.get("accept-language"))
        async with app.state.languages_lock:
            table = dict(request.app.state.languages)
            try:
                language = validated_language(
                    code,
                    submission.model_dump(),
                    table.get(code),
                    locale,
                )
            except LanguageValidationError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            table[code] = language
            save_languages(settings.languages_config, table)
            _reload_languages(request.app, settings, [language])
        return {"code": code, "name": language.name}

    @app.delete("/api/languages/{code}")
    async def remove_language(request: Request, code: str) -> dict[str, object]:
        locale = pick_locale(request.headers.get("accept-language"))
        async with app.state.languages_lock:
            table = dict(request.app.state.languages)
            _resolve_language(table, code, locale)
            if len(table) == 1:
                raise HTTPException(status_code=409, detail=message("language.last", locale))
            # The cards are the reader's: removing a language never touches its deck.
            del table[code]
            save_languages(settings.languages_config, table)
            _reload_languages(request.app, settings, [])
        return {"deleted": code}

    @app.get("/api/target")
    async def target_language() -> dict[str, str | None]:
        entry = catalog_language_named(settings.target_lang)
        return {"code": entry.code if entry is not None else None, "name": settings.target_lang}

    @app.post("/api/words")
    async def submit_word(request: Request, submission: WordSubmission) -> SubmissionAccepted:
        locale = pick_locale(request.headers.get("accept-language"))
        language = _resolve_language(request.app.state.languages, submission.lang, locale)
        word, lookup_only, forced = normalize_submission(submission.word, submission.lookup_only)
        # A chip's label comes from the app's own answer, so only typed input is ever
        # read for its language.
        typed = submission.shape is None
        intent = submission.shape
        if intent == "unit":
            word = plain_unit(word)
            hint = validate_word(word, language, locale, comma_between_words=True)
        else:
            word = plain_text(word)
            hint = validate_text(word, language, locale)
            if len(split_words(word)) == 1:
                word = plain_unit(word)
                intent = "unit"
                hint = validate_word(word, language, locale)
        route = script_route(word, language, settings.target_lang) if typed else None
        reverse: Literal["forced", "script"] | None = (
            "forced" if forced else "script" if route == "target" else None
        )
        if reverse is not None:
            # Read as the target language, which the tab's own rules say nothing about.
            hint = _reverse_hint(word, locale)
        if hint:
            raise HTTPException(status_code=400, detail=hint)
        context = sanitize_context(submission.context)
        if intent == "unit":
            context = unit_context(context, word, language)
        fingerprint = (language.code, word, lookup_only, context, intent, reverse, typed)
        try:
            entry_id = await request.app.state.submissions.accept(
                submission.request_id,
                fingerprint,
                partial(
                    request.app.state.pipeline.enqueue,
                    language,
                    word,
                    lookup_only,
                    intent=intent,
                    context=context,
                    reverse=reverse,
                    typed=typed,
                    shared_script=route == "shared",
                    # A chip sends a single word exactly as a typed one is queued, so
                    # only here is it still known which of the two this is.
                    offers_reverse=reverse is None and route == "shared" and intent == "unit",
                ),
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return SubmissionAccepted(
            entry_id=entry_id,
            word=word,
            lookup_only=lookup_only,
            reverse=reverse,
        )

    @app.get("/api/words/recent")
    async def recent_words(
        request: Request,
        limit: int = Query(default=20, ge=1, le=100),
    ) -> list[dict[str, object]]:
        return request.app.state.pipeline.recent(limit)

    @app.get("/api/words/{entry_id}")
    async def get_word(request: Request, entry_id: str) -> dict[str, object]:
        pipeline = request.app.state.pipeline
        entry = pipeline.history.get(entry_id)
        if entry is None:
            raise HTTPException(status_code=410, detail="request expired")
        return pipeline.public_entry(entry)

    @app.post("/api/words/{entry_id}/switch")
    async def switch_word(request: Request, entry_id: str) -> dict[str, object]:
        try:
            entry = await request.app.state.pipeline.controls.switch(entry_id)
        except KeyError as exc:
            raise HTTPException(status_code=410, detail="request expired") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"entry_id": entry.entry_id, "queued": True}

    @app.post("/api/words/{entry_id}/rebuild", response_model=None)
    async def rebuild_word(request: Request, entry_id: str) -> dict[str, object] | JSONResponse:
        locale = pick_locale(request.headers.get("accept-language"))
        try:
            entry = await request.app.state.pipeline.controls.rebuild(entry_id, locale=locale)
        except KeyError as exc:
            raise HTTPException(status_code=410, detail="request expired") from exc
        except PaidRefusedError as exc:
            return _paid_refused(exc)
        except BackendError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"entry_id": entry.entry_id, "queued": True}

    @app.post("/api/words/{entry_id}/detail", response_model=None)
    async def detail_word(
        request: Request,
        entry_id: str,
        subject: DetailRequest | None = None,
    ) -> dict[str, object] | JSONResponse:
        locale = pick_locale(request.headers.get("accept-language"))
        restored = None
        if subject is not None and subject.word.strip():
            restored = DetailSubject(
                _resolve_language(request.app.state.languages, subject.lang, locale),
                subject.word.strip(),
                sanitize_context(subject.context),
                subject.shape,
            )
        try:
            return await request.app.state.pipeline.detail.request(
                entry_id,
                locale=locale,
                restored=restored,
            )
        except KeyError as exc:
            raise HTTPException(status_code=410, detail="request expired") from exc
        except PaidRefusedError as exc:
            return _paid_refused(exc)
        except BackendError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/words/{entry_id}/ask")
    async def ask_about_word(
        request: Request,
        asked: FollowUpQuestion,
        entry_id: str = Path(max_length=64),
    ) -> Response:
        locale = pick_locale(request.headers.get("accept-language"))
        language = _resolve_language(request.app.state.languages, asked.lang, locale)
        material = follow_up_material(
            submitted=asked.word,
            question=asked.question,
            analysis_html=asked.analysis,
            analysed_as=asked.analysed_as,
            context=asked.context,
            chips=[Chip(chip.label, chip.note) for chip in asked.chips],
            detail_html=asked.detail,
            shape=asked.shape,
            exchanges=[Exchange(turn.question, turn.answer) for turn in asked.exchanges],
        )
        try:
            prompt = follow_up_prompt(language, settings.target_lang, material, locale=locale)
        except FollowUpRefusedError as exc:
            raise HTTPException(status_code=413 if exc.too_large else 400, detail=str(exc)) from exc
        cascade = request.app.state.cascade
        if cascade is None:
            raise HTTPException(status_code=503, detail=message("question.no_reply", locale))
        reply = ReplyPump(
            reply_events(cascade, prompt, language, trace_id=f"{entry_id}-ask", locale=locale),
        )
        try:
            first = await reply.next()
        except BaseException:
            await reply.aclose()
            raise
        if first is None or first.name == "error":
            await reply.aclose()
            if first is None:
                raise HTTPException(status_code=503, detail=message("question.no_reply", locale))
            return JSONResponse(status_code=503, content=first.data)
        return StreamingResponse(
            _reply_messages(first, reply),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/words/{entry_id}/delete-card")
    async def delete_word_card(request: Request, entry_id: str) -> dict[str, object]:
        locale = pick_locale(request.headers.get("accept-language"))
        try:
            word = await request.app.state.pipeline.controls.delete(entry_id, locale=locale)
        except KeyError as exc:
            raise HTTPException(status_code=410, detail="request expired") from exc
        except BackendError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"deleted": word}

    @app.get("/api/stats")
    async def stats(request: Request) -> dict[str, object]:
        languages = request.app.state.languages
        counts = await request.app.state.anki.note_counts(
            {code: language.deck for code, language in languages.items()},
        )
        return {
            "languages": {
                code: {
                    "name": language.name,
                    **counts[code],
                    **request.app.state.pipeline.counters(code),
                }
                for code, language in languages.items()
            },
            "session_counters_since": "startup",
        }

    @app.get("/api/status")
    async def status(request: Request) -> dict[str, object]:
        return await _status_payload(request, settings)

    @app.get("/api/events")
    async def event_stream(request: Request) -> StreamingResponse:
        return StreamingResponse(
            _event_messages(request.app.state.events),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/audio/{name}")
    async def pronunciation_audio(name: str) -> FileResponse:
        return _audio_response(settings, name)

    if settings.static_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(settings.static_dir), html=True), name="static")

    return app


def _reload_languages(app: FastAPI, settings: Settings, provision: list[Language]) -> None:
    """Re-read the table the write just produced, and fetch any new Piper voice.

    The broker is deliberately left alone: it builds its direct map from `api_model`
    at startup, and the editor cannot write that field, so no write can invalidate it.
    """
    app.state.languages = load_languages(settings.languages_config)
    if provision:
        _provision_voices(app, settings, provision)


def _reverse_hint(word: str, locale: str) -> str | None:
    if not plain_unit(word):
        return message("word.empty", locale)
    if len(word) > MAX_TEXT_LENGTH:
        return message("text.too_long", locale, limit=MAX_TEXT_LENGTH)
    return None


def _paid_refused(exc: PaidRefusedError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc), "reason": exc.reason})


def _resolve_language(languages: dict[str, Language], code: str, locale: str) -> Language:
    language = languages.get(code)
    if language is None:
        raise HTTPException(status_code=400, detail=unknown_language_hint(code, locale))
    return language


async def _status_payload(request: Request, settings: Settings) -> dict[str, object]:
    cascade = request.app.state.cascade
    languages = request.app.state.languages
    pool: dict[str, object]
    journal: dict[str, object] = {}
    if cascade is None:
        pool = {"available": False, "error": "no LLM backend"}
    else:
        try:
            snapshot = await cascade.broker.snapshot()
        except Exception as exc:  # noqa: BLE001 - status must surface a broken backend.
            pool = {"available": False, "error": f"{type(exc).__name__}: {exc}"}
        else:
            cascade.note_snapshot(snapshot)
            pool = {
                "available": True,
                "providers_usable": snapshot.providers_usable,
                "providers_total": snapshot.providers_total,
                "degraded": snapshot.degraded,
                "missing_keys": [_pending_key(value) for value in snapshot.missing_keys],
                "direct_missing_keys": [
                    _pending_key(value) for value in snapshot.direct_missing_keys
                ],
            }
        for code in languages:
            try:
                journal[code] = await cascade.broker.stats(
                    operation=f"{settings.llmbroker_operation}-{code}",
                )
            except Exception:  # noqa: BLE001 - memory status remains useful without a journal.
                journal[code] = {}
    language_status = {}
    for code, language in languages.items():
        alias = cascade.paid_alias(language) if cascade is not None else ""
        last = cascade.last_calls.get(code) if cascade is not None else None
        fallback = _journal_last(journal.get(code, {}))
        paid_refusal = cascade.paid_refusal(language) if cascade is not None else "no LLM backend"
        language_status[code] = {
            "name": language.name,
            "deck": language.deck,
            "paid_alias": alias or None,
            "paid_available_today": paid_refusal is None,
            "paid_refusal": None if paid_refusal is None else str(paid_refusal),
            "last_call": _call_record(last) if last is not None else fallback,
            "journal": _journal_counts(journal.get(code, {})),
        }
    sync = await request.app.state.anki.status()
    return {
        "pool": pool,
        "paid_calls": {
            "today": cascade.calls_today if cascade is not None else 0,
            "daily_cap": settings.api_daily_cap,
        },
        "languages": language_status,
        "anki": {
            **asdict(sync),
            "last_sync_at": sync.last_sync_at.isoformat() if sync.last_sync_at else None,
            "error": request.app.state.anki.sync_error,
        },
    }


def _pending_key(value: object) -> dict[str, object]:
    return {
        "api_key_ref": getattr(value, "api_key_ref", ""),
        "help": getattr(value, "help", ""),
        "entry_names": list(getattr(value, "entry_names", ())),
    }


def _call_record(value: object) -> dict[str, object]:
    at = getattr(value, "at", None)
    return {
        "model": getattr(value, "llm_name", None),
        "paid": getattr(value, "paid", False),
        "ok": getattr(value, "ok", False),
        "at": at.isoformat() if at is not None else None,
        "error": getattr(value, "error", None),
        "source": "memory",
    }


def _journal_last(stats: object) -> dict[str, object] | None:
    items = getattr(stats, "items", lambda: ())()
    latest = max(
        items,
        key=lambda item: _last_timestamp(item[1]),
        default=None,
    )
    if latest is None:
        return None
    model, value = latest
    at = getattr(value, "last_at", None)
    status = getattr(value, "last_status", None)
    return {
        "model": model,
        "paid": False,
        "ok": getattr(status, "value", status) == "ok",
        "at": at.isoformat() if at is not None else None,
        "error": None,
        "source": "journal",
    }


def _journal_counts(stats: object) -> dict[str, int]:
    return {
        model: getattr(value, "total", 0) for model, value in getattr(stats, "items", lambda: ())()
    }


def _last_timestamp(value: object) -> float:
    last_at = getattr(value, "last_at", None)
    return last_at.timestamp() if isinstance(last_at, datetime) else 0


app = create_app()
