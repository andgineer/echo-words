"""The deeper article: asking for it, streaming it, and what becomes of one that fails."""

import asyncio
from types import SimpleNamespace

import pytest
from fakes import (
    AUFSTEHEN,
    SENTENCE,
    Completion,
    FakeBroker,
    FakeDirectClient,
    FakeHandle,
    RecordingAnki,
    ScriptedCascade,
    corrected_card,
    drain,
    fake_cascade,
    text_answer,
    valid_card,
)

from echo_words.anki import Added
from echo_words.backend import Cascade
from echo_words.broker import BackendError
from echo_words.events import Event, EventHub
from echo_words.jobs import TEXT_STATUS, DetailSubject
from echo_words.pipeline import WordPipeline
from echo_words.prompt import build_deep_translation_prompt, build_extended_prompt

pytestmark = pytest.mark.anyio


async def test_the_deeper_article_is_signed_by_the_model_that_wrote_it(settings, languages):
    """The analysis and the deeper article come from two different models, and the name
    over the entry belongs to the first. Signing the second with it tells the reader the
    free model wrote what the paid one did."""
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle([valid_card("word")])],
        client=FakeDirectClient(["<b>Deep</b>"]),
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=RecordingAnki(Added(7, None)))
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        assert entry.answer.model == "pool-model"
        assert entry.answer.detail_model is None

        await pipeline.detail.request(entry.entry_id)
        await pipeline.join()
    finally:
        await pipeline.close()

    assert entry.answer.detail_html == "<b>Deep</b>"
    assert entry.answer.detail_model == "gpt-mini"
    # The analysis above it was not written by the paid model and does not claim to be.
    assert entry.answer.model == "pool-model"


async def test_detail_appends_is_cached_and_cuts_a_stray_card_block(settings, languages):
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle([valid_card("word")])],
        client=FakeDirectClient(["<b>Deep</b><script>x</script>", "===CARD===discarded"]),
    )
    pipeline = WordPipeline(cascade, target_lang="Russian")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        analysis = entry.answer.text
        audio = entry.answer.audio_url
        refreshed = cascade.broker.snapshot_calls
        await pipeline.detail.request(entry.entry_id)
        await pipeline.join()

        assert entry.answer.text == analysis
        assert entry.answer.audio_url == audio
        assert entry.answer.detail_html == "<b>Deep</b>&lt;script&gt;x&lt;/script&gt;"
        cached = await pipeline.detail.request(entry.entry_id)
        assert cached["cached"] is True
        assert cascade.calls_today == 1
        # The deeper article is its own job: its model and parameters, not the card's.
        assert cascade.broker.direct_calls == ["gpt-mini"]
        assert cascade.broker.client.calls[0]["params"] == settings.detail_params
        assert cascade.broker.snapshot_calls == refreshed + 1
    finally:
        await pipeline.close()


@pytest.mark.parametrize(("missing", "written"), [("gpt-fast", True), ("gpt-mini", False)])
async def test_the_deeper_article_asks_whether_its_own_model_is_available(
    settings,
    languages,
    missing,
    written,
):
    """Two paid models with a key each: a missing key refuses the work of its own model."""
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle([valid_card("word")])],
        client=FakeDirectClient(["<b>Deep</b>"]),
        snapshot=SimpleNamespace(
            direct_missing_keys=(
                SimpleNamespace(api_key_ref="A_KEY", help="", entry_names=(missing,)),
            ),
        ),
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=RecordingAnki(Added(7, None)))
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        if written:
            await pipeline.detail.request(entry.entry_id)
            await pipeline.join()
            with pytest.raises(BackendError, match="missing A_KEY"):
                await pipeline.controls.rebuild(entry.entry_id)
        else:
            with pytest.raises(BackendError, match="missing A_KEY"):
                await pipeline.detail.request(entry.entry_id)
    finally:
        await pipeline.close()

    assert cascade.broker.direct_calls == (["gpt-mini"] if written else [])


async def test_a_streamed_article_says_it_is_running_until_the_last_piece(languages):
    """The strip and the live dot are what the reader has for ten seconds, so only the
    end of the call may take them away — not its first piece."""
    hub = EventHub()
    cascade = ScriptedCascade(
        [
            Completion([valid_card("word")]),
            Completion(["Half an ", "article"]),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", events=hub)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()

        async with hub.subscribe() as subscriber:
            await pipeline.detail.request(entry.entry_id)
            await pipeline.join()
            events = [event for event in drain(subscriber) if event.name == "detail"]

        assert [event.data.get("streaming") for event in events] == [True, True, None]
        assert events[-1].data["text"] == "Half an article"
    finally:
        await pipeline.close()


async def test_an_article_that_fails_unexpectedly_still_ends_its_progress_strip(languages):
    """Not every failure is the backend's own, and the strip and the live dot are ended
    by an event: without one the reader watches a call that stopped running."""
    hub = EventHub()

    class BrokenStream(ScriptedCascade):
        def stream_paid(self, *_args, **_kwargs):
            async def broken():
                yield "half an "
                raise RuntimeError("the stream broke")

            return broken()

    cascade = BrokenStream([Completion([valid_card("word")])])
    pipeline = WordPipeline(cascade, target_lang="Russian", events=hub)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()

        async with hub.subscribe() as subscriber:
            await pipeline.detail.request(entry.entry_id)
            await pipeline.join()
            events = [event for event in drain(subscriber) if event.name == "detail"]

        assert events[-1].data == {"entry_id": entry.entry_id, "error": "detail_failed"}
        assert pipeline.recent()[0]["detail_pending"] is False
    finally:
        await pipeline.close()


async def test_detail_is_refused_when_a_completed_entry_has_no_parsed_shape(settings, languages):
    cascade = fake_cascade(
        settings,
        handles=[
            FakeHandle(
                [
                    (
                        "analysis===CARD==="
                        '{"kind":"unit","word":"word","word_relation":"same",'
                        '"suggestion":"","meanings":'
                        '[{"label":"","translations":["слово"],"examples":[]}]}'
                    ),
                ],
            ),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()

        assert entry.answer.shape is None
        with pytest.raises(BackendError, match="no finished analysis to expand"):
            await pipeline.detail.request(entry.entry_id)
        assert cascade.broker.direct_calls == []
    finally:
        await pipeline.close()


async def test_detail_refusal_leaves_the_entry_unchanged(settings, languages):
    cascade = fake_cascade(settings, handles=[FakeHandle([valid_card("word")])])
    pipeline = WordPipeline(cascade, target_lang="Russian")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        before = entry.public()
        cascade.settings = settings.model_copy(update={"api_model": ""})
        with pytest.raises(BackendError, match="no paid"):
            await pipeline.detail.request(entry.entry_id)
        assert cascade.broker.direct_calls == []
        assert entry.public() == before
    finally:
        await pipeline.close()


async def test_queued_detail_refusal_reports_the_exact_reason_without_changing_entry(
    settings,
    languages,
):
    cascade = fake_cascade(
        settings.model_copy(update={"api_daily_cap": 1}),
        handles=[FakeHandle([valid_card("word")])],
    )
    hub = EventHub()
    pipeline = WordPipeline(cascade, target_lang="Russian", events=hub)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        before = entry.public()

        await pipeline.close()
        async with hub.subscribe() as subscriber:
            await pipeline.detail.request(entry.entry_id)
            cascade.spend_paid_call(languages["en"])
            pipeline.start()
            await pipeline.join()
            events = drain(subscriber)

        assert entry.public() == before
        assert cascade.broker.direct_calls == []
        assert events[-1] == Event(
            "detail",
            {
                "entry_id": entry.entry_id,
                "error": "the daily paid-call cap (1) is spent",
            },
        )
    finally:
        await pipeline.close()


async def test_an_article_being_written_keeps_its_entry_in_a_full_history(languages):
    streaming, finish = asyncio.Event(), asyncio.Event()
    cascade = ScriptedCascade(
        [
            Completion([valid_card("first")]),
            Completion(["Half an ", "article"], gate=finish, gate_after=1, started=streaming),
            Completion([valid_card("second")]),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", history_size=1)
    pipeline.start()
    try:
        first = await pipeline.enqueue(languages["en"], "first", False)
        await pipeline.join()
        await pipeline.detail.request(first.entry_id)
        await streaming.wait()
        second = await pipeline.enqueue(languages["en"], "second", False)
        assert [item["entry_id"] for item in pipeline.recent()] == [
            second.entry_id,
            first.entry_id,
        ]

        async with pipeline.events.subscribe() as subscriber:
            finish.set()
            await pipeline.join()
            article = [event.data for event in drain(subscriber) if event.name == "detail"][-1]

        assert (article["entry_id"], article["text"]) == (first.entry_id, "Half an article")
        assert "streaming" not in article
        assert second.answer.status == "done"
        assert [item["entry_id"] for item in pipeline.recent()] == [second.entry_id]
    finally:
        finish.set()
        await pipeline.close()


async def test_a_restarted_server_writes_the_deeper_article_from_the_pages_copy(
    settings,
    languages,
):
    """The browser keeps its history through a restart and the process does not, so a
    press on an entry the process never saw is answered from what the page sent."""
    hub = EventHub()
    cascade = fake_cascade(settings, client=FakeDirectClient(["<b>Deep</b>"]))
    pipeline = WordPipeline(cascade, target_lang="Russian", events=hub)
    subject = DetailSubject(languages["en"], "house", "two houses")
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            queued = await pipeline.detail.request("e1", restored=subject)
            await pipeline.join()
            events = [event for event in drain(subscriber) if event.name == "detail"]

        assert queued == {"entry_id": "e1", "queued": True}
        assert [call["prompt"] for call in cascade.broker.client.calls] == [
            build_extended_prompt(languages["en"], "house", "Russian", context="two houses"),
        ]
        assert events[-1].data == {"entry_id": "e1", "text": "<b>Deep</b>", "model": "gpt-mini"}
        cached = await pipeline.detail.request("e1", restored=subject)
        assert cached == {"entry_id": "e1", "detail_html": "<b>Deep</b>", "cached": True}
        assert cascade.calls_today == 1
        # Nothing it carries could change a card: those controls still find nothing.
        for control in (
            pipeline.controls.switch,
            pipeline.controls.rebuild,
            pipeline.controls.delete,
        ):
            with pytest.raises(KeyError, match="request expired"):
                await control("e1")
    finally:
        await pipeline.close()


async def test_the_pages_copy_never_outranks_what_the_process_holds(languages):
    cascade = ScriptedCascade([Completion([valid_card("word")]), Completion(["<b>Deep</b>"])])
    pipeline = WordPipeline(cascade, target_lang="Russian")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        await pipeline.detail.request(
            entry.entry_id,
            restored=DetailSubject(languages["de"], "Wort", "ein Wort"),
        )
        await pipeline.join()

        assert cascade.prompts[-1] == build_extended_prompt(languages["en"], "word", "Russian")
        assert entry.lang == "en"
    finally:
        await pipeline.close()


async def test_a_press_without_the_pages_copy_still_expires_on_an_unknown_entry(languages):
    pipeline = WordPipeline(ScriptedCascade([]), target_lang="Russian")
    with pytest.raises(KeyError, match="request expired"):
        await pipeline.detail.request("gone")


async def test_a_finished_answer_tells_the_page_what_its_deeper_article_asks_about(languages):
    hub = EventHub()
    cascade = ScriptedCascade([Completion([valid_card("word")])])
    pipeline = WordPipeline(cascade, target_lang="Russian", events=hub)
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "word", False)
            await pipeline.join()
            done = next(event for event in drain(subscriber) if event.name == "done")

        assert entry.answer.detail_word == "word"
        assert done.data["detail_word"] == "word"
    finally:
        await pipeline.close()


async def test_a_running_paid_call_is_still_running_after_a_reload(languages):
    """The strip and the live dot come back with the page: a reload, or a trip to
    another screen, must not lose a call the pipeline is still making."""
    cascade = ScriptedCascade([Completion([valid_card("word")])])
    pipeline = WordPipeline(cascade, target_lang="Russian")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        assert pipeline.recent()[0]["detail_pending"] is False

        await pipeline.close()
        await pipeline.detail.request(entry.entry_id)

        assert pipeline.recent()[0]["detail_pending"] is True

        pipeline.start()
        await pipeline.join()
        assert pipeline.recent()[0]["detail_pending"] is False
    finally:
        await pipeline.close()


async def test_switch_cancels_in_flight_detail_before_it_can_repopulate_the_entry(languages):
    release_detail = asyncio.Event()
    detail_started = asyncio.Event()
    cascade = ScriptedCascade(
        [
            Completion([corrected_card("recieve", "receive")]),
            Completion(
                ["old spelling detail", " stale suffix"],
                gate=release_detail,
                gate_after=1,
                started=detail_started,
            ),
            Completion([corrected_card("receive")]),
        ],
    )
    hub = EventHub()
    pipeline = WordPipeline(cascade, target_lang="Russian", events=hub)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "recieve", True)
        await pipeline.join()
        async with hub.subscribe() as subscriber:
            await pipeline.detail.request(entry.entry_id)
            await detail_started.wait()
            while entry.answer.detail_html != "old spelling detail":
                await asyncio.sleep(0)
            drain(subscriber)

            await pipeline.controls.switch(entry.entry_id)
            release_detail.set()
            await pipeline.join()
            events = drain(subscriber)

        assert entry.word == "receive"
        assert entry.answer.detail_html == ""
        reset_index = next(index for index, event in enumerate(events) if event.name == "reset")
        assert all(event.name != "detail" for event in events[reset_index + 1 :])
    finally:
        await pipeline.close()


async def test_deep_translation_uses_the_exact_live_sentence_without_card_controls(
    settings,
    languages,
):
    streaming = asyncio.Event()
    release = asyncio.Event()

    async def hold():
        streaming.set()
        await release.wait()

    article = FakeHandle(["<b>Перевод</b>", " и разбор."], hold=hold, hold_before=1)
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle([text_answer(AUFSTEHEN)])],
        client=FakeDirectClient(replies=[article]),
    )
    anki = RecordingAnki(Added(1, None))
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], SENTENCE, False)
        await pipeline.join()
        assert entry.answer.detail_available is True
        assert entry.answer.detail_word == SENTENCE
        assert entry.answer.card_status == TEXT_STATUS

        with pytest.raises(BackendError, match="nothing to rebuild"):
            await pipeline.controls.rebuild(entry.entry_id)
        with pytest.raises(BackendError, match="пересобирать нечего"):
            await pipeline.controls.rebuild(entry.entry_id, locale="ru")

        restored = DetailSubject(languages["en"], "house", "")
        queued = await pipeline.detail.request(entry.entry_id, restored=restored)
        await streaming.wait()
        assert entry.answer.detail_html == "<b>Перевод</b>"
        assert await pipeline.detail.request(entry.entry_id) == queued
        assert queued == {"entry_id": entry.entry_id, "queued": True}
        release.set()
        await pipeline.join()

        assert cascade.broker.direct_calls == ["gpt-mini"]
        assert cascade.broker.client.calls[-1]["prompt"] == build_deep_translation_prompt(
            languages["de"],
            SENTENCE,
            "Russian",
        )
        assert await pipeline.detail.request(entry.entry_id) == {
            "entry_id": entry.entry_id,
            "detail_html": "<b>Перевод</b> и разбор.",
            "cached": True,
        }
        assert entry.answer.card_status == TEXT_STATUS
        assert entry.answer.text == "Он встаёт каждое утро в шесть."
        assert anki.calls == []
    finally:
        release.set()
        await pipeline.close()


async def test_two_requests_while_paid_availability_refreshes_queue_only_one_detail(
    settings,
    languages,
):
    refreshes_started = asyncio.Event()
    release = asyncio.Event()

    class DelayedAvailability(Cascade):
        waiting = 0

        async def refresh_paid_availability(self, language, *, detail=False):
            if detail:
                self.waiting += 1
                if self.waiting == 2:
                    refreshes_started.set()
                await release.wait()
            return await super().refresh_paid_availability(language, detail=detail)

    cascade = DelayedAvailability(
        FakeBroker(client=FakeDirectClient(["Translation"])),
        settings,
    )
    pipeline = WordPipeline(cascade, target_lang="Russian")
    subject = DetailSubject(languages["de"], SENTENCE, "", "text")
    pipeline.start()
    try:
        calls = asyncio.gather(
            pipeline.detail.request("restored", restored=subject),
            pipeline.detail.request("restored", restored=subject),
        )
        await asyncio.wait_for(refreshes_started.wait(), timeout=5)
        release.set()
        first, second = await calls
        await pipeline.join()
        assert first["queued"] is True
        assert second.get("queued") or second.get("cached")
        assert cascade.calls_today == 1
    finally:
        release.set()
        await pipeline.close()
