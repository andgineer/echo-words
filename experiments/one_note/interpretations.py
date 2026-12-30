"""Measure the whole free-pool inquiry, including its independently checked lookup actions."""

import os
from argparse import Namespace
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from statistics import median, quantiles
from time import monotonic

from backend_bench import Pacer, load_keys, log
from echo_words.cascade import Cascade
from echo_words.config import settings
from echo_words.dictionary import Dictionary

from one_note.interpretation_cases import reading_shots
from one_note.metrics import complete
from one_note.packets import extra_packet, review_item, write_extra_packet
from one_note.recordings import append, read_attempts, select_canonical
from one_note.shots import READINGS_KIND, Shot, inquiry, prompt_fingerprint


class _MeteredDictionary(Dictionary):
    requests = 0

    async def _get(self, wiki, params):
        self.requests += 1
        return await super()._get(wiki, params)


async def _measure(job: Shot, cascade: Cascade, dictionary: _MeteredDictionary) -> None:
    question = inquiry(job)
    job.prompt_hash = prompt_fingerprint(job)
    start = monotonic()
    result = await question.ask(cascade, job.shot_id)
    split = monotonic()
    if result is None:
        job.error = "provider unavailable or timed out"
    else:
        job.text = result.text
        job.answered_by = result.model
        before = dictionary.requests
        readings = await question.verify(result.readings or (), dictionary)
        job.payload = {
            "readings": [asdict(r) for r in readings],
            "dictionary_requests": dictionary.requests - before,
            "dictionary_seconds": round(monotonic() - split, 4),
        }
    job.t_total = round(monotonic() - start, 4)


async def ask_readings(args: Namespace, out: Path, *, broker_factory) -> None:
    if args.paid or args.shot or args.concurrency != 1 or not args.resume:
        raise SystemExit("Use run-readings --resume with the fixed serial free tier.")
    attempts = read_attempts(out)
    if any(row.kind != READINGS_KIND for row in attempts):
        raise SystemExit("Use a separate directory for readings.")
    jobs = {row.shot_id: row for row in reading_shots()}
    rows = select_canonical(attempts, jobs)
    todo = [job for key, job in jobs.items() if key not in rows or not complete(rows[key])]
    log(f"Readings: {len(todo)} free calls")
    if not todo:
        return
    os.environ.update(load_keys())
    dictionary = _MeteredDictionary()
    pacer = Pacer(args.pace)
    async with broker_factory(out) as broker:
        cascade = Cascade(broker, settings)
        for job in todo:
            await pacer.wait()
            await _measure(job, cascade, dictionary)
            append(out, job)
            log(f"{job.shot_id}: {job.answered_by or '?'} {job.t_total}s {job.error or ''}")


def report_readings(out: Path, attempts: list[Shot]) -> list[str]:
    jobs = {row.shot_id: row for row in reading_shots()}
    rows = select_canonical(attempts, jobs)
    answered = {key: row for key, row in rows.items() if complete(row)}
    providers = Counter(row.answered_by for row in answered.values())
    print(f"Readings availability: {len(answered)}/{len(jobs)}, {len(attempts)} attempts, {providers}")
    if answered.keys() != jobs.keys():
        return ["incomplete readings tier, resume missing answers"]
    items = []
    for key, row in answered.items():
        parsed = inquiry(row).parse(row.text)
        actual = row.payload["readings"]
        replay = [asdict(r) for r in (parsed or ())]
        if replay != [dict(r, evidence=None) for r in actual]:
            raise SystemExit(f"Stored readings do not match the current parser for {key}.")
        items.append(review_item(
            row, {READINGS_KIND},
            expected={"review": row.accepted[0]},
            actual={
                **row.payload,
                "model": row.answered_by,
                "prompt_hash": row.prompt_hash,
                "seconds": row.t_total,
                "accepted": parsed is not None,
                "lookup_choices": [r["headword"] for r in actual if r["evidence"]],
                "automatic_note": False,
            },
        ))
    packet = extra_packet(READINGS_KIND, rows, frozenset(jobs), items)
    times = [row.t_total for row in answered.values()]
    packet["screen"] = {
        "semantic_review_required": True,
        "providers": dict(providers),
        "free_pool_attempts": len(attempts),
        "paid_cost": 0,
        "median_seconds": round(median(times), 4),
        "p90_seconds": round(quantiles(times, n=10, method="inclusive")[8], 4),
        "dictionary_requests": sum(row.payload["dictionary_requests"] for row in answered.values()),
        "accepted": sum(item["actual"]["accepted"] for item in items),
        "with_readings": sum(bool(item["actual"]["readings"]) for item in items),
        "with_choices": sum(bool(item["actual"]["lookup_choices"]) for item in items),
    }
    print(packet["screen"])
    write_extra_packet(out, READINGS_KIND, packet)
    return []
