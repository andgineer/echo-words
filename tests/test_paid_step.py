import logging

import pytest
from cascade_calls import drain, run
from fakes import POOL_MISSED, FakeDirectClient, FakeHandle, fake_cascade
from llmbroker import LLMTimeoutError

from echo_words.answer_parser import MAX_COMPLETE_ANSWER_CHARS
from echo_words.broker import BackendError

pytestmark = pytest.mark.anyio


async def test_an_oversized_paid_answer_is_bounded(settings, languages):
    oversized = "x" * (MAX_COMPLETE_ANSWER_CHARS + 500)
    cascade = fake_cascade(settings, client=FakeDirectClient([oversized]))

    deltas = await drain(cascade.stream_paid("prompt", languages["en"]))

    assert len(deltas) == 1
    assert len(deltas[0]) == MAX_COMPLETE_ANSWER_CHARS


async def test_the_language_names_which_paid_model_it_steps_up_to(settings, languages):
    named = settings.model_copy(update={"api_model": "gpt-default"})
    cascade = fake_cascade(
        named,
        handles=[FakeHandle(error=POOL_MISSED), FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient(),
    )
    await run(cascade, languages["en"])
    await run(cascade, languages["sr"])
    assert cascade.broker.direct_calls == ["gpt-default", "gpt-fast"]


async def test_the_deeper_analysis_goes_straight_to_its_own_model_with_its_parameters(
    settings,
    languages,
):
    cascade = fake_cascade(settings, client=FakeDirectClient(["deep ", "brief"]))
    completion = cascade.stream_paid("prompt", languages["sr"], detail=True)
    assert await drain(completion) == ["deep ", "brief"]
    assert cascade.broker.direct_calls == ["gpt-mini"]
    assert cascade.broker.client.calls[0]["params"] == settings.detail_params
    assert cascade.calls_today == 1
    assert cascade.last_calls["sr"].llm_name == "gpt-mini"
    assert cascade.last_calls["sr"].paid is True


async def test_a_card_rebuild_asks_the_languages_model_at_its_defaults(settings, languages):
    cascade = fake_cascade(settings, client=FakeDirectClient(["rebuilt"]))
    await drain(cascade.stream_paid("prompt", languages["sr"]))
    assert cascade.broker.direct_calls == ["gpt-fast"]
    assert cascade.broker.client.calls[0]["params"] is None


async def test_a_step_up_asks_the_languages_model_at_its_defaults(settings, languages):
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient(),
    )
    await run(cascade, languages["en"])
    assert cascade.broker.direct_calls == ["gpt-fast"]
    assert cascade.broker.client.calls[0]["params"] is None


async def test_the_paid_step_reports_whether_it_ever_wrote_a_token(
    settings,
    languages,
    caplog,
):
    """The direct client journals nothing, so how long the paid model took and whether
    it spoke at all is measured here or nowhere."""
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient([], error=LLMTimeoutError("direct stream timed out")),
    )
    with (
        caplog.at_level(logging.INFO, logger="echo_words.paid_step"),
        pytest.raises(BackendError),
    ):
        await run(cascade, languages["en"])
    assert "the paid model gpt-fast: first token after never" in caplog.text

    caplog.clear()
    answering = fake_cascade(
        settings,
        handles=[FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient(),
    )
    with caplog.at_level(logging.INFO, logger="echo_words.paid_step"):
        await run(answering, languages["en"])
    assert "first token after 0.0 s" in caplog.text
