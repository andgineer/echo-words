import argparse
import asyncio

import backend_bench
import llmbroker
from backend_bench import resolve_paid


def test_a_paid_alias_is_asked_of_the_model_and_api_the_app_would_ask(monkeypatch, tmp_path):
    monkeypatch.setenv("LLMBROKER_HOME", str(tmp_path))
    row = next(row for row in llmbroker.curated_paid() if row.alias == "gpt")
    assert resolve_paid("gpt") == {
        "model": row.model,
        "base_url": row.provider.base_url,
        "api_key_ref": row.provider.api_key_ref,
        "api": row.provider.api,
    }
    assert resolve_paid(f"{row.provider.id}:some-model")["api"] == row.provider.api


def test_a_pool_model_is_asked_through_the_api_llmbroker_gives_its_row(monkeypatch, tmp_path):
    monkeypatch.setenv("LLMBROKER_HOME", str(tmp_path / "home"))
    pool = llmbroker.curated_pool().configs
    asked: dict[str, str] = {}

    class Client:
        def __init__(self, *, base_url, model, api, **_):
            asked[f"{base_url} {model}"] = api

        async def aclose(self):
            pass

    async def answer(*_):
        pass

    monkeypatch.setattr(backend_bench, "load_keys", lambda: {c.api_key_ref: "key" for c in pool})
    monkeypatch.setattr(backend_bench, "AsyncDirectClient", Client)
    monkeypatch.setattr(backend_bench, "stream_direct", answer)
    monkeypatch.setattr(
        backend_bench, "selected", lambda _: [("en", "word", "word", [], False, "card")]
    )
    monkeypatch.setattr(backend_bench, "log", lambda _: None)
    args = argparse.Namespace(
        model=None, tag=None, concurrency=1, pace=0, wait=1, retries=0, backoff=0
    )
    asyncio.run(backend_bench.run_free(args, tmp_path))
    assert asked == {f"{c.base_url} {c.model}": c.api for c in pool}
