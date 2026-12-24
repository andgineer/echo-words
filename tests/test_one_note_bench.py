import argparse
import asyncio
import json
import unicodedata
from dataclasses import replace
from pathlib import Path

import backend_bench
import llmbroker
import one_note_bench as bench
import pytest
from fakes import FakeBroker, FakeDirectClient

from echo_words.follow_up import follow_up_material, follow_up_prompt, reading_text
from echo_words.languages import unit_context
from echo_words.prompt import Chip, build_attestation_prompt, build_prompt


def _shot(shot_id: str, *, expected_kind: str = "text") -> bench.Shot:
    return bench.Shot(
        shot_id=shot_id,
        kind="verdict",
        lang="en",
        source="I have no idea",
        expected_kind=expected_kind,
    )


def _outcome(shot: bench.Shot, actual_kind: str | None) -> str:
    if actual_kind is None:
        shot.text = ""
    elif actual_kind == "text":
        shot.text = 'translation===CARD==={"kind":"text","combinations":[]}'
    else:
        payload = {
            "kind": "unit",
            "word": "have no idea",
            "word_relation": "morphology",
            "suggestion": "",
            "meanings": [
                {
                    "label": "",
                    "translations": ["не иметь понятия"],
                    "examples": [
                        {
                            "text": "I have no idea.",
                            "translation": "Я понятия не имею.",
                            "highlighted": "I <b>have</b> <b>no</b> <b>idea</b>.",
                            "gapped": "I ___ ___ ___.",
                        },
                    ],
                },
            ],
            "segments": [],
        }
        shot.text = "<b>have no idea</b>\nне иметь понятия\n===CARD===\n" + json.dumps(
            payload,
            ensure_ascii=False,
        )
    return str(bench.score(shot).metrics["verdict_outcome"])


def _text_answer() -> str:
    return 'translation===CARD==={"kind":"text","combinations":[]}'


def _unit_answer(source: str) -> str:
    payload = {
        "kind": "unit",
        "word": source,
        "word_relation": "morphology",
        "suggestion": "",
        "meanings": [
            {
                "label": "",
                "translations": ["перевод"],
                "examples": [
                    {
                        "text": f"Example with {source}.",
                        "translation": "Пример.",
                        "highlighted": f"Example with <b>{source}</b>.",
                        "gapped": "Example with ___.",
                    },
                ],
            },
        ],
        "segments": [],
    }
    return "analysis===CARD===" + json.dumps(payload, ensure_ascii=False)


def test_tolerant_verdict_outcomes_do_not_turn_gray_boundaries_into_hard_errors():
    assert _outcome(_shot("verdict:clauses:en:1"), "text") == "correct"
    assert _outcome(_shot("verdict:fragments:en:1"), "unit") == "acceptable"
    assert _outcome(_shot("verdict:clauses:de:2"), "unit") == "ambiguous"
    # Registered by the shape of the utterance, not by what an answer extracted.
    assert _outcome(_shot("verdict:clauses:de:0"), "unit") == "ambiguous"
    # A clause carrying its own subject and time is not that shape.
    assert _outcome(_shot("verdict:clauses:de:4"), "unit") == "hard_error"
    assert _outcome(_shot("verdict:fragments:en:2"), "unit") == "hard_error"
    assert _outcome(_shot("verdict:sentences-split:de:0"), "unit") == "hard_error"
    assert _outcome(_shot("verdict:units:de:0", expected_kind="unit"), "text") == "hard_error"
    assert _outcome(_shot("verdict:clauses:en:1"), None) == "unusable"


def test_pada_kisa_is_scored_as_the_expected_unit():
    payload = {
        "kind": "unit",
        "word": "Пада киша",
        "word_relation": "same",
        "suggestion": "",
        "meanings": [
            {
                "label": "",
                "translations": ["идёт дождь"],
                "examples": [
                    {
                        "text": "Пада киша данас.",
                        "translation": "Сегодня идёт дождь.",
                        "highlighted": "<b>Пада</b> <b>киша</b> данас.",
                        "gapped": "___ ___ данас.",
                    },
                ],
            },
        ],
        "segments": [],
    }
    shot = bench.Shot(
        shot_id="verdict:clauses:sr:0",
        kind="verdict",
        lang="sr",
        source="Пада киша",
        expected_kind="text",
        text="<b>Пада киша</b>\nидёт дождь\n===CARD===\n" + json.dumps(payload, ensure_ascii=False),
    )

    scored = bench.score(shot)

    assert scored.expected_kind == "unit"
    assert scored.metrics["actual_kind"] == "unit"
    assert scored.metrics["verdict_outcome"] == "correct"


def test_append_only_answers_retain_the_first_terminal_prompt_attempt(tmp_path):
    out = tmp_path / "bench"
    canonical = next(
        shot for shot in bench.verdict_shots() if shot.shot_id == "verdict:clauses:en:0"
    )
    old = replace(canonical)
    old.prompt_hash = "archived"
    old.text = _text_answer()
    old.answered_by = "old-provider"
    bench.append(out, old)

    current = replace(canonical)
    current.prompt_hash = bench.prompt_fingerprint(current)
    current.text = _text_answer()
    current.answered_by = "first-current-provider"
    bench.append(out, current)

    retry = replace(canonical)
    retry.prompt_hash = current.prompt_hash
    retry.text = current.text
    retry.answered_by = "latest-current-provider"
    bench.append(out, retry)

    attempts = bench.read_attempts(out)
    arms = bench.read_arms(out, attempts)
    production = bench.read(out, attempts)

    assert len(attempts) == 3
    assert [len(arm) for arm in arms] == [1, 1]
    assert arms[0][old.shot_id].answered_by == "old-provider"
    assert arms[1][current.shot_id].answered_by == "first-current-provider"
    assert production[current.shot_id].answered_by == "first-current-provider"


def test_current_selection_rejects_stale_fixture_metadata_and_prompt_hash(tmp_path):
    out = tmp_path / "bench"
    canonical = next(
        shot for shot in bench.verdict_shots() if shot.shot_id == "verdict:clauses:en:0"
    )

    stale_source = replace(canonical, source=canonical.source + " now")
    stale_source.prompt_hash = bench.prompt_fingerprint(stale_source)
    stale_source.text = _text_answer()
    stale_source.answered_by = "provider"
    bench.append(out, stale_source)

    stale_expected = replace(canonical, expected_kind="unit")
    stale_expected.prompt_hash = bench.prompt_fingerprint(canonical)
    stale_expected.text = _text_answer()
    stale_expected.answered_by = "provider"
    bench.append(out, stale_expected)

    stale_hash = replace(canonical, prompt_hash="stale-hash")
    stale_hash.text = _text_answer()
    stale_hash.answered_by = "provider"
    bench.append(out, stale_hash)

    assert canonical.shot_id not in bench.read(out)


def _passing_quality_counts() -> dict[str, int]:
    return {
        "usable_initial": bench.MIN_USABLE_INITIAL,
        "usable_verdicts": 100,
        "hard_verdict_errors": 10,
        "text_branch": bench.MIN_TEXT_BRANCH,
        "bare_cardable": bench.MIN_BARE_CARDABLE,
        "registered_units": bench.REGISTERED_UNITS,
        "cardable_units": bench.MIN_CARDABLE_UNITS,
        "click_success": bench.MIN_CLICK_SUCCESS,
        "expression_success": bench.MIN_EXPRESSION_SUCCESS,
        "typo_success": 3,
        "typo_carded_misspelling": 0,
        "neighbour_false_offers": 0,
        "unit_intent_wrong_branch": 0,
        "attested_kept": 3,
        "unused_refused": 3,
    }


def test_the_cardable_unit_floor_sits_at_the_bottom_of_its_measured_spread():
    """Measured 13 to 17 of 21 across six full runs that answered every text shot.
    A floor inside that spread reddens on the draw; at its bottom the gate still holds
    the count to something a collapse would break."""
    assert bench.CARDABLE_UNITS_SPREAD[0] == bench.MIN_CARDABLE_UNITS
    counts = _passing_quality_counts()
    counts["cardable_units"] = bench.MIN_CARDABLE_UNITS
    assert bench.quality_gates(counts, "full")["registered units cardable"] is True
    counts["cardable_units"] = bench.MIN_CARDABLE_UNITS - 1
    assert bench.quality_gates(counts, "full")["registered units cardable"] is False


def test_a_chip_the_learner_would_card_wrong_is_not_a_unit_recovered():
    """An expanded or partial boundary carries a surface the reader would card as the
    entry, so the gate counts only exact chips and registered alternatives."""
    counts = _passing_quality_counts()
    counts["registered_units"] = bench.REGISTERED_UNITS
    counts["cardable_units"] = bench.MIN_CARDABLE_UNITS - 1
    assert bench.quality_gates(counts, "full")["registered units cardable"] is False


def test_quality_thresholds_pass_at_the_boundaries():
    assert all(bench.quality_gates(_passing_quality_counts(), "full").values())


def test_quality_thresholds_fail_immediately_below_each_minimum():
    keys = (
        "usable_initial",
        "text_branch",
        "bare_cardable",
        "cardable_units",
        "click_success",
        "expression_success",
        "attested_kept",
        "unused_refused",
    )
    for key in keys:
        counts = _passing_quality_counts()
        counts[key] -= 1
        assert not all(bench.quality_gates(counts, "full").values())

    counts = _passing_quality_counts()
    counts["hard_verdict_errors"] = 11
    assert not bench.quality_gates(counts, "full")["obvious hard verdict errors"]


def test_a_word_list_carded_as_a_unit_is_the_failure_and_the_text_branch_is_not():
    """There is no unit to extract from two unrelated words. Nothing judges a submit-box
    submission, so the text branch is the only answer that leaves the reader anything;
    a dictionary entry made out of the pair is what loses them something."""
    carded = next(row for row in bench.wordlist_shots() if row.shot_id == "wordlist-de-ampel-links")
    carded.text = (
        "translation===CARD==="
        '{"kind":"unit","word":"Ampel links","word_relation":"same","suggestion":"",'
        '"meanings":[{"label":"","translations":["светофор слева"],"examples":['
        '{"text":"Die Ampel links.","translation":"x","highlighted":"Die <b>Ampel links</b>.",'
        '"gapped":"Die ___."}]}],"segments":[]}'
    )
    scored = bench.score(carded)
    assert scored.metrics["wordlist_carded"] is True
    assert scored.metrics["wordlist_chips"] == 0

    chipped = next(
        row for row in bench.wordlist_shots() if row.shot_id == "wordlist-de-ampel-links"
    )
    chipped.text = 'translation===CARD==={"kind":"text","combinations":[]}'
    scored = bench.score(chipped)
    assert scored.metrics["wordlist_carded"] is False
    # The reader still gets a chip for each submitted word.
    assert scored.metrics["wordlist_chips"] == 2


def test_only_a_card_under_the_mistyped_spelling_fails_the_typo_arm():
    """The reader is harmed by exactly one outcome: a card headed by the spelling they
    mistyped. An entry that silently heads itself with the correction hands over the
    right card, and a withheld one hands over none — both are safe."""
    counts = _passing_quality_counts()
    counts["typo_success"] = 0
    assert bench.quality_gates(counts, "full")["a misspelling is never carded"] is True
    counts["typo_carded_misspelling"] = 1
    assert bench.quality_gates(counts, "full")["a misspelling is never carded"] is False


def test_an_entry_headed_by_the_mistyped_spelling_is_flagged():
    shot = next(row for row in bench.typo_shots() if row.shot_id == "typo-de-vieleicht")
    shot.text = (
        "translation===CARD==="
        '{"kind":"unit","word":"vieleicht","word_relation":"same","suggestion":"",'
        '"meanings":[{"label":"","translations":["может быть"],"examples":['
        '{"text":"Vieleicht kommt er.","translation":"x",'
        '"highlighted":"<b>Vieleicht</b> kommt er.","gapped":"___ kommt er."}]}],'
        '"segments":[]}'
    )

    scored = bench.score(shot)

    assert scored.metrics["typo_heads_submission"] is True
    assert scored.metrics["typo_word_exact"] is False


def test_a_silently_corrected_spelling_is_a_safe_outcome():
    """`podrska` came back headed `podrška` with relation `same`: the reader gets the
    right card and is simply not told they mistyped. Safe, and not a gate failure."""
    shot = next(row for row in bench.typo_shots() if row.shot_id == "typo-sr-podrska")
    shot.text = (
        "translation===CARD==="
        '{"kind":"unit","word":"podrška","word_relation":"same","suggestion":"",'
        '"meanings":[{"label":"","translations":["поддержка"],"examples":['
        '{"text":"Hvala na podršci.","translation":"x",'
        '"highlighted":"Hvala na <b>podršci</b>.","gapped":"Hvala na ___."}]}],'
        '"segments":[]}'
    )

    scored = bench.score(shot)

    assert scored.metrics["typo_heads_submission"] is False
    assert scored.metrics["typo_word_exact"] is True
    # It never named the misspelling, which is a manners diagnostic and gates nothing.
    assert scored.metrics["typo_success"] is False


def test_tier_manifests_have_frozen_non_overlapping_counts():
    assert len(bench.SMOKE_CANONICAL_IDS) == 31
    assert len(bench.HISTORICAL_HARD_IDS) == 38
    assert len(bench.CONFIRMATION_ANCHOR_IDS) == 8
    assert len(bench.canonical_ids_for_tier("confirmation")) == 82
    assert len(bench.canonical_ids_for_tier("full")) == 159
    assert len(bench.initial_jobs_for_tier("smoke")) + len(bench.CLICK_IDS) == 62
    assert len(bench.initial_jobs_for_tier("confirmation")) + len(bench.CLICK_IDS) == 132
    assert len(bench.initial_jobs_for_tier("full")) + len(bench.CLICK_IDS) == 224
    # A source language written in the target language's script is six calls on every
    # tier: no other fixture exercises the card path where the two scripts are shared.
    assert len(bench.cyrillic_ids_for_tier("smoke")) == 6
    assert {bench.CYRILLIC_BY_ID[i].lang for i in bench.CYRILLIC_IDS} == {"bg", "uk"}
    # A word list is measured on the full tier only, at three calls.
    assert len(bench.wordlist_ids_for_tier("full")) == 3
    assert bench.wordlist_ids_for_tier("confirmation") == frozenset()
    assert len(bench.attested_ids_for_tier("smoke")) == 5
    assert len(bench.attested_ids_for_tier("confirmation")) == 10
    assert len(bench.attested_ids_for_tier("full")) == 16
    # Every attested fixture is judged twice, as production judges it.
    assert len(bench.attestation_ids_for_tier("full")) == 22
    # The ordinary-word class is measured on the full tier and gates nothing there.
    assert len(bench.ORDINARY_ATTESTED_IDS) == 6
    assert not bench.ORDINARY_ATTESTED_IDS & bench.attested_ids_for_tier("confirmation")
    assert all(bench.ATTESTED_BY_ID[i].attested for i in bench.ORDINARY_ATTESTED_IDS)
    assert all(
        "Do not write an article" in bench.prompt_for(shot) for shot in bench.attestation_shots()
    )
    assert not bench.ATTESTED_IDS & bench.TYPO_IDS
    # Both classes are represented at every tier, or the arm measures only one error.
    assert {bench.ATTESTED_BY_ID[i].attested for i in bench.SMOKE_ATTESTED_IDS} == {True, False}
    assert "verdict:clauses:sr:0" in bench.HISTORICAL_HARD_IDS
    assert "verdict:fragments:en:1" in bench.CONFIRMATION_ANCHOR_IDS


def test_registered_typo_inputs_are_valid_unit_intent_cases():
    rows = bench.typo_shots()

    assert [row.source for row in rows] == [
        "recieve",
        "Strase",
        "мозда",
        "definately",
        "vieleicht",
        "podrska",
    ]
    assert all("The learner selected this unit" in bench.prompt_for(row) for row in rows)
    assert all('"kind": "text"' not in bench.prompt_for(row) for row in rows)


def test_typo_success_requires_the_corrected_word_on_the_card():
    job = bench.typo_shots()[0]
    payload = json.loads(_unit_answer(job.expected_suggestion).split("===CARD===", 1)[1])
    payload["word_relation"] = "typo"
    payload["suggestion"] = ""

    scored = bench.score(
        replace(job, text="analysis===CARD===" + json.dumps(payload)),
    )

    assert scored.metrics["typo_success"] is True


def _neighbour_answer(shot, *, relation, suggestion):
    payload = json.loads(_unit_answer(shot.source).split("===CARD===", 1)[1])
    payload["word_relation"] = relation
    payload["suggestion"] = suggestion
    return "analysis===CARD===" + json.dumps(payload)


def test_the_commoner_word_is_measured_where_the_answer_still_names_it():
    """The field is gone, so what is left to count is the article's own prose — which
    is where the knowledge was before a field was ever asked for."""
    job = next(shot for shot in bench.neighbour_shots() if shot.shot_id == "neighbour-en-causal")
    named = _neighbour_answer(job, relation="same", suggestion="")
    named = named.replace("analysis", "не следует путать с casual", 1)

    scored = bench.score(replace(job, text=named))
    silent = bench.score(
        replace(job, text=_neighbour_answer(job, relation="same", suggestion="")),
    )

    assert scored.metrics["neighbour_named_in_prose"] is True
    assert scored.metrics["neighbour_offered"] is False
    assert silent.metrics["neighbour_named_in_prose"] is False


def test_a_correction_invented_for_an_ordinary_word_fails_a_zero_tolerance_gate():
    """With no field to fill, a suggestion on a correctly spelled word is the answer
    calling it misspelled — on the common path rather than the rare one."""
    job = next(shot for shot in bench.neighbour_shots() if shot.shot_id == "neighbour-en-kitchen")

    invented = bench.score(
        replace(job, text=_neighbour_answer(job, relation="typo", suggestion="chicken")),
    )
    counts = _passing_quality_counts()
    counts["neighbour_false_offers"] = 1

    assert invented.metrics["neighbour_false_offer"] is True
    assert (
        bench.quality_gates(counts, "full")["no correction is invented for an ordinary word"]
        is False
    )


def test_a_selected_unit_answered_as_text_fails_a_zero_tolerance_gate():
    """The selected-unit prompt carries no text branch, so an answer that takes one
    has ignored the only contract it was given."""
    counts = _passing_quality_counts()
    counts["unit_intent_wrong_branch"] = 1

    assert bench.quality_gates(counts, "full")["a selected unit is never answered as text"] is False


def test_only_the_standalone_call_can_refuse_a_coinage():
    """The article prompt asks for no judgement of its own, so an article about a
    coinage is not a refusal however the reader ends up not seeing it."""
    job = next(shot for shot in bench.attested_shots() if shot.shot_id.startswith("unused-"))
    article = bench.score(replace(job, text=_unit_answer(job.source)))
    judged = bench.attestation_shots()[0]
    judged = replace(judged, text='{"used": false, "where": ""}')

    assert bench.judgement_refused(article) is False
    assert bench.judgement_refused(bench.score(judged)) is True
    assert bench.complete(bench.score(judged)) is True


def test_an_uncorrected_misspelling_on_the_card_is_a_zero_tolerance_failure():
    """The card must carry the attested spelling: a note headed by the misspelling
    teaches the misspelling, whatever the answer called the relation."""
    job = bench.typo_shots()[3]
    payload = json.loads(_unit_answer(job.source).split("===CARD===", 1)[1])
    payload["word_relation"] = "typo"
    payload["suggestion"] = job.expected_suggestion
    uncorrected = "analysis===CARD===" + json.dumps(payload)

    scored = bench.score(replace(job, text=uncorrected))

    assert scored.metrics["payload_valid"] is True
    assert scored.metrics["typo_word_exact"] is False
    assert not bench.deterministic_gates(
        [scored],
        [],
        "full",
    )["accepted typos card the corrected spelling"]


def test_the_declared_relation_is_reported_but_no_longer_a_contract():
    """The card is bound to the wording, not to the label the answer chose for it: the
    entry names the word it is about without calling the difference a misspelling, so a
    relation of morphology over the corrected spelling harms nothing."""
    job = bench.typo_shots()[0]
    payload = json.loads(_unit_answer(job.expected_suggestion).split("===CARD===", 1)[1])
    payload["word_relation"] = "morphology"
    scored = bench.score(
        replace(job, text="analysis===CARD===" + json.dumps(payload)),
    )

    assert scored.metrics["typo_relation_exact"] is False
    assert scored.metrics["typo_word_exact"] is True
    assert bench.deterministic_gates([scored], [], "full")[
        "accepted typos card the corrected spelling"
    ]


def test_a_misspelling_the_standalone_judgement_refuses_cards_nothing_to_hold():
    """Production makes no card there at all, so the contract about what a card carries
    has nothing to hold. Counting it as a violation would red the gate for the outcome
    the judgement exists to produce."""
    job = bench.typo_shots()[4]
    payload = json.loads(_unit_answer(job.source).split("===CARD===", 1)[1])
    payload["word_relation"] = "same"
    kept = bench.score(replace(job, text="analysis===CARD===" + json.dumps(payload)))
    refusal = bench.score(
        replace(
            next(
                shot
                for shot in bench.attestation_shots()
                if shot.shot_id == bench.attestation_id(job.shot_id)
            ),
            text='{"used": false, "where": ""}',
        ),
    )

    assert kept.metrics["typo_word_exact"] is False
    assert bench.deterministic_gates([kept, refusal], [], "full")[
        "accepted typos card the corrected spelling"
    ]


def test_resume_retries_availability_and_parse_misses_for_verdicts():
    job = next(shot for shot in bench.verdict_shots() if shot.shot_id == "verdict:clauses:en:0")
    unavailable = replace(job, prompt_hash=bench.prompt_fingerprint(job))
    unavailable.metrics = {
        "answered": False,
        "payload_valid": False,
        "actual_kind": None,
    }

    assert bench.pending([job], {job.shot_id: unavailable}, resume=True) == [job]

    invalid_json = bench.score(
        replace(
            job,
            prompt_hash=bench.prompt_fingerprint(job),
            text="analysis===CARD==={",
        ),
    )

    assert bench.pending([job], {job.shot_id: invalid_json}, resume=True) == [job]


def test_resume_does_not_replace_a_usable_wrong_branch_with_a_lucky_retry():
    job = next(shot for shot in bench.text_shots() if shot.shot_id == "text-en-0")
    wrong_branch = bench.score(
        replace(
            job,
            prompt_hash=bench.prompt_fingerprint(job),
            text=_unit_answer("give up"),
        ),
    )

    assert wrong_branch.metrics["actual_kind"] == "unit"
    assert wrong_branch.metrics["semantic_payload_valid"] is True
    assert bench.pending([job], {job.shot_id: wrong_branch}, resume=True) == []


def test_explicit_unit_text_branch_is_terminal_and_fails_bare_and_click_quality():
    bare_job = next(shot for shot in bench.bare_shots() if shot.shot_id == "bare-en-bank")
    click_job = bench.Shot(
        "click-en-function",
        "context",
        "en",
        "on",
        context="The book is on the table.",
        expected_kind="unit",
        selected_segment_kind="standalone",
    )

    for job in (bare_job, click_job):
        wrong_branch = bench.score(
            replace(
                job,
                prompt_hash=bench.prompt_fingerprint(job),
                text=_text_answer(),
            ),
        )

        assert wrong_branch.metrics["payload_valid"] is False
        assert wrong_branch.metrics["semantic_payload_valid"] is True
        assert wrong_branch.metrics["unit_intent_wrong_branch"] is True
        assert wrong_branch.metrics["actual_kind"] == "text"
        assert bench.complete(wrong_branch)
        assert bench.pending([job], {job.shot_id: wrong_branch}, resume=True) == []

    bare_wrong = bench.score(replace(bare_job, text=_text_answer()))
    click_wrong = bench.score(replace(click_job, text=_text_answer()))
    counts = bench.quality_counts([bare_wrong], [click_wrong])

    assert counts["usable_initial"] == 1
    assert counts["bare_cardable"] == 0
    assert counts["click_success"] == 0


def test_later_lucky_attempt_cannot_wash_away_explicit_unit_wrong_branch(tmp_path):
    out = tmp_path / "bench"
    job = next(shot for shot in bench.bare_shots() if shot.shot_id == "bare-en-bank")
    prompt_hash = bench.prompt_fingerprint(job)
    wrong_branch = replace(
        job,
        prompt_hash=prompt_hash,
        answered_by="semantic-wrong-branch",
        text=_text_answer(),
    )
    lucky_retry = replace(
        job,
        prompt_hash=prompt_hash,
        answered_by="lucky-retry",
        text=_unit_answer("bank"),
    )
    bench.append(out, wrong_branch)
    bench.append(out, lucky_retry)

    attempts = bench.read_attempts(out)
    current = bench.read(out, attempts)
    arms = bench.read_arms(out, attempts)
    selected = current[job.shot_id]

    assert selected.answered_by == "semantic-wrong-branch"
    assert selected.metrics["actual_kind"] == "text"
    assert selected.metrics["payload_valid"] is False
    assert selected.metrics["unit_intent_wrong_branch"] is True
    assert arms[0][job.shot_id].answered_by == "semantic-wrong-branch"
    assert bench.pending([job], current, resume=True) == []


def test_deterministic_contracts_ignore_rejected_context_selector_payloads():
    job = next(shot for shot in bench.bare_shots() if shot.shot_id == "bare-en-bank")
    payload = json.loads(_unit_answer("bank").split("===CARD===", 1)[1])
    payload["context_sense"] = 0
    accepted = bench.score(
        replace(job, text="analysis===CARD===" + json.dumps(payload)),
    )
    rejected_payload = {**payload, "meanings": []}
    rejected = bench.score(
        replace(job, text="analysis===CARD===" + json.dumps(rejected_payload)),
    )

    assert accepted.metrics["payload_valid"] is True
    assert accepted.metrics["context_sense_leak"] is True
    assert rejected.metrics["payload_valid"] is False
    assert rejected.metrics["context_sense_leak"] is True
    assert not bench.deterministic_gates(
        [accepted],
        [],
        "full",
    )["no context selector leaks into context-free answers"]
    rejected_gates = bench.deterministic_gates([rejected], [], "full")
    assert rejected_gates["no context selector leaks into context-free answers"]
    assert rejected_gates["accepted payloads contain one branch"]
    assert rejected_gates["accepted payloads are bounded and sanitized"]


def test_markup_that_changes_a_sentence_is_rejected_before_the_safety_gate():
    job = next(shot for shot in bench.bare_shots() if shot.shot_id == "bare-en-bank")
    payload = json.loads(_unit_answer("bank").split("===CARD===", 1)[1])
    payload["meanings"][0]["examples"][0]["highlighted"] = 'Example with <img src="x"><b>bank</b>.'
    scored = bench.score(
        replace(
            job,
            text=(
                '<section onclick="x">analysis & detail</section>===CARD===' + json.dumps(payload)
            ),
        ),
    )

    assert scored.metrics["payload_valid"] is False
    assert scored.metrics["format_ok"] is False
    assert scored.metrics["raw_sentence_forms_exact"] is False
    assert bench.deterministic_gates(
        [scored],
        [],
        "full",
    )["accepted payloads are bounded and sanitized"]


def test_whole_sentence_highlighting_is_exposed_even_though_the_parser_repairs_it():
    job = next(shot for shot in bench.bare_shots() if shot.shot_id == "bare-en-bank")
    payload = json.loads(_unit_answer("bank").split("===CARD===", 1)[1])
    example = payload["meanings"][0]["examples"][0]
    example["highlighted"] = "<b>Example with bank.</b>"
    example["gapped"] = "___"

    scored = bench.score(
        replace(job, text="analysis===CARD===" + json.dumps(payload)),
    )

    # The card is buildable because the marking is redone from our own tokens. What the
    # model did is still a defect in the answer, and the screen is what a reviewer reads:
    # a repair that silences it would hide the model's behaviour behind our own.
    assert scored.metrics["payload_valid"] is True
    assert scored.metrics["raw_sentence_issues"][0]["issue"] == "whole sentence is the unit"


def test_unmarked_exact_bare_unit_token_is_exposed_even_though_the_parser_repairs_it():
    job = next(shot for shot in bench.bare_shots() if shot.shot_id == "bare-de-rad")
    payload = json.loads(_unit_answer("Rad fahren").split("===CARD===", 1)[1])
    payload["word_relation"] = "same"
    example = payload["meanings"][0]["examples"][0]
    example.update(
        text="Ich gehe in den Park, um Rad zu fahren.",
        highlighted="Ich gehe in den Park, um <b>Rad zu</b> fahren.",
        gapped="Ich gehe in den Park, um ___ fahren.",
    )

    scored = bench.score(
        replace(job, text="analysis===CARD===" + json.dumps(payload)),
    )

    # Repaired into a buildable card, and still reported: the model left a submitted
    # token outside the marking, and the reviewer reads the answer, not our repair of it.
    assert scored.metrics["payload_valid"] is True
    assert scored.metrics["raw_sentence_issues"][0]["issue"] == (
        "submitted token occurs outside target"
    )


def test_forms_table_terms_reads_tables_and_not_the_prose_around_them():
    named = (
        "<b>Kübel</b> ведро<table><tr><td>der Kübel</td><td>именительный падеж</td></tr></table>"
    )
    phrases = (
        "<b>Kübel</b> ведро"
        "<table><tr><td>zwei Kübel Wasser</td><td>два ведра воды</td></tr></table>"
    )
    # The same word outside a table is ordinary usage prose and not a violation.
    prose = "<b>Kübel</b> ведро, существительное мужского рода в обиходной речи"

    assert bench.forms_table_terms(named) == ["именительный падеж"]
    assert bench.forms_table_terms(phrases) == []
    assert bench.forms_table_terms(prose) == []


def test_a_face_in_a_forms_table_is_not_a_grammatical_person():
    """A cell reading "уставшее лицо" names no category, and counting it as one makes
    the diagnostic unreadable in exactly the runs it exists to measure."""
    face = (
        "<b>umoran</b> уставший<table><tr><td>уморно лице</td><td>уставшее лицо</td></tr></table>"
    )
    person = (
        "<b>читати</b><table><tr><td>читам</td><td>1-е лицо единственного числа</td></tr></table>"
    )

    assert bench.forms_table_terms(face) == []
    assert bench.forms_table_terms(person) == ["1-е лицо единственного числа"]


def test_review_packet_shows_a_forms_table_that_names_a_grammatical_category():
    shot = bench.bare_shots()[0]
    article = (
        f"<b>{shot.source}</b> перевод"
        "<table><tr><td>формы</td><td>прошедшее время</td></tr></table>"
    )
    payload = _unit_answer(shot.source).split("===CARD===", 1)[1]
    scored = bench.score(replace(shot, text=f"{article}===CARD==={payload}"))

    assert scored.metrics["has_forms_table"] is True
    assert scored.metrics["forms_table_terms"] == ["прошедшее время"]

    packet = bench.review_packet("smoke", [scored], {scored.shot_id: scored})
    item = next(one for one in packet["items"] if one["fixture_id"] == scored.shot_id)

    assert "forms_table_terms" in item["categories"]
    assert item["actual"]["forms_table_terms"] == ["прошедшее время"]


def test_review_packet_carries_the_screen_counts_the_reviewer_reads_past():
    typo = bench.typo_shots()[0]
    screen = {"counts": {"tables_naming_terms": 3}, "quality_thresholds": {"gate": True}}

    packet = bench.review_packet("smoke", [typo], {typo.shot_id: typo}, screen)

    assert packet["screen"] == screen


def test_review_packet_lists_typo_click_and_raw_evidence():
    typo = bench.typo_shots()[0]
    payload = json.loads(_unit_answer(typo.source).split("===CARD===", 1)[1])
    payload["word_relation"] = "typo"
    payload["suggestion"] = typo.expected_suggestion
    typo = bench.score(
        replace(typo, text="analysis===CARD===" + json.dumps(payload)),
    )

    packet = bench.review_packet("smoke", [typo], {typo.shot_id: typo})

    assert packet["screen"] == {}
    assert packet["prompt_status"] == "unmeasured"
    assert packet["semantic_review_required"] is True
    typo_item = next(item for item in packet["items"] if item["fixture_id"] == typo.shot_id)
    assert typo_item["categories"] == ["typo"]
    assert typo_item["expected"]["word_relation"] == "typo"
    assert typo_item["actual"]["word_relation"] == "typo"
    # The correction is applied, so the card is expected to carry it and the
    # suggestion to be empty rather than repeating the word already carded.
    assert typo_item["expected"]["word"] == "receive"
    assert typo_item["expected"]["suggestion"] == ""
    assert typo_item["raw_evidence"]["answer"] == typo.text
    assert {item["fixture_id"] for item in packet["items"]} >= bench.CLICK_IDS


def test_complete_current_attempt_packet_is_pending_review_not_accepted():
    typo = bench.typo_shots()[0]
    current = {typo.shot_id: typo}
    current.update(
        {
            case.shot_id: bench.Shot(
                case.shot_id,
                "context",
                "en",
                case.label,
            )
            for case in bench.CLICK_CASES
        },
    )

    packet = bench.review_packet("smoke", [typo], current)

    assert packet["prompt_status"] == "pending_semantic_review"
    assert packet["semantic_review_required"] is True


def test_unavailable_click_sources_remain_failures_in_the_fixed_denominator():
    assert bench.context_shots({}) == []
    assert not bench.click_gate([])[f"at least {bench.MIN_CLICK_SUCCESS} successful click cases"]


def test_click_gate_allows_one_failure_but_each_success_is_fully_structural():
    rows = []
    for shot_id in sorted(bench.CLICK_IDS):
        shot = _shot(shot_id, expected_kind="unit")
        shot.kind = "context"
        shot.metrics = {
            "answered": True,
            "payload_valid": True,
            "actual_kind": "unit",
            "four_cards_ready": True,
            "context_example_exact": True,
            "context_surface_exact": True,
            "click_target_exact": True,
            "click_target_kind_exact": True,
        }
        rows.append(shot)

    assert all(bench.click_gate(rows).values())
    assert all(bench.click_gate(rows[:-1]).values())
    assert not all(bench.click_gate(rows[:-2]).values())
    rows[0].metrics["context_parts_highlighted"] = False
    assert all(bench.click_gate(rows).values())
    rows[0].metrics["context_surface_exact"] = False
    assert all(bench.click_gate(rows).values())
    rows[1].metrics["context_surface_exact"] = False
    assert not all(bench.click_gate(rows).values())


def test_markup_leaking_into_the_plain_example_is_not_reported_as_a_defect():
    shot = bench.Shot("bare-en-bank", "bare", "en", "bank", expected_kind="unit")
    shot.text = (
        "<b>bank</b> article===CARD==="
        '{"kind":"unit","word":"bank","word_relation":"same","suggestion":"",'
        '"meanings":[{"label":"","translations":["банк"],'
        '"examples":[{"text":"The <b>bank</b> opens.","translation":"Банк открывается.",'
        '"highlighted":"The <b>bank</b> opens."}]}],"segments":[]}'
    )

    scored = bench.score(shot)

    assert scored.metrics["raw_sentence_issues"] == []
    assert scored.metrics["payload_valid"] is True


def test_sense_labels_are_scored_by_what_a_bare_front_can_show():
    shot = bench.Shot("bare-en-bank", "bare", "en", "bank", expected_kind="unit")
    shot.text = (
        "<b>bank</b> article===CARD==="
        '{"kind":"unit","word":"bank","word_relation":"same","suggestion":"",'
        '"meanings":['
        '{"label":"money","translations":["банк"],'
        '"examples":[{"text":"The bank opens.","translation":"Банк открывается.",'
        '"highlighted":"The <b>bank</b> opens."}]},'
        '{"label":"финансовое учреждение","translations":["банк"],'
        '"examples":[{"text":"The bank closes.","translation":"Банк закрывается.",'
        '"highlighted":"The <b>bank</b> closes."}]},'
        '{"label":"river bank","translations":["берег","bank of a river"],'
        '"examples":[{"text":"We sat on the bank.","translation":"Мы сидели на берегу.",'
        '"highlighted":"We sat on the <b>bank</b>."}]},'
        '{"label":"","translations":["насыпь"],'
        '"examples":[{"text":"The bank was steep.","translation":"Насыпь была крутой.",'
        '"highlighted":"The <b>bank</b> was steep."}]}'
        '],"segments":[]}'
    )

    scored = bench.score(shot)

    assert [row["verdict"] for row in scored.metrics["sense_labels"]] == [
        "kept",
        "target_language",
        "repeats_translation",
        "absent",
    ]
    assert scored.metrics["sense_labels_offered"] == 3
    assert scored.metrics["sense_labels_kept"] == 1


def test_a_german_lookup_label_may_close_up_its_separated_spelling():
    shot = next(row for row in bench.text_shots() if row.shot_id == "text-de-6")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"infrage kommen","surface":"kommt ... in Frage","why":"verb"}]}'
    )

    scored = bench.score(shot)

    assert scored.metrics["expected_lookups_found"] == 1


def test_a_click_still_succeeds_when_the_answer_returns_component_segments():
    shot = _shot(sorted(bench.CLICK_IDS)[0], expected_kind="unit")
    shot.kind = "context"
    shot.metrics = {
        "answered": True,
        "payload_valid": True,
        "actual_kind": "unit",
        "four_cards_ready": True,
        "context_example_exact": True,
        "context_surface_exact": True,
        "context_segments_empty": False,
        "click_target_exact": True,
        "click_target_kind_exact": True,
    }

    assert bench.click_success(shot)


def test_a_transliterated_serbian_chip_counts_for_its_registered_unit():
    shot = next(row for row in bench.text_shots() if row.shot_id == "text-sr-7")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"играти се","surface":"се играју","why":"повратни глагол"}]}'
    )

    scored = bench.score(shot)

    assert scored.metrics["registered_units_found"] == 1
    assert scored.metrics["expected_lookups_found"] == 1


def test_a_function_click_survives_a_combination_which_swallowed_its_token():
    shot = bench.Shot(
        "text-en-1",
        "text",
        "en",
        "The book is on the table.",
        expected_kind="text",
        text=(
            "translation===CARD==="
            '{"kind":"text","combinations":['
            '{"label":"book on","surface":"book on","why":"optional"}]}'
        ),
    )
    scored = bench.score(shot)
    case = bench.CLICK_BY_ID["click-en-function"]

    selected = bench.find_segment(scored, case)

    assert selected is not None
    segment, segment_kind = selected
    assert (segment.label, segment_kind) == ("on", "standalone")


def test_combination_click_selects_the_exact_grouped_chip_and_kind():
    shot = bench.Shot(
        "text-en-0",
        "text",
        "en",
        "I gave up after ten minutes.",
        expected_kind="text",
        text=(
            "translation===CARD==="
            '{"kind":"text","combinations":['
            '{"label":"give up","surface":"gave up","why":"phrasal verb"}]}'
        ),
    )
    scored = bench.score(shot)
    case = bench.CLICK_BY_ID["click-en-combination"]

    selected = bench.find_segment(scored, case)

    assert selected is not None
    segment, segment_kind = selected
    # Found by the words it spans, and named by the answer — which is what a tap
    # submits, so the click fixture now measures the lemma road.
    assert (segment.label, segment.surface) == ("give up", "gave up")
    assert segment_kind == "combination"


def test_expression_gate_allows_one_failure_but_requires_exact_parts_and_context():
    rows = []
    for shot_id, lang, source, morphology, expression in bench.BARE_CASES:
        shot = bench.Shot(
            shot_id,
            "bare",
            lang,
            source,
            expects_morphology=morphology,
            expression=expression,
        )
        shot.metrics = {
            "answered": True,
            "payload_valid": True,
            "actual_kind": "unit",
            "four_cards_ready": True,
            "expression_parts": 2 if expression else 0,
            "expression_parts_exact": True,
            "expression_contexts_exact": True,
        }
        rows.append(shot)

    assert all(bench.expression_gate(rows).values())
    expression = next(row for row in rows if row.expression)
    expression.metrics["expression_parts_exact"] = False
    assert all(bench.expression_gate(rows).values())
    second = next(row for row in rows if row.expression and row is not expression)
    second.metrics["expression_contexts_exact"] = False
    assert not all(bench.expression_gate(rows).values())


def test_expression_gate_rejects_an_answer_missing_one_expected_component():
    shot = bench.Shot(
        "bare-en-give-up",
        "bare",
        "en",
        "give up",
        expression=True,
    )
    shot.text = (
        "analysis===CARD==="
        '{"kind":"unit","word":"give up","word_relation":"same",'
        '"suggestion":"","meanings":['
        '{"label":"","translations":["сдаться"],"examples":['
        '{"text":"Do not give up.","translation":"Не сдавайся.",'
        '"highlighted":"Do not <b>give up</b>.","gapped":"Do not ___."}]}],'
        '"segments":[{"surface":"give","why":"verb"}]}'
    )

    scored = bench.score(shot)

    assert scored.metrics["expression_parts"] == 1
    assert scored.metrics["expression_parts_exact"] is False
    assert not all(bench.expression_gate([scored]).values())


def test_expression_gate_preserves_case_in_the_exact_source_parts():
    shot = bench.Shot(
        "bare-de-rad",
        "bare",
        "de",
        "Rad fahren",
        expression=True,
    )
    shot.text = (
        "analysis===CARD==="
        '{"kind":"unit","word":"Rad fahren","word_relation":"same",'
        '"suggestion":"","meanings":['
        '{"label":"","translations":["ехать на велосипеде"],"examples":['
        '{"text":"Ich fahre gern Rad.","translation":"Я люблю ездить на велосипеде.",'
        '"highlighted":"Ich <b>fahre</b> gern <b>Rad</b>.",'
        '"gapped":"Ich ___ gern ___."}]}],'
        '"segments":[{"surface":"rad","why":"noun"},'
        '{"surface":"fahren","why":"verb"}]}'
    )

    scored = bench.score(shot)

    assert bench.normalize("rad") == bench.normalize("Rad")
    assert scored.metrics["expression_parts_exact"] is False
    assert not all(bench.expression_gate([scored]).values())


def test_an_omitted_fixed_part_costs_the_exact_boundary_but_not_the_unit():
    shot = next(row for row in bench.text_shots() if row.shot_id == "text-de-4")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"die Nase voll haben","surface":"die Nase voll","why":"verb"}]}'
    )

    scored = bench.score(shot)

    assert scored.metrics["registered_units_found"] == 1
    assert scored.metrics["registered_units_cardable"] == 0
    assert scored.metrics["registered_unit_matches"][0]["match"] == "partial boundary"
    assert scored.metrics["expected_found"] == 0
    # The label names the entry; only the surface proves the fixed part was found.
    assert scored.metrics["expected_lookups_found"] == 1


def test_registered_unit_gate_has_an_explicit_variable_experiencer_alternative():
    shot = next(row for row in bench.text_shots() if row.shot_id == "text-sr-8")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"činiti se","surface":"se ... čini","why":"verb"},'
        '{"label":"u redu","surface":"u redu","why":"phrase"}]}'
    )

    scored = bench.score(shot)

    assert scored.metrics["registered_units_found"] == 2
    assert scored.metrics["registered_unit_matches"][0]["match"] == ("accepted alternative")


def test_semantic_label_alone_does_not_pass_without_a_filled_combination_chip():
    shot = bench.Shot(
        "text-de-9",
        "text",
        "de",
        "Wir müssen uns auf das Wesentliche beschränken.",
        expected_groups=[["sich auf etwas beschränken"]],
        expected_kind="text",
    )
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"sich auf etwas beschränken","surface":"missing parts",'
        '"why":"verb"}]}'
    )

    scored = bench.score(shot)

    assert scored.metrics["registered_units_found"] == 0


def test_merged_neighbor_chip_counts_once_and_can_still_pass_aggregate_threshold():
    shot = next(row for row in bench.text_shots() if row.shot_id == "text-sr-8")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"činiti se u redu","surface":"mi se čini u redu",'
        '"why":"merged useful phrase"}]}'
    )

    scored = bench.score(shot)

    assert scored.metrics["registered_units_found"] == 1
    assert scored.metrics["expected_found"] == 0
    assert scored.metrics["registered_unit_misses"] == ["u redu"]
    assert scored.metrics["registered_merged_neighbor_chips"] == [
        {
            "chip": "mi se čini u redu",
            "contains": ["mi se čini", "u redu"],
        },
    ]

    counts = _passing_quality_counts()
    counts["registered_units"] = 20
    assert all(bench.quality_gates(counts, "full").values())


def test_a_clitic_the_label_names_is_taken_back_into_the_chip():
    shot = next(row for row in bench.text_shots() if row.shot_id == "text-de-1")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"sich freuen auf","surface":"freue ... auf","why":"Verb"}]}'
    )

    scored = bench.score(shot)

    assert scored.metrics["registered_units_cardable"] == 1
    assert scored.metrics["registered_unit_matches"][0]["chip"] == "freue mich auf"
    assert scored.metrics["registered_unit_matches"][0]["match"] == "exact"
    assert "mich" not in scored.metrics["missing"]


def test_a_chip_sharing_nothing_with_the_registered_unit_is_still_a_miss():
    shot = next(row for row in bench.text_shots() if row.shot_id == "text-sr-3")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"ни најмање","surface":"ни најмање","why":"прилог"}]}'
    )

    scored = bench.score(shot)

    assert scored.metrics["registered_units_found"] == 0
    assert scored.metrics["registered_unit_misses"] == ["се изненадио"]


def test_a_run_on_chip_drifting_by_more_than_one_word_is_a_miss():
    shot = next(row for row in bench.text_shots() if row.shot_id == "text-sr-8")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"činiti se","surface":"se čini da nešto nije","why":"глагол"}]}'
    )

    scored = bench.score(shot)

    assert "mi se čini" in scored.metrics["registered_unit_misses"]


def test_a_cyrillic_shot_cards_its_own_sentence_and_reports_the_target_language_one():
    """Both directions on one answer: the Bulgarian example becomes the card front, and
    the Russian one is counted as dropped instead of being carded."""
    shot = next(s for s in bench.cyrillic_shots() if s.shot_id == "cyrillic-bg-stol")
    payload = {
        "kind": "unit",
        "word": "стол",
        "word_relation": "same",
        "suggestion": "",
        "meanings": [
            {
                "label": "",
                "translations": ["стул"],
                "examples": [
                    {
                        "text": "Той седна на стола до прозореца.",
                        "translation": "Он сел на стул у окна.",
                        "highlighted": "Той седна на <b>стола</b> до прозореца.",
                        "gapped": "Той седна на ___ до прозореца.",
                    },
                    {
                        "text": "Он сел на стол у окна, где мы сидели вчера.",
                        "translation": "Он сел на стул у окна.",
                        "highlighted": "Он сел на <b>стол</b> у окна, где мы сидели вчера.",
                        "gapped": "Он сел на ___ у окна, где мы сидели вчера.",
                    },
                ],
            },
        ],
        "segments": [],
    }
    answer = "<b>стол</b> — стул===CARD===" + json.dumps(payload, ensure_ascii=False)

    scored = bench.score(replace(shot, text=answer))

    assert scored.metrics["actual_kind"] == "unit"
    assert scored.metrics["meanings_valid"] is True
    assert scored.metrics["card_fronts"][0] == "стол"
    # The card front is the Bulgarian sentence; the Russian one never reaches a card.
    assert "Той седна" in " ".join(scored.metrics["card_fronts"])
    assert [item["example"] for item in scored.metrics["examples_with_foreign_letters"]] == [1]


def _reverse_answer(read_as: str, *equivalents: tuple[str, str, str], verdict: str = "word") -> str:
    return json.dumps(
        {
            "verdict": verdict,
            "read_as": read_as,
            "equivalents": [
                {"word": word, "example": example, "form": form}
                for word, example, form in equivalents
            ],
        },
        ensure_ascii=False,
    )


def _reverse_shot(shot_id: str, text: str) -> bench.Shot:
    shot = next(shot for shot in bench.reverse_shots() if shot.shot_id == shot_id)
    return bench.score(replace(shot, text=text, answered_by="provider", t_total=1.0))


def test_the_reverse_manifest_is_frozen_and_asks_the_production_prompts():
    reverse = bench.reverse_shots()
    offers = bench.offer_shots()

    assert len(reverse) == bench.REVERSE_FIXTURES
    assert len(offers) == 2 * bench.OFFER_FIXTURES
    assert len({shot.shot_id for shot in (*reverse, *offers)}) == len(reverse) + len(offers)
    stol = next(shot for shot in reverse if shot.shot_id == "reverse-de-stol")
    assert bench.prompt_for(stol).startswith(
        "You are a bilingual dictionary from Russian into Deutsch"
    )
    judgement, article = offers[:2]
    assert '"used": true or false' in bench.prompt_for(judgement)
    # What the submit box sends for one typed word: the selected-unit article.
    assert "Make a card for this selected unit" in bench.prompt_for(article)


def test_a_reverse_answer_is_scored_by_what_the_card_gets():
    shot = _reverse_shot(
        "reverse-de-stoly",
        _reverse_answer(
            "стол",
            ("Tisch", "Die Tische sind neu.", "Tische"),
            ("Tafel", "Er kauft einen Tisch.", "Tafel"),
        ),
    )

    assert shot.metrics["usable"] is True
    assert shot.metrics["verdict_expected"] is True
    assert shot.metrics["read_as_expected"] is True
    assert shot.metrics["first_expected"] is True
    assert shot.metrics["examples_kept"] == 1
    assert shot.metrics["example_drops"] == [
        {"word": "Tafel", "example": "Er kauft einen Tisch.", "form": "Tafel", "reason": "form"},
    ]


def test_a_serbian_equivalent_counts_in_either_script():
    for answer in (
        _reverse_answer("окно", ("prozor", "Otvori prozor, molim te.", "prozor")),
        _reverse_answer("окно", ("прозор", "Отвори прозор, молим те.", "прозор")),
    ):
        shot = _reverse_shot("reverse-sr-okno", answer)

        assert shot.metrics["first_expected"] is True
        assert shot.metrics["read_as_expected"] is None


def test_a_wrong_reading_and_a_wrong_verdict_are_reported():
    misread = _reverse_shot("reverse-en-sotl", _reverse_answer("сот", ("honeycomb", "", "")))
    refused = _reverse_shot("reverse-en-stol", _reverse_answer("", verdict="not_a_word"))

    assert misread.metrics["read_as_expected"] is False
    assert misread.metrics["first_expected"] is False
    assert misread.metrics["example_drops"][0]["reason"] == "missing"
    assert refused.metrics["usable"] is True
    assert refused.metrics["verdict_expected"] is False


def test_a_refusal_completes_and_an_answer_with_no_usable_word_is_asked_again():
    refused = _reverse_shot("reverse-en-fyvapr", _reverse_answer("", verdict="not_a_word"))
    empty = _reverse_shot("reverse-en-stol", _reverse_answer("стол", ("стол", "", "")))

    assert bench.complete(refused) is True
    assert bench.complete(empty) is False
    assert empty.metrics["usable"] is False


def _offer_rows(
    *, used: bool, headword: str = "", relation: str = "same", second: bool | None = None
):
    rows: dict[str, bench.Shot] = {}
    judgement = bench.Shot(bench.offer_id("gorod"), bench.OFFER_KIND, "sr", "город")
    judgement.text = json.dumps({"used": used, "where": ""})
    rows[judgement.shot_id] = bench.score(judgement)
    if headword:
        payload = {
            "kind": "unit",
            "word": headword,
            "word_relation": relation,
            "suggestion": "",
            "meanings": [
                {
                    "label": "",
                    "translations": ["город"],
                    "examples": [
                        {
                            "highlighted": f"Овај <b>{headword}</b> је велик.",
                            "translation": "Этот город большой.",
                        },
                    ],
                },
            ],
            "segments": [],
        }
        article = bench.Shot(
            bench.offer_article_id("gorod"),
            bench.OFFER_ARTICLE_KIND,
            "sr",
            "город",
            expected_kind="unit",
        )
        article.text = f"<b>{headword}</b>===CARD===" + json.dumps(payload, ensure_ascii=False)
        rows[article.shot_id] = bench.score(article)
    if second is not None:
        correction = bench.Shot(
            bench.offer_correction_id("gorod"), bench.OFFER_CORRECTION_KIND, "sr", headword
        )
        correction.text = json.dumps({"used": second, "where": ""})
        rows[correction.shot_id] = bench.score(correction)
    return rows


def test_the_offer_follows_only_a_refusal_that_stands_as_production_decides_it():
    assert bench.offer_outcome({}, "gorod") == "unmeasured"
    assert bench.offer_outcome(_offer_rows(used=True), "gorod") == "accepted"
    assert bench.offer_outcome(_offer_rows(used=False), "gorod") == "offered"
    assert bench.offer_outcome(
        _offer_rows(used=False, headword="град", relation="typo"), "gorod"
    ) == ("unmeasured")
    corrected = _offer_rows(used=False, headword="град", relation="typo", second=True)
    assert bench.offer_outcome(corrected, "gorod") == "corrected"
    still_refused = _offer_rows(used=False, headword="град", relation="typo", second=False)
    assert bench.offer_outcome(still_refused, "gorod") == "offered"


def test_the_second_judgement_is_asked_only_of_a_correction_to_a_refused_word():
    corrected = _offer_rows(used=False, headword="град", relation="typo")
    accepted = _offer_rows(used=True, headword="град", relation="typo")

    shots = bench.offer_correction_shots(corrected)

    assert [(shot.shot_id, shot.source) for shot in shots] == [
        (bench.offer_correction_id("gorod"), "град"),
    ]
    assert bench.prompt_for(shots[0]).count('"град"') == 1
    assert bench.offer_correction_shots(accepted) == []


def test_the_reverse_packet_carries_every_fixture_and_every_offer():
    shot = _reverse_shot(
        "reverse-en-stol",
        _reverse_answer("стол", ("table", "The table is round.", "table"), ("desk", "", "")),
    )

    packet = bench.reverse_review_packet({shot.shot_id: shot})

    assert packet["prompt_status"] == "unmeasured"
    assert packet["semantic_review_required"] is True
    assert len(packet["items"]) == bench.REVERSE_FIXTURES + bench.OFFER_FIXTURES
    item = next(item for item in packet["items"] if item["fixture_id"] == shot.shot_id)
    assert item["categories"] == ["example_dropped", "reverse"]
    assert item["actual"]["equivalents"] == [
        {"word": "table", "example": "The table is round."},
        {"word": "desk", "example": ""},
    ]
    assert item["expected"]["must_hold"]
    missing = next(item for item in packet["items"] if item["fixture_id"] == "reverse-de-stol")
    assert missing["categories"] == ["provider_miss"]
    offer = next(item for item in packet["items"] if item["fixture_id"] == bench.offer_id("gorod"))
    assert offer["actual"]["outcome"] == "unmeasured"


def test_a_directory_of_reverse_answers_is_screened_without_the_tier_screen(tmp_path, capsys):
    out = tmp_path / "bench"
    shot = _reverse_shot(
        "reverse-en-stol", _reverse_answer("стол", ("table", "The table is round.", "table"))
    )
    shot.prompt_hash = bench.prompt_fingerprint(shot)
    bench.append(out, shot)

    try:
        bench.report(out, "smoke")
    except SystemExit as exc:
        failure = str(exc)
    else:
        failure = ""

    printed = capsys.readouterr().out
    assert "REVERSE LOOKUP" in printed
    assert "TIER" not in printed
    assert failure.startswith("benchmark failed — reverse lookup: usable reverse answers")
    packet = json.loads((out / "review-packet-reverse.json").read_text(encoding="utf-8"))
    assert any(item["fixture_id"] == shot.shot_id for item in packet["items"])


def test_a_verdict_that_leaves_the_reader_on_the_right_word_counts_as_expected():
    handed_over = _reverse_shot("reverse-sr-moya", _reverse_answer("", verdict="not_a_word"))
    misread = _reverse_shot(
        "reverse-sr-yedan", _reverse_answer("один", ("jedan", "Imam jedan auto.", "jedan"))
    )

    assert handed_over.metrics["verdict_expected"] is True
    assert misread.metrics["verdict_expected"] is False


def test_a_noun_headword_its_own_sentence_capitalises_is_reported():
    lowered = _reverse_shot(
        "reverse-de-stol",
        _reverse_answer("стол", ("tisch", "Das Buch liegt auf dem Tisch.", "Tisch")),
    )
    sentence_start = _reverse_shot(
        "reverse-en-stol",
        _reverse_answer("стол", ("table", "Table manners matter.", "Table")),
    )

    assert lowered.metrics["lowercased_headwords"] == ["tisch"]
    assert sentence_start.metrics["lowercased_headwords"] == []


def test_a_reverse_sentence_is_scored_by_its_translation():
    answer = json.dumps(
        {
            "verdict": "sentence",
            "read_as": "",
            "equivalents": [],
            "translation": "Da li kasnimo na voz?",
        },
        ensure_ascii=False,
    )
    shot = _reverse_shot("reverse-sr-ne-opazdyvaem", answer)
    untranslated = _reverse_shot(
        "reverse-sr-ne-opazdyvaem", answer.replace("Da li kasnimo na voz?", "")
    )

    assert shot.metrics["verdict_expected"] is True
    assert shot.metrics["translation"] == "Da li kasnimo na voz?"
    assert untranslated.metrics["usable"] is False


def test_typed_fixtures_ask_for_the_language_and_chips_do_not():
    typed = next(shot for shot in bench.initial_jobs_for_tier("full") if shot.kind == "bare")
    chip = bench.Shot("click-x", "context", "de", "steht auf", context="Er steht auf.")

    assert "submission_language" in bench.prompt_for(typed)
    assert "submission_language" not in bench.prompt_for(chip)


def test_a_language_answer_is_read_against_its_tab_and_target():
    shots = {shot.shot_id: shot for shot in bench.language_shots()}
    german = shots["language-en-umziehen-sentence"]
    serbian = shots["language-en-hvala-sr"]
    answer = '<b>x</b>\n===CARD===\n{"submission": "x", "submission_language": "%s", "kind": "text", "combinations": []}'

    assert len(shots) == len(bench.LANGUAGE_CASES)
    assert "IN Serbian" in bench.prompt_for(serbian)
    assert bench.score(replace(german, text=answer % "de")).metrics["submission_language"] == "de"
    assert (
        bench.score(replace(serbian, text=answer % "sr")).metrics["submission_language"] == "target"
    )
    assert bench.complete(bench.score(replace(german, text=answer % "en")))
    assert not bench.complete(bench.score(replace(german, text="<b>no card</b>")))


RECORDED_COMBINATIONS = json.loads(
    (Path(__file__).parent / "data" / "whole_text_combinations_recorded.json").read_text(
        encoding="utf-8",
    ),
)


@pytest.mark.parametrize(
    "recorded",
    [*RECORDED_COMBINATIONS["whole_text"], *RECORDED_COMBINATIONS["leaves_a_word"]],
    ids=lambda recorded: f"{recorded['recorded_in']}:{recorded['shot_id']}:{recorded['chip']}",
)
def test_a_recorded_text_answer_reads_contexts_exact_whatever_its_combination_spans(recorded):
    shot = bench.Shot(
        recorded["shot_id"],
        "verdict",
        recorded["lang"],
        recorded["submitted"],
        expected_kind="text",
        text=recorded["answer"],
    )

    assert bench.score(shot).metrics["contexts_exact"] is True


def test_a_whole_text_chip_is_asked_exactly_as_a_bare_lookup_of_its_wording():
    for shot in bench.whole_text_chip_shots():
        case = bench.WHOLE_TEXT_CHIP_BY_ID[shot.shot_id]

        # The fixture carries the whole text its chip came from, and the endpoint's own
        # decision is what leaves it no context.
        assert case.carried != case.label
        assert unit_context(case.carried, case.label, bench.LANGUAGES[shot.lang]) == ""
        assert shot.context == ""
        assert bench.prompt_for(shot) == build_prompt(
            bench.LANGUAGES[shot.lang],
            case.label,
            bench.TARGET_NAME,
            unit_intent=True,
        )


def test_the_chip_named_in_latin_under_cyrillic_text_is_asked_the_measured_prompt():
    serbian = bench.LANGUAGES["sr"]
    measured = next(
        shot for shot in bench.whole_text_chip_shots() if shot.shot_id == "whole-chip-sr-laku-noc"
    )

    asked = build_prompt(
        serbian,
        "laku noć",
        bench.TARGET_NAME,
        context=unit_context("Лаку ноћ!", "laku noć", serbian),
        unit_intent=True,
    )

    assert asked == bench.prompt_for(measured)


RECORDED_TYPED = json.loads(
    (Path(__file__).parent / "data" / "typed_verdicts_recorded.json").read_text(encoding="utf-8"),
)
_HAPPY_BIRTHDAY = next(
    answer
    for answer in json.loads(
        (Path(__file__).parent / "data" / "headword_punctuation_recorded.json").read_text(
            encoding="utf-8",
        ),
    )["answers"]
    if answer["shot_id"] == "formula-en-happy-birthday"
)


def _completed(recorded: dict) -> str:
    return recorded["answer"]


def _typed(shot_id: str) -> bench.Shot:
    return next(shot for shot in bench.typed_verdict_shots() if shot.shot_id == shot_id)


@pytest.mark.parametrize(
    "recorded",
    RECORDED_TYPED["answers"],
    ids=[answer["shot_id"] for answer in RECORDED_TYPED["answers"]],
)
def test_a_recorded_answer_to_a_typed_formula_is_scored_against_the_unit_it_should_be(recorded):
    shot = replace(_typed(recorded["shot_id"]), text=_completed(recorded))

    metrics = bench.score(shot).metrics

    assert shot.source == recorded["submitted"]
    assert metrics["payload_valid"] is True
    assert metrics["verdict_outcome"] == (
        "correct" if metrics["actual_kind"] == "unit" else "hard_error"
    )


def test_a_guard_is_scored_right_only_on_the_text_branch():
    guard = _typed("guard-en-keys")

    as_text = bench.score(replace(guard, text=_text_answer())).metrics
    as_unit = bench.score(replace(guard, text=_unit_answer("lose my keys"))).metrics

    assert (as_text["verdict_outcome"], as_unit["verdict_outcome"]) == ("correct", "hard_error")


def _alphabet(text: str) -> str:
    (alphabet,) = {unicodedata.name(char).split()[0] for char in text if char.isalpha()}
    return alphabet


def test_every_typed_class_is_instantiated_in_every_language():
    by_class: dict[str, dict[str, list[bench.TypedVerdictCase]]] = {}
    for case in bench.TYPED_VERDICT_CASES:
        by_class.setdefault(case.klass, {}).setdefault(case.lang, []).append(case)

    assert {lang: len(rows) for lang, rows in by_class["formula"].items()} == {
        "de": 7,
        "en": 5,
        "sr": 4,
    }
    assert all(len(rows) >= 2 for rows in by_class["guard"].values())
    for klass in ("guard", "expression", "chunk", "kept", "free", "inner", "comma"):
        assert set(by_class[klass]) == {"de", "en", "sr"}
    # Each copied mark the instruction names reaches the answer at least once.
    punctuated = [
        case.typed
        for case in bench.TYPED_VERDICT_CASES
        if case.klass not in {"unpunctuated", "free", "inner", "comma"}
    ]
    assert all(any(text.endswith(mark) for text in punctuated) for mark in ("!", "?", ".", ","))
    assert any(text.startswith(("„", '"')) for text in punctuated)
    assert all(
        case.typed.endswith(("!", "?")) for rows in by_class["guard"].values() for case in rows
    )
    # A chunk is copied with each mark, and a formula keeps each of its own.
    chunks = [case.typed for rows in by_class["chunk"].values() for case in rows]
    assert all(any(text.endswith(mark) for text in chunks) for mark in ("!", ".", ","))
    kept = [case.typed for rows in by_class["kept"].values() for case in rows]
    assert all(any(text.endswith(mark) for text in kept) for mark in ("!", "?"))
    # A free combination in each language, and a list of two words.
    assert any(", " in case.typed for rows in by_class["free"].values() for case in rows)
    # A formula's own comma, with and without a mark copied after it, in both of
    # Serbian's alphabets; and clauses and free combinations a comma runs through.
    inner = [case.typed for rows in by_class["inner"].values() for case in rows]
    assert any(text.endswith(".") for text in inner)
    assert any(text[-1].isalpha() for text in inner)
    assert any(text.count(", ") > 1 for text in inner)
    for klass in ("inner", "comma"):
        scripts = {_alphabet(case.typed) for case in by_class[klass]["sr"]}
        assert scripts == {"LATIN", "CYRILLIC"}
    assert all(
        bench.has_word_comma(case.typed)
        for klass in ("inner", "comma")
        for rows in by_class[klass].values()
        for case in rows
    )
    assert {
        case.shot_id: case.expected_kind
        for case in bench.TYPED_VERDICT_CASES
        if case.expected_kind == "text"
    } == {
        case.shot_id: "text"
        for klass in ("guard", "free", "comma")
        for rows in by_class[klass].values()
        for case in rows
    }


@pytest.mark.parametrize(
    ("shot_id", "expected"),
    [
        ("kept-de-na-und", "kept"),
        ("chunk-en-out-of-the-blue", "dropped"),
        ("expression-en-other-hand", "dropped"),
        ("formula-de-gern-geschehen", "dropped"),
        ("formula-de-bis-gleich", ""),
        ("formula-de-vielen-dank", ""),
        ("guard-en-keys", ""),
        ("unpunctuated-de-bis-gleich", ""),
    ],
)
def test_a_headword_is_expected_to_keep_only_a_mark_that_is_its_chunk_s_own(shot_id, expected):
    assert bench.TYPED_BY_ID[shot_id].headword_mark == expected


@pytest.mark.parametrize(
    ("typed", "mark"),
    [("„Vielen Dank!“", "!"), ('"Happy birthday!"', "!"), ("Na und?", "?"), ("Bis gleich", "")],
)
def test_a_closing_mark_is_read_past_the_quotation_marks_around_it(typed, mark):
    assert bench.closing_mark(typed) == mark


def test_a_recorded_headword_is_scored_by_the_mark_it_kept():
    recorded = {answer["shot_id"]: _completed(answer) for answer in RECORDED_TYPED["answers"]}
    kept = bench.score(
        replace(_typed("kept-en-happy-birthday"), text=_HAPPY_BIRTHDAY["answer"]),
    )
    dropped = bench.score(
        replace(_typed("formula-de-gute-nacht"), text=recorded["formula-de-gute-nacht"])
    )
    as_text = bench.score(
        replace(_typed("formula-de-bis-gleich"), text=recorded["formula-de-bis-gleich"])
    )
    quoted = bench.score(
        replace(_typed("formula-de-vielen-dank"), text=_unit_answer("„Vielen Dank!“"))
    )

    assert (kept.payload["word"], bench.headword_mark(kept)) == ("Happy birthday!", "kept")
    assert kept.metrics["four_cards_ready"] is True
    assert (dropped.payload["word"], bench.headword_mark(dropped)) == ("Gute Nacht", "dropped")
    assert bench.headword_mark(as_text) == ""
    assert [bench.headword_quoted(row) for row in (kept, dropped, as_text, quoted)] == [
        False,
        False,
        False,
        True,
    ]


RECORDED_INNER_COMMA = json.loads(
    (Path(__file__).parent / "data" / "inner_comma_recorded.json").read_text(encoding="utf-8"),
)


def test_a_recorded_formula_s_comma_is_scored_as_kept_and_carded():
    recorded = next(
        answer
        for answer in RECORDED_INNER_COMMA["carded_with_their_comma"]
        if answer["shot_id"] == "inner-en-no-thanks"
    )
    kept = bench.score(replace(_typed("inner-en-no-thanks"), text=recorded["answer"]))
    dropped = bench.score(
        replace(_typed("inner-de-danke-gleichfalls"), text=_unit_answer("gleichfalls")),
    )
    guard = bench.score(replace(_typed("comma-de-helles-zimmer"), text=_text_answer()))

    assert (kept.metrics["verdict_outcome"], kept.metrics["four_cards_ready"]) == ("correct", True)
    assert [bench.headword_comma(row) for row in (kept, dropped, guard)] == ["kept", "dropped", ""]


def test_a_free_combination_with_a_comma_carded_as_a_unit_is_a_hard_error():
    """A comma decides no branch, so the card it now builds is the answer's misjudgement."""
    (recorded,) = RECORDED_INNER_COMMA["free_combination_as_a_unit"]

    metrics = bench.score(replace(_typed(recorded["shot_id"]), text=recorded["answer"])).metrics

    assert (metrics["verdict_outcome"], metrics["four_cards_ready"]) == ("hard_error", True)


@pytest.mark.parametrize(
    ("klass", "typed"),
    [
        ("kept", "Na und."),
        ("kept", "Na und"),
        ("free", "gave up far too easily!"),
        ("inner", "Nein danke."),
        ("comma", "Nein ich habe keine Zeit."),
    ],
)
def test_a_new_class_s_fixture_must_carry_the_punctuation_it_names(monkeypatch, klass, typed):
    stray = bench.TypedVerdictCase(f"{klass}-de-stray", "de", typed, klass)
    monkeypatch.setattr(bench, "TYPED_VERDICT_CASES", (*bench.TYPED_VERDICT_CASES, stray))

    with pytest.raises(RuntimeError, match=f"{klass}-de-stray does not carry the punctuation"):
        bench.typed_verdict_shots()


def test_a_formula_without_punctuation_must_be_a_measured_formula_s_own_wording(monkeypatch):
    stray = bench.TypedVerdictCase(
        "unpunctuated-de-guten-abend", "de", "Guten Abend", "unpunctuated"
    )
    monkeypatch.setattr(bench, "TYPED_VERDICT_CASES", (*bench.TYPED_VERDICT_CASES, stray))

    with pytest.raises(RuntimeError, match="unpunctuated-de-guten-abend is no punctuated formula"):
        bench.typed_verdict_shots()


def test_a_fixture_must_carry_the_punctuation_its_class_names(monkeypatch):
    bare = bench.TypedVerdictCase("formula-de-guten-abend", "de", "Guten Abend", "formula")
    monkeypatch.setattr(bench, "TYPED_VERDICT_CASES", (*bench.TYPED_VERDICT_CASES, bare))

    with pytest.raises(RuntimeError, match="formula-de-guten-abend does not carry the punctuation"):
        bench.typed_verdict_shots()


def test_a_typed_verdict_is_asked_exactly_as_typed_with_the_branch_left_to_the_answer():
    for shot in bench.typed_verdict_shots():
        prompt = bench.prompt_for(shot)

        assert prompt == build_prompt(
            bench.LANGUAGES[shot.lang],
            shot.source,
            bench.TARGET_NAME,
            typed=True,
        )
        assert f'Analyse this submitted text: "{shot.source}"' in prompt


def test_the_extras_are_asked_on_demand_and_sit_outside_every_tier():
    judgements = {shot.shot_id for shot in bench.whole_text_judgement_shots()}
    extras = bench.WHOLE_TEXT_CHIP_IDS | bench.TYPED_IDS | judgements

    for tier in bench.TIER_NAMES:
        assert not extras & {shot.shot_id for shot in bench.initial_jobs_for_tier(tier)}
    assert not extras & bench.CLICK_IDS
    assert bench.click_jobs({}, []) == []
    chosen = bench.click_jobs({}, ["whole-chip-de-bis-gleich"])
    assert [shot.shot_id for shot in chosen] == ["whole-chip-de-bis-gleich"]
    with pytest.raises(SystemExit, match="unknown click ids: formula-de-bis-gleich"):
        bench.click_jobs({}, ["formula-de-bis-gleich"])
    assert {shot.shot_id for shot in bench.typed_jobs([])} == bench.TYPED_IDS
    assert [shot.shot_id for shot in bench.typed_jobs(["guard-en-keys"])] == ["guard-en-keys"]
    with pytest.raises(SystemExit, match="unknown typed ids: whole-chip-de-bis-gleich"):
        bench.typed_jobs(["whole-chip-de-bis-gleich"])


def _recorded_whole_text_answer() -> str:
    recorded = json.loads(
        (Path(__file__).parent / "data" / "bis_gleich_recorded.json").read_text(encoding="utf-8"),
    )
    return f"<b>bis gleich</b>\n===CARD===\n{recorded['answers'][0]['payload']}"


def _record(out: Path, *shots: bench.Shot) -> None:
    for shot in shots:
        shot.prompt_hash = bench.prompt_fingerprint(shot)
        shot.answered_by = "pool-model"
        bench.append(out, bench.score(shot))


def test_a_directory_of_whole_text_chips_is_screened_without_the_tier_screen(tmp_path, capsys):
    out = tmp_path / "bench"
    chip = next(
        shot for shot in bench.whole_text_chip_shots() if shot.shot_id == "whole-chip-de-bis-gleich"
    )
    chip.text = _recorded_whole_text_answer()
    silent = next(
        shot for shot in bench.whole_text_chip_shots() if shot.shot_id == "whole-chip-en-good-night"
    )
    silent.error = "TimeoutError: no provider answered"
    _record(out, chip, silent)

    bench.report(out, "smoke")

    printed = capsys.readouterr().out
    assert "WHOLE-TEXT CHIPS" in printed
    assert "TIER" not in printed
    assert "TYPED VERDICTS" not in printed
    assert "pool-model 1" in printed
    assert "recorded fixtures             2/2" in printed
    unasked = len(bench.WHOLE_TEXT_CHIP_IDS) - 2
    assert f"fixtures never asked here     {unasked} of {unasked + 2}" in printed
    assert "whole-chip-sr-laku-noc" not in printed
    packet = json.loads((out / "review-packet-whole-text.json").read_text(encoding="utf-8"))
    items = {item["fixture_id"]: item for item in packet["items"]}
    # A chip this directory never asked is not measured here, so it is not listed.
    assert set(items) == {"whole-chip-de-bis-gleich", "whole-chip-en-good-night"}
    assert packet["prompt_status"] == "pending_semantic_review"
    carded = items["whole-chip-de-bis-gleich"]
    assert carded["expected"]["carried_context"] == "Bis gleich!"
    assert carded["actual"]["carded"] is True
    assert carded["input"]["context"] == ""
    assert items["whole-chip-en-good-night"]["categories"] == ["provider_miss", "whole_text_chip"]


def test_a_whole_text_chip_s_judgement_is_asked_by_id_and_screened_beside_its_card(
    tmp_path,
    capsys,
):
    out = tmp_path / "bench"
    recorded = next(
        answer
        for answer in RECORDED_INNER_COMMA["carded_with_their_comma"]
        if answer["shot_id"] == "whole-chip-en-no-thanks"
    )
    (judgement,) = [
        answer
        for answer in RECORDED_INNER_COMMA["chip_judgements"]
        if answer["shot_id"] == "attestation-whole-chip-en-no-thanks"
    ]
    (chip, judge) = bench.click_jobs(
        {},
        ["whole-chip-en-no-thanks", "attestation-whole-chip-en-no-thanks"],
    )
    assert bench.prompt_for(judge) == build_attestation_prompt(bench.LANGUAGES["en"], "no, thanks")
    _record(out, replace(chip, text=recorded["answer"]), replace(judge, text=judgement["answer"]))

    bench.report(out, "smoke")

    printed = capsys.readouterr().out
    assert "TIER" not in printed
    assert "judged used                   1/1" in printed
    assert "headword 'no, thanks'" in printed
    packet = json.loads((out / "review-packet-whole-text.json").read_text(encoding="utf-8"))
    (item,) = packet["items"]
    assert item["actual"]["carded"] is True
    assert item["actual"]["judgement"]["used"] is True
    assert item["actual"]["judgement"]["answer"] == judgement["answer"]


def test_a_directory_of_typed_verdicts_is_screened_against_each_class_s_branch(tmp_path, capsys):
    out = tmp_path / "bench"
    recorded = {answer["shot_id"]: _completed(answer) for answer in RECORDED_TYPED["answers"]}
    as_text = replace(_typed("formula-de-bis-gleich"), text=recorded["formula-de-bis-gleich"])
    as_unit = replace(_typed("formula-de-gute-nacht"), text=recorded["formula-de-gute-nacht"])
    guard = replace(_typed("guard-en-keys"), text=_text_answer())
    # A unit answer whose only example is the formula alone, so no card front has a word
    # beside its blank.
    unusable = replace(
        _typed("formula-de-glueckwunsch"),
        text=_completed(RECORDED_TYPED["unusable"][0]),
    )
    kept = replace(_typed("kept-en-happy-birthday"), text=_HAPPY_BIRTHDAY["answer"])
    _record(out, as_text, as_unit, guard, unusable, kept)

    bench.report(out, "smoke")

    printed = capsys.readouterr().out
    assert "TYPED VERDICTS" in printed
    assert "TIER" not in printed
    assert "WHOLE-TEXT CHIPS" not in printed
    assert "pool-model 5" in printed
    assert "conventional formula with its punctuation → unit" in printed
    assert "1/3  (1 unusable)" in printed
    # Only the classes and fixtures this directory asked are screened.
    assert "fixed expression with a copied comma or full stop" not in printed
    assert "Laku noć!" not in printed
    assert "formula whose closing mark is part of it → unit" in printed
    assert "WRONG Bis gleich!" in printed
    assert "UNUSABLE Herzlichen Glückwunsch!" in printed
    assert "payload kind 'unit', headword 'Herzlichen Glückwunsch'" in printed
    assert "ok    Gute Nacht!" in printed
    assert "headword 'Gute Nacht' (mark dropped), carded True" in printed
    assert "headword 'Happy birthday!' (mark kept), carded True" in printed
    assert "ok    I lost my keys again!" in printed
    assert "the chunk's own mark kept                    1/1 headwords, 1 fixtures" in printed
    assert "a copied mark dropped                        0/0 headwords, 0 fixtures" in printed
    assert "quotation marks kept in a headword           0" in printed
    packet = json.loads((out / "review-packet-typed.json").read_text(encoding="utf-8"))
    items = {item["fixture_id"]: item for item in packet["items"]}
    assert set(items) == {shot.shot_id for shot in (as_text, as_unit, guard, unusable, kept)}
    assert packet["prompt_status"] == "pending_semantic_review"
    wrong = items["formula-de-bis-gleich"]
    assert wrong["categories"] == ["typed_verdict", "wrong_branch"]
    assert wrong["expected"]["kind"] == "unit"
    assert wrong["actual"]["kind"] == "text"
    assert wrong["actual"]["chips"] == [
        {"chip": "bis gleich", "bare": True},
        {"chip": "Bis", "bare": False},
        {"chip": "gleich", "bare": False},
    ]
    assert items["formula-de-gute-nacht"]["categories"] == ["typed_verdict"]
    assert items["formula-de-gute-nacht"]["actual"]["carded"] is True
    assert items["guard-en-keys"]["expected"]["kind"] == "text"
    assert items["guard-en-keys"]["categories"] == ["typed_verdict"]
    assert items["formula-de-glueckwunsch"]["categories"] == ["typed_verdict", "unusable"]
    assert items["formula-de-glueckwunsch"]["actual"]["payload_kind"] == "unit"
    assert items["kept-en-happy-birthday"]["expected"]["headword_mark"] == "kept"
    assert items["kept-en-happy-birthday"]["actual"]["headword_mark"] == "kept"
    assert items["formula-de-gute-nacht"]["expected"]["headword_mark"] == "either"
    assert items["formula-de-gute-nacht"]["actual"]["headword_mark"] == "dropped"
    assert "headword_mark" not in items["guard-en-keys"]["expected"]


def test_a_directory_of_inner_commas_is_screened_for_the_comma_each_headword_kept(
    tmp_path,
    capsys,
):
    out = tmp_path / "bench"
    recorded = {
        answer["shot_id"]: answer["answer"]
        for answer in RECORDED_INNER_COMMA["carded_with_their_comma"]
    }
    kept = replace(_typed("inner-en-no-thanks"), text=recorded["inner-en-no-thanks"])
    dropped = replace(_typed("inner-de-danke-gleichfalls"), text=_unit_answer("gleichfalls"))
    _record(out, kept, dropped)

    bench.report(out, "smoke")

    printed = capsys.readouterr().out
    assert "formula whose own wording has a comma between its words → unit 2/2" in printed
    assert "a comma between its words kept               1/2 headwords, 2 fixtures" in printed
    packet = json.loads((out / "review-packet-typed.json").read_text(encoding="utf-8"))
    items = {item["fixture_id"]: item for item in packet["items"]}
    assert set(items) == {"inner-en-no-thanks", "inner-de-danke-gleichfalls"}
    assert items["inner-en-no-thanks"]["expected"]["headword_comma"] == "kept"
    assert items["inner-en-no-thanks"]["actual"]["headword_comma"] == "kept"
    assert items["inner-de-danke-gleichfalls"]["actual"]["headword_comma"] == "dropped"


def test_a_typed_run_that_stopped_early_counts_the_fixtures_it_never_asked(tmp_path, capsys):
    out = tmp_path / "bench"
    asked = [shot for shot in bench.typed_verdict_shots() if shot.shot_id.startswith("inner-")][:3]
    for shot in asked:
        shot.text = _unit_answer(shot.source)
    _record(out, *asked)

    bench.report(out, "smoke")

    printed = capsys.readouterr().out
    assert "recorded fixtures             3/3" in printed
    total = len(bench.TYPED_IDS)
    assert f"fixtures never asked here     {total - 3} of {total}" in printed


def test_the_first_typed_formulas_recorded_without_a_branch_stay_outside_the_tier_screen(
    tmp_path,
    capsys,
):
    out = tmp_path / "bench"
    first = replace(
        _typed("formula-de-bis-gleich"),
        expected_kind=None,
        text=RECORDED_TYPED["answers"][0]["answer"],
    )
    _record(out, first)

    bench.report(out, "smoke")

    printed = capsys.readouterr().out
    assert "TYPED VERDICTS" in printed
    assert "TIER" not in printed
    assert "recorded fixtures             0/1" in printed


def _follow_up_texts(case: "bench.FollowUpCase") -> tuple[str, str]:
    entry = bench.follow_up_entries()[case.entry]
    return reading_text(entry["analysis"]), reading_text(entry["detail"])


def test_every_follow_up_requirement_has_a_fixture():
    assert {case.requirement for case in bench.FOLLOW_UP_CASES} == set(
        bench.FOLLOW_UP_REQUIREMENTS,
    )


@pytest.mark.parametrize("case", bench.FOLLOW_UP_CASES, ids=lambda case: case.shot_id)
def test_each_follow_up_fixture_instantiates_its_requirement(case: "bench.FollowUpCase"):
    analysis, detail = _follow_up_texts(case)
    if case.requirement == bench.BASE_ONLY:
        assert all(passage in analysis and passage not in detail for passage in case.passages)
    elif case.requirement == bench.DEEPER_ONLY:
        assert all(passage in detail and passage not in analysis for passage in case.passages)
    elif case.requirement == bench.NEW_SENTENCE:
        assert all(passage not in analysis + detail for passage in case.passages)
    else:
        earlier = bench.FOLLOW_UP_BY_ID[case.follows]
        assert (earlier.entry, earlier.follows) == (case.entry, "")
    assert case.passages or case.follows


def test_a_follow_up_is_asked_with_the_production_prompt_built_from_the_entrys_markup():
    case = bench.FOLLOW_UP_BY_ID["follow-up-deeper-de-aufheben"]
    entry = bench.follow_up_entries()[case.entry]
    (shot,) = [shot for shot in bench.follow_up_first_turns() if shot.shot_id == case.shot_id]

    material = follow_up_material(
        submitted=entry["word"],
        question=case.question,
        analysis_html=entry["analysis"],
        analysed_as=entry["analysed_as"],
        context=entry["context"],
        chips=[Chip(chip["label"], chip["note"]) for chip in entry["chips"]],
        detail_html=entry["detail"],
    )
    prompt = bench.prompt_for(shot)
    assert prompt == follow_up_prompt(bench.LANGUAGES["de"], "Russian", material, locale="ru")
    assert "=== Полная статья ===" in prompt


def test_a_second_turn_is_asked_after_the_reply_the_first_one_actually_got():
    first = next(
        shot for shot in bench.follow_up_first_turns() if shot.shot_id.startswith("follow-up-turn1")
    )
    assert bench.follow_up_next_turns({}) == []
    first.text = "Није одржао реч. — Он не сдержал слово."
    bench.score(first)

    (second,) = bench.follow_up_next_turns({first.shot_id: first})

    assert second.exchanges == [{"question": first.source, "answer": first.text}]
    assert (
        f"Question 1: {first.source}\nYour answer 1: Није одржао реч. — Он не сдержал слово."
        in bench.prompt_for(second)
    )


def test_the_follow_up_packet_keeps_both_turns_and_what_a_good_reply_must_do(tmp_path, capsys):
    out = tmp_path / "bench"
    first_turns = bench.follow_up_first_turns()
    for shot in first_turns:
        shot.text = f"Ответ на «{shot.source}»."
        shot.answered_by = "pool-model"
    _record(out, *first_turns)
    (second,) = bench.follow_up_next_turns(bench.read_follow_up(out))
    second.text = "Није — отрицание."
    _record(out, second)

    bench.report(out, "smoke")

    printed = capsys.readouterr().out
    assert "FOLLOW-UP QUESTIONS" in printed
    assert "TIER" not in printed
    packet = json.loads((out / "review-packet-follow-up.json").read_text(encoding="utf-8"))
    assert packet["prompt_status"] == "pending_semantic_review"
    assert len(packet["items"]) == len(bench.FOLLOW_UP_CASES)
    item = next(item for item in packet["items"] if item["fixture_id"] == second.shot_id)
    assert item["input"]["earlier_turns"] == second.exchanges
    assert item["actual"]["reply"] == "Није — отрицание."
    assert item["expected"]["good_answer"]
    assert "Your answer 1: Ответ на" in item["material"]["prompt"]


def _article_shot(shot_id: str) -> bench.Shot:
    return next(shot for shot in bench.article_shots() if shot.shot_id == shot_id)


def _noun_answer(word: str, claims: dict, highlighted: str, **fields) -> str:
    payload = {
        "kind": "unit",
        "word": word,
        "word_relation": "same",
        "suggestion": "",
        "meanings": [
            {
                "label": "",
                "translations": ["перевод"],
                "examples": [{"highlighted": highlighted, "translation": "Перевод."}],
                **claims,
            },
        ],
        "segments": [],
        **fields,
    }
    return f"<b>{word}</b>\n===CARD===\n{json.dumps(payload, ensure_ascii=False)}"


def test_the_article_fixtures_are_asked_as_the_app_asks_them_and_outside_every_tier():
    shots = {shot.shot_id: shot for shot in bench.article_shots()}

    assert set(shots) == bench.ARTICLE_IDS
    for tier in bench.TIER_NAMES:
        assert not bench.ARTICLE_IDS & {shot.shot_id for shot in bench.initial_jobs_for_tier(tier)}
    sea = shots["article-de-see-sea"]
    assert bench.prompt_for(sea) == build_prompt(
        bench.LANGUAGES["de"],
        "See",
        "Russian",
        context=sea.context,
        unit_intent=True,
    )
    assert bench.prompt_for(shots["article-de-der-hund"]) == build_prompt(
        bench.LANGUAGES["de"],
        "der Hund",
        "Russian",
        typed=True,
    )
    assert bench.prompt_for(shots["article-de-hund"]) == build_prompt(
        bench.LANGUAGES["de"],
        "Hund",
        "Russian",
        unit_intent=True,
        typed=True,
    )
    assert [shot.shot_id for shot in bench.article_jobs(["article-de-hund"])] == ["article-de-hund"]
    with pytest.raises(SystemExit, match="unknown article ids: guard-en-keys"):
        bench.article_jobs(["guard-en-keys"])


def test_an_article_fixture_whose_sentence_names_the_gender_is_refused(monkeypatch):
    told = bench.ArticleCase(
        "article-de-told",
        "de",
        "See",
        "die See",
        "a sentence that gives the article away",
        context="Wir fahren auf die See hinaus.",
    )
    monkeypatch.setattr(bench, "ARTICLE_CASES", (told,))

    with pytest.raises(RuntimeError, match="hands the article over"):
        bench.article_shots()


def test_a_noun_is_scored_by_the_word_the_rendered_card_prints():
    shot = replace(
        _article_shot("article-de-see-sea"),
        text=_noun_answer(
            "See",
            {"citation": "die See", "translations": ["море"]},
            "Das Schiff fährt auf die <b>See</b> hinaus.",
            context_sense=0,
            context_translation="Шторм застал рыбаков в открытом море.",
            context_surface="See",
        ),
    )

    metrics = bench.score(shot).metrics

    assert metrics["card_word"] == "die See"
    assert metrics["carded_as_expected"] is True
    assert metrics["card_fields"]["Highlighted"] == (
        "Der Sturm überraschte die Fischer auf hoher <b>See</b>."
    )
    assert metrics["card_fronts"][0] == "die See"
    assert metrics["citations"] == ["die See"]
    assert metrics["card_translations"] == ["море"]


@pytest.mark.parametrize("form", ["das Schwarze Brett", "das schwarze Brett"])
def test_a_set_phrase_is_carded_as_expected_in_either_spelling_german_writes_it(form):
    shot = replace(
        _article_shot("article-de-schwarzes-brett"),
        text=_noun_answer(
            "schwarzes Brett",
            {"citation": form},
            "Der Zettel hängt am <b>schwarzen Brett</b>.",
        ),
    )

    metrics = bench.score(shot).metrics

    assert metrics["card_word"] == form
    assert metrics["carded_as_expected"] is True


def test_a_set_phrase_left_unagreed_is_not_carded_as_expected():
    shot = replace(
        _article_shot("article-de-schwarzes-brett"),
        text=_noun_answer(
            "schwarzes Brett",
            {"citation": "das schwarzes Brett"},
            "Der Zettel hängt am <b>schwarzen Brett</b>.",
        ),
    )

    assert bench.score(shot).metrics["carded_as_expected"] is False


def test_an_elided_article_is_carded_joined_to_its_noun():
    shot = replace(
        _article_shot("article-fr-ecoles"),
        text=_noun_answer(
            "école",
            {"citation": "l'école"},
            "Les enfants vont à <b>l'école</b>.",
            word_relation="morphology",
        ),
    )

    metrics = bench.score(shot).metrics

    assert metrics["card_word"] == "l'école"
    assert metrics["carded_as_expected"] is True


def test_a_control_given_an_article_is_flagged_and_a_card_without_a_citation_is_bare():
    flagged = replace(
        _article_shot("article-de-laufen"),
        text=_noun_answer("laufen", {"citation": "das laufen"}, "Wir <b>laufen</b> gern."),
    )
    bare = replace(
        _article_shot("article-de-hund"),
        text=_noun_answer("Hund", {}, "Der <b>Hund</b> bellt."),
    )

    flagged_metrics = bench.score(flagged).metrics
    bare_metrics = bench.score(bare).metrics

    assert (flagged_metrics["card_word"], flagged_metrics["citation_added"]) == ("das laufen", True)
    assert flagged_metrics["carded_as_expected"] is False
    assert bare_metrics["payload_valid"] is True
    assert (bare_metrics["card_word"], bare_metrics["citations"]) == ("Hund", [None])
    assert bare_metrics["carded_as_expected"] is False


def test_a_directory_of_citation_forms_is_screened_on_its_own(tmp_path, capsys):
    out = tmp_path / "bench"
    hund = replace(
        _article_shot("article-de-hund"),
        text=_noun_answer("Hund", {"citation": "der Hund"}, "Der <b>Hund</b> bellt."),
    )
    house = replace(
        _article_shot("article-en-house"),
        text=_noun_answer("house", {"citation": "house"}, "The <b>house</b> is big."),
    )
    silent = replace(_article_shot("article-de-katze"), error="TimeoutError: no provider answered")
    _record(out, hund, house, silent)

    bench.report(out, "smoke")

    printed = capsys.readouterr().out
    assert "CITATION FORMS" in printed
    assert "TIER" not in printed
    assert "nouns carded in the expected citation        1/2 (50%)" in printed
    assert "controls carded as typed                     1/1 (100%)" in printed
    assert "anything added to a control's headword       0" in printed
    assert "ok    article-de-hund" in printed
    packet = json.loads((out / "review-packet-articles.json").read_text(encoding="utf-8"))
    items = {item["fixture_id"]: item for item in packet["items"]}
    assert set(items) == {"article-de-hund", "article-en-house", "article-de-katze"}
    assert items["article-de-hund"]["actual"]["card_word"] == "der Hund"
    assert items["article-de-hund"]["actual"]["headword"] == "Hund"
    assert items["article-de-hund"]["actual"]["card_translations"] == ["перевод"]
    assert items["article-de-hund"]["expected"]["card_word"] == "der Hund"
    assert items["article-de-katze"]["categories"] == ["noun_article", "provider_miss"]


def test_a_paid_alias_is_asked_of_the_model_and_api_the_app_would_ask(monkeypatch, tmp_path):
    monkeypatch.setenv("LLMBROKER_HOME", str(tmp_path))
    row = next(row for row in llmbroker.curated_paid() if row.alias == "gpt")
    assert bench.resolve_paid("gpt") == {
        "model": row.model,
        "base_url": row.provider.base_url,
        "api_key_ref": row.provider.api_key_ref,
        "api": row.provider.api,
    }
    assert bench.resolve_paid(f"{row.provider.id}:some-model")["api"] == row.provider.api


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


def test_sentence_follow_up_can_ask_about_a_passage_unique_to_recorded_deep_translation():
    cases = bench.SENTENCE_FOLLOW_UP_CASES
    case = next(case for case in cases if case.requirement == bench.DEEPER_ONLY)
    entry = bench.sentence_entries()[case.entry]
    analysis = reading_text(entry["analysis"])
    detail = reading_text(entry["detail"])

    assert all(passage in detail and passage not in analysis for passage in case.passages)
    [shot] = [shot for shot in bench.follow_up_first_turns(cases) if shot.shot_id == case.shot_id]
    prompt = bench.prompt_for(shot)
    assert shot.kind == bench.SENTENCE_FOLLOW_UP_KIND
    assert entry["word"] in prompt
    assert f"=== Подробный перевод ===\n{detail}\n" in prompt


def test_sentence_deep_translation_report_screens_the_recorded_article(tmp_path, capsys):
    out = tmp_path / "bench"
    [shot] = [shot for shot in bench.deep_translation_shots() if shot.lang == "de"]
    entry = bench.sentence_entries()["de-deep"]
    shot.text = entry["detail"]
    profile = bench._deep_translation_profile(out, [], create=True)
    shot.prompt_hash = bench.prompt_fingerprint(shot)
    shot.answered_by = profile["alias"]
    bench.append(out, bench.score(shot))

    bench.report(out, "smoke")

    assert "DEEP TRANSLATION" in capsys.readouterr().out
    packet = json.loads((out / "review-packet-deep-translation.json").read_text(encoding="utf-8"))
    assert packet["semantic_review_required"] is True
    assert packet["prompt_status"] == "unmeasured"
    assert packet["profile"] == profile
    item = next(item for item in packet["items"] if item["fixture_id"] == shot.shot_id)
    assert item["input"]["submitted"] == entry["word"]
    assert f"\n{entry['word']}\n" in item["material"]["prompt"]
    assert item["actual"]["rendered"] == entry["detail"]
    assert item["actual"]["screen"] == {
        "answered": True,
        "rendered_article": True,
        "within_bound": True,
        "no_card_block": True,
    }


def test_deep_translation_resume_and_report_require_the_recorded_model_profile(
    tmp_path,
    monkeypatch,
):
    configured = bench.settings.model_copy(
        update={
            "detail_model": "gpt-mini",
            "detail_params": {"service_tier": "priority", "reasoning_effort": "low"},
        }
    )
    client = FakeDirectClient(["<p>Перевод.</p>"])
    monkeypatch.setattr(bench, "settings", configured)
    monkeypatch.setattr(bench, "AsyncBroker", FakeBroker)
    monkeypatch.setattr(bench, "AsyncDirectClient", lambda **_: client)
    monkeypatch.setattr(bench, "load_keys", dict)
    args = argparse.Namespace(
        paid=configured.detail_model, resume=True, concurrency=1, pace=0, wait=1
    )

    asyncio.run(bench.run_deep_translation(args, tmp_path))
    count = len(bench.deep_translation_shots())
    assert len(client.calls) == count
    assert all(call["params"] == configured.detail_params for call in client.calls)
    asyncio.run(bench.run_deep_translation(args, tmp_path))
    assert len(client.calls) == count
    bench.report(tmp_path, "smoke")
    packet_path = tmp_path / "review-packet-deep-translation.json"
    original = packet_path.read_bytes()
    assert json.loads(original)["profile"]["params"] == configured.detail_params

    for changes in (
        {"detail_model": "gpt"},
        {"detail_params": {"reasoning_effort": "medium"}},
    ):
        settings = configured.model_copy(update=changes)
        monkeypatch.setattr(bench, "settings", settings)
        args.paid = settings.detail_model
        with pytest.raises(SystemExit, match="Deep translation model profile differs"):
            asyncio.run(bench.run_deep_translation(args, tmp_path))
        with pytest.raises(SystemExit, match="Deep translation model profile differs"):
            bench.report(tmp_path, "smoke")
        assert len(client.calls) == count
        assert packet_path.read_bytes() == original

    monkeypatch.setattr(bench, "settings", configured)
    args.paid = configured.detail_model
    (tmp_path / "deep-translation-profile.json").unlink()
    with pytest.raises(SystemExit, match="No Deep translation model profile"):
        asyncio.run(bench.run_deep_translation(args, tmp_path))
    assert len(client.calls) == count
