# echo-words — agent instructions

echo-words is a private, tailnet-only vocabulary assistant: a FastAPI
backend plus a Vue 3 PWA, streaming a linguistic analysis of a word and
adding a two-direction note to the source language's Anki deck. It keeps
no application database.

`AGENTS.md` is a symlink to this file — one document, whichever name the
tool looks for.

**Asked to install, update or move echo-words, not to change it?** When the
person you work for wants it installed on their own server — the Quick start's
agent prompt — updated there, or moved to a new VM, follow
`docs/includes/agent-install.md` instead. Everything below governs changes to
the code and does not apply to those.

---

## Where the specification lives

- `spec/functional-description.md` — WHAT to build. The source of truth:
  on any conflict with this file or any other document, it wins.
- `spec/decision-*.md` — background for settled decisions: the guard list
  of product decisions (`decision-product.md`), the user interface
  (`decision-interface.md`, `decision-chat-interface.md`), the two input
  shapes (`decision-phrases-and-sentences.md`), what an answer contains
  and in what order (`decision-answer-shape.md`), which cards one note
  produces (`decision-card-shapes.md`), what letters prove about a typed
  word's language and the reverse lookup's prompt
  (`decision-reverse-translation.md`), what happens to an entry and its
  note and how the code is divided (`decision-entry-lifecycle.md`),
  spaced repetition, TTS,
  the LLM backend, and the deployment host, its rules and its tooling
  (`decision-deployment.md`). They hold the reasoning
  and the measurements behind the choices. Do not re-open them.
- `spec/plan/` — work that is started and not finished, one file each.
  **Read these first when picking work up**: each says where its work
  stands, what is already built, what its experiments established and
  what is left. There are no open plans.
  Writing a defect into a decision spec documents it; it does not accept
  it, and only the operator accepts a limitation of the product. Write
  a new plan only for work that needs one, and delete it once that work
  has landed; what outlives it moves into a decision spec. A plan is not
  an archive.

---

## How anything is implemented — the orchestration loop

**Every change to the product goes through this loop, whatever its size**:
code under `src/` and `webapp/`, tests, prompts and their parsers,
`experiments/one_note_bench.py`, `tasks.py`. The session the operator
talks to is the **orchestrator**. It never writes product code itself: it
briefs fresh agents, verifies and triages what they report, and decides
when the work has converged. Editing a spec or a plan only to record an
operator decision is not implementation and is done directly.

A **fresh agent** inherits none of the orchestrator's context. Use the
agents native to the environment running the orchestrator:

- In Codex, use `spawn_agent` with `fork_turns: "none"` and the
  orchestrator's Codex model.
- In Claude Code, use the Agent tool with a general-purpose agent and
  `model: opus`.

Never inherit or fork the orchestrator's conversation, never substitute
a cheaper model (a blocked required model is a reason to stop and ask),
and never switch environments to obtain an agent. Never use an isolated
worktree (the recorded bench runs under `experiments/.bench*/` are
git-ignored and a worktree lacks them). Agents run one at a time in this
checkout. The unit of work is one plan step, or one request where there
is no plan; record its base commit before round 1. Tell the operator in
one line which agent is running and why, each time one starts.

### 1. Implement

Brief a fresh **implementer** with the plan file and the step: do only
this step, as this file requires; write the tests the step lists; where
the step touches the model path, run its measurement (a free-pool bench
follows the quota rules below; a paid run is money, so it comes back to
the orchestrator to ask the operator); run `inv pre` until it converges
and `inv test` until green; commit locally; report the commits, the gate
results, the measurement's state, and anything in the plan found wrong or
ambiguous. When a bench ran, a separate fresh agent reviews its packet
semantically before the step goes to review.

### 2. Review

Brief a fresh **reviewer** that wrote none of the code with the plan step,
the commit range `base..HEAD` and this file. It reads and runs; it never
edits or commits. It checks that the diff does what the step says and
nothing more; correctness, each finding naming a concrete input or state
and the wrong result it produces, verified by reading the code or running
a test, never speculated; conformance to the functional description and
the decision specs, and that the specs the step names were updated to
current state without implementation detail; this file's rules (tests
shipped with the code, browser-only behaviour in an e2e test, imports,
comments, no re-export shims, no real network in tests); and, where the
model path changed, that the bench ran and its packet was reviewed by an
agent that did not run it.

From round 2 it also gets the findings fixed so far, to confirm each one,
and the **settled list** — findings rejected with their reasons, re-raised
only with new evidence. It reports one item per finding: id; severity
(`must-fix`: wrong behaviour, a spec or rule violated, a missing test, a
failed gate; `should-fix`; `nit`); component (the file or module); the
failure scenario; the evidence; and whether it is a regression from a
fix, missed earlier, or new.

### 3. Triage — the orchestrator

Verify every finding yourself — read the code, run the test — before
deciding; never accept or reject on the reviewer's word. Then:

- **fix**: verified, and inside the step or a rule of this file;
- **reject**: not reproducible, outside the step, contradicting a decision
  spec, an accepted limitation, or preference. The reason joins the settled
  list. A real product defect outside the step goes into the final report;
- **operator**: needs money, a push or a deploy, or a change to a decision
  spec or a project invariant. Collected for the final report, never
  decided here.

A test gap shown by deliberately breaking the code is a `must-fix` only when
that break changes a recorded bench answer; one that changes only a made-up
input is a `nit`. Code that reads model answers is pinned by a test built
from real recorded answers, not by made-up inputs alone.

A `nit` never starts a round by itself: it rides with a round that happens
anyway, or it is dropped. Keep a ledger in the session scratchpad, not in
the repo: round × finding × severity × component × verdict.

### 4. Fix

Brief a fresh **fixer** with the plan step, the commit range and only the
findings triaged **fix**, each with its evidence: fix these and nothing
else; add a test that fails without the fix wherever the finding is
behavioural; `inv pre` and `inv test` to green; commit locally; report
what changed per finding. A fix that changes what the model is asked
re-opens the step's measurement. Then back to 2, with a new reviewer.

### Converged, and done

Converged: a review round yields no verified `must-fix` and no `should-fix`
triaged **fix**. The step is done only once the orchestrator has itself run
`inv pre` and `inv test` green on the final commit, the measurement and
its fresh review are finished, and the plan and specs are updated as the
step says. Then report to the operator — rounds and verified findings per
round in one table, and every **operator** item — and ask to push. Local
commits need no approval; a push or a deploy always does.

### Not converging — stop and come back

Stop the loop and return to the operator when any of these holds:

- a round's verified `must-fix` count is not lower than the round before,
  twice running;
- one component draws verified `must-fix` findings in three rounds;
- a finding fixed in one round comes back in a later one;
- the step would need a second bench run (the free quota does not stretch
  to re-measuring every fix);
- five review rounds pass without convergence.

Before returning, find the cause in the ledger: tally findings by component
and category across rounds and name the hotspot. Say which it is: the plan
is ambiguous or contradicts itself; two specs or invariants pull against
each other; the mechanism costs more than its value; a test seam is
missing; or reviewers keep re-raising settled points. Then propose
specific simplifications — of the plan, of the product's behaviour, or of
a project invariant — each described as what the person using the app
sees, side by side with its cost, with one recommendation. The right cut
is usually the hotspot itself: the component that keeps producing
findings is removed or narrowed, not patched a sixth time.

---

## Key commands

| Task | Command |
|---|---|
| Lint + format + type-check | `uv run inv pre` |
| Full test suite (Python + frontend) | `uv run inv test` |
| Python tests only | `uv run pytest` |
| Frontend tests only | `npm --prefix webapp test` |
| Browser e2e only | `uv run pytest -m e2e` |
| Dev server (auto-reload) | `uv run inv dev` |
| Build the PWA into `_static/` | `uv run inv build-static` |
| Recapture the README and docs screenshots after a visible UI change | `uv run inv readme-screenshots` |
| List every task | `uv run inv --list` |

The `uv run` prefix is optional inside an activated `.venv`.

**Never call Ruff directly** — not `ruff`, not `uv run ruff`, not `uvx
ruff`. `inv pre` runs ruff, ruff-format, pyrefly and the file-hygiene
hooks with the project's own configuration, and it is the only gate that
matches CI. An editor's lint panel does not substitute for it: it misses
ruff-format drift, pyrefly findings, and hook-driven file rewrites.

---

## Environment setup

A bare `uv sync` is not enough to reach a green suite:

1. `uv sync` — the default and `dev` groups (pytest, ruff, pyrefly,
   invoke, pre-commit). The pyrefly hook runs `.venv/bin/python`, so the
   venv has to exist. Adding a dependency also means `uv lock`; CI
   installs with `--frozen`.
2. `npm --prefix webapp ci` — `inv test` **skips** the frontend suite
   when `webapp/node_modules` is missing, and CI does not. A run without
   it is not a full run.
3. `uv run playwright install chromium webkit` — the browsers the e2e
   suite (`tests/test_e2e_*.py`) drives: Chromium throughout, WebKit
   where Safari parts ways with it. Without them those tests error rather
   than skip. They load the built PWA from a real server, so `inv test`
   rebuilds `_static/` first; without `webapp/node_modules` it builds it
   only when it is missing.

`languages.toml` is needed only to run the app, and `inv dev` creates it
from `languages.example.toml`. Never work around a missing dependency or
binary by skipping tests — fix the environment.

---

## Non-negotiable done gate

Before telling the user anything is "done", "ready", "fixed", "landed" or
"green", both of these must have been run, in this order, and seen fully
green:

1. `uv run inv pre` → "All checks passed!" on every hook, `0 errors` from
   pyrefly.
2. `uv run inv test` → pytest `N passed` with zero failures or errors,
   and the frontend suite passed rather than skipped.

A milestone is done only when both are green.

- Run `inv pre` after each discrete batch of changes, not once at the end
  of the session. If a hook rewrites files (ruff-format,
  end-of-file-fixer, trailing-whitespace), re-run it until it converges —
  "files were modified by this hook" is a pending fixup, not green.
- Fix what `inv pre` reports even when it looks pre-existing or unrelated
  to the change. The only way to defer one: confirm it fails on `main`
  too, and get the user to agree to defer it in the same turn. Silently
  calling an error out of scope misreports the state of the tree.
- No exceptions — not for a docs-only change, not for a green run from
  three turns ago, not for a narrow `pytest -k` subset.
- Never bypass a hook with `--no-verify`.
- Never present changes as ready, or ask for permission to commit, before
  both commands have completed successfully.

### Nothing that touches the model ships unmeasured

Anything that changes what the app says to an LLM or what it does with the
answer — a prompt, a prompt fragment, a switch that varies one, the payload
contract, the parser that reads it — is **not done until it has been run
against real models** through `experiments/one_note_bench.py`, with fixtures
covering the new behavior, and the results read.

Mocks prove that our code does what we wrote; they cannot prove a model obeys
an instruction. Shipping a prompt change on a green mocked suite is releasing
untested code into the only part of the system whose behavior we do not
control. There is no "the sentence is only added on a new path, so the
canonical prompt is unchanged" exemption: the new path is the change.

The gate is on that machinery, not on the language directory: a row there is
data, and adding one asks the same prompt with a different source-language
name. What is known about a language's answers is carried by the row itself and
shown to the reader — the operator accepted that in
`spec/decision-llm-backend.md`, which is also where a row moves from unmeasured
to vouched, by measurement and never by an edit.

If running the bench needs something only the operator has — API budget, a
manifest decision, time — say so and ask. Never present the work as finished
with the measurement outstanding, and never let a repo rule about bench gates
become the excuse for skipping it.

**The automated screen is not acceptance.** `report` prints
`semantic_review_required` and writes a review packet because a green screen
proves conformance to contracts, not that the answers are any good: only reading
the concrete items catches a card headed by a word from the wrong language, an
invented etymology, or a coinage carded with a confident sense. So a bench run is
finished only when a **fresh agent** — one that did not run the bench — has
semantically reviewed every item of `review-packet-*.json`, and the decision is
recorded in a `spec/decision-*.md`. Fresh is the point: the reviewer must not be
the party defending the result.

Run it in the same turn the report lands. A mandatory check is work to discharge,
never an outstanding item to hand back — reporting that the review is still owed
is not a substitute for doing it, and neither is waiting to be asked.

**Plan the experiment before spending the pool.** The free pool has a daily quota
that a tier does not fit twice, and buying paid answers is no way around it: the
app itself runs on the pool, so only pool answers measure what ships. Spend it
like the finite shared resource it is.

- One change per measurement, measured by a tier. Repeated one-shot probes are
  the trap: each is an n of 1 that cannot separate a better prompt from a
  different model answering, and four of them cost a day of quota and buy no
  evidence. When a single fixture must be checked, check it once and treat the
  result as a hint, never as a finding.
- Decide the fixtures before the run, and check each one instantiates the
  requirement. A fixture that trips a different behaviour — a word the judgement
  refuses, an everyday word where nothing should fire — measures that other
  behaviour and nothing else.
- Read availability before reading results. Provider answers well below the run
  before it, or the workhorse model absent from the tally, means an exhausted
  pool: that run is void, and its numbers say nothing about the change. Say so
  and wait for the quota rather than reporting it.
- A run interrupted by exhaustion is resumed, never restarted: `--resume` keeps
  every answer already bought.

---

## Tests

- Every new module or function ships its tests in the same commit. Never
  skip them, never defer them to a later milestone. `experiments/` is
  outside the product and gets no tests in CI; the one exception is
  `one_note_bench.py`, because every model change is gated on it.
- **Behaviour that only exists in the browser gets a browser test.** The
  `e2e`-marked suite runs the real server, the real pipeline and the built
  PWA in Chromium, with only the LLM faked, and it is where what the reader
  is left looking at after a failure is pinned. The fake answers stop at a
  gate the test opens by hand, so a provisional state is asserted rather
  than raced. A regression that a component test and an API test both pass
  belongs there.
- Iterate with `pytest -k …` if it helps, but verify with the full suite.
- No real network, Anki sync, LLM, or TTS calls in tests — fake or mock
  every boundary. The deploy tests must stay blind to the operator's own
  `.deploy/.env`. The M0 harness in `experiments/` is the sanctioned
  exception and stays out of CI.
- **Never leave a failing test. Every session starts from green.** `main`
  is green, so there is no "pre-existing failure" to ignore: red is
  either something you broke or a test that rotted — most often a flaky
  or date-dependent one (a hardcoded date aged out of a rolling window,
  an order-dependent assumption, a real clock). Diagnose the root cause
  and make the test deterministic; do not skip, `xfail`, delete, or hand
  back a red suite calling the failures unrelated. If the cause is
  environmental, fix the environment, not the assertion.

---

## Code conventions

- Python 3.12+, `src` layout, hatchling packaging — do not restructure
  the packaging. Dependencies via `uv`, with `uv lock` on every change.
- **English only** in comments, docstrings, plans, and in-repo docs.
  Reply to the user in the language they used, in its native script.
  Data literals — a language name, a deck name, a voice id — keep their
  original script and stay quoted so they remain grep-able; never
  transliterate them.
- **All imports at module top level.** No in-function imports for lazy
  loading, none to break a cycle — fix the dependency structure instead.
  The two sanctioned exceptions are llmbroker (`broker.py`) and piper
  (`audio.py`).
- No `from __future__ import annotations`.
- **No re-export shims.** When a symbol moves, update its importers to
  the new module instead of leaving a proxy behind. This does not forbid
  importing a shared helper — duplicating logic to avoid an import is the
  worse outcome.
- Comments and docstrings are for a non-obvious *why*, in one or two
  lines: a hidden constraint, a workaround for a library quirk, an
  invariant, behaviour that would surprise a reader. Never restate what
  the code does, never argue a design decision there (that belongs in
  `spec/`), and never cite a plan file or a milestone number — plans are
  ephemeral, the code is not.

### Plans and specs

- `spec/` captures architectural decisions and business requirements
  only. Never function signatures, argument lists, field names, or class
  structure — the code is the source of truth for those.
- Specs describe the **current state**. Motivation, experiments, and
  measurements are welcome; implementation history ("previously X, now
  Y", "approach Z was removed") is not — git records the evolution.
- Plans are implementation guides and may be as detailed as needed:
  signatures, exact patterns, snippets, verification commands. When a
  plan's work has fully landed, its spec-worthy content moves into a spec
  file; a plan is not an archive.
- Where a plan and the functional description disagree, the functional
  description wins, and the plan is corrected in the same commit.

---

## DevOps

- Deployment is `invoke` tasks run over ssh from the operator's machine:
  `inv setup-app` (one-time, idempotent), `inv deploy --ref=…`,
  `inv status`, `inv healthcheck`, `inv logs`. The host and the rules it imposes are in
  `spec/decision-deployment.md`; what each task does is `tasks.py`, with
  the operator walkthrough in `docs/src/en/deploy-oracle.md`.
- **Deploy an exact ref.** `inv deploy --ref=…` pins the ref to a single
  commit; the server checks that commit out and builds it there, so the
  local branch and any uncommitted work take no part in what ships. The
  ref only has to exist locally, and it must be pushed to the origin the
  VM clones from.
- **Never edit files on the server.** The remote checkout is a deploy
  target, not a working copy — fix it in the repo and deploy again.
  `deploy` refuses to run over remote working-tree changes.
- **The frontend is built on the VM**, by the deploy itself: after
  `uv sync --no-dev` the server runs `uv run --no-dev inv build-static`,
  so `_static/` can only come from the deployed commit. `inv setup-app`
  installs Node 22, and `invoke` is a runtime dependency because of it.
- **Secrets live in the gitignored `.deploy/.env`**, documented variable
  by variable in the committed `.deploy.example/.env`. Provider API keys
  and AnkiWeb credentials never enter the repo, a test fixture, or a log
  line.
- A deploy is finished only when its health poll passes — `inv deploy`
  gates on `GET /api/health` instead of a fixed sleep. Confirm afterwards
  with `inv status` and `inv logs`.
- Host changes belong in the `setup-app` / host-prep scripts in
  `tasks.py`, so the VM stays reproducible from the repo — never in a
  one-off ssh session.
- Releases go through `inv ver-release` / `ver-feature` / `ver-bug`,
  which only tag the current pushed commit: the tag is the version, and no
  file holds it. The tag starts the publish workflow, which runs no tests: it
  waits for the CI run of that commit and publishes only if it passed.
- Commit straight to `main` — no working branches, no PRs. Releases are
  protected by their tag and by the PyPI publication, so `main` is a
  working surface and breaking it costs nothing.
- **Never `git push` and never `inv deploy` without the operator's explicit
  approval for that push and that deploy.** Approval is per act: an earlier
  "yes, ship it" covers the change it was given for and nothing after it. A
  conditional — "fix it properly and deploy" — is not approval either; it
  says what to build, not when to publish it. Green gates, a passed review
  and a measured bench are reasons to *ask*, never reasons to skip asking.
  Committing locally needs no such approval; leaving the machine does.
