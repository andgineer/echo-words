import asyncio
import logging

import pytest
from cascade_calls import ResetHook, drain, run
from fakes import FakeDirectClient, FakeHandle, another_answer, fake_cascade, lost_the_race
from llmbroker import InvalidProviderResponseError, UnknownCallError

import echo_words.pool_step as pool_step_module
from echo_words.answer_parser import MAX_COMPLETE_ANSWER_CHARS

pytestmark = pytest.mark.anyio


async def test_the_shipped_adapter_streams_the_pool_answer_as_it_arrives(settings, languages):
    cascade = fake_cascade(settings, handles=[FakeHandle(["free ", "answer"])])

    assert await run(cascade, languages["en"]) == ["free ", "answer"]
    assert cascade.broker.ask_calls == []
    assert cascade.broker.stream_calls[0]["fastest_of"] == 2


async def test_the_code_flag_switches_the_pool_adapter_back_to_one_complete_response(
    monkeypatch,
    settings,
    languages,
):
    monkeypatch.setattr(pool_step_module, "STREAM_POOL_ANSWERS", False)
    cascade = fake_cascade(settings, handles=[FakeHandle(["free ", "answer"])])

    assert await run(cascade, languages["en"]) == ["free answer"]
    assert cascade.broker.stream_calls == []
    assert cascade.broker.ask_calls[0]["fastest_of"] == 2


async def test_a_lost_race_drops_the_provisional_deltas_for_the_answer_that_won(
    settings,
    languages,
):
    """Two lanes race the whole answer, so the deltas on the page are provisional. When
    another lane finishes first the page is cleared and shows that answer instead —
    the reader never reads one model continued by another."""
    lost = lost_the_race("whole answer", winner="free-flash", streamed="free-slow")
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(["half ", "an answer"], error=lost)],
        client=FakeDirectClient(),
    )
    reset = ResetHook()

    assert await run(cascade, languages["en"], reset) == ["half ", "an answer", "whole answer"]
    assert reset.calls == 1
    assert cascade.broker.direct_calls == []
    assert cascade.calls_today == 0


async def test_a_race_settled_before_any_delta_has_nothing_to_drop(settings, languages):
    lost = lost_the_race("whole answer", winner="free-flash", streamed="free-slow")
    cascade = fake_cascade(settings, handles=[FakeHandle(error=lost)])
    reset = ResetHook()

    assert await run(cascade, languages["en"], reset) == ["whole answer"]
    assert reset.calls == 0


async def test_the_lane_that_won_is_the_one_named_and_the_one_rated(settings, languages):
    lost = lost_the_race("whole answer", winner="free-flash", streamed="free-slow")
    handle = FakeHandle(["half "], error=lost, llm_name="free-slow")
    cascade = fake_cascade(settings, handles=[handle])
    completion = cascade.stream_completion("prompt", languages["en"])

    await drain(completion)
    await completion.record_quality(1.0)

    assert completion.llm_name == "free-flash"
    assert cascade.last_calls["en"].llm_name == "free-flash"
    assert lost.replacement.scores == [1.0]
    assert handle.scores == []


async def test_the_answer_bound_belongs_to_the_replacement_and_not_to_what_it_voided(
    settings,
    languages,
):
    """An oversized provisional answer is not the answer: bounding the one that won by
    what the loser already spent would truncate a perfectly sized replacement."""
    lost = lost_the_race("whole answer", winner="free-flash", streamed="free-slow")
    oversized = "x" * (MAX_COMPLETE_ANSWER_CHARS + 500)
    cascade = fake_cascade(settings, handles=[FakeHandle([oversized], error=lost)])
    completion = cascade.stream_completion("prompt", languages["en"])

    deltas = await drain(completion)

    assert len(deltas[0]) == MAX_COMPLETE_ANSWER_CHARS
    assert deltas[1] == "whole answer"
    assert completion.oversized is False


async def test_an_unreadable_payload_takes_the_pools_next_answer_before_any_paid_one(
    settings,
    languages,
):
    """The models this call already raced hold answers of their own, and production says
    an answer the parser refuses is almost always one the reader would have accepted.
    Buying a paid answer while the pool is still holding one spends the cap on a coin
    flip and makes the reader wait a second budget for it."""
    handle = FakeHandle(["free ", "answer"], others=[another_answer("second answer")])
    cascade = fake_cascade(
        settings,
        handles=[handle],
        client=FakeDirectClient(["paid ", "answer"]),
    )
    reset = ResetHook()
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        on_reset=reset,
        usable=lambda answer: "second" in answer,
    )
    assert await drain(completion) == ["free ", "answer", "second answer"]
    assert handle.another_calls == 1
    assert cascade.broker.direct_calls == []
    assert cascade.calls_today == 0
    # The refused text is dropped from the page rather than spliced with what replaces
    # it, exactly as the paid step drops the answer it takes over from.
    assert reset.calls == 1


async def test_the_pool_is_asked_again_until_one_answer_can_be_read(settings, languages):
    handle = FakeHandle(
        ["free ", "answer"],
        others=[another_answer("also unreadable"), another_answer("second answer")],
    )
    cascade = fake_cascade(settings, handles=[handle], client=FakeDirectClient())
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda answer: "second" in answer,
    )
    assert await drain(completion) == ["free ", "answer", "also unreadable", "second answer"]
    assert handle.another_calls == 2
    assert cascade.broker.direct_calls == []


async def test_every_refused_answer_is_rated_down_and_the_one_that_stands_is_not(
    settings,
    languages,
):
    """A rating names the model that earned it. The router learns which model wrote a
    payload nobody could read only if each refusal lands on its own call, and the
    caller's rating at the end belongs to the answer the reader was left with."""
    replacement = another_answer("second answer", llm_name="free-other")
    handle = FakeHandle(["free ", "answer"], others=[replacement])
    cascade = fake_cascade(settings, handles=[handle], client=FakeDirectClient())
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda answer: "second" in answer,
    )
    await drain(completion)
    assert handle.scores == [0.0]
    assert completion.llm_name == "free-other"

    await completion.record_quality(1.0)
    assert replacement.scores == [1.0]
    assert handle.scores == [0.0]


async def test_a_pool_with_no_other_answer_leaves_the_one_it_gave_standing(settings, languages):
    handle = FakeHandle(["free ", "answer"])
    cascade = fake_cascade(
        settings,
        handles=[handle],
        client=FakeDirectClient(["paid ", "answer"]),
    )
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda answer: "paid" in answer,
    )
    assert await drain(completion) == ["free ", "answer"]
    assert handle.another_calls == 1
    assert cascade.broker.direct_calls == []


async def test_a_pool_that_fails_on_the_way_to_another_answer_does_not_fail_the_entry(
    settings,
    languages,
):
    """Nothing has failed for the reader when the pool cannot produce a second answer:
    the first one is still in front of them, and it is what the entry settles on."""
    handle = FakeHandle(
        ["free ", "answer"],
        others=[InvalidProviderResponseError("the provider returned no text", model="free-other")],
    )
    cascade = fake_cascade(
        settings,
        handles=[handle],
        client=FakeDirectClient(["paid ", "answer"]),
    )
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda answer: "paid" in answer,
    )
    assert await drain(completion) == ["free ", "answer"]
    assert cascade.broker.direct_calls == []


async def test_an_answer_the_caller_can_read_leaves_the_rest_of_the_call_alone(
    settings,
    languages,
):
    handle = FakeHandle(["free ", "answer"], others=[another_answer("never asked for")])
    cascade = fake_cascade(settings, handles=[handle])
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda _answer: True,
    )
    assert await drain(completion) == ["free ", "answer"]
    assert handle.another_calls == 0
    assert handle.closed is True


async def test_a_lost_race_that_cannot_be_read_falls_back_on_the_lane_that_lost_it(
    settings,
    languages,
):
    """The lane that was beaten wrote a whole answer and llmbroker kept it. When the
    winner's payload is the unreadable one, that retained answer is the nearest thing
    to a card there is."""
    lost = lost_the_race("winning answer", winner="free-flash", streamed="free-slow")
    handle = FakeHandle(
        ["half "],
        error=lost,
        others=[another_answer("second answer", llm_name="free-slow")],
    )
    cascade = fake_cascade(settings, handles=[handle], client=FakeDirectClient())
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda answer: "second" in answer,
    )
    assert await drain(completion) == ["half ", "winning answer", "second answer"]
    assert completion.llm_name == "free-slow"
    assert cascade.broker.direct_calls == []


async def test_the_call_is_released_once_its_answer_is_settled(settings, languages):
    """The broker outlives every request, so the lanes this call kept open for the sake
    of another answer are given back by leaving the stream's context and by nothing
    else. Holding them past the verdict would keep pool slots for a finished request."""
    handle = FakeHandle(["free ", "answer"], others=[another_answer("second answer")])
    cascade = fake_cascade(settings, handles=[handle])
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda answer: "second" in answer,
    )
    await drain(completion)
    assert handle.closed is True


async def test_an_answer_at_the_exact_bound_is_not_oversized(settings, languages):
    answer = "x" * MAX_COMPLETE_ANSWER_CHARS
    cascade = fake_cascade(settings, handles=[FakeHandle([answer])])
    completion = cascade.stream_completion("prompt", languages["en"])

    assert await drain(completion) == [answer]
    assert completion.oversized is False


async def test_an_extra_delta_after_the_bound_is_drained_but_never_exposed(settings, languages):
    answer = "x" * MAX_COMPLETE_ANSWER_CHARS
    handle = FakeHandle([answer, "excess"])
    cascade = fake_cascade(
        settings,
        handles=[handle],
        client=FakeDirectClient(["paid answer"]),
    )

    deltas = await run(cascade, languages["en"])

    assert deltas == [answer]
    assert cascade.broker.direct_calls == []
    assert handle.delivered == [answer, "excess"]
    assert handle.settled is True
    assert handle.scores == [0.0]


async def test_an_answer_replaced_over_its_payload_keeps_the_rating_that_rejected_it(
    settings,
    languages,
):
    handle = FakeHandle(["free ", "answer"])
    cascade = fake_cascade(settings, handles=[handle], client=FakeDirectClient())
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda answer: "paid" in answer,
    )
    await drain(completion)
    await completion.record_quality(1.0)
    assert handle.scores == [0.0]


@pytest.mark.parametrize("score", [1.0, 0.0])
async def test_the_call_that_answered_is_the_call_that_is_rated(settings, languages, score):
    handle = FakeHandle(["free answer"])
    cascade = fake_cascade(settings, handles=[handle])
    completion = cascade.stream_completion("prompt", languages["en"])
    await drain(completion)
    await completion.record_quality(score)
    assert handle.scores == [score]


RATING_FAILURES = [
    pytest.param(
        UnknownCallError("the record was never acknowledged"),
        logging.INFO,
        id="refused",
    ),
    pytest.param(OSError("disk full"), logging.ERROR, id="write-failed"),
]


def assert_rating_logged(caplog, error: Exception, level: int) -> None:
    (record,) = [
        record
        for record in caplog.records
        if str(error) in record.getMessage() or (record.exc_info and record.exc_info[1] is error)
    ]
    assert record.levelno == level
    assert bool(record.exc_info) is (level == logging.ERROR)


@pytest.mark.parametrize(("error", "level"), RATING_FAILURES)
async def test_a_failed_rating_leaves_the_streamed_answer_standing(
    settings,
    languages,
    caplog,
    error,
    level,
):
    handle = FakeHandle(["free ", "answer"], llm_name="free-flash", rating_error=error)
    cascade = fake_cascade(settings, handles=[handle])
    completion = cascade.stream_completion("prompt", languages["en"])

    with caplog.at_level(logging.INFO, logger="echo_words.pool_step"):
        assert await drain(completion) == ["free ", "answer"]
        await completion.record_quality(1.0)

    assert completion.llm_name == "free-flash"
    assert cascade.last_calls["en"].ok is True
    assert_rating_logged(caplog, error, level)


@pytest.mark.parametrize(("error", "level"), RATING_FAILURES)
async def test_a_failed_rating_leaves_the_answer_that_won_the_race_standing(
    settings,
    languages,
    caplog,
    error,
    level,
):
    lost = lost_the_race(
        "whole answer",
        winner="free-flash",
        streamed="free-slow",
        rating_error=error,
    )
    cascade = fake_cascade(settings, handles=[FakeHandle(error=lost, llm_name="free-slow")])
    completion = cascade.stream_completion("prompt", languages["en"])

    with caplog.at_level(logging.INFO, logger="echo_words.pool_step"):
        assert await drain(completion) == ["whole answer"]
        await completion.record_quality(1.0)

    assert completion.llm_name == "free-flash"
    assert_rating_logged(caplog, error, level)


@pytest.mark.parametrize(("error", "_level"), RATING_FAILURES)
async def test_a_failed_rating_of_a_rejected_answer_still_asks_the_same_call_again(
    settings,
    languages,
    error,
    _level,
):
    kept = another_answer("good", llm_name="free-flash", rating_error=error)
    handle = FakeHandle(["bad"], others=[kept], rating_error=error)
    cascade = fake_cascade(settings, handles=[handle])
    reset = ResetHook()
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        on_reset=reset,
        usable=lambda answer: answer == "good",
    )

    assert await drain(completion) == ["bad", "good"]
    await completion.record_quality(1.0)

    assert reset.calls == 1
    assert completion.llm_name == "free-flash"


@pytest.mark.parametrize(("error", "_level"), RATING_FAILURES)
async def test_a_failed_rating_of_the_last_unreadable_answer_leaves_it_standing(
    monkeypatch,
    settings,
    languages,
    error,
    _level,
):
    # The whole-answer adapter has no other answer to ask for, so only the unreadable
    # payload itself is rated here.
    monkeypatch.setattr(pool_step_module, "STREAM_POOL_ANSWERS", False)
    handle = FakeHandle(["bad"], llm_name="free-flash", rating_error=error)
    cascade = fake_cascade(settings, handles=[handle])
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda _answer: False,
    )

    assert await drain(completion) == ["bad"]
    assert completion.llm_name == "free-flash"
    assert cascade.last_calls["en"].ok is True


@pytest.mark.parametrize(
    "error",
    [ValueError("the answer has not ended"), asyncio.CancelledError()],
    ids=["unfinished", "cancelled"],
)
async def test_a_defect_or_a_cancellation_while_rating_still_propagates(
    settings,
    languages,
    error,
):
    cascade = fake_cascade(settings, handles=[FakeHandle(["answer"], rating_error=error)])
    completion = cascade.stream_completion("prompt", languages["en"])
    await drain(completion)

    with pytest.raises(type(error)):
        await completion.record_quality(1.0)


async def test_an_abandoned_stream_is_not_rated(settings, languages):
    handle = FakeHandle(["one", "two"])
    cascade = fake_cascade(settings, handles=[handle])
    completion = cascade.stream_completion("prompt", languages["en"])
    async for _delta in completion:
        break
    await completion.aclose()
    await completion.record_quality(1.0)
    assert handle.closed is True
    assert handle.scores == []
