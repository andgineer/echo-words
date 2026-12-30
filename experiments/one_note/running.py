"""Asking the models."""

import asyncio
import os
from argparse import Namespace
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from backend_bench import Pacer, drain, load_keys, log, resolve_paid
from echo_words.config import settings
from echo_words.llm_backend import POOL_FASTEST_OF
from llmbroker import AsyncBroker, StreamReplacementError
from llmbroker.direct import AsyncDirectClient

from one_note.derived_shots import (
    context_shots,
    correction_shots,
    follow_up_next_turns,
    offer_correction_shots,
)
from one_note.fixtures import (
    deep_translation_shots,
    follow_up_first_turns,
    initial_jobs_for_tier,
    registered_shots,
)
from one_note.follow_up_cases import (
    FOLLOW_UP_CASES,
    SENTENCE_FOLLOW_UP_CASES,
    FollowUpCase,
)
from one_note.interpretations import ask_readings
from one_note.metrics import complete, score
from one_note.recordings import (
    deep_translation_profile,
    select_canonical,
    append,
    read,
    read_attempts,
    read_follow_up,
)
from one_note.recovery import measure_recovery
from one_note.shots import (
    DEEP_TRANSLATION_KIND,
    Shot,
    assert_no_prompt_drift,
    prompt_fingerprint,
    prompt_for,
)
from one_note.tier_cases import CLICK_BY_ID, clicks_for_tier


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


@dataclass(frozen=True)
class Round:
    """Calls asked together, chosen by the options and by the answers recorded so far."""

    label: str
    jobs: Callable[[Namespace, dict[str, Shot]], list[Shot]]


@asynccontextmanager
async def _broker(out: Path) -> AsyncIterator[AsyncBroker]:
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        yield broker
    finally:
        await broker.aclose()


async def ask(
    args: Namespace,
    out: Path,
    rounds: tuple[Round, ...],
    read_rows: Callable[[Path], dict[str, Shot]] = read,
) -> None:
    """Ask each round in turn, leaving out what `--resume` finds answered."""
    assert_no_prompt_drift()
    os.environ.update(load_keys())
    async with _broker(out) as broker:
        for asked in rounds:
            recorded = read_rows(out)
            todo = pending(asked.jobs(args, recorded), recorded, args.resume)
            log(f"{asked.label}: {len(todo)} calls")
            await run_batch(args, out, broker, todo)


def _refuse_unknown(requested_ids: list[str], known: Iterable[str], noun: str) -> None:
    unknown = set(requested_ids) - set(known)
    if unknown:
        raise SystemExit(f"unknown {noun} ids: " + ", ".join(sorted(unknown)))


def registered_jobs(command: str, requested_ids: list[str], noun: str) -> list[Shot]:
    """Everything registered for a command, or the part of it asked for by id."""
    shots = registered_shots(command)
    _refuse_unknown(requested_ids, (shot.shot_id for shot in shots), noun)
    return [shot for shot in shots if not requested_ids or shot.shot_id in requested_ids]


def tier_jobs(args: Namespace, _recorded: dict[str, Shot]) -> list[Shot]:
    if args.shot:
        return registered_jobs("run", args.shot, "shot")
    return initial_jobs_for_tier(args.tier)


def click_jobs(recorded: dict[str, Shot], requested_ids: list[str]) -> list[Shot]:
    """The tier's clicks, or the clicks asked for by id; a whole-text chip only by id."""
    jobs = context_shots(recorded)
    if not requested_ids:
        return jobs
    on_demand = registered_shots("run-clicks")
    _refuse_unknown(requested_ids, {*CLICK_BY_ID, *(shot.shot_id for shot in on_demand)}, "click")
    return [shot for shot in (*jobs, *on_demand) if shot.shot_id in requested_ids]


def _available_clicks(args: Namespace, recorded: dict[str, Shot]) -> list[Shot]:
    jobs = click_jobs(recorded, args.shot)
    expected = set(args.shot) or {case.shot_id for case in clicks_for_tier(args.tier)}
    jobs = [job for job in jobs if job.shot_id in expected]
    unavailable = expected - {job.shot_id for job in jobs}
    if unavailable:
        log("click sources unavailable: " + ", ".join(sorted(unavailable)))
    return jobs


async def ask_follow_up(
    args: Namespace,
    out: Path,
    cases: tuple[FollowUpCase, ...] = FOLLOW_UP_CASES,
) -> None:
    rounds = (
        Round("follow-up first turns", lambda _args, _rows: follow_up_first_turns(cases)),
        Round("follow-up later turns", lambda _args, rows: follow_up_next_turns(rows, cases)),
    )
    await ask(args, out, rounds, partial(read_follow_up, cases=cases))


async def ask_sentence_follow_up(args: Namespace, out: Path) -> None:
    if args.paid:
        raise SystemExit("sentence follow-up uses the free pool")
    await ask_follow_up(args, out, SENTENCE_FOLLOW_UP_CASES)


async def ask_deep_translation(args: Namespace, out: Path) -> None:
    """The one family asked of the configured paid model, under a profile its directory keeps."""
    if not args.paid or args.paid != settings.detail_model:
        raise SystemExit(f"Pass --paid {settings.detail_model} to measure the configured detail model.")
    attempts = [row for row in read_attempts(out) if row.kind == DEEP_TRANSLATION_KIND]
    profile = deep_translation_profile(out, attempts, create=True)
    jobs = {shot.shot_id: shot for shot in deep_translation_shots()}
    rows = select_canonical(attempts, jobs)
    todo = pending(list(jobs.values()), rows, args.resume)
    log(f"deep translation: {len(todo)} paid calls to {args.paid}, params={profile['params']}")
    if not todo:
        return
    async with _broker(out) as broker:
        await run_batch(args, out, broker, todo, detail_profile=profile)


def _asking(*rounds: Round) -> Callable[[Namespace, Path], Awaitable[None]]:
    return partial(ask, rounds=rounds)


COMMANDS: dict[str, Callable[[Namespace, Path], Awaitable[None]]] = {
    "run-recovery": measure_recovery,
    "run-readings": partial(ask_readings, broker_factory=_broker),
    "run": _asking(Round("initial", tier_jobs)),
    "run-clicks": _asking(Round("clicks", _available_clicks)),
    "run-typed": _asking(
        Round("typed verdicts", lambda args, _: registered_jobs("run-typed", args.shot, "typed")),
    ),
    "run-articles": _asking(
        Round("noun articles", lambda args, _: registered_jobs("run-articles", args.shot, "article")),
    ),
    "run-corrections": _asking(Round("corrections", lambda _, recorded: correction_shots(recorded))),
    "run-reverse": _asking(
        Round("reverse", lambda args, _: registered_jobs("run-reverse", args.shot, "reverse")),
        Round("offer corrections", lambda _, recorded: offer_correction_shots(recorded)),
    ),
    "run-follow-up": ask_follow_up,
    "run-sentence-follow-up": ask_sentence_follow_up,
    "run-deep-translation": ask_deep_translation,
}
