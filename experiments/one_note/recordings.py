"""A run's directory: appending answers and reading back those the current prompts asked for."""

import json
import logging
from dataclasses import asdict, replace
from pathlib import Path

from backend_bench import resolve_paid
from echo_words.config import settings

from one_note.derived_shots import (
    context_shots,
    correction_shots,
    follow_up_next_turns,
    offer_correction_shots,
)
from one_note.fixtures import (
    article_shots,
    attestation_shots,
    attested_shots,
    cyrillic_shots,
    follow_up_first_turns,
    initial_shots,
    neighbour_shots,
    offer_shots,
    reverse_shots,
    typed_verdict_shots,
    typo_shots,
    whole_text_chip_shots,
    whole_text_judgement_shots,
    wordlist_shots,
)
from one_note.follow_up_cases import FOLLOW_UP_CASES, FollowUpCase
from one_note.metrics import complete, score
from one_note.shots import Shot, prompt_fingerprint


def output_path(out: Path) -> Path:
    return out / "answers.jsonl"


def append(out: Path, shot: Shot) -> None:
    path = output_path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(asdict(shot), ensure_ascii=False) + "\n")


def read_attempts(out: Path) -> list[Shot]:
    path = output_path(out)
    if not path.exists():
        return []
    rows = []
    parser_logger = logging.getLogger("echo_words.answer_parser")
    previous_level = parser_logger.level
    parser_logger.setLevel(logging.ERROR)
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(score(Shot(**json.loads(line))))
        return rows
    finally:
        parser_logger.setLevel(previous_level)


def _job_metadata(shot: Shot) -> tuple[object, ...]:
    return (
        shot.shot_id,
        shot.kind,
        shot.lang,
        shot.source,
        shot.context,
        tuple(tuple(group) for group in shot.expected_groups),
        shot.expects_morphology,
        shot.expression,
        shot.expected_kind,
        tuple(shot.accepted),
        shot.selected_segment_kind,
        shot.expected_suggestion,
    )


def _matches_canonical(stored: Shot, canonical: Shot) -> bool:
    return (
        _job_metadata(stored) == _job_metadata(canonical)
        and stored.prompt_hash == prompt_fingerprint(canonical)
    )


def _score_canonical(stored: Shot, canonical: Shot) -> Shot:
    return score(
        replace(
            canonical,
            prompt_hash=stored.prompt_hash,
            answered_by=stored.answered_by,
            t_first=stored.t_first,
            t_total=stored.t_total,
            error=stored.error,
            text=stored.text,
        ),
    )


def _select_canonical(
    attempts: list[Shot],
    canonical: dict[str, Shot],
) -> dict[str, Shot]:
    rows: dict[str, Shot] = {}
    for stored in attempts:
        job = canonical.get(stored.shot_id)
        if job is not None and _matches_canonical(stored, job):
            current = rows.get(stored.shot_id)
            if current is None or not complete(current):
                rows[stored.shot_id] = _score_canonical(stored, job)
    return rows


def read(out: Path, attempts: list[Shot] | None = None) -> dict[str, Shot]:
    """Return canonical answers, retaining the first terminal attempt."""
    recorded = attempts if attempts is not None else read_attempts(out)
    initial = {
        shot.shot_id: shot
        for shot in (
            *initial_shots(),
            *typo_shots(),
            *attested_shots(),
            *attestation_shots(),
            *neighbour_shots(),
            *wordlist_shots(),
            *cyrillic_shots(),
            *whole_text_chip_shots(),
            *whole_text_judgement_shots(),
            *typed_verdict_shots(),
            *article_shots(),
        )
    }
    rows = _select_canonical(recorded, initial)
    clicks = {shot.shot_id: shot for shot in context_shots(rows)}
    rows.update(_select_canonical(recorded, clicks))
    corrections = {shot.shot_id: shot for shot in correction_shots(rows)}
    rows.update(_select_canonical(recorded, corrections))
    return rows


def read_arms(
    out: Path,
    attempts: list[Shot] | None = None,
) -> list[dict[str, Shot]]:
    """Group append-only attempts by each shot's prompt-hash generation."""
    hashes: dict[str, list[str]] = {}
    arms: list[dict[str, Shot]] = []
    for shot in attempts if attempts is not None else read_attempts(out):
        if shot.kind in {"context", "correction", "typo"}:
            continue
        seen = hashes.setdefault(shot.shot_id, [])
        if shot.prompt_hash not in seen:
            seen.append(shot.prompt_hash)
        generation = seen.index(shot.prompt_hash)
        while len(arms) <= generation:
            arms.append({})
        current = arms[generation].get(shot.shot_id)
        if current is None or not complete(current):
            arms[generation][shot.shot_id] = shot
    return arms


def read_reverse(out: Path, attempts: list[Shot] | None = None) -> dict[str, Shot]:
    recorded = attempts if attempts is not None else read_attempts(out)
    jobs = {shot.shot_id: shot for shot in (*reverse_shots(), *offer_shots())}
    rows = _select_canonical(recorded, jobs)
    corrections = {shot.shot_id: shot for shot in offer_correction_shots(rows)}
    rows.update(_select_canonical(recorded, corrections))
    return rows


def read_follow_up(
    out: Path,
    attempts: list[Shot] | None = None,
    *,
    cases: tuple[FollowUpCase, ...] = FOLLOW_UP_CASES,
) -> dict[str, Shot]:
    recorded = attempts if attempts is not None else read_attempts(out)
    rows = _select_canonical(recorded, {shot.shot_id: shot for shot in follow_up_first_turns(cases)})
    later = {shot.shot_id: shot for shot in follow_up_next_turns(rows, cases)}
    rows.update(_select_canonical(recorded, later))
    return rows


def _deep_translation_profile(out: Path, attempts: list[Shot], *, create: bool = False) -> dict:
    profile = {
        "alias": settings.detail_model,
        "endpoint": resolve_paid(settings.detail_model),
        "params": settings.detail_params.copy(),
    }
    path = out / "deep-translation-profile.json"
    configured = json.dumps(profile, sort_keys=True)
    if create and not attempts:
        out.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf-8") as handle:
                handle.write(configured + "\n")
        except FileExistsError:
            pass
    try:
        recorded = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"No Deep translation model profile in {out}.") from None
    except json.JSONDecodeError:
        raise SystemExit(f"Invalid Deep translation model profile in {out}.") from None
    if json.dumps(recorded, sort_keys=True) != configured:
        raise SystemExit(f"Deep translation model profile differs in {out}. Use a fresh --out for another profile.")
    if any(row.answered_by not in {None, profile["alias"]} for row in attempts):
        raise SystemExit(f"Deep translation answers use a different model alias in {out}.")
    return profile
