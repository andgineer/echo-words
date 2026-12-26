"""One reverse lookup: which model answers it, and when the paid one is asked."""

import logging

import pytest
from fakes import (
    DESK,
    POOL_MISSED,
    REFUSED,
    TABLE,
    FakeBroker,
    FakeDirectClient,
    FakeHandle,
    RecordingAnki,
    drain,
    fake_cascade,
    reverse_words,
    typed,
    typed_card,
    valid_card,
)

from echo_words.anki_store import Added
from echo_words.backend import Cascade
from echo_words.events import Event, EventHub
from echo_words.jobs import ADDED_STATUS, ANALYSIS_FAILED_CODE, UNATTESTED_STATUS
from echo_words.pipeline import WordPipeline

pytestmark = pytest.mark.anyio


async def test_a_reverse_answer_the_pool_cannot_make_usable_is_bought(settings, languages):
    """Nothing is on the page yet, so the paid model is asked without the reader being
    asked first: the alternative is an entry that failed before it showed anything."""
    paid_traces = []

    class Traced(Cascade):
        def stream_paid(self, *args, trace_id=None, **kwargs):
            paid_traces.append(trace_id)
            return super().stream_paid(*args, trace_id=trace_id, **kwargs)

    unusable = FakeHandle(['{"verdict": "dog"}'])
    broker = FakeBroker(
        handles=[unusable, FakeHandle([valid_card("table", context=TABLE[1])])],
        client=FakeDirectClient([reverse_words(TABLE)]),
    )
    cascade = Traced(broker, settings)
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=RecordingAnki(Added(7, None)))
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "собака",
            False,
            intent="unit",
            reverse="script",
        )
        await pipeline.join()

        assert unusable.scores == [0.0]
        assert broker.direct_calls == ["gpt-fast"]
        assert cascade.calls_today == 1
        pool_calls = broker.stream_calls or broker.ask_calls
        assert pool_calls[0]["trace_id"] == f"{entry.entry_id}-reverse"
        assert paid_traces == [f"{entry.entry_id}-reverse-paid"]
        assert (entry.word, entry.answer.card_status) == ("table", ADDED_STATUS)
    finally:
        await pipeline.close()


async def test_a_reverse_no_model_can_answer_fails_the_entry(settings, languages):
    cascade = fake_cascade(
        settings.model_copy(update={"api_daily_cap": 1}),
        handles=[FakeHandle(["no json at all"])],
    )
    cascade.spend_paid_call(languages["en"])
    hub = EventHub()
    pipeline = WordPipeline(cascade, target_lang="Russian", events=hub)
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(
                languages["en"],
                "стол",
                False,
                intent="unit",
                reverse="forced",
            )
            await pipeline.join()
            last = drain(subscriber)[-1]

        assert last == Event("error", {"entry_id": entry.entry_id, "code": ANALYSIS_FAILED_CODE})
        assert (entry.answer.status, entry.word) == ("error", "стол")
        assert cascade.broker.direct_calls == []
    finally:
        await pipeline.close()


async def test_a_reverse_the_pool_never_answers_fails_the_entry(settings, languages):
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient([]),
    )
    pipeline = WordPipeline(cascade, target_lang="Russian")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "стол",
            False,
            intent="unit",
            reverse="forced",
        )
        await pipeline.join()

        # The cascade already stepped up inside that call, so there is no second purchase.
        assert entry.answer.status == "error"
        assert cascade.broker.direct_calls == ["gpt-fast"]
        assert cascade.calls_today == 1
    finally:
        await pipeline.close()


async def test_a_silent_pool_is_stepped_up_inside_the_reverse_call(settings, languages):
    cascade = fake_cascade(
        settings,
        handles=[
            FakeHandle(error=POOL_MISSED),
            FakeHandle([valid_card("table", context=TABLE[1])]),
        ],
        client=FakeDirectClient([reverse_words(TABLE)]),
    )
    anki = RecordingAnki(Added(7, None))
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "стол",
            False,
            intent="unit",
            reverse="forced",
        )
        await pipeline.join()
    finally:
        await pipeline.close()

    assert cascade.broker.direct_calls == ["gpt-fast"]
    assert cascade.calls_today == 1
    assert (entry.word, entry.answer.card_status) == ("table", ADDED_STATUS)


async def test_a_paid_reverse_nobody_can_read_is_not_bought_a_second_time(settings, languages):
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient(['{"verdict": "dog"}']),
    )
    pipeline = WordPipeline(cascade, target_lang="Russian")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "стол",
            False,
            intent="unit",
            reverse="forced",
        )
        await pipeline.join()
    finally:
        await pipeline.close()

    assert cascade.broker.direct_calls == ["gpt-fast"]
    assert (entry.answer.status, entry.word) == ("error", "стол")


async def test_an_unreadable_pool_reverse_is_rated_down_and_replaced_by_a_paid_one(
    settings,
    languages,
):
    unreadable = FakeHandle(['{"verdict": "dog"}'])
    cascade = fake_cascade(
        settings,
        handles=[unreadable, FakeHandle([valid_card("table", context=TABLE[1])])],
        client=FakeDirectClient([reverse_words(TABLE)]),
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=RecordingAnki(Added(7, None)))
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "стол",
            False,
            intent="unit",
            reverse="forced",
        )
        await pipeline.join()
    finally:
        await pipeline.close()

    assert unreadable.scores == [0.0]
    assert cascade.broker.direct_calls == ["gpt-fast"]
    assert (entry.word, entry.answer.card_status) == ("table", ADDED_STATUS)


MAIN_MODEL = "google-gemini-3.5-flash-lite"


OTHER_MODEL = "groq-gpt-oss-120b"


def forced_reverse_pipeline(cascade, anki=None, reverse_pool_models=(MAIN_MODEL,)):
    return WordPipeline(
        cascade,
        target_lang="Russian",
        anki=anki or RecordingAnki(Added(7, None)),
        reverse_pool_models=reverse_pool_models,
    )


async def test_a_reverse_another_pool_model_answered_is_bought_from_the_paid_model(
    settings,
    languages,
    caplog,
):
    """Nothing is on the page yet, so the other model's lookup is set aside unseen and
    the paid model answers instead."""
    caplog.set_level(logging.INFO, logger="echo_words.reverse_lookup")
    other = FakeHandle([reverse_words(DESK)], llm_name=OTHER_MODEL)
    cascade = fake_cascade(
        settings,
        handles=[other, FakeHandle([valid_card("table", context=TABLE[1])])],
        client=FakeDirectClient([reverse_words(TABLE)]),
    )
    anki = RecordingAnki(Added(7, None))
    pipeline = forced_reverse_pipeline(cascade, anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "стол",
            False,
            intent="unit",
            reverse="forced",
        )
        await pipeline.join()
    finally:
        await pipeline.close()

    assert cascade.broker.direct_calls == ["gpt-fast"]
    assert cascade.calls_today == 1
    assert (entry.word, entry.answer.card_status) == ("table", ADDED_STATUS)
    assert [note.word for note, _deck, _audio in anki.calls] == ["table"]
    # The rating is the language's, shared with the article, so the answer keeps it.
    assert other.scores == [1.0]
    assert (
        f"the paid model answers the reverse lookup for en: the pool answer came from {OTHER_MODEL}"
        in caplog.messages
    )
    assert not any("stands for the reverse lookup" in message for message in caplog.messages)


async def test_a_reverse_another_pool_model_answered_stands_when_the_paid_step_is_refused(
    settings,
    languages,
    caplog,
):
    caplog.set_level(logging.INFO, logger="echo_words.reverse_lookup")
    capped = settings.model_copy(update={"api_daily_cap": 1})
    cascade = fake_cascade(
        capped,
        handles=[
            FakeHandle([reverse_words(TABLE)], llm_name=OTHER_MODEL),
            FakeHandle([valid_card("table", context=TABLE[1])]),
        ],
        client=FakeDirectClient([reverse_words(DESK)]),
    )
    cascade.spend_paid_call(languages["en"])
    pipeline = forced_reverse_pipeline(cascade)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "стол",
            False,
            intent="unit",
            reverse="forced",
        )
        await pipeline.join()
    finally:
        await pipeline.close()

    assert cascade.broker.direct_calls == []
    assert (entry.word, entry.answer.card_status) == ("table", ADDED_STATUS)
    assert not any("the paid model answers" in message for message in caplog.messages)


@pytest.mark.parametrize(
    "client",
    [FakeDirectClient(['{"verdict": "dog"}']), FakeDirectClient([])],
    ids=["unreadable", "failed"],
)
async def test_a_set_aside_reverse_stands_when_the_paid_model_gives_none(
    settings,
    languages,
    caplog,
    client,
):
    """A paid step that gives no usable lookup leaves the reader with the pool's one
    rather than with an entry that failed."""
    caplog.set_level(logging.INFO, logger="echo_words.reverse_lookup")
    cascade = fake_cascade(
        settings,
        handles=[
            FakeHandle([reverse_words(TABLE)], llm_name=OTHER_MODEL),
            FakeHandle([valid_card("table", context=TABLE[1])]),
        ],
        client=client,
    )
    pipeline = forced_reverse_pipeline(cascade)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "стол",
            False,
            intent="unit",
            reverse="forced",
        )
        await pipeline.join()
    finally:
        await pipeline.close()

    assert cascade.broker.direct_calls == ["gpt-fast"]
    assert (entry.word, entry.answer.card_status) == ("table", ADDED_STATUS)
    assert (
        f"the pool answer from {OTHER_MODEL} stands for the reverse lookup for en:"
        " the paid model gave none"
    ) in caplog.messages
    assert not any("the paid model answers" in message for message in caplog.messages)


@pytest.mark.parametrize(
    ("model", "reverse_pool_models"),
    [(MAIN_MODEL, (MAIN_MODEL,)), (OTHER_MODEL, ())],
    ids=["main-model", "empty-setting"],
)
async def test_a_reverse_a_main_pool_model_answered_buys_nothing(
    settings,
    languages,
    model,
    reverse_pool_models,
):
    """With no model named, every pool model counts as a main one."""
    cascade = fake_cascade(
        settings,
        handles=[
            FakeHandle([reverse_words(TABLE)], llm_name=model),
            FakeHandle([valid_card("table", context=TABLE[1])]),
        ],
        client=FakeDirectClient([reverse_words(DESK)]),
    )
    pipeline = forced_reverse_pipeline(cascade, reverse_pool_models=reverse_pool_models)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "стол",
            False,
            intent="unit",
            reverse="forced",
        )
        await pipeline.join()
    finally:
        await pipeline.close()

    assert cascade.broker.direct_calls == []
    assert (entry.word, entry.answer.card_status) == ("table", ADDED_STATUS)


async def test_a_lookup_the_line_asked_for_is_never_bought(settings, languages):
    """The tab's answer is in hand, so an unreadable lookup costs the reader nothing
    they had: it is not paid for, and the answer stands with the lookup on offer."""
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle([typed_card("город", "ru")]), FakeHandle(['{"verdict": "dog"}'])],
        client=FakeDirectClient([reverse_words(("grad", "Ovo je lep grad.", "grad"))]),
        attestation=REFUSED,
    )
    pipeline = WordPipeline(cascade, target_lang="Russian")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["sr"], "город", False, **typed())
        await pipeline.join()
    finally:
        await pipeline.close()

    assert cascade.broker.direct_calls == []
    assert (entry.answer.card_status, entry.word) == (UNATTESTED_STATUS, "город")
    assert entry.answer.reverse_offered is True


async def test_a_lookup_the_line_asked_for_is_not_bought_from_a_silent_pool(settings, languages):
    """A pool that never answers steps an ordinary call up to the paid model by itself,
    which is the one purchase this lookup must not make either."""
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle([typed_card("город", "ru")]), FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient([reverse_words(("grad", "Ovo je lep grad.", "grad"))]),
        attestation=REFUSED,
    )
    pipeline = WordPipeline(cascade, target_lang="Russian")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["sr"], "город", False, **typed())
        await pipeline.join()
    finally:
        await pipeline.close()

    assert cascade.broker.direct_calls == []
    assert (entry.answer.card_status, entry.word) == (UNATTESTED_STATUS, "город")
    assert entry.answer.reverse_offered is True
    # The tab's own answer is the language's last call, and it was answered.
    assert cascade.last_calls["sr"].ok is True


@pytest.mark.parametrize(
    ("model", "reverse_pool_models", "reversed_"),
    [
        (OTHER_MODEL, (MAIN_MODEL,), False),
        (MAIN_MODEL, (MAIN_MODEL,), True),
        (OTHER_MODEL, (), True),
    ],
    ids=["other-model", "main-model", "empty-setting"],
)
async def test_a_last_resort_lookup_another_pool_model_answered_is_dropped(
    settings,
    languages,
    caplog,
    model,
    reverse_pool_models,
    reversed_,
):
    """The tab's own answer is in hand, so the other model's lookup is not bought over:
    it counts as none, and the reader can still ask for the lookup with one tap."""
    caplog.set_level(logging.INFO, logger="echo_words.reverse_lookup")
    grad = ("grad", "Ovo je lep grad.", "grad")
    cascade = fake_cascade(
        settings,
        handles=[
            FakeHandle([typed_card("город", "ru")]),
            FakeHandle([reverse_words(grad, read_as="город")], llm_name=model),
            FakeHandle([valid_card("grad", context=grad[1])]),
        ],
        client=FakeDirectClient([reverse_words(("varoš", "Ovo je mala varoš.", "varoš"))]),
        attestations=[REFUSED],
    )
    pipeline = WordPipeline(
        cascade,
        target_lang="Russian",
        anki=RecordingAnki(Added(7, None)),
        reverse_pool_models=reverse_pool_models,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["sr"], "город", False, **typed())
        await pipeline.join()
    finally:
        await pipeline.close()

    dropped = f"the last-resort reverse lookup for sr is dropped: the pool answer came from {model}"
    assert cascade.broker.direct_calls == []
    if reversed_:
        assert (entry.word, entry.answer.card_status, entry.answer.reverse_offered) == (
            "grad",
            ADDED_STATUS,
            False,
        )
        assert dropped not in caplog.messages
    else:
        assert (entry.word, entry.answer.card_status, entry.answer.reverse_offered) == (
            "город",
            UNATTESTED_STATUS,
            True,
        )
        assert dropped in caplog.messages
