"""The recordings of one answer: what is voiced, for which role, and how long it is waited for."""

import asyncio

import pytest
from fakes import (
    AUFSTEHEN,
    SENTENCE,
    Completion,
    MutableAnki,
    RecordingAnki,
    ScriptedCascade,
    corrected_card,
    drain,
    text_answer,
    typo_card,
    valid_card,
)

from echo_words import recordings as recordings_module
from echo_words.anki_store import Added
from echo_words.events import EventHub
from echo_words.jobs import ADDED_STATUS, CARD_FAILED_STATUS, TEXT_STATUS
from echo_words.pipeline import WordPipeline

pytestmark = pytest.mark.anyio


async def test_audio_is_speculative_used_once_and_attached_to_the_note(languages, tmp_path):
    release_completion = asyncio.Event()
    completion_started = asyncio.Event()
    audio_started = asyncio.Event()
    audio_calls = []
    audio_path = tmp_path / "pronunciation-aabbccddeeff00112233.mp3"
    audio_path.write_bytes(b"audio")

    async def fetch_audio(word, language):
        audio_calls.append((word, language.code))
        audio_started.set()
        return audio_path

    anki = RecordingAnki(Added(10, "media.mp3"))
    hub = EventHub()
    pipeline = WordPipeline(
        ScriptedCascade(
            [
                Completion(
                    [valid_card("word")],
                    gate=release_completion,
                    started=completion_started,
                ),
            ],
        ),
        target_lang="ru",
        events=hub,
        anki=anki,
        audio=fetch_audio,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "word", False)
        await completion_started.wait()
        await audio_started.wait()
        release_completion.set()
        await pipeline.join()

        assert audio_calls == [("word", "en")]
        assert anki.calls[0][2] == audio_path
        assert entry.answer.audio_url == f"/api/audio/{audio_path.name}"
        assert entry.answer.card_status == ADDED_STATUS
    finally:
        await pipeline.close()


async def test_card_audio_uses_the_returned_headword_without_replacing_pwa_audio(
    languages,
    tmp_path,
):
    submitted_audio = tmp_path / "submitted.mp3"
    context_audio = tmp_path / "context.mp3"
    card_audio = tmp_path / "card.mp3"
    for path in (submitted_audio, context_audio, card_audio):
        path.write_bytes(b"audio")
    paths = {
        "gave up": submitted_audio,
        "She gave up yesterday.": context_audio,
        "give up": card_audio,
    }
    audio_calls = []

    async def fetch_audio(text, _language):
        audio_calls.append(text)
        return paths[text]

    anki = RecordingAnki(Added(10, "media.mp3"))
    pipeline = WordPipeline(
        ScriptedCascade(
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
            ],
        ),
        target_lang="ru",
        anki=anki,
        audio=fetch_audio,
    )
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
    finally:
        await pipeline.close()

    assert sorted(audio_calls) == sorted(paths)
    assert entry.word == "gave up"
    assert entry.answer.audio_url == f"/api/audio/{submitted_audio.name}"
    assert entry.answer.context_audio_url == f"/api/audio/{context_audio.name}"
    note, _deck, stored_audio = anki.calls[0]
    assert note.word == "give up"
    assert stored_audio == card_audio
    assert entry.answer.no_audio is False
    assert entry.answer.no_card_audio is False


async def test_three_hanging_audio_roles_use_one_shared_wait_budget(
    languages,
    monkeypatch,
    caplog,
):
    context = "She gave up yesterday."
    started = []
    cancelled = []
    blocked = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()
    finished_count = 0
    waits = []

    async def fetch_audio(text, _language):
        nonlocal finished_count
        started.append(text)
        try:
            await blocked.wait()
        except asyncio.CancelledError:
            cancelled.append(text)
            await release.wait()
            raise RuntimeError(f"late audio failure: {text}") from None
        finally:
            finished_count += 1
            if finished_count == 3:
                finished.set()

    async def record_wait(tasks, *, timeout):
        pending = set(tasks)
        while len(started) < len(pending):
            await asyncio.sleep(0)
        waits.append((sorted(task.get_name() for task in pending), timeout))
        return set(), pending

    monkeypatch.setattr(recordings_module.asyncio, "wait", record_wait)
    anki = RecordingAnki(Added(10, None))
    pipeline = WordPipeline(
        ScriptedCascade(
            [
                Completion(
                    [
                        valid_card(
                            "give up",
                            context=context,
                            word_relation="morphology",
                        ),
                    ],
                ),
            ],
        ),
        target_lang="ru",
        anki=anki,
        audio=fetch_audio,
        audio_timeout=4.25,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "gave up",
            False,
            intent="unit",
            context=context,
        )
        await pipeline.join()
        release.set()
        await finished.wait()
        await asyncio.sleep(0)
    finally:
        release.set()
        await pipeline.close()

    assert sorted(started) == sorted(["gave up", context, "give up"])
    assert sorted(cancelled) == sorted(started)
    assert len(waits) == 1
    names, timeout = waits[0]
    assert len(names) == 3
    assert any(name.startswith("echo-words-audio-") for name in names)
    assert any(name.startswith("echo-words-context-audio-") for name in names)
    assert any(name.startswith("echo-words-card-audio-") for name in names)
    assert timeout == 4.25
    assert entry.answer.status == "done"
    assert entry.answer.no_audio is True
    assert entry.answer.no_card_audio is True
    assert anki.calls[0][2] is None
    consumed = [
        record
        for record in caplog.records
        if record.getMessage() == "abandoned pronunciation task failed"
    ]
    assert len(consumed) == 3
    assert all(
        record.exc_info is not None and str(record.exc_info[1]).startswith("late audio failure:")
        for record in consumed
    )


async def test_an_nfc_equivalent_headword_reuses_submitted_audio(languages, tmp_path):
    decomposed = "cafe\N{COMBINING ACUTE ACCENT}"
    composed = "caf\N{LATIN SMALL LETTER E WITH ACUTE}"
    submitted_audio = tmp_path / "submitted.mp3"
    submitted_audio.write_bytes(b"audio")
    audio_calls = []

    async def fetch_audio(text, _language):
        audio_calls.append(text)
        return submitted_audio

    anki = RecordingAnki(Added(10, "media.mp3"))
    pipeline = WordPipeline(
        ScriptedCascade([Completion([valid_card(composed)])]),
        target_lang="ru",
        anki=anki,
        audio=fetch_audio,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], decomposed, False, intent="unit")
        await pipeline.join()
    finally:
        await pipeline.close()

    assert audio_calls == [decomposed]
    assert entry.answer.audio_url == f"/api/audio/{submitted_audio.name}"
    note, _deck, stored_audio = anki.calls[0]
    assert note.word == composed
    assert stored_audio == submitted_audio


async def test_a_case_changed_headword_fetches_distinct_card_audio(languages, tmp_path):
    submitted_audio = tmp_path / "submitted.mp3"
    card_audio = tmp_path / "card.mp3"
    for path in (submitted_audio, card_audio):
        path.write_bytes(b"audio")
    paths = {"Word": submitted_audio, "word": card_audio}
    audio_calls = []

    async def fetch_audio(text, _language):
        audio_calls.append(text)
        return paths[text]

    anki = RecordingAnki(Added(10, "media.mp3"))
    pipeline = WordPipeline(
        ScriptedCascade(
            [Completion([valid_card("word", word_relation="morphology")])],
        ),
        target_lang="ru",
        anki=anki,
        audio=fetch_audio,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "Word", False, intent="unit")
        await pipeline.join()
    finally:
        await pipeline.close()

    assert sorted(audio_calls) == ["Word", "word"]
    assert entry.answer.audio_url == f"/api/audio/{submitted_audio.name}"
    assert anki.calls[0][2] == card_audio


async def test_returned_headword_audio_failure_is_distinct_from_submitted_audio_success(
    languages,
    tmp_path,
):
    submitted_audio = tmp_path / "submitted.mp3"
    submitted_audio.write_bytes(b"audio")

    async def fetch_audio(text, _language):
        return submitted_audio if text == "gave up" else None

    anki = RecordingAnki(Added(10, None))
    pipeline = WordPipeline(
        ScriptedCascade(
            [Completion([valid_card("give up", word_relation="morphology")])],
        ),
        target_lang="ru",
        anki=anki,
        audio=fetch_audio,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "gave up",
            False,
            intent="unit",
        )
        await pipeline.join()
    finally:
        await pipeline.close()

    assert entry.answer.audio_url == f"/api/audio/{submitted_audio.name}"
    assert entry.answer.no_audio is False
    assert entry.answer.no_card_audio is True
    assert anki.calls[0][2] is None


async def test_delayed_headword_audio_cannot_hold_card_storage_or_done(languages, tmp_path):
    submitted_audio = tmp_path / "submitted.mp3"
    submitted_audio.write_bytes(b"audio")
    card_cancelled = asyncio.Event()

    async def fetch_audio(text, _language):
        if text == "gave up":
            return submitted_audio
        try:
            await asyncio.Event().wait()
        finally:
            card_cancelled.set()

    anki = RecordingAnki(Added(10, None))
    pipeline = WordPipeline(
        ScriptedCascade(
            [Completion([valid_card("give up", word_relation="morphology")])],
        ),
        target_lang="ru",
        anki=anki,
        audio=fetch_audio,
        audio_timeout=0.01,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "gave up",
            False,
            intent="unit",
        )
        await asyncio.wait_for(pipeline.join(), timeout=0.2)
    finally:
        await pipeline.close()

    assert card_cancelled.is_set()
    assert entry.answer.status == "done"
    assert entry.answer.card_status == ADDED_STATUS
    assert entry.answer.no_audio is False
    assert entry.answer.no_card_audio is True
    assert anki.calls[0][2] is None


async def test_failing_headword_tts_still_stores_and_finishes(languages, tmp_path):
    submitted_audio = tmp_path / "submitted.mp3"
    submitted_audio.write_bytes(b"audio")

    async def fetch_audio(text, _language):
        if text == "gave up":
            return submitted_audio
        raise RuntimeError("tts failed")

    anki = RecordingAnki(Added(10, None))
    pipeline = WordPipeline(
        ScriptedCascade(
            [Completion([valid_card("give up", word_relation="morphology")])],
        ),
        target_lang="ru",
        anki=anki,
        audio=fetch_audio,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["en"],
            "gave up",
            False,
            intent="unit",
        )
        await asyncio.wait_for(pipeline.join(), timeout=0.2)
    finally:
        await pipeline.close()

    assert entry.answer.status == "done"
    assert entry.answer.card_status == ADDED_STATUS
    assert entry.answer.no_card_audio is True
    assert anki.calls[0][2] is None


async def test_audio_deadline_cancels_a_wedged_task_and_does_not_stall_done(languages):
    cancelled = asyncio.Event()
    release = asyncio.Event()
    exited = asyncio.Event()

    async def wedged_audio(_word, _language):
        try:
            while not release.is_set():
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    cancelled.set()
        finally:
            exited.set()

    hub = EventHub()
    pipeline = WordPipeline(
        ScriptedCascade([Completion([valid_card("word")])]),
        target_lang="ru",
        events=hub,
        audio=wedged_audio,
        audio_timeout=0.01,
    )
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "word", False)
            await asyncio.wait_for(pipeline.join(), timeout=0.2)
            events = drain(subscriber)

        assert cancelled.is_set()
        assert entry.answer.status == "done"
        assert entry.answer.audio_url is None
        assert entry.answer.card_status == CARD_FAILED_STATUS
        assert entry.answer.no_audio is True
        assert events[-1].data["audio_url"] is None
    finally:
        release.set()
        await asyncio.wait_for(exited.wait(), timeout=0.2)
        await pipeline.close()


async def test_a_rebuild_keeps_the_audio_of_the_unit_and_of_its_text(languages, tmp_path):
    audio_calls = []
    unit_audio = tmp_path / "pronunciation-aabbccddeeff00112233.mp3"
    text_audio = tmp_path / "pronunciation-1122334455667788990a.mp3"
    for path in (unit_audio, text_audio):
        path.write_bytes(b"audio")

    async def fetch(word, _language):
        audio_calls.append(word)
        return unit_audio if word == "aufstehen" else text_audio

    cascade = ScriptedCascade(
        [
            Completion([valid_card("aufstehen", context=SENTENCE)]),
            Completion([corrected_card("aufstehen", context=SENTENCE)]),
        ],
    )
    pipeline = WordPipeline(
        cascade,
        target_lang="ru",
        anki=MutableAnki([Added(1, "old.mp3"), Added(2, "new.mp3")]),
        audio=fetch,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "aufstehen", False, context=SENTENCE)
        await pipeline.join()
        await pipeline.controls.rebuild(entry.entry_id)
        await pipeline.join()

        assert sorted(audio_calls) == sorted(["aufstehen", SENTENCE])
        assert entry.answer.audio_url == f"/api/audio/{unit_audio.name}"
        assert entry.answer.context_audio_url == f"/api/audio/{text_audio.name}"
    finally:
        await pipeline.close()


async def test_rebuild_fetches_new_card_audio_when_headword_case_changes(languages, tmp_path):
    original_audio = tmp_path / "original.mp3"
    rebuilt_audio = tmp_path / "rebuilt.mp3"
    for path in (original_audio, rebuilt_audio):
        path.write_bytes(b"audio")
    audio_calls = []

    async def fetch(word, _language):
        audio_calls.append(word)
        return original_audio if word == "Word" else rebuilt_audio

    anki = MutableAnki([Added(1, "old.mp3"), Added(2, "new.mp3")])
    cascade = ScriptedCascade(
        [
            Completion([valid_card("Word")]),
            Completion([corrected_card("word", word_relation="morphology")]),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki, audio=fetch)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "Word", False, intent="unit")
        await pipeline.join()
        await pipeline.controls.rebuild(entry.entry_id)
        await pipeline.join()
    finally:
        await pipeline.close()

    assert audio_calls == ["Word", "word"]
    assert [call[2] for call in anki.calls] == [original_audio, rebuilt_audio]
    assert anki.replaced[0][1].word == "word"


async def test_a_corrected_misspelling_is_spoken_as_the_headword(languages, tmp_path):
    """The note is about the correction, so the player says the correction. Speaking the
    submitted slip instead teaches a pronunciation of a word nobody writes: `uber` read
    by a German voice is not `über`."""
    submitted = tmp_path / "pronunciation-00112233445566778899.mp3"
    headword = tmp_path / "pronunciation-99887766554433221100.mp3"
    for path in (submitted, headword):
        path.write_bytes(b"audio")

    async def fetch(word, _language):
        return headword if word == "über" else submitted

    anki = MutableAnki([Added(7, "media.mp3")])
    pipeline = WordPipeline(
        ScriptedCascade([Completion([typo_card("über")])]),
        target_lang="Russian",
        anki=anki,
        audio=fetch,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "uber", False, intent="unit")
        await pipeline.join()

        assert entry.answer.analysed_as == "über"
        assert entry.answer.audio_file == headword.name
        assert pipeline.history.entries[entry.entry_id].answer.audio_file == headword.name
    finally:
        await pipeline.close()


async def test_running_text_is_voiced_whole_and_still_makes_no_card(languages, tmp_path):
    audio_calls = []
    spoken = tmp_path / "pronunciation-1122334455667788990a.mp3"
    spoken.write_bytes(b"audio")

    async def fetch_audio(word, language):
        audio_calls.append((word, language.code))
        return spoken

    anki = RecordingAnki(Added(1, None))
    pipeline = WordPipeline(
        ScriptedCascade([Completion([text_answer(AUFSTEHEN)])]),
        target_lang="ru",
        anki=anki,
        audio=fetch_audio,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], SENTENCE, False)
        await pipeline.join()

        assert audio_calls == [(SENTENCE, "de")]
        assert anki.calls == []
        assert entry.answer.card_status == TEXT_STATUS
        assert entry.answer.no_audio is False
        assert entry.answer.audio_url == f"/api/audio/{spoken.name}"
        assert entry.answer.context_audio_url is None
        assert entry.lookup_only is False
        assert entry.answer.suggestion is None
    finally:
        await pipeline.close()


async def test_a_text_that_cannot_be_voiced_says_so(languages):
    pipeline = WordPipeline(
        ScriptedCascade([Completion([text_answer(AUFSTEHEN)])]),
        target_lang="ru",
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], SENTENCE, False)
        await pipeline.join()

        assert entry.answer.card_status == TEXT_STATUS
        assert entry.answer.no_audio is True
        assert entry.answer.audio_url is None
    finally:
        await pipeline.close()


async def test_a_unit_taken_from_a_text_is_voiced_beside_the_whole_text(languages, tmp_path):
    audio_calls = []
    unit_audio = tmp_path / "pronunciation-aabbccddeeff00112233.mp3"
    text_audio = tmp_path / "pronunciation-1122334455667788990a.mp3"
    for path in (unit_audio, text_audio):
        path.write_bytes(b"audio")

    async def fetch_audio(word, language):
        audio_calls.append((word, language.code))
        return unit_audio if word == "aufstehen" else text_audio

    anki = RecordingAnki(Added(7, "media.mp3"))
    hub = EventHub()
    pipeline = WordPipeline(
        ScriptedCascade([Completion([valid_card("aufstehen", context=SENTENCE)])]),
        target_lang="ru",
        events=hub,
        anki=anki,
        audio=fetch_audio,
    )
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(
                languages["de"],
                "aufstehen",
                False,
                context=SENTENCE,
            )
            await pipeline.join()
            events = drain(subscriber)

        assert sorted(audio_calls) == sorted([("aufstehen", "de"), (SENTENCE, "de")])
        # Only the unit is carded, so only the unit's audio may reach the note.
        assert anki.calls[0][2] == unit_audio
        assert entry.answer.audio_url == f"/api/audio/{unit_audio.name}"
        assert entry.answer.context_audio_url == f"/api/audio/{text_audio.name}"
        assert entry.answer.card_status == ADDED_STATUS
        assert events[-1].data["context_audio_url"] == entry.answer.context_audio_url
        assert entry.public()["context_audio_url"] == entry.answer.context_audio_url
    finally:
        await pipeline.close()


async def test_a_context_that_is_the_word_itself_is_not_voiced_twice(languages, tmp_path):
    audio_calls = []
    audio = tmp_path / "pronunciation-aabbccddeeff00112233.mp3"
    audio.write_bytes(b"audio")

    async def fetch_audio(word, language):
        audio_calls.append((word, language.code))
        return audio

    pipeline = WordPipeline(
        ScriptedCascade([Completion([valid_card("aufstehen", context="aufstehen")])]),
        target_lang="ru",
        anki=RecordingAnki(Added(7, "media.mp3")),
        audio=fetch_audio,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(
            languages["de"],
            "aufstehen",
            False,
            context="aufstehen",
        )
        await pipeline.join()

        assert audio_calls == [("aufstehen", "de")]
        assert entry.answer.context_audio_url is None
    finally:
        await pipeline.close()


async def test_a_rebuild_keeps_the_card_audio_of_a_headword_it_did_not_change(
    languages,
    tmp_path,
):
    submitted_audio = tmp_path / "submitted.mp3"
    headword_audio = tmp_path / "headword.mp3"
    for path in (submitted_audio, headword_audio):
        path.write_bytes(b"audio")

    async def fetch(word, _language):
        return submitted_audio if word == "gave up" else headword_audio

    anki = MutableAnki([Added(1, "old.mp3"), Added(2, "new.mp3")])
    cascade = ScriptedCascade(
        [
            Completion([corrected_card("give up", word_relation="morphology")]),
            Completion([corrected_card("give up", word_relation="morphology")]),
        ],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki, audio=fetch)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "gave up", False, intent="unit")
        await pipeline.join()
        await pipeline.controls.rebuild(entry.entry_id)
        await pipeline.join()
    finally:
        await pipeline.close()

    assert [call[2] for call in anki.calls] == [headword_audio, headword_audio]
