"""The printed screens of the fixtures measured outside the tiers."""

import json
from collections import Counter
from pathlib import Path

from echo_words.answer_parser import parse_attestation
from echo_words.answer_reading import visible_analysis
from echo_words.sanitizer import sanitize_html
from reverse_items import OFFER_WORDS

from one_note.article_cases import ARTICLE_CASES, ARTICLE_IDS
from one_note.family_packets import (
    _judged,
    _whole_text_chips,
    article_review_packet,
    follow_up_review_packet,
    headword_comma,
    headword_mark,
    headword_quoted,
    reverse_review_packet,
    typed_review_packet,
    whole_text_review_packet,
)
from one_note.fixtures import attestation_id, deep_translation_shots, offer_article_id
from one_note.follow_up_cases import (
    DEEP_TRANSLATION_EXPECTATIONS,
    FOLLOW_UP_CASES,
    SENTENCE_FOLLOW_UP_CASES,
)
from one_note.gates import REVERSE_FIXTURES, offer_outcome, reverse_counts, reverse_gates
from one_note.languages import TARGET_NAME
from one_note.packets import _extra_packet, _write_extra_packet
from one_note.recordings import (
    _deep_translation_profile,
    _select_canonical,
    read,
    read_follow_up,
    read_reverse,
)
from one_note.shots import (
    DEEP_TRANSLATION_KIND,
    FOLLOW_UP_KIND,
    REVERSE_BENCH_KINDS,
    REVERSE_KIND,
    SENTENCE_FOLLOW_UP_KIND,
    WHOLE_CHIP_JUDGEMENT_KIND,
    Shot,
    prompt_for,
)
from one_note.tier_report import percentile, ratio
from one_note.typed_cases import (
    INNER_COMMA,
    TYPED_CLASSES,
    TYPED_IDS,
    TYPED_VERDICT_CASES,
    WHOLE_TEXT_CHIP_CASES,
    WHOLE_TEXT_CHIP_IDS,
)


def report_reverse(out: Path, attempts: list[Shot]) -> list[str]:
    rows = read_reverse(out, attempts)
    reverse = [row for row in rows.values() if row.kind == REVERSE_KIND]
    usable = [row for row in reverse if row.metrics.get("usable")]
    counts = reverse_counts(rows)
    gates = reverse_gates(counts)
    print("REVERSE LOOKUP — AUTOMATED SCREEN, RUSSIAN TARGET")
    print("Fresh-agent semantic review of the concrete review packet is mandatory before acceptance.\n")
    calls = [row for row in rows.values() if row.kind in REVERSE_BENCH_KINDS]
    tally = Counter(row.answered_by or "none" for row in calls if row.metrics.get("answered", bool(row.text)))
    print("AVAILABILITY")
    print(f"  recorded reverse calls        {counts['recorded']}/{REVERSE_FIXTURES}")
    print(f"  provider answers              {counts['answered']}/{REVERSE_FIXTURES}")
    print("  answered by                   " + ", ".join(f"{name} {n}" for name, n in tally.most_common()))
    print()
    for name, passed in gates.items():
        print(f"  {'PASS' if passed else 'FAIL':4}  {name}")
    print(f"  usable answers                {counts['usable']}/{counts['recorded']}")
    print(f"  verdict as expected           {counts['verdict_expected']}/{counts['usable']}")
    misses = [row for row in usable if not row.metrics.get("verdict_expected")]
    for row in misses:
        print(f"    {row.shot_id}: expected {row.expected_kind}, got {row.metrics.get('verdict')}")
    print(f"  read as expected              {counts['read_as_expected']}/{counts['read_as_judged']}")
    print(f"  first equivalent as expected  {counts['first_expected']}/{counts['first_judged']}")
    print(
        f"  headwords lower case where their sentence capitalises them "
        f"{counts['lowercased_headwords']}  (diagnostic)",
    )
    for row in usable:
        if row.metrics.get("first_expected") is False or row.metrics.get("read_as_expected") is False:
            first = (row.metrics.get("equivalents") or [{}])[0].get("word")
            print(f"    {row.shot_id}: read as {row.metrics.get('read_as')!r}, first {first!r}")
    print()
    print("EXAMPLES — a dropped one costs the card its front sentence")
    for lang in ("en", "de", "sr"):
        subset = [row for row in usable if row.lang == lang]
        drops = [drop for row in subset for drop in row.metrics.get("example_drops", [])]
        kept = sum(int(row.metrics.get("examples_kept", 0)) for row in subset)
        reasons = Counter(str(drop["reason"]) for drop in drops)
        detail = ", ".join(f"{reason} {n}" for reason, n in reasons.most_common()) or "none"
        print(f"  {lang}  kept {kept}  dropped {len(drops)}: {detail}")
    words = [row for row in usable if row.metrics.get("verdict") == "word"]
    if words:
        sizes = [len(row.metrics.get("equivalents", [])) for row in words]
        raw = sum(int(row.metrics.get("raw_equivalents", 0)) for row in words)
        print(f"  equivalents per word answer   mean {sum(sizes) / len(sizes):.1f}, max {max(sizes)}")
        print(f"  equivalents offered / kept    {raw}/{sum(sizes)}")
    times = [row.t_total for row in reverse if row.t_total is not None and not row.error]
    if times:
        print(f"\nREVERSE CALL LATENCY over {len(times)} answers")
        print(f"  p50 {percentile(times, 50):.2f}s  p90 {percentile(times, 90):.2f}s  max {max(times):.2f}s")
    print("\nOFFER — the Serbian tab's answer to a Russian word its letters leave open")
    for slug, word in OFFER_WORDS:
        article = rows.get(offer_article_id(slug))
        headword = article.payload.get("word") if article else None
        relation = article.metrics.get("word_relation") if article else None
        print(f"  {word:<10} {offer_outcome(rows, slug):<11} article: {headword!r} ({relation})")
    path = out / "review-packet-reverse.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    packet = reverse_review_packet(rows, {"counts": counts, "quality_thresholds": gates})
    path.write_text(json.dumps(packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nreview packet: {path}")
    print("AUTOMATED SCREEN ONLY — semantic acceptance is not auto-proven.\n")
    failed = [name for name, passed in gates.items() if not passed]
    return ["reverse lookup: " + ", ".join(failed)] if failed else []


def report_follow_up(out: Path, attempts: list[Shot], *, sentence: bool = False) -> None:
    """Screen the follow-up replies; only reading them says whether they are any good."""
    cases = SENTENCE_FOLLOW_UP_CASES if sentence else FOLLOW_UP_CASES
    kind = SENTENCE_FOLLOW_UP_KIND if sentence else FOLLOW_UP_KIND
    ids = frozenset(case.shot_id for case in cases)
    rows = read_follow_up(out, attempts, cases=cases)
    asked = asked_here(ids, attempts)
    title = "SENTENCE FOLLOW-UP QUESTIONS" if sentence else "FOLLOW-UP QUESTIONS"
    print(f"{title} — AUTOMATED SCREEN")
    print("Fresh-agent semantic review of the concrete review packet is mandatory before acceptance.\n")
    _print_availability(rows, attempts, ids, asked)
    for case in cases:
        row = rows.get(case.shot_id)
        state = "missing" if row is None else f"{row.answered_by or '?'}, {len(row.text)} chars"
        print(f"  {case.shot_id:<36} {case.requirement:<12} {state}")
    _write_extra_packet(out, kind, follow_up_review_packet(rows, sentence=sentence))


def report_deep_translation(out: Path, attempts: list[Shot]) -> None:
    profile = _deep_translation_profile(out, attempts)
    jobs = {shot.shot_id: shot for shot in deep_translation_shots()}
    rows = _select_canonical(attempts, jobs)
    ids = frozenset(jobs)
    print("DEEP TRANSLATION — AUTOMATED SCREEN")
    _print_availability(rows, attempts, ids, asked_here(ids, attempts))
    items = []
    for shot_id, job in jobs.items():
        row = rows.get(shot_id)
        categories = []
        if row is None or not row.metrics["answered"]:
            categories.append("provider_miss")
        elif not all(row.metrics.values()):
            categories.append("format_miss")
        items.append({
            "fixture_id": shot_id,
            "input": {"language": job.lang, "submitted": job.source},
            "material": {"prompt": prompt_for(job)},
            "expected": {
                "target_language": TARGET_NAME,
                "good_answer": DEEP_TRANSLATION_EXPECTATIONS[job.lang],
            },
            "categories": categories or [DEEP_TRANSLATION_KIND],
            "actual": {
                "answered_by": row.answered_by,
                "error": row.error,
                "rendered": sanitize_html(visible_analysis(row.text)),
                "raw": row.text,
                "screen": row.metrics,
            } if row else {"attempt": "missing"},
        })
        print(f"  {shot_id:<30} {', '.join(categories) or 'answered'}")
    packet = _extra_packet(DEEP_TRANSLATION_KIND, rows, ids, items)
    packet["profile"] = profile
    _write_extra_packet(out, DEEP_TRANSLATION_KIND, packet)


def asked_here(ids: frozenset[str], attempts: list[Shot]) -> frozenset[str]:
    """The fixtures a directory asked: each of these sets is asked on demand, in part, so
    one never asked there is not measured there rather than missed."""
    return ids & {row.shot_id for row in attempts}


def _print_availability(
    rows: dict[str, Shot],
    attempts: list[Shot],
    ids: frozenset[str],
    asked: frozenset[str],
) -> None:
    calls = [row for row in attempts if row.metrics.get("answered")]
    tally = Counter(row.answered_by or "none" for row in calls)
    total = len(asked)
    print("AVAILABILITY")
    print(f"  recorded fixtures             {len(rows)}/{total}")
    # A run killed early leaves its remaining fixtures unasked, which the ratio above hides.
    print(f"  fixtures never asked here     {len(ids - asked)} of {len(ids)}")
    print(
        "  provider answers              "
        f"{sum(bool(row.metrics.get('answered')) for row in rows.values())}/{total}",
    )
    print(f"  attempts recorded             {len(attempts)}")
    print("  answered by                   " + ", ".join(f"{m} {n}" for m, n in tally.most_common()))
    print()


def report_whole_text(out: Path, attempts: list[Shot]) -> None:
    """Screen the whole-text chips, which gate nothing."""
    current = read(out, attempts)
    asked = asked_here(WHOLE_TEXT_CHIP_IDS, attempts)
    rows = {shot_id: row for shot_id, row in current.items() if shot_id in asked}
    judgements = {
        shot_id: row for shot_id, row in current.items() if row.kind == WHOLE_CHIP_JUDGEMENT_KIND
    }
    print("WHOLE-TEXT CHIPS — AUTOMATED SCREEN, outside every tier")
    print("Fresh-agent semantic review of the concrete review packet is mandatory before acceptance.\n")
    _print_availability(rows, attempts, WHOLE_TEXT_CHIP_IDS, asked)
    print("WHOLE-TEXT CHIPS — asked as a bare lookup (diagnostic, gates nothing)")
    print(f"  cards built                   {ratio(list(rows.values()), 'four_cards_ready')}")
    if judgements:
        verdicts = [parse_attestation(row.text) for row in judgements.values()]
        used = sum(verdict is not None and verdict.used for verdict in verdicts)
        print(f"  judged used                   {used}/{len(judgements)}")
    for case in WHOLE_TEXT_CHIP_CASES:
        if case.shot_id not in asked:
            continue
        row = rows.get(case.shot_id)
        if row is None:
            print(f"  {case.shot_id:<28} missing")
            continue
        fronts = row.metrics.get("card_fronts") or ["", "", "", ""]
        judged = _judged(judgements.get(attestation_id(case.shot_id)))
        print(
            f"  {case.shot_id:<28} {row.answered_by or '?'}: "
            f"{row.metrics.get('actual_kind')}, carded {bool(row.metrics.get('four_cards_ready'))}"
            f", headword {row.payload.get('word')!r}, translations {fronts[1]!r}"
            + (f", judged used {judged['used']}" if isinstance(judged, dict) else ""),
        )
        if row.metrics.get("four_cards_ready"):
            print(f"      front {fronts[2]}")
    _write_extra_packet(out, "whole-text", whole_text_review_packet(rows, asked, judgements))


def report_typed(out: Path, attempts: list[Shot]) -> None:
    """Screen the typed verdicts against the branch each class should take; gates nothing."""
    current = read(out, attempts)
    asked = asked_here(TYPED_IDS, attempts)
    held = [case for case in TYPED_VERDICT_CASES if case.shot_id in asked]
    rows = {shot_id: row for shot_id, row in current.items() if shot_id in asked}
    print("TYPED VERDICTS — AUTOMATED SCREEN, outside every tier")
    print("Fresh-agent semantic review of the concrete review packet is mandatory before acceptance.\n")
    _print_availability(rows, attempts, TYPED_IDS, asked)
    print("VERDICTS — the branch each class should take (diagnostic, gates nothing)")
    for klass, description in TYPED_CLASSES.items():
        cases = [case for case in held if case.klass == klass]
        if not cases:
            continue
        answered = [rows[case.shot_id] for case in cases if case.shot_id in rows]
        right = sum(bool(row.metrics.get("verdict_correct")) for row in answered)
        unusable = sum(row.metrics.get("verdict_outcome") == "unusable" for row in answered)
        expected = cases[0].expected_kind
        print(
            f"  {description + ' → ' + expected:<62} {right}/{len(cases)}"
            + (f"  ({unusable} unusable)" if unusable else ""),
        )
    print()
    for case in held:
        row = rows.get(case.shot_id)
        if row is None:
            print(f"  {case.typed:<36} missing")
            continue
        kind = row.metrics.get("actual_kind")
        outcome = row.metrics.get("verdict_outcome")
        mark = {"correct": "ok   ", "unusable": "UNUSABLE"}.get(str(outcome), "WRONG")
        detail = ""
        if kind == "unit":
            carded = bool(row.metrics.get("four_cards_ready"))
            kept = headword_mark(row)
            detail = f", headword {row.payload.get('word')!r}" + (f" (mark {kept})" if kept else "")
            detail += f", carded {carded}"
        elif kind == "text":
            detail = f", chips {[item['chip'] for item in _whole_text_chips(row)]}"
        elif row.payload:
            detail = f", payload kind {row.payload.get('kind')!r}, headword {row.payload.get('word')!r}"
        print(
            f"  {mark} {case.typed:<36} expected {case.expected_kind}, "
            f"{row.answered_by or '?'}: {kind}{detail}",
        )
    print()
    print("HEADWORD PUNCTUATION — unit headwords of a submission closing on a mark (diagnostic)")
    for wanted, description in (
        ("kept", "the chunk's own mark kept"),
        ("dropped", "a copied mark dropped"),
    ):
        cases = [case for case in held if case.headword_mark == wanted]
        marks = [headword_mark(rows[case.shot_id]) for case in cases if case.shot_id in rows]
        scored = [mark for mark in marks if mark]
        right = sum(mark == wanted for mark in scored)
        print(f"  {description:<44} {right}/{len(scored)} headwords, {len(cases)} fixtures")
    quoted = [
        case.typed for case in held if case.shot_id in rows and headword_quoted(rows[case.shot_id])
    ]
    print(f"  quotation marks kept in a headword           {len(quoted)}" + (f"  {quoted}" if quoted else ""))
    inner = [case for case in held if case.klass == INNER_COMMA]
    if inner:
        commas = [headword_comma(rows[case.shot_id]) for case in inner if case.shot_id in rows]
        scored = [comma for comma in commas if comma]
        print(
            f"  {'a comma between its words kept':<44} "
            f"{sum(comma == 'kept' for comma in scored)}/{len(scored)} headwords, {len(inner)} fixtures",
        )
    _write_extra_packet(out, "typed", typed_review_packet(rows, asked))


def report_articles(out: Path, attempts: list[Shot]) -> None:
    """Screen what the card prints for each fixture's word; gates nothing."""
    current = read(out, attempts)
    asked = asked_here(ARTICLE_IDS, attempts)
    rows = {shot_id: row for shot_id, row in current.items() if shot_id in asked}
    held = [case for case in ARTICLE_CASES if case.shot_id in asked]
    print("CITATION FORMS — AUTOMATED SCREEN, outside every tier")
    print("Fresh-agent semantic review of the concrete review packet is mandatory before acceptance.\n")
    _print_availability(rows, attempts, ARTICLE_IDS, asked)
    nouns = [rows[case.shot_id] for case in held if case.noun and case.shot_id in rows]
    controls = [rows[case.shot_id] for case in held if not case.noun and case.shot_id in rows]
    contexts = [rows[case.shot_id] for case in held if case.context and case.shot_id in rows]
    print("CARDS — the word sides as the live app renders them (diagnostic, gates nothing)")
    print(f"  nouns carded in the expected citation        {ratio(nouns, 'carded_as_expected')}")
    print(f"  controls carded as typed                     {ratio(controls, 'carded_as_expected')}")
    print(
        "  anything added to a control's headword       "
        f"{sum(bool(row.metrics.get('citation_added')) for row in controls)}",
    )
    refused = sum(not row.metrics.get("payload_valid") for row in rows.values())
    print(f"  refused by the parser                        {refused}")
    print(
        "  called a misspelling                         "
        f"{sum(row.metrics.get('word_relation') == 'typo' for row in rows.values())}",
    )
    print(f"  tapped sentence kept as the first example    {ratio(contexts, 'context_example_exact')}")
    print(f"  tapped unit marked exactly                   {ratio(contexts, 'context_surface_exact')}")
    print()
    for case in held:
        row = rows.get(case.shot_id)
        if row is None:
            print(f"  {case.shot_id:<28} missing")
            continue
        mark = "ok   " if row.metrics.get("carded_as_expected") else "WRONG"
        if not row.metrics.get("payload_valid"):
            mark = "REFUSED"
        detail = (
            f"card {row.metrics.get('card_word')!r}"
            if row.metrics.get("payload_valid")
            else f"rejection {row.metrics.get('rejection')!r}"
        )
        print(
            f"  {mark} {case.shot_id:<28} expected {case.carded!r}, "
            f"{row.answered_by or '?'}: {detail}, relation {row.metrics.get('word_relation')!r}",
        )
        print(
            f"        headword {row.payload.get('word')!r}, citations {row.metrics.get('citations')}, "
            f"translations {row.metrics.get('card_translations')}",
        )
    _write_extra_packet(out, "articles", article_review_packet(rows, asked))
