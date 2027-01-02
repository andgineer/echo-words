import json
from dataclasses import replace

from one_note.derived_shots import context_shots
from one_note.fixtures import (
    attestation_id,
    attestation_shots,
    bare_shots,
    imperative_shots,
    initial_jobs_for_tier,
    neighbour_shots,
    text_shots,
    typo_shots,
)
from one_note.gates import (
    CARDABLE_UNITS_SPREAD,
    MIN_BARE_CARDABLE,
    MIN_CARDABLE_UNITS,
    MIN_CLICK_SUCCESS,
    MIN_EXPRESSION_SUCCESS,
    MIN_TEXT_BRANCH,
    MIN_USABLE_INITIAL,
    REGISTERED_UNITS,
    click_gate,
    click_success,
    deterministic_gates,
    expression_gate,
    quality_counts,
    quality_gates,
    withheld_in_production,
)
from one_note.languages import normalize
from one_note.metrics import complete, score
from one_note.running import pending
from one_note.shots import Shot, prompt_fingerprint
from one_note.tier_cases import BARE_CASES, CLICK_IDS, IMPERATIVE_CASES, IMPERATIVE_CLICK
from one_note.tier_packet import review_packet
from one_note_answers import neighbour_answer, text_answer, unit_answer, verdict_shot


def _passing_quality_counts() -> dict[str, int]:
    return {
        "usable_initial": MIN_USABLE_INITIAL,
        "usable_verdicts": 100,
        "hard_verdict_errors": 10,
        "text_branch": MIN_TEXT_BRANCH,
        "bare_cardable": MIN_BARE_CARDABLE,
        "registered_units": REGISTERED_UNITS,
        "cardable_units": MIN_CARDABLE_UNITS,
        "click_success": MIN_CLICK_SUCCESS,
        "expression_success": MIN_EXPRESSION_SUCCESS,
        "typo_success": 3,
        "typo_carded_misspelling": 0,
        "neighbour_false_offers": 0,
        "unit_intent_wrong_branch": 0,
        "attested_kept": 3,
        "unused_refused": 3,
        "imperatives_kept": 3,
        "imperatives_final": 4,
        "imperative_sentence": 1,
        "imperative_click": 1,
    }


def test_recorded_imperative_articles_are_cardable_but_one_judgement_refuses(recorded_imperatives):
    rows = {
        shot.shot_id: score(replace(shot, text=recorded_imperatives[shot.shot_id]["answer"]))
        for shot in initial_jobs_for_tier("full")
        if shot.shot_id in recorded_imperatives
    }
    for key, (source, lemma) in IMPERATIVE_CASES.items():
        assert rows[key].source == recorded_imperatives[key]["submitted"] == source
        assert rows[key].metrics["card_word"] == lemma
        assert rows[key].metrics["word_relation"] == "morphology"
        assert rows[key].metrics["four_cards_ready"]
    counts = quality_counts(list(rows.values()), [])
    assert counts["imperatives_kept"] == 3
    assert counts["imperatives_positive"] == 3
    assert counts["imperatives_usable"] == 4
    assert counts["imperatives_final"] == 3
    assert not quality_gates(counts, "full")["correct final imperative notes"]


def test_a_positive_judgement_survives_a_broken_article_only_in_its_own_count(
    recorded_imperatives,
):
    key = "imperative-de-waehl"
    article = next(row for row in imperative_shots() if row.shot_id == key)
    judge = next(row for row in attestation_shots() if row.shot_id == attestation_id(key))
    positive = score(replace(judge, text=recorded_imperatives[judge.shot_id]["answer"]))
    text = recorded_imperatives[key]["answer"]
    broken = score(replace(article, text=text.split("===CARD===")[0]))
    for rows in ([positive], [positive, broken]):
        counts = quality_counts(rows, [])
        assert counts["imperatives_positive"] == 1
        assert counts["imperatives_usable"] == 0
        assert counts["imperatives_kept"] == 0
        assert counts["imperatives_final"] == 0

    foreign = score(
        replace(
            article, text=text.replace('"submission_language": "de"', '"submission_language": "fr"')
        )
    )
    assert quality_counts([positive, foreign], [])["imperatives_final"] == 0
    target = score(
        replace(
            article,
            text=text.replace('"submission_language": "de"', '"submission_language": "target"'),
        )
    )
    assert quality_counts([positive, target], [])["imperatives_final"] == 1


def test_a_dictionary_confirmation_never_releases_a_refused_invention():
    for key in ("unused-de-loeffelangst", "unused-en-blorptium", "unused-sr-zmrkalica"):
        jobs = {row.shot_id: row for row in initial_jobs_for_tier("full")}
        article, judge = jobs[key], jobs[attestation_id(key)]
        article.metrics["dictionary_confirms"] = True
        rows = [article, score(replace(judge, text='{"used":false}'))]
        counts = quality_counts(rows, [])
        assert withheld_in_production(rows) == {key}
        assert counts["unused_refused"] == 1
        assert counts["dictionary_confirmed_refusals"] == 1
        assert counts["dictionary_confirmed_unverified"] == 1


def test_imperatives_need_positive_evidence_and_a_card_under_the_uncorrected_lemma():
    bare = next(row for row in imperative_shots() if row.source == "Wähl")
    article = score(replace(bare, text=unit_answer("wählen")))
    judge = next(row for row in attestation_shots() if row.shot_id == attestation_id(bare.shot_id))
    positive = score(replace(judge, text='{"used":true}'))
    counts = quality_counts([article, positive], [])
    assert counts["imperatives_kept"] == 1
    assert counts["attested_kept"] == counts["ordinary_kept"] == counts["usable_initial"] == 0

    assert quality_counts([article], [])["imperatives_kept"] == 0
    for text in ('{"used":false}', '{"used":"yes"}', ""):
        assert (
            quality_counts([article, score(replace(judge, text=text))], [])["imperatives_kept"] == 0
        )
    for text in (
        unit_answer("auswählen"),
        unit_answer("wählen").replace('"morphology"', '"typo"'),
        "no card",
    ):
        wrong = score(replace(bare, text=text))
        assert quality_counts([wrong, positive], [])["imperatives_kept"] == 0

    rows = [article, positive]
    packet = review_packet("full", rows, {row.shot_id: row for row in rows})
    item = next(item for item in packet["items"] if item["fixture_id"] == bare.shot_id)
    assert item["actual"]["success"]
    assert item["expected"]["headword"] == item["actual"]["headword"] == "wählen"


def test_the_separated_verb_is_measured_apart_from_bare_imperatives_and_other_clicks(
    recorded_imperatives,
):
    sentence = next(row for row in imperative_shots() if row.shot_id == IMPERATIVE_CLICK.text_id)
    source = score(replace(sentence, text=recorded_imperatives[sentence.shot_id]["answer"]))
    (click,) = context_shots({source.shot_id: source})
    assert (click.source, click.context) == ("auswählen", sentence.source)
    assert quality_counts([source], [])["imperative_click"] == 0
    assert (
        quality_counts([score(replace(sentence, text=text_answer()))], [])["imperative_sentence"]
        == 0
    )
    article, raw = unit_answer("auswählen").split("===CARD===")
    payload = json.loads(raw)
    payload.update(
        context_translation="Выберите все правильные решения.", context_surface="Wähl aus"
    )
    answer = article + "===CARD===" + json.dumps(payload, ensure_ascii=False)
    tapped = score(replace(click, text=answer))
    counts = quality_counts([source], [tapped])
    assert counts["imperative_sentence"] == counts["imperative_click"] == 1
    assert counts["click_success"] == counts["text_branch"] == counts["cardable_units"] == 0
    wrong = score(replace(click, text=answer.replace("auswählen", "wählen")))
    assert quality_counts([source], [wrong])["imperative_click"] == 0


def test_the_cardable_unit_floor_sits_at_the_bottom_of_its_measured_spread():
    """Measured 13 to 17 of 21 across six full runs that answered every text shot.
    A floor inside that spread reddens on the draw; at its bottom the gate still holds
    the count to something a collapse would break."""
    assert CARDABLE_UNITS_SPREAD[0] == MIN_CARDABLE_UNITS
    counts = _passing_quality_counts()
    counts["cardable_units"] = MIN_CARDABLE_UNITS
    assert quality_gates(counts, "full")["registered units cardable"] is True
    counts["cardable_units"] = MIN_CARDABLE_UNITS - 1
    assert quality_gates(counts, "full")["registered units cardable"] is False


def test_a_chip_the_learner_would_card_wrong_is_not_a_unit_recovered():
    """An expanded or partial boundary carries a surface the reader would card as the
    entry, so the gate counts only exact chips and registered alternatives."""
    counts = _passing_quality_counts()
    counts["registered_units"] = REGISTERED_UNITS
    counts["cardable_units"] = MIN_CARDABLE_UNITS - 1
    assert quality_gates(counts, "full")["registered units cardable"] is False


def test_quality_thresholds_pass_at_the_boundaries():
    assert all(quality_gates(_passing_quality_counts(), "full").values())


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
        "imperatives_final",
        "imperative_sentence",
        "imperative_click",
    )
    for key in keys:
        counts = _passing_quality_counts()
        counts[key] -= 1
        assert not all(quality_gates(counts, "full").values())

    counts = _passing_quality_counts()
    counts["hard_verdict_errors"] = 11
    assert not quality_gates(counts, "full")["obvious hard verdict errors"]


def test_only_a_card_under_the_mistyped_spelling_fails_the_typo_arm():
    """The reader is harmed by exactly one outcome: a card headed by the spelling they
    mistyped. An entry that silently heads itself with the correction hands over the
    right card, and a withheld one hands over none — both are safe."""
    counts = _passing_quality_counts()
    counts["typo_success"] = 0
    assert quality_gates(counts, "full")["a misspelling is never carded"] is True
    counts["typo_carded_misspelling"] = 1
    assert quality_gates(counts, "full")["a misspelling is never carded"] is False


def test_a_correction_invented_for_an_ordinary_word_fails_a_zero_tolerance_gate():
    """With no field to fill, a suggestion on a correctly spelled word is the answer
    calling it misspelled — on the common path rather than the rare one."""
    job = next(shot for shot in neighbour_shots() if shot.shot_id == "neighbour-en-kitchen")

    invented = score(
        replace(job, text=neighbour_answer(job, relation="typo", suggestion="chicken")),
    )
    counts = _passing_quality_counts()
    counts["neighbour_false_offers"] = 1

    assert invented.metrics["neighbour_false_offer"] is True
    assert quality_gates(counts, "full")["no correction is invented for an ordinary word"] is False


def test_a_selected_unit_answered_as_text_fails_a_zero_tolerance_gate():
    """The selected-unit prompt carries no text branch, so an answer that takes one
    has ignored the only contract it was given."""
    counts = _passing_quality_counts()
    counts["unit_intent_wrong_branch"] = 1

    assert quality_gates(counts, "full")["a selected unit is never answered as text"] is False


def test_an_uncorrected_misspelling_on_the_card_is_a_zero_tolerance_failure():
    """The card must carry the attested spelling: a note headed by the misspelling
    teaches the misspelling, whatever the answer called the relation."""
    job = typo_shots()[3]
    payload = json.loads(unit_answer(job.source).split("===CARD===", 1)[1])
    payload["word_relation"] = "typo"
    payload["suggestion"] = job.expected_suggestion
    uncorrected = "analysis===CARD===" + json.dumps(payload)

    scored = score(replace(job, text=uncorrected))

    assert scored.metrics["payload_valid"] is True
    assert scored.metrics["typo_word_exact"] is False
    assert not deterministic_gates(
        [scored],
        [],
        "full",
    )["accepted typos card the corrected spelling"]


def test_the_declared_relation_is_reported_but_no_longer_a_contract():
    """The card is bound to the wording, not to the label the answer chose for it: the
    entry names the word it is about without calling the difference a misspelling, so a
    relation of morphology over the corrected spelling harms nothing."""
    job = typo_shots()[0]
    payload = json.loads(unit_answer(job.expected_suggestion).split("===CARD===", 1)[1])
    payload["word_relation"] = "morphology"
    scored = score(
        replace(job, text="analysis===CARD===" + json.dumps(payload)),
    )

    assert scored.metrics["typo_relation_exact"] is False
    assert scored.metrics["typo_word_exact"] is True
    assert deterministic_gates([scored], [], "full")["accepted typos card the corrected spelling"]


def test_a_misspelling_the_standalone_judgement_refuses_cards_nothing_to_hold():
    """Production makes no card there at all, so the contract about what a card carries
    has nothing to hold. Counting it as a violation would red the gate for the outcome
    the judgement exists to produce."""
    job = typo_shots()[4]
    payload = json.loads(unit_answer(job.source).split("===CARD===", 1)[1])
    payload["word_relation"] = "same"
    kept = score(replace(job, text="analysis===CARD===" + json.dumps(payload)))
    refusal = score(
        replace(
            next(
                shot for shot in attestation_shots() if shot.shot_id == attestation_id(job.shot_id)
            ),
            text='{"used": false, "where": ""}',
        ),
    )

    assert kept.metrics["typo_word_exact"] is False
    assert deterministic_gates([kept, refusal], [], "full")[
        "accepted typos card the corrected spelling"
    ]


def test_explicit_unit_text_branch_is_terminal_and_fails_bare_and_click_quality():
    bare_job = next(shot for shot in bare_shots() if shot.shot_id == "bare-en-bank")
    click_job = Shot(
        "click-en-function",
        "context",
        "en",
        "on",
        context="The book is on the table.",
        expected_kind="unit",
        selected_segment_kind="standalone",
    )

    for job in (bare_job, click_job):
        wrong_branch = score(
            replace(
                job,
                prompt_hash=prompt_fingerprint(job),
                text=text_answer(),
            ),
        )

        assert wrong_branch.metrics["payload_valid"] is False
        assert wrong_branch.metrics["semantic_payload_valid"] is True
        assert wrong_branch.metrics["unit_intent_wrong_branch"] is True
        assert wrong_branch.metrics["actual_kind"] == "text"
        assert complete(wrong_branch)
        assert pending([job], {job.shot_id: wrong_branch}, resume=True) == []

    bare_wrong = score(replace(bare_job, text=text_answer()))
    click_wrong = score(replace(click_job, text=text_answer()))
    counts = quality_counts([bare_wrong], [click_wrong])

    assert counts["usable_initial"] == 1
    assert counts["bare_cardable"] == 0
    assert counts["click_success"] == 0


def test_deterministic_contracts_ignore_rejected_context_selector_payloads():
    job = next(shot for shot in bare_shots() if shot.shot_id == "bare-en-bank")
    payload = json.loads(unit_answer("bank").split("===CARD===", 1)[1])
    payload["context_sense"] = 0
    accepted = score(
        replace(job, text="analysis===CARD===" + json.dumps(payload)),
    )
    rejected_payload = {**payload, "meanings": []}
    rejected = score(
        replace(job, text="analysis===CARD===" + json.dumps(rejected_payload)),
    )

    assert accepted.metrics["payload_valid"] is True
    assert accepted.metrics["context_sense_leak"] is True
    assert rejected.metrics["payload_valid"] is False
    assert rejected.metrics["context_sense_leak"] is True
    assert not deterministic_gates(
        [accepted],
        [],
        "full",
    )["no context selector leaks into context-free answers"]
    rejected_gates = deterministic_gates([rejected], [], "full")
    assert rejected_gates["no context selector leaks into context-free answers"]
    assert rejected_gates["accepted payloads contain one branch"]
    assert rejected_gates["accepted payloads are bounded and sanitized"]


def test_markup_that_changes_a_sentence_is_rejected_before_the_safety_gate():
    job = next(shot for shot in bare_shots() if shot.shot_id == "bare-en-bank")
    payload = json.loads(unit_answer("bank").split("===CARD===", 1)[1])
    payload["meanings"][0]["examples"][0]["highlighted"] = 'Example with <img src="x"><b>bank</b>.'
    scored = score(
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
    assert deterministic_gates(
        [scored],
        [],
        "full",
    )["accepted payloads are bounded and sanitized"]


def test_unavailable_click_sources_remain_failures_in_the_fixed_denominator():
    assert context_shots({}) == []
    assert not click_gate([])[f"at least {MIN_CLICK_SUCCESS} successful click cases"]


def test_click_gate_allows_one_failure_but_each_success_is_fully_structural():
    rows = []
    for shot_id in sorted(CLICK_IDS):
        shot = verdict_shot(shot_id, expected_kind="unit")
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

    assert all(click_gate(rows).values())
    assert all(click_gate(rows[:-1]).values())
    assert not all(click_gate(rows[:-2]).values())
    rows[0].metrics["context_parts_highlighted"] = False
    assert all(click_gate(rows).values())
    rows[0].metrics["context_surface_exact"] = False
    assert all(click_gate(rows).values())
    rows[1].metrics["context_surface_exact"] = False
    assert not all(click_gate(rows).values())


def test_a_click_still_succeeds_when_the_answer_returns_component_segments():
    shot = verdict_shot(sorted(CLICK_IDS)[0], expected_kind="unit")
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

    assert click_success(shot)


def test_expression_gate_allows_one_failure_but_requires_exact_parts_and_context():
    rows = []
    for shot_id, lang, source, morphology, expression in BARE_CASES:
        shot = Shot(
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

    assert all(expression_gate(rows).values())
    expression = next(row for row in rows if row.expression)
    expression.metrics["expression_parts_exact"] = False
    assert all(expression_gate(rows).values())
    second = next(row for row in rows if row.expression and row is not expression)
    second.metrics["expression_contexts_exact"] = False
    assert not all(expression_gate(rows).values())


def test_expression_gate_rejects_an_answer_missing_one_expected_component():
    shot = Shot(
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

    scored = score(shot)

    assert scored.metrics["expression_parts"] == 1
    assert scored.metrics["expression_parts_exact"] is False
    assert not all(expression_gate([scored]).values())


def test_expression_gate_preserves_case_in_the_exact_source_parts():
    shot = Shot(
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

    scored = score(shot)

    assert normalize("rad") == normalize("Rad")
    assert scored.metrics["expression_parts_exact"] is False
    assert not all(expression_gate([scored]).values())


def test_merged_neighbor_chip_counts_once_and_can_still_pass_aggregate_threshold():
    shot = next(row for row in text_shots() if row.shot_id == "text-sr-8")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"činiti se u redu","surface":"mi se čini u redu",'
        '"why":"merged useful phrase"}]}'
    )

    scored = score(shot)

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
    assert all(quality_gates(counts, "full").values())
