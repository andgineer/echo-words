# German noun articles and duplicate cards from one save

Status: step 1 built, measured and reviewed; its review loop is in progress.
Step 2 has not started. Nothing is pushed or deployed.

Step 1 as built: the German unit prompt asks each meaning whether the unit
is a noun, its article or articles, and the headword after the article; the
parser enforces the claim on the carded meaning only and keeps the lemma as
the note's identity, dropping an article the headword or the typed wording
opens with; the card's word field and the entry's correction notice print
the article form, while a follow-up question is asked about the lemma.
The German noun prompt asks for the singular dictionary form whatever was typed
and for an adjective agreed after the article. Measured on the free pool in
`experiments/.bench-noun-articles-v2` (smoke tier German re-asks plus the eighteen
`run-articles` fixtures, 35 calls, all answered): 11 of 13 noun fixtures carded as
expected, `Kindern`, `Büchern`, `Männer` and `schwarzes Brett` among them; 5 of 5
controls carded as typed; the tier green. `offenes Geheimnis` and `Kalter Krieg` kept
the adjective unagreed. The semantic review of `review-packet-articles.json` and the
German items of `review-packet-smoke.json` is pending; the open defects are recorded
in `spec/decision-card-shapes.md`.

Operator decisions on step 1's review (2026-11-27):

- A German noun's own article is removed in one place, as the answer is
  read: from the answer's headword, the typed wording and the suggestion
  alike, so every later comparison, notice and check sees the bare word. A
  typed wrong gender ("die Hund") is carded with the right article and no
  separate notice.
- The manual recording-backfill sweep (`backfill-recordings`, with its
  `--replace-synthetic` option) is removed: it was needed once and is not
  needed again.
- The two model misses are to be fixed in the prompt, not accepted: an
  adjective-plus-noun phrase must come back with its adjective agreed after
  the article (`das Schwarze Brett`), and an inflected noun (`Kindern`)
  must come back as its singular dictionary form with that form's article
  (`das Kind`). This is a second free-pool measurement of the German
  articles fixtures, approved by the operator.
- Duplicate bare cards ("Wi-Fi" → "Wi-Fi") are left as they are: none of
  the 824 notes in the production collection has one, and preventing them
  would change the note type of the whole collection.

Operator decision on the second measurement (2026-11-27): no
language-specific instructions. The German-only noun section and its
der/die/das checks give way to one rule asked of every language: each
carded meaning names the form a learners' dictionary cites, with its
article or gender marker where the language marks nouns that way (der
Kalte Krieg, das Buch, la maison, el perro) and the plain headword where
it does not; an inflected word is headed in its dictionary form; the
translations translate that dictionary form, not the typed inflection. The
app keeps only a language-neutral check that the cited form is about the
headword; a cited form that fails it, or is missing, cards the plain
headword rather than refusing the answer. Measured across every language
on one day of free-pool quota, approved by the operator.

## What the reader should see

- A saved German noun or noun phrase carries its nominative definite article
  with the dictionary headword. The German → Russian bare front and every
  answer that prints the German headword use the same form. Examples keep
  their own articles, agreement, and case.
- One submission saves at most one note, with its four cards. A delivery retry
  cannot create another note. An intentional repeat save has a new
  submission ID and still creates its own note, even for the same word
  and sense.

This plan changes future saves. The existing collection and its schedules
are outside its scope.

## What was checked

The pipeline has one storage call on the final answer path. The Anki store
renders one selected meaning and adds one note. Existing tests pin one
note from a normal browser submission and four card templates per note,
even when an answer has several meanings. The existing same-process
receipt also handles a browser resend after a late response.

There is a confirmed multiple-write path for a single submission. With
the real local server and Anki store, a fake model, and sync disabled,
posting a unit once produced one note and four cards. Restarting the
server on the same collection and replaying the identical request body
and UUID produced a second entry, two notes, and eight cards in total.
The receipt lives only in the old process. The same receipt is also
eligible for expiry and capacity eviction while the server is running.
This reproduction does not establish how the duplicates found in
production were created.

A single note can also contain duplicates directly. Using the current
unit parser and Anki renderer, a German `Wi-Fi` headword with Russian
translation `Wi-Fi`, one valid context, and no audio made four cards.
Recognition and Recall both rendered `Wi-Fi → Wi-Fi`. The two context
cards differed. This was a constructed local fixture. The earlier
read-only production snapshot had no repeated visible front within
any of the 824 EchoWords notes inspected.

## 1. Carry German noun articles on new cards

- In `prompt.py` and `card.py`, ask German unit answers for explicit
  grammatical information per meaning. Distinguish nouns or nominal
  phrases from other units. For nouns require the nominative article
  (`der`, `die`, or `das`) and support validated alternate genders where
  the same meaning genuinely takes more than one. Use plural `die` when
  the stored headword is plural. Where an adjectival noun phrase changes
  its endings after the article, carry its agreed dictionary display
  form and validate that it is the same lexical unit. Use the configured
  German language code to select this contract.
- Keep card display wording separate from the lemma used for spelling
  relations, attestation, context matching, chip navigation, and audio
  reuse. Handle an already article-bearing lookup without doubling the
  article or treating its removal from the lemma as a spelling
  correction. Preserve article-bearing fixed expressions and pronouns
  in their own right. Use selected-sense metadata for homographs such as
  `der See` and `die See`. Keep the existing audio policy for the lexical
  unit.
- Render the selected form into the existing Anki `Word` field using
  `card_fields`. The existing templates already place that word on the appropriate
  sides. Keep the Anki note type and sentence fields intact in this step. Display and storage must
  agree on which headword was carded where the PWA names it.
- Require valid grammatical data before a German unit is saved. A
  missing, malformed, or contradictory nominal result should take the
  existing bounded answer recovery path. If no usable answer is
  available, use the existing card failure outcome. Do not silently
  store a bare noun or guess an article from capitalization or a suffix.
  Check direct lookups, selected chips, reverse-selected German words,
  and correction or rebuild paths through the shared unit parser.
- Ship tests with the change. Pin parsing with recorded model answers
  and exercise rendered Anki fronts and backs. Cover all three
  articles, plural, an agreed noun phrase, an article already in the
  input, a same-spelling different-gender pair, a legitimate alternate
  gender, a verb, an article-like nonnoun, and an invalid payload.
  Assert that the highlighted and gapped sentences keep their original
  grammar. Cover any changed browser-visible notice or fallback in an
  e2e test.
- Before spending quota, select a tier and independently check the
  fixture inputs and expectations in `experiments/one_note_bench.py`.
  Include `Hund`, `Katze`, `Haus`, plural `Ferien`, `der Hund`, the lake
  and sea senses of `See` in explicit context, an inflected noun, an
  adjective-plus-noun phrase, and nonnoun and non-German controls.
  Exercise the same parse and rendering path used by the live app.
  Check availability before scoring, resume any interrupted run, and
  have a fresh agent read every item in the review packet in the same
  turn. Require correct articles on the rendered sides for the tested
  noun paths, no added articles for controls, and no spelling or
  context regressions. Record the model coverage, decision and
  limitations in the decision specs. Do not spend paid budget without
  operator approval.

## 2. Prevent the confirmed single-submission replay

- Extend the existing request-ID receipt to cover a saved note after
  process restart or in-memory receipt eviction. Keep the proof of
  save with the EchoWords note in Anki, using an internal tag carrying
  the UUID and a versioned, canonical fingerprint of the normalized
  request.
  Store the tag in the same Anki add as the note and check it under the
  existing collection writer lock before adding media or notes. Leave
  the in-memory receipt as the fast path. Keep the scope to requests
  that actually saved a note and supplied an ID.
- A matching receipt returns success for the previous save without
  rewriting its note, audio, or review schedule. A different body under
  that ID remains a conflict. Check the receipt before starting another
  model call after restart, and define an explicit already-saved reply
  the PWA can use to clear its retry queue when the original analysis
  entry has expired. Do not return an expired entry as a new live entry
  or give the replay a new Delete or Undo target. A fresh request ID must
  follow the ordinary save path, even when word, sense and example are
  identical.
- Carry the original receipt through an intentional correction or
  rebuild that replaces its note. Roll it back with the note if
  replacement fails. A deleted note need not leave a durable receipt
  behind. Older notes have no request ID and cannot be matched safely
  by word or front. This fix does not compare meanings across deliberate
  saves or deduplicate an existing deck.
- Add real-collection regression tests with fake external boundaries.
  Simulate the lost receipt after Anki commits, restart on the same
  collection, and replay the same ID and normalized body. Assert one
  note, the original four card IDs and schedules, and no new model call
  or media in the replay. Also cover same-process concurrent replay,
  receipt eviction, a different body under the same ID, replacement
  success and rollback, and two intentional same-word saves with
  different IDs. Extend the late-response browser test to cover restart
  and verify both what the reader sees and that the queue clears without
  writing another note. This step does not change model instructions or
  interpretation.

## Handoff

Use the repository's fresh-agent implementation and review loop one
step at a time. When each change lands, update the functional description
and the relevant card, answer, and spaced-repetition decision specs to
describe current behavior. The intentional-repeat product decision
remains in force. Run `uv run inv pre` to convergence, then
`uv run inv test` with the frontend suite included, for each step.
Remove this plan once both steps land. A push and a deployment each
require separate operator approval.
