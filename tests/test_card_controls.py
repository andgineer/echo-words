"""Rebuilding, switching and deleting the card of a finished entry."""

import asyncio

import pytest
from fakes import (
    BROKEN_CARD,
    POOL_MISSED,
    REVERSE_MARK,
    Completion,
    FakeDirectClient,
    FakeHandle,
    MutableAnki,
    RecordingAnki,
    ScriptedCascade,
    card_with,
    chips,
    corrected_card,
    drain,
    fake_cascade,
    reverse_words,
    text_answer,
    typo_card,
    valid_card,
)

from echo_words.anki_store import Added
from echo_words.answer_parser import MAX_COMPLETE_ANSWER_CHARS
from echo_words.broker import BackendError
from echo_words.events import Event, EventHub
from echo_words.jobs import (
    ADDED_STATUS,
    CARD_FAILED_STATUS,
    DELETED_STATUS,
    LOOKUP_ONLY_STATUS,
    MISSPELLED_STATUS,
    RequestExpiredError,
)
from echo_words.pipeline import WordPipeline
from echo_words.prompt import build_attestation_prompt, build_prompt

pytestmark = pytest.mark.anyio


async def test_a_rebuild_retains_unit_intent_and_replaces_with_the_returned_headword(languages):
    kinds = ("Recognition", "Recall", "ContextRecognition", "ContextProduction")
    anki = MutableAnki([Added(1, None, kinds), Added(2, None, kinds)])
    cascade = ScriptedCascade(
        [
            Completion(
                [
                    valid_card(
                        "give up",
                        context="She gave up yesterday.",
                        word_relation="morphology",
                    ),
                ],
            ),
            Completion(
                [
                    valid_card(
                        "give up",
                        context="She gave up yesterday.",
                        word_relation="morphology",
                    ),
                ],
            ),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "gave up",
            False,
            intent="unit",
            context="She gave up yesterday.",
        )
        await pipeline.join()
        await pipeline.controls.rebuild(entry.entry_id)
        await pipeline.join()
    finally:
        await pipeline.close()

    assert all("The learner selected this unit" in prompt for prompt in cascade.prompts)
    assert anki.calls[0][0].word == "give up"
    assert anki.replaced[0][1].word == "give up"
    assert entry.word == "gave up"


async def test_lookup_only_unit_has_detail_but_no_card_to_rebuild(languages):
    pipeline = WordPipeline(
        ScriptedCascade([Completion([valid_card("word")]), Completion(["the article"])]),
        target_lang="ru",
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", True)
        await pipeline.join()

        assert entry.answer.shape == "unit"
        assert await pipeline.detail.request(entry.entry_id) == {
            "entry_id": entry.entry_id,
            "queued": True,
        }
        with pytest.raises(BackendError, match="no card to rebuild"):
            await pipeline.controls.rebuild(entry.entry_id)
    finally:
        await pipeline.close()


async def test_a_rebuild_asks_about_a_headword_by_its_words_as_its_chip_did(languages):
    cascade = ScriptedCascade(
        [
            Completion([valid_card("Happy birthday!")]),
            Completion([corrected_card("Happy birthday!")]),
        ],
    )
    anki = MutableAnki([Added(1, "old.mp3"), Added(2, "new.mp3")])
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "Happy birthday", False, intent="unit")
        await pipeline.join()
        await pipeline.controls.rebuild(entry.entry_id)
        await pipeline.join()

        chip = build_prompt(languages["en"], "Happy birthday", "Russian", unit_intent=True)
        assert cascade.prompts == [chip, chip]
        assert [(note_id, note.word) for note_id, note, *_ in anki.replaced] == [
            (1, "Happy birthday!"),
        ]
        assert entry.word == "Happy birthday"
    finally:
        await pipeline.close()


async def test_rebuild_replaces_the_note_keeps_audio_and_reuses_the_entry(
    settings,
    languages,
    tmp_path,
):
    audio = tmp_path / "pronunciation-aabbccddeeff00112233.mp3"
    audio.write_bytes(b"audio")
    audio_calls = []

    async def fetch(word, _language):
        audio_calls.append(word)
        return audio

    anki = MutableAnki([Added(1, "old.mp3"), Added(2, "new.mp3")])
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle([valid_card("word")])],
        client=FakeDirectClient([corrected_card("word")]),
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki, audio=fetch)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        await pipeline.controls.rebuild(entry.entry_id)
        await pipeline.join()

        assert anki.removed == []
        assert [(call[0], call[4]) for call in anki.replaced] == [(1, "old.mp3")]
        assert [call[2] for call in anki.calls] == [audio, audio]
        assert audio_calls == ["word"]
        assert pipeline.recent()[0]["entry_id"] == entry.entry_id
        assert entry.answer.text == "analysis for word"
        assert cascade.calls_today == 1
    finally:
        await pipeline.close()


async def test_rebuild_refused_by_the_cap_changes_nothing(settings, languages):
    cascade = fake_cascade(
        settings.model_copy(update={"api_daily_cap": 1}),
        handles=[FakeHandle([valid_card("word")])],
    )
    pipeline = WordPipeline(
        cascade,
        target_lang="Russian",
        anki=RecordingAnki(Added(1, None)),
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        before = entry.public()
        cascade.spend_paid_call(languages["en"])

        with pytest.raises(BackendError, match="cap"):
            await pipeline.controls.rebuild(entry.entry_id)

        assert entry.public() == before
        assert cascade.broker.direct_calls == []
        assert cascade.calls_today == 1
    finally:
        await pipeline.close()


async def test_correction_switch_is_reversible_and_the_entry_follows_its_latest_note(
    languages,
    tmp_path,
):
    paths = {}

    async def fetch(word, _language):
        path = tmp_path / f"pronunciation-{word}-aabbccddeeff0011.mp3"
        path.write_bytes(word.encode())
        paths[word] = path
        return path

    anki = MutableAnki(
        [Added(1, "one.mp3"), Added(2, "two.mp3"), Added(3, "three.mp3")],
    )
    named_other = card_with("Straße", word_relation="typo", suggestion="Strasse")
    cascade = ScriptedCascade(
        [
            Completion([named_other]),
            Completion([corrected_card("Strasse")]),
            Completion([named_other]),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki, audio=fetch)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Strase", False)
        await pipeline.join()
        # The answer carded the spelling it analysed and named another one beside it,
        # so the switch is an offer rather than a question to answer first.
        assert (entry.answer.card_status, entry.answer.suggestion) == (ADDED_STATUS, "Strasse")
        assert entry.answer.carded_sense == 0
        entry.answer.detail_html = "details for the carded spelling"
        await pipeline.controls.switch(entry.entry_id)
        await pipeline.join()

        assert entry.word == "Strasse"
        assert entry.answer.suggestion == "Strase"
        assert entry.answer.detail_html == ""
        assert pipeline.recent()[0]["entry_id"] == entry.entry_id

        await pipeline.controls.switch(entry.entry_id)
        await pipeline.join()
        assert entry.word == "Strase"
        assert entry.answer.suggestion == "Strasse"
        assert anki.removed == []
        assert [(call[0], call[4]) for call in anki.replaced] == [
            (1, "one.mp3"),
            (2, "two.mp3"),
        ]
        # The recording of the spelling switched away from stays in the cache, where
        # the next send of that word finds it.
        assert paths["Strasse"].exists()
        await pipeline.controls.delete(entry.entry_id)
        assert anki.removed == [(3, "three.mp3")]
    finally:
        await pipeline.close()


async def test_a_switch_asks_about_a_suggestion_by_its_words_and_shows_it_as_written(
    languages,
):
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade(
        [
            Completion([corrected_card("Gute Nact!", "Gute Nacht!")]),
            Completion([typo_card("Gute Nacht!")]),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Gute Nact!", False, typed=True)
        await pipeline.join()
        assert (entry.answer.card_status, entry.answer.suggestion) == (
            MISSPELLED_STATUS,
            "Gute Nacht!",
        )

        await pipeline.controls.switch(entry.entry_id)
        await pipeline.join()

        assert cascade.attested == [build_attestation_prompt(languages["de"], "Gute Nacht")]
        assert cascade.prompts[-1] == build_prompt(
            languages["de"],
            "Gute Nacht",
            "Russian",
            unit_intent=True,
        )
        assert [note.word for note, _deck, _audio in anki.calls] == ["Gute Nacht!"]
        assert (entry.word, entry.answer.shown_spelling, entry.answer.suggestion) == (
            "Gute Nacht!",
            "Gute Nacht!",
            "Gute Nact!",
        )
    finally:
        await pipeline.close()


async def test_queued_rebuild_refused_at_processing_time_changes_nothing(settings, languages):
    cascade = fake_cascade(
        settings.model_copy(update={"api_daily_cap": 1}),
        handles=[FakeHandle([valid_card("word")])],
        client=FakeDirectClient([corrected_card("word")]),
    )
    anki = MutableAnki([Added(1, "old.mp3"), Added(2, "new.mp3")])
    hub = EventHub()
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki, events=hub)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        before = entry.public()

        await pipeline.close()
        async with hub.subscribe() as subscriber:
            await pipeline.controls.rebuild(entry.entry_id)
            cascade.spend_paid_call(languages["en"])
            pipeline.start()
            await pipeline.join()
            events = drain(subscriber)

        assert entry.public() == before
        assert anki.replaced == []
        assert cascade.broker.direct_calls == []
        assert events[-1] == Event(
            "control_error",
            {
                "entry_id": entry.entry_id,
                "message": "cap",
            },
        )
    finally:
        await pipeline.close()


async def test_lookup_switch_stays_cardless(languages):
    cascade = ScriptedCascade(
        [Completion([corrected_card("recieve", "receive")]), Completion([valid_card("receive")])],
    )
    anki = MutableAnki([])
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "recieve", True)
        await pipeline.join()
        await pipeline.controls.switch(entry.entry_id)
        await pipeline.join()
        assert entry.lookup_only is True
        assert entry.answer.card_status.startswith(LOOKUP_ONLY_STATUS)
        assert anki.calls == []
    finally:
        await pipeline.close()


async def test_a_switch_that_stores_nothing_keeps_the_note_and_the_audio_it_had(
    languages,
    tmp_path,
):
    """A replacement that never happened leaves the previous note and its media exactly
    as they were, and says so: the reader still has the card they had."""
    audio = tmp_path / "pronunciation-aabbccddeeff00112233.mp3"
    audio.write_bytes(b"audio")

    async def fetch(_word, _language):
        return audio

    anki = MutableAnki([Added(7, "media.mp3")])
    cascade = ScriptedCascade(
        [
            Completion([card_with("Straße", word_relation="typo", suggestion="Strasse")]),
            Completion(["no answer block at all"]),
        ],
    )
    pipeline = WordPipeline(
        cascade,
        target_lang="Russian",
        anki=anki,
        audio=fetch,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Strase", False)
        await pipeline.join()
        assert (entry.answer.card_status, entry.answer.suggestion) == (ADDED_STATUS, "Strasse")

        await pipeline.controls.switch(entry.entry_id)
        await pipeline.join()

        assert entry.answer.card_status == CARD_FAILED_STATUS
        assert entry.answer.card_kept is True
        assert entry.answer.carded_sense is None
        assert anki.removed == []
        assert entry.answer.audio_file == audio.name
        assert audio.exists()
    finally:
        await pipeline.close()


async def test_a_switch_over_an_uncarded_answer_gives_the_entry_its_first_note(languages):
    """The misspelling was left uncarded, so the switch that cards the correction adds
    a note rather than replacing one, and the reader can delete it."""
    anki = MutableAnki([Added(7, "media.mp3")])
    cascade = ScriptedCascade(
        [
            Completion([corrected_card("recieve", "receive")]),
            Completion([valid_card("receive")]),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "recieve", False)
        await pipeline.join()
        assert entry.answer.card_status == MISSPELLED_STATUS

        await pipeline.controls.switch(entry.entry_id)
        await pipeline.join()

        assert entry.answer.card_status == ADDED_STATUS
        assert anki.replaced == []
        assert await pipeline.controls.delete(entry.entry_id) == "receive"
        assert anki.removed == [(7, "media.mp3")]
    finally:
        await pipeline.close()


async def test_delete_card_removes_the_note_and_its_media_and_keeps_the_recording(
    languages,
    tmp_path,
):
    """The cards go and the analysis stays, recording included: a cached file is
    addressed by its text and shared with every other entry for the same word, so it
    belongs to the cache rather than to the note that happened to use it."""
    submitted = tmp_path / "pronunciation-aabbccddeeff00112233.mp3"
    headword = tmp_path / "pronunciation-1122334455667788990a.mp3"
    for path in (submitted, headword):
        path.write_bytes(b"audio")

    async def fetch(word, _language):
        return submitted if word == "gave up" else headword

    anki = MutableAnki([Added(7, "media.mp3")])
    pipeline = WordPipeline(
        ScriptedCascade([Completion([corrected_card("give up", word_relation="morphology")])]),
        target_lang="Russian",
        anki=anki,
        audio=fetch,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "gave up", False, intent="unit")
        await pipeline.join()

        assert await pipeline.controls.delete(entry.entry_id) == "give up"

        assert anki.removed == [(7, "media.mp3")]
        assert submitted.exists()
        assert headword.exists()
        assert pipeline.history.entries[entry.entry_id].answer.card_status == DELETED_STATUS
        # The word is still on the screen, so it is still readable and still audible.
        assert pipeline.history.entries[entry.entry_id].answer.audio_file == submitted.name
        # The control kept nothing to delete a second time, and says so rather than
        # answering a confirmed deletion with silence.
        with pytest.raises(BackendError, match="nothing to delete"):
            await pipeline.controls.delete(entry.entry_id)
        assert anki.removed == [(7, "media.mp3")]
    finally:
        await pipeline.close()


async def test_a_switch_keeps_the_recording_a_second_entry_is_still_playing(
    languages,
    tmp_path,
):
    """A switch moves its own entry onto the corrected spelling's recording and leaves
    every other entry where it was: the same word submitted twice is one file, and the
    entry that was not switched goes on playing it."""
    misspelled = tmp_path / "pronunciation-aabbccddeeff00112233.mp3"
    corrected = tmp_path / "pronunciation-bbccddeeff0011223344.mp3"
    for path in (misspelled, corrected):
        path.write_bytes(b"audio")

    async def fetch(word, _language):
        return corrected if word == "Strasse" else misspelled

    anki = MutableAnki([Added(7, "one.mp3"), Added(8, "two.mp3"), Added(9, "three.mp3")])
    cascade = ScriptedCascade(
        [
            Completion([card_with("Strase", word_relation="typo", suggestion="Strasse")]),
            Completion([card_with("Strase", word_relation="typo", suggestion="Strasse")]),
            Completion([valid_card("Strasse")]),
        ],
    )
    pipeline = WordPipeline(
        cascade,
        target_lang="Russian",
        anki=anki,
        audio=fetch,
    )
    pipeline.start()
    try:
        first = await pipeline.enqueue(languages["de"], "Strase", False)
        second = await pipeline.enqueue(languages["de"], "Strase", False)
        await pipeline.join()

        await pipeline.controls.switch(first.entry_id)
        await pipeline.join()

        assert first.answer.audio_file == corrected.name
        assert misspelled.exists()
        assert pipeline.history.entries[second.entry_id].answer.audio_file == misspelled.name
    finally:
        await pipeline.close()


async def test_delete_card_leaves_the_recording_a_running_answer_was_handed(
    languages,
    tmp_path,
):
    """The recording is handed to a job before the model has said a word, and a deletion
    running while that answer streams must not take it: the resubmission would finish
    with a player over a file that is no longer there."""
    shared = tmp_path / "pronunciation-aabbccddeeff00112233.mp3"
    shared.write_bytes(b"audio")
    streaming = asyncio.Event()
    finish = asyncio.Event()

    async def fetch(_word, _language):
        return shared

    anki = MutableAnki([Added(7, "one.mp3"), Added(8, "two.mp3")])
    pipeline = WordPipeline(
        ScriptedCascade(
            [
                Completion([valid_card("word")]),
                Completion([valid_card("word")], started=streaming, gate=finish),
            ],
        ),
        target_lang="Russian",
        anki=anki,
        audio=fetch,
    )
    pipeline.start()
    try:
        first = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        second = await pipeline.enqueue(languages["en"], "word", False)
        await streaming.wait()

        assert await pipeline.controls.delete(first.entry_id) == "word"
        assert shared.exists()

        finish.set()
        await pipeline.join()
        assert pipeline.history.entries[second.entry_id].answer.audio_file == shared.name
    finally:
        finish.set()
        await pipeline.close()


async def test_delete_card_on_an_entry_that_carded_nothing_says_so(languages):
    anki = MutableAnki([])
    pipeline = WordPipeline(
        ScriptedCascade([Completion([valid_card("word")])]),
        target_lang="Russian",
        anki=anki,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", True)
        await pipeline.join()

        with pytest.raises(BackendError, match="nothing to delete"):
            await pipeline.controls.delete(entry.entry_id)
        assert anki.removed == []
        assert pipeline.history.entries[entry.entry_id].answer.card_status == LOOKUP_ONLY_STATUS
    finally:
        await pipeline.close()


async def test_delete_card_tells_the_open_page_the_cards_are_gone(languages):
    events = EventHub()
    anki = MutableAnki([Added(7, "media.mp3")])
    pipeline = WordPipeline(
        ScriptedCascade([Completion([valid_card("word")])]),
        target_lang="Russian",
        anki=anki,
        events=events,
    )
    pipeline.start()
    try:
        async with events.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "word", False)
            await pipeline.join()
            drain(subscriber)

            await pipeline.controls.delete(entry.entry_id)
            published = drain(subscriber)

        assert [event.name for event in published] == ["done"]
        assert published[0].data["entry_id"] == entry.entry_id
        assert published[0].data["card_status"] == DELETED_STATUS
        assert published[0].data["card_kinds"] == []
        assert published[0].data["audio_url"] is None
    finally:
        await pipeline.close()


async def test_delete_card_on_a_pending_entry_raises_the_expired_error(languages):
    release = asyncio.Event()
    pipeline = WordPipeline(
        ScriptedCascade([Completion([valid_card("word")], gate=release)]),
        target_lang="Russian",
        anki=MutableAnki([Added(7, "media.mp3")]),
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)

        with pytest.raises(RequestExpiredError, match="request expired"):
            await pipeline.controls.delete(entry.entry_id)

        release.set()
        await pipeline.join()
    finally:
        await pipeline.close()


@pytest.mark.parametrize(
    ("rebuilt", "status", "kept_id"),
    [(BROKEN_CARD, CARD_FAILED_STATUS, None), (corrected_card("word"), ADDED_STATUS, 8)],
)
async def test_a_card_deleted_while_its_rebuild_waits_is_gone_whatever_the_rebuild_stores(
    languages,
    rebuilt,
    status,
    kept_id,
):
    cascade = ScriptedCascade([Completion([valid_card("word")]), Completion([rebuilt])])
    anki = MutableAnki([Added(7, "old.mp3"), Added(8, "new.mp3")])
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        await pipeline.close()
        await pipeline.controls.rebuild(entry.entry_id)
        await pipeline.controls.delete(entry.entry_id)
        assert entry.answer.card_status == DELETED_STATUS

        pipeline.start()
        await pipeline.join()

        assert anki.removed == [(7, "old.mp3")]
        assert anki.replaced == []
        assert entry.answer.card_status == status
        assert entry.answer.card_kept is False
        if kept_id is None:
            with pytest.raises(BackendError, match="nothing to delete"):
                await pipeline.controls.delete(entry.entry_id)
        else:
            await pipeline.controls.delete(entry.entry_id)
            assert anki.removed[-1] == (kept_id, "new.mp3")
    finally:
        await pipeline.close()


async def test_a_rebuild_waiting_behind_another_language_keeps_its_entry_in_a_full_history(
    languages,
):
    finish = asyncio.Event()
    cascade = ScriptedCascade(
        [
            Completion([valid_card("word")]),
            Completion([valid_card("Wort")], gate=finish),
            Completion([corrected_card("word")]),
            Completion([valid_card("next")]),
        ],
    )
    anki = MutableAnki([Added(7, None), Added(8, None), Added(9, None), Added(10, None)])
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki, history_size=1)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        await pipeline.enqueue(languages["de"], "Wort", False)
        await pipeline.controls.rebuild(entry.entry_id)
        after = await pipeline.enqueue(languages["en"], "next", False)
        finish.set()
        await pipeline.join()

        assert [note_id for note_id, *_ in anki.replaced] == [7]
        assert entry.answer.text == "analysis for word"
        assert [item["lang"] for item in pipeline.recent()] == ["en", "de"]
        assert pipeline.recent()[0]["entry_id"] == after.entry_id
        with pytest.raises(RequestExpiredError, match="request expired"):
            await pipeline.controls.delete(entry.entry_id)
    finally:
        finish.set()
        await pipeline.close()


async def test_unknown_or_expired_entry_refuses_all_controls():
    pipeline = WordPipeline(ScriptedCascade([]), target_lang="Russian")
    for request in (
        pipeline.controls.rebuild,
        pipeline.controls.switch,
        pipeline.detail.request,
        pipeline.controls.delete,
    ):
        with pytest.raises(RequestExpiredError, match="request expired"):
            await request("unknown")


async def test_a_failed_card_offers_the_paid_answer_and_asking_for_it_makes_the_card(
    settings,
    languages,
):
    """The reader is left holding an analysis and no card. The paid answer is offered
    rather than bought for them, and taking the offer is what makes the card."""
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle([BROKEN_CARD])],
        client=FakeDirectClient([valid_card("word")]),
    )
    anki = RecordingAnki(Added(7, None))
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
        assert entry.answer.card_status == CARD_FAILED_STATUS
        assert entry.answer.paid_answer_available is True
        assert anki.calls == []

        await pipeline.controls.rebuild(entry.entry_id)
        await pipeline.join()
    finally:
        await pipeline.close()

    assert cascade.broker.direct_calls == ["gpt-fast"]
    assert [note.word for note, _deck, _audio in anki.calls] == ["word"]
    assert entry.answer.card_status == ADDED_STATUS


async def test_a_carded_entry_is_not_offered_the_paid_answer_a_failed_one_is(
    settings,
    languages,
):
    cascade = fake_cascade(settings, handles=[FakeHandle([valid_card("word")])])
    anki = RecordingAnki(Added(7, None))
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await pipeline.join()
    finally:
        await pipeline.close()

    assert entry.answer.card_status == ADDED_STATUS
    assert entry.answer.paid_answer_available is False


async def test_a_card_block_the_paid_model_breaks_too_ends_the_request(settings, languages):
    """The pool missed its budget, so the paid model answered in its place — and broke
    the payload in turn. There is no third step: the entry keeps the analysis and says
    the card failed."""
    handle = FakeHandle(error=POOL_MISSED)
    cascade = fake_cascade(
        settings,
        handles=[handle],
        client=FakeDirectClient([BROKEN_CARD]),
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
    assert cascade.broker.direct_calls == ["gpt-fast"]
    assert cascade.calls_today == 1
    assert entry.answer.card_status == CARD_FAILED_STATUS
    assert entry.answer.no_audio is True


async def test_an_oversized_paid_answer_cannot_card_its_bounded_prefix(settings, languages):
    bounded_prefix = valid_card("word")
    oversized = bounded_prefix + "x" * MAX_COMPLETE_ANSWER_CHARS
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle([BROKEN_CARD])],
        client=FakeDirectClient([oversized]),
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
    assert len(entry.answer.text) <= MAX_COMPLETE_ANSWER_CHARS
    assert entry.answer.shape is None
    assert entry.answer.card_status == CARD_FAILED_STATUS


async def test_a_running_text_entry_is_refused_as_text_not_as_a_missing_card(languages):
    pipeline = WordPipeline(
        ScriptedCascade([Completion([text_answer()])]),
        target_lang="ru",
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "The book is on the table.", False)
        await pipeline.join()

        with pytest.raises(BackendError, match="Running text makes no card"):
            await pipeline.controls.rebuild(entry.entry_id)
    finally:
        await pipeline.close()


async def test_a_rebuild_and_a_switch_of_a_reversed_entry_keep_the_other_equivalents(
    languages,
):
    """Each run rebuilds the chips from its own job, so without carrying them a rebuild
    or a switch would trade the other equivalents for the carded word's senses."""
    gasse = ("Gasse", "Die Gasse ist eng.", "Gasse")
    anki = MutableAnki([Added(1, None), Added(2, None), Added(3, None)])
    named_other = card_with("Straße", word_relation="typo", suggestion="Strasse")
    cascade = ScriptedCascade(
        [
            Completion([reverse_words(("Strase", "", ""), gasse, read_as="улица")]),
            Completion([named_other]),
            Completion([named_other]),
            Completion([corrected_card("Strasse")]),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["de"],
            "улица",
            False,
            intent="unit",
            reverse="forced",
        )
        await pipeline.join()
        assert (entry.answer.card_status, entry.answer.suggestion) == (ADDED_STATUS, "Strasse")
        assert entry.answer.segments == chips(gasse)

        await pipeline.controls.rebuild(entry.entry_id)
        await pipeline.join()
        assert (entry.answer.segment_kind, entry.answer.segments) == ("equivalents", chips(gasse))

        await pipeline.controls.switch(entry.entry_id)
        await pipeline.join()
        assert entry.word == "Strasse"
        assert (entry.answer.segment_kind, entry.answer.segments) == ("equivalents", chips(gasse))
        # What the reader typed still heads the entry after the switch.
        assert entry.typed_word == "улица"
        assert [prompt.count(REVERSE_MARK) for prompt in cascade.prompts] == [1, 0, 0, 0]
    finally:
        await pipeline.close()
