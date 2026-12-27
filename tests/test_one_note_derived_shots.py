from one_note.derived_shots import find_segment, follow_up_next_turns
from one_note.fixtures import follow_up_first_turns
from one_note.metrics import score
from one_note.shots import Shot, prompt_for
from one_note.tier_cases import CLICK_BY_ID


def test_a_function_click_survives_a_combination_which_swallowed_its_token():
    shot = Shot(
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
    scored = score(shot)
    case = CLICK_BY_ID["click-en-function"]

    selected = find_segment(scored, case)

    assert selected is not None
    segment, segment_kind = selected
    assert (segment.label, segment_kind) == ("on", "standalone")


def test_combination_click_selects_the_exact_grouped_chip_and_kind():
    shot = Shot(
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
    scored = score(shot)
    case = CLICK_BY_ID["click-en-combination"]

    selected = find_segment(scored, case)

    assert selected is not None
    segment, segment_kind = selected
    # Found by the words it spans, and named by the answer — which is what a tap
    # submits, so the click fixture now measures the lemma road.
    assert (segment.label, segment.surface) == ("give up", "gave up")
    assert segment_kind == "combination"


def test_a_second_turn_is_asked_after_the_reply_the_first_one_actually_got():
    first = next(
        shot for shot in follow_up_first_turns() if shot.shot_id.startswith("follow-up-turn1")
    )
    assert follow_up_next_turns({}) == []
    first.text = "Није одржао реч. — Он не сдержал слово."
    score(first)

    (second,) = follow_up_next_turns({first.shot_id: first})

    assert second.exchanges == [{"question": first.source, "answer": first.text}]
    assert (
        f"Question 1: {first.source}\nYour answer 1: Није одржао реч. — Он не сдержал слово."
        in prompt_for(second)
    )
