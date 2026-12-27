# Simplify the implementation and split the oversized modules

**Next stage: 11 of 11.** Stages 01 to 10 are built.

The goal is a simpler implementation: one definition for each fact, focused
modules with one reason to change, no copied logic. Defects a reader can
plausibly meet are fixed in the stage that touches their code. The lasting
rules are in [the entry lifecycle decision](../decision-entry-lifecycle.md).

## How to work a stage

1. One stage at a time, through the loop in [AGENTS.md](../../AGENTS.md).
   Record the base commit. The stage before it must be on `origin/main` with
   CI green for that exact commit.
2. **Moves and behaviour changes are separate commits.** A move commit changes
   imports and nothing else in the moved code. Tests move with their subject
   in the same commit, and no assertion changes in it.
3. Update every importer, including `experiments/`, `tests/` and `tasks.py`.
   No forwarding modules, no re-exports. Patch targets written as strings in
   the tests (`"echo_words.api.…"`) move too.
4. A new Python test file is registered in `tests/conftest.py`.
5. Module names below are the intended cut. An implementer may adjust one that
   turns out wrong and says so in the report. The responsibilities are the
   requirement, and a line count is not.
6. Composition only: no mixins, no base class with one subclass, no protocol
   with one trivial use. A collaborator receives what it needs, never the
   whole pipeline.
7. Commit subjects start with `Simplify NN `. The stage commit advances the
   pointer above. `inv pre`, then `inv test`, then ask for that push. After
   it, watch CI for the exact commit before the next stage starts.

**Measurement.** No stage is meant to change what a model is asked or how its
answer is read. Stages 04, 05, 08 and 10 prove it: `prompt_fingerprint` for
every registered shot is the same before and after, and re-scoring recorded
runs under `experiments/.bench*/` gives the same metrics. If either differs,
fix the difference, or treat it as a change to the model path and run the
bench under the rules in AGENTS.md.

## Stages

### 01 · Protect a saved card

- `tasks.py`: `test` builds the browser bundle whenever `webapp/node_modules`
  exists, not only when `_static/index.html` is missing.
- `lexicon.py`: reading the response body (`totalhits`, snippets, page map)
  moves inside the existing error boundary. A missing or null count is
  unknown, never nought. Zero in one script with a failure in the other is
  unknown; a positive count stands. Nothing malformed is cached.
- `pipeline.py`: an exception from the reference lookup after `_store_card`
  is logged and means "no warning". The entry finishes with its controls.
- `anki.py`: `_remove_note_blocking` uses the guarded cleanup replacement
  already has (`_trash_replaced_media`, renamed for both uses), so a trash
  error neither hides a completed deletion nor skips the sync.
- Tests: `test_tasks.py` (build order, a failed build stops the run),
  `test_lexicon.py`, `test_pipeline.py` (lookup raises after one add: done,
  deletable, one note), `test_anki.py` (trash error: note gone, sync asked).

### 02 · Remove undo

- Delete the endpoint in `api.py`, `WordPipeline.undo`, `UndoState`,
  `History.undo`, `_latest_submissions`, `_sent_after` and both branches that
  build undo state in `_update_state`. "Delete this card" is unchanged.
- The rail's local "Вернуть" (`undoRemove` in `AddView.vue`) restores a hidden
  entry. It is a different feature and stays.
- Delete the undo tests. Where a test used undo to observe another rule,
  assert that rule directly on the entry or the note.
- Specs to current state: the Undo bullet and the in-memory state list in
  `functional-description.md`; `decision-product.md` (repeat sends, deleting
  a card, what resets on restart); `decision-interface.md` (restart, the two
  removals, the list of controls). User docs: `operations.md` in `en` and
  `ru`, and `pwa-install.md`.

### 03 · One answer record

- In `history.py` split `Entry` into its identity (id, language, words,
  context, typed and read-as wording, creation time) and an `Answer` record
  holding everything one run produces. The browser keeps seeing flat keys.
- The `done` event is the answer's own public form, replacing the hand-kept
  list in `_finish_entry`. Entry snapshots use the same form. Starting a new
  run replaces the record, replacing the field list in `_reset_reused_entry`.
  Keep explicitly what a rebuild carries over (recordings, the deeper
  article). `delete_card` keeps publishing a small patch.
- `reset` and `moved` events carry the blank answer, so `BLANK` in
  `useEventStream.js` goes. Browser-owned state (draft, chat, hidden,
  requested shape) is never in it.
- This fixes the reference warning, which reaches neither a live answer nor a
  reset today.
- Tests: new `test_entry_events.py` with an expected payload per event written
  out by hand; the stream merged in order equals the snapshot for success,
  refusal, rebuild, switch and deletion. In `test_e2e_answers.py` a word with
  no reference shows the warning live and after a reload, and loses it when
  the entry is analysed again as a documented word. `e2e_app.py` gains
  injectable reference fakes.

### 04 · Pipeline, part one: the leaf collaborators

Move out of `pipeline.py`, each with its tests out of `test_pipeline.py`:

| New module | Responsibility | From |
|---|---|---|
| `jobs.py` | the queued work and its results, data only | `Job`, `DetailJob`, `DetailSubject`, `ControlState`, `StoreResult`, status codes |
| `answer_reading.py` | pure decisions about a parsed answer | chips and senses, analysed-as, typo and correction helpers |
| `attestation.py` | asking and awaiting the "is it used" judgement | `_Attestation`, `_attest`, its waits |
| `reverse_lookup.py` | one reverse lookup, pool then paid | `_reverse_answer`, `_pool_reverse`, `_paid_reverse` |
| `recordings.py` | the recordings of one answer under one deadline | `_audio_paths` and the task helpers |

- The reference check (`_absent_from_references`) moves to `lexicon.py`.
- Tests: shared fakes go to `tests/fakes.py`. `ScriptedCascade` holds a copy
  of the paid step-up rules; tests about paid routing use the real `Cascade`
  over `FakeBroker`, and that copy is deleted. The rest keep a plain scripted
  stream.

### 05 · Pipeline, part two: the services

- `answering.py`: one submission from prompt to finished entry. `_answer`
  becomes a short sequence over named steps: stream, route by language,
  judge, store, finish.
- `detail.py`: the deeper article: request, restored subject, streaming,
  failure. The three copies of its `detail` event become one.
- `card_controls.py`: rebuild, switch and delete.
- `pipeline.py` keeps the queue, the single worker, revisions and admission.
- Then, as separate commits:
  - **Eviction.** `History` counts queued and running jobs per entry: up when
    a job is queued, down in the worker's `finally`, then trim. An entry with
    any is never evicted. This one rule covers answers, articles and queued
    rebuilds. The browser's `trim` in `useEntries.js` uses `isRunning`.
  - **The deeper article button.** A finished word follows the rule a sentence
    already has: the button can be pressed and the server's refusal is shown
    on the card. `detail_available` stops depending on the card model's key
    or on a cap that was spent when the word was answered.
- Tests: `test_entry_detail.py`, `test_card_controls.py`. A history limit of
  one with an article streaming, and with a rebuild queued behind another
  language: both finish. `test_e2e_card_controls.py`: a button refused under
  a spent cap works once the cap allows it, without a new answer.

### 06 · Anki

- `anki_store.py`: the live collection: open, add, replace, remove, counts,
  scheduling a sync.
- `anki_sync.py`: the AnkiWeb backend, credentials, full transfers, the retry
  on a stale login.
- `anki_notes.py`: note type, templates, fields, media and orphan checks.
- `anki_maintenance.py`: the two offline commands (`rebuild_note_type`,
  `clear_sense_labels`) and their previews.
- `test_anki.py` splits the same way. The transaction and the lock do not
  change.

### 07 · API

- `submissions.py`: `SubmissionRegistry` and turning a raw submission into
  what the pipeline is asked, so that the rules are testable without HTTP.
- Routers for words, languages and status; `create_app` assembles them. The
  status payload moves with its router. Static files stay mounted last.
- One mapping from pipeline errors to 410 and 409, replacing the copies in
  switch, rebuild, detail and delete-card. Statuses and bodies are unchanged.

### 08 · Prompts, cards and languages

- `prompt.py` keeps prompt text and the builders. Reading answers
  (`extract_answer`, `parse_reverse`, `parse_attestation`,
  `parse_submission_language` and their helpers) moves to `answer_parser.py`.
- `card.py` keeps the data types; payload parsing moves to `card_parser.py`,
  matching a form inside an example sentence to `example_forms.py`.
- `languages.py` keeps the configured table: load, validate, save. Scripts
  and transliteration move to `scripts.py`, checks and normalization of what
  the reader typed to `wording.py`.
- Compare the two JSON repair paths (`json_object`, and `_decoded` with its
  helpers) and share only what is truly the same rule.
- Proof: every prompt byte-identical, recorded answers parse identically.

### 09 · Browser

- `EntryCard.vue` becomes a layout over `EntryNotices.vue` (spelling,
  refusals, reference warning), `EntryActions.vue` (the control row and the
  delete question), `useRecordings.js` and `useSwipe.js`. Styles move with
  their markup.
- `useEventStream.js`, as separate commits:
  - each unfinished entry recovers by itself, with a request timeout: one
    failed or silent request no longer discards the others, and a transient
    failure is tried again at the next reconnect;
  - events that arrived during recovery win over older snapshots, and a move
    is announced to the reader once.
- `useResendQueue.js`: a failed write while loading no longer empties the
  visible queue. A word that could not be stored stays in the input field
  with a message in both interface languages.
- Tests: `useEventStream.test.js` mixes 200, 410, 503 and a silent request,
  and races a stale snapshot with a move; `test_e2e_resilience.py` recovers
  one entry while another fails; `useResendQueue.test.js` covers full storage.

### 10 · The bench

- `experiments/one_note_bench.py` stays as the command line. The rest goes to
  a package beside it, named so it does not shadow the entry point: fixtures
  and shots, recording and reading runs, metrics, gates, review packets,
  reports. `report_tier` splits by section.
- One registry of fixture groups replaces the three listings
  (`initial_jobs_for_tier`, `run`, `read`). One runner replaces the repeated
  `run_*` functions; each family supplies its jobs. Fixture order, tier sizes,
  ids, options and scoring stay as they are.
- Update the experiments that import it: `jev_attestation_bench.py`,
  `jev_equivalents_bench.py`, `language_bench.py`, `serbian_input_bench.py`,
  `two_requests_poc.py`.
- Proof: `report` and the review packet are identical before and after for a
  recorded smoke, confirmation and full run.

### 11 · The model calls

- `backend.py` is split, although it does one job: at its size it is hard to
  maintain. Four responsibilities: whether a paid call is allowed, the day's
  count and the last call's record; one answer from first step to last; the
  free pool's step (streaming, a replacement that wins the race, the next
  answer of the same call, the rating); the paid step. The state that one class
  now shares between its steps goes to the step that owns it. No import cycle,
  not even for types.
- `test_backend.py` splits with its subject.
- Proof: with a fake broker, old and new code make the same calls in the same
  order, count the same paid calls, deliver the same text and resets, and give
  the same ratings, records, errors and log lines. No prompt or parser changes,
  so no model is asked.
- In the last commit move anything lasting into the decision specs, delete
  this plan and make `CLAUDE.md` name the plans that are still open, if any.

## Decided, not to be reopened

- The operator set these aside as too unlikely to matter: a deeper article
  requested after a restart while the server's history is full; a retry sent
  as ordinary text after a missed event of a failed reverse lookup; the
  bench's wording for an article shown without a card, which no recorded
  answer has produced.
- Report retention on `gh-pages` and preference storage are outside this work.
