import json
from dataclasses import replace

from one_note.family_packets import headword_comma, headword_mark, headword_quoted
from one_note.fixtures import bare_shots, typo_shots
from one_note.metrics import score
from one_note.shots import Shot
from one_note.tier_cases import CLICK_CASES, CLICK_IDS
from one_note.tier_packet import review_packet
from one_note_answers import (
    HAPPY_BIRTHDAY,
    RECORDED_INNER_COMMA,
    RECORDED_TYPED,
    completed_answer,
    text_answer,
    typed_shot,
    unit_answer,
)


def test_review_packet_shows_a_forms_table_that_names_a_grammatical_category():
    shot = bare_shots()[0]
    article = (
        f"<b>{shot.source}</b> перевод"
        "<table><tr><td>формы</td><td>прошедшее время</td></tr></table>"
    )
    payload = unit_answer(shot.source).split("===CARD===", 1)[1]
    scored = score(replace(shot, text=f"{article}===CARD==={payload}"))

    assert scored.metrics["has_forms_table"] is True
    assert scored.metrics["forms_table_terms"] == ["прошедшее время"]

    packet = review_packet("smoke", [scored], {scored.shot_id: scored})
    item = next(one for one in packet["items"] if one["fixture_id"] == scored.shot_id)

    assert "forms_table_terms" in item["categories"]
    assert item["actual"]["forms_table_terms"] == ["прошедшее время"]


def test_review_packet_carries_the_screen_counts_the_reviewer_reads_past():
    typo = typo_shots()[0]
    screen = {"counts": {"tables_naming_terms": 3}, "quality_thresholds": {"gate": True}}

    packet = review_packet("smoke", [typo], {typo.shot_id: typo}, screen)

    assert packet["screen"] == screen


def test_review_packet_lists_typo_click_and_raw_evidence():
    typo = typo_shots()[0]
    payload = json.loads(unit_answer(typo.source).split("===CARD===", 1)[1])
    payload["word_relation"] = "typo"
    payload["suggestion"] = typo.expected_suggestion
    typo = score(
        replace(typo, text="analysis===CARD===" + json.dumps(payload)),
    )

    packet = review_packet("smoke", [typo], {typo.shot_id: typo})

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
    assert {item["fixture_id"] for item in packet["items"]} >= CLICK_IDS


def test_complete_current_attempt_packet_is_pending_review_not_accepted():
    typo = typo_shots()[0]
    current = {typo.shot_id: typo}
    current.update(
        {
            case.shot_id: Shot(
                case.shot_id,
                "context",
                "en",
                case.label,
            )
            for case in CLICK_CASES
        },
    )

    packet = review_packet("smoke", [typo], current)

    assert packet["prompt_status"] == "pending_semantic_review"
    assert packet["semantic_review_required"] is True


def test_a_recorded_headword_is_scored_by_the_mark_it_kept():
    recorded = {answer["shot_id"]: completed_answer(answer) for answer in RECORDED_TYPED["answers"]}
    kept = score(
        replace(typed_shot("kept-en-happy-birthday"), text=HAPPY_BIRTHDAY["answer"]),
    )
    dropped = score(
        replace(typed_shot("formula-de-gute-nacht"), text=recorded["formula-de-gute-nacht"])
    )
    as_text = score(
        replace(typed_shot("formula-de-bis-gleich"), text=recorded["formula-de-bis-gleich"])
    )
    quoted = score(
        replace(typed_shot("formula-de-vielen-dank"), text=unit_answer("„Vielen Dank!“"))
    )

    assert (kept.payload["word"], headword_mark(kept)) == ("Happy birthday!", "kept")
    assert kept.metrics["four_cards_ready"] is True
    assert (dropped.payload["word"], headword_mark(dropped)) == ("Gute Nacht", "dropped")
    assert headword_mark(as_text) == ""
    assert [headword_quoted(row) for row in (kept, dropped, as_text, quoted)] == [
        False,
        False,
        False,
        True,
    ]


def test_a_recorded_formula_s_comma_is_scored_as_kept_and_carded():
    recorded = next(
        answer
        for answer in RECORDED_INNER_COMMA["carded_with_their_comma"]
        if answer["shot_id"] == "inner-en-no-thanks"
    )
    kept = score(replace(typed_shot("inner-en-no-thanks"), text=recorded["answer"]))
    dropped = score(
        replace(typed_shot("inner-de-danke-gleichfalls"), text=unit_answer("gleichfalls")),
    )
    guard = score(replace(typed_shot("comma-de-helles-zimmer"), text=text_answer()))

    assert (kept.metrics["verdict_outcome"], kept.metrics["four_cards_ready"]) == ("correct", True)
    assert [headword_comma(row) for row in (kept, dropped, guard)] == ["kept", "dropped", ""]
