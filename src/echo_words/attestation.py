"""The judgement asked beside an answer: is this wording used at all?"""

import asyncio
from contextlib import aclosing, suppress

from echo_words.answer_parser import Verdict, parse_attestation
from echo_words.backend import Cascade
from echo_words.broker import BackendError
from echo_words.jobs import Job
from echo_words.prompt import build_attestation_prompt
from echo_words.recordings import cancel_task
from echo_words.wording import unit_wording

# How long the judgement may still take once the article is complete. It is one line
# and normally lands long before; past this the answer stands unjudged rather than the
# reader waiting on a call that is not coming back.
ATTESTATION_GRACE_SECONDS = 5
# How long the first characters wait on the judgement. It normally answers well inside
# this; past it the answer stays withheld anyway, so the wait only decides whether the
# reader sees the article as it streams or all at once when the judgement lands.
FIRST_PAINT_SECONDS = 2


def attestation_task(cascade: Cascade | None, job: Job) -> "asyncio.Task[Verdict | None] | None":
    """Ask the pool in parallel whether the submitted wording is used at all.

    A judgement asked on its own withholds measurably more coinages than the same
    judgement asked at the head of the answer that has a dictionary entry to write.
    """
    # A rebuild is about a note the reader already has and already accepted;
    # re-deciding that here would delete it over an action they asked for.
    if cascade is None or job.intent != "unit" or job.paid_only or job.kind == "rebuild":
        return None
    return asyncio.create_task(
        attest(cascade, job, job.word),
        name=f"echo-words-attestation-{job.entry_id}",
    )


async def attest(cascade: Cascade | None, job: Job, word: str, suffix: str = "") -> Verdict | None:
    if cascade is None:
        return None
    answer = ""
    try:
        completion = cascade.stream_completion(
            # A unit is judged by its words, and a corrected headword may keep its `!`.
            build_attestation_prompt(job.language, unit_wording(word)),
            job.language,
            trace_id=f"{job.entry_id}-attestation{suffix}",
            pool_only=True,
            reported=False,
        )
        async with aclosing(completion):
            async for delta in completion:
                answer += delta
        verdict = parse_attestation(answer)
        await completion.record_quality(1.0 if verdict is not None else 0.0)
    except BackendError:
        # An attestation that never arrived is not an objection; refusing on the
        # pool's silence would withhold real words, which is the worse error.
        return None
    else:
        return verdict


def refuses(verdict: "Verdict | None | object") -> bool:
    return isinstance(verdict, Verdict) and not verdict.used


class Attestation:
    """The parallel judgement: the task, and every way of reading it without losing it.

    It owns the task for the whole of a word, so the one place that ends it is the
    caller's ``finally`` — a judgement read past its grace is still running.
    """

    def __init__(self, task: "asyncio.Task[Verdict | None] | None") -> None:
        self._task = task
        self._verdict: Verdict | None = None
        self._waited = False
        self.pending = task is not None

    @property
    def refuses(self) -> bool:
        return refuses(self._verdict)

    def poll(self) -> None:
        """Read the judgement if it has landed, leaving it running otherwise."""
        if self._task is not None and self._task.done():
            self._verdict, self.pending = _task_verdict(self._task), False

    async def lands_within(self, seconds: float) -> None:
        """Give the judgement a moment to arrive; a cancellation here is not swallowed."""
        if self._task is not None and self.pending:
            with suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(self._task), seconds)
        self.poll()

    async def withholds(self) -> bool:
        """Whether the answer stays off the page for now: refused, or not yet judged.

        Waited for once, briefly, so the first characters are not held back until the
        article's next chunk happens to arrive; after that the judgement is only read.
        """
        if self.pending and not self._waited:
            self._waited = True
            await self.lands_within(FIRST_PAINT_SECONDS)
        self.poll()
        return self.pending or self.refuses

    async def result(self) -> Verdict | None:
        """The judgement, waited for only as long as it can still matter."""
        await self.lands_within(ATTESTATION_GRACE_SECONDS)
        return self._verdict

    def cancel(self) -> None:
        if self._task is not None:
            cancel_task(self._task)


def _task_verdict(task: "asyncio.Task[Verdict | None]") -> Verdict | None:
    if not task.done() or task.cancelled() or task.exception() is not None:
        return None
    return task.result()
