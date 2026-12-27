"""The report and show commands."""

import json
from pathlib import Path

from one_note.family_reports import (
    report_articles,
    report_deep_translation,
    report_follow_up,
    report_reverse,
    report_typed,
    report_whole_text,
)
from one_note.recordings import output_path, read, read_attempts, read_reverse
from one_note.shots import (
    ARTICLE_KIND,
    DEEP_TRANSLATION_KIND,
    FOLLOW_UP_KIND,
    FOLLOW_UP_KINDS,
    REVERSE_BENCH_KINDS,
    SENTENCE_FOLLOW_UP_KIND,
    TYPED_KIND,
    WHOLE_CHIP_JUDGEMENT_KIND,
    WHOLE_CHIP_KIND,
    WHOLE_TEXT_BENCH_KINDS,
    assert_no_prompt_drift,
)
from one_note.tier_report import report_tier


def report(out: Path, tier: str) -> None:
    assert_no_prompt_drift()
    attempts = read_attempts(out)
    if not attempts:
        raise SystemExit(f"no answers in {output_path(out)}")
    reverse = [row for row in attempts if row.kind in REVERSE_BENCH_KINDS]
    chips = [row for row in attempts if row.kind in {WHOLE_CHIP_KIND, WHOLE_CHIP_JUDGEMENT_KIND}]
    typed = [row for row in attempts if row.kind == TYPED_KIND]
    follow_ups = [row for row in attempts if row.kind == FOLLOW_UP_KIND]
    sentence_follow_ups = [row for row in attempts if row.kind == SENTENCE_FOLLOW_UP_KIND]
    deep_translations = [row for row in attempts if row.kind == DEEP_TRANSLATION_KIND]
    articles = [row for row in attempts if row.kind == ARTICLE_KIND]
    tiered = [
        row
        for row in attempts
        if row.kind not in REVERSE_BENCH_KINDS
        and row.kind not in WHOLE_TEXT_BENCH_KINDS
        and row.kind not in {*FOLLOW_UP_KINDS, ARTICLE_KIND, DEEP_TRANSLATION_KIND}
    ]
    failures = report_reverse(out, reverse) if reverse else []
    if follow_ups:
        report_follow_up(out, follow_ups)
    if sentence_follow_ups:
        report_follow_up(out, sentence_follow_ups, sentence=True)
    if deep_translations:
        report_deep_translation(out, deep_translations)
    if chips:
        report_whole_text(out, chips)
    if typed:
        report_typed(out, typed)
    if articles:
        report_articles(out, articles)
    if tiered:
        failures += report_tier(out, tier, tiered)
    if failures:
        raise SystemExit("benchmark failed — " + "; ".join(failures))


def show(out: Path, shot_ids: list[str]) -> None:
    attempts = read_attempts(out)
    rows = {**read(out, attempts), **read_reverse(out, attempts)}
    for shot_id in shot_ids or sorted(rows):
        shot = rows.get(shot_id)
        if shot is None:
            continue
        print(f"\n=== {shot.shot_id} {shot.lang} {shot.source!r} ===")
        print(shot.text)
        print("\nMETRICS", json.dumps(shot.metrics, ensure_ascii=False, indent=2))
