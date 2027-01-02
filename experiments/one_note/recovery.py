"""Measure the extra dictionary step on complete, otherwise refused answers."""

import json
from argparse import Namespace
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path
from time import monotonic

from echo_words.answer_parser import extract_answer, parse_submission_language
from echo_words.definitions import Evidence
from echo_words.dictionary import Dictionary
from echo_words.jobs import Job
from echo_words.scripts import script_route

from one_note.fixtures import attestation_id
from one_note.languages import LANGUAGES, TARGET_NAME
from one_note.metrics import judgement_refused
from one_note.recordings import read
from one_note.refused_morphology import MorphologyCheck, check_refused_morphology
from one_note.shots import Shot


class _MeteredDictionary(Dictionary):
    requests = 0

    async def _request(self, titles: list[str]) -> dict:
        self.requests += 1
        return await super()._request(titles)


def in_selected_language(shot: Shot) -> bool:
    language = LANGUAGES[shot.lang]
    named = parse_submission_language(shot.text, language, TARGET_NAME)
    # German imperatives cannot route to Russian even if the answer names the target.
    return named == "source" or (
        named == "target" and script_route(shot.source, language, TARGET_NAME) == "source"
    )


def _candidates(rows: dict[str, Shot]) -> Iterator[Shot]:
    for shot in rows.values():
        judgement = rows.get(attestation_id(shot.shot_id))
        if (
            judgement is not None
            and not judgement.error
            and judgement_refused(judgement)
            and shot.metrics.get("answered")
            and in_selected_language(shot)
        ):
            yield shot


async def measure_recovery(args: Namespace, out: Path) -> None:
    if args.tier != "full" or args.paid:
        raise SystemExit("Use run-recovery with the full free tier.")
    rows = read(out)
    if not rows:
        raise SystemExit("Run the free tier before checking refused articles.")
    path = out / "morphology.json"
    if path.exists():
        if not args.resume:
            raise SystemExit("Dictionary checks already recorded. Use --resume.")
        checks = json.loads(path.read_text(encoding="utf-8"))
    else:
        checks = {}
    dictionary = _MeteredDictionary()
    for shot in _candidates(rows):
        if shot.shot_id in checks:
            continue
        language = LANGUAGES[shot.lang]
        job = Job(shot.shot_id, 1, language, shot.source, False, "", intent="unit", typed=True)
        parsed = extract_answer(shot.text, shot.source, language, unit_intent=True, target=TARGET_NAME)
        before = dictionary.requests
        start = monotonic()
        check = await check_refused_morphology(job, parsed, dictionary)
        elapsed = monotonic() - start
        if check is not None:
            checks[shot.shot_id] = {
                "language": shot.lang,
                "submitted": shot.source,
                "prompt_hash": shot.prompt_hash,
                **asdict(check),
                "seconds": round(elapsed, 4),
                "requests": dictionary.requests - before,
            }
    path.write_text(json.dumps(checks, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def replay_recovery(out: Path, rows: dict[str, Shot]) -> None:
    path = out / "morphology.json"
    if not path.exists():
        return
    checks = json.loads(path.read_text(encoding="utf-8"))
    for shot in _candidates(rows):
        record = checks.get(shot.shot_id)
        if record is None:
            continue
        if (
            (record["language"], record["submitted"], record["prompt_hash"])
            != (shot.lang, shot.source, shot.prompt_hash)
            or shot.metrics.get("word_relation") != "morphology"
            or shot.metrics.get("card_word") != record["lemma"]
        ):
            raise SystemExit(f"Dictionary check does not match {shot.shot_id}.")
        check = MorphologyCheck(record["lemma"], Evidence(**record["evidence"]))
        shot.metrics["dictionary"] = record
        # Diagnostic only: the app consults no dictionary before refusing.
        shot.metrics["dictionary_confirms"] = check.confirmed
