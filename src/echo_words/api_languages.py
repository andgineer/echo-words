"""The languages table over HTTP: the selector, the directory and the editor."""

import asyncio
import logging
from dataclasses import asdict

from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from echo_words.audio import prepare_configured_voices
from echo_words.config import Settings
from echo_words.i18n import message, pick_locale
from echo_words.language_catalog import CATALOG, catalog_language_named
from echo_words.languages import (
    Language,
    LanguageValidationError,
    load_languages,
    save_languages,
    unknown_language_hint,
    validated_language,
)
from echo_words.speller import prepare_dictionaries
from echo_words.voices import installable_piper_voices

_MAX_FIELD_INPUT = 200

logger = logging.getLogger(__name__)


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


def languages_router(settings: Settings) -> APIRouter:
    router = APIRouter()

    @router.get("/api/languages")
    async def languages(request: Request) -> list[LanguageOption]:
        return [
            LanguageOption(code=language.code, name=language.name)
            for language in request.app.state.languages.values()
        ]

    @router.get("/api/languages/catalog")
    async def languages_catalog() -> list[dict[str, object]]:
        return [
            {
                **asdict(entry),
                "deck": entry.deck,
                "piper_voices": installable_piper_voices(entry.code),
            }
            for entry in CATALOG
        ]

    @router.get("/api/languages/config")
    async def languages_config(request: Request) -> list[dict[str, object]]:
        return [asdict(language) for language in request.app.state.languages.values()]

    @router.put("/api/languages/{code}")
    async def save_language(
        request: Request,
        code: str,
        submission: LanguageConfig,
    ) -> dict[str, object]:
        locale = pick_locale(request.headers.get("accept-language"))
        async with request.app.state.languages_lock:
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

    @router.delete("/api/languages/{code}")
    async def remove_language(request: Request, code: str) -> dict[str, object]:
        locale = pick_locale(request.headers.get("accept-language"))
        async with request.app.state.languages_lock:
            table = dict(request.app.state.languages)
            resolve_language(table, code, locale)
            if len(table) == 1:
                raise HTTPException(status_code=409, detail=message("language.last", locale))
            # The cards are the reader's: removing a language never touches its deck.
            del table[code]
            save_languages(settings.languages_config, table)
            _reload_languages(request.app, settings, [])
        return {"deleted": code}

    @router.get("/api/target")
    async def target_language() -> dict[str, str | None]:
        entry = catalog_language_named(settings.target_lang)
        return {"code": entry.code if entry is not None else None, "name": settings.target_lang}

    return router


def resolve_language(languages: dict[str, Language], code: str, locale: str) -> Language:
    language = languages.get(code)
    if language is None:
        raise HTTPException(status_code=400, detail=unknown_language_hint(code, locale))
    return language


def _report_provisioning(task: asyncio.Task[None]) -> None:
    try:
        task.result()
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001 - background provisioning cannot break the app.
        logger.exception("%s failed unexpectedly", task.get_name())


def provision(app: FastAPI, settings: Settings, languages: list[Language]) -> None:
    """Download missing voices and dictionaries off the request, tracked so shutdown cancels it."""
    for name, work in (
        ("Piper voice provisioning", prepare_configured_voices(languages, settings)),
        ("Dictionary provisioning", prepare_dictionaries(app.state.speller, languages)),
    ):
        task = asyncio.create_task(work, name=name)
        app.state.provision_tasks.add(task)
        task.add_done_callback(app.state.provision_tasks.discard)
        task.add_done_callback(_report_provisioning)


def _reload_languages(app: FastAPI, settings: Settings, changed: list[Language]) -> None:
    """Re-read the table the write just produced, and fetch any new voice and dictionary.

    The broker is deliberately left alone: it builds its direct map from `api_model`
    at startup, and the editor cannot write that field, so no write can invalidate it.
    """
    app.state.languages = load_languages(settings.languages_config)
    if changed:
        provision(app, settings, changed)
