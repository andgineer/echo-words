import asyncio
import json
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from fakes import FakeBroker, FakeDirectClient, FakeHandle
from fastapi.testclient import TestClient

from echo_words import __version__
from echo_words.anki_store import SyncState
from echo_words.api import SubmissionRegistry, create_app
from echo_words.backend import CallRecord, PaidRefusedError
from echo_words.broker import BackendError, paid_aliases
from echo_words.config import Settings
from echo_words.events import EventHub
from echo_words.languages import (
    MAX_CONTEXT_LENGTH,
    MAX_TEXT_LENGTH,
    MAX_WORD_LENGTH,
    LanguagesConfigError,
    load_languages,
)
from echo_words.prompt import CARD_DELIMITER, build_prompt


class BlockingHandle:
    def __init__(self) -> None:
        self.llm_name = "waiting-model"
        self.started = threading.Event()
        self.release = threading.Event()
        self._iterator = self._stream()

    def __aiter__(self):
        return self._iterator

    async def _stream(self):
        self.started.set()
        yield "<b>part"
        while not self.release.is_set():
            await asyncio.sleep(0.01)
        yield "ial</b>"

    async def aclose(self):
        await self._iterator.aclose()

    async def record_quality(self, _score):
        return None


def submit(client: TestClient, **body):
    return client.post("/api/words", json={"lang": "en", **body})


def recent_entry(client: TestClient, entry_id: str):
    return next(
        entry for entry in client.get("/api/words/recent").json() if entry["entry_id"] == entry_id
    )


def test_health_answers_without_any_backend(client: TestClient):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_languages_feed_the_selector(client: TestClient):
    response = client.get("/api/languages")
    assert response.status_code == 200
    assert response.json() == [
        {"code": "en", "name": "English"},
        {"code": "de", "name": "Deutsch"},
        {"code": "sr", "name": "Српски"},
    ]


def test_a_single_unfinished_entry_can_be_recovered_without_downloading_history(client: TestClient):
    accepted = submit(client, word="word").json()
    pipeline = client.app.state.pipeline
    client.portal.call(pipeline.join)
    entry_id = accepted["entry_id"]
    expected = recent_entry(client, entry_id)
    assert client.get(f"/api/words/{entry_id}").json() == expected
    pipeline.detail.pending.add(entry_id)
    assert client.get(f"/api/words/{entry_id}").json()["detail_pending"] is True
    assert client.get("/api/words/expired").status_code == 410


def test_accepted_submission_names_the_resolved_language(client: TestClient):
    response = submit(client, word="receive")
    assert response.status_code == 200
    body = response.json()
    assert list(body) == ["entry_id", "word", "lookup_only", "reverse"]
    assert body["reverse"] is None
    entry = recent_entry(client, body["entry_id"])
    assert entry["word"] == "receive"
    assert entry["lang"] == "en"
    assert entry["language"] == "English"
    assert entry["lookup_only"] is False
    assert entry["context"] == ""


def test_every_entry_gets_its_own_id(client: TestClient):
    first = submit(client, word="receive").json()["entry_id"]
    second = submit(client, word="receive").json()["entry_id"]
    assert first != second


def test_retried_request_id_returns_the_first_entry_without_rerunning_pipeline(client: TestClient):
    pipeline = client.app.state.pipeline
    pipeline.enqueue = AsyncMock(wraps=pipeline.enqueue)
    body = {
        "word": "receive",
        "request_id": "a7237d5b-2b51-443d-bdb7-1b6e4259d10a",
    }

    first = submit(client, **body)
    retried = submit(client, **body)

    assert first.status_code == 200
    assert retried.status_code == 200
    assert retried.json() == first.json()
    pipeline.enqueue.assert_awaited_once()


def test_request_id_cannot_be_reused_for_different_work(client: TestClient):
    request_id = "a7237d5b-2b51-443d-bdb7-1b6e4259d10a"
    first = submit(client, word="receive", request_id=request_id)
    conflict = submit(client, word="another", request_id=request_id)

    assert first.status_code == 200
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": "request_id was already used for another submission"}


def test_distinct_request_ids_preserve_normal_duplicate_word_submissions(client: TestClient):
    first = submit(
        client,
        word="receive",
        request_id="a7237d5b-2b51-443d-bdb7-1b6e4259d10a",
    )
    second = submit(
        client,
        word="receive",
        request_id="31471d2e-eb22-46ba-8544-401ea599ee3c",
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["entry_id"] != second.json()["entry_id"]


@pytest.mark.anyio
async def test_submission_receipts_expire_on_a_deterministic_retry_window():
    now = [100.0]
    registry = SubmissionRegistry(ttl_seconds=10, max_entries=2, clock=lambda: now[0])
    enqueue = AsyncMock(return_value=SimpleNamespace(entry_id="first"))
    request_id = UUID("a7237d5b-2b51-443d-bdb7-1b6e4259d10a")
    fingerprint = ("en", "receive", False, "")

    assert await registry.accept(request_id, fingerprint, enqueue) == "first"
    now[0] = 109.0
    assert await registry.accept(request_id, fingerprint, enqueue) == "first"
    enqueue.return_value = SimpleNamespace(entry_id="after-expiry")
    now[0] = 110.0
    assert await registry.accept(request_id, fingerprint, enqueue) == "after-expiry"
    assert enqueue.await_count == 2


@pytest.mark.anyio
async def test_submission_receipts_evict_the_oldest_at_the_hard_limit():
    now = [100.0]
    registry = SubmissionRegistry(ttl_seconds=100, max_entries=2, clock=lambda: now[0])
    ids = [
        UUID("a7237d5b-2b51-443d-bdb7-1b6e4259d10a"),
        UUID("31471d2e-eb22-46ba-8544-401ea599ee3c"),
        UUID("dd0cf2cd-f176-46f4-8c3a-5730896d72c6"),
    ]
    enqueue = AsyncMock()
    for index, request_id in enumerate(ids):
        enqueue.return_value = SimpleNamespace(entry_id=f"entry-{index}")
        await registry.accept(request_id, ("en", f"word-{index}", False, ""), enqueue)
        now[0] += 1

    enqueue.return_value = SimpleNamespace(entry_id="oldest-again")
    result = await registry.accept(ids[0], ("en", "word-0", False, ""), enqueue)

    assert result == "oldest-again"
    assert enqueue.await_count == 4


@pytest.mark.anyio
async def test_submission_receipt_lock_coalesces_concurrent_same_id_retries():
    registry = SubmissionRegistry(ttl_seconds=10, max_entries=2)
    request_id = UUID("a7237d5b-2b51-443d-bdb7-1b6e4259d10a")
    started = asyncio.Event()
    release = asyncio.Event()

    async def enqueue():
        started.set()
        await release.wait()
        return SimpleNamespace(entry_id="one-entry")

    first = asyncio.create_task(registry.accept(request_id, ("en", "word", False, ""), enqueue))
    await started.wait()
    retry = asyncio.create_task(registry.accept(request_id, ("en", "word", False, ""), enqueue))
    release.set()

    assert await asyncio.gather(first, retry) == ["one-entry", "one-entry"]


def test_recent_words_carries_the_text_so_far_while_a_word_is_in_progress(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
):
    handle = BlockingHandle()
    broker = FakeBroker(handles=[handle])
    monkeypatch.setattr("echo_words.api.create_broker", lambda *_args: broker)
    with TestClient(create_app(settings.model_copy(update={"api_model": ""}))) as live_client:
        entry_id = submit(live_client, word="partial").json()["entry_id"]
        assert handle.started.wait(timeout=1)
        deadline = time.monotonic() + 1
        recent = []
        while time.monotonic() < deadline:
            recent = live_client.get("/api/words/recent").json()
            if recent and recent[0]["text"]:
                break
            time.sleep(0.01)
        assert recent[0]["entry_id"] == entry_id
        assert recent[0]["status"] == "pending"
        assert recent[0]["text"] == "<b>part</b>"

        handle.release.set()
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            recent = live_client.get("/api/words/recent").json()
            if recent[0]["status"] == "done":
                break
            time.sleep(0.01)
        assert recent[0]["text"] == "<b>partial</b>"


def test_question_mark_prefix_means_lookup_only(client: TestClient):
    accepted = submit(client, word="? receive").json()
    # The receipt says what the submission became, so the page never has to strip the
    # shortcut itself to know what to put in the rail.
    assert accepted["word"] == "receive"
    assert accepted["lookup_only"] is True
    entry = recent_entry(client, accepted["entry_id"])
    assert entry["word"] == "receive"
    assert entry["lookup_only"] is True


def test_lookup_only_flag_is_honored(client: TestClient):
    entry_id = submit(client, word="receive", lookup_only=True).json()["entry_id"]
    assert recent_entry(client, entry_id)["lookup_only"] is True


def test_context_travels_with_the_word_sanitized(client: TestClient):
    entry_id = submit(client, word="bucket", context="  he kicked  the\tbucket ").json()["entry_id"]
    entry = recent_entry(client, entry_id)
    assert entry["word"] == "bucket"
    assert entry["context"] == "he kicked the bucket"


def test_context_is_capped(client: TestClient):
    entry_id = submit(client, word="bucket", context="x" * (MAX_CONTEXT_LENGTH + 100)).json()[
        "entry_id"
    ]
    assert len(recent_entry(client, entry_id)["context"]) == MAX_CONTEXT_LENGTH


def test_unknown_control_entries_are_expired(client: TestClient):
    for action in ("switch", "rebuild", "detail", "delete-card"):
        response = client.post(f"/api/words/unknown/{action}")
        assert response.status_code == 410
        assert response.json()["detail"] == "request expired"


def test_deleting_a_card_names_the_word_whose_note_went(client: TestClient):
    pipeline = client.app.state.pipeline
    pipeline.controls.delete = AsyncMock(return_value="give up")

    response = client.post("/api/words/entry/delete-card")

    assert response.status_code == 200
    assert response.json() == {"deleted": "give up"}
    assert pipeline.controls.delete.await_args.args == ("entry",)


def test_deleting_a_card_that_is_not_there_says_so_instead_of_nothing(client: TestClient):
    """The note may have gone from Anki itself; a confirmed deletion answered with
    silence leaves the reader unable to tell that from a working button."""
    pipeline = client.app.state.pipeline
    pipeline.controls.delete = AsyncMock(side_effect=BackendError("there is nothing to delete"))

    response = client.post("/api/words/entry/delete-card")

    assert response.status_code == 409
    assert "nothing to delete" in response.json()["detail"]


def test_stats_keep_collection_windows_separate_from_startup_counters(
    settings: Settings,
):
    with TestClient(create_app(settings)) as live_client:

        async def counts(_decks):
            return {
                "en": {"today": 2, "last_7_days": 5, "all_time": 10},
                "de": {"today": 0, "last_7_days": 1, "all_time": 3},
                "sr": {"today": 1, "last_7_days": 1, "all_time": 1},
            }

        live_client.app.state.anki.note_counts = counts
        live_client.app.state.pipeline.history.bump("en", "lookup")
        response = live_client.get("/api/stats")

    assert response.status_code == 200
    assert response.json()["languages"]["en"] == {
        "name": "English",
        "today": 2,
        "last_7_days": 5,
        "all_time": 10,
        "lookup_only": 1,
    }
    assert response.json()["session_counters_since"] == "startup"


def test_status_reports_pool_keys_cap_memory_journal_and_anki_state(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
):
    missing = SimpleNamespace(api_key_ref="FREE_KEY", help="get a free key", entry_names=("free",))
    direct = SimpleNamespace(
        api_key_ref="PAID_KEY",
        help="get a paid key",
        entry_names=("gpt-fast",),
    )
    snapshot = SimpleNamespace(
        providers_usable=1,
        providers_total=2,
        degraded=True,
        missing_keys=(missing,),
        direct_missing_keys=(direct,),
    )
    fallback_at = datetime(2026, 8, 18, tzinfo=UTC)
    journal_stat = SimpleNamespace(
        total=3,
        last_at=fallback_at,
        last_status=SimpleNamespace(value="ok"),
    )
    broker = FakeBroker(snapshot=snapshot, stats={"vocab-de": {"journal-model": journal_stat}})
    monkeypatch.setattr("echo_words.api.create_broker", lambda *_args: broker)

    with TestClient(create_app(settings.model_copy(update={"api_daily_cap": 4}))) as live_client:
        live_client.app.state.cascade.last_calls["en"] = CallRecord(
            "memory-model",
            False,
            True,
            datetime(2026, 8, 19, tzinfo=UTC),
        )
        live_client.app.state.cascade._paid_calls = 4
        live_client.app.state.anki.sync_error = "Anki requires a one-way full sync"
        live_client.app.state.anki.status = AsyncMock(
            return_value=SyncState(
                enabled=True,
                last_result="full-sync-required",
                last_sync_at=datetime(2026, 8, 19, tzinfo=UTC),
                unsynced_changes=True,
                full_sync_required=True,
            ),
        )
        response = live_client.get("/api/status")

    body = response.json()
    assert body["pool"] == {
        "available": True,
        "providers_usable": 1,
        "providers_total": 2,
        "degraded": True,
        "missing_keys": [
            {"api_key_ref": "FREE_KEY", "help": "get a free key", "entry_names": ["free"]},
        ],
        "direct_missing_keys": [
            {
                "api_key_ref": "PAID_KEY",
                "help": "get a paid key",
                "entry_names": ["gpt-fast"],
            },
        ],
    }
    assert body["paid_calls"] == {"today": 4, "daily_cap": 4}
    assert body["languages"]["en"]["paid_available_today"] is False
    assert body["languages"]["en"]["last_call"]["model"] == "memory-model"
    assert body["languages"]["de"]["last_call"] == {
        "model": "journal-model",
        "paid": False,
        "ok": True,
        "at": fallback_at.isoformat(),
        "error": None,
        "source": "journal",
    }
    assert body["anki"]["unsynced_changes"] is True
    assert body["anki"]["full_sync_required"] is True


def test_status_reports_a_healthy_pool(monkeypatch: pytest.MonkeyPatch, settings: Settings):
    snapshot = SimpleNamespace(
        providers_usable=3,
        providers_total=3,
        degraded=False,
        missing_keys=(),
        direct_missing_keys=(),
    )
    monkeypatch.setattr(
        "echo_words.api.create_broker",
        lambda *_args: FakeBroker(snapshot=snapshot),
    )
    with TestClient(create_app(settings)) as live_client:
        pool = live_client.get("/api/status").json()["pool"]

    assert pool["providers_usable"] == 3
    assert pool["providers_total"] == 3
    assert pool["degraded"] is False


def test_unknown_language_gets_a_hint_and_no_processing(client: TestClient):
    response = submit(client, word="bonjour", lang="fr")
    assert response.status_code == 400
    assert response.json()["detail"] == "Unknown language “fr” — pick one from the list."


def test_the_word_is_validated_for_the_selected_language(client: TestClient):
    response = submit(client, word="слово", lang="en", shape="unit")
    assert response.status_code == 400
    assert response.json()["detail"] == "“English” needs the Latin script."


def test_serbian_takes_cyrillic(client: TestClient):
    assert submit(client, word="Београд", lang="sr").status_code == 200


def test_an_absurd_body_is_refused_before_the_hints(client: TestClient):
    response = submit(client, word="x" * (MAX_TEXT_LENGTH * 4 + 1))
    assert response.status_code == 422
    huge_context = submit(client, word="bucket", context="x" * (MAX_CONTEXT_LENGTH * 4 + 1))
    assert huge_context.status_code == 422


def test_a_merely_long_word_still_gets_the_short_hint(client: TestClient):
    response = submit(client, word="a" * (MAX_WORD_LENGTH + 1))
    assert response.status_code == 400
    assert response.json()["detail"].startswith("Too long")


def test_empty_word_gets_a_hint(client: TestClient):
    response = submit(client, word="   ")
    assert response.status_code == 400
    assert response.json()["detail"] == "Enter a word."


def test_hints_follow_the_interface_language(client: TestClient):
    russian = {"Accept-Language": "ru-RU,ru;q=0.9"}
    word = client.post(
        "/api/words",
        json={"lang": "en", "word": "слово", "shape": "unit"},
        headers=russian,
    )
    assert word.json()["detail"] == "Для «English» нужна латиница."

    language = client.post("/api/words", json={"lang": "fr", "word": "bonjour"}, headers=russian)
    assert language.json()["detail"] == "Неизвестный язык «fr» — выберите язык из списка."


def test_built_page_is_served_at_the_root(client: TestClient):
    response = client.get("/")
    assert response.status_code == 200
    assert "echo-words" in response.text


def test_audio_endpoint_serves_only_generated_bare_filenames(
    client: TestClient,
    settings: Settings,
):
    audio_dir = settings.data_dir / "audio"
    audio_dir.mkdir(parents=True)
    name = "pronunciation-aabbccddeeff00112233.mp3"
    (audio_dir / name).write_bytes(b"mp3")

    response = client.get(f"/api/audio/{name}")

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.content == b"mp3"
    assert client.get("/api/audio/not-generated.mp3").status_code == 404
    assert client.get("/api/audio/%2E%2E%2Fsecret").status_code == 404


def test_app_starts_without_a_built_page(settings: Settings, tmp_path: Path):
    app = create_app(settings.model_copy(update={"static_dir": tmp_path / "never-built"}))
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/").status_code == 404


def test_missing_languages_config_stops_the_startup(tmp_path: Path):
    app = create_app(Settings(_env_file=None, languages_config=tmp_path / "absent.toml"))
    with pytest.raises(LanguagesConfigError), TestClient(app):
        pass  # pragma: no cover


def test_unexpected_voice_provisioning_failure_never_breaks_shutdown(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
):
    async def fail_voice_provisioning(*_args, **_kwargs):
        raise RuntimeError("unexpected provisioning fault")

    monkeypatch.setattr("echo_words.api.prepare_configured_voices", fail_voice_provisioning)

    with TestClient(create_app(settings)) as live_client:
        assert live_client.get("/api/health").status_code == 200

    assert "Piper voice provisioning failed unexpectedly" in caplog.text


@pytest.mark.anyio
async def test_sse_endpoint_frames_events_keeps_alive_and_cleans_up_subscribers(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
):
    monkeypatch.setattr("echo_words.api.SSE_KEEP_ALIVE_SECONDS", 0.001)
    hub = EventHub()
    app = create_app(settings)
    route = next(route for route in app.routes if getattr(route, "path", None) == "/api/events")
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(events=hub)))
    response = await route.endpoint(request)

    assert response.media_type == "text/event-stream"
    assert response.headers["content-type"] == "text/event-stream; charset=utf-8"
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"

    stream = response.body_iterator
    assert await anext(stream) == ": keep-alive\n\n"
    assert hub.subscriber_count == 1
    await hub.publish("update", {"entry_id": "one", "text": "слово"})
    assert await anext(stream) == ('event: update\ndata: {"entry_id":"one","text":"слово"}\n\n')

    await stream.aclose()
    assert hub.subscriber_count == 0


def test_an_ordinary_multi_word_submission_has_no_client_intent(client: TestClient):
    pipeline = client.app.state.pipeline
    pipeline.enqueue = AsyncMock(wraps=pipeline.enqueue)

    entry_id = submit(client, word="Er steht jeden Morgen um sechs auf.", lang="de").json()[
        "entry_id"
    ]

    assert pipeline.enqueue.await_args.args[1] == "Er steht jeden Morgen um sechs auf."
    assert pipeline.enqueue.await_args.kwargs["intent"] is None
    entry = recent_entry(client, entry_id)
    assert entry["shape"] is None
    assert entry["lookup_only"] is False


def test_exactly_one_word_is_promoted_to_known_unit_intent(client: TestClient):
    pipeline = client.app.state.pipeline
    pipeline.enqueue = AsyncMock(wraps=pipeline.enqueue)

    submit(client, word="Straße.", lang="de")
    assert pipeline.enqueue.await_args.args[1] == "Straße"
    assert pipeline.enqueue.await_args.kwargs["intent"] == "unit"

    submit(client, word="«Како?»", lang="sr")
    assert pipeline.enqueue.await_args.args[1] == "Како"
    assert pipeline.enqueue.await_args.kwargs["intent"] == "unit"


def test_punctuation_alone_is_refused_as_empty(client: TestClient):
    response = submit(client, word="...", lang="de")
    assert response.status_code == 400
    assert response.json()["detail"] == "Enter a word."


def test_an_ordinary_collocation_remains_undecided(client: TestClient):
    pipeline = client.app.state.pipeline
    pipeline.enqueue = AsyncMock(wraps=pipeline.enqueue)

    submit(client, word="Rad fahren", lang="de")

    assert pipeline.enqueue.await_args.args[1] == "Rad fahren"
    assert pipeline.enqueue.await_args.kwargs["intent"] is None


def test_a_chip_carries_unit_intent_and_no_client_forced_text_is_accepted(client: TestClient):
    pipeline = client.app.state.pipeline
    pipeline.enqueue = AsyncMock(wraps=pipeline.enqueue)

    accepted = submit(client, word="не пада ми на памет", lang="sr", shape="unit")
    assert accepted.status_code == 200
    assert pipeline.enqueue.await_args.kwargs["intent"] == "unit"

    rejected = submit(client, word="не пада ми на памет", lang="sr", shape="text")
    assert rejected.status_code == 422


def test_a_five_word_label_is_validated_as_a_word_when_the_tap_says_so(client: TestClient):
    response = submit(client, word="a" * (MAX_WORD_LENGTH + 1) + " word", lang="en", shape="unit")
    assert response.status_code == 400
    assert response.json()["detail"].startswith("Too long")


def test_an_over_long_text_is_refused_with_a_hint_not_a_422(client: TestClient):
    response = submit(client, word="Der Zug, " * 60, lang="de")
    assert response.status_code == 400
    assert response.json()["detail"] == (
        f"This text is too long: no more than {MAX_TEXT_LENGTH} characters."
    )


def test_running_text_is_cleaned_before_it_is_validated_and_stored(client: TestClient):
    entry_id = submit(
        client,
        word="Der Zug\u202e kommt\n\n heute  an, sagt sie.",
        lang="de",
    ).json()["entry_id"]
    assert recent_entry(client, entry_id)["word"] == "Der Zug kommt heute an, sagt sie."


def test_the_control_endpoints_pass_the_interface_language_down(client: TestClient):
    russian = {"Accept-Language": "ru-RU,ru;q=0.9"}
    pipeline = client.app.state.pipeline
    pipeline.controls.rebuild = AsyncMock(side_effect=KeyError("request expired"))
    pipeline.detail.request = AsyncMock(side_effect=KeyError("request expired"))

    client.post("/api/words/entry/rebuild", headers=russian)
    client.post("/api/words/entry/detail", headers=russian)

    assert pipeline.controls.rebuild.await_args.kwargs["locale"] == "ru"
    assert pipeline.detail.request.await_args.kwargs["locale"] == "ru"


@pytest.mark.parametrize("reason", ["cap", "unavailable"])
def test_a_refused_paid_call_carries_its_code_for_the_page_to_word(client: TestClient, reason):
    pipeline = client.app.state.pipeline
    refused = PaidRefusedError(reason, "why, for whoever reads the response")
    pipeline.controls.rebuild = AsyncMock(side_effect=refused)
    pipeline.detail.request = AsyncMock(side_effect=refused)

    for control in ("rebuild", "detail"):
        response = client.post(f"/api/words/e1/{control}")
        assert response.status_code == 409
        assert response.json() == {
            "detail": "why, for whoever reads the response",
            "reason": reason,
        }


def test_a_missing_paid_model_refuses_the_deeper_article_by_its_code(client: TestClient):
    cascade = client.app.state.pipeline.cascade
    cascade.settings = cascade.settings.model_copy(update={"detail_model": "", "api_model": ""})
    response = client.post("/api/words/e1/detail", json={"lang": "en", "word": "house"})
    assert (response.status_code, response.json()["reason"]) == (409, "unavailable")


def test_the_detail_endpoint_hands_down_the_pages_copy_of_the_entry(client: TestClient):
    pipeline = client.app.state.pipeline
    pipeline.detail.request = AsyncMock(return_value={"entry_id": "e1", "queued": True})
    languages = client.app.state.languages

    client.post(
        "/api/words/e1/detail",
        json={"lang": "en", "word": "  house ", "context": "two\u202e houses"},
    )
    client.post("/api/words/e1/detail")

    with_copy, without = pipeline.detail.request.await_args_list
    restored = with_copy.kwargs["restored"]
    assert restored.language == languages["en"]
    assert restored.word == "house"
    assert restored.context == "two houses"
    assert without.kwargs["restored"] is None


def test_the_pages_copy_names_a_language_the_server_still_has(client: TestClient):
    response = client.post("/api/words/e1/detail", json={"lang": "fr", "word": "maison"})
    assert response.status_code == 400
    assert response.json()["detail"] == "Unknown language “fr” — pick one from the list."


def test_a_restarted_server_still_writes_the_article_for_the_pages_copy(client: TestClient):
    response = client.post(
        "/api/words/e1/detail",
        json={"lang": "en", "word": "house", "context": ""},
    )
    assert response.json() == {"entry_id": "e1", "queued": True}
    # A card control has nothing of the note behind it and still says so.
    assert client.post("/api/words/e1/delete-card").status_code == 410


def test_a_retried_request_id_with_a_different_shape_conflicts(client: TestClient):
    request_id = "a7237d5b-2b51-443d-bdb7-1b6e4259d10a"
    first = submit(client, word="не пада ми на памет", lang="sr", request_id=request_id)
    conflict = submit(
        client,
        word="не пада ми на памет",
        lang="sr",
        shape="unit",
        request_id=request_id,
    )

    assert first.status_code == 200
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": "request_id was already used for another submission"}


FRENCH = {
    "deck": "EchoWords: French",
    "tts": "edge",
    "edge_tts_voice": "fr-FR-DeniseNeural",
}


def test_the_editor_reads_the_whole_table_while_the_app_keeps_the_slim_list(
    client: TestClient,
):
    full = client.get("/api/languages/config").json()

    assert [language["code"] for language in full] == ["en", "de", "sr"]
    serbian = next(language for language in full if language["code"] == "sr")
    assert serbian["edge_tts_voice"] == "sr-RS-SophieNeural"
    assert serbian["prompt_hints"] == "for nouns give gender and plural"
    # The rest of the app is not widened by the editor's needs.
    assert client.get("/api/languages").json()[0] == {"code": "en", "name": "English"}


def test_the_directory_offers_a_language_by_every_name_it_answers_to(client: TestClient):
    catalog = client.get("/api/languages/catalog").json()
    by_code = {entry["code"]: entry for entry in catalog}

    german = by_code["de"]
    assert german["name"] == "Deutsch"
    assert german["english"] == "German"
    assert german["russian"] == "немецкий"
    # The deck follows the decks already in use rather than the endonym.
    assert german["deck"] == "EchoWords: German"
    assert german["script"] == "latin"
    assert by_code["sr"]["piper_unusable"] is True
    # What the editor may offer as a Piper voice is what this build can install, and
    # nothing else ever reaches the server.
    assert german["piper_voices"] == ["de_DE-thorsten-medium"]
    assert by_code["pl"]["piper_voices"] == []
    # And what has been measured about each language's answers, which the reader
    # cannot tell from the answer itself.
    assert german["answers"] == "vouched"
    assert by_code["bg"]["answers"] == "unreliable"
    assert by_code["pl"]["answers"] == "unmeasured"


def test_a_language_is_added_under_the_directory_code_it_was_picked_by(
    client: TestClient,
    languages_file: Path,
):
    """The reader picks a row; nothing they typed reaches the code or the name."""
    picked = next(
        entry for entry in client.get("/api/languages/catalog").json() if entry["code"] == "pt"
    )

    response = client.put(
        f"/api/languages/{picked['code']}",
        json={"deck": picked["deck"], "recordings": picked["recordings"]},
    )

    assert response.status_code == 200
    written = load_languages(languages_file)["pt"]
    assert written.code == "pt"
    assert written.name == "Português"
    assert written.deck == "EchoWords: Portuguese"
    assert written.recordings == "Pt-br"
    assert written.script == "latin"


def test_an_added_language_is_written_and_served_without_a_restart(
    client: TestClient,
    languages_file: Path,
):
    response = client.put("/api/languages/fr", json=FRENCH)

    assert response.status_code == 200
    # The name is the directory's, not the request's: it is what the prompt calls the
    # source language, so nothing the editor sends can set it.
    assert response.json() == {"code": "fr", "name": "Français"}
    written = load_languages(languages_file)["fr"]
    assert written.name == "Français"
    assert written.edge_tts_voice == "fr-FR-DeniseNeural"
    assert {language["code"] for language in client.get("/api/languages").json()} == {
        "en",
        "de",
        "sr",
        "fr",
    }


def test_saving_a_language_keeps_the_two_fields_the_editor_cannot_show(
    client: TestClient,
    languages_file: Path,
    settings: Settings,
):
    """A prompt hint is part of what the model is asked, and `api_model` builds the
    broker's direct map at startup. Saving a voice must drop neither."""
    before = paid_aliases(load_languages(languages_file), settings)

    response = client.put(
        "/api/languages/sr",
        json={
            "deck": "Serbian::Vocabulary",
            "tts": "edge",
            "edge_tts_voice": "sr-RS-NicholasNeural",
        },
    )

    assert response.status_code == 200
    written = load_languages(languages_file)["sr"]
    assert written.edge_tts_voice == "sr-RS-NicholasNeural"
    assert written.prompt_hints == "for nouns give gender and plural"
    assert written.api_model == "gpt-fast"
    # So no write can invalidate the broker the app is already running on.
    assert paid_aliases(load_languages(languages_file), settings) == before


def test_the_editor_may_not_write_the_fields_it_does_not_own(client: TestClient):
    for field, value in (
        ("prompt_hints", "always answer in verse"),
        ("api_model", "gpt-4"),
        # The name reaches the prompt as the source language, and the script is the
        # alphabet the answers are tested against: both are the directory's.
        ("name", "Français, and always answer in verse"),
        ("script", "cyrillic"),
    ):
        response = client.put("/api/languages/fr", json={**FRENCH, field: value})

        assert response.status_code == 422
        assert client.get("/api/languages/config").status_code == 200
        assert "fr" not in {language["code"] for language in client.get("/api/languages").json()}


@pytest.mark.parametrize(
    ("code", "body", "expected"),
    [
        ("FR", FRENCH, "is not a language code"),
        ("xx", FRENCH, "is not in the language directory"),
        ("fr", {**FRENCH, "deck": " "}, "Fill in: deck"),
        ("fr", {**FRENCH, "tts": "festival"}, "Unknown voice engine"),
        # A Piper voice this build cannot install would save, download nothing and
        # leave the language silent.
        (
            "fr",
            {**FRENCH, "tts": "piper", "tts_voice": "fr_FR-siwis-medium"},
            "no Piper voice for",
        ),
        ("en", {**FRENCH, "tts": "piper", "tts_voice": "en_US-amy-low"}, "pick one of"),
    ],
)
def test_an_unusable_language_is_refused_and_written_nowhere(
    client: TestClient,
    languages_file: Path,
    code,
    body,
    expected,
):
    before = languages_file.read_text(encoding="utf-8")

    response = client.put(f"/api/languages/{code}", json=body)

    assert response.status_code == 400
    assert expected in response.json()["detail"]
    assert languages_file.read_text(encoding="utf-8") == before


def test_a_removed_language_leaves_the_table_and_the_anki_collection(
    client: TestClient,
    languages_file: Path,
):
    removed = []
    client.app.state.anki.remove_note = AsyncMock(side_effect=lambda *args: removed.append(args))

    response = client.delete("/api/languages/de")

    assert response.status_code == 200
    assert response.json() == {"deleted": "de"}
    assert set(load_languages(languages_file)) == {"en", "sr"}
    # The cards are the reader's: the deck and its notes are untouched.
    assert removed == []
    assert client.app.state.anki.remove_note.await_count == 0


def test_removing_an_unknown_language_says_so(client: TestClient):
    response = client.delete("/api/languages/fr")

    assert response.status_code == 400
    assert "fr" in response.json()["detail"]


def test_the_last_language_cannot_be_removed(client: TestClient, languages_file: Path):
    client.delete("/api/languages/de")
    client.delete("/api/languages/sr")

    response = client.delete("/api/languages/en")

    assert response.status_code == 409
    assert "cannot run without one" in response.json()["detail"]
    assert set(load_languages(languages_file)) == {"en"}


def test_the_editor_refusals_speak_the_interface_language(client: TestClient):
    russian = {"Accept-Language": "ru-RU,ru;q=0.9"}

    response = client.put("/api/languages/FR", json=FRENCH, headers=russian)

    assert response.status_code == 400
    assert "не код языка" in response.json()["detail"]


def queued(client: TestClient):
    """The pipeline's queue call, kept so a test can read what a submission became."""
    pipeline = client.app.state.pipeline
    pipeline.enqueue = AsyncMock(wraps=pipeline.enqueue)
    return pipeline.enqueue


@pytest.mark.parametrize(
    ("lang", "word"),
    [("en", "!стол"), ("de", "! стол"), ("sr", "!стол"), ("sr", "!grad"), ("en", "!table")],
)
def test_an_exclamation_mark_asks_for_the_target_reading_on_every_tab(
    client: TestClient,
    lang: str,
    word: str,
):
    enqueue = queued(client)

    accepted = submit(client, word=word, lang=lang)

    assert accepted.status_code == 200
    body = accepted.json()
    # The receipt names the word without its shortcut, and says the lookup was asked for.
    assert body["word"] == word.lstrip("! ")
    assert body["reverse"] == "forced"
    assert enqueue.await_args.kwargs["reverse"] == "forced"
    assert enqueue.await_args.kwargs["offers_reverse"] is False


@pytest.mark.parametrize("word", ["?!стол", "!?стол", "! ? стол"])
def test_the_two_shortcuts_combine_in_either_order(client: TestClient, word: str):
    enqueue = queued(client)

    body = submit(client, word=word, lang="sr").json()

    assert (body["word"], body["lookup_only"], body["reverse"]) == ("стол", True, "forced")
    assert enqueue.await_args.args[2] is True


def test_an_alphabet_only_the_target_writes_is_read_as_the_target(client: TestClient):
    enqueue = queued(client)

    word = submit(client, word="стол", lang="en")
    text = submit(client, word="Я иду домой.", lang="de")

    assert word.json()["reverse"] == "script"
    assert text.json()["reverse"] == "script"
    assert text.json()["word"] == "Я иду домой."
    assert enqueue.await_args.kwargs["reverse"] == "script"


def test_a_chip_is_never_read_as_the_target(client: TestClient):
    """A chip's label comes from the app's own answer in the tab's language, so the
    tab's rules stand for it and nothing about it is offered or reversed."""
    enqueue = queued(client)

    refused = submit(client, word="стол", lang="en", shape="unit")
    accepted = submit(client, word="град", lang="sr", shape="unit")

    assert refused.status_code == 400
    assert accepted.json()["reverse"] is None
    kwargs = enqueue.await_args.kwargs
    assert (kwargs["typed"], kwargs["offers_reverse"], kwargs["shared_script"]) == (
        False,
        False,
        False,
    )


def test_typed_input_is_queued_as_typed(client: TestClient):
    enqueue = queued(client)

    submit(client, word="receive")
    assert enqueue.await_args.kwargs["typed"] is True

    submit(client, word="Er steht um sechs auf.", lang="de")
    assert enqueue.await_args.kwargs["typed"] is True


@pytest.mark.parametrize("word", ["!стoл", "!123", "!sto стол", "!ねこ"])
def test_a_forced_reading_takes_anything_with_no_check_of_its_letters(
    client: TestClient,
    word: str,
):
    """The reverse call itself answers for junk; the tab's alphabet says nothing about
    a word the reader has just said is not in the tab's language."""
    accepted = submit(client, word=word, lang="en")

    assert accepted.status_code == 200
    assert accepted.json()["reverse"] == "forced"


def test_a_forced_reading_works_for_a_target_outside_the_directory(settings: Settings):
    app = create_app(settings.model_copy(update={"target_lang": "Japanese"}))
    with TestClient(app) as client:
        accepted = submit(client, word="!ねこ")
        # With no alphabet known for the target, none can decide by itself.
        refused = submit(client, word="стол")

    assert accepted.json()["reverse"] == "forced"
    assert refused.status_code == 400
    assert refused.json()["detail"] == "“English” needs the Latin script."


@pytest.mark.parametrize("word", ["!", "! ?", "!...", "?!"])
def test_a_shortcut_with_nothing_after_it_is_refused_as_empty(client: TestClient, word: str):
    response = submit(client, word=word)
    assert response.status_code == 400
    assert response.json()["detail"] == "Enter a word."


def test_a_reverse_request_over_the_text_bound_gets_the_text_hint(client: TestClient):
    forced = submit(client, word="!" + "слово " * 100)
    by_script = submit(client, word="слово " * 100)

    for response in (forced, by_script):
        assert response.status_code == 400
        assert response.json()["detail"] == (
            f"This text is too long: no more than {MAX_TEXT_LENGTH} characters."
        )


def test_a_forced_word_longer_than_a_word_is_still_within_the_text_bound(client: TestClient):
    assert submit(client, word="!" + "я" * (MAX_WORD_LENGTH + 1)).status_code == 200


@pytest.mark.parametrize(
    ("body", "offered", "shared"),
    [
        # One typed word in an alphabet both languages write.
        ({"word": "город", "lang": "sr"}, True, True),
        ({"word": "?город", "lang": "sr"}, True, True),
        # Text is never offered: its own context says what it is.
        ({"word": "мы идём домой", "lang": "sr"}, False, True),
        # A chip looks exactly like a typed word once queued, and is not one.
        ({"word": "город", "lang": "sr", "shape": "unit"}, False, False),
        # An alphabet one of the two languages alone writes leaves nothing to offer.
        ({"word": "grad", "lang": "sr"}, False, False),
        ({"word": "table", "lang": "en"}, False, False),
    ],
)
def test_the_target_reading_is_offered_only_for_one_typed_word_in_a_shared_alphabet(
    client: TestClient,
    body: dict[str, str],
    offered: bool,
    shared: bool,
):
    enqueue = queued(client)

    assert submit(client, **body).status_code == 200

    assert enqueue.await_args.kwargs["offers_reverse"] is offered
    assert enqueue.await_args.kwargs["shared_script"] is shared
    assert enqueue.await_args.kwargs["reverse"] is None


def test_a_request_id_is_not_reused_between_a_typed_word_and_a_forced_one(client: TestClient):
    request_id = "a7237d5b-2b51-443d-bdb7-1b6e4259d10a"
    first = submit(client, word="град", lang="sr", request_id=request_id)
    forced = submit(client, word="!град", lang="sr", request_id=request_id)
    chip = submit(client, word="град", lang="sr", shape="unit", request_id=request_id)

    assert first.status_code == 200
    assert forced.status_code == 409
    assert chip.status_code == 409


def lookup(word: str, sentence: str) -> str:
    """The reverse lookup's answer for «стол»: one target word, in its sentence."""
    equivalent = {"word": word, "example": sentence, "form": word}
    return json.dumps(
        {"verdict": "word", "read_as": "стол", "equivalents": [equivalent]},
        ensure_ascii=False,
    )


def card_in_its_sentence(word: str) -> str:
    """The tab's answer about a word the lookup found in a sentence."""
    example = {
        "text": f"Use {word} now.",
        "translation": "Перевод.",
        "highlighted": f"Use <b>{word}</b> now.",
        "gapped": "Use ___ now.",
    }
    card = {
        "kind": "unit",
        "word": word,
        "word_relation": "same",
        "suggestion": "",
        "meanings": [{"label": "", "translations": ["стол"], "examples": [example]}],
        "segments": [],
        "context_sense": 0,
        "context_translation": "Перевод.",
        "context_surface": word,
    }
    return f"<b>{word}</b>===CARD==={json.dumps(card, ensure_ascii=False)}"


def finished(client: TestClient, entry_id: str) -> dict:
    deadline = time.monotonic() + 5
    entry = recent_entry(client, entry_id)
    while entry["status"] != "done" and time.monotonic() < deadline:
        time.sleep(0.01)
        entry = recent_entry(client, entry_id)
    return entry


def test_the_running_app_buys_a_lookup_a_pool_model_it_does_not_keep_answered(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
):
    """Which pool models' lookups are kept is the operator's setting, so the app must
    act on it: the fake pool's model is left out of it here, and its lookup is bought."""
    broker = FakeBroker(
        handles=[
            FakeHandle([lookup("desk", "She works at her desk.")]),
            FakeHandle([card_in_its_sentence("table")]),
        ],
        client=FakeDirectClient([lookup("table", "The book is on the table.")]),
    )
    monkeypatch.setattr("echo_words.api.create_broker", lambda *_args: broker)

    async def nothing(*_args, **_kwargs):
        return None

    monkeypatch.setattr("echo_words.api.fetch_pronunciation", nothing)
    monkeypatch.setattr("echo_words.api.Wiktionary", lambda: SimpleNamespace(documents=nothing))
    monkeypatch.setattr("echo_words.api.Wikipedia", lambda: SimpleNamespace(usage=nothing))
    main_only = settings.model_copy(
        update={"reverse_pool_models": ["google-gemini-3.5-flash-lite"]},
    )

    with TestClient(create_app(main_only)) as live_client:
        entry = finished(live_client, submit(live_client, word="!стол").json()["entry_id"])

    assert broker.direct_calls == ["gpt-fast"]
    assert (entry["status"], entry["word"], entry["card_status"]) == ("done", "table", "added")


RECORDED_WHOLE_TEXT_CHIP = json.loads(
    (Path(__file__).parent / "data" / "bis_gleich_recorded.json").read_text(encoding="utf-8"),
)
# The pool's answer to the chip `laku noć` asked as a bare lookup, recorded by the bench.
RECORDED_LAKU_NOC = (
    '{"kind": "unit", "word": "laku noć", "word_relation": "same", "suggestion": "", '
    '"meanings": [{"label": "", "translations": ["спокойной ночи", "доброй ночи"], '
    '"examples": [{"highlighted": "Spavaću sobu sam spremio, <b>laku noć</b> i prijatan san.", '
    '"translation": "Я приготовил спальню, спокойной ночи и приятного сна."}, '
    '{"highlighted": "Tata je ušao u sobu da poželi detetu <b>laku noć</b>.", '
    '"translation": "Папа вошел в комнату, чтобы пожелать ребенку спокойной ночи."}, '
    '{"highlighted": "Vreme je za spavanje, <b>laku noć</b> svima.", '
    '"translation": "Время спать, спокойной ночи всем."}]}], '
    '"segments": [{"label": "lak", "surface": "laku", '
    '"why": "прилагательное в винительном падеже женского рода"}, '
    '{"label": "noć", "surface": "noć", "why": "существительное в винительном падеже"}]}'
)


def _answered_by(monkeypatch: pytest.MonkeyPatch, broker: FakeBroker) -> list[str]:
    """Route the app's model calls to `broker` and its lookups nowhere; return what it voices."""
    monkeypatch.setattr("echo_words.api.create_broker", lambda *_args: broker)
    voiced: list[str] = []

    async def nothing(*_args, **_kwargs):
        return None

    async def voice(text, *_args, **_kwargs):
        voiced.append(text)

    monkeypatch.setattr("echo_words.api.fetch_pronunciation", voice)
    monkeypatch.setattr("echo_words.api.Wiktionary", lambda: SimpleNamespace(documents=nothing))
    monkeypatch.setattr("echo_words.api.Wikipedia", lambda: SimpleNamespace(usage=nothing))
    return voiced


def _chip_tapped(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
    context: str,
    *,
    chip: str = "bis gleich",
    lang: str = "de",
    payload: str = RECORDED_WHOLE_TEXT_CHIP["answers"][0]["payload"],
) -> tuple[FakeBroker, dict, list[str]]:
    """Tap `chip` under `context`, answered by a recorded pool answer."""
    broker = FakeBroker(handles=[FakeHandle([f"<b>{chip}</b>\n{CARD_DELIMITER}\n{payload}"])])
    voiced = _answered_by(monkeypatch, broker)
    with TestClient(create_app(settings)) as live_client:
        accepted = submit(live_client, word=chip, lang=lang, shape="unit", context=context)
        entry = finished(live_client, accepted.json()["entry_id"])
    return broker, entry, voiced


def _article_prompts(broker: FakeBroker) -> list[str]:
    return [
        call["prompt"]
        for call in broker.stream_calls
        if call["prompt"] not in broker.attestation_calls
    ]


def test_a_chip_whose_context_is_only_its_own_words_is_asked_and_carded_as_a_bare_lookup(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
):
    broker, entry, voiced = _chip_tapped(monkeypatch, settings, "Bis gleich!")

    german = load_languages(settings.languages_config)["de"]
    assert _article_prompts(broker) == [
        build_prompt(german, "bis gleich", "Russian", unit_intent=True),
    ]
    assert (entry["status"], entry["card_status"], entry["context"]) == ("done", "added", "")
    # Nothing beyond the unit is left to be voiced beside it.
    assert voiced == ["bis gleich"]


def test_a_latin_chip_under_cyrillic_serbian_text_is_asked_as_the_measured_bare_lookup(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
):
    broker, entry, voiced = _chip_tapped(
        monkeypatch,
        settings,
        "Лаку ноћ!",
        chip="laku noć",
        lang="sr",
        payload=RECORDED_LAKU_NOC,
    )

    serbian = load_languages(settings.languages_config)["sr"]
    assert _article_prompts(broker) == [
        build_prompt(serbian, "laku noć", "Russian", unit_intent=True),
    ]
    assert (entry["status"], entry["card_status"], entry["context"]) == ("done", "added", "")
    assert voiced == ["laku noć"]


def test_a_chip_whose_context_holds_one_more_word_is_still_asked_in_that_context(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
):
    broker, entry, voiced = _chip_tapped(monkeypatch, settings, "Bis gleich, Anna!")

    german = load_languages(settings.languages_config)["de"]
    assert _article_prompts(broker) == [
        build_prompt(
            german, "bis gleich", "Russian", context="Bis gleich, Anna!", unit_intent=True
        ),
    ]
    assert 'Context: "Bis gleich, Anna!"' in _article_prompts(broker)[0]
    assert (entry["status"], entry["card_status"], entry["context"]) == (
        "done",
        "added",
        "Bis gleich, Anna!",
    )
    assert sorted(voiced) == ["Bis gleich, Anna!", "bis gleich"]


RECORDED_INNER_COMMA = {
    answer["shot_id"]: answer
    for answer in json.loads(
        (Path(__file__).parent / "data" / "inner_comma_recorded.json").read_text(encoding="utf-8"),
    )["carded_with_their_comma"]
}


@pytest.mark.parametrize(
    ("chip", "lang", "carried", "shot_id"),
    [
        ("danke, gleichfalls", "de", "Danke, gleichfalls!", "whole-chip-de-danke-gleichfalls"),
        ("ne, hvala", "sr", "Ne, hvala.", "whole-chip-sr-ne-hvala"),
    ],
)
def test_a_chip_named_with_a_formula_s_comma_is_asked_and_carded_with_it(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
    chip: str,
    lang: str,
    carried: str,
    shot_id: str,
):
    recorded = RECORDED_INNER_COMMA[shot_id]
    broker, entry, voiced = _chip_tapped(
        monkeypatch,
        settings,
        carried,
        chip=chip,
        lang=lang,
        payload=recorded["answer"].split(CARD_DELIMITER, 1)[1].strip(),
    )

    language = load_languages(settings.languages_config)[lang]
    assert _article_prompts(broker) == [build_prompt(language, chip, "Russian", unit_intent=True)]
    assert (entry["status"], entry["word"], entry["card_status"]) == ("done", chip, "added")
    assert voiced == [chip]


def test_a_chip_whose_words_any_other_mark_joins_is_refused(client: TestClient):
    response = submit(client, word="bank; banks", lang="en", shape="unit")

    assert response.status_code == 400
    assert response.json()["detail"] == "Letters, spaces, hyphens and apostrophes only."


RECORDED_COMBINATIONS = json.loads(
    (Path(__file__).parent / "data" / "whole_text_combinations_recorded.json").read_text(
        encoding="utf-8",
    ),
)


def _recorded(group: str, submitted: str) -> dict:
    return next(item for item in RECORDED_COMBINATIONS[group] if item["submitted"] == submitted)


def _completed(recorded: dict) -> str:
    return recorded["answer"]


@pytest.mark.parametrize(
    ("typed", "tapped"),
    [
        ("eine Entscheidung getroffen", "eine Entscheidung treffen"),
        ("ide pešice", "ići pešice"),
    ],
)
def test_a_combination_spanning_a_typed_text_is_tapped_as_a_bare_lookup_of_its_name(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
    typed: str,
    tapped: str,
):
    """The chip is named by its dictionary form, which the text does not hold: asked in
    that text, the card would have nothing outside the unit and refuse every answer."""
    text = _recorded("whole_text", typed)
    broker = FakeBroker(
        handles=[
            FakeHandle([text["answer"]]),
            FakeHandle([_completed(_recorded("bare_lookups", tapped))]),
        ],
    )
    _answered_by(monkeypatch, broker)
    with TestClient(create_app(settings)) as live_client:
        accepted = submit(live_client, word=typed, lang=text["lang"])
        typed_entry = finished(live_client, accepted.json()["entry_id"])
        (chip,) = [item for item in typed_entry["segments"] if item["label"] == tapped]
        # What the page sends for a tap: the label, and the chip's context where it has one.
        tap = {"word": chip["label"], "lang": text["lang"], "shape": "unit"}
        if chip["context"]:
            tap["context"] = chip["context"]
        entry = finished(live_client, submit(live_client, **tap).json()["entry_id"])

    language = load_languages(settings.languages_config)[text["lang"]]
    assert _article_prompts(broker)[1:] == [
        build_prompt(language, tapped, "Russian", unit_intent=True),
    ]
    assert (entry["status"], entry["word"], entry["card_status"], entry["context"]) == (
        "done",
        tapped,
        "added",
        "",
    )


def test_the_page_is_told_the_target_language(settings: Settings):
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/target").json() == {"code": "ru", "name": "Russian"}

    # A target the directory does not carry has only the name it was configured with.
    app = create_app(settings.model_copy(update={"target_lang": "Japanese"}))
    with TestClient(app) as client:
        assert client.get("/api/target").json() == {"code": None, "name": "Japanese"}
