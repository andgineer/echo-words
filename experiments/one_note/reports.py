"""The report and show commands."""

import json
from functools import partial
from pathlib import Path

from one_note.family_reports import (
    report_articles,
    report_deep_translation,
    report_follow_up,
    report_reverse,
    report_typed,
    report_whole_text,
)
from one_note.interpretations import report_readings
from one_note.recordings import output_path, read, read_attempts
from one_note.shots import (
    ARTICLE_KIND,
    DEEP_TRANSLATION_KIND,
    FOLLOW_UP_KIND,
    READINGS_KIND,
    REVERSE_BENCH_KINDS,
    SENTENCE_FOLLOW_UP_KIND,
    TYPED_KIND,
    WHOLE_CHIP_JUDGEMENT_KIND,
    WHOLE_CHIP_KIND,
    assert_no_prompt_drift,
)
from one_note.tier_report import report_tier


# Each family measured outside the tiers, by the kinds of its shots; every other kind is a tier's.
FAMILY_REPORTS = (
    ({READINGS_KIND}, report_readings),
    (REVERSE_BENCH_KINDS, report_reverse),
    ({FOLLOW_UP_KIND}, report_follow_up),
    ({SENTENCE_FOLLOW_UP_KIND}, partial(report_follow_up, sentence=True)),
    ({DEEP_TRANSLATION_KIND}, report_deep_translation),
    ({WHOLE_CHIP_KIND, WHOLE_CHIP_JUDGEMENT_KIND}, report_whole_text),
    ({TYPED_KIND}, report_typed),
    ({ARTICLE_KIND}, report_articles),
)


def report(out: Path, tier: str) -> None:
    assert_no_prompt_drift()
    attempts = read_attempts(out)
    if not attempts:
        raise SystemExit(f"no answers in {output_path(out)}")
    failures = []
    for kinds, screen in FAMILY_REPORTS:
        rows = [row for row in attempts if row.kind in kinds]
        if rows:
            failures += screen(out, rows) or []
    outside = frozenset().union(*(kinds for kinds, _screen in FAMILY_REPORTS))
    tiered = [row for row in attempts if row.kind not in outside]
    if tiered:
        failures += report_tier(out, tier, tiered)
    if failures:
        raise SystemExit("benchmark failed — " + "; ".join(failures))


def show(out: Path, shot_ids: list[str]) -> None:
    attempts = read_attempts(out)
    rows = read(out, attempts)
    for shot_id in shot_ids or sorted(rows):
        shot = rows.get(shot_id)
        if shot is None:
            continue
        print(f"\n=== {shot.shot_id} {shot.lang} {shot.source!r} ===")
        print(shot.text)
        print("\nMETRICS", json.dumps(shot.metrics, ensure_ascii=False, indent=2))
