"""Fakes for the LLM boundary, for Anki, and the answers they are scripted with."""

import asyncio
import hashlib
import json
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from contextlib import aclosing
from pathlib import Path
from types import SimpleNamespace

import httpx
from anki.sync import SyncAuth
from anki.sync_pb2 import SyncCollectionResponse
from llmbroker import InvalidProviderResponseError, NoLLMAvailableError, StreamReplacementError

from echo_words import speller
from echo_words.card import Example, Meaning, Note
from echo_words.cascade import Cascade
from echo_words.config import Settings
from echo_words.events import Event
from echo_words.pipeline import WordPipeline
from echo_words.spelling_dictionaries import SpellingDictionary


class FakeHandle:
    """Stands in for llmbroker's ``StreamHandle``: deltas, identity, rating, close."""

    def __init__(
        self,
        deltas: Iterable[str] = (),
        *,
        error: Exception | None = None,
        llm_name: str | None = "pool-model",
        hold: "Callable[[], Awaitable[None]] | None" = None,
        hold_before: int | None = None,
        others: "Iterable[FakeResult | Exception]" = (),
        rating_error: BaseException | None = None,
    ) -> None:
        self.deltas = list(deltas)
        self.error = error
        self.hold = hold
        # Which delta the hold sits in front of; by default it follows the last one.
        self.hold_before = len(self.deltas) if hold_before is None else hold_before
        self.llm_name = llm_name
        self.closed = False
        self.scores: list[float] = []
        self.rating_error = rating_error
        self.delivered: list[str] = []
        self.settled = False
        # What this call can still answer with once the first answer is refused: the
        # lanes it raced, then the models it has not tried. Exhausted, it says so.
        self.others = list(others)
        self.another_calls = 0
        self._iterator = self._stream()

    def __aiter__(self) -> AsyncIterator[str]:
        return self._iterator

    async def _stream(self) -> AsyncIterator[str]:
        for index, delta in enumerate([*self.deltas, None]):
            if self.hold is not None and index == self.hold_before:
                # Answers the test drives from outside the app stop here, so an assertion
                # about what the page is showing is not a race against the provider.
                await self.hold()
            if delta is None:
                break
            self.delivered.append(delta)
            yield delta
        if self.error is not None:
            raise self.error
        if not self.delivered:
            raise InvalidProviderResponseError(
                "the provider returned no text",
                model=self.llm_name or "unknown",
            )
        self.settled = True

    async def aclose(self) -> None:
        await self._iterator.aclose()
        self.closed = True

    async def another(self) -> "FakeResult | None":
        self.another_calls += 1
        if not self.others:
            return None
        other = self.others.pop(0)
        if isinstance(other, Exception):
            raise other
        return other

    async def record_quality(self, score: float) -> None:
        if not self.settled:
            raise ValueError("a streamed call becomes rateable only after its answer ends")
        if self.rating_error is not None:
            raise self.rating_error
        self.scores.append(score)


class FakeResult:
    """A completed pool answer whose rating belongs to the scripted attempt."""

    def __init__(self, text: str, handle: FakeHandle) -> None:
        self.text = text
        self.llm_name = handle.llm_name or "unknown"
        self._handle = handle

    @property
    def scores(self) -> list[float]:
        return self._handle.scores

    async def record_quality(self, score: float) -> None:
        await self._handle.record_quality(score)


def another_answer(
    text: str,
    *,
    llm_name: str = "pool-other",
    rating_error: BaseException | None = None,
) -> FakeResult:
    """A complete answer ``another()`` hands back: a lane of this same call that lost
    the race and kept what it had written."""
    handle = FakeHandle([text], llm_name=llm_name, rating_error=rating_error)
    # It answered in full, which is what makes it rateable.
    handle.settled = True
    return FakeResult(text, handle)


def lost_the_race(
    text: str,
    *,
    winner: str,
    streamed: str,
    rating_error: BaseException | None = None,
) -> StreamReplacementError:
    """What a raced stream raises when another lane finished the whole answer first."""
    handle = FakeHandle([text], llm_name=winner, rating_error=rating_error)
    # The lane that won has answered, which is what makes the replacement rateable.
    handle.settled = True
    return StreamReplacementError(
        f"{streamed} lost to {winner}",
        replacement=FakeResult(text, handle),
        streamed_llm_name=streamed,
    )


class FakeDirectClient:
    """Stands in for llmbroker's ``AsyncDirectClient``: one named paid model."""

    def __init__(
        self,
        deltas: Iterable[str] = ("paid ", "answer"),
        *,
        error=None,
        replies: Iterable[FakeHandle] | None = None,
        hold: "Callable[[], Awaitable[None]] | None" = None,
    ) -> None:
        self.deltas = list(deltas)
        self.error = error
        self.hold = hold
        self.replies = list(replies) if replies is not None else None
        self.closed = False
        self.calls: list[dict] = []

    async def stream(
        self,
        prompt: str,
        *,
        timeout: float | None = None,
        params: Mapping[str, object] | None = None,
    ) -> AsyncIterator[str]:
        self.calls.append({"prompt": prompt, "timeout": timeout, "params": params})
        if self.replies is not None:
            async with aclosing(self.replies.pop(0)) as reply:
                async for delta in reply:
                    yield delta
            return
        produced = False
        for delta in self.deltas:
            produced = True
            yield delta
        if self.hold is not None:
            await self.hold()
        if self.error is not None:
            raise self.error
        if not produced:
            raise InvalidProviderResponseError("the provider returned no text", model="direct")

    async def aclose(self) -> None:
        self.closed = True


ATTESTATION_MARK = "You judge whether a wording is actually used"
VOUCHED_ANSWER = '{"used": true, "where": "everyday"}'


class FakeBroker:
    """Stands in for the one ``AsyncBroker``: hands out prepared handles and clients."""

    def __init__(
        self,
        home=None,
        direct: Iterable[str] = (),
        *,
        secrets: object = None,
        handles: Iterable[FakeHandle] = (),
        client: FakeDirectClient | None = None,
        direct_error: Exception | None = None,
        snapshot: object | None = None,
        stats: dict[str, object] | None = None,
        attestation: str = VOUCHED_ANSWER,
        attestations: Iterable[str] = (),
    ) -> None:
        self.home = home
        self.direct_aliases = list(direct)
        self.handles = list(handles)
        self.client = client
        self.direct_error = direct_error
        self.ask_calls: list[dict] = []
        self.stream_calls: list[dict] = []
        self.attestation_calls: list[str] = []
        self.attestation = attestation
        # Judgements answered in the order they are asked, before the standing one: a
        # test that refuses one word and vouches for the next scripts both here.
        self.attestations = list(attestations)
        self.direct_calls: list[str] = []
        self.closed = False
        self.snapshot_calls = 0
        self.snapshot_value = snapshot or SimpleNamespace(
            providers_usable=0,
            providers_total=0,
            degraded=False,
            missing_keys=(),
            direct_missing_keys=(),
        )
        self.stats_values = stats or {}

    async def ask(
        self,
        prompt: str,
        *,
        operation: str | None = None,
        trace_id: str | None = None,
        wait: float | None = None,
        fastest_of: int | None = None,
    ) -> FakeResult:
        self.ask_calls.append(
            {
                "prompt": prompt,
                "operation": operation,
                "trace_id": trace_id,
                "wait": wait,
                "fastest_of": fastest_of,
            },
        )
        if ATTESTATION_MARK in prompt:
            # Answered off the prepared handles and in any order: it runs in parallel
            # with the article, so a test cannot script it by position.
            self.attestation_calls.append(prompt)
            handle = FakeHandle([self._judgement()])
        else:
            if not self.handles:
                raise AssertionError(
                    "the pool was asked for one answer more than the test prepared"
                )
            handle = self.handles.pop(0)
        try:
            chunks = [delta async for delta in handle]
        finally:
            await handle.aclose()
        return FakeResult("".join(chunks), handle)

    def stream(
        self,
        prompt: str,
        *,
        operation: str | None = None,
        trace_id: str | None = None,
        wait: float | None = None,
        fastest_of: int | None = None,
    ) -> FakeHandle:
        self.stream_calls.append(
            {
                "prompt": prompt,
                "operation": operation,
                "trace_id": trace_id,
                "wait": wait,
                "fastest_of": fastest_of,
            },
        )
        if ATTESTATION_MARK in prompt:
            self.attestation_calls.append(prompt)
            return FakeHandle([self._judgement()])
        if not self.handles:
            raise AssertionError("the pool was asked for one stream more than the test prepared")
        return self.handles.pop(0)

    def _judgement(self) -> str:
        return self.attestations.pop(0) if self.attestations else self.attestation

    async def direct(self, alias: str) -> FakeDirectClient:
        self.direct_calls.append(alias)
        if self.direct_error is not None:
            raise self.direct_error
        if self.client is None:
            self.client = FakeDirectClient()
        return self.client

    async def aclose(self) -> None:
        self.closed = True

    async def snapshot(self):
        self.snapshot_calls += 1
        return self.snapshot_value

    async def stats(self, *, operation=None, **_kwargs):
        return self.stats_values.get(operation, {})


def fake_cascade(settings: Settings, **broker: object) -> Cascade:
    """A cascade over a ``FakeBroker``, which the test reaches as ``cascade.broker``."""
    return Cascade(FakeBroker(**broker), settings)


POOL_MISSED = NoLLMAvailableError("pool exhausted", reason="timeout")


class Completion:
    def __init__(
        self,
        deltas: Iterable[str],
        *,
        error: Exception | None = None,
        gate: asyncio.Event | None = None,
        started: asyncio.Event | None = None,
        reset_after: int | None = None,
        gate_after: int | None = None,
    ) -> None:
        self.deltas = list(deltas)
        self.error = error
        self.gate = gate
        self.started = started
        self.reset_after = reset_after
        self.gate_after = gate_after
        self.on_reset = None
        self.closed = False
        self.scores: list[float] = []

    def __aiter__(self) -> AsyncIterator[str]:
        return self.stream()

    async def stream(self) -> AsyncIterator[str]:
        if self.started is not None:
            self.started.set()
        for index, delta in enumerate(self.deltas, start=1):
            yield delta
            if index == self.reset_after:
                await self.on_reset()
            if self.gate is not None and index == self.gate_after:
                await self.gate.wait()
        if self.gate is not None and self.gate_after is None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error

    async def aclose(self) -> None:
        self.closed = True

    async def record_quality(self, score: float) -> None:
        self.scores.append(score)


class ScriptedCascade:
    """Answers played in the order they are asked for, with none of the cascade's rules:
    what depends on reaching the paid model is tested over the real ``Cascade``."""

    def __init__(
        self,
        completions: Iterable[Completion],
        *,
        attestations: Iterable[str] = (),
    ) -> None:
        self.completions = list(completions)
        # The parallel attestation call is answered from its own script, so a test that
        # cares about the article does not have to know the topology of the pipeline.
        self.attestations = list(attestations)
        self.attested: list[str] = []
        self.reported: list[bool] = []
        self.calls: list[str] = []
        self.prompts: list[str] = []
        self.trace_ids: list[str | None] = []
        self.active = 0
        self.max_active = 0
        self.usable_checks: list[object] = []

    def stream_completion(
        self,
        prompt,
        language,
        *,
        trace_id=None,
        on_reset=None,
        usable=None,
        hand_over=None,
        pool_only=False,
        reported=True,
    ):
        self.reported.append(reported)
        if ATTESTATION_MARK in prompt:
            self.attested.append(prompt)
            answer = self.attestations.pop(0) if self.attestations else VOUCHED_ANSWER
            # A scripted Completion is used as it is, so a test can make the judgement
            # land late — the case where reading it once would call it absent.
            return answer if isinstance(answer, Completion) else Completion([answer])
        self.calls.append(language.code)
        self.prompts.append(prompt)
        self.trace_ids.append(trace_id)
        self.usable_checks.append(usable)
        completion = self.completions.pop(0)
        completion.on_reset = on_reset
        original = completion.stream

        async def tracked():
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            try:
                async for delta in original():
                    yield delta
            finally:
                self.active -= 1

        completion.stream = tracked
        return completion

    def stream_paid(self, prompt, language, *, trace_id=None, detail=False):
        return self.stream_completion(prompt, language, trace_id=trace_id)

    async def refresh_paid_availability(self, _language, *, detail=False):
        return None


def drain(queue: asyncio.Queue[Event]) -> list[Event]:
    events = []
    while not queue.empty():
        events.append(queue.get_nowait())
    return events


class RecordingAnki:
    def __init__(self, result):
        self.result = result
        self.calls = []

    async def add_note(self, note, deck, audio_path=None):
        self.calls.append((note, deck, audio_path))
        return self.result

    async def remove_note(self, _note_id, _media_filename=None):
        return None


def example(word, *, translation="Перевод."):
    return {
        "text": f"Use {word} now.",
        "translation": translation,
        "highlighted": f"Use <b>{word}</b> now.",
        "gapped": "Use ___ now.",
    }


def valid_card(word, *, segments=None, context=None, word_relation="same"):
    meanings = None
    if context is not None:
        meanings = [
            {
                "label": "",
                "translations": ["перевод"],
                "examples": [
                    {
                        "text": context,
                        "translation": "Перевод.",
                        "highlighted": _highlighted_context(word, context),
                        "gapped": _gapped_context(word, context),
                    },
                ],
            },
        ]
    extra = (
        {
            "context_sense": 0,
            "context_translation": "Перевод.",
            # How the unit stands in this sentence: neither a separable verb nor a
            # past tense is its lemma, and only the answer knows which words it is.
            "context_surface": _context_surface(word, context),
        }
        if context is not None
        else {}
    )
    return card_with(
        word,
        meanings=meanings,
        segments=segments or [],
        word_relation=word_relation,
        **extra,
    )


def _context_surface(word, context):
    if word == "aufstehen":
        return "steht auf"
    return "gave up" if word == "give up" and "gave up" in context else word


def _highlighted_context(word, context):
    if "steht" in context and "auf" in context and word == "aufstehen":
        return context.replace("steht", "<b>steht</b>").replace("auf.", "<b>auf</b>.")
    surface = "gave up" if word == "give up" and "gave up" in context else word
    return context.replace(surface, f"<b>{surface}</b>")


def _gapped_context(word, context):
    if "steht" in context and "auf" in context and word == "aufstehen":
        return context.replace("steht", "___").replace("auf.", "___.")
    surface = "gave up" if word == "give up" and "gave up" in context else word
    return context.replace(surface, "___")


TWO_MEANINGS = [
    {
        "label": "учреждение",
        "translations": ["банк"],
        "examples": [
            {
                "text": "The bank opens at nine.",
                "translation": "Банк открывается в девять.",
                "highlighted": "The <b>bank</b> opens at nine.",
                "gapped": "The ___ opens at nine.",
            },
        ],
    },
    {
        "label": "берег",
        "translations": ["берег"],
        "examples": [
            {
                "text": "We sat on the bank.",
                "translation": "Мы сидели на берегу.",
                "highlighted": "We sat on the <b>bank</b>.",
                "gapped": "We sat on the ___.",
            },
        ],
    },
]


def card_with(word, meanings=None, **fields):
    answer = {
        "kind": "unit",
        "word": word,
        "word_relation": "same",
        "suggestion": "",
        "meanings": meanings
        or [
            {
                "label": "",
                "translations": ["перевод"],
                "examples": [example(word)],
            },
        ],
        "segments": [],
        **fields,
    }
    # An answer that names a contextual sense also translates that sentence: the backend
    # builds the context example out of the two, and carries neither on its own.
    if "context_sense" in answer:
        answer.setdefault("context_translation", "Перевод контекста.")
    return f"analysis===CARD==={json.dumps(answer, ensure_ascii=False)}"


REFUSED = '{"used": false, "where": ""}'


def typo_card(corrected):
    """The production shape of a suspected typo: the model corrects the spelling in
    ``word`` and its examples are about the corrected word, not the submitted one."""
    return card_with(
        corrected,
        meanings=[
            {
                "label": "",
                "translations": ["перевод"],
                "examples": [example(corrected)],
            },
        ],
        word_relation="typo",
        suggestion=corrected,
    )


async def stored_note(languages, answer, anki, **submission):
    pipeline = WordPipeline(ScriptedCascade([Completion([answer])]), target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "bank", False, **submission)
        await pipeline.join()
    finally:
        await pipeline.close()
    return entry


class MutableAnki:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []
        self.removed = []
        self.replaced = []

    async def add_note(self, note, deck, audio_path=None):
        self.calls.append((note, deck, audio_path))
        return self.results.pop(0)

    async def remove_note(self, note_id, media_filename=None):
        self.removed.append((note_id, media_filename))

    async def replace_note(
        self,
        note_id,
        note,
        deck,
        audio_path=None,
        old_media_filename=None,
    ):
        self.replaced.append((note_id, note, deck, audio_path, old_media_filename))
        self.calls.append((note, deck, audio_path))
        return self.results.pop(0)


def corrected_card(word, suggestion="", *, context=None, word_relation="same"):
    value = valid_card(
        word,
        context=context,
        word_relation="typo" if suggestion else word_relation,
    )
    if suggestion:
        value = value.replace('"suggestion": ""', f'"suggestion": "{suggestion}"', 1)
    return value.replace("analysis", f"analysis for {word}", 1)


SENTENCE = "Er steht jeden Morgen um sechs auf."


def text_answer(*segments: str) -> str:
    return (
        "Он встаёт каждое утро в шесть.===CARD==="
        '{"kind":"text","combinations":[' + ",".join(segments) + "]}"
    )


AUFSTEHEN = '{"label":"aufstehen","surface":"steht … auf","why":"Trennbares Verb."}'


TABLE = ("table", "The book is on the table.", "table")


DESK = ("desk", "She works at her desk.", "desk")


def reverse_words(*equivalents, read_as="стол"):
    return json.dumps(
        {
            "verdict": "word",
            "read_as": read_as,
            "equivalents": [
                {"word": word, "example": sentence, "form": form}
                for word, sentence, form in equivalents
            ],
        },
        ensure_ascii=False,
    )


def typed_card(word, named, **fields):
    """The answer to typed input, which also names the language the input is in."""
    return card_with(word, submission=word, submission_language=named, **fields)


def typed(**overrides):
    """How the API queues one typed word in an alphabet the tab and the target share."""
    return {
        "intent": "unit",
        "typed": True,
        "shared_script": True,
        "offers_reverse": True,
        **overrides,
    }


def cited_card(word, citation, **fields):
    return card_with(
        word,
        meanings=[
            {
                "citation": citation,
                "label": "",
                "translations": ["собака"],
                "examples": [example(word)],
            },
        ],
        **fields,
    )


# The free pool's own failure, kept verbatim: an answer that stops escaping Cyrillic
# halfway through and leaves a payload no JSON parser will take.
BROKEN_CARD = (
    'analysis===CARD==={"word":"word","meanings":[{"label":"","pos":"\\u04гл.",'
    '"translations":["перевод"],"examples":'
    '[{"text":"Use word now.","translation":"Перевод."}]}]}'
)


REVERSE_MARK = "You are a bilingual dictionary from"


def chips(*equivalents):
    return [
        {"label": word, "reason": "", "context": sentence, "surface": ""}
        for word, sentence, _form in equivalents
    ]


def make_note(
    word: str = "receive",
    *,
    meanings: list[Meaning] | None = None,
    sense: int = 0,
) -> Note:
    return Note(
        word,
        meanings
        or [
            Meaning(
                label="",
                translations=["получать", "принимать"],
                examples=[
                    Example(
                        "I receive a parcel.",
                        "Я получаю посылку.",
                        "I <b>receive</b> a parcel.",
                        "I ___ a parcel.",
                    ),
                ],
            ),
        ],
        sense=sense,
    )


def two_meanings() -> list[Meaning]:
    return [
        Meaning(
            label="money",
            translations=["банк"],
            examples=[
                Example(
                    "The bank opens at nine.",
                    "Банк открывается в девять.",
                    "The <b>bank</b> opens at nine.",
                    "The ___ opens at nine.",
                ),
            ],
        ),
        Meaning(
            label="river",
            translations=["берег"],
            examples=[
                Example(
                    "We sat on the bank.",
                    "Мы сидели на берегу.",
                    "We sat on the <b>bank</b>.",
                    "We sat on the ___.",
                ),
            ],
        ),
    ]


def local_settings(tmp_path: Path, **values: object) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path, anki_sync=False, **values)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.delays: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, delay: float) -> None:
        self.delays.append(delay)
        self.now += delay
        await asyncio.sleep(0)


class FakeSyncBackend:
    def __init__(
        self,
        required: list[int | Exception],
        *,
        full_download_error: Exception | None = None,
        full_upload_error: Exception | None = None,
        status_required: int = SyncCollectionResponse.NO_CHANGES,
    ) -> None:
        self.required = deque(required)
        self.full_download_error = full_download_error
        self.full_upload_error = full_upload_error
        self.status_required = status_required
        self.login_calls: list[tuple[str, str, str | None]] = []
        self.auths: list[SyncAuth] = []
        self.full_downloads: list[tuple[str, int]] = []
        self.full_uploads: list[tuple[str, int]] = []
        # Order matters on its own: a merge after a deletion would carry none of it.
        self.calls: list[str] = []

    def login(self, _collection, username, password, endpoint):
        self.login_calls.append((username, password, endpoint))
        return SyncAuth(hkey="persisted-key", endpoint=endpoint or "https://login/")

    def sync_collection(self, _collection, auth):
        self.calls.append("sync")
        self.auths.append(auth)
        required = self.required.popleft() if self.required else SyncCollectionResponse.NO_CHANGES
        if isinstance(required, Exception):
            raise required
        return SyncCollectionResponse(
            required=required,
            new_endpoint="https://shard/",
            server_media_usn=42,
        )

    def sync_status(self, _collection, _auth):
        return SyncCollectionResponse(required=self.status_required)

    def full_download(self, _collection, auth, server_usn):
        self.calls.append("download")
        self.full_downloads.append((auth.endpoint, server_usn))
        if self.full_download_error is not None:
            error, self.full_download_error = self.full_download_error, None
            raise error

    def full_upload(self, _collection, auth, server_usn):
        self.calls.append("upload")
        self.full_uploads.append((auth.endpoint, server_usn))
        if self.full_upload_error is not None:
            error, self.full_upload_error = self.full_upload_error, None
            raise error


def synced_settings(tmp_path: Path, **values: object) -> Settings:
    defaults = {
        "data_dir": tmp_path,
        "anki_sync": True,
        "ankiweb_user": "owner@example.com",
        "ankiweb_password": "secret",
    }
    defaults.update(values)
    return Settings(
        _env_file=None,
        **defaults,
    )


class DictionarySource:
    """A download server of tiny Hunspell dictionaries, and the pins that match them."""

    def __init__(self, monkeypatch):
        self.files = {}
        self.pins = {}
        self.requests = []
        self.failure = None
        monkeypatch.setattr(speller, "SPELLING_DICTIONARIES", self.pins)
        original = httpx.AsyncClient
        monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda **kwargs: original(transport=httpx.MockTransport(self.handle), **kwargs),
        )

    async def handle(self, request):
        self.requests.append(str(request.url))
        await asyncio.sleep(0)
        if isinstance(self.failure, Exception):
            raise self.failure
        if self.failure:
            return httpx.Response(self.failure)
        return httpx.Response(200, content=self.files[str(request.url)])

    def add(
        self,
        code,
        name,
        words,
        aff="SET UTF-8\nTRY esianrtolcdugmphbyfvkwz\n",
        encoding="UTF-8",
        script=None,
    ):
        url = f"https://dictionaries.test/{name}"
        contents = [
            aff.encode(encoding),
            "\n".join([str(len(words)), *words, ""]).encode(encoding),
        ]
        self.files.update(zip((f"{url}.aff", f"{url}.dic"), contents, strict=True))
        sums = [hashlib.sha256(content).hexdigest() for content in contents]
        pinned = SpellingDictionary(name, url, *sums, script)
        self.pins[code] = (*self.pins.get(code, ()), pinned)
