"""The printed screen of a tier."""

from collections import Counter
from pathlib import Path

from one_note.fixtures import (
    attested_ids_for_tier,
    canonical_ids_for_tier,
    cyrillic_ids_for_tier,
    initial_jobs_for_tier,
    initial_shots,
    neighbour_ids_for_tier,
    typo_ids_for_tier,
    wordlist_ids_for_tier,
)
from one_note.gates import (
    BARE_FIXTURES,
    CARDABLE_UNITS_SPREAD,
    CLICK_FIXTURES,
    EXPRESSION_FIXTURES,
    MIN_BARE_CARDABLE,
    MIN_CARDABLE_UNITS,
    MIN_CLICK_SUCCESS,
    MIN_EXPRESSION_SUCCESS,
    REGISTERED_UNITS,
    TEXT_BRANCH_FLOORS,
    USABLE_INITIAL_FLOORS,
    WORDING_FLOORS,
    deterministic_gates,
    quality_counts,
    quality_gates,
    usable_result,
)
from one_note.metrics import judgement_refused
from one_note.recordings import matches_canonical, read, read_arms
from one_note.recovery import replay_recovery
from one_note.shots import Shot, asks_for_unit
from one_note.tier_cases import (
    ATTESTED_BY_ID,
    IMPERATIVE_CASES,
    IMPERATIVE_CLICK,
    NEIGHBOUR_BY_ID,
    NO_COMBINATION_SHOTS,
    clicks_for_tier,
)
from one_note.tier_packet import write_review_packet


def ratio(rows: list[Shot], key: str) -> str:
    passed = sum(bool(row.metrics.get(key)) for row in rows)
    return f"{passed}/{len(rows)} ({passed / len(rows):.0%})" if rows else "-"


def percentile(values: list[float], rank: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round((rank / 100) * (len(ordered) - 1))))
    return ordered[index]


def report_verdict(rows: list[Shot]) -> None:
    usable = [row for row in rows if usable_result(row)]
    matrix = Counter(
        (row.expected_kind, row.metrics.get("actual_kind")) for row in usable
    )
    print("UNDECIDED SUBMIT BOX → MODEL VERDICT")
    print(f"  usable verdicts              {len(usable)}/{len(rows)}")
    print("  raw confusion matrix")
    print(f"  unit → unit                  {matrix['unit', 'unit']}")
    print(f"  unit → text                  {matrix['unit', 'text']}")
    print(f"  text → unit                  {matrix['text', 'unit']}")
    print(f"  text → text                  {matrix['text', 'text']}")
    print(f"  article/verdict agreement    {ratio(usable, 'article_matches')}")
    context_clean = sum(
        not row.metrics.get("context_sense_leak") for row in usable
    )
    print(f"  context_sense absent         {context_clean}/{len(usable)}")
    false_text = [
        row
        for row in usable
        if row.expected_kind == "unit" and row.metrics.get("actual_kind") == "text"
    ]
    print(f"  false-text exact lookup      {ratio(false_text, 'recoverable')}")
    print(f"  false-text first exact lookup {ratio(false_text, 'first_lookup_exact')}")
    outcomes = Counter(str(row.metrics.get("verdict_outcome")) for row in rows)
    print("  tolerant interpretation")
    print(f"  correct                      {outcomes['correct']}")
    print(f"  acceptable boundary          {outcomes['acceptable']}")
    print(f"  ambiguous/defensible         {outcomes['ambiguous']}")
    print(f"  hard errors                  {outcomes['hard_error']}")
    print(f"  unusable                     {outcomes['unusable']}")
    for outcome in ("acceptable", "ambiguous", "hard_error"):
        disagreements = [
            row for row in rows if row.metrics.get("verdict_outcome") == outcome
        ]
        if disagreements:
            labels = ", ".join(
                f"{row.shot_id} ({row.metrics.get('actual_kind')})"
                for row in disagreements
            )
            print(f"    {outcome}: {labels}")
    for lang in ("en", "de", "sr"):
        subset = [row for row in usable if row.lang == lang]
        correct = sum(row.metrics.get("verdict_correct") for row in subset)
        hard = sum(row.metrics.get("hard_verdict_error") for row in subset)
        print(f"  {lang} exact / hard errors      {correct}/{len(subset)} / {hard}")
    print()


def report_arm(
    rows: list[Shot],
    index: int,
    canonical_jobs: dict[str, Shot],
) -> None:
    verdict_rows = [row for row in rows if row.kind == "verdict"]
    serbian = [row for row in rows if row.lang == "sr"]
    current = bool(rows) and all(
        (canonical := canonical_jobs.get(row.shot_id)) is not None
        and matches_canonical(row, canonical)
        for row in rows
    )
    suffix = " — production prompt" if current else " — archived prompt"
    print(f"PROMPT ARM v{index}{suffix}")
    print(f"  recorded attempts             {len(rows)}/157")
    print(f"  provider answers              {ratio(rows, 'answered')}")
    print(f"  parseable payload             {ratio(rows, 'payload_valid')}")
    # `payload_valid` counts answers `extract_answer` repaired into shape, so on its
    # own it overstates how often a model produces JSON that conforms.
    print(f"    of which repaired first     {ratio(rows, 'payload_repaired')}")
    print(f"  Serbian provider answers      {ratio(serbian, 'answered')}")
    print(f"  Serbian parseable payload     {ratio(serbian, 'payload_valid')}")
    report_verdict(verdict_rows)


def _print_availability(
    current_initial: list[Shot], wanted_ids: set[str], usable: int, tier: str,
) -> None:
    missing = wanted_ids - {row.shot_id for row in current_initial}
    initial_total = len(wanted_ids)
    print("CURRENT ATTEMPTS AND AVAILABILITY")
    print(f"  tier initial IDs              {len(current_initial)}/{initial_total}")
    print(
        "  provider answers              "
        f"{sum(bool(row.metrics.get('answered')) for row in current_initial)}"
        f"/{initial_total}",
    )
    print(
        "  parseable payloads            "
        f"{sum(bool(row.metrics.get('payload_valid')) for row in current_initial)}"
        f"/{initial_total}",
    )
    print(
        f"  usable canonical results      {usable}"
        f"/{len(canonical_ids_for_tier(tier))}",
    )
    if missing:
        print("  missing current IDs           " + ", ".join(sorted(missing)))
    print()


def _print_contracts(hard: dict[str, bool]) -> None:
    print("DETERMINISTIC CONTRACTS — ZERO TOLERANCE")
    for name, passed in hard.items():
        print(f"  {'PASS' if passed else 'FAIL':4}  {name}")
    print()


def _print_quality_diagnostics(counts: dict[str, int], tier: str) -> None:
    wordlist_total = len(wordlist_ids_for_tier(tier))
    if wordlist_total:
        print(
            f"  word list carded as a unit    {counts['wordlist_carded']}/{wordlist_total}"
            f"  ·  reader keeps chips {counts['wordlist_chipped']}/{wordlist_total}"
            "  (diagnostic, gates nothing)",
        )
    cyrillic_total = len(cyrillic_ids_for_tier(tier))
    if cyrillic_total:
        print(
            "  a Cyrillic source language cards "
            f"{counts['cyrillic_cardable']}/{cyrillic_total}"
            "  ·  examples dropped for a letter it cannot spell "
            f"{counts['cyrillic_foreign_letter_examples']}"
            "  (diagnostic; the sentences themselves are the reviewer's to read)",
        )
    ordinary_total = sum(1 for i in attested_ids_for_tier(tier) if ATTESTED_BY_ID[i].ordinary)
    if ordinary_total:
        print(
            "  ordinary real wording still cards "
            f"{counts['ordinary_kept']}/{ordinary_total}  (diagnostic, gates nothing)",
        )
    if counts["tables_printed"]:
        print(
            "  forms tables naming a grammatical category "
            f"{counts['tables_naming_terms']}/{counts['tables_printed']}"
            "  (diagnostic, gates nothing)",
        )


def _print_quality(
    counts: dict[str, int],
    quality: dict[str, bool],
    tier: str,
    current_initial: list[Shot],
    wanted_initial: list[Shot],
) -> None:
    print("MODEL QUALITY — AGGREGATE THRESHOLDS")
    quality_lines = (
        (
            "usable initial results",
            counts["usable_initial"],
            len(canonical_ids_for_tier(tier)),
            f">= {USABLE_INITIAL_FLOORS[tier]}",
        ),
        (
            "obvious hard verdict errors",
            counts["hard_verdict_errors"],
            counts["usable_verdicts"],
            "<= 10% of usable verdicts",
        ),
        (
            "known text reaches text branch",
            counts["text_branch"],
            sum(row.kind == "text" and row.shot_id != IMPERATIVE_CLICK.text_id for row in wanted_initial),
            f">= {TEXT_BRANCH_FLOORS[tier]}",
        ),
        (
            "bare units are cardable",
            counts["bare_cardable"],
            BARE_FIXTURES,
            f">= {MIN_BARE_CARDABLE}",
        ),
        (
            "registered units cardable",
            counts["cardable_units"],
            REGISTERED_UNITS,
            f">= {MIN_CARDABLE_UNITS}",
        ),
        (
            "successful click cases",
            counts["click_success"],
            CLICK_FIXTURES,
            f">= {MIN_CLICK_SUCCESS}",
        ),
        (
            "successful expression cases",
            counts["expression_success"],
            EXPRESSION_FIXTURES,
            f">= {MIN_EXPRESSION_SUCCESS}",
        ),
        (
            "a misspelling is never carded",
            counts["typo_carded_misspelling"],
            len(typo_ids_for_tier(tier)),
            "== 0",
        ),
        (
            "no correction is invented for an ordinary word",
            counts["neighbour_false_offers"],
            len(neighbour_ids_for_tier(tier)),
            "== 0",
        ),
        (
            "a selected unit is never answered as text",
            counts["unit_intent_wrong_branch"],
            len([
                row
                for row in current_initial
                if asks_for_unit(row) and row.kind != "attestation"
            ]),
            "== 0",
        ),
        (
            "rare real wording still cards",
            counts["attested_kept"],
            sum(
                1
                for i in attested_ids_for_tier(tier)
                if ATTESTED_BY_ID[i].attested and not ATTESTED_BY_ID[i].ordinary
            ),
            f">= {WORDING_FLOORS[tier]}",
        ),
        (
            "unused wording is refused",
            counts["unused_refused"],
            sum(1 for i in attested_ids_for_tier(tier) if not ATTESTED_BY_ID[i].attested),
            f">= {WORDING_FLOORS[tier]}",
        ),
    )
    if tier == "full":
        print("  imperative diagnostics out of four")
        print(f"    explicit positive judgements {counts['imperatives_positive']}")
        print(f"    usable morphology articles   {counts['imperatives_usable']}")
        print(f"    both on the same input       {counts['imperatives_kept']}")
        quality_lines += (
            ("correct final imperative notes", counts["imperatives_final"], len(IMPERATIVE_CASES), "== 4"),
            ("imperative in running text", counts["imperative_sentence"], 1, "== 1"),
            ("separated verb cards as auswählen", counts["imperative_click"], 1, "== 1"),
        )
    _print_quality_diagnostics(counts, tier)
    for name, numerator, denominator, threshold in quality_lines:
        passed = quality[name]
        print(
            f"  {'PASS' if passed else 'FAIL':4}  {name:<36} "
            f"{numerator}/{denominator}; {threshold}",
        )
    print()


def _print_diagnostics(current_initial: list[Shot], context_rows: list[Shot]) -> None:
    text_rows = [
        row for row in current_initial
        if row.kind == "text" and row.shot_id != IMPERATIVE_CLICK.text_id
    ]
    actual_text_rows = [
        row for row in text_rows if row.metrics.get("actual_kind") == "text"
    ]
    print("DIAGNOSTICS — NOT QUALITY GATES")
    labelled = [
        row
        for row in (*current_initial, *context_rows)
        if row.metrics.get("sense_labels") and usable_result(row)
    ]
    if labelled:
        offered = sum(int(row.metrics.get("sense_labels_offered", 0)) for row in labelled)
        kept = sum(int(row.metrics.get("sense_labels_kept", 0)) for row in labelled)
        print(
            f"  sense labels usable on a bare front {kept}/{offered}"
            f" over {len(labelled)} polysemous answers"
            "  (diagnostic; production empties the rest)",
        )
    words_total = sum(int(row.metrics.get("words_total", 0)) for row in actual_text_rows)
    words_covered = sum(
        int(row.metrics.get("words_covered", 0)) for row in actual_text_rows
    )
    function_total = sum(
        int(row.metrics.get("function_total", 0)) for row in actual_text_rows
    )
    function_covered = sum(
        int(row.metrics.get("function_covered", 0)) for row in actual_text_rows
    )
    expected_found = sum(int(row.metrics.get("expected_found", 0)) for row in text_rows)
    lookup_found = sum(
        int(row.metrics.get("expected_lookups_found", 0)) for row in text_rows
    )
    merged = [
        (row.shot_id, item)
        for row in actual_text_rows
        for item in row.metrics.get("registered_merged_neighbor_chips", [])
    ]
    print(f"  accepted-text source tokens   {words_covered}/{words_total}")
    print(f"  accepted-text function words  {function_covered}/{function_total}")
    print(f"  exact raw dictionary labels   {lookup_found}/{REGISTERED_UNITS}")
    print(f"  exact source boundaries       {expected_found}/{REGISTERED_UNITS}")
    print(f"  merged-neighbor chips         {len(merged)}")
    for shot_id, item in merged:
        print(f"    {shot_id}: {item['chip']} -> {', '.join(item['contains'])}")
    negatives = [
        row for row in actual_text_rows if row.shot_id in NO_COMBINATION_SHOTS
    ]
    print(f"  optional-chip controls empty  {ratio(negatives, 'negative_control_clean')}")
    print(f"  article/verdict agreement     {ratio([r for r in current_initial if usable_result(r)], 'article_matches')}")
    print(f"  strict article format         {ratio(current_initial, 'format_ok')}\n")


def _print_vocab(current_initial: list[Shot], context_rows: list[Shot]) -> None:
    vocab_rows = [
        *(row for row in current_initial if row.kind == "bare"),
        *context_rows,
    ]
    required_morph = [row for row in vocab_rows if row.expects_morphology]
    print("VOCAB/CLICK DETAIL")
    print(f"  parseable unit payload        {ratio(vocab_rows, 'payload_valid')}")
    print(f"  every meaning cardable        {ratio(vocab_rows, 'meanings_valid')}")
    print(f"  four card fronts ready        {ratio(vocab_rows, 'four_cards_ready')}")
    print(f"  sense chips ready             {ratio(vocab_rows, 'sense_chips_ready')}")
    print(f"  usage present                 {ratio(vocab_rows, 'usage')}")
    print(f"  origin present                {ratio(vocab_rows, 'origin')}")
    # Where an origin is asked for unconditionally, the answers that have none supply
    # one anyway: a wolf-lupa story for Lupe, viel + leicht for a misspelling. These
    # are the fixtures with nothing to tell, so the share here is the invention rate.
    invented_risk = [
        row
        for row in current_initial
        if row.metrics.get("actual_kind") == "unit"
        and (
            row.kind == "typo"
            or (row.kind == "attested" and not ATTESTED_BY_ID[row.shot_id].attested)
        )
    ]
    print(f"    on coinages and misspellings {ratio(invented_risk, 'origin')}")
    print(f"  required morphology present   {ratio(required_morph, 'morphology')}")
    print(f"  clicked context is example 1  {ratio(context_rows, 'context_example_exact')}")
    print(f"  clicked surface exact         {ratio(context_rows, 'context_surface_exact')}")
    print(f"  click has no components       {ratio(context_rows, 'context_segments_empty')}\n")
    expression_rows = [row for row in vocab_rows if row.kind == "bare" and row.expression]
    print(f"  expression parts exact        {ratio(expression_rows, 'expression_parts_exact')}")
    print(f"  expression contexts exact     {ratio(expression_rows, 'expression_contexts_exact')}\n")


def _print_registered_units(counts: dict[str, int]) -> None:
    print("REGISTERED UNITS")
    print(f"  cardable units                {counts['cardable_units']}/{REGISTERED_UNITS}")
    print(f"  distinct units found          {counts['registered_units']}/{REGISTERED_UNITS}")
    print(f"  measured spread across runs   {CARDABLE_UNITS_SPREAD[0]}-{CARDABLE_UNITS_SPREAD[1]}")
    print(f"  floor, at the spread's bottom {MIN_CARDABLE_UNITS}\n")


def _print_typos(current_initial: list[Shot]) -> None:
    typo_rows = [row for row in current_initial if row.kind == "typo"]
    print("TYPO DETAIL — diagnostics; the reader's outcome is gated above")
    print(f"  entry is about the right word {ratio(typo_rows, 'typo_word_exact')}")
    print(f"  headed by the mistyped word   {ratio(typo_rows, 'typo_heads_submission')}")
    print(f"  typo relation declared        {ratio(typo_rows, 'typo_relation_exact')}")
    print(f"  no redundant suggestion       {ratio(typo_rows, 'typo_suggestion_exact')}")
    print(f"  named as a typo and corrected {ratio(typo_rows, 'typo_success')}\n")


def _print_neighbours(current_initial: list[Shot]) -> None:
    neighbour_rows = [row for row in current_initial if row.kind == "neighbour"]
    wanted = [row for row in neighbour_rows if NEIGHBOUR_BY_ID[row.shot_id].neighbour]
    ordinary = [row for row in neighbour_rows if not NEIGHBOUR_BY_ID[row.shot_id].neighbour]
    print("NEAR-NEIGHBOUR DETAIL — what the dropped field cost the reader")
    print(f"  commoner word named in prose  {ratio(wanted, 'neighbour_named_in_prose')}")
    print(f"  article stayed on submission  {ratio(wanted, 'neighbour_kept_submission')}")
    print(f"  ordinary word left alone      "
          f"{sum(not row.metrics.get('neighbour_offered') for row in ordinary)}/{len(ordinary)}\n")


def _print_corrections(corrections: list[Shot]) -> None:
    print("SECOND JUDGEMENT — the correction put in place of a refused wording")
    print(f"  corrections asked about       {len(corrections)}")
    print(
        "  vouched for, so the note ships "
        f"{sum(not judgement_refused(row) for row in corrections)}/{len(corrections)}\n",
    )


def _print_serbian(current_initial: list[Shot], wanted_initial: list[Shot]) -> None:
    serbian = [row for row in current_initial if row.lang == "sr" and row.kind != "typo"]
    serbian_verdicts = [row for row in serbian if row.kind == "verdict"]
    print("SERBIAN SLICE — REPORT ONLY")
    serbian_total = sum(
        row.lang == "sr" and row.kind != "typo" for row in wanted_initial
    )
    print(f"  current attempts              {len(serbian)}/{serbian_total}")
    print(
        "  provider answers              "
        f"{sum(bool(row.metrics.get('answered')) for row in serbian)}/{serbian_total}",
    )
    print(
        f"  usable results                {sum(usable_result(row) for row in serbian)}"
        f"/{serbian_total}",
    )
    print(f"  exact verdicts                {ratio(serbian_verdicts, 'verdict_correct')}")
    print(f"  hard verdict errors           {ratio(serbian_verdicts, 'hard_verdict_error')}")
    print(f"  article format clean          {ratio(serbian, 'format_ok')}")


def _print_latency(rows: list[Shot]) -> None:
    answered = [row for row in rows if not row.error and row.t_total is not None]
    times = [row.t_total for row in answered if row.t_total is not None]
    if times:
        print(f"\nWHOLE-ANSWER LATENCY over {len(times)} answers")
        print(f"  p50 {percentile(times, 50):.1f}s  p90 {percentile(times, 90):.1f}s  "
              f"p95 {percentile(times, 95):.1f}s  max {max(times):.1f}s")
    starts = [row.t_first for row in answered if row.t_first is not None]
    if starts:
        print(f"  first delta p50 {percentile(starts, 50):.2f}s  "
              f"p90 {percentile(starts, 90):.2f}s  max {max(starts):.2f}s")
    replaced = [row for row in rows if row.replaced_from]
    print(f"  races replaced {len(replaced)}/{len(rows)}")
    for row in replaced:
        print(f"    {row.shot_id}: {row.replaced_from} -> {row.answered_by}")


def report_tier(out: Path, tier: str, attempts: list[Shot]) -> list[str]:
    arms = read_arms(out, attempts)
    canonical_jobs = {shot.shot_id: shot for shot in initial_shots()}
    print(f"{len(attempts)} recorded attempts across {len(arms)} prompt arms\n")
    for index, arm in enumerate(arms, start=1):
        report_arm(list(arm.values()), index, canonical_jobs)

    current = read(out, attempts)
    if tier == "full":
        replay_recovery(out, current)
    wanted_initial = initial_jobs_for_tier(tier)
    wanted_ids = {shot.shot_id for shot in wanted_initial}
    click_ids = {case.shot_id for case in clicks_for_tier(tier)}
    rows = [
        row
        for row in current.values()
        if row.shot_id in wanted_ids
        or row.shot_id in click_ids
        or row.shot_id.removeprefix("correction-") in wanted_ids
    ]
    current_initial = [row for row in rows if row.kind not in {"context", "correction"}]
    context_rows = [row for row in rows if row.kind == "context"]
    corrections = [row for row in rows if row.kind == "correction"]
    counts = quality_counts(current_initial, context_rows, corrections)
    hard = deterministic_gates(current_initial, context_rows, tier, corrections)
    quality = quality_gates(counts, tier)

    print(f"AUTOMATED SCREEN — {tier.upper()} TIER")
    print("Fresh-agent semantic review of the concrete review packet is mandatory before acceptance.")
    print("Record the prompt-bound review decision in a checked-in decision spec.\n")
    _print_availability(current_initial, wanted_ids, counts["usable_initial"], tier)
    checks = [row.metrics["dictionary"] for row in current_initial if "dictionary" in row.metrics]
    if (out / "morphology.json").exists() and tier == "full":
        print(f"DICTIONARY — {len(checks)} checks, {sum(r['requests'] for r in checks)} requests, no API charge")
        for check in checks:
            print(f"  {check['submitted']} {check['seconds']}s  {check['evidence']}")
        print(
            f"  refused forms it confirms     {counts['dictionary_confirmed_refusals']}"
            f"  ·  unverified inventions among them {counts['dictionary_confirmed_unverified']}"
            "  (diagnostic, gates nothing; the app still refuses them)"
        )
    _print_contracts(hard)
    _print_quality(counts, quality, tier, current_initial, wanted_initial)
    _print_diagnostics(current_initial, context_rows)
    _print_vocab(current_initial, context_rows)
    _print_registered_units(counts)
    _print_typos(current_initial)
    _print_neighbours(current_initial)
    _print_corrections(corrections)
    _print_serbian(current_initial, wanted_initial)
    _print_latency(rows)

    packet_path = write_review_packet(
        out,
        tier,
        wanted_initial,
        current,
        {"counts": counts, "deterministic_contracts": hard, "quality_thresholds": quality},
    )
    print(f"review packet: {packet_path}")
    print("AUTOMATED SCREEN ONLY — semantic acceptance is not auto-proven.")

    failed_hard = [name for name, passed in hard.items() if not passed]
    failed_quality = [name for name, passed in quality.items() if not passed]
    failures = []
    if failed_hard:
        failures.append("deterministic contracts: " + ", ".join(failed_hard))
    if failed_quality:
        failures.append("quality thresholds: " + ", ".join(failed_quality))
    return failures
