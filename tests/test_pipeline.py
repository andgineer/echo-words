import asyncio
import json
from dataclasses import replace

import pytest
from fakes import (
    AUFSTEHEN,
    BROKEN_CARD,
    DESK,
    REFUSED,
    REVERSE_MARK,
    SENTENCE,
    TABLE,
    TWO_MEANINGS,
    VOUCHED_ANSWER,
    Completion,
    FakeDirectClient,
    FakeHandle,
    MutableAnki,
    RecordingAnki,
    ScriptedCascade,
    card_with,
    chips,
    cited_card,
    corrected_card,
    drain,
    example,
    fake_cascade,
    reverse_words,
    stored_note,
    text_answer,
    typed,
    typed_card,
    typo_card,
    valid_card,
)
from llmbroker import UnknownCallError

from echo_words.anki_notes import MisconfiguredNoteTypeError
from echo_words.anki_store import Added
from echo_words.broker import BackendError
from echo_words.cascade import PaidRefusedError
from echo_words.events import Event, EventHub
from echo_words.jobs import (
    ADDED_STATUS,
    ANALYSIS_FAILED_CODE,
    CARD_FAILED_STATUS,
    DELETED_STATUS,
    FOREIGN_STATUS,
    LOOKUP_ONLY_STATUS,
    REVERSE_NOT_A_WORD_STATUS,
    TEXT_STATUS,
    UNATTESTED_STATUS,
)
from echo_words.pipeline import WordPipeline
from echo_words.prompt import build_attestation_prompt, build_prompt

pytestmark = pytest.mark.anyio


async def test_deltas_are_throttled_cut_sanitized_and_finished(languages):
    times = iter([0.0, 0.1, 0.2, 0.3, 0.4])
    cascade = ScriptedCascade(
        [Completion(["<b>W", "ord</b> & meaning", "===CA", "RD===", '{"word":"Word"}'])],
    )
    hub = EventHub()
    pipeline = WordPipeline(cascade, target_lang="ru", events=hub, clock=lambda: next(times))
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "Word", False)
            await pipeline.join()
            events = drain(subscriber)
        updates = [event.data["text"] for event in events if event.name == "update"]
        assert updates == ["<b>W</b>", "<b>Word</b> &amp; meaning"]
        assert events[-1] == Event(
            "done",
            {
                "entry_id": entry.entry_id,
                "text": "<b>Word</b> &amp; meaning",
                "suggestion": None,
                "shown_spelling": "Word",
                "action": "failed",
                "status": "done",
                "error": None,
                "detail_html": "",
                "detail_model": None,
                "not_in_references": False,
                "usage_search_url": None,
                "card_status": CARD_FAILED_STATUS,
                "card_kinds": [],
                "card_error": None,
                "no_audio": True,
                "no_card_audio": False,
                "card_kept": False,
                "analysed_as": None,
                "analysed_as_card": None,
                "typo_suspected": False,
                "showing_other_spelling": False,
                "segments": [],
                "segment_kind": None,
                "carded_sense": None,
                "shape": None,
                "audio_url": None,
                "context_audio_url": None,
                "model": None,
                "detail_word": None,
                "paid_answer_available": True,
                "reverse_offered": False,
                "word_choices": [],
                "text_matches": [],
                "foreign_language": None,
            },
        )
    finally:
        await pipeline.close()


async def test_a_backend_error_keeps_partial_text_and_publishes_a_safe_hint(languages):
    cascade = ScriptedCascade([Completion(["partial"], error=BackendError("secret"))])
    hub = EventHub()
    pipeline = WordPipeline(cascade, target_lang="ru", events=hub)
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "word", False)
            await pipeline.join()
            events = drain(subscriber)
        assert entry.answer.text == "partial"
        assert entry.answer.status == "error"
        assert events[-1] == Event(
            "error",
            {"entry_id": entry.entry_id, "code": ANALYSIS_FAILED_CODE},
        )
    finally:
        await pipeline.close()


async def test_card_parse_quality_and_suggestion_are_published_after_completion(languages):
    completion = Completion(
        [
            "analysis===CARD===",
            '{"kind":"unit","word":"recieve","word_relation":"typo",',
            '"suggestion":"receive","meanings":',
            '[{"label":"","translations":["получать"],"examples":',
            '[{"text":"I recieve it.","translation":"Я получаю это.",',
            '"highlighted":"I <b>recieve</b> it.","gapped":"I ___ it."}]}],"segments":[]}',
        ],
    )
    cascade = ScriptedCascade([completion])
    hub = EventHub()
    pipeline = WordPipeline(cascade, target_lang="ru", events=hub)
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "recieve", False)
            await pipeline.join()
            events = drain(subscriber)
        assert completion.scores == [1.0]
        assert events[-1] == Event(
            "done",
            {
                "entry_id": entry.entry_id,
                "text": "analysis",
                "suggestion": "receive",
                "shown_spelling": "recieve",
                "action": "failed",
                "status": "done",
                "error": None,
                "detail_html": "",
                "detail_model": None,
                "not_in_references": False,
                "usage_search_url": None,
                "card_status": CARD_FAILED_STATUS,
                "card_kinds": [],
                "card_error": None,
                "no_audio": True,
                "no_card_audio": False,
                "card_kept": False,
                "analysed_as": None,
                "analysed_as_card": None,
                "typo_suspected": True,
                "showing_other_spelling": False,
                "segments": [
                    {
                        "label": "recieve",
                        "reason": "получать",
                        "context": "I recieve it.",
                        "surface": "",
                    },
                ],
                "segment_kind": "senses",
                "carded_sense": None,
                "shape": "unit",
                "audio_url": None,
                "context_audio_url": None,
                "model": None,
                "detail_word": "recieve",
                "paid_answer_available": True,
                "reverse_offered": False,
                "word_choices": [],
                "text_matches": [],
                "foreign_language": None,
            },
        )
    finally:
        await pipeline.close()


async def test_card_without_examples_is_rated_as_a_failure_without_losing_analysis(languages):
    completion = Completion(
        [
            "analysis===CARD===",
            '{"kind":"unit","word":"word","word_relation":"same",',
            '"suggestion":"","meanings":[{"label":"",',
            '"translations":["слово"],"examples":[]}],"segments":[]}',
        ],
    )
    cascade = ScriptedCascade([completion])
    hub = EventHub()
    pipeline = WordPipeline(cascade, target_lang="ru", events=hub)
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "word", False)
            await pipeline.join()
            events = drain(subscriber)
        assert completion.scores == [0.0]
        assert entry.answer.status == "done"
        assert events[-1] == Event(
            "done",
            {
                "entry_id": entry.entry_id,
                "text": "analysis",
                "suggestion": None,
                "shown_spelling": "word",
                "action": "failed",
                "status": "done",
                "error": None,
                "detail_html": "",
                "detail_model": None,
                "not_in_references": False,
                "usage_search_url": None,
                "card_status": CARD_FAILED_STATUS,
                "card_kinds": [],
                "card_error": None,
                "no_audio": True,
                "no_card_audio": False,
                "card_kept": False,
                "analysed_as": None,
                "analysed_as_card": None,
                "typo_suspected": False,
                "showing_other_spelling": False,
                "segments": [],
                "segment_kind": None,
                "carded_sense": None,
                "shape": None,
                "audio_url": None,
                "context_audio_url": None,
                "model": None,
                "detail_word": None,
                "paid_answer_available": True,
                "reverse_offered": False,
                "word_choices": [],
                "text_matches": [],
                "foreign_language": None,
            },
        )
    finally:
        await pipeline.close()


async def test_a_declared_misspelling_is_handed_to_the_paid_model(settings, languages):
    """The one thing the paid models are measurably better at: six of six registered
    misspellings corrected, against the pool's four."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle([corrected_card("envi", "envy")])],
        client=FakeDirectClient([typo_card("envy")]),
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "envi", False)
        await pipeline.join()

        assert cascade.broker.direct_calls == ["gpt-fast"]
        assert cascade.calls_today == 1
        assert entry.answer.card_status == ADDED_STATUS
        assert entry.answer.analysed_as == "envy"
        assert [note.word for note, _deck, _audio in anki.calls] == ["envy"]
    finally:
        await pipeline.close()


async def test_one_meaning_keeps_the_context_example_and_all_four_cards(languages):
    kinds = ("Recognition", "Recall", "ContextRecognition", "ContextProduction")
    anki = RecordingAnki(Added(1, None, kinds))
    context_example = {
        "text": "The bank opens at nine.",
        "translation": "Банк открывается в девять.",
        "highlighted": "The <b>bank</b> opens at nine.",
        "gapped": "The ___ opens at nine.",
    }
    answer = card_with(
        "bank",
        meanings=[{"label": "", "translations": ["банк"], "examples": [context_example]}],
        context_sense=0,
    )

    entry = await stored_note(
        languages,
        answer,
        anki,
        context="The bank opens at nine.",
        intent="unit",
    )

    assert anki.calls[0][0].meaning.examples[0].text == "The bank opens at nine."
    assert entry.answer.card_status == ADDED_STATUS
    assert entry.answer.card_kinds == list(kinds)
    assert entry.answer.carded_sense == 0


async def test_an_unusable_context_sense_falls_back_to_the_first(languages):
    anki = RecordingAnki(Added(1, None))
    answer = card_with("bank", meanings=TWO_MEANINGS, context_sense=7)

    await stored_note(
        languages,
        answer,
        anki,
        context="The bank opens at nine.",
        intent="unit",
    )

    assert anki.calls[0][0].sense == 0


async def test_the_status_names_all_four_kinds_the_collection_made(languages):
    kinds = ("Recognition", "Recall", "ContextRecognition", "ContextProduction")
    anki = RecordingAnki(Added(1, None, kinds))
    hub = EventHub()
    pipeline = WordPipeline(
        ScriptedCascade([Completion([card_with("bank", meanings=TWO_MEANINGS)])]),
        target_lang="ru",
        events=hub,
        anki=anki,
    )
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "bank", False, intent="unit")
            await pipeline.join()
            events = drain(subscriber)
    finally:
        await pipeline.close()

    done = [event for event in events if event.name == "done"][-1]
    assert done.data["card_status"] == "added"
    assert done.data["card_kinds"] == list(kinds)
    assert entry.answer.card_kinds == list(kinds)
    assert entry.public()["card_kinds"] == list(kinds)


@pytest.mark.parametrize(
    ("key", "expected_note"),
    [
        ("imperative-de-waehl-capital", None),
        ("imperative-de-waehl", "wählen"),
        ("imperative-de-waehle", "wählen"),
        ("imperative-de-hol", "holen"),
    ],
)
async def test_recorded_imperative_judgement_controls_the_note(
    languages,
    recorded_imperatives,
    key,
    expected_note,
):
    article = recorded_imperatives[key]
    judgement = recorded_imperatives[f"attestation-{key}"]
    word = article["submitted"]
    anki = RecordingAnki(Added(1, None))
    cascade = ScriptedCascade(
        [Completion([article["answer"]])],
        attestations=[judgement["answer"]],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], word, False, intent="unit", typed=True)
        await pipeline.join()
    finally:
        await pipeline.close()

    assert cascade.attested == [build_attestation_prompt(languages["de"], word)]
    assert entry.answer.suggestion is None
    if expected_note is None:
        assert entry.answer.card_status == UNATTESTED_STATUS
        assert entry.answer.text == ""
        assert anki.calls == []
    else:
        assert entry.answer.card_status == ADDED_STATUS
        assert [note.word for note, *_ in anki.calls] == [expected_note]


async def test_an_inflected_single_word_uses_the_returned_dictionary_headword(languages):
    anki = RecordingAnki(Added(1, None))
    pipeline = WordPipeline(
        ScriptedCascade(
            [Completion([valid_card("одржавати", word_relation="morphology")])],
        ),
        target_lang="ru",
        anki=anki,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["sr"], "одржава", False, intent="unit")
        await pipeline.join()
    finally:
        await pipeline.close()

    assert [note.word for note, *_ in anki.calls] == ["одржавати"]
    assert entry.word == "одржава"
    assert entry.answer.card_status == ADDED_STATUS
    assert entry.answer.segment_kind == "senses"


async def test_lookup_only_skips_anki_and_reports_it_in_done(languages):
    anki = RecordingAnki(Added(1, None))
    hub = EventHub()
    pipeline = WordPipeline(
        ScriptedCascade(
            [Completion([valid_card("word", word_relation="morphology")])],
        ),
        target_lang="ru",
        events=hub,
        anki=anki,
    )
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "word", True)
            await pipeline.join()
            events = drain(subscriber)
        assert anki.calls == []
        assert entry.answer.card_status == LOOKUP_ONLY_STATUS
        assert entry.answer.no_audio is True
        assert events[-1].data["card_status"] == LOOKUP_ONLY_STATUS
        assert events[-1].data["no_audio"] is True
        assert events[-1].data["no_card_audio"] is False
    finally:
        await pipeline.close()


async def test_an_added_note_becomes_the_done_status(languages):
    anki = RecordingAnki(Added(10, None))
    hub = EventHub()
    pipeline = WordPipeline(
        ScriptedCascade([Completion([valid_card("word")])]),
        target_lang="ru",
        events=hub,
        anki=anki,
    )
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "word", False)
            await pipeline.join()
            events = drain(subscriber)
        assert len(anki.calls) == 1
        assert anki.calls[0][1] == "English::Vocabulary"
        assert entry.answer.card_status == ADDED_STATUS
        assert entry.answer.no_audio is True
        assert events[-1].data["card_status"] == ADDED_STATUS
        assert events[-1].data["no_audio"] is True
    finally:
        await pipeline.close()


async def test_a_word_whose_rating_is_refused_finishes_with_its_answer_and_its_card(
    settings,
    languages,
):
    anki = RecordingAnki(Added(10, None))
    handle = FakeHandle(
        [valid_card("word")],
        rating_error=UnknownCallError("the record was never acknowledged"),
    )
    pipeline = WordPipeline(
        fake_cascade(settings, handles=[handle]),
        target_lang="ru",
        anki=anki,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        assert entry.answer.status == "done"
        assert entry.answer.text == "analysis"
        assert entry.answer.card_status == ADDED_STATUS
        assert len(anki.calls) == 1
    finally:
        await pipeline.close()


async def test_a_decomposed_unit_keeps_its_accent_in_what_the_model_is_asked(languages):
    decomposed = "cafe\N{COMBINING ACUTE ACCENT}"
    composed = "caf\N{LATIN SMALL LETTER E WITH ACUTE}"
    cascade = ScriptedCascade([Completion([valid_card(composed)])])
    pipeline = WordPipeline(cascade, target_lang="Russian")
    pipeline.start()
    try:
        await pipeline.enqueue(languages["en"], decomposed, False, intent="unit")
        await pipeline.join()
    finally:
        await pipeline.close()

    assert cascade.prompts == [build_prompt(languages["en"], composed, "Russian", unit_intent=True)]
    assert cascade.attested == [build_attestation_prompt(languages["en"], composed)]


async def test_a_misconfigured_note_type_is_a_clear_done_status_not_a_lost_answer(languages):
    class MisconfiguredAnki:
        async def add_note(self, _note, _deck, _audio_path=None):
            raise MisconfiguredNoteTypeError

    hub = EventHub()
    pipeline = WordPipeline(
        ScriptedCascade([Completion([valid_card("word")])]),
        target_lang="ru",
        events=hub,
        anki=MisconfiguredAnki(),
    )
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "word", False)
            await pipeline.join()
            events = drain(subscriber)
        expected = "note type EchoWords is misconfigured — fix or delete it in Anki"
        assert entry.answer.status == "done"
        assert entry.answer.text == "analysis"
        assert entry.answer.card_status == CARD_FAILED_STATUS
        assert entry.answer.card_error == expected
        assert entry.answer.carded_sense is None
        assert len(entry.answer.segments) == 1
        assert events[-1].data["card_status"] == CARD_FAILED_STATUS
        assert events[-1].data["card_error"] == expected
        assert events[-1].data["carded_sense"] is None
    finally:
        await pipeline.close()


async def test_a_backend_error_publishes_the_latest_throttled_partial(languages):
    cascade = ScriptedCascade(
        [Completion(["part", "ial"], error=BackendError("secret"))],
    )
    hub = EventHub()
    pipeline = WordPipeline(
        cascade,
        target_lang="ru",
        events=hub,
        clock=iter([0.0, 0.1]).__next__,
    )
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "word", False)
            await pipeline.join()
            events = drain(subscriber)
        assert entry.answer.text == "partial"
        assert [event.data["text"] for event in events if event.name == "update"] == [
            "part",
            "partial",
        ]
        assert events[-1].name == "error"
    finally:
        await pipeline.close()


async def test_a_paid_step_reset_discards_the_pool_partial_before_continuing(languages):
    cascade = ScriptedCascade([Completion(["pool half", "paid answer"], reset_after=1)])
    hub = EventHub()
    pipeline = WordPipeline(cascade, target_lang="ru", events=hub, clock=iter([0.0, 1.0]).__next__)
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "word", False)
            await pipeline.join()
            events = drain(subscriber)
        assert entry.answer.text == "paid answer"
        assert [event.name for event in events] == [
            "accepted",
            "update",
            "reset",
            "update",
            "done",
        ]
    finally:
        await pipeline.close()


async def test_two_registered_words_run_once_at_a_time_in_fifo_order(languages):
    release_first = asyncio.Event()
    first_started = asyncio.Event()
    cascade = ScriptedCascade(
        [
            Completion(["first"], gate=release_first, started=first_started),
            Completion(["second"]),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="ru")
    pipeline.start()
    try:
        first = await pipeline.enqueue(languages["en"], "first", False)
        second = await pipeline.enqueue(languages["sr"], "други", False)
        assert [item["entry_id"] for item in pipeline.recent()] == [
            second.entry_id,
            first.entry_id,
        ]
        await first_started.wait()
        await asyncio.sleep(0)
        assert cascade.calls == ["en"]
        release_first.set()
        await pipeline.join()
        assert cascade.calls == ["en", "sr"]
        assert cascade.max_active == 1
    finally:
        await pipeline.close()


async def test_history_overflow_keeps_queued_entries_and_the_worker_alive(languages):
    release_first = asyncio.Event()
    first_started = asyncio.Event()
    cascade = ScriptedCascade(
        [
            Completion(["first"], gate=release_first, started=first_started),
            Completion(["second"]),
            Completion(["third"]),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", history_size=1)
    pipeline.start()
    try:
        first = await pipeline.enqueue(languages["en"], "first", False)
        await first_started.wait()
        second = await pipeline.enqueue(languages["en"], "second", False)

        assert [item["entry_id"] for item in pipeline.recent()] == [
            second.entry_id,
            first.entry_id,
        ]
        release_first.set()
        await pipeline.join()

        assert cascade.calls == ["en", "en"]
        assert second.answer.status == "done"
        assert pipeline.recent() == [{**second.public(), "detail_pending": False}]

        third = await pipeline.enqueue(languages["en"], "third", False)
        await pipeline.join()
        assert cascade.calls == ["en", "en", "en"]
        assert third.answer.status == "done"
        assert pipeline.recent() == [{**third.public(), "detail_pending": False}]
    finally:
        await pipeline.close()


async def _settle_a_refused_rebuild(pipeline, cascade, entry, _languages):
    cascade.refusal = PaidRefusedError("cap", "the cap is spent")
    with pytest.raises(BackendError, match="cap"):
        await pipeline.controls.rebuild(entry.entry_id)
    with pytest.raises(BackendError, match="cap"):
        await pipeline.detail.request(entry.entry_id)


async def _settle_an_unexpected_failure(pipeline, cascade, entry, _languages):
    cascade.completions.append(Completion(["half"], error=RuntimeError("broken")))
    await pipeline.controls.rebuild(entry.entry_id)


async def _settle_superseded_work(pipeline, cascade, entry, _languages):
    cascade.completions.append(Completion([corrected_card("receive")]))
    await pipeline.close()
    await pipeline.detail.request(entry.entry_id)
    await pipeline.controls.rebuild(entry.entry_id)
    await pipeline.controls.switch(entry.entry_id)
    pipeline.start()


async def _settle_work_cut_off_by_a_stop(pipeline, cascade, entry, _languages):
    started = asyncio.Event()
    cascade.completions.append(Completion(["half"], gate=asyncio.Event(), started=started))
    cascade.completions.append(Completion(["the article"]))
    await pipeline.controls.rebuild(entry.entry_id)
    await pipeline.detail.request(entry.entry_id)
    await started.wait()
    await pipeline.close()
    pipeline.start()


async def _settle_a_move_to_another_tab(pipeline, cascade, _entry, languages):
    cascade.completions.append(Completion([typed_card("Haus", "de")]))
    cascade.completions.append(Completion([valid_card("Haus")]))
    await pipeline.enqueue(languages["en"], "Haus", False, **typed())


@pytest.mark.parametrize(
    "settle",
    [
        _settle_a_refused_rebuild,
        _settle_an_unexpected_failure,
        _settle_superseded_work,
        _settle_work_cut_off_by_a_stop,
        _settle_a_move_to_another_tab,
    ],
)
async def test_however_work_ends_its_entry_and_all_kept_about_it_can_be_evicted(languages, settle):
    class Refusing(ScriptedCascade):
        refusal = None

        async def refresh_paid_availability(self, _language, *, detail=False):
            return self.refusal

    cascade = Refusing([Completion([corrected_card("recieve", "receive")])])
    pipeline = WordPipeline(
        cascade,
        target_lang="Russian",
        languages=lambda: languages,
        history_size=1,
    )
    pipeline.start()
    try:
        first = await pipeline.enqueue(languages["en"], "recieve", False)
        await pipeline.join()
        await settle(pipeline, cascade, first, languages)
        await pipeline.join()
        assert cascade.completions == []

        last = []
        for code in ("de", "en"):
            cascade.completions.append(Completion([valid_card("last")]))
            last.append(await pipeline.enqueue(languages[code], "last", False))
            await pipeline.join()

        kept = {entry.entry_id for entry in last}
        assert set(pipeline.history.entries) == kept
        assert set(pipeline._revisions) == set(pipeline._control_states) == kept
        assert pipeline.detail.pending == set()
    finally:
        await pipeline.close()


async def test_reuse_updates_the_existing_entry_without_creating_another(languages):
    cascade = ScriptedCascade([Completion(["old"]), Completion(["new"])])
    pipeline = WordPipeline(cascade, target_lang="ru")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "old", False)
        await pipeline.join()
        reused = await pipeline.enqueue(
            languages["en"],
            "new",
            True,
            reuse_entry=entry.entry_id,
        )
        await pipeline.join()
        assert reused is entry
        assert pipeline.recent() == [{**entry.public(), "detail_pending": False}]
        assert entry.word == "new"
        assert entry.answer.text == "new"
    finally:
        await pipeline.close()


async def test_reuse_supersedes_a_prior_job_while_it_is_still_queued(languages):
    cascade = ScriptedCascade([Completion(["replacement answer"])])
    pipeline = WordPipeline(cascade, target_lang="Russian")
    entry = await pipeline.enqueue(languages["en"], "old", False)
    reused = await pipeline.enqueue(
        languages["en"],
        "replacement",
        False,
        reuse_entry=entry.entry_id,
    )
    pipeline.start()
    try:
        await pipeline.join()
        assert reused is entry
        assert cascade.calls == ["en"]
        assert "replacement" in cascade.prompts[0]
        assert entry.word == "replacement"
        assert entry.answer.text == "replacement answer"
        assert entry.answer.status == "done"
    finally:
        await pipeline.close()


async def test_reuse_stops_an_active_prior_job_from_publishing_stale_results(languages):
    release_old = asyncio.Event()
    old_started = asyncio.Event()
    cascade = ScriptedCascade(
        [
            Completion(["old partial"], gate=release_old, started=old_started),
            Completion(["replacement answer"]),
        ],
    )
    hub = EventHub()
    pipeline = WordPipeline(cascade, target_lang="Russian", events=hub)
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "old", False)
            await old_started.wait()
            while entry.answer.text != "old partial":
                await asyncio.sleep(0)
            drain(subscriber)

            await pipeline.enqueue(
                languages["en"],
                "replacement",
                False,
                reuse_entry=entry.entry_id,
            )
            release_old.set()
            await pipeline.join()
            events = drain(subscriber)

        assert entry.word == "replacement"
        assert entry.answer.text == "replacement answer"
        assert entry.answer.status == "done"
        assert [event.name for event in events] == ["reset", "accepted", "update", "done"]
        assert all(event.data.get("text") != "old partial" for event in events)
        assert cascade.calls == ["en", "en"]
    finally:
        await pipeline.close()


async def test_an_unparsable_text_payload_rates_as_a_failure_without_losing_the_answer(languages):
    completion = Completion(["<b>Разбор</b> текста.===CARD==={broken"])
    pipeline = WordPipeline(ScriptedCascade([completion]), target_lang="ru")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], SENTENCE, False)
        await pipeline.join()

        assert entry.answer.text == "<b>Разбор</b> текста."
        assert entry.answer.segments == []
        assert completion.scores == [0.0]
    finally:
        await pipeline.close()


async def test_an_answer_whose_card_block_is_broken_keeps_its_analysis_on_the_page(
    settings,
    languages,
):
    """The article reads; only the card behind it failed. The reader keeps what they
    were reading, the entry says the card failed, and no paid call is made on a verdict
    about the payload."""
    handle = FakeHandle([BROKEN_CARD])
    cascade = fake_cascade(
        settings,
        handles=[handle],
        client=FakeDirectClient([valid_card("word")]),
    )
    anki = RecordingAnki(Added(7, None))
    hub = EventHub()
    pipeline = WordPipeline(cascade, target_lang="Russian", events=hub, anki=anki)
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "word", False)
            await pipeline.join()
            events = drain(subscriber)
    finally:
        await pipeline.close()
    assert anki.calls == []
    assert entry.answer.card_status == CARD_FAILED_STATUS
    assert entry.answer.model == "pool-model"
    assert entry.answer.text == "analysis"
    assert handle.scores == [0.0]
    assert cascade.broker.direct_calls == []
    # Nothing was cleared, because nothing replaced it.
    assert [event.name for event in events].count("reset") == 0


async def test_unit_intent_rejecting_a_text_verdict_leaves_the_card_failed(
    settings,
    languages,
):
    handle = FakeHandle([text_answer(AUFSTEHEN)])
    cascade = fake_cascade(
        settings,
        handles=[handle],
        client=FakeDirectClient([valid_card("aufstehen", context=SENTENCE)]),
    )
    anki = RecordingAnki(Added(7, None))
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["de"],
            "aufstehen",
            False,
            intent="unit",
            context=SENTENCE,
        )
        await pipeline.join()
    finally:
        await pipeline.close()

    assert handle.scores == [0.0]
    assert cascade.broker.direct_calls == []
    assert entry.answer.card_status == CARD_FAILED_STATUS
    assert anki.calls == []


async def test_an_answer_that_ignores_the_context_in_its_examples_still_cards(
    settings,
    languages,
):
    """The answer is no longer asked to reproduce the sentence, so examples that have
    nothing to do with it are just examples. The contextual card is built from the
    reader's own sentence, and there is no comparison left to fail."""
    context = "The bank opens at nine."
    handle = FakeHandle([card_with("bank", context_sense=0)])
    cascade = fake_cascade(settings, handles=[handle], client=FakeDirectClient())
    anki = RecordingAnki(Added(7, None))
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "bank",
            False,
            intent="unit",
            context=context,
        )
        await pipeline.join()
    finally:
        await pipeline.close()

    assert entry.answer.card_status == ADDED_STATUS
    assert cascade.broker.direct_calls == []
    note = anki.calls[0][0]
    assert note.meaning.examples[0].text == context
    assert note.meaning.examples[0].gapped == "The ___ opens at nine."


async def test_a_broken_card_block_stands_when_no_paid_model_can_replace_it(settings, languages):
    handle = FakeHandle([BROKEN_CARD])
    cascade = fake_cascade(
        settings.model_copy(update={"api_model": ""}),
        handles=[handle],
        client=FakeDirectClient(),
    )
    anki = RecordingAnki(Added(7, None))
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
    finally:
        await pipeline.close()
    assert anki.calls == []
    assert cascade.broker.direct_calls == []
    assert entry.answer.card_status == CARD_FAILED_STATUS
    assert entry.answer.no_audio is True
    assert handle.scores == [0.0]


async def test_a_unit_answer_is_judged_by_its_card_and_a_text_answer_by_its_segments(languages):
    cascade = ScriptedCascade(
        [Completion([valid_card("word")]), Completion([text_answer(AUFSTEHEN)])],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=RecordingAnki(Added(1, None)))
    pipeline.start()
    try:
        await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        await pipeline.enqueue(languages["de"], SENTENCE, False)
        await pipeline.join()
    finally:
        await pipeline.close()
    unit_check, text_check = cascade.usable_checks
    assert unit_check(valid_card("word")) is True
    assert unit_check("analysis with no card block") is False
    assert unit_check(BROKEN_CARD) is False
    assert text_check(text_answer(AUFSTEHEN)) is True
    assert text_check("prose with no segments block") is False


NOT_A_WORD = '{"verdict": "not_a_word", "read_as": "", "equivalents": []}'


def reverse_sentence(translation):
    return json.dumps(
        {"verdict": "sentence", "read_as": "", "equivalents": [], "translation": translation},
        ensure_ascii=False,
    )


def typed_text(named, translation="Перевод."):
    return (
        f'{translation}===CARD==={{"kind":"text","submission":"x",'
        f'"submission_language":"{named}","combinations":[]}}'
    )


async def test_a_forced_reverse_cards_the_first_equivalent_and_offers_the_others(languages):
    spoken = []

    async def fetch_audio(text, _language):
        spoken.append(text)

    anki = MutableAnki([Added(7, None, ("Recognition",))])
    reverse = Completion([reverse_words(TABLE, DESK)])
    cascade = ScriptedCascade([reverse, Completion([valid_card("table", context=TABLE[1])])])
    hub = EventHub()
    pipeline = WordPipeline(
        cascade,
        target_lang="Russian",
        events=hub,
        anki=anki,
        audio=fetch_audio,
    )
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
            events = drain(subscriber)

        renamed = {
            "word": "table",
            "typed_word": "стол",
            "read_as": None,
            "context": TABLE[1],
            "requested_shape": "unit",
        }
        (reset,) = [event.data for event in events if event.name == "reset"]
        assert {key: reset[key] for key in renamed} == renamed
        # From here the entry is the one a tap on a chip for "table" would have made.
        assert [note.word for note, _deck, _audio in anki.calls] == ["table"]
        assert (entry.word, entry.answer.shown_spelling, entry.typed_word) == (
            "table",
            "table",
            "стол",
        )
        assert (entry.answer.card_status, entry.context) == (ADDED_STATUS, TABLE[1])
        assert (entry.answer.segment_kind, entry.answer.segments) == ("equivalents", chips(DESK))
        assert entry.answer.carded_sense is None
        assert entry.answer.detail_word == "table"
        # The typed target word is never spoken in the tab's voice.
        assert spoken == ["table", TABLE[1]]
        assert REVERSE_MARK in cascade.prompts[0]
        assert 'Wording: "стол"' in cascade.prompts[0]
        assert 'Make a card for this selected unit: "table"' in cascade.prompts[1]
        assert "submission_language" not in cascade.prompts[1]
        assert cascade.trace_ids == [f"{entry.entry_id}-reverse", entry.entry_id]
        assert reverse.scores == [1.0]
        assert await pipeline.controls.delete(entry.entry_id) == "table"
        assert anki.removed == [(7, None)]
    finally:
        await pipeline.close()


async def test_a_reversal_names_the_word_the_typed_one_was_read_as(languages):
    """A slip or an inflected form is shown with the word it was taken for, so the
    reader sees whose equivalents these are."""
    cascade = ScriptedCascade(
        [
            Completion([reverse_words(TABLE, read_as="стол")]),
            Completion([valid_card("table", context=TABLE[1])]),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "Столы",
            False,
            intent="unit",
            reverse="script",
        )
        await pipeline.join()

        assert (entry.typed_word, entry.read_as, entry.word) == ("Столы", "стол", "table")
    finally:
        await pipeline.close()


async def test_a_single_equivalent_keeps_the_sense_chips_of_its_own_article(languages):
    cascade = ScriptedCascade(
        [Completion([reverse_words(TABLE)]), Completion([valid_card("table", context=TABLE[1])])],
    )
    pipeline = WordPipeline(
        cascade,
        target_lang="Russian",
        anki=RecordingAnki(Added(7, None)),
    )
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

        assert entry.answer.segment_kind == "senses"
        assert [chip["label"] for chip in entry.answer.segments] == ["table"]
    finally:
        await pipeline.close()


async def test_a_lookup_only_reverse_finds_the_word_and_makes_no_card(languages):
    anki = RecordingAnki(Added(7, None))
    cascade = ScriptedCascade(
        [Completion([reverse_words(TABLE)]), Completion([valid_card("table", context=TABLE[1])])],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "стол",
            True,
            intent="unit",
            reverse="forced",
        )
        await pipeline.join()

        assert (entry.word, entry.answer.card_status) == ("table", LOOKUP_ONLY_STATUS)
        assert anki.calls == []
    finally:
        await pipeline.close()


async def test_an_equivalent_the_judgement_refuses_is_withheld_and_the_others_stay(languages):
    """The first equivalent goes through the judgement like any word. The others are
    kept: each is judged afresh when it is tapped."""
    anki = RecordingAnki(Added(7, None))
    cascade = ScriptedCascade(
        [
            Completion([reverse_words(TABLE, DESK)]),
            Completion([valid_card("table", context=TABLE[1])]),
        ],
        attestations=[REFUSED],
    )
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

        assert (entry.answer.card_status, entry.answer.text) == (UNATTESTED_STATUS, "")
        assert (entry.answer.segment_kind, entry.answer.segments) == ("equivalents", chips(DESK))
        assert entry.answer.reverse_offered is False
        assert anki.calls == []
    finally:
        await pipeline.close()


async def test_a_forced_reverse_of_no_word_says_so_and_stores_nothing(languages):
    anki = RecordingAnki(Added(7, None))
    spoken = []

    async def fetch_audio(text, _language):
        spoken.append(text)

    cascade = ScriptedCascade([Completion([NOT_A_WORD])])
    hub = EventHub()
    pipeline = WordPipeline(
        cascade,
        target_lang="Russian",
        events=hub,
        anki=anki,
        audio=fetch_audio,
    )
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(
                languages["sr"],
                "фывапр",
                False,
                intent="unit",
                reverse="forced",
                shared_script=True,
            )
            await pipeline.join()
            done = drain(subscriber)[-1]

        # A reader who asked for the target reading is not handed the tab's one instead.
        assert (done.name, done.data["card_status"]) == ("done", REVERSE_NOT_A_WORD_STATUS)
        assert (entry.answer.action, entry.word) == (REVERSE_NOT_A_WORD_STATUS, "фывапр")
        assert (entry.answer.status, entry.answer.text, entry.answer.segments) == ("done", "", [])
        assert anki.calls == []
        assert spoken == []
        assert len(cascade.prompts) == 1
        assert pipeline.counters("sr") == {"lookup_only": 0}
    finally:
        await pipeline.close()


async def test_a_reversed_sentence_goes_down_the_text_path_as_its_translation(languages):
    spoken = []

    async def fetch_audio(text, _language):
        spoken.append(text)

    anki = RecordingAnki(Added(7, None))
    cascade = ScriptedCascade(
        [
            Completion([reverse_sentence("I am going home.")]),
            Completion(['Я иду домой.===CARD==={"kind":"text","combinations":[]}']),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki, audio=fetch_audio)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "я иду домой", False, reverse="script")
        await pipeline.join()

        assert (entry.word, entry.typed_word) == ("I am going home.", "я иду домой")
        assert (entry.answer.card_status, entry.answer.shape, entry.answer.segment_kind) == (
            TEXT_STATUS,
            "text",
            "text",
        )
        assert [chip["label"] for chip in entry.answer.segments] == ["I", "am", "going", "home"]
        assert 'Analyse this submitted text: "I am going home."' in cascade.prompts[1]
        assert "submission_language" not in cascade.prompts[1]
        assert spoken == ["I am going home."]
        assert anki.calls == []
        # Text is never asked about as a wording.
        assert cascade.attested == []
    finally:
        await pipeline.close()


async def test_only_typed_input_is_asked_which_language_it_is_in(languages):
    cascade = ScriptedCascade(
        [Completion([typed_card("word", "en")]), Completion([valid_card("word")])],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=RecordingAnki(Added(7, None)))
    pipeline.start()
    try:
        typed_entry = await pipeline.enqueue(languages["en"], "word", False, **typed())
        chip = await pipeline.enqueue(languages["en"], "word", False, intent="unit")
        await pipeline.join()

        assert "submission_language" in cascade.prompts[0]
        assert "submission_language" not in cascade.prompts[1]
        assert (typed_entry.answer.card_status, chip.answer.card_status) == (
            ADDED_STATUS,
            ADDED_STATUS,
        )
    finally:
        await pipeline.close()


async def test_a_refused_word_the_answer_names_the_targets_is_looked_up_in_reverse(languages):
    grad = ("grad", "Ovo je lep grad.", "grad")
    anki = RecordingAnki(Added(7, None))
    hub = EventHub()
    cascade = ScriptedCascade(
        [
            Completion([typed_card("город", "ru")]),
            Completion([reverse_words(grad, read_as="город")]),
            Completion([valid_card("grad", context=grad[1])]),
        ],
        attestations=[REFUSED],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", events=hub, anki=anki)
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["sr"], "город", False, **typed())
            await pipeline.join()
            events = drain(subscriber)

        assert (entry.word, entry.typed_word, entry.answer.card_status) == (
            "grad",
            "город",
            ADDED_STATUS,
        )
        assert [note.word for note, _deck, _audio in anki.calls] == ["grad"]
        assert entry.answer.reverse_offered is False
        # The tab's own answer about «город» was withheld throughout, and dropped.
        assert [event.data["text"] for event in events if event.name == "update"] == ["analysis"]
        assert cascade.trace_ids == [entry.entry_id, f"{entry.entry_id}-reverse", entry.entry_id]
    finally:
        await pipeline.close()


async def test_a_vouched_word_stays_the_tabs_whatever_language_the_answer_names(languages):
    """The line alone takes a rare word of the tab spelled like a common target word
    for the target's (врач, a sorcerer), so the judgement has to refuse it as well."""
    anki = RecordingAnki(Added(7, None))
    cascade = ScriptedCascade([Completion([typed_card("врач", "ru")])])
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["sr"], "врач", False, **typed())
        await pipeline.join()

        assert (entry.word, entry.typed_word, entry.answer.card_status) == (
            "врач",
            None,
            ADDED_STATUS,
        )
        assert len(cascade.prompts) == 1
    finally:
        await pipeline.close()


async def test_a_target_reading_never_reverses_an_alphabet_the_target_does_not_write(
    languages,
):
    """Latin on the Serbian tab with a Russian target: nobody types Russian in Latin
    letters, so the answer's reading of it is not acted on."""
    cascade = ScriptedCascade([Completion([typed_card("grad", "ru")])], attestations=[REFUSED])
    pipeline = WordPipeline(cascade, target_lang="Russian")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["sr"],
            "grad",
            False,
            **typed(shared_script=False, offers_reverse=False),
        )
        await pipeline.join()

        assert (entry.answer.card_status, entry.typed_word) == (UNATTESTED_STATUS, None)
        assert len(cascade.prompts) == 1
    finally:
        await pipeline.close()


async def test_text_the_answer_names_the_targets_is_translated_without_a_judgement(languages):
    """Text has no judgement to wait for: its own words say which language it is."""
    cascade = ScriptedCascade(
        [
            Completion([typed_text("ru")]),
            Completion([reverse_sentence("Idemo kući.")]),
            Completion(['Мы идём домой.===CARD==={"kind":"text","combinations":[]}']),
        ],
    )
    hub = EventHub()
    pipeline = WordPipeline(cascade, target_lang="Russian", events=hub)
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(
                languages["sr"],
                "мы идём домой",
                False,
                typed=True,
                shared_script=True,
            )
            await pipeline.join()
            events = drain(subscriber)

        assert (entry.word, entry.typed_word) == ("Idemo kući.", "мы идём домой")
        assert (entry.answer.card_status, entry.answer.text) == (TEXT_STATUS, "Мы идём домой.")
        assert cascade.attested == []
        resets = [event.data for event in events if event.name == "reset"]
        assert (resets[-1]["word"], resets[-1]["requested_shape"]) == ("Idemo kući.", None)
    finally:
        await pipeline.close()


async def test_a_target_reading_no_lookup_confirms_leaves_the_answer_in_hand(languages):
    """Today's outcome is the floor: «йош» is Serbian још typed on a Russian keyboard,
    and when the lookup finds no Russian word the tab's answer goes on as it would
    have, with no second article asked for."""
    anki = RecordingAnki(Added(7, None))
    corrected = card_with(
        "још",
        word_relation="typo",
        suggestion="још",
        submission="йош",
        submission_language="ru",
    )
    cascade = ScriptedCascade(
        [Completion([corrected]), Completion([NOT_A_WORD])],
        attestations=[REFUSED, VOUCHED_ANSWER],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["sr"], "йош", False, **typed())
        await pipeline.join()

        assert [note.word for note, _deck, _audio in anki.calls] == ["још"]
        assert (entry.answer.card_status, entry.typed_word) == (ADDED_STATUS, None)
        assert len(cascade.prompts) == 2
    finally:
        await pipeline.close()


async def test_a_refusal_the_lookup_already_answered_is_not_offered_the_lookup_again(languages):
    cascade = ScriptedCascade(
        [Completion([typed_card("фывапр", "ru")]), Completion([NOT_A_WORD])],
        attestations=[REFUSED],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian")
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["sr"], "фывапр", False, **typed())
        await pipeline.join()

        assert entry.answer.card_status == UNATTESTED_STATUS
        assert entry.answer.reverse_offered is False
    finally:
        await pipeline.close()


async def test_input_in_another_of_the_readers_languages_moves_to_its_tab(languages):
    anki = RecordingAnki(Added(7, None))
    hub = EventHub()
    cascade = ScriptedCascade(
        [Completion([typed_card("Haus", "de")]), Completion([valid_card("Haus")])],
    )
    pipeline = WordPipeline(
        cascade,
        target_lang="Russian",
        languages=lambda: languages,
        events=hub,
        anki=anki,
    )
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(
                languages["en"],
                "Haus",
                False,
                **typed(shared_script=False, offers_reverse=False),
            )
            await pipeline.join()
            events = drain(subscriber)

        moved = [event.data for event in events if event.name == "moved"]
        assert [(data["lang"], data["language"], data["text"]) for data in moved] == [
            ("de", "Deutsch", ""),
        ]
        assert (entry.lang, entry.language, entry.answer.card_status) == (
            "de",
            "Deutsch",
            ADDED_STATUS,
        )
        assert [(note.word, deck) for note, deck, _audio in anki.calls] == [
            ("Haus", "German::Vocabulary"),
        ]
        # Asked once: the tab it lands on answers by its own rules and is not read again.
        assert cascade.calls == ["en", "de"]
        assert "submission_language" not in cascade.prompts[1]
    finally:
        await pipeline.close()


async def test_a_moved_word_and_one_waiting_on_its_new_tab_keep_their_own_notes(languages):
    """The word typed on the other tab is queued while the first is still being answered,
    and deleting either card takes that entry's note and not its neighbour's."""
    anki = MutableAnki([Added(7, "haus.mp3"), Added(8, "tisch.mp3")])
    cascade = ScriptedCascade(
        [
            Completion([typed_card("Haus", "de")]),
            Completion([valid_card("Haus")]),
            Completion([valid_card("Tisch")]),
        ],
    )
    pipeline = WordPipeline(
        cascade,
        target_lang="Russian",
        languages=lambda: languages,
        anki=anki,
    )
    moved = await pipeline.enqueue(
        languages["en"],
        "Haus",
        False,
        **typed(shared_script=False, offers_reverse=False),
    )
    later = await pipeline.enqueue(languages["de"], "Tisch", False, intent="unit")
    pipeline.start()
    try:
        await pipeline.join()

        assert (moved.lang, later.lang) == ("de", "de")
        assert (moved.answer.card_status, later.answer.card_status) == (ADDED_STATUS, ADDED_STATUS)
        assert [(note.word, deck) for note, deck, _audio in anki.calls] == [
            ("Haus", "German::Vocabulary"),
            ("Tisch", "German::Vocabulary"),
        ]

        await pipeline.controls.delete(moved.entry_id)
        assert anki.removed == [(7, "haus.mp3")]
        assert (moved.answer.card_status, later.answer.card_status) == (
            DELETED_STATUS,
            ADDED_STATUS,
        )
        await pipeline.controls.delete(later.entry_id)
        assert anki.removed == [(7, "haus.mp3"), (8, "tisch.mp3")]
    finally:
        await pipeline.close()


async def test_croatian_named_by_the_answer_is_serbian_to_the_reader_of_a_serbian_tab(
    languages,
):
    """Both languages spell «kuća» alike and a model names it by either; to this reader
    they are one language, so it moves to the Serbian tab instead of being headed as a
    translation from a language nobody here is learning."""
    cascade = ScriptedCascade(
        [Completion([typed_card("kuća", "hr")]), Completion([valid_card("kuća")])],
    )
    pipeline = WordPipeline(
        cascade,
        target_lang="Russian",
        languages=lambda: languages,
        anki=RecordingAnki(Added(7, None)),
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["de"],
            "kuća",
            False,
            **typed(shared_script=False, offers_reverse=False),
        )
        await pipeline.join()

        assert (entry.lang, entry.answer.card_status, entry.answer.foreign_language) == (
            "sr",
            ADDED_STATUS,
            None,
        )
    finally:
        await pipeline.close()


@pytest.mark.parametrize("named", ["hr", "bs", "sr", "SR"])
async def test_the_serbian_tabs_own_wording_stays_whatever_standard_it_is_named_by(
    languages,
    named,
):
    anki = RecordingAnki(Added(7, None))
    cascade = ScriptedCascade([Completion([typed_card("kuća", named)])])
    pipeline = WordPipeline(
        cascade,
        target_lang="Russian",
        languages=lambda: languages,
        anki=anki,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["sr"],
            "kuća",
            False,
            **typed(shared_script=False, offers_reverse=False),
        )
        await pipeline.join()

        assert (entry.lang, entry.answer.card_status, entry.answer.foreign_language) == (
            "sr",
            ADDED_STATUS,
            None,
        )
        assert len(cascade.prompts) == 1
    finally:
        await pipeline.close()


async def test_a_reader_with_a_croatian_tab_is_moved_there(languages):
    croatian = replace(languages["sr"], code="hr", name="Hrvatski", script="latin")
    tabs = {**languages, "hr": croatian}
    cascade = ScriptedCascade(
        [Completion([typed_card("kuća", "hr")]), Completion([valid_card("kuća")])],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", languages=lambda: tabs)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "kuća",
            False,
            **typed(shared_script=False, offers_reverse=False),
        )
        await pipeline.join()

        assert entry.lang == "hr"
    finally:
        await pipeline.close()


async def test_input_a_tab_cannot_write_is_not_moved_to_it(languages):
    """The answer named a language whose tab takes another alphabet, so there is
    nothing that tab could do with these letters."""
    cyrillic_only = replace(languages["sr"], code="bg", name="Български", script="cyrillic")
    tabs = {**languages, "bg": cyrillic_only}
    cascade = ScriptedCascade([Completion([typed_card("kuka", "bg")])])
    pipeline = WordPipeline(cascade, target_lang="Russian", languages=lambda: tabs)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "kuka",
            False,
            **typed(shared_script=False, offers_reverse=False),
        )
        await pipeline.join()

        assert (entry.lang, len(cascade.prompts)) == ("en", 1)
    finally:
        await pipeline.close()


async def test_input_in_a_language_no_tab_teaches_is_translated_and_nothing_more(languages):
    """The reader is not learning French: the answer stays as written, with no card,
    no chips and nothing spoken in the English voice — and the English judgement,
    which rightly finds the word unused in English, withholds none of it."""
    spoken = []

    async def fetch_audio(text, _language):
        spoken.append(text)

    anki = RecordingAnki(Added(7, None))
    hub = EventHub()
    cascade = ScriptedCascade(
        [Completion([typed_card("chaussure", "fr")])],
        attestations=[REFUSED],
    )
    pipeline = WordPipeline(
        cascade,
        target_lang="Russian",
        languages=lambda: languages,
        events=hub,
        anki=anki,
        audio=fetch_audio,
    )
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(
                languages["en"],
                "chaussure",
                False,
                **typed(shared_script=False, offers_reverse=False),
            )
            await pipeline.join()
            done = drain(subscriber)[-1]

        assert (entry.answer.card_status, entry.answer.action) == (FOREIGN_STATUS, FOREIGN_STATUS)
        assert (entry.answer.foreign_language, entry.answer.text) == ("fr", "analysis")
        assert (done.data["foreign_language"], done.data["text"]) == ("fr", "analysis")
        assert (entry.answer.segments, entry.answer.shape, entry.answer.suggestion) == (
            [],
            None,
            None,
        )
        assert (entry.answer.audio_url, entry.answer.no_audio) == (None, False)
        assert entry.answer.paid_answer_available is False
        assert entry.lang == "en"
        assert anki.calls == []
    finally:
        await pipeline.close()


@pytest.mark.parametrize(
    ("answer", "attestations", "submission", "offered"),
    [
        # One typed word the tab's language refuses may be a target word instead.
        (typed_card("книга", "sr"), [REFUSED], typed(), True),
        # A refused lookup made no card either way, and is offered the same reading.
        (typed_card("книга", "sr"), [REFUSED], typed(lookup_only=True), True),
        # A chip comes from the app's own answer, and is never offered it.
        (valid_card("книга"), [REFUSED], {"intent": "unit"}, False),
        # A word the tab's language takes needs no other reading.
        (typed_card("књига", "sr"), [], typed(), False),
    ],
)
async def test_a_typed_word_the_tab_refuses_is_offered_the_target_reading(
    languages,
    answer,
    attestations,
    submission,
    offered,
):
    hub = EventHub()
    cascade = ScriptedCascade([Completion([answer])], attestations=attestations)
    pipeline = WordPipeline(cascade, target_lang="Russian", events=hub)
    lookup_only = submission.pop("lookup_only", False)
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["sr"], "книга", lookup_only, **submission)
            await pipeline.join()
            done = drain(subscriber)[-1]

        assert entry.answer.reverse_offered is offered
        assert done.data["reverse_offered"] is offered
    finally:
        await pipeline.close()


async def test_a_misspelling_the_answer_corrects_and_cards_is_not_offered_the_lookup(languages):
    corrected = card_with(
        "књига",
        word_relation="typo",
        suggestion="књига",
        submission="кнйига",
        submission_language="sr",
    )
    cascade = ScriptedCascade(
        [Completion([corrected])],
        attestations=[REFUSED, VOUCHED_ANSWER],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=RecordingAnki(Added(7, None)))
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["sr"], "кнйига", False, **typed())
        await pipeline.join()

        assert (entry.answer.card_status, entry.answer.reverse_offered) == (ADDED_STATUS, False)
    finally:
        await pipeline.close()


async def test_a_noun_is_carded_in_its_citation_and_rebuilt_by_its_headword(languages):
    kinds = ("Recognition", "Recall", "ContextRecognition", "ContextProduction")
    anki = MutableAnki([Added(1, None, kinds), Added(2, None, kinds)])
    cascade = ScriptedCascade(
        [
            Completion([cited_card("Hund", "der Hund")]),
            Completion([cited_card("Hund", "der Hund")]),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Hund", False)
        await pipeline.join()
        await pipeline.controls.rebuild(entry.entry_id)
        await pipeline.join()
    finally:
        await pipeline.close()

    assert [(note.word, note.card_word) for note, *_ in anki.calls] == [
        ("Hund", "der Hund"),
        ("Hund", "der Hund"),
    ]
    assert cascade.prompts[1] == build_prompt(languages["de"], "Hund", "Russian", unit_intent=True)
    assert entry.answer.analysed_as is None


async def test_an_answer_that_cites_nothing_cards_the_plain_headword(languages):
    anki = RecordingAnki(Added(1, None))
    answer = {
        "kind": "unit",
        "word": "Hund",
        "word_relation": "same",
        "suggestion": "",
        "meanings": [{"label": "", "translations": ["собака"], "examples": [example("Hund")]}],
        "segments": [],
    }
    pipeline = WordPipeline(
        ScriptedCascade([Completion([f"analysis===CARD==={json.dumps(answer)}"])]),
        target_lang="ru",
        anki=anki,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Hund", False)
        await pipeline.join()
    finally:
        await pipeline.close()

    assert entry.answer.card_status == ADDED_STATUS
    assert [note.card_word for note, _deck, _audio in anki.calls] == ["Hund"]


async def test_a_tapped_noun_is_carded_with_the_gender_of_the_sense_in_its_sentence(
    languages,
):
    context = "Der Sturm überraschte die Fischer auf hoher See."
    meanings = [
        {
            "citation": citation,
            "label": label,
            "translations": [translation],
            "examples": [example("See")],
        }
        for citation, label, translation in (
            ("der See", "baden", "озеро"),
            ("die See", "Schiff", "море"),
        )
    ]
    anki = RecordingAnki(Added(1, None))
    answer = card_with(
        "See",
        meanings=meanings,
        context_sense=1,
        context_surface="See",
    )
    pipeline = WordPipeline(ScriptedCascade([Completion([answer])]), target_lang="ru", anki=anki)
    pipeline.start()
    try:
        await pipeline.enqueue(languages["de"], "See", False, intent="unit", context=context)
        await pipeline.join()
    finally:
        await pipeline.close()

    ((note, _deck, _audio),) = anki.calls
    assert (note.word, note.card_word) == ("See", "die See")
    assert note.meaning.examples[0].highlighted == (
        "Der Sturm überraschte die Fischer auf hoher <b>See</b>."
    )
