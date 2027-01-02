"""One real server and one real browser: the app end to end, with the LLM faked.

The browser loads the built PWA from a uvicorn running the real application, so the
event stream, the pipeline, the Anki store and the rendering are all the shipped ones.
Only the LLM boundary is a fake, because a failure worth a regression test — a lost
race, a budget miss, a refused judgement — is one no provider can be asked for.
"""

import asyncio
import contextlib
import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
import uvicorn
from fakes import FakeBroker
from playwright.sync_api import Page

from echo_words.api import create_app
from echo_words.config import Settings
from echo_words.dictionary import Dictionary, Recovery
from echo_words.speller import Speller

REPO_ROOT = Path(__file__).resolve().parents[1]
BUILT_PWA = REPO_ROOT / "_static"
STARTUP_TIMEOUT_SECONDS = 20.0
GATE_TIMEOUT_SECONDS = 20.0


class Gate:
    """A point in a faked answer that the test opens by hand, so what the browser is
    asserted to be showing is held there rather than raced against a clock."""

    def __init__(self) -> None:
        self._opened = threading.Event()

    async def wait(self) -> None:
        loop = asyncio.get_running_loop()
        if not await loop.run_in_executor(None, self._opened.wait, GATE_TIMEOUT_SECONDS):
            raise TimeoutError("the test never opened the gate this answer waits on")

    def open(self) -> None:
        self._opened.set()


@dataclass
class LiveApp:
    """The running app: where the browser reaches it, and the fake it answers from."""

    url: str
    broker: FakeBroker
    settings: Settings


def _no_lookups(
    monkeypatch: pytest.MonkeyPatch,
    audio: object = None,
    dictionary: object = None,
    choices: object = None,
    usage: object = None,
    wikimedia: object = None,
) -> None:
    """Silence the boundaries an answer touches on its way to the page. All reach the
    network, and none is what most of these tests are about — a test that is about a
    recording or a reference hands its own in."""

    async def nothing(*_args: object, **_kwargs: object) -> None:
        return None

    async def recover(word, language):
        result = await choices(word, language) if choices else []
        return result if isinstance(result, Recovery) else Recovery(result)

    class WikimediaFake(Dictionary):
        async def _get(self, wiki, params):
            return await wikimedia(wiki, params)

    # Every limit on a lookup is one a loaded machine cannot miss, also in a test's own reader.
    monkeypatch.setattr("echo_words.dictionary.TITLES_SECONDS", 10)
    monkeypatch.setattr("echo_words.dictionary.ARTICLES_SECONDS", 10)
    if wikimedia:
        # The app's own lookup and speller, not a fake of them.
        monkeypatch.setattr("echo_words.api.Dictionary", partial(WikimediaFake, budget=10))
        monkeypatch.setattr("echo_words.api.Speller", partial(Speller, limit=10))
    else:
        fake = SimpleNamespace(recover=recover)
        monkeypatch.setattr("echo_words.api.Dictionary", lambda **_: fake)
    monkeypatch.setattr("echo_words.api.fetch_pronunciation", audio or nothing)
    monkeypatch.setattr(
        "echo_words.api.Wiktionary",
        lambda: SimpleNamespace(documents=dictionary or nothing),
    )
    monkeypatch.setattr(
        "echo_words.api.Wikipedia",
        lambda: SimpleNamespace(usage=usage or nothing),
    )


def _wired_broker(script: dict, box: list[FakeBroker]) -> type[FakeBroker]:
    class ScriptedBroker(FakeBroker):
        def __init__(self, home=None, direct=(), *, secrets=None) -> None:
            super().__init__(home=home, direct=direct, secrets=secrets, **script)
            box.append(self)

    return ScriptedBroker


@contextlib.contextmanager
def live_app(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    *,
    static_build: Path = BUILT_PWA,
    audio: object = None,
    dictionary: object = None,
    choices: object = None,
    usage: object = None,
    wikimedia: object = None,
    port: int = 0,
    **script: object,
) -> Iterator[LiveApp]:
    """Serve the real app on a loopback port until the block ends. A second block on
    the first one's port is a restart: same origin, so the page keeps its storage."""
    if not (BUILT_PWA / "index.html").exists():
        pytest.fail(f"{BUILT_PWA}/index.html is missing — run `uv run inv build-static`")
    box: list[FakeBroker] = []
    monkeypatch.setattr("llmbroker.AsyncBroker", _wired_broker(script, box))
    _no_lookups(monkeypatch, audio, dictionary, choices, usage, wikimedia)
    served = Settings(**{**settings.model_dump(), "static_dir": static_build})
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(served),
            host="127.0.0.1",
            port=port,
            log_level="warning",
            # The browser holds the event stream open for as long as its page lives, and
            # a graceful shutdown would wait for it: the page outlives this block.
            timeout_graceful_shutdown=1,
        ),
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = threading.Event()
        for _ in range(int(STARTUP_TIMEOUT_SECONDS * 20)):
            if server.started:
                break
            deadline.wait(0.05)
        else:
            raise TimeoutError("the app under test never finished starting")
        port = server.servers[0].sockets[0].getsockname()[1]
        yield LiveApp(url=f"http://127.0.0.1:{port}", broker=box[0], settings=served)
    finally:
        server.should_exit = True
        thread.join(timeout=STARTUP_TIMEOUT_SECONDS)


WORD = "Schlüssel"


def answer(
    article: str,
    word: str = WORD,
    relation: str = "same",
    citation: str = "",
    suggestion: str = "",
) -> str:
    """One pool answer in the shape the prompt asks for: an article, then its card."""
    card = {
        "kind": "unit",
        "word": word,
        "word_relation": relation,
        "suggestion": word if relation == "typo" else suggestion,
        "meanings": [
            {
                **({"citation": citation} if citation else {}),
                "label": "",
                "translations": ["ключ"],
                "examples": [
                    {
                        "text": f"Use {word} now.",
                        "translation": "Перевод.",
                        "highlighted": f"Use <b>{word}</b> now.",
                        "gapped": "Use ___ now.",
                    },
                ],
            },
        ],
        "segments": [],
    }
    return f"{article}===CARD==={json.dumps(card, ensure_ascii=False)}"


def unreadable(article: str, word: str = WORD) -> str:
    """An answer whose article reads well and whose payload the parser refuses. The
    shape is production's commonest: a meaning left with no usable example, which
    empties the meaning, which empties the answer."""
    payload = json.loads(answer("", word).split("===CARD===", 1)[1])
    payload["meanings"][0]["examples"] = []
    return f"{article}===CARD==={json.dumps(payload, ensure_ascii=False)}"


def wait_for_server_entry(page: Page, url: str, reached: Callable[[dict], bool]) -> None:
    """Wait until the server's own newest entry is as asked. A read of what it holds,
    made beside the page, so it holds while the page itself is not listening."""
    deadline = time.monotonic() + GATE_TIMEOUT_SECONDS
    while not reached(page.request.get(f"{url}/api/words/recent").json()[0]):
        if time.monotonic() > deadline:
            raise TimeoutError("the server never brought the entry to the awaited state")
        page.wait_for_timeout(50)


def submit(page: Page, url: str, word: str = WORD) -> None:
    page.goto(url)
    page.locator("#word").fill(word)
    page.get_by_role("button", name="Analyse").click()
