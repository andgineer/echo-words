"""The FastAPI application: its startup and shutdown, its routers, and the built PWA."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from echo_words import __version__
from echo_words.anki_store import AnkiStore
from echo_words.api_languages import languages_router, provision
from echo_words.api_status import status_router
from echo_words.api_words import words_router
from echo_words.audio import fetch_pronunciation
from echo_words.broker import create_broker
from echo_words.cascade import Cascade
from echo_words.config import Settings
from echo_words.config import settings as default_settings
from echo_words.dictionary import Dictionary
from echo_words.events import EventHub
from echo_words.languages import load_languages
from echo_words.lexicon import Wikipedia, Wiktionary
from echo_words.logs import configure_logging
from echo_words.pipeline import WordPipeline
from echo_words.speller import Speller
from echo_words.submissions import SubmissionRegistry

logger = logging.getLogger(__name__)


def _lifespan(settings: Settings):
    @asynccontextmanager
    async def manage(app: FastAPI) -> AsyncIterator[None]:
        app.state.languages = load_languages(settings.languages_config)
        app.state.anki = AnkiStore(settings)
        await app.state.anki.open()
        app.state.speller = Speller(settings.data_dir / "spelling")
        app.state.provision_tasks = set()
        provision(app, settings, list(app.state.languages.values()))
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
            choices=Dictionary(guess=app.state.speller.suggest).recover,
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
            for task in list(app.state.provision_tasks):
                task.cancel()
            await app.state.anki.close()
            if broker is not None:
                await broker.aclose()

    return manage


def create_app(settings: Settings | None = None) -> FastAPI:
    configure_logging()
    settings = settings or default_settings
    app = FastAPI(title="echo-words", version=__version__, lifespan=_lifespan(settings))
    # Every write reads the whole table, changes one entry and writes it back, so two
    # of them at once would lose one of the changes.
    app.state.languages_lock = asyncio.Lock()
    app.include_router(languages_router(settings))
    app.include_router(words_router(settings))
    app.include_router(status_router(settings))

    if settings.static_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(settings.static_dir), html=True), name="static")

    return app


app = create_app()
