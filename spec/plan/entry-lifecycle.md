# Refactor entry lifecycle and answer delivery

**Next stage — 01 of 19.** The review at `603458b91` established the
failure cases with local probes and recorded
answers. See [evidence, goals and rejected alternatives](../decision-entry-lifecycle.md).
Read [AGENTS.md](../../AGENTS.md) and the relevant part of the
[functional description](../functional-description.md) before starting.

## Handoff for one stage

> Implement only the next numbered stage in this file. Follow the repository's
> implementation, independent review and fix loop for that stage. Report the
> commit range, checks and review results. Ask for approval for this push.
> After pushing to main, watch CI for the exact pushed commit. Report the
> run URL and outcome, then stop. Leave the next stage to a separate session.

1. Work in this checkout on `main`. Record the base SHA. For stage 02 onward,
   confirm the preceding stage's final commit is on `origin/main` and its CI
   succeeded using that SHA in the check below. If a stage has local commits
   or pending CI, finish that handoff
   first. Never bundle two stages in one push.
2. Add regression tests with each fix. For a pure extraction, pin existing
   behavior first. Use controlled fakes and gates for timing, with browser
   tests for browser behavior. Register new Python test files in the Allure
   mapping in `tests/conftest.py`. Keep the single FIFO worker, collection
   lock, existing cache and API compatibility. Update all importers on moves.
3. Advance the next-stage pointer in the stage commit. Use a subject starting
   with `Entry lifecycle NN ` on stage and fix commits. Find the preceding tip
   with `git log -1 --format=%H --grep='^Entry lifecycle NN '` using its number.
   The pointer names the candidate stage. Only successful CI unlocks it.
   Update the rationale only where the decision or evidence needs updating.
4. Complete review and all applicable measurements. Run `uv run inv pre` to
   convergence, then `uv run inv test` with both suites on the final commit.
   Until 01 is in place, run `uv run inv build-static` before testing.
   Verify the outgoing range contains only this stage and its fixes.
5. Obtain explicit approval for **this push** under AGENTS.md. Push the
   reviewed tip to `origin/main` without force. No deployment or release.
   Use the commands below, replacing `RUN_ID` with the matching database ID.

```sh
sha=$(git rev-parse HEAD)
gh run list --workflow ci.yml --event push --branch main --commit "$sha" \
  --json databaseId,headSha,status,conclusion,url
gh run watch RUN_ID --exit-status
gh run view RUN_ID --json headSha,headBranch,event,status,conclusion,url
```

Wait for the run to appear. Require the recorded SHA, branch `main`, event
`push`, status `completed` and conclusion `success` for the whole **CI**
workflow, including Allure. Missing, cancelled or failed runs block progress.
Inspect failed jobs, fix within the same stage, repeat review and gates, and
obtain approval for any corrective push. Watch the new SHA. Hand off the
stage number, base and final SHAs, CI link and next number outside git.
Do not create a follow-up commit just to record a run URL.

## Stages

Paths below use `src/echo_words/` for Python modules, `webapp/src/` for Vue
and `tests/` or `webapp/tests/` for their tests. Each heading is one push
and CI boundary. Read the measurement rules below before touching model paths.

### 01 · Build the current browser bundle before local tests

- In `tasks.py`, call the existing build helper before pytest whenever the
  frontend dependencies are installed, including when the index exists.
  Leave CI and deployment alone.
- In `test_tasks.py` fake the commands. Check build → pytest → frontend with
  an old index, and that a failed build stops the run.

### 02 · Distinguish an unknown reference result from a miss

- In `lexicon.py`, validate counts, snippets and page maps inside the provider
  error boundary. Never cache a malformed result as a miss. Preserve cancellation.
- In `test_lexicon.py` cover HTTP 200 with missing and null counts, malformed
  pages, valid zero, and alternate-script failure. Zero plus failure is
  unknown. A positive count plus failure keeps the positive evidence.

### 03 · Keep a successful save when reference lookup fails

- In `pipeline.py` isolate optional reference work after storage. A lookup
  exception must leave the store result authoritative. Log the failure,
  omit the warning and complete controls, undo and publication exactly once.
  Keep actual add and replacement failures distinct.
- Extend `e2e_app.py` with injectable offline reference fakes. In
  `test_pipeline.py` and `test_e2e_answers.py` fail a lookup after one add.
  Assert a completed answer, no retry offer, working deletion and eligible
  undo in separate cases. Check a failed replacement keeps the old note.

### 04 · Deliver and clear reference warnings

- In `pipeline.py`, `history.py`, `composables/useEventStream.js` and
  `components/EntryCard.vue`, carry the warning, exact search link and
  searched wording through completion and recovery. Clear stale values
  on reuse and reset. Keep the existing search destination.
- Update event expectations and component tests. In `test_e2e_answers.py`
  check `bookshelfy` with both sources empty, a normalized headword, live
  completion, reload, missed completion and reuse with a documented word.
  Unknown references produce no warning.

### 05 · Share one public answer projection

- Extract the answer fields shared by `Entry.public()` and the full
  `done` event beside the entry in `history.py`. Keep snapshot-only identity
  and activity, resets, detail events and deletion patches distinct. Preserve
  all existing keys and browser-owned state.
- Move the event contract cases from `test_pipeline.py` to
  `test_entry_events.py`. Extract only shared fakes they need into a test
  helper. Keep an independent expected payload per event kind. Compare the
  merged stream with the snapshot for success, refusal, rebuild and delete.
  In `useEventStream.test.js` preserve drafts, chat, hidden state and retry data.

### 06 · Isolate orphaned media cleanup

- In `anki.py` share guarded cleanup across removal and replacement. Keep
  orphan detection under the collection lock. After a successful deletion,
  log cleanup failure and schedule sync. Propagate a failed note removal.
- In `test_anki.py` inject trash and removal errors separately. Check sync
  scheduling, shared files, replacement rollback and retained browser audio.

### 07 · Give delete and API undo the same removal outcome

- In `pipeline.py` keep selection of the note separate. After a successful
  removal, update only controls and undo state still matching that note ID.
  For a surviving owner, clear card metadata and publish the small deletion
  patch. Leave rail hide/restore and the API-only nature of undo unchanged.
- Cover per-language undo, moved and evicted entries, newer sends and retained
  notes in `test_pipeline.py`. In `test_e2e_card_controls.py` call the undo
  endpoint and verify the open card loses delete while analysis and audio stay.

### 08 · Extract note bookkeeping from answer processing

- Move the bookkeeping part of `_update_state` to one small operation beside
  history and undo state. Construct `UndoState` once. Keep submission,
  first successful repair, replacement and failed replacement eligibility
  explicit. Leave parsing, paid routing, queue order and counters unchanged.
- In `test_history.py` and `test_pipeline.py` pin latest-send order, pending
  duplicates, lookups, moved tabs, switches, repair and two languages.

### 09 · Protect admitted detail until it settles

- Give `History` the active IDs needed during add and trim. In `pipeline.py`
  protect queued and streaming detail, release on every exit and trim again.
  Preserve independent spelling revisions. Use `isRunning` for trimming in
  `composables/useEntries.js`. Allow overflow only while eviction is unsafe.
- Move detail lifecycle cases into `test_entry_detail.py` using the shared
  test helpers. Gate a first delta at limit one. In `useEntries.test.js` and
  `test_e2e_resilience.py` exercise a 51st same-language send, the live dot,
  completion, failure, all-busy overflow and isolation of another language.

### 10 · Admit restored detail before inserting it

- In `pipeline.py`, resolve a missing entry's subject without mutating history.
  After availability refresh, recheck live ownership, revision, cache and
  pending work. Insert a restored entry already protected only on admission.
  Keep restored card controls expired.
- In `test_entry_detail.py` and `test_api.py` cover refusal at capacity with
  existing controls intact, restoration when all slots are busy, simultaneous
  requests buying one call, a spelling switch and recovery after restart.

### 11 · Protect a queued card repair

- In `pipeline.py` extend server retention to queued rebuilds by revision.
  Preserve the old answer until the first delta. On refusal, cancellation,
  supersession or completion release only that job's protection and re-trim.
- Block the worker on another language in `test_pipeline.py`. Queue a repair,
  fill the original language and verify the repair runs once. Test a spent
  cap and supersession. Cover the failed-card button in
  `test_e2e_card_controls.py`. Keep existing-card rebuild API-only.

### 12 · Recover unfinished entries independently

- In `composables/useEventStream.js` keep the receipt barrier. Bound each
  GET with the existing request timeout option. Apply each successful result
  without waiting for a stalled peer. Patch only failure fields on 410, keep
  transient failures eligible for recovery and preserve the caller's error
  signal. Keep newer live events authoritative.
- In `useEventStream.test.js` mix 200, 410, 503 and a stalled GET. Check
  detail-only recovery keeps the base answer. In `test_e2e_resilience.py`
  verify the next reconnect fetches only unfinished local work.

### 13 · Reconcile overlapping reconnects

- In the same composable coalesce another open during recovery, invalidate
  late replies on stop and replay newer data without repeating navigation.
  Keep the existing stream transport.
- In `useEventStream.test.js` race a stale snapshot with a terminal event,
  a move, stop and reopen. In `test_e2e_reverse.py` check a move follows the
  selected entry once and leaves a reader who moved on alone.

### 14 · Check detail availability independently of card repair

- In `pipeline.py` keep the card alias for repair and the detail alias for
  word and sentence detail. In `components/EntryCard.vue` let a live request
  explain a current refusal even with stale cached availability. Retain the
  pending guard, global paid switch, cap and cached article shortcut.
- In `test_entry_detail.py`, `EntryCard.test.js` and browser controls tests,
  cover missing keys independently, disabled paid access, cap rollover after
  reload and a second tap costing no call. Keep the actual model choice intact.

### 15 · Make offline queue writes explicit

- Separate reading, ID migration and writing in `composables/useResendQueue.js`.
  Keep readable records visible. Persist a legacy ID before sending it.
  Preserve order and stable IDs through failed writes and retries. In
  `views/AddView.vue` retain unsaved input, report the failure in both UI
  languages and leave no unsaved twin in the queue.
- In `useResendQueue.test.js`, `AddView.test.js` and `test_e2e_resilience.py`
  cover read-only storage, migration, failed enqueue, acknowledgement and
  refusal writes, reload and eventual recovery. Preserve intentional repeats.

### 16 · Stop duplicating paid routing in test doubles

- In the pipeline tests use the real `Cascade` with `tests/fakes.py` provider
  doubles for paid handover decisions. Remove the redundant paid routing
  logic from `ScriptedCascade` once its callers are migrated. Keep simple
  gated streams for presentation tests. Leave production routing untouched.
- Verify an unusable payload leaves the article and offers repair without
  spending, a declared typo hands over when allowed, and a refusal alone
  never buys a call. Check call counts and the final visible answer.

### 17 · Share the ordered benchmark fixture list

- In `experiments/one_note_bench.py` enumerate the seven common groups once
  for `initial_jobs_for_tier`, `run` and `read`. Retain extra reader families,
  dependent calls and explicit IDs outside the selected tier.
- In `test_one_note_bench.py` compare ordered IDs and prompt fingerprints
  for all tiers, unknown-ID errors, resume and archived generations. Keep
  frozen counts, CLI, reports and scoring identical.

### 18 · Separate benchmark visibility from card eligibility

- In the same bench, distinguish what reaches the reader from what can
  produce a note. Preserve the existing promotion thresholds and deterministic
  gates. Make the packet describe the measured answer only. Keep old packets.
- Use the two recordings identified in the rationale as a labelled combined
  case in `test_one_note_bench.py`. Commit only the required answer data
  under `tests/data/`. CI must work without local bench directories.
  Cover a retained typo with a suggestion,
  a changed headword with both second verdicts and an unreadable answer.
  Compare counts and gates on recorded data. Stop for an operator decision
  if fixing reporting would require a gate change.

### 19 · Preserve reverse retry intent after recovery

- In `pipeline.py` and `history.py` carry the resolved reset intent in
  snapshots of reversed entries only. Keep explicit unit intent for a phrase,
  and the actual resolved intent for sentence translations. Preserve ordinary
  chip metadata. Check merging and retry in `useEventStream.js` and `AddView.vue`.
- In `test_e2e_reverse.py` and `AddView.test.js` compare the retry POST after
  a live reset and a missed one. Include `сдаться` → `give up`, a single
  equivalent and a translated sentence. Assert wording, context, intent,
  lookup-only and no repeated forced reverse. Measure before shipping.
- In the final stage commit, carry lasting decisions into the relevant
  decision specs, remove this plan and restore the plan index in `CLAUDE.md`.
  The final push still needs the same exact-SHA CI check.

## Measurement rules

Apply AGENTS.md to the actual diff in every stage. Keep structural changes
away from prompts, model selection and answer interpretation. For 18, replay
is a comparison of reports. Any change to how model answers are read requires
the real-model gate. Stage 19 changes retry routing and requires that gate.

Before spending quota, pin the affected inputs and verify that the bench
exercises the changed path. For 19 cover the downstream unit and sentence
requests after recovery. A reverse translation alone misses the retry.
Use the existing bench tier procedure and a dedicated output directory.
Resolve missing fixture coverage or manifest decisions before running.
Check provider availability first, resume interrupted runs with `--resume`,
and obtain approval before any paid run. Have a fresh agent read every
packet item in the same turn and record the decision in the relevant spec.
No push with required measurement, semantic review or gates outstanding.
