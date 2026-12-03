# Card rules beside the fields they govern

Status: step 1 built and measured (commit 23478326a); the operator narrowed it on
2026-12-03 — step 1b is next.

## Why

The two-request proof of concept (`spec/decision-llm-backend.md`, 2026-12-03) lost
overall, but its card request fixed two of today's open card defects: `Kindern` and
`Männer` were translated in the singular. The plausible cause is not the split but
the wording's position: its card prompt put "translations of the citation, not of the
submitted form" right next to the field it governs, while the shipped prompt states
that rule once, at the end of a long citation paragraph that comes after the label and
example rules, far below the JSON. The operator chose (2026-12-03) to test that in the
one request the app ships, where explanation and card cannot contradict each other and
nothing on screen gets slower.

Open defects this targets (`spec/decision-card-shapes.md`): `Kindern` / `Männer`
translated in the plural; `Kalter Krieg` / `Gelbe Seiten` cited without their article;
`Kalter Krieg`'s carded example "Der Kalter Krieg".

## Step 1 — move the card-critical rules up, measure

Change only the order and placement of the card rules in `src/echo_words/prompt.py`,
in both `_SELECTED_PROMPT` and `_OPEN_PROMPT`:

- The paragraph that defines `word` and `citation` (the one starting "word is the
  unit's dictionary form as it stands on its own…", today the tail of
  `_MEANING_RULES`) becomes its own block and comes **directly after the card JSON**
  (after `_UNIT_JSON` in the selected prompt, after `_TEXT_JSON` in the open one),
  before `_RELATION_RULES`. Its wording is kept, including the sentence about
  languages without an article word ("as in English, Bulgarian or Polish… book,
  stół") — dropping that sentence caused English "the house" and Bulgarian
  suffixed-article headwords in the proof of concept.
- The translations rule ("The translations translate that citation, not the
  submitted inflection, so a singular citation has singular translations") moves out
  of the end of that paragraph and is stated once, in the `translations` placeholder
  of `_UNIT_JSON` and nowhere else in the card rules, e.g.
  `"<target-language translation of the citation, never of the submitted form: a
  singular citation gets singular translations>"`. The visible article's own rule 2
  in `_ARTICLE_RULES` stays as it is.
- The noun-phrase sentence ("A noun phrase is a noun, fixed or not: an adjective with
  its noun is cited with the article, and the adjective takes the ending it has after
  that article…") stays in the moved paragraph; add, in the same sentence or the
  next, that every highlighted example uses the phrase with the ending its own
  sentence needs. One sentence, language-neutral, no German-only wording.
- Nothing else changes: no rule removed, no submission-language wording touched, no
  language-specific instruction added (operator decision, 2026-11-27).

Update prompt tests that pin order or text; add one that pins the new placement
(the citation block precedes the relation rules, and the translations rule appears
once in the card rules).

**Measurement**, decided before the run — the same fixtures the baseline holds:

- `run --tier smoke --resume` and `run-articles --resume --pace 2` into
  `experiments/.bench-card-rules-placement`, carrying over the judgements and
  corrections whose prompt is unchanged from `experiments/.bench-citation-form-v2`,
  as that run did from its predecessor. Clicks only if their prompt changed.
- Baseline: `experiments/.bench-citation-form-v2` (shipped prompt, hash-verified
  2026-12-03).
- Read availability first: the workhorse absent or answers well below the baseline
  means a void run; wait and `--resume`.
- A fresh Opus agent that did not run it reviews every item of both review packets
  semantically, against the baseline answers for the same ids.

It is worth shipping only if all hold:

- nouns carded as expected ≥ 16/18 and controls 5/5;
- `Kindern` and `Männer` translated in the singular;
- by the semantic review, no more card faults than the baseline across all fixtures,
  and none in a fixture or language the baseline got right that the review attributes
  to the change rather than to a fallback model;
- every deterministic contract and quality threshold of the tier passes.

One answer per fixture is a hint. If it fails, revert the prompt change, record the
measurement anyway, and report.

Specs: record the measurement in `decision-llm-backend.md` (current state), and update
the open-defect list in `decision-card-shapes.md` to what the review found. Then
delete this plan.

### What step 1 measured

`experiments/.bench-card-rules-placement` (smoke tier + articles, workhorse 85 of 101
answers, not void), reviewed semantically by a fresh agent; code review clean in one
round.

- Gained: `Kindern` / `Männer` translated in the singular; `Kalter Krieg` cited
  `der Kalte Krieg`; nouns 17/18, controls 5/5; serious card faults 10 against the
  baseline's 12.
- Not gained: `Gelbe Seiten` cited `die Gelbe Seiten` (wrong ending); the example
  sentence about endings had no effect ("Der Kalter Krieg").
- Two quality thresholds failed. A re-ask of the three affected answers
  (`experiments/.bench-card-rules-reask`) showed the Serbian text's broken escapes and
  `bank`'s cut stream to be noise, but `Rad fahren` came back again as one word
  (`radfahren`) with no segments: 2 of 2 under the moved paragraph, 0 of 56 before.
  The visible article for `Büchern` was once headed "der Baum", the prompt's own
  example, never seen before.

The operator chose to narrow the change rather than keep or revert it.

## Step 1b — keep only the translations rule beside its field, measure

Starting from 23478326a:

- Put the word/citation paragraph back where it was before step 1, as the tail of the
  meaning rules, after the example rules — not as a block after the card JSON.
- Drop the sentence step 1 added ("Every highlighted example uses the phrase with the
  ending its own sentence needs."): it measured no effect.
- Keep the translations rule where step 1 put it, once, in the `translations`
  placeholder, and keep it out of the paragraph.

So against the pre-step-1 prompt the only difference is that the translations
sentence moved from the end of the citation paragraph into the placeholder, worded as
step 1 worded it. Update the tests: the placement test now pins that the translations
rule appears once in the card rules, inside the placeholder; drop the order assertion.

**Measurement**, as step 1's, into `experiments/.bench-card-rules-placeholder`, seeded
the same way from `experiments/.bench-citation-form-v2`, baseline the same. Fixed before
the run: ship only if nouns ≥ 16/18 and controls 5/5; `Kindern` and `Männer` in the
singular; `Rad fahren` keeps its segments; by a fresh semantic review no more serious
card faults than the baseline and none the review attributes to the change; every
contract and threshold passes, a failure counted as noise only when a re-ask of that
fixture shows it gone. If it fails, revert to the pre-step-1 prompt, record, report.
