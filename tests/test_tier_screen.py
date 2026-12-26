import argparse
import json

import httpx
import pytest
import tier_screen as screen

from echo_words.answer_parser import CARD_DELIMITER


def _record(arm: str, *, prompt: int, completion: int, tier: str | None = None) -> dict:
    return {
        "arm": arm,
        "fixture": "en-reluctant",
        "usage": {"prompt_tokens": prompt, "completion_tokens": completion},
        "service_tier": tier,
        "text": "",
    }


def test_every_arm_is_priced_at_the_tier_it_asks_for():
    for arm in screen.ARMS:
        assert (arm.model, arm.tier) in screen.PRICES


def test_a_call_is_priced_at_the_tier_the_provider_granted():
    # Asked for priority and served standard, a call is billed at the standard rate.
    granted = screen._cost(
        _record("sol-none-prio", prompt=1_000_000, completion=0, tier="priority")
    )
    refused = screen._cost(_record("sol-none-prio", prompt=1_000_000, completion=0, tier="default"))
    assert (granted, refused) == (8.00, 4.00)


def test_a_fast_mode_grant_is_priced_as_priority():
    fast = screen._cost(_record("luna6-none-prio", prompt=1_000_000, completion=0, tier="fast"))
    assert fast == 0.20


def test_reasoning_tokens_are_read_from_the_completion_details():
    usage = {
        "prompt_tokens": 300,
        "completion_tokens": 1800,
        "completion_tokens_details": {"reasoning_tokens": 1000},
    }
    assert screen._tokens(usage) == (300, 1800, 1000)
    assert screen._tokens(None) == (0, 0, 0)


def test_responses_usage_is_read_under_its_own_names():
    usage = {
        "input_tokens": 300,
        "output_tokens": 1800,
        "output_tokens_details": {"reasoning_tokens": 1000},
    }
    assert screen._tokens(usage) == (300, 1800, 1000)


def test_the_p90_is_read_off_the_sorted_values():
    assert screen._q([5.0, 1.0, 3.0, 2.0, 4.0, 6.0, 7.0, 8.0, 9.0, 10.0], 0.9) == 10.0


def test_the_detail_job_asks_the_production_deeper_article_prompt():
    fixture = screen.DETAIL_FIXTURES[0]
    assert "Analyse it in depth: reluctant" in screen.prompt_for("detail", fixture)


@pytest.mark.parametrize("fixture", screen.CARD_FIXTURES, ids=lambda fixture: fixture.id)
def test_the_card_job_asks_the_production_card_prompt(fixture):
    assert CARD_DELIMITER in screen.prompt_for("card", fixture)


def test_an_answer_without_a_payload_is_not_a_usable_card():
    record = {"arm": "haiku", "fixture": "card-en-reluctant", "text": "no payload here"}
    assert screen._card_usable(record) is False


def _sse(*events: dict) -> bytes:
    return b"".join(f"data: {json.dumps(event)}\n\n".encode() for event in events)


RESPONSES_STREAM = _sse(
    {"type": "response.created", "response": {"status": "in_progress", "output": []}},
    {"type": "response.output_text.delta", "delta": "Гла"},
    {"type": "response.output_text.delta", "delta": "гол"},
    {
        "type": "response.completed",
        "response": {
            "status": "completed",
            "service_tier": "priority",
            "output": [{"type": "message", "content": [{"type": "output_text", "text": "Глагол"}]}],
            "usage": {
                "input_tokens": 10,
                "output_tokens": 4,
                "output_tokens_details": {"reasoning_tokens": 2},
            },
        },
    },
)
CHAT_STREAM = (
    _sse(
        {"choices": [{"index": 0, "delta": {"content": "Гла"}}]},
        {"choices": [{"index": 0, "delta": {"content": "гол"}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 4}},
    )
    + b"data: [DONE]\n\n"
)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("label", "path", "stream"),
    [
        ("sol-low-prio", "/v1/responses", RESPONSES_STREAM),
        ("haiku", "/v1/chat/completions", CHAT_STREAM),
    ],
)
async def test_an_arm_is_asked_through_the_api_its_provider_speaks(
    monkeypatch, label, path, stream
):
    arm = screen.ARMS_BY_LABEL[label]
    monkeypatch.setenv(arm.endpoint[1], "fake-key")
    seen: list[tuple[str, dict]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        record = await screen.call(http, arm, "prompt", timeout=5.0)

    ((sent_path, body),) = seen
    assert sent_path == path
    assert record["text"] == "Глагол"
    assert screen._tokens(record["usage"])[:2] == (10, 4)
    if path.endswith("/responses"):
        assert body["reasoning"] == {"effort": "low"}
        assert body["service_tier"] == "priority"
        assert record["service_tier"] == "priority"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("label", "model", "effort"),
    [
        ("astra-low-prio", "gpt-6.2-astra", "low"),
        ("sol62-low-prio", "gpt-6.2-sol", "low"),
        ("luna6-none-prio", "gpt-6-luna", "none"),
        ("luna6-low-prio", "gpt-6-luna", "low"),
    ],
)
async def test_a_gpt6_arm_asks_its_model_for_its_effort_at_priority(
    monkeypatch, label, model, effort
):
    arm = screen.ARMS_BY_LABEL[label]
    monkeypatch.setenv(arm.endpoint[1], "fake-key")
    seen: list[tuple[str, dict]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=RESPONSES_STREAM
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        await screen.call(http, arm, "prompt", timeout=5.0)

    ((sent_path, body),) = seen
    assert sent_path == "/v1/responses"
    assert body["model"] == model
    assert body["reasoning"] == {"effort": effort}
    assert body["service_tier"] == "priority"
    assert "reasoning_effort" not in body


@pytest.mark.anyio
async def test_the_standard_tier_sol_arm_asks_low_effort_and_no_tier(monkeypatch):
    arm = screen.ARMS_BY_LABEL["sol62-low"]
    monkeypatch.setenv(arm.endpoint[1], "fake-key")
    seen: list[tuple[str, dict]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=RESPONSES_STREAM
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        await screen.call(http, arm, "prompt", timeout=5.0)

    ((sent_path, body),) = seen
    assert sent_path == "/v1/responses"
    assert body["model"] == "gpt-6.2-sol"
    assert body["reasoning"] == {"effort": "low"}
    assert "service_tier" not in body
    assert arm.tier == "default"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("label", "host", "path", "model", "key_ref"),
    [
        (
            "haiku55",
            "api.anthropic.com",
            "/v1/chat/completions",
            "claude-haiku-5-5",
            "ANTHROPIC_API_KEY",
        ),
        (
            "flash38",
            "generativelanguage.googleapis.com",
            "/v1beta/openai/chat/completions",
            "gemini-3.8-flash",
            "GEMINI_API_KEY",
        ),
    ],
)
async def test_a_cheaper_arm_asks_its_model_at_its_defaults(
    monkeypatch, label, host, path, model, key_ref
):
    arm = screen.ARMS_BY_LABEL[label]
    assert arm.endpoint[1] == key_ref
    monkeypatch.setenv(key_ref, "fake-key")
    seen: list[tuple[httpx.URL, dict]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.url, json.loads(request.content)))
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=CHAT_STREAM
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        record = await screen.call(http, arm, "prompt", timeout=5.0)

    ((url, body),) = seen
    assert (url.host, url.path) == (host, path)
    assert body["model"] == model
    assert body["stream_options"] == {"include_usage": True}
    assert not {"reasoning_effort", "reasoning", "service_tier", "thinking"} & body.keys()
    assert record["text"] == "Глагол"
    assert screen._tokens(record["usage"])[:2] == (10, 4)


@pytest.mark.anyio
async def test_a_run_record_names_the_prompt_it_asked(monkeypatch, tmp_path):
    fixture = screen.DETAIL_FIXTURES[0]
    arm = screen.ARMS[0]

    async def answer(http, called_arm, prompt, timeout):
        return {"first_s": 0.1, "total_s": 0.2, "text": "Глагол", "usage": None}

    monkeypatch.setattr(screen, "call", answer)
    args = argparse.Namespace(
        out=str(tmp_path),
        job="detail",
        fixture=[fixture.id],
        arm=[arm.label],
        tag="",
        timeout=5.0,
        pace=0.0,
    )
    await screen.run(args)

    (record,) = screen.load_results(tmp_path, "detail")
    prompt = screen.prompt_for("detail", fixture)
    assert record["prompt_sha"] == screen.prompt_sha(prompt)
    assert screen.prompt_sha(prompt) != screen.prompt_sha(prompt + " ")
