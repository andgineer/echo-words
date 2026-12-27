"""Asking the models."""

import asyncio
import os
from pathlib import Path

from backend_bench import Pacer, drain, load_keys, log, resolve_paid
from echo_words.config import settings
from echo_words.llm_backend import POOL_FASTEST_OF
from llmbroker import AsyncBroker, StreamReplacementError
from llmbroker.direct import AsyncDirectClient

from one_note.article_cases import ARTICLE_IDS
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
    deep_translation_shots,
    follow_up_first_turns,
    initial_jobs_for_tier,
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
from one_note.follow_up_cases import FOLLOW_UP_CASES, SENTENCE_FOLLOW_UP_CASES
from one_note.metrics import complete, score
from one_note.recordings import (
    _deep_translation_profile,
    _select_canonical,
    append,
    read,
    read_attempts,
    read_follow_up,
    read_reverse,
)
from one_note.shots import (
    DEEP_TRANSLATION_KIND,
    Shot,
    assert_no_prompt_drift,
    prompt_fingerprint,
    prompt_for,
)
from one_note.tier_cases import CLICK_IDS
from one_note.typed_cases import TYPED_IDS, WHOLE_TEXT_CHIP_IDS


async def run_batch(
    args, out: Path, broker: AsyncBroker, jobs: list[Shot], *, detail_profile: dict | None = None,
) -> None:
    gate = asyncio.Semaphore(args.concurrency)
    pacer = Pacer(args.pace)
    paid = detail_profile["endpoint"] if detail_profile else None
    if paid is None and args.paid:
        paid = resolve_paid(args.paid)
    keys = load_keys() if paid else {}

    async def answer(shot: Shot) -> None:
        """One call, through whichever tier this run is measuring."""
        if paid is None:
            handle = broker.stream(
                prompt_for(shot),
                operation=f"one-note-{shot.kind}-{shot.lang}",
                wait=args.wait,
                fastest_of=POOL_FASTEST_OF,
            )
            try:
                await drain(handle, shot)
            except StreamReplacementError as exc:
                # What the app does: the deltas already drained are provisional and the
                # complete answer that won the race is the one the reader is scored on.
                shot.replaced_from = exc.streamed_llm_name
                shot.text = exc.replacement.text
            finally:
                shot.answered_by = handle.llm_name
                await handle.aclose()
            return
        client = AsyncDirectClient(
            base_url=paid["base_url"],
            model=paid["model"],
            api_key=keys.get(paid["api_key_ref"], ""),
            timeout=args.wait,
            api=paid["api"],
        )
        shot.answered_by = args.paid
        try:
            params = detail_profile["params"] if detail_profile else None
            await drain(client.stream(prompt_for(shot), timeout=args.wait, params=params), shot)
        finally:
            await client.aclose()

    async def one(shot: Shot) -> None:
        shot.prompt_hash = prompt_fingerprint(shot)
        await pacer.wait()
        async with gate:
            try:
                await answer(shot)
            except Exception as exc:  # noqa: BLE001 - provider failure is benchmark data
                shot.error = f"{type(exc).__name__}: {exc}"
        score(shot)
        append(out, shot)
        log(
            f"{shot.shot_id}: {shot.source!r} -> {shot.answered_by or '?'} "
            f"{shot.t_total}s {shot.error or ''}",
        )

    await asyncio.gather(*(one(shot) for shot in jobs))


def pending(jobs: list[Shot], recorded: dict[str, Shot], resume: bool) -> list[Shot]:
    result = []
    for shot in jobs:
        old = recorded.get(shot.shot_id)
        if (
            resume
            and old is not None
            and old.prompt_hash == prompt_fingerprint(shot)
            and old.source == shot.source
            and old.context == shot.context
            and complete(old)
        ):
            continue
        result.append(shot)
    return result


async def run(args, out: Path) -> None:
    assert_no_prompt_drift()
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        jobs = initial_jobs_for_tier(args.tier)
        if args.shot:
            requested = set(args.shot)
            jobs = [
                shot
                for shot in (
                    *initial_shots(),
                    *typo_shots(),
                    *attested_shots(),
                    *attestation_shots(),
                    *neighbour_shots(),
                    *wordlist_shots(),
                    *cyrillic_shots(),
                )
                if shot.shot_id in requested
            ]
            missing = requested - {shot.shot_id for shot in jobs}
            if missing:
                raise SystemExit("unknown shot ids: " + ", ".join(sorted(missing)))
        todo = pending(jobs, read(out), args.resume)
        log(f"initial: {len(todo)} calls")
        await run_batch(args, out, broker, todo)
    finally:
        await broker.aclose()


def click_jobs(recorded: dict[str, Shot], requested_ids: list[str]) -> list[Shot]:
    """The tier's clicks, or the clicks asked for by id; a whole-text chip only by id."""
    jobs = context_shots(recorded)
    if not requested_ids:
        return jobs
    requested = set(requested_ids)
    judgements = {shot.shot_id for shot in whole_text_judgement_shots()}
    unknown = requested - CLICK_IDS - WHOLE_TEXT_CHIP_IDS - judgements
    if unknown:
        raise SystemExit("unknown click ids: " + ", ".join(sorted(unknown)))
    return [
        shot
        for shot in (*jobs, *whole_text_chip_shots(), *whole_text_judgement_shots())
        if shot.shot_id in requested
    ]


async def run_clicks(args, out: Path) -> None:
    assert_no_prompt_drift()
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        recorded = read(out)
        jobs = click_jobs(recorded, args.shot)
        unavailable = CLICK_IDS - {job.shot_id for job in jobs}
        if unavailable:
            log("click sources unavailable: " + ", ".join(sorted(unavailable)))
        todo = pending(jobs, recorded, args.resume)
        log(f"clicks: {len(todo)} calls")
        await run_batch(args, out, broker, todo)
    finally:
        await broker.aclose()


def typed_jobs(requested_ids: list[str]) -> list[Shot]:
    jobs = typed_verdict_shots()
    if not requested_ids:
        return jobs
    unknown = set(requested_ids) - TYPED_IDS
    if unknown:
        raise SystemExit("unknown typed ids: " + ", ".join(sorted(unknown)))
    return [shot for shot in jobs if shot.shot_id in requested_ids]


async def run_typed(args, out: Path) -> None:
    assert_no_prompt_drift()
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        todo = pending(typed_jobs(args.shot), read(out), args.resume)
        log(f"typed verdicts: {len(todo)} calls")
        await run_batch(args, out, broker, todo)
    finally:
        await broker.aclose()


def article_jobs(requested_ids: list[str]) -> list[Shot]:
    jobs = article_shots()
    unknown = set(requested_ids) - ARTICLE_IDS
    if unknown:
        raise SystemExit("unknown article ids: " + ", ".join(sorted(unknown)))
    return [shot for shot in jobs if not requested_ids or shot.shot_id in requested_ids]


async def run_articles(args, out: Path) -> None:
    assert_no_prompt_drift()
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        todo = pending(article_jobs(args.shot), read(out), args.resume)
        log(f"noun articles: {len(todo)} calls")
        await run_batch(args, out, broker, todo)
    finally:
        await broker.aclose()


async def run_corrections(args, out: Path) -> None:
    assert_no_prompt_drift()
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        recorded = read(out)
        jobs = correction_shots(recorded)
        todo = pending(jobs, recorded, args.resume)
        log(f"corrections: {len(todo)} calls")
        await run_batch(args, out, broker, todo)
    finally:
        await broker.aclose()


async def run_reverse(args, out: Path) -> None:
    assert_no_prompt_drift()
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        jobs = [*reverse_shots(), *offer_shots()]
        if args.shot:
            requested = set(args.shot)
            missing = requested - {shot.shot_id for shot in jobs}
            if missing:
                raise SystemExit("unknown reverse ids: " + ", ".join(sorted(missing)))
            jobs = [shot for shot in jobs if shot.shot_id in requested]
        todo = pending(jobs, read_reverse(out), args.resume)
        log(f"reverse: {len(todo)} calls")
        await run_batch(args, out, broker, todo)
        recorded = read_reverse(out)
        corrections = pending(offer_correction_shots(recorded), recorded, args.resume)
        log(f"offer corrections: {len(corrections)} calls")
        await run_batch(args, out, broker, corrections)
    finally:
        await broker.aclose()


async def run_follow_up(args, out: Path) -> None:
    sentence = args.action == "run-sentence-follow-up"
    if sentence and args.paid:
        raise SystemExit("sentence follow-up uses the free pool")
    cases = SENTENCE_FOLLOW_UP_CASES if sentence else FOLLOW_UP_CASES
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        first = pending(follow_up_first_turns(cases), read_follow_up(out, cases=cases), args.resume)
        log(f"follow-up first turns: {len(first)} calls")
        await run_batch(args, out, broker, first)
        recorded = read_follow_up(out, cases=cases)
        later = pending(follow_up_next_turns(recorded, cases), recorded, args.resume)
        log(f"follow-up later turns: {len(later)} calls")
        await run_batch(args, out, broker, later)
    finally:
        await broker.aclose()


async def run_deep_translation(args, out: Path) -> None:
    if not args.paid or args.paid != settings.detail_model:
        raise SystemExit(f"Pass --paid {settings.detail_model} to measure the configured detail model.")
    attempts = [row for row in read_attempts(out) if row.kind == DEEP_TRANSLATION_KIND]
    profile = _deep_translation_profile(out, attempts, create=True)
    jobs = {shot.shot_id: shot for shot in deep_translation_shots()}
    rows = _select_canonical(attempts, jobs)
    first = pending(list(jobs.values()), rows, args.resume)
    log(f"deep translation: {len(first)} paid calls to {args.paid}, params={profile['params']}")
    if not first:
        return
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        await run_batch(args, out, broker, first, detail_profile=profile)
    finally:
        await broker.aclose()
