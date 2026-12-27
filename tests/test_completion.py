import logging

import pytest
from cascade_calls import ResetHook, drain, run
from fakes import (
    POOL_MISSED,
    FakeDirectClient,
    FakeHandle,
    another_answer,
    fake_cascade,
    lost_the_race,
)
from llmbroker import (
    InvalidProviderResponseError,
    LLMTimeoutError,
    NoLLMAvailableError,
    StreamInterruptedError,
)

from echo_words.answer_parser import MAX_COMPLETE_ANSWER_CHARS
from echo_words.broker import BackendError, BudgetMissError

pytestmark = pytest.mark.anyio

POOL_RAN_LONG = LLMTimeoutError("the answer outlived the budget")


async def test_a_completed_pool_answer_never_touches_the_paid_client(settings, languages):
    cascade = fake_cascade(settings, handles=[FakeHandle(["free ", "answer"])])
    assert await run(cascade, languages["en"]) == ["free ", "answer"]
    assert cascade.broker.direct_calls == []
    assert cascade.calls_today == 0


async def test_a_replacement_the_caller_cannot_use_stands_like_any_other_answer(
    settings,
    languages,
):
    lost = lost_the_race("whole answer", winner="free-flash", streamed="free-slow")
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(["half "], error=lost)],
        client=FakeDirectClient(["paid ", "answer"]),
    )
    reset = ResetHook()
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        on_reset=reset,
        usable=lambda answer: "paid" in answer,
    )

    assert await drain(completion) == ["half ", "whole answer"]
    # Once, for the deltas the race voided. Winning a race does not make an answer
    # readable, and failing to be readable does not buy a paid one.
    assert reset.calls == 1
    assert cascade.broker.direct_calls == []
    assert lost.replacement.scores == [0.0]


async def test_a_pool_that_says_nothing_in_time_steps_up_invisibly(settings, languages):
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient(["paid ", "answer"]),
    )
    reset = ResetHook()
    assert await run(cascade, languages["en"], reset) == ["paid ", "answer"]
    assert reset.calls == 0
    assert cascade.calls_today == 1


async def test_a_pool_that_outlives_the_budget_steps_up_over_the_half_answer_it_showed(
    settings,
    languages,
):
    """A streamed answer that dies past its budget has already reached the page, so the
    step-up drops it there: what the reader keeps is one answer, never two halves."""
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(["half an "], error=POOL_RAN_LONG)],
        client=FakeDirectClient(["paid ", "answer"]),
    )
    reset = ResetHook()
    assert await run(cascade, languages["en"], reset) == ["half an ", "paid ", "answer"]
    assert reset.calls == 1


async def test_a_pool_answer_the_caller_cannot_use_stays_in_front_of_the_reader(
    settings,
    languages,
):
    """The analysis is worth reading even when the card behind it failed. Clearing it
    for a paid step spends the cap and a second budget of waiting on a verdict about the
    payload, which production says is wrong far more often than it is right — so the
    paid answer becomes the reader's own call, and the page is left alone."""
    handle = FakeHandle(["free ", "answer"])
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
        usable=lambda answer: "paid" in answer,
    )
    assert await drain(completion) == ["free ", "answer"]
    assert reset.calls == 0
    assert cascade.broker.direct_calls == []
    assert cascade.calls_today == 0


async def test_an_answer_the_caller_cannot_use_never_buys_a_paid_one_by_itself(
    settings,
    languages,
):
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(["free ", "answer"])],
        client=FakeDirectClient(["paid ", "answer"]),
    )
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda _answer: False,
    )
    assert await drain(completion) == ["free ", "answer"]
    assert cascade.broker.direct_calls == []
    assert cascade.calls_today == 0


async def test_a_usable_answer_handed_over_is_stepped_up_without_being_rated_down(
    settings,
    languages,
):
    """Handing an answer to the paid model on policy is not a complaint about it.
    Rating it zero would push a pool model down the ranking for answering exactly as
    it was asked, which is how a caller's preference becomes a broken pool."""
    handle = FakeHandle(["free ", "answer"])
    cascade = fake_cascade(
        settings,
        handles=[handle],
        client=FakeDirectClient(["paid ", "answer"]),
    )
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda _answer: True,
        hand_over=lambda _answer: True,
    )
    assert await drain(completion) == ["free ", "answer", "paid ", "answer"]
    assert cascade.broker.direct_calls == ["gpt-fast"]
    assert handle.scores == []

    # The caller rates the answer it ends up with, and that answer came from the paid
    # model: letting it land on the pool handle would score one model on another's work.
    await completion.record_quality(1.0)
    assert handle.scores == []


async def test_a_handed_over_answer_stands_unrated_when_nothing_can_take_it(
    settings,
    languages,
):
    handle = FakeHandle(["free ", "answer"])
    cascade = fake_cascade(
        settings.model_copy(update={"api_model": ""}),
        handles=[handle],
        client=FakeDirectClient(),
    )
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda _answer: True,
        hand_over=lambda _answer: True,
    )
    assert await drain(completion) == ["free ", "answer"]
    assert cascade.broker.direct_calls == []
    assert handle.scores == []

    # Nothing took it, so this pool answer is the one the reader got, and it is rated.
    await completion.record_quality(1.0)
    assert handle.scores == [1.0]


async def test_an_unusable_answer_is_rated_down_whatever_the_hand_over_says(
    settings,
    languages,
):
    handle = FakeHandle(["free ", "answer"])
    cascade = fake_cascade(
        settings,
        handles=[handle],
        client=FakeDirectClient(["paid ", "answer"]),
    )
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda _answer: False,
        hand_over=lambda _answer: False,
    )
    assert await drain(completion) == ["free ", "answer"]
    assert handle.scores == [0.0]
    assert cascade.broker.direct_calls == []


async def test_an_answer_handed_over_on_policy_does_not_ask_the_pool_again(
    settings,
    languages,
):
    """The hand-over is a preference for the better model on one kind of question, not
    a complaint about the answer. Another pool answer would be another answer of the
    same kind, which is not what the hand-over asked for."""
    handle = FakeHandle(["free ", "answer"], others=[another_answer("second answer")])
    cascade = fake_cascade(
        settings,
        handles=[handle],
        client=FakeDirectClient(["paid ", "answer"]),
    )
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda _answer: True,
        hand_over=lambda _answer: True,
    )
    assert await drain(completion) == ["free ", "answer", "paid ", "answer"]
    assert handle.another_calls == 0


async def test_a_failed_paid_step_gives_back_the_pool_answer_it_replaced(
    settings,
    languages,
):
    """The pool answered completely and was handed over on policy alone. A provider
    error on the paid side is not the reader's problem: losing their analysis to it
    would make an optional second opinion strictly worse than not asking."""
    handle = FakeHandle(["free ", "answer"])
    cascade = fake_cascade(
        settings,
        handles=[handle],
        client=FakeDirectClient([], error=InvalidProviderResponseError("boom", model="gpt-fast")),
    )
    reset = ResetHook()
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        on_reset=reset,
        usable=lambda _answer: True,
        hand_over=lambda _answer: True,
    )

    # Written once and never taken off the page: the paid step that was going to
    # replace it produced nothing, so there was nothing to swap in and nothing to undo.
    assert await drain(completion) == ["free ", "answer"]
    assert reset.calls == 0
    assert completion.paid is False
    # The pool answer stands, so the caller's rating belongs to it again.
    await completion.record_quality(1.0)
    assert handle.scores == [1.0]


async def test_a_failed_paid_step_after_a_budget_miss_fails_the_entry_but_keeps_the_page(
    settings,
    languages,
):
    """The pool never finished, so there is no answer to fall back on and the entry
    fails. What the pool part-wrote is still what the reader is looking at: it was never
    cleared to make room for a step that then produced nothing."""
    handle = FakeHandle(["half an "], error=POOL_MISSED)
    cascade = fake_cascade(
        settings,
        handles=[handle],
        client=FakeDirectClient([], error=InvalidProviderResponseError("boom", model="gpt-fast")),
    )
    reset = ResetHook()
    completion = cascade.stream_completion("prompt", languages["en"], on_reset=reset)

    with pytest.raises(BackendError):
        await drain(completion)
    assert reset.calls == 0


async def test_the_page_is_not_cleared_for_a_paid_step_that_has_written_nothing(
    settings,
    languages,
):
    """The reader keeps what the pool part-wrote until the paid answer is whole. The
    swap happens in one breath, so text from two models is still never spliced, and a
    paid step that produces nothing costs no one their page."""
    order: list[str] = []

    class WatchingReset(ResetHook):
        async def __call__(self) -> None:
            order.append("reset")
            await super().__call__()

    class WatchingClient(FakeDirectClient):
        async def stream(self, prompt, *, timeout=None, params=None):
            async for delta in super().stream(prompt, timeout=timeout, params=params):
                order.append(f"paid:{delta}")
                yield delta

    reset = WatchingReset()
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(["half an "], error=POOL_MISSED)],
        client=WatchingClient(["paid ", "answer"]),
    )
    completion = cascade.stream_completion("prompt", languages["en"], on_reset=reset)

    assert await drain(completion) == ["half an ", "paid ", "answer"]
    # Every paid delta is in hand before the page is touched.
    assert order == ["paid:paid ", "paid:answer", "reset"]


async def test_a_paid_answer_no_more_readable_than_the_one_it_took_over_gives_way_to_it(
    settings,
    languages,
):
    """A hand-over is a bet that the better model does better. Losing the analysis the
    reader already had when that bet does not pay is the one outcome worse than not
    asking, so the answer in hand wins a tie it never sought."""
    handle = FakeHandle(["free ", "answer"])
    cascade = fake_cascade(
        settings,
        handles=[handle],
        client=FakeDirectClient(["unreadable paid answer"]),
    )
    reset = ResetHook()
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        on_reset=reset,
        usable=lambda answer: "free" in answer,
        hand_over=lambda _answer: True,
    )

    assert await drain(completion) == ["free ", "answer"]
    assert reset.calls == 0
    assert completion.paid is False
    assert completion.llm_name == "pool-model"
    await completion.record_quality(1.0)
    assert handle.scores == [1.0]


async def test_a_budget_miss_still_buys_a_paid_answer_without_being_asked(
    settings,
    languages,
):
    """The two triggers are not the same road. Nothing answered, so there is nothing on
    the page worth keeping and nothing for the reader to decide about."""
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient(["paid ", "answer"]),
    )
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda _answer: True,
    )
    assert await drain(completion) == ["paid ", "answer"]
    assert cascade.broker.direct_calls == ["gpt-fast"]
    assert cascade.calls_today == 1


async def test_a_pool_only_call_never_reaches_the_paid_model(settings, languages):
    """The judgement asked beside the answer is a pool question by design: paying for
    one would spend the day's cap on every ordinary word, and the paid models are no
    better at it. A pool miss is an error here, never a reason to buy an answer."""
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(["free ", "answer"])],
        client=FakeDirectClient(["paid ", "answer"]),
    )
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        pool_only=True,
        usable=lambda _answer: False,
    )
    assert await drain(completion) == ["free ", "answer"]
    assert cascade.broker.direct_calls == []
    assert cascade.calls_today == 0


async def test_a_pool_only_call_that_misses_its_budget_fails_instead_of_buying_one(
    settings,
    languages,
):
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle([], error=BudgetMissError("pool budget spent"))],
        client=FakeDirectClient(["paid ", "answer"]),
    )
    completion = cascade.stream_completion("prompt", languages["en"], pool_only=True)
    with pytest.raises(BackendError):
        await drain(completion)
    assert cascade.broker.direct_calls == []


async def test_a_pool_answer_the_caller_can_use_never_steps_up(settings, languages):
    cascade = fake_cascade(settings, handles=[FakeHandle(["free ", "answer"])])
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda answer: "free" in answer,
    )
    assert await drain(completion) == ["free ", "answer"]
    assert cascade.broker.direct_calls == []


async def test_an_oversized_pool_answer_is_bounded_and_stands(settings, languages):
    """Truncated at the bound is one more way for an answer to be unreadable, and it
    buys a paid answer no more than any other: the prefix stays on the page, rated down
    and with its card failed."""
    oversized = "x" * (MAX_COMPLETE_ANSWER_CHARS + 500)
    handle = FakeHandle([oversized])
    cascade = fake_cascade(
        settings,
        handles=[handle],
        client=FakeDirectClient(["paid answer"]),
    )
    reset = ResetHook()

    deltas = await run(cascade, languages["en"], reset)

    assert len(deltas) == 1
    assert len(deltas[0]) == MAX_COMPLETE_ANSWER_CHARS
    assert reset.calls == 0
    assert cascade.broker.direct_calls == []
    assert handle.delivered == [oversized]
    assert handle.settled is True
    assert handle.scores == [0.0]


async def test_an_unusable_answer_stands_when_there_is_nothing_to_step_up_to(settings, languages):
    handle = FakeHandle(["free ", "answer"])
    cascade = fake_cascade(
        settings.model_copy(update={"api_model": ""}),
        handles=[handle],
        client=FakeDirectClient(),
    )
    reset = ResetHook()
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        on_reset=reset,
        usable=lambda _answer: False,
    )
    assert await drain(completion) == ["free ", "answer"]
    assert cascade.broker.direct_calls == []
    assert reset.calls == 0
    assert handle.scores == [0.0]


async def test_a_fault_is_not_paid_for(settings, languages):
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(["half "], error=StreamInterruptedError("died", llm_name="flash"))],
        client=FakeDirectClient(),
    )
    reset = ResetHook()
    with pytest.raises(BackendError):
        await run(cascade, languages["en"], reset)
    assert cascade.broker.direct_calls == []
    assert reset.calls == 0


@pytest.mark.parametrize("reason", ["empty_pool", "no_keys", "all_disabled", "excluded"])
async def test_a_pool_configuration_fault_never_steps_up(settings, languages, reason):
    error = NoLLMAvailableError("pool unavailable", reason=reason)
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(error=error)],
        client=FakeDirectClient(),
    )
    with pytest.raises(BackendError) as caught:
        await run(cascade, languages["en"])
    assert not isinstance(caught.value, BudgetMissError)
    assert cascade.broker.direct_calls == []
    assert cascade.calls_today == 0


async def test_a_stepped_up_answer_does_not_rate_the_pool(settings, languages):
    handle = FakeHandle(error=POOL_MISSED)
    cascade = fake_cascade(settings, handles=[handle], client=FakeDirectClient())
    completion = cascade.stream_completion("prompt", languages["en"])
    await drain(completion)
    await completion.record_quality(1.0)
    assert handle.scores == []


async def test_a_failed_answer_says_in_the_log_which_step_failed_and_after_how_long(
    settings,
    languages,
    caplog,
):
    """The reader is told one word — the entry failed — and `/api/status` keeps the
    reason only until the language's next call overwrites it. Without this line a
    production failure leaves nothing to diagnose it from."""
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient([], error=LLMTimeoutError("direct stream timed out")),
    )
    with (
        caplog.at_level(logging.WARNING, logger="echo_words.completion"),
        pytest.raises(BackendError),
    ):
        await drain(cascade.stream_completion("prompt", languages["en"], trace_id="entry-7"))

    assert "no answer for en" in caplog.text
    assert "paid model gpt-fast" in caplog.text
    assert "entry-7" in caplog.text
    assert "direct stream timed out" in caplog.text


async def test_the_step_up_says_which_answer_it_replaces_and_why(settings, languages, caplog):
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(["free ", "answer"])],
        client=FakeDirectClient(),
    )
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda _answer: True,
        hand_over=lambda _answer: True,
    )
    with caplog.at_level(logging.INFO, logger="echo_words.completion"):
        assert await drain(completion) == ["free ", "answer", "paid ", "answer"]
    assert (
        "the paid model takes over for en: the pool answer from pool-model is a declared"
        " misspelling"
    ) in caplog.text


async def test_an_unreadable_payload_says_in_the_log_that_the_card_was_left_failed(
    settings,
    languages,
    caplog,
):
    """The entry keeps an analysis whose payload failed, and the log says so: the card
    was lost to the payload, with the pool out of answers and no paid call made."""
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(["free ", "answer"])],
        client=FakeDirectClient(),
    )
    completion = cascade.stream_completion(
        "prompt",
        languages["en"],
        usable=lambda _answer: False,
        hand_over=lambda _answer: False,
    )
    with caplog.at_level(logging.INFO, logger="echo_words.completion"):
        assert await drain(completion) == ["free ", "answer"]
    assert "the pool answer from pool-model stands for en" in caplog.text
    assert "the card is left failed" in caplog.text
    assert cascade.broker.direct_calls == []
