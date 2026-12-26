"""Submitting words, reading and controlling their entries, and the live streams."""

import asyncio
import json
from collections.abc import AsyncIterator
from functools import partial
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from echo_words.api_languages import resolve_language
from echo_words.audio import is_audio_filename
from echo_words.backend import PaidRefusedError
from echo_words.broker import BackendError
from echo_words.card import AnswerKind
from echo_words.config import Settings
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
from echo_words.i18n import message, pick_locale
from echo_words.jobs import DetailSubject
from echo_words.languages import (
    MAX_CONTEXT_LENGTH,
    MAX_TEXT_LENGTH,
    normalize_submission,
    plain_text,
    plain_unit,
    sanitize_context,
    script_route,
    split_words,
    unit_context,
    validate_text,
    validate_word,
)
from echo_words.prompt import MAX_COMPLETE_ANSWER_CHARS, Chip, Exchange

# Transport guards only, kept far above the real limits so that the short
# localized hints stay the rejection a user actually meets.
_MAX_WORD_INPUT = MAX_TEXT_LENGTH * 4
_MAX_CONTEXT_INPUT = MAX_CONTEXT_LENGTH * 4
_MAX_LANG_INPUT = 32
_MAX_ANSWER_INPUT = MAX_COMPLETE_ANSWER_CHARS * 4
_MAX_QUESTION_INPUT = MAX_QUESTION_CHARS * 20
_MAX_CHIPS_INPUT = 200
_MAX_EXCHANGES_INPUT = 200

SSE_KEEP_ALIVE_SECONDS = 15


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


def words_router(settings: Settings) -> APIRouter:  # noqa: C901, PLR0915
    router = APIRouter()

    @router.post("/api/words")
    async def submit_word(request: Request, submission: WordSubmission) -> SubmissionAccepted:
        locale = pick_locale(request.headers.get("accept-language"))
        language = resolve_language(request.app.state.languages, submission.lang, locale)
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

    @router.get("/api/words/recent")
    async def recent_words(
        request: Request,
        limit: int = Query(default=20, ge=1, le=100),
    ) -> list[dict[str, object]]:
        return request.app.state.pipeline.recent(limit)

    @router.get("/api/words/{entry_id}")
    async def get_word(request: Request, entry_id: str) -> dict[str, object]:
        pipeline = request.app.state.pipeline
        entry = pipeline.history.get(entry_id)
        if entry is None:
            raise HTTPException(status_code=410, detail="request expired")
        return pipeline.public_entry(entry)

    @router.post("/api/words/{entry_id}/switch")
    async def switch_word(request: Request, entry_id: str) -> dict[str, object]:
        try:
            entry = await request.app.state.pipeline.controls.switch(entry_id)
        except KeyError as exc:
            raise HTTPException(status_code=410, detail="request expired") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"entry_id": entry.entry_id, "queued": True}

    @router.post("/api/words/{entry_id}/rebuild", response_model=None)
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

    @router.post("/api/words/{entry_id}/detail", response_model=None)
    async def detail_word(
        request: Request,
        entry_id: str,
        subject: DetailRequest | None = None,
    ) -> dict[str, object] | JSONResponse:
        locale = pick_locale(request.headers.get("accept-language"))
        restored = None
        if subject is not None and subject.word.strip():
            restored = DetailSubject(
                resolve_language(request.app.state.languages, subject.lang, locale),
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

    @router.post("/api/words/{entry_id}/ask")
    async def ask_about_word(
        request: Request,
        asked: FollowUpQuestion,
        entry_id: str = Path(max_length=64),
    ) -> Response:
        locale = pick_locale(request.headers.get("accept-language"))
        language = resolve_language(request.app.state.languages, asked.lang, locale)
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

    @router.post("/api/words/{entry_id}/delete-card")
    async def delete_word_card(request: Request, entry_id: str) -> dict[str, object]:
        locale = pick_locale(request.headers.get("accept-language"))
        try:
            word = await request.app.state.pipeline.controls.delete(entry_id, locale=locale)
        except KeyError as exc:
            raise HTTPException(status_code=410, detail="request expired") from exc
        except BackendError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"deleted": word}

    @router.get("/api/events")
    async def event_stream(request: Request) -> StreamingResponse:
        return StreamingResponse(
            _event_messages(request.app.state.events),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.get("/api/audio/{name}")
    async def pronunciation_audio(name: str) -> FileResponse:
        return _audio_response(settings, name)

    return router


def _reverse_hint(word: str, locale: str) -> str | None:
    if not plain_unit(word):
        return message("word.empty", locale)
    if len(word) > MAX_TEXT_LENGTH:
        return message("text.too_long", locale, limit=MAX_TEXT_LENGTH)
    return None


def _paid_refused(exc: PaidRefusedError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc), "reason": exc.reason})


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
