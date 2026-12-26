"""Fakes for the LLM boundary, for Anki, and the answers they are scripted with."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from contextlib import aclosing
from types import SimpleNamespace

from llmbroker import InvalidProviderResponseError, NoLLMAvailableError, StreamReplacementError

from echo_words.backend import Cascade
from echo_words.broker import BackendError
from echo_words.config import Settings
from echo_words.events import Event
from echo_words.pipeline import WordPipeline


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
    ATTESTATION_MARK = "You judge whether a wording is actually used"
    VOUCHED = '{"used": true, "where": "everyday"}'

    def __init__(
        self,
        completions: Iterable[Completion],
        *,
        refusal: str | None = None,
        paid: Iterable[Completion] = (),
        attestations: Iterable[str] = (),
    ) -> None:
        self.completions = list(completions)
        # The parallel attestation call is answered from its own script, so a test that
        # cares about the article does not have to know the topology of the pipeline.
        self.attestations = list(attestations)
        self.attested: list[str] = []
        self.reported: list[bool] = []
        # What the paid model answers when the cascade steps up. Scripting none is
        # scripting a cascade with nothing to step up to, which is what most of these
        # tests are: the pool answers and its answer stands.
        self.paid_answers = list(paid)
        self.calls: list[str] = []
        self.paid_jobs: list[str] = []
        self.refreshed_for: list[str] = []
        self.prompts: list[str] = []
        self.trace_ids: list[str | None] = []
        self.active = 0
        self.max_active = 0
        self.refusal = refusal
        self.paid_calls = 0
        self.usable_checks: list[object] = []
        self.stepped_up: list[str] = []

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
        if self.ATTESTATION_MARK in prompt:
            self.attested.append(prompt)
            answer = self.attestations.pop(0) if self.attestations else self.VOUCHED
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
                answer = ""
                async for delta in original():
                    answer += delta
                    yield delta
                # The cascade's own rule, so a test asserts on the step-up instead of
                # on the closure.
                if not self._steps_up(answer, usable, hand_over) or not self.paid_answers:
                    return
                self.stepped_up.append(answer)
                if self.refusal is not None:
                    return
                self.paid_calls += 1
                if on_reset is not None:
                    await on_reset()
                async for delta in self.paid_answers.pop(0).stream():
                    yield delta
            finally:
                self.active -= 1

        completion.stream = tracked
        return completion

    @staticmethod
    def _steps_up(answer, usable, hand_over):
        if usable is not None and not usable(answer):
            return True
        return hand_over is not None and hand_over(answer)

    def stream_paid(self, prompt, language, *, trace_id=None, detail=False):
        if self.refusal is not None:
            raise BackendError(self.refusal)
        self.paid_calls += 1
        self.paid_jobs.append("detail" if detail else "rebuild")
        return self.stream_completion(prompt, language, trace_id=trace_id)

    def paid_refusal(self, _language, *, detail=False):
        return self.refusal

    async def refresh_paid_availability(self, _language, *, detail=False):
        self.refreshed_for.append("detail" if detail else "card")
        return self.refusal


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
