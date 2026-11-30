# Two short requests sent at the same time — proof of concept

Status: not started. Nothing in `src/` or `webapp/` changes in this plan; it is an
experiment whose result goes to the operator as a recommendation.

## Why

Today one request (`build_prompt` in `src/echo_words/prompt.py`, about 1,800 words
for a German unit) asks the model for the whole explanation first and the card
JSON last, with about fifteen card rules in between. On the free workhorse the
card copies what the explanation already wrote, and the remaining card faults
trace to that (measured in `experiments/.bench-citation-form-v2`, prompt of commit
8d1880c75):

- `Kindern`, `Männer` carded `das Kind`, `der Mann` with plural translations
  (дети, мужчины): the explanation opened by translating the typed plural.
- `Kalter Krieg` carded without an article and its example sentence copied as
  "Der Kalter Krieg", while the explanation's own forms table had "des Kalten
  Krieges" right.
- `Gelbe Seiten` cited without `die`.

The operator's view (2026-11-30): a cheap model with plain language should do as
well as the free one; the problem is the prompt, not the model. Option D, chosen to
try first: split the one request into two short ones sent at the same time.

- **Card request**: only the unit/text decision and the card JSON, with only
  the card rules. Target: about a third of today's length.
- **Explanation request**: only the visible explanation (heading,
  translations, forms, usage, origin, examples), with no JSON and no card
  rules.

The explanation still streams as fast as today, and the card is decided without
being primed by the explanation. Cost: two free calls per lookup instead of one.
Production makes about 460 lookups a month, far below the free limit.

## What the proof of concept is

A standalone script, `experiments/two_requests_poc.py`, outside the product:

- no change to `src/`, `webapp/`, `one_note_bench.py` or `tasks.py`;
- no CI tests, as for every experiment other than the bench.

It imports what it needs from `echo_words` and from `experiments/one_note_bench.py`:
- the fixtures;
- `prompt_for` as the baseline wording;
- the broker setup;
- the scoring helpers.

It does not copy them.

1. **Write the two prompts in the script**, derived from today's
   `_OPEN_PROMPT`.
   - **Card prompt.** Keep:
     - the unit/text decision;
     - the JSON schema and the `===CARD===`-free output: the JSON alone, so
       `extract_answer` must be fed `===CARD===\n` + JSON, or the script
       parses with `json_object`;
     - the word_relation and suggestion rules;
     - submission_language (only when typed);
     - the meanings, labels and highlighted-example rules;
     - the citation rule;
     - segments and combinations;
     - the language-neutral wording: no language-specific instructions,
       per the 2026-11-27 operator decision.

     Drop everything about the explanation: format, length, origin and the
     forms table. Put the card-critical rules (word, citation, translations of
     the citation) first, next to the fields they govern, and state each once.
   - **Explanation prompt.** Keep the unit/text decision and the six-part
     explanation and text-translation rules. Drop the JSON and every card rule.
     The heading follows the same citation sentence as the card prompt, in one
     line.
   - Print both prompts rendered for `Kindern` (German → Russian) to the
     output directory, with their word counts, before any call is made.
2. **Fixtures, fixed before the run:**
   - the 23 `run-articles` fixtures (`ARTICLE_CASES`): 18 nouns and 5
     controls, French and Spanish included;
   - the unit and text fixtures of the smoke tier's initial jobs
     (`initial_jobs_for_tier("smoke")`): every language, including the typed
     ones that ask submission_language.

   Leave out clicks, corrections, attestation, follow-up, context-selected
   units and the paid deeper article: none of them is what this tests.
3. **Ask both prompts per fixture** on the free pool:
   - concurrently, as the app would;
   - with the bench's pacing (`--pace 2 --concurrency 1` between fixtures);
   - resumable (`--resume`), keeping every bought answer, in
     `experiments/.bench-two-requests`.

   Record per call:
   - which model answered;
   - the time to the first token and to the end;
   - the raw text;
   - the prompt hash.

   About 2 × (23 + smoke units) calls, which fits one day of free quota.
   Read availability first: if the workhorse is absent from the tally or
   answers fall well below the run before, the run is void. Wait for the
   quota and resume.
4. **Baseline:** the recorded answers in `experiments/.bench-citation-form-v2`
   for the same fixture ids; do not buy them again. Before comparing, check
   that `prompt_for` still hashes to that directory's recorded `prompt_hash`
   for every fixture. If the shipped prompt moved since 8d1880c75, say so: the
   comparison is then against a stale baseline, and the operator decides
   whether to re-buy it.
5. **Score with the app's own parser and card rendering**, as the bench's
   `report` does:
   - **articles:** nouns carded in the expected citation; controls carded
     as typed; anything added to a control;
   - **every unit:** headword, word_relation, suggestion,
     submission_language, citation, translations, labels, examples; a
     side-by-side diff against the baseline card per fixture;
   - **agreement:** does the explanation's bold heading name the same unit,
     and the same unit/text decision, as the card? Count every
     disagreement. Two independent answers can now contradict each other on
     screen, and that is the new risk this design brings;
   - **speed:**
     - median and worst time to the first token of the explanation
       request, against the baseline's full answer;
     - median and worst time to the end of the card request, against the
       baseline's time to the end of the whole answer, since that is when
       today's card is ready;
   - **parse failures,** per request.
6. **Write a review packet** (`review-packet-two-requests.json`): per fixture,
   the baseline card, the new card, the new explanation's heading and first
   lines, and the agreement verdict. A fresh Opus agent that did not run the
   script reads every item semantically, as the repository's bench rule
   requires, in the same session.

## What decides it, set before the run

The split is worth building only if all of these hold:

- nouns carded as expected ≥ 16/18 and controls 5/5: no worse than the
  baseline;
- by the semantic review, fewer card faults than the baseline across all
  fixtures, and no fault the baseline did not have in a language it got right.
  Plural translations for `Kindern` and `Männer` count as faults;
- explanation and card disagree on the unit or the unit/text decision in at
  most one fixture;
- the explanation's first token is no slower than the baseline's (median within
  0.3 s), and the card is ready no later than the baseline's whole answer
  (median).

One run with one answer per fixture is a hint, not proof. A clear win across
many fixtures counts. One or two fixtures flipping either way do not.

## Done, and what comes back to the operator

- Report, in plain words with a side-by-side table: baseline against split, per
  criterion above, plus the reviewer's list of faults gained and lost.
- One recommendation:
  - build the split into the app, as a new plan with its own steps for the
    pipeline, streaming, the e2e tests, the bench and the decision specs
    (`decision-answer-shape.md` and `decision-llm-backend.md` change, which
    is an operator decision);
  - or drop it. Then, if card faults remain, propose the next prompt
    experiment (for example: card JSON first in one request).
- Record the measurement and the semantic review's outcome in
  `spec/decision-llm-backend.md`, as current findings without implementation
  history.
- Commit the script and the spec note locally. Then delete this plan, since its
  result now lives in the spec. No push without the operator's approval.

## Who does what

- The orchestrator briefs one fresh Opus general-purpose agent, no worktree, to
  write the script, print the prompts and run it.
- A second fresh Opus agent reviews the packet semantically.
- The orchestrator verifies the numbers itself before reporting.

This plan changes no product code, so the implement/review loop does not apply.
If the operator then chooses to build the split, that new plan goes through the
loop.

Independent of `german-noun-articles-and-single-save.md`: this plan neither waits
for its review round nor changes anything it built.
