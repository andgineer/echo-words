"""What every open page is told about an entry, payload by payload.

The expected payloads are written out here rather than taken from the answer record, so
that a field added to the record or lost from an event shows up as a difference.
"""

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fakes import FakeDirectClient, FakeHandle, another_answer, fake_cascade

from echo_words.anki_store import Added
from echo_words.broker import BackendError
from echo_words.lexicon import Usage
from echo_words.pipeline import WordPipeline

pytestmark = pytest.mark.anyio

WORD = "bookshelfy"
CONTEXT = f"Use {WORD} now."
SEARCH = "https://example.invalid/search"
REFUSED = '{"used": false, "where": ""}'

BLANK = {
    "action": "pending",
    "status": "pending",
    "text": "",
    "error": None,
    "model": None,
    "shape": None,
    "shown_spelling": "",
    "suggestion": None,
    "showing_other_spelling": False,
    "typo_suspected": False,
    "analysed_as": None,
    "analysed_as_card": None,
    "segments": [],
    "segment_kind": None,
    "carded_sense": None,
    "card_status": None,
    "card_kinds": [],
    "card_error": None,
    "card_kept": False,
    "audio_url": None,
    "context_audio_url": None,
    "no_audio": False,
    "no_card_audio": False,
    "not_in_references": False,
    "usage_search_url": None,
    "detail_word": None,
    "detail_html": "",
    "detail_model": None,
    "paid_answer_available": False,
    "reverse_offered": False,
    "word_choices": [],
    "text_matches": [],
    "foreign_language": None,
}

ANSWERED = {
    "action": "added",
    "status": "done",
    "text": "the analysis",
    "error": None,
    "model": "pool-model",
    "shape": "unit",
    "shown_spelling": WORD,
    "suggestion": None,
    "showing_other_spelling": False,
    "typo_suspected": False,
    "analysed_as": None,
    "analysed_as_card": None,
    "segments": [{"label": WORD, "reason": "полочный", "context": CONTEXT, "surface": ""}],
    "segment_kind": "senses",
    "carded_sense": 0,
    "card_status": "added",
    "card_kinds": ["Recognition"],
    "card_error": None,
    "card_kept": False,
    "audio_url": f"/api/audio/{WORD}.mp3",
    "context_audio_url": "/api/audio/context.mp3",
    "no_audio": False,
    "no_card_audio": False,
    "not_in_references": True,
    "usage_search_url": SEARCH,
    "detail_word": WORD,
    "detail_html": "",
    "detail_model": None,
    "paid_answer_available": False,
    "reverse_offered": False,
    "word_choices": [],
    "text_matches": [],
    "foreign_language": None,
}


def answered(word=WORD, *, article="the analysis", context="", suggestion="", language=None):
    sentence = f"Use {word} now."
    payload = {
        "kind": "unit",
        "word": word,
        "word_relation": "same",
        "suggestion": suggestion,
        "meanings": [
            {
                "label": "",
                "translations": ["полочный"],
                "examples": [
                    {
                        "text": sentence,
                        "translation": "Перевод.",
                        "highlighted": f"Use <b>{word}</b> now.",
                        "gapped": "Use ___ now.",
                    },
                ],
            },
        ],
        "segments": [],
    }
    if context:
        payload |= {
            "context_sense": 0,
            "context_translation": "Перевод.",
            "context_surface": word,
        }
    if language:
        payload |= {"submission": word, "submission_language": language}
    return f"{article}===CARD==={json.dumps(payload, ensure_ascii=False)}"


class Anki:
    def __init__(self):
        self.note_id = 0
        self.removing = asyncio.Event()
        self.may_remove = asyncio.Event()
        self.may_remove.set()
        self.removed = []

    async def add_note(self, *_args):
        self.note_id += 1
        return Added(self.note_id, "card.mp3", ("Recognition",))

    replace_note = add_note

    async def remove_note(self, note_id, _media_filename=None):
        self.removing.set()
        await self.may_remove.wait()
        self.removed.append(note_id)


async def recording(text, _language):
    return Path("context.mp3" if " " in text else f"{text}.mp3")


async def only_undocumented(word, _language):
    return word != WORD


async def never_written(_word, _language):
    return Usage(hits=0, examples=[], search_url=SEARCH)


class Page:
    """The events in the order a page receives them."""

    def __init__(self, pipeline, anki, queue):
        self.pipeline = pipeline
        self.anki = anki
        self._queue = queue
        self.received = []

    def new(self):
        fresh = []
        while not self._queue.empty():
            event = self._queue.get_nowait()
            fresh.append((event.name, event.data))
        self.received += fresh
        return fresh

    async def settled(self):
        await self.pipeline.join()
        return self.new()

    def merged(self):
        self.new()
        state = {}
        for name, data in self.received:
            if name == "detail":
                state |= {"detail_html": data["text"], "detail_model": data["model"]}
            else:
                state |= data
        # The page's own note of what a retry sends, which no snapshot holds.
        state.pop("requested_shape", None)
        return state


@asynccontextmanager
async def open_page(settings, languages, **broker):
    anki = Anki()
    pipeline = WordPipeline(
        fake_cascade(settings, **broker),
        target_lang="Russian",
        languages=lambda: languages,
        anki=anki,
        audio=recording,
        dictionary=only_undocumented,
        usage=never_written,
        clock=lambda: 0.0,
        reverse_pool_models=["pool-model"],
    )
    pipeline.start()
    try:
        async with pipeline.events.subscribe() as queue:
            yield Page(pipeline, anki, queue)
    finally:
        await pipeline.close()


async def test_a_finished_answer_is_told_whole_and_a_reconnect_reads_the_same(settings, languages):
    handles = [FakeHandle([answered(context=CONTEXT)])]
    async with open_page(settings, languages, handles=handles) as page:
        entry = await page.pipeline.enqueue(languages["en"], WORD, False, context=CONTEXT)
        events = await page.settled()

        about = {
            "entry_id": entry.entry_id,
            "word": WORD,
            "lang": "en",
            "language": "English",
            "context": CONTEXT,
            "lookup_only": False,
            "typed_word": None,
            "read_as": None,
            "created_at": entry.created_at.isoformat(),
        }
        assert events == [
            ("accepted", {**about, **BLANK}),
            ("update", {"entry_id": entry.entry_id, "text": "the analysis"}),
            ("done", {"entry_id": entry.entry_id, **ANSWERED}),
        ]
        assert page.merged() == entry.public() == {**about, **ANSWERED}


async def test_a_refused_wording_is_told_with_nothing_of_what_was_written(settings, languages):
    broker = {"handles": [FakeHandle([answered()])], "attestation": REFUSED}
    async with open_page(settings, languages, **broker) as page:
        entry = await page.pipeline.enqueue(
            languages["en"],
            WORD,
            False,
            intent="unit",
            typed=True,
            offers_reverse=True,
        )
        events = await page.settled()

        assert events[-1] == (
            "done",
            {
                "entry_id": entry.entry_id,
                **BLANK,
                "action": "unattested",
                "status": "done",
                "model": "pool-model",
                "shown_spelling": WORD,
                "card_status": "unattested",
                "reverse_offered": True,
            },
        )
        assert page.merged() == entry.public()


async def test_an_answer_voided_while_it_streams_is_blanked(settings, languages):
    unreadable = "an answer whose card nobody can read===CARD==={}"
    handles = [FakeHandle([unreadable], others=[another_answer(answered())])]
    async with open_page(settings, languages, handles=handles) as page:
        entry = await page.pipeline.enqueue(languages["en"], WORD, False)
        events = await page.settled()

        assert [name for name, _data in events] == ["accepted", "update", "reset", "update", "done"]
        assert events[2] == ("reset", {"entry_id": entry.entry_id, **BLANK})
        assert page.merged() == entry.public()


async def test_a_rebuild_keeps_the_recordings_and_the_deeper_article_alone(settings, languages):
    broker = {
        "handles": [FakeHandle([answered(context=CONTEXT)])],
        "client": FakeDirectClient(
            replies=[
                FakeHandle(["the deeper article"]),
                FakeHandle([answered(article="the paid analysis", context=CONTEXT)]),
            ],
        ),
    }
    async with open_page(settings, languages, **broker) as page:
        entry = await page.pipeline.enqueue(languages["en"], WORD, False, context=CONTEXT)
        await page.settled()
        await page.pipeline.detail.request(entry.entry_id)
        told = await page.settled()

        writer = told[-1][1]["model"]
        assert writer
        piece = {"entry_id": entry.entry_id, "text": "the deeper article", "model": writer}
        assert told == [("detail", {**piece, "streaming": True}), ("detail", piece)]
        assert page.merged() == entry.public()

        kept = {
            "audio_url": f"/api/audio/{WORD}.mp3",
            "context_audio_url": "/api/audio/context.mp3",
            "detail_html": "the deeper article",
            "detail_model": writer,
        }
        await page.pipeline.controls.rebuild(entry.entry_id)
        accepted, reset, update, done = await page.settled()

        # Queued, it is still the old answer: the paid call may yet be refused.
        assert accepted[0] == "accepted"
        assert {key: accepted[1][key] for key in ANSWERED} == {**ANSWERED, **kept}
        assert reset == ("reset", {"entry_id": entry.entry_id, **BLANK, **kept})
        assert update == ("update", {"entry_id": entry.entry_id, "text": "the paid analysis"})
        assert done == (
            "done",
            {
                "entry_id": entry.entry_id,
                **ANSWERED,
                **kept,
                "text": "the paid analysis",
                "model": done[1]["model"],
            },
        )
        assert page.merged() == entry.public()


async def test_a_rebuild_that_wrote_nothing_leaves_nothing_of_the_old_answer(settings, languages):
    broker = {
        "handles": [FakeHandle([answered()])],
        "client": FakeDirectClient(replies=[FakeHandle([""])]),
    }
    async with open_page(settings, languages, **broker) as page:
        entry = await page.pipeline.enqueue(languages["en"], WORD, False)
        await page.settled()

        await page.pipeline.controls.rebuild(entry.entry_id)
        events = await page.settled()

        assert [name for name, _data in events] == ["accepted", "reset", "done"]
        assert (entry.answer.card_status, entry.answer.card_kept) == ("failed", True)
        assert entry.answer.detail_word is None
        assert page.merged() == entry.public()


async def test_a_switch_keeps_nothing_of_the_answer_before_it(settings, languages):
    broker = {
        "handles": [
            FakeHandle([answered(suggestion="bookish")]),
            FakeHandle([answered("bookish")]),
        ],
        "client": FakeDirectClient(["the deeper article"]),
    }
    async with open_page(settings, languages, **broker) as page:
        entry = await page.pipeline.enqueue(languages["en"], WORD, False)
        await page.settled()
        await page.pipeline.detail.request(entry.entry_id)
        await page.settled()
        assert entry.answer.not_in_references

        await page.pipeline.controls.switch(entry.entry_id)
        events = await page.settled()

        assert [name for name, _data in events] == ["reset", "accepted", "update", "done"]
        assert events[0] == ("reset", {"entry_id": entry.entry_id, **BLANK})
        assert events[1][1]["word"] == "bookish"
        assert events[-1] == (
            "done",
            {
                "entry_id": entry.entry_id,
                **ANSWERED,
                "shown_spelling": "bookish",
                "suggestion": WORD,
                "showing_other_spelling": True,
                "segments": [
                    {
                        "label": "bookish",
                        "reason": "полочный",
                        "context": "Use bookish now.",
                        "surface": "",
                    },
                ],
                "audio_url": "/api/audio/bookish.mp3",
                "context_audio_url": None,
                "not_in_references": False,
                "usage_search_url": None,
                "detail_word": "bookish",
            },
        )
        assert page.merged() == entry.public()


async def test_a_deleted_card_is_told_as_a_change_to_the_card_alone(settings, languages):
    handles = [FakeHandle([answered()])]
    async with open_page(settings, languages, handles=handles) as page:
        entry = await page.pipeline.enqueue(languages["en"], WORD, False)
        await page.settled()
        assert entry.answer.not_in_references

        await page.pipeline.controls.delete(entry.entry_id)

        assert page.new() == [
            (
                "done",
                {
                    "entry_id": entry.entry_id,
                    "card_status": "deleted",
                    "card_kinds": [],
                    "card_error": None,
                    "card_kept": False,
                    "no_card_audio": False,
                    "not_in_references": False,
                    "usage_search_url": None,
                    "audio_url": f"/api/audio/{WORD}.mp3",
                },
            ),
        ]
        assert page.merged() == entry.public()


async def test_input_moved_to_its_own_tab_starts_there_from_nothing(settings, languages):
    handles = [
        FakeHandle([answered("Haus", article="the English answer", language="de")]),
        FakeHandle([answered("Haus")]),
    ]
    async with open_page(settings, languages, handles=handles) as page:
        entry = await page.pipeline.enqueue(
            languages["en"],
            "Haus",
            False,
            intent="unit",
            typed=True,
        )
        events = await page.settled()

        assert [data for name, data in events if name == "moved"] == [
            {"entry_id": entry.entry_id, "lang": "de", "language": "Deutsch", **BLANK},
        ]
        assert page.merged() == entry.public()


async def test_a_reverse_lookup_names_the_word_it_found_over_a_blank_answer(settings, languages):
    found = {
        "verdict": "word",
        "read_as": "стол",
        "equivalents": [{"word": "table", "example": "Use table now.", "form": "table"}],
    }
    handles = [
        FakeHandle([json.dumps(found, ensure_ascii=False)]),
        FakeHandle([answered("table", context="Use table now.")]),
    ]
    async with open_page(settings, languages, handles=handles) as page:
        entry = await page.pipeline.enqueue(
            languages["en"],
            "сотл",
            False,
            intent="unit",
            reverse="forced",
        )
        events = await page.settled()

        assert [data for name, data in events if name == "reset"] == [
            {
                "entry_id": entry.entry_id,
                "word": "table",
                "typed_word": "сотл",
                "read_as": "стол",
                "context": "Use table now.",
                "requested_shape": "unit",
                **BLANK,
            },
        ]
        assert page.merged() == entry.public()


async def test_an_article_that_ends_after_a_switch_reaches_neither_page_nor_answer(
    settings,
    languages,
):
    written = asyncio.Event()
    release = asyncio.Event()

    async def hold():
        written.set()
        await release.wait()

    broker = {
        "handles": [
            FakeHandle([answered(suggestion="bookish")]),
            FakeHandle([answered("bookish")]),
        ],
        "client": FakeDirectClient(["the deeper article"], hold=hold),
    }
    async with open_page(settings, languages, **broker) as page:
        entry = await page.pipeline.enqueue(languages["en"], WORD, False)
        await page.settled()
        await page.pipeline.detail.request(entry.entry_id)
        await written.wait()
        page.new()

        await page.pipeline.controls.switch(entry.entry_id)
        release.set()
        events = await page.settled()

        assert [name for name, _data in events] == ["reset", "accepted", "update", "done"]
        assert entry.answer.detail_html == ""
        assert page.merged() == entry.public()


async def test_a_card_deleted_as_a_switch_begins_does_not_mark_the_new_answer(settings, languages):
    handles = [
        FakeHandle([answered(suggestion="bookish")]),
        FakeHandle([answered("bookish")]),
    ]
    async with open_page(settings, languages, handles=handles) as page:
        entry = await page.pipeline.enqueue(languages["en"], WORD, False)
        await page.settled()
        page.anki.may_remove.clear()
        deleting = asyncio.create_task(page.pipeline.controls.delete(entry.entry_id))
        await page.anki.removing.wait()

        await page.pipeline.controls.switch(entry.entry_id)
        page.anki.may_remove.set()
        assert await deleting == WORD
        events = await page.settled()

        assert [name for name, _data in events].count("done") == 1
        assert entry.answer.card_status == "added"
        assert page.merged() == entry.public()


@pytest.mark.parametrize("control", ["switch", "rebuild"])
@pytest.mark.parametrize("stores", [False, True])
async def test_a_removal_overtaken_by_a_finished_run_leaves_the_entry_true_to_anki(
    settings,
    languages,
    control,
    stores,
):
    """A sync holds the removal back while the reader has the entry answered again."""
    second = answered("bookish") if stores else "the analysis alone"
    broker = {
        "handles": [FakeHandle([answered(suggestion="bookish")]), FakeHandle([second])],
        "client": FakeDirectClient([second]),
    }
    async with open_page(settings, languages, **broker) as page:
        entry = await page.pipeline.enqueue(languages["en"], WORD, False)
        await page.settled()
        page.anki.may_remove.clear()
        deleting = asyncio.create_task(page.pipeline.controls.delete(entry.entry_id))
        await page.anki.removing.wait()
        await getattr(page.pipeline.controls, control)(entry.entry_id)
        await page.settled()
        assert entry.answer.card_status == ("added" if stores else "failed")
        assert entry.answer.card_kept is not stores

        page.anki.may_remove.set()
        await deleting

        told = [] if stores else [("done", {"entry_id": entry.entry_id, "card_kept": False})]
        assert page.new() == told
        assert entry.answer.card_kept is False
        assert page.merged() == entry.public()
        if stores:
            await page.pipeline.controls.delete(entry.entry_id)
            assert page.anki.removed == [1, 2]
        else:
            with pytest.raises(BackendError, match="nothing to delete"):
                await page.pipeline.controls.delete(entry.entry_id)


async def test_a_removal_ending_as_the_run_over_it_finishes_leaves_the_telling_to_the_run(
    settings,
    languages,
):
    """The run has already found the old card kept and is only checking the paid model."""
    broker = {
        "handles": [
            FakeHandle([answered(suggestion="bookish")]),
            FakeHandle(["the analysis alone"]),
        ],
    }
    async with open_page(settings, languages, **broker) as page:
        entry = await page.pipeline.enqueue(languages["en"], WORD, False)
        await page.settled()
        page.anki.may_remove.clear()
        deleting = asyncio.create_task(page.pipeline.controls.delete(entry.entry_id))
        await page.anki.removing.wait()
        checking, may_answer = asyncio.Event(), asyncio.Event()
        snapshot = page.pipeline.cascade.broker.snapshot

        async def held_snapshot():
            checking.set()
            await may_answer.wait()
            return await snapshot()

        page.pipeline.cascade.broker.snapshot = held_snapshot
        await page.pipeline.controls.switch(entry.entry_id)
        await checking.wait()
        page.new()
        page.anki.may_remove.set()
        await deleting
        assert page.new() == []

        may_answer.set()
        events = await page.settled()

        assert [name for name, _data in events].count("done") == 1
        assert entry.answer.card_status == "failed"
        assert entry.answer.card_kept is False
        assert page.merged() == entry.public()


async def test_a_failure_is_told_by_its_code_and_a_refused_control_by_its_reason(
    settings,
    languages,
):
    broker = {
        "handles": [FakeHandle([answered()]), FakeHandle([], error=BackendError("down"))],
        "client": FakeDirectClient(error=BackendError("the paid model is down"), deltas=[]),
    }
    async with open_page(settings, languages, **broker) as page:
        entry = await page.pipeline.enqueue(languages["en"], WORD, False)
        await page.settled()
        await page.pipeline.detail.request(entry.entry_id)
        ((name, data),) = await page.settled()
        assert (name, set(data)) == ("detail", {"entry_id", "error"})

        before = entry.public()
        await page.pipeline.controls.rebuild(entry.entry_id)
        _accepted, (name, data) = await page.settled()
        assert (name, set(data)) == ("control_error", {"entry_id", "message"})
        assert entry.public() == before

        failing = await page.pipeline.enqueue(languages["en"], "other", False)
        events = await page.settled()
        assert events[-1] == (
            "error",
            {"entry_id": failing.entry_id, "code": "analysis_failed"},
        )
