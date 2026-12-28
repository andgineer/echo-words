"""The standalone judgement: what it is asked, and what is read back from it."""

import asyncio

import pytest
from fakes import (
    REFUSED,
    VOUCHED_ANSWER,
    Completion,
    FakeDirectClient,
    FakeHandle,
    MutableAnki,
    RecordingAnki,
    ScriptedCascade,
    corrected_card,
    drain,
    fake_cascade,
    typo_card,
    valid_card,
)

from echo_words import attestation as attestation_module
from echo_words.anki_store import Added
from echo_words.answer_parser import parse_attestation
from echo_words.broker import BackendError
from echo_words.events import EventHub
from echo_words.jobs import ADDED_STATUS, MISSPELLED_STATUS, UNATTESTED_STATUS
from echo_words.pipeline import WordPipeline
from echo_words.prompt import build_attestation_prompt, build_prompt

pytestmark = pytest.mark.anyio


def test_the_standalone_judgement_reads_a_bare_object():
    """The attestation call answers with JSON and nothing else: it has no article to
    separate itself from, which is the whole reason it is asked apart."""
    assert parse_attestation('{"used": false, "where": ""}').used is False
    assert parse_attestation('sure: {"used": true, "where": "everyday"}').used is True
    assert parse_attestation("nothing that parses") is None
    assert parse_attestation('{"used": "yes"}') is None
    assert parse_attestation("") is None


def test_an_unreadable_judgement_is_an_absent_one():
    """Nothing here may be read as a refusal: closing on an unreadable answer would
    withhold real words, which is the worse error."""
    for body in ('{"used": 1}', '{"used": null}', "{}", '{"where": "everyday"}', '["used"]'):
        assert parse_attestation(body) is None


def test_the_standalone_question_asks_for_nothing_but_the_judgement(languages):
    prompt = build_attestation_prompt(languages["de"], "Fahrradsuppe")

    assert "Fahrradsuppe" in prompt
    assert languages["de"].name in prompt
    assert "Do not write an article" in prompt
    # Rarity is not the question, and saying so is what keeps real rare words carded.
    assert "Rarity is no objection" in prompt
    assert "genuine inflected forms, including short imperatives" in prompt
    assert "sentence-initial capital" in prompt
    assert "lemma or a plausible formation alone is insufficient" in prompt
    assert "coinage nobody actually says" in prompt


def test_no_article_prompt_asks_for_a_judgement_of_its_own(languages):
    """The judgement is one call with one job. Asking for it again at the head of an
    article makes every answer open with a JSON line, and the article's own verdict
    withheld one coinage in thirty-eight that this call did not."""
    for kwargs in ({"unit_intent": True}, {}):
        prompt = build_prompt(languages["de"], "Fahrradsuppe", "Russian", **kwargs)

        assert '"used"' not in prompt
        assert "===USED===" not in prompt
        assert "judge the submitted wording" not in prompt


async def test_a_refused_judgement_stores_nothing_and_shows_nothing(languages):
    """A string the judgement will not vouch for gets no card and no article, however
    complete the article call's own answer was: an article about it is exactly the
    fabrication a learner would drill for months."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade(
        [Completion([valid_card("blorptium")])],
        attestations=[REFUSED],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "blorptium", False, intent="unit")
        await pipeline.join()

        assert (entry.answer.card_status, entry.answer.action) == (UNATTESTED_STATUS, "unattested")
        assert entry.answer.text == ""
        assert entry.answer.segments == []
        assert anki.calls == []
    finally:
        await pipeline.close()


async def test_a_refusal_is_never_handed_to_the_paid_model(settings, languages):
    """Sending a refusal up would overturn the very judgement it is made of: the paid
    models were measured to withhold fewer coinages than the pool, so the one asked to
    review the refusal is the one more likely to write the article anyway."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle([valid_card("blorptium")])],
        client=FakeDirectClient([valid_card("blorptium")]),
        attestations=[REFUSED],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "blorptium", False, intent="unit")
        await pipeline.join()

        assert cascade.broker.direct_calls == []
        assert cascade.calls_today == 0
        assert entry.answer.card_status == UNATTESTED_STATUS
        assert anki.calls == []
    finally:
        await pipeline.close()


async def test_a_correction_the_judgement_refuses_too_cards_nothing(languages):
    """The judgement refused the submission and the answer replaced it with a second
    invention. Overruling the refusal on the word `typo` alone cards a coinage under a
    headword nothing ever vouched for, and tells the reader they misspelled it."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade(
        [Completion([typo_card("сумралица")])],
        attestations=[REFUSED, REFUSED],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["sr"], "змркалица", False, intent="unit")
        await pipeline.join()

        assert (entry.answer.card_status, entry.answer.action) == (UNATTESTED_STATUS, "unattested")
        assert entry.answer.text == ""
        assert anki.calls == []
        # Asked about the correction, not about the wording it replaced.
        assert "сумралица" in cascade.attested[-1]
    finally:
        await pipeline.close()


async def test_a_correction_the_judgement_vouches_for_still_cards(languages):
    """A misspelling is unused wording — that is what being one means — so the refusal
    of the submission must not withhold the correction the answer is actually about."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade(
        [Completion([typo_card("receive")])],
        attestations=[REFUSED, '{"used": true, "where": "everyday"}'],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "recieve", False, intent="unit")
        await pipeline.join()

        assert entry.answer.card_status == ADDED_STATUS
        assert [note.word for note, _deck, _audio in anki.calls] == ["receive"]
        assert len(cascade.attested) == 2
    finally:
        await pipeline.close()


async def test_a_vouched_submission_is_never_asked_about_twice(languages):
    """The second question exists only where the first one refused. Asking it beside
    every corrected spelling would spend a pool call on wording nothing objected to."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade([Completion([typo_card("receive")])])
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        await pipeline.enqueue(languages["en"], "recieve", False, intent="unit")
        await pipeline.join()

        assert len(cascade.attested) == 1
    finally:
        await pipeline.close()


async def test_a_correction_that_repeats_the_submission_is_not_asked_about_again(languages):
    """The answer declared a misspelling and still headed itself with the submission,
    so it named no second wording. Asking the same question again would let a re-roll
    of it overturn the refusal the first call already gave."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade(
        [Completion([corrected_card("recieve", "receive")])],
        attestations=[REFUSED],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "recieve", False, intent="unit")
        await pipeline.join()

        assert len(cascade.attested) == 1
        assert (entry.answer.card_status, entry.answer.action) == (MISSPELLED_STATUS, "misspelled")
        assert entry.answer.suggestion == "receive"
    finally:
        await pipeline.close()


async def test_a_parallel_refusal_stops_an_article_the_other_call_wrote(languages):
    """The judgement is asked on its own because a model already writing a dictionary
    entry keeps producing one: measured on the free pool, the standalone question
    withholds four to six coinages of six against the leading verdict's two. So the
    article call may vouch for the wording and still be overruled."""
    hub = EventHub()
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade(
        [Completion([valid_card("Fahrradsuppe")])],
        attestations=['{"used": false, "where": ""}'],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki, events=hub)
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["de"], "Fahrradsuppe", False, intent="unit")
            await pipeline.join()
            published = drain(subscriber)

        assert entry.answer.card_status == UNATTESTED_STATUS
        assert entry.answer.text == ""
        assert anki.calls == []
        assert all("Fahrradsuppe</b>" not in str(event.data) for event in published)
        # The senses are the same invention one tap away, and a deeper analysis is the
        # withheld article again — bought from the paid model.
        assert entry.answer.segments == []
        assert entry.answer.shape is None
        with pytest.raises(BackendError, match="no finished analysis"):
            await pipeline.detail.request(entry.entry_id)
    finally:
        await pipeline.close()


async def test_a_correction_stands_over_a_refusal_of_the_misspelling(languages):
    """The standalone question refuses four of six registered misspellings — of course
    it does, being unused is what a misspelling is. Letting that refusal win would
    answer every typo with "no such word" instead of the correction."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade(
        [Completion([typo_card("receive")])],
        attestations=['{"used": false, "where": ""}'],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "recieve", False, intent="unit")
        await pipeline.join()

        assert entry.answer.card_status == ADDED_STATUS
        assert entry.answer.analysed_as == "receive"
        assert [note.word for note, _deck, _audio in anki.calls] == ["receive"]
    finally:
        await pipeline.close()


async def test_a_kept_misspelling_keeps_its_article_over_a_refusal(languages):
    """The answer declared a misspelling and named the correction, so it pointed at a
    real word: the judgement about the wrong spelling is beside the point. Refusing
    here would answer a plain typo with "no such word" and destroy the article."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade(
        [Completion([corrected_card("recieve", "receive")])],
        attestations=['{"used": false, "where": ""}'],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "recieve", False, intent="unit")
        await pipeline.join()

        assert entry.answer.card_status == MISSPELLED_STATUS
        assert entry.answer.text
        assert entry.answer.suggestion == "receive"
        assert anki.calls == []
    finally:
        await pipeline.close()


async def test_normalizing_a_coinage_does_not_disarm_the_refusal(languages):
    """A dictionary form of an unattested compound is that compound, and a plural of a
    coinage is a coinage. Only a declared correction names another word."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade(
        [
            Completion(
                [valid_card("Fahrradsuppe", word_relation="morphology")],
            ),
        ],
        attestations=['{"used": false, "where": ""}'],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Fahrradsuppen", False, intent="unit")
        await pipeline.join()

        assert entry.answer.card_status == UNATTESTED_STATUS
        assert anki.calls == []
    finally:
        await pipeline.close()


async def test_a_refusal_stands_when_the_answer_kept_the_wording_submitted(languages):
    """The other side of the same rule: an answer that analysed the very wording the
    judgement refused has nothing to overrule it with."""
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade(
        [Completion([valid_card("vieleicht")])],
        attestations=['{"used": false, "where": ""}'],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "vieleicht", False, intent="unit")
        await pipeline.join()

        assert entry.answer.card_status == UNATTESTED_STATUS
        assert anki.calls == []
    finally:
        await pipeline.close()


async def test_a_refusal_that_lands_after_the_first_paint_still_withholds(
    languages,
    monkeypatch,
):
    """The judgement decides the answer whenever it arrives. Reading it once, on the
    first delta, and calling a slow one absent would card the coinage the moment the
    article happened to be longer than the wait."""
    # The waits are cut to nothing so the judgement lands after both of them and while
    # the article is still streaming — the case where reading it once discards it.
    monkeypatch.setattr(attestation_module, "FIRST_PAINT_SECONDS", 0.01)
    monkeypatch.setattr(attestation_module, "ATTESTATION_GRACE_SECONDS", 0.01)
    hub = EventHub()
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    late, more = asyncio.Event(), asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.call_later(0.05, late.set)
    loop.call_later(0.10, more.set)
    cascade = ScriptedCascade(
        [
            Completion(
                [
                    "<b>Fahrradsuppe</b> — суп из велосипеда.",
                    valid_card("Fahrradsuppe"),
                ],
                gate=more,
                gate_after=1,
            ),
        ],
        attestations=[Completion(['{"used": false, "where": ""}'], gate=late)],
    )
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki, events=hub)
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["de"], "Fahrradsuppe", False, intent="unit")
            await pipeline.join()
            published = drain(subscriber)

        assert entry.answer.card_status == UNATTESTED_STATUS
        assert entry.answer.text == ""
        assert anki.calls == []
        assert all("велосипеда" not in str(event.data) for event in published)
    finally:
        await pipeline.close()


async def test_a_vouched_wording_is_shown_and_carded_as_usual(languages):
    cascade = ScriptedCascade([Completion([valid_card("Katze")])])
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Katze", False, intent="unit")
        await pipeline.join()

        assert entry.answer.card_status == ADDED_STATUS
        assert entry.answer.text
        assert len(cascade.attested) == 1
    finally:
        await pipeline.close()


async def test_an_attestation_that_never_answers_is_not_an_objection(languages):
    """Closing on the pool's silence would withhold real words, which is the worse
    error — the same rule the article's own missing verdict follows."""
    cascade = ScriptedCascade(
        [Completion([valid_card("Katze")])],
        attestations=["nothing that parses"],
    )
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Katze", False, intent="unit")
        await pipeline.join()

        assert entry.answer.card_status == ADDED_STATUS
        assert entry.answer.text
    finally:
        await pipeline.close()


async def test_a_judgement_past_its_grace_is_ended_rather_than_left_running(
    languages,
    monkeypatch,
):
    """A judgement read past its grace is still streaming, and nothing awaits it any
    more: left alone it holds a pool slot for the rest of the provider's timeout."""
    monkeypatch.setattr(attestation_module, "FIRST_PAINT_SECONDS", 0.01)
    monkeypatch.setattr(attestation_module, "ATTESTATION_GRACE_SECONDS", 0.01)
    never = asyncio.Event()
    hanging = Completion(['{"used": true, "where": "everyday"}'], gate=never)
    cascade = ScriptedCascade(
        [Completion([valid_card("Katze")])],
        attestations=[hanging],
    )
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Katze", False, intent="unit")
        await pipeline.join()

        assert entry.answer.card_status == ADDED_STATUS
        assert hanging.closed is True
    finally:
        await pipeline.close()


async def test_a_cancellation_during_the_paint_wait_is_not_swallowed():
    """The wait shields the judgement, never the waiter: a cancellation eaten here
    leaves close() awaiting a worker that has already gone back to its queue."""
    never = asyncio.Event()

    async def forever():
        await never.wait()

    task = asyncio.create_task(forever())
    attestation = attestation_module.Attestation(task)
    waiter = asyncio.create_task(attestation.lands_within(10))
    await asyncio.sleep(0)
    waiter.cancel()

    with pytest.raises(asyncio.CancelledError):
        await waiter
    # The judgement itself survives the waiter, for its owner to end.
    assert task.done() is False
    attestation.cancel()


async def test_a_refused_correction_is_not_spoken_with_its_own_recording(
    languages,
    tmp_path,
):
    """A corrected slip is spoken as its headword, and a headword the judgement refused
    too must not reach the reader that way."""

    async def fetch(word, _language):
        path = tmp_path / f"pronunciation-{word}.mp3"
        path.write_bytes(b"audio")
        return path

    cascade = ScriptedCascade(
        # The headword differs from the submission, so a card recording is made for it
        # before the judgement refuses the wording it was made from.
        [Completion([typo_card("Fahrradsuppe")])],
        attestations=[REFUSED, REFUSED],
    )
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    pipeline = WordPipeline(
        cascade,
        target_lang="ru",
        anki=anki,
        audio=fetch,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Fahradsuppe", False, intent="unit")
        await pipeline.join()

        assert entry.answer.card_status == UNATTESTED_STATUS
        assert (tmp_path / "pronunciation-Fahrradsuppe.mp3").exists()
        assert entry.answer.audio_url is None
        assert anki.calls == []
    finally:
        await pipeline.close()


async def test_the_judgement_is_not_reported_as_the_language_last_call(languages):
    """`/api/status` answers with the analysis the reader waited for. The judgement
    asked beside it settles after it as often as not, and would overwrite it."""
    cascade = ScriptedCascade(
        [Completion([valid_card("Katze")])],
    )
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        await pipeline.enqueue(languages["de"], "Katze", False, intent="unit")
        await pipeline.join()

        assert cascade.reported.count(False) == 1
        assert cascade.reported.count(True) == 1
    finally:
        await pipeline.close()


async def test_a_paid_rebuild_is_never_asked_for_an_attestation(settings, languages):
    """A rebuild is about a wording already carded and already judged once. Asking
    again would spend a pool call to re-litigate a note the reader chose to keep."""
    cascade = fake_cascade(
        settings,
        handles=[FakeHandle([valid_card("Katze")])],
        client=FakeDirectClient([valid_card("Katze")]),
    )
    anki = MutableAnki([Added(1, "one.mp3"), Added(2, "two.mp3")])
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Katze", False, intent="unit")
        await pipeline.join()
        asked_once = len(cascade.broker.attestation_calls)

        await pipeline.controls.rebuild(entry.entry_id)
        await pipeline.join()

        assert entry.answer.card_status == ADDED_STATUS
        assert len(cascade.broker.attestation_calls) == asked_once == 1
        # A rebuild writes a card, so it keeps the card's paid model and not the article's.
        assert cascade.broker.direct_calls == ["gpt-fast"]
        assert cascade.broker.client.calls[0]["params"] is None
    finally:
        await pipeline.close()


async def test_a_running_text_is_never_asked_for_an_attestation(languages):
    """The question is about one wording. A sentence has none to judge, and asking
    would spend a pool call on every sentence submitted."""
    answer = 'Он встаёт каждое утро в шесть.===CARD==={"kind":"text","combinations":[]}'
    cascade = ScriptedCascade([Completion([answer])])
    pipeline = WordPipeline(cascade, target_lang="ru", anki=RecordingAnki(Added(1, None, ())))
    pipeline.start()
    try:
        await pipeline.enqueue(languages["de"], "Er steht jeden Morgen um sechs auf.", False)
        await pipeline.join()

        assert cascade.attested == []
    finally:
        await pipeline.close()


async def test_a_refused_word_is_not_spoken_but_its_file_survives(languages, tmp_path):
    """Pronouncing a string the answer would not vouch for tells the reader it is a
    word. The recording is only detached: one cached file is addressed by its text,
    so deleting it would silence every other entry voicing the same words."""
    audio = tmp_path / "pronunciation-aabbccddeeff00112233.mp3"

    async def fetch(_word, _language):
        audio.write_bytes(b"audio")
        return audio

    pipeline = WordPipeline(
        ScriptedCascade([Completion([valid_card("blorptium")])], attestations=[REFUSED]),
        target_lang="ru",
        anki=RecordingAnki(Added(1, None, ())),
        audio=fetch,
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "blorptium", False, intent="unit")
        await pipeline.join()

        assert entry.answer.card_status == UNATTESTED_STATUS
        assert entry.answer.audio_file is None
        assert entry.answer.no_audio is False
        assert audio.exists()
    finally:
        await pipeline.close()


async def test_a_refusal_hides_the_article_the_other_call_is_writing(languages):
    """The article call knows nothing of the judgement and keeps writing. The
    withholding has to happen as the answer streams: blanking it at the end still shows
    the fabrication, one delta at a time, to a reader who is watching it arrive."""
    hub = EventHub()
    pipeline = WordPipeline(
        ScriptedCascade(
            [
                Completion(
                    [
                        "<b>blorptium</b> — вымышленный ",
                        "сверхтяжёлый металл.",
                        valid_card("blorptium"),
                    ],
                ),
            ],
            attestations=[REFUSED],
        ),
        target_lang="ru",
        anki=RecordingAnki(Added(1, None, ())),
        events=hub,
    )
    pipeline.start()
    try:
        async with hub.subscribe() as subscriber:
            entry = await pipeline.enqueue(languages["en"], "blorptium", False, intent="unit")
            await pipeline.join()
            published = drain(subscriber)

        assert entry.answer.card_status == UNATTESTED_STATUS
        assert entry.answer.text == ""
        assert all("металл" not in str(event.data) for event in published)
        assert all("<b>" not in str(event.data) for event in published)
    finally:
        await pipeline.close()


async def test_a_refused_lookup_is_still_counted_as_a_lookup(languages):
    pipeline = WordPipeline(
        ScriptedCascade([Completion([valid_card("blorptium")])], attestations=[REFUSED]),
        target_lang="ru",
        anki=RecordingAnki(Added(1, None, ())),
    )
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "blorptium", True, intent="unit")
        await pipeline.join()

        assert entry.answer.card_status == UNATTESTED_STATUS
        assert pipeline.history.counts("en") == {"lookup_only": 1}
    finally:
        await pipeline.close()


async def test_a_correction_that_repeats_the_submission_but_for_its_mark_is_not_asked_again(
    languages,
):
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade(
        [Completion([corrected_card("Gute Nact", "Gute Nacht")])],
        attestations=[REFUSED],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Gute Nact!", False, intent="unit")
        await pipeline.join()

        assert len(cascade.attested) == 1
        assert entry.answer.card_status == MISSPELLED_STATUS
        assert anki.calls == []
    finally:
        await pipeline.close()


async def test_a_correction_that_keeps_its_mark_is_judged_by_its_words(languages):
    anki = RecordingAnki(Added(1, None, ("Recognition",)))
    cascade = ScriptedCascade(
        [Completion([typo_card("Gute Nacht!")])],
        attestations=[REFUSED, VOUCHED_ANSWER],
    )
    pipeline = WordPipeline(cascade, target_lang="Russian", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["de"], "Gute Nact", False, intent="unit")
        await pipeline.join()

        assert cascade.attested == [
            build_attestation_prompt(languages["de"], "Gute Nact"),
            build_attestation_prompt(languages["de"], "Gute Nacht"),
        ]
        assert [note.word for note, _deck, _audio in anki.calls] == ["Gute Nacht!"]
        assert entry.answer.card_status == ADDED_STATUS
    finally:
        await pipeline.close()


async def test_a_vouched_word_keeps_the_article_it_was_given(languages):
    anki = RecordingAnki(Added(2, None, ("Recognition",)))
    cascade = ScriptedCascade([Completion([valid_card("petrichor")])])
    pipeline = WordPipeline(cascade, target_lang="ru", anki=anki)
    pipeline.start()
    try:
        entry = await pipeline.enqueue(languages["en"], "petrichor", False, intent="unit")
        await pipeline.join()

        assert entry.answer.card_status == ADDED_STATUS
        assert "analysis" in entry.answer.text
        assert [note.word for note, _deck, _audio in anki.calls] == ["petrichor"]
    finally:
        await pipeline.close()
