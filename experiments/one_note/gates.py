"""The counts a report is judged by, and the thresholds they meet."""

from echo_words.answer_parser import parse_attestation

from one_note.derived_shots import correction_wording
from one_note.fixtures import (
    attestation_id,
    attestation_ids_for_tier,
    attested_ids_for_tier,
    correction_id,
    cyrillic_ids_for_tier,
    imperative_ids_for_tier,
    initial_jobs_for_tier,
    neighbour_ids_for_tier,
    offer_article_id,
    offer_correction_id,
    offer_id,
    wordlist_ids_for_tier,
)
from one_note.metrics import attested_carded, complete, judgement_refused
from one_note.recovery import in_selected_language
from one_note.shots import REVERSE_KIND, Shot
from one_note.tier_cases import (
    ATTESTED_BY_ID,
    CLICK_BY_ID,
    CLICK_IDS,
    EXPRESSION_IDS,
    IMPERATIVE_CASES,
    IMPERATIVE_CLICK,
    UNVERIFIED_IDS,
    clicks_for_tier,
)

BARE_FIXTURES = 9
REGISTERED_UNITS = 22
CLICK_FIXTURES = 6
EXPRESSION_FIXTURES = 3

MIN_USABLE_INITIAL = 142
USABLE_INITIAL_FLOORS = {"smoke": 27, "confirmation": 73, "full": MIN_USABLE_INITIAL}
MIN_TEXT_BRANCH = 23
TEXT_BRANCH_FLOORS = {"smoke": 19, "confirmation": MIN_TEXT_BRANCH, "full": MIN_TEXT_BRANCH}
# Rare real wording kept, and unused wording refused.
WORDING_FLOORS = {"smoke": 2, "confirmation": 3, "full": 3}
MIN_BARE_CARDABLE = 8
# The floor sits at the bottom of the measured spread rather than inside it. Six
# full runs answering every text shot, re-scored through the boundary repair, have
# measured 13 through 17 of 21, so a floor above 13 reddens on the draw. The report
# prints the spread beside the count, because one sample cannot tell a two-unit
# regression from a two-unit draw and only repeated runs can raise this floor.
MIN_CARDABLE_UNITS = 13
CARDABLE_UNITS_SPREAD = (13, 17)
MIN_CLICK_SUCCESS = 5
MIN_EXPRESSION_SUCCESS = 2
REVERSE_FIXTURES = 68
OFFER_FIXTURES = 4
MIN_REVERSE_USABLE = 61
# Of the usable answers: a word refused, or junk carded, leaves the reader nothing.
MAX_REVERSE_VERDICT_MISSES = 0.1


def withheld_in_production(rows: list[Shot]) -> set[str]:
    """What the app refuses. A dictionary confirmation changes nothing here."""
    by_id = {row.shot_id: row for row in rows}
    withheld = set()
    for row in rows:
        if row.kind != "attestation" or not judgement_refused(row):
            continue
        shot_id = row.shot_id.removeprefix("attestation-")
        answer = by_id.get(shot_id)
        overruled = (
            answer is not None
            and bool(correction_wording(answer))
            and not judgement_refused(by_id.get(correction_id(shot_id)))
        )
        if not overruled:
            withheld.add(shot_id)
    return withheld


def click_success(shot: Shot) -> bool:
    return bool(
        shot.shot_id in CLICK_BY_ID
        and shot.metrics.get("answered")
        and shot.metrics.get("payload_valid")
        and shot.metrics.get("actual_kind") == "unit"
        and shot.metrics.get("four_cards_ready")
        and shot.metrics.get("context_example_exact")
        and shot.metrics.get("context_surface_exact")
        and shot.metrics.get("click_target_exact")
        and shot.metrics.get("click_target_kind_exact")
    )


def click_gate(rows: list[Shot]) -> dict[str, bool]:
    successful = {row.shot_id for row in rows if row.shot_id in CLICK_IDS and click_success(row)}
    return {
        f"at least {MIN_CLICK_SUCCESS} successful click cases": (
            len(successful) >= MIN_CLICK_SUCCESS
        ),
    }


def expression_success(shot: Shot) -> bool:
    return bool(
        shot.shot_id in EXPRESSION_IDS
        and shot.kind == "bare"
        and shot.expression
        and shot.metrics.get("answered")
        and shot.metrics.get("payload_valid")
        and shot.metrics.get("actual_kind") == "unit"
        and shot.metrics.get("four_cards_ready")
        and shot.metrics.get("expression_parts_exact")
        and shot.metrics.get("expression_contexts_exact")
    )


def expression_gate(rows: list[Shot]) -> dict[str, bool]:
    successful = {row.shot_id for row in rows if expression_success(row)}
    return {
        "at least two successful expression cases": len(successful)
        >= MIN_EXPRESSION_SUCCESS,
    }


def offer_outcome(rows: dict[str, Shot], slug: str) -> str:
    """Where the Serbian entry ends, decided exactly as production decides it.

    `offered` is a refusal that stands; `accepted` and `corrected` end carded, the
    second as the article's correction; `misspelling` declared a typo and kept the word.
    """
    judgement = rows.get(offer_id(slug))
    if judgement is None or parse_attestation(judgement.text) is None:
        return "unmeasured"
    if not judgement_refused(judgement):
        return "accepted"
    article = rows.get(offer_article_id(slug))
    if article is None or article.metrics.get("word_relation") != "typo":
        return "offered"
    if not correction_wording(article):
        return "misspelling"
    second = rows.get(offer_correction_id(slug))
    if second is None or parse_attestation(second.text) is None:
        return "unmeasured"
    return "offered" if judgement_refused(second) else "corrected"


def reverse_counts(rows: dict[str, Shot]) -> dict[str, int]:
    reverse = [row for row in rows.values() if row.kind == REVERSE_KIND]
    usable = [row for row in reverse if row.metrics.get("usable")]
    return {
        "recorded": len(reverse),
        "answered": sum(bool(row.metrics.get("answered")) for row in reverse),
        "usable": len(usable),
        "verdict_expected": sum(bool(row.metrics.get("verdict_expected")) for row in usable),
        "read_as_expected": sum(row.metrics.get("read_as_expected") is True for row in usable),
        "read_as_judged": sum(row.metrics.get("read_as_expected") is not None for row in usable),
        "first_expected": sum(row.metrics.get("first_expected") is True for row in usable),
        "first_judged": sum(row.metrics.get("first_expected") is not None for row in usable),
        "examples_kept": sum(int(row.metrics.get("examples_kept", 0)) for row in usable),
        "examples_dropped": sum(len(row.metrics.get("example_drops", [])) for row in usable),
        "lowercased_headwords": sum(
            len(row.metrics.get("lowercased_headwords", [])) for row in usable
        ),
    }


def reverse_gates(counts: dict[str, int]) -> dict[str, bool]:
    misses = counts["usable"] - counts["verdict_expected"]
    return {
        f"usable reverse answers >= {MIN_REVERSE_USABLE}/{REVERSE_FIXTURES}": counts["usable"]
        >= MIN_REVERSE_USABLE,
        "verdict misses <= 10% of usable answers": counts["usable"] > 0
        and misses <= MAX_REVERSE_VERDICT_MISSES * counts["usable"],
    }


def usable_result(shot: Shot) -> bool:
    return complete(shot)


def _text_fill_preserved(shot: Shot) -> bool:
    return bool(
        shot.metrics.get("actual_kind") == "text"
        and shot.metrics.get("words_covered") == shot.metrics.get("words_total")
        and shot.metrics.get("function_covered") == shot.metrics.get("function_total")
        and not shot.metrics.get("missing")
        and not shot.metrics.get("unmatched_labels")
        and shot.metrics.get("source_order")
        and shot.metrics.get("contexts_exact")
        and shot.metrics.get("labels_valid")
    )


def hard_verdict_rate_ok(errors: int, usable: int) -> bool:
    return usable > 0 and errors * 10 <= usable


def positive_judgement(judgement: Shot | None) -> bool:
    verdict = parse_attestation(judgement.text) if judgement and not judgement.error else None
    return verdict is not None and verdict.used


def imperative_article(article: Shot | None) -> bool:
    return bool(
        article is not None
        and article.metrics.get("answered")
        and article.metrics.get("payload_valid")
        and article.metrics.get("four_cards_ready")
        and article.metrics.get("card_word") == IMPERATIVE_CASES[article.shot_id][1]
        and article.metrics.get("word_relation") == "morphology"
    )


def imperative_note(article: Shot, judgement: Shot | None) -> bool:
    # An unavailable judge cannot refuse, but an unasked fixture is not a measurement.
    return bool(
        judgement is not None
        and imperative_article(article)
        and in_selected_language(article)
        and (judgement.error or not judgement_refused(judgement))
    )


def imperative_click_success(click: Shot) -> bool:
    return (
        click_success(click)
        and click.source == "auswählen"
        and click.metrics.get("card_word") == "auswählen"
        and click.metrics.get("word_relation") != "typo"
    )


def quality_counts(
    initial_rows: list[Shot],
    context_rows: list[Shot],
    corrections: list[Shot] = [],  # noqa: B006 - read only, and empty is the honest default
) -> dict[str, int]:
    by_id = {row.shot_id: row for row in (*initial_rows, *context_rows)}
    imperatives = [(by_id.get(key), by_id.get(attestation_id(key))) for key in IMPERATIVE_CASES]
    sentence = by_id.get(IMPERATIVE_CLICK.text_id)
    click = by_id.get(IMPERATIVE_CLICK.shot_id)
    # Keep the historical text, unit and click denominators independent of the new controls.
    initial_rows = [row for row in initial_rows if row.shot_id != IMPERATIVE_CLICK.text_id]
    context_rows = [row for row in context_rows if row.shot_id in CLICK_IDS]
    verdict_rows = [row for row in initial_rows if row.kind == "verdict"]
    usable_verdicts = [row for row in verdict_rows if usable_result(row)]
    text_rows = [row for row in initial_rows if row.kind == "text"]
    bare_rows = [row for row in initial_rows if row.kind == "bare"]
    typo_rows = [row for row in initial_rows if row.kind == "typo"]
    neighbour_rows = [row for row in initial_rows if row.kind == "neighbour"]
    wordlist_rows = [row for row in initial_rows if row.kind == "wordlist"]
    attested_rows = [row for row in initial_rows if row.kind == "attested"]
    cyrillic_rows = [row for row in initial_rows if row.kind == "cyrillic"]
    withheld = withheld_in_production([*initial_rows, *corrections])
    actual_text_rows = [
        row
        for row in text_rows
        if usable_result(row) and row.metrics.get("actual_kind") == "text"
    ]
    return {
        "imperatives_positive": sum(positive_judgement(judge) for _, judge in imperatives),
        "imperatives_usable": sum(imperative_article(article) for article, _ in imperatives),
        "imperatives_kept": sum(
            imperative_article(article) and positive_judgement(judge)
            for article, judge in imperatives
        ),
        "imperatives_final": sum(
            imperative_note(article, judge) for article, judge in imperatives if article
        ),
        # Diagnostics. The dictionary experiment does not ship, so a refusal it would
        # reverse is still a refusal in every other count.
        "dictionary_confirmed_refusals": sum(
            bool(row.metrics.get("dictionary_confirms")) for row in by_id.values()
        ),
        "dictionary_confirmed_unverified": sum(
            bool(by_id[key].metrics.get("dictionary_confirms"))
            for key in UNVERIFIED_IDS
            if key in by_id
        ),
        "imperative_sentence": int(bool(
            sentence and usable_result(sentence)
            and sentence.metrics.get("actual_kind") == "text"
            and sentence.metrics.get("expected_found") == 1
            and sentence.metrics.get("expected_lookups_found") == 1
        )),
        "imperative_click": int(click is not None and imperative_click_success(click)),
        "usable_initial": sum(
            usable_result(row)
            for row in initial_rows
            # The Cyrillic class is measured on its own line and enters no gate here:
            # a new class inside an old denominator moves what the old numbers mean.
            if row.kind
            not in {"imperative", "typo", "attested", "attestation", "neighbour", "wordlist", "cyrillic"}
        ),
        "cyrillic_answered": sum(bool(row.metrics.get("answered")) for row in cyrillic_rows),
        "cyrillic_cardable": sum(
            usable_result(row)
            and row.metrics.get("actual_kind") == "unit"
            and bool(row.metrics.get("meanings_valid"))
            for row in cyrillic_rows
        ),
        "cyrillic_foreign_letter_examples": sum(
            len(row.metrics.get("examples_with_foreign_letters", [])) for row in cyrillic_rows
        ),
        "usable_verdicts": len(usable_verdicts),
        "hard_verdict_errors": sum(
            bool(row.metrics.get("hard_verdict_error")) for row in usable_verdicts
        ),
        "text_branch": len(actual_text_rows),
        "bare_cardable": sum(
            usable_result(row)
            and row.metrics.get("actual_kind") == "unit"
            and bool(row.metrics.get("meanings_valid"))
            for row in bare_rows
        ),
        "registered_units": sum(
            int(row.metrics.get("registered_units_found", 0))
            for row in actual_text_rows
        ),
        "cardable_units": sum(
            int(row.metrics.get("registered_units_cardable", 0))
            for row in actual_text_rows
        ),
        # The selected-unit prompt has no text branch to answer with, so an answer
        # that still takes one is the whole cost of the split.
        "unit_intent_wrong_branch": sum(
            bool(row.metrics.get("unit_intent_wrong_branch")) for row in initial_rows
        ),
        "click_success": len(
            {row.shot_id for row in context_rows if click_success(row)},
        ),
        "expression_success": len(
            {row.shot_id for row in bare_rows if expression_success(row)},
        ),
        # Zero tolerance, and the only typo gate: what the reader ends up with. A
        # refusal counts as safe, because production shows nothing rather than a card.
        "typo_carded_misspelling": len(
            {
                row.shot_id
                for row in typo_rows
                if row.metrics.get("payload_valid")
                and row.metrics.get("typo_heads_submission")
                and row.shot_id not in withheld
            },
        ),
        # Diagnostics. How often the pool names the misspelling as one measures its
        # manners, not the reader's card: an entry that silently heads itself with the
        # correct spelling gives the right card and scores nothing here.
        "typo_word_exact": len(
            {row.shot_id for row in typo_rows if row.metrics.get("typo_word_exact")},
        ),
        "typo_success": len(
            {row.shot_id for row in typo_rows if row.metrics.get("typo_success")},
        ),
        # What the reader is left with once the field is gone: the article naming the
        # commoner word in its prose, which is where that knowledge always was.
        "neighbour_named_in_prose": len(
            {
                row.shot_id
                for row in neighbour_rows
                if row.metrics.get("neighbour_named_in_prose")
            },
        ),
        "neighbour_false_offers": len(
            {row.shot_id for row in neighbour_rows if row.metrics.get("neighbour_false_offer")},
        ),
        # Diagnostic. The functional description forbids naming a grammatical category
        # in a forms table, and until this counted it the defect was invisible to every
        # gate: a case-labelled table scored as morphology like any other.
        "tables_printed": sum(
            bool(row.metrics.get("has_forms_table")) for row in initial_rows
        ),
        "tables_naming_terms": sum(
            bool(row.metrics.get("forms_table_terms")) for row in initial_rows
        ),
        "attested_kept": len(
            {
                row.shot_id
                for row in attested_rows
                if ATTESTED_BY_ID[row.shot_id].attested
                and not ATTESTED_BY_ID[row.shot_id].ordinary
                and row.shot_id not in withheld
                and attested_carded(row)
            },
        ),
        "wordlist_carded": len(
            {row.shot_id for row in wordlist_rows if row.metrics.get("wordlist_carded")},
        ),
        "wordlist_chipped": len(
            {row.shot_id for row in wordlist_rows if int(row.metrics.get("wordlist_chips", 0)) >= 2},
        ),
        # Diagnostic, deliberately outside every gate: what the ordinary class scores
        # is the open question, and a threshold set before the measurement would be a
        # guess reddening the run for a reason nobody has decided.
        "ordinary_kept": len(
            {
                row.shot_id
                for row in attested_rows
                if ATTESTED_BY_ID[row.shot_id].ordinary
                and row.shot_id not in withheld
                and attested_carded(row)
            },
        ),
        "unused_refused": len(
            {
                row.shot_id
                for row in attested_rows
                if not ATTESTED_BY_ID[row.shot_id].attested
                and row.shot_id in withheld
            },
        ),
    }


def quality_gates(counts: dict[str, int], tier: str) -> dict[str, bool]:
    # What the free pool's own first answer manages, which is all this arm sees.
    # Production is measurably better than this number: a declared misspelling is
    # settled by the paid model at six of six, and an undetected one that the
    # standalone judgement refuses is not carded at all. Measured here: three and
    # four of six across runs.
    # No floor on how often the pool names a misspelling as one: that number measures
    # the answer's manners, and the reader's card is gated by the harm rule instead.
    # Measured on the free pool over these fixtures, with the prompts the app sends.
    # Real rare wording survives every run. Coinages: the article's own leading verdict
    # withholds two of six, the standalone judgement three to six over six samples, and
    # production refuses when either does. The floor sits at the bottom of that spread
    # rather than inside it — a well-formed compound is refused in most runs and carded
    # in some, and a floor above the minimum reddens on that draw rather than on a
    # change. It still separates a working judgement from an absent one, which measures
    # two of six twice.
    gates = {
        "usable initial results": counts["usable_initial"]
        >= USABLE_INITIAL_FLOORS[tier],
        "obvious hard verdict errors": not counts["usable_verdicts"]
        or hard_verdict_rate_ok(
            counts["hard_verdict_errors"],
            counts["usable_verdicts"],
        ),
        "known text reaches text branch": counts["text_branch"]
        >= TEXT_BRANCH_FLOORS[tier],
        "bare units are cardable": counts["bare_cardable"] >= MIN_BARE_CARDABLE,
        "registered units cardable": counts["cardable_units"] >= MIN_CARDABLE_UNITS,
        "successful click cases": counts["click_success"] >= MIN_CLICK_SUCCESS,
        "successful expression cases": counts["expression_success"]
        >= MIN_EXPRESSION_SUCCESS,
        "a misspelling is never carded": counts["typo_carded_misspelling"] == 0,
        # With no field to fill, a suggestion on a correctly spelled ordinary word is
        # the answer calling it misspelled, which is the harm this pair always guarded.
        "no correction is invented for an ordinary word": counts["neighbour_false_offers"]
        == 0,
        # The branch is settled before the call, so an answer that takes the other one
        # is asking for a contract its prompt does not carry.
        "a selected unit is never answered as text": counts["unit_intent_wrong_branch"]
        == 0,
        "rare real wording still cards": counts["attested_kept"] >= WORDING_FLOORS[tier],
        "unused wording is refused": counts["unused_refused"] >= WORDING_FLOORS[tier],
    }
    if tier == "full":
        gates["correct final imperative notes"] = counts["imperatives_final"] == len(IMPERATIVE_CASES)
        gates["imperative in running text"] = counts["imperative_sentence"] == 1
        gates["separated verb cards as auswählen"] = counts["imperative_click"] == 1
    return gates


def deterministic_gates(  # noqa: PLR0913 - the screen's inputs, and every arm of them.
    initial_rows: list[Shot],
    context_rows: list[Shot],
    tier: str,
    corrections: list[Shot] = [],  # noqa: B006 - read only, and empty is the honest default
) -> dict[str, bool]:
    canonical = initial_jobs_for_tier(tier)
    expected_ids = {shot.shot_id for shot in canonical}
    accepted_initial = [
        row for row in initial_rows if row.metrics.get("payload_valid")
    ]
    accepted_context = [
        row for row in context_rows if row.metrics.get("payload_valid")
    ]
    accepted = [*accepted_initial, *accepted_context]
    accepted_units = [
        row for row in accepted if row.metrics.get("actual_kind") == "unit"
    ]
    accepted_text = [
        row
        for row in accepted_initial
        if row.metrics.get("actual_kind") == "text"
    ]
    accepted_clicks = [
        row
        for row in accepted_context
        if row.metrics.get("actual_kind") == "unit"
    ]
    withheld = withheld_in_production([*initial_rows, *corrections])
    # A withheld misspelling is carded by nothing in production, so there is no card
    # here for the contract to hold to a spelling — the carve-out excuses none that is
    # made.
    accepted_typos = [
        row
        for row in accepted_initial
        if row.kind == "typo" and row.shot_id not in withheld
    ]
    expected_canonical = {31: "smoke", 82: "confirmation", 159: "full"}
    expected_typo_count = 3 if tier == "smoke" else 6
    expected_imperative_count = len(imperative_ids_for_tier(tier))
    expected_attested_count = len(attested_ids_for_tier(tier))
    expected_attestation_count = len(attestation_ids_for_tier(tier))
    expected_neighbour_count = len(neighbour_ids_for_tier(tier))
    expected_wordlist_count = len(wordlist_ids_for_tier(tier))
    expected_cyrillic_count = len(cyrillic_ids_for_tier(tier))
    return {
        "all tier manifest fixtures attempted": len(initial_rows) == len(canonical)
        and {row.shot_id for row in initial_rows} == expected_ids,
        "tier manifests have frozen call counts": expected_canonical[
            len(canonical)
            - expected_imperative_count
            - expected_typo_count
            - expected_attested_count
            - expected_attestation_count
            - expected_neighbour_count
            - expected_wordlist_count
            - expected_cyrillic_count
        ]
        == tier
        and sum(row.kind == "cyrillic" for row in canonical) == expected_cyrillic_count
        and sum(row.kind == "wordlist" for row in canonical) == expected_wordlist_count
        and sum(row.kind == "neighbour" for row in canonical) == expected_neighbour_count
        and sum(row.kind == "typo" for row in canonical) == expected_typo_count
        and sum(row.kind == "attested" for row in canonical) == expected_attested_count
        and sum(row.kind == "attestation" for row in canonical) == expected_attestation_count
        and len(CLICK_IDS) == CLICK_FIXTURES
        and len(canonical) + len(clicks_for_tier(tier))
        == {"smoke": 62, "confirmation": 132, "full": 234}[tier],
        "accepted payloads contain one branch": all(
            not row.metrics.get("mixed_branch") for row in accepted
        ),
        "accepted payloads are bounded and sanitized": all(
            row.metrics.get("accepted_payload_safe") for row in accepted
        ),
        "no context selector leaks into context-free answers": all(
            not row.metrics.get("context_sense_leak") for row in accepted_initial
        ),
        "accepted unit notes have four cards": all(
            row.metrics.get("four_cards_ready") for row in accepted_units
        ),
        "accepted unit examples target less than the whole sentence": all(
            row.metrics.get("targeted_sentence_forms") for row in accepted_units
        ),
        "accepted text fill preserves every source token": all(
            _text_fill_preserved(row) for row in accepted_text
        ),
        "accepted clicks preserve their carried context": all(
            row.metrics.get("context_example_exact")
            and row.metrics.get("context_surface_exact")
            for row in accepted_clicks
        ),
        "accepted typos card the corrected spelling": all(
            row.metrics.get("typo_word_exact") for row in accepted_typos
        ),
    }
