from datetime import date
from types import SimpleNamespace

import pytest
from cascade_calls import ResetHook, drain, run
from fakes import POOL_MISSED, FakeDirectClient, FakeHandle, fake_cascade
from llmbroker import MissingKeyError, PoolModelError, UnknownModelError

from echo_words.broker import BackendError
from echo_words.cascade import Cascade
from echo_words.config import Settings

pytestmark = pytest.mark.anyio


async def test_the_model_that_answered_is_kept_for_the_status_view(settings, languages):
    cascade = fake_cascade(settings, handles=[FakeHandle(["ok"], llm_name="free-flash")])
    await run(cascade, languages["en"])
    call = cascade.last_calls["en"]
    assert call.llm_name == "free-flash"
    assert call.paid is False
    assert call.ok is True
    assert call.at is not None


async def test_the_last_call_is_kept_per_language(settings, languages):
    cascade = fake_cascade(
        settings,
        handles=[
            FakeHandle(["English"], llm_name="free-en"),
            FakeHandle(["Serbian"], llm_name="free-sr"),
        ],
    )
    await run(cascade, languages["en"])
    await run(cascade, languages["sr"])
    assert cascade.last_calls["en"].llm_name == "free-en"
    assert cascade.last_calls["sr"].llm_name == "free-sr"


async def test_a_step_up_is_kept_under_the_alias_that_answered(settings, languages):
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient(),
    )
    await run(cascade, languages["sr"])
    call = cascade.last_calls["sr"]
    assert call.llm_name == "gpt-fast"
    assert call.paid is True


async def test_a_failure_is_kept_too(settings, languages):
    cascade = fake_cascade(settings, handles=[FakeHandle(error=POOL_MISSED)])
    paidless = Cascade(cascade.broker, settings.model_copy(update={"api_model": ""}))
    with pytest.raises(BackendError, match="no paid model"):
        await run(paidless, languages["en"])
    assert paidless.last_calls["en"].ok is False
    assert "no paid model" in paidless.last_calls["en"].error


async def test_without_a_paid_alias_a_pool_miss_is_a_failure(settings, languages):
    cascade = fake_cascade(
        settings.model_copy(update={"api_model": ""}),
        handles=[FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient(),
    )
    with pytest.raises(BackendError, match="no paid model"):
        await run(cascade, languages["en"])
    assert cascade.broker.direct_calls == []


async def test_without_a_paid_alias_a_deeper_analysis_is_refused(settings, languages):
    cascade = fake_cascade(settings.model_copy(update={"api_model": ""}))
    with pytest.raises(BackendError, match="no paid model"):
        cascade.stream_paid("prompt", languages["en"], detail=True)


async def test_without_a_detail_model_only_the_deeper_analysis_is_refused(settings, languages):
    cascade = fake_cascade(settings.model_copy(update={"detail_model": ""}))
    with pytest.raises(BackendError, match="no paid model"):
        cascade.stream_paid("prompt", languages["en"], detail=True)
    assert cascade.paid_refusal(languages["en"]) is None


async def test_direct_missing_key_refuses_explicit_paid_work_before_it_is_queued(
    settings,
    languages,
):
    cascade = fake_cascade(settings)
    cascade.broker.snapshot_value = SimpleNamespace(
        providers_usable=1,
        providers_total=1,
        degraded=False,
        missing_keys=(),
        direct_missing_keys=(
            SimpleNamespace(
                api_key_ref="PAID_KEY",
                help="configure it here",
                entry_names=("gpt-fast",),
            ),
        ),
    )

    refusal = await cascade.refresh_paid_availability(languages["en"])

    assert str(refusal) == "the paid model is missing PAID_KEY: configure it here"


async def test_a_missing_key_for_the_detail_model_refuses_only_the_deeper_analysis(
    settings,
    languages,
):
    cascade = fake_cascade(settings)
    cascade.broker.snapshot_value = SimpleNamespace(
        providers_usable=1,
        providers_total=1,
        degraded=False,
        missing_keys=(),
        direct_missing_keys=(
            SimpleNamespace(api_key_ref="SOL_KEY", help="", entry_names=("gpt-mini",)),
        ),
    )

    refusal = await cascade.refresh_paid_availability(languages["en"], detail=True)
    assert str(refusal) == "the paid model is missing SOL_KEY"
    assert await cascade.refresh_paid_availability(languages["en"]) is None


async def test_a_step_up_spends_from_the_same_wallet_as_the_deeper_analysis(settings, languages):
    capped = settings.model_copy(update={"api_daily_cap": 1})
    cascade = fake_cascade(
        capped,
        handles=[FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient(),
    )
    await run(cascade, languages["en"])
    assert cascade.calls_today == 1
    with pytest.raises(BackendError, match="cap"):
        cascade.stream_paid("prompt", languages["en"], detail=True)


async def test_a_pool_miss_past_the_cap_fails_instead_of_paying(settings, languages):
    capped = settings.model_copy(update={"api_daily_cap": 1})
    cascade = fake_cascade(
        capped,
        handles=[FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient(),
    )
    await drain(cascade.stream_paid("prompt", languages["en"]))
    reset = ResetHook()
    with pytest.raises(BackendError, match="cap"):
        await run(cascade, languages["en"], reset)
    assert cascade.broker.direct_calls == ["gpt-fast"]
    assert cascade.calls_today == 1
    assert reset.calls == 0


async def test_an_unlimited_cap_never_refuses(settings: Settings, languages, monkeypatch):
    monkeypatch.setattr("echo_words.cascade.utc_today", lambda: date(2026, 8, 19))
    unlimited = settings.model_copy(update={"api_daily_cap": 0})
    cascade = fake_cascade(unlimited, client=FakeDirectClient())
    for _ in range(3):
        await drain(cascade.stream_paid("prompt", languages["en"]))
    assert cascade.calls_today == 3
    monkeypatch.setattr("echo_words.cascade.utc_today", lambda: date(2026, 8, 20))
    await drain(cascade.stream_paid("prompt", languages["en"], detail=True, reported=False))
    assert cascade.calls_today == 1


async def test_a_language_with_its_own_model_cannot_pay_past_the_off_switch(settings, languages):
    paidless = settings.model_copy(update={"api_model": ""})
    cascade = fake_cascade(
        paidless,
        handles=[FakeHandle(error=POOL_MISSED)],
        client=FakeDirectClient(),
    )
    assert languages["sr"].api_model == "gpt-fast"
    with pytest.raises(BackendError, match="no paid model"):
        await run(cascade, languages["sr"])
    assert cascade.broker.direct_calls == []


@pytest.mark.parametrize(
    "error",
    [
        UnknownModelError("no such alias"),
        PoolModelError("that alias is a pool model"),
        MissingKeyError("no key for that provider"),
    ],
)
async def test_an_unresolvable_paid_alias_does_not_spend_the_wallet(
    settings,
    languages,
    error,
):
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle(error=POOL_MISSED)],
        direct_error=error,
    )
    with pytest.raises(BackendError, match="unreachable"):
        await run(cascade, languages["en"])
    assert cascade.calls_today == 0


async def test_calls_today_rolls_over_in_utc_when_read(settings, languages, monkeypatch):
    current_day = [date(2026, 8, 19)]
    monkeypatch.setattr("echo_words.cascade.utc_today", lambda: current_day[0])
    cascade = fake_cascade(settings, client=FakeDirectClient())
    await drain(cascade.stream_paid("prompt", languages["en"]))
    assert cascade.calls_today == 1
    current_day[0] = date(2026, 8, 20)
    assert cascade.calls_today == 0
