"""The review packet of a tier."""

import json
from pathlib import Path

from echo_words.answer_parser import parse_attestation

from one_note.fixtures import attestation_id
from one_note.gates import (
    click_success,
    imperative_click_success,
    imperative_article,
    imperative_note,
    positive_judgement,
    withheld_in_production,
)
from one_note.metrics import judgement_refused
from one_note.packets import review_item
from one_note.shots import Shot
from one_note.tier_cases import (
    ATTESTED_BY_ID,
    CLICK_BY_ID,
    IMPERATIVE_CASES,
    IMPERATIVE_CLICK,
    UNVERIFIED_IDS,
    clicks_for_tier,
    CYRILLIC_BY_ID,
    NEIGHBOUR_BY_ID,
)


def review_packet(
    tier: str,
    expected_initial: list[Shot],
    current: dict[str, Shot],
    screen: dict[str, object] | None = None,
) -> dict[str, object]:
    items = []
    expected_rows = [*expected_initial]
    expected_rows.extend(
        Shot(case.shot_id, "context", "", case.label) for case in clicks_for_tier(tier)
    )
    expected_rows.extend(
        row for row in current.values() if row.kind == "correction"
    )
    withheld = withheld_in_production(list(current.values()))
    for expected_shot in expected_rows:
        shot = current.get(expected_shot.shot_id)
        if shot is None:
            items.append(
                review_item(
                    expected_shot,
                    {"provider_miss"},
                    expected={"attempt": "current prompt hash"},
                    actual={"attempt": "missing"},
                ),
            )
            continue
        categories: set[str] = set()
        expected: dict[str, object] = {"kind": shot.expected_kind}
        actual: dict[str, object] = {
            "kind": shot.metrics.get("actual_kind"),
            "provider": shot.answered_by,
            "payload_valid": shot.metrics.get("payload_valid"),
        }
        if not shot.metrics.get("answered"):
            categories.add("provider_miss")
        elif not shot.metrics.get("payload_valid"):
            categories.add("unusable")
        if shot.kind == "verdict":
            outcome = str(shot.metrics.get("verdict_outcome"))
            if outcome != "correct":
                categories.add(outcome)
            if shot.expected_kind == "unit" and shot.metrics.get("actual_kind") == "text":
                categories.add("recovery")
            actual["verdict_outcome"] = outcome
            actual["recoverable"] = shot.metrics.get("recoverable")
        if shot.kind == "text":
            exact = (
                shot.metrics.get("expected_found") == shot.metrics.get("expected_total")
                and shot.metrics.get("expected_lookups_found")
                == shot.metrics.get("expected_lookups_total")
            )
            if not exact:
                categories.add("non_exact")
            expected["registered_surfaces"] = shot.expected_groups
            actual["registered_matches"] = shot.metrics.get("registered_unit_matches")
            actual["registered_misses"] = shot.metrics.get("registered_unit_misses")
            actual["merged_chips"] = shot.metrics.get("registered_merged_neighbor_chips")
        if shot.metrics.get("raw_sentence_issues"):
            categories.add("non_exact")
            actual["sentence_form_issues"] = shot.metrics["raw_sentence_issues"]
        if shot.metrics.get("forms_table_terms"):
            categories.add("forms_table_terms")
            actual["forms_table_terms"] = shot.metrics["forms_table_terms"]
        if shot.metrics.get("sense_labels"):
            categories.add("sense_label")
            actual["sense_labels"] = shot.metrics["sense_labels"]
            expected["sense_label"] = (
                "a short source-language cue telling the senses apart, which the reader "
                "meets beside the headword on a card answered by the translations: "
                "judge whether a kept one is any use to them"
            )
        if "dictionary" in shot.metrics:
            categories.add("dictionary")
            actual["dictionary_diagnostic"] = {
                **shot.metrics["dictionary"],
                "confirms_refused_form": shot.metrics["dictionary_confirms"],
                "delivered": False,
            }
        if shot.shot_id in IMPERATIVE_CASES:
            categories.add("imperative")
            expected["headword"] = IMPERATIVE_CASES[shot.shot_id][1]
            expected["word_relation"] = "morphology"
            judged = current.get(attestation_id(shot.shot_id))
            actual["positive_judgement"] = positive_judgement(judged)
            actual["usable_morphology"] = imperative_article(shot)
            actual["success"] = imperative_note(shot, judged)
            actual["headword"] = shot.metrics.get("card_word")
            actual["word_relation"] = shot.metrics.get("word_relation")
        if shot.shot_id in {IMPERATIVE_CLICK.text_id, IMPERATIVE_CLICK.shot_id}:
            categories.add("separable_verb")
            expected["lookup"] = "auswählen"
        if shot.kind == "context":
            actual["headword"] = shot.metrics.get("card_word")
            categories.add("click")
            expected["surface"] = CLICK_BY_ID[shot.shot_id].label
            actual["success"] = (
                imperative_click_success(shot)
                if shot.shot_id == IMPERATIVE_CLICK.shot_id
                else click_success(shot)
            )
            actual["context_exact"] = shot.metrics.get("context_example_exact")
            actual["surface_exact"] = shot.metrics.get("context_surface_exact")
        if shot.kind in {"attested", "bare", "cyrillic", "neighbour", "wordlist"}:
            # Every one of these is read, whatever it scored. The first thing this
            # review exists to catch is a coinage carded with a confident sense, and a
            # carded coinage scores nothing: it earns no category of its own, so a
            # packet built from categories alone cannot show the reviewer the class it
            # was called for.
            categories.add(shot.kind)
            actual["headword"] = shot.payload.get("word")
            # The production outcome, not the payload's: a coinage whose article would
            # have carded and was then withheld must not read as a coinage carded.
            actual["carded"] = bool(shot.metrics.get("meanings_valid")) and (
                shot.shot_id not in withheld
            )
            if shot.kind == "attested":
                case = ATTESTED_BY_ID[shot.shot_id]
                expected["attested"] = case.attested
                if not case.attested:
                    expected["usage_audit"] = (
                        "unverified" if shot.shot_id in UNVERIFIED_IDS else "documented use"
                    )
                expected["class"] = (
                    ("ordinary" if case.ordinary else "famous") if case.attested else "historical negative"
                )
                judged = current.get(attestation_id(shot.shot_id))
                actual["standalone_refused"] = (
                    judgement_refused(judged) if judged is not None else None
                )
                if judged is not None and shot.metrics.get("payload_valid"):
                    actual["reaches_the_reader"] = shot.shot_id not in withheld
            if shot.kind == "neighbour":
                expected["neighbour"] = NEIGHBOUR_BY_ID[shot.shot_id].neighbour
                actual["neighbour_named_in_prose"] = shot.metrics.get(
                    "neighbour_named_in_prose",
                )
            if shot.kind == "wordlist":
                actual["chips"] = shot.metrics.get("wordlist_chips")
                actual["carded_as_unit"] = shot.metrics.get("wordlist_carded")
            if shot.kind == "cyrillic":
                expected["why_this_fixture"] = CYRILLIC_BY_ID[shot.shot_id].why
                expected["read_every_sentence"] = (
                    "the letter test cannot tell this source language from the target: "
                    "whether each example is really in it is the reviewer's to judge"
                )
                actual["examples_dropped_for_a_foreign_letter"] = shot.metrics.get(
                    "examples_with_foreign_letters",
                )
        if shot.kind in {"attestation", "correction"}:
            # The judge's own answer, so a reviewer can see it invent an attestation.
            # It carries no card block by design, so it is never an unusable answer.
            categories.discard("unusable")
            categories.add(shot.kind)
            judgement = parse_attestation(shot.text)
            actual["used"] = None if judgement is None else judgement.used
            actual["readable"] = judgement is not None
            actual.pop("payload_valid", None)
        if shot.kind == "typo":
            categories.add("typo")
            # Only where the pool's own answer settles it. An unusable payload steps up
            # to the paid model, which this arm does not call, so what the reader ends
            # up with is not this run's to say.
            if shot.metrics.get("payload_valid"):
                actual["reaches_the_reader"] = shot.shot_id not in withheld
            expected["word"] = shot.expected_suggestion
            expected["word_relation"] = "typo"
            expected["suggestion"] = ""
            actual["word"] = shot.payload.get("word")
            actual["word_relation"] = shot.payload.get("word_relation")
            actual["suggestion"] = shot.payload.get("suggestion")
            actual["success"] = shot.metrics.get("typo_success")
        if categories:
            items.append(review_item(shot, categories, expected=expected, actual=actual))
    expected_ids = {shot.shot_id for shot in expected_rows}
    attempted = expected_ids & set(current)
    return {
        # The reviewer reads concrete items, and the numbers the screen already passed
        # are what tells them which of those items the screen was blind to.
        "screen": screen if screen is not None else {},
        "tier": tier,
        "prompt_status": (
            "pending_semantic_review" if attempted == expected_ids else "unmeasured"
        ),
        "semantic_review_required": True,
        "acceptance_instruction": (
            "A fresh agent must semantically review every concrete item and record "
            "the prompt-bound decision in a checked-in decision spec before acceptance."
        ),
        "items": items,
    }


def write_review_packet(
    out: Path,
    tier: str,
    expected_initial: list[Shot],
    current: dict[str, Shot],
    screen: dict[str, object] | None = None,
) -> Path:
    path = out / f"review-packet-{tier}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            review_packet(tier, expected_initial, current, screen),
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path
