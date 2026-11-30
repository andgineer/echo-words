# German noun articles and duplicate cards from one save

Status: step 1 rebuilt to the operator's "no language-specific instructions"
decision, reworded per the 2026-11-28 decision, measured and semantically reviewed;
review round 4 of the whole step is next, then a push on the operator's approval.
Step 2 follows. Nothing is pushed or deployed.

Step 1 as built: every language's unit prompt asks each meaning for its citation,
the form a learner memorises: a noun or noun phrase with its singular definite
article wherever the language puts an article word in front of nouns, whatever
printed dictionaries do, its adjective agreed after it. The visible article is
headed by the citation, the headword is that heading without the article, and the
translations translate the citation. The parser keeps a citation only where the
headword's outer word stands in it unchanged, and otherwise cards the plain
headword; nothing is refused over a citation. What the carded citation adds around
the headword is set aside from the typed wording and the suggestion in one place.
The card prints the citation; the note's identity stays the headword.

Measured on the free pool in `experiments/.bench-citation-form-v2` (smoke tier in all
five languages, its clicks, and the 23 `run-articles` fixtures including French and
Spanish; 77 calls, all answered, 66 by the workhorse and every citation fixture by
it): the tier green with no non-German card changed; 16 of 18 noun fixtures carded as
expected, French and Spanish included; 5 of 5 controls carded as typed; no German
headword carried the article (0 of 20 article-carded German answers). Open defects,
recorded in `spec/decision-card-shapes.md`: `Kalter Krieg` and `Gelbe Seiten` cited
without an article, and `Kindern` and `Männer` translated in the plural.

Operator decision (2026-11-30): release step 1 with these faults open, not accepted;
they are pursued by `two-short-requests-poc.md`, not by another rewording here.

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

Operator decision on the third measurement (2026-11-28): keep the one
rule for every language and reword it where the review traced the faults —
the stored headword never carries the article; a language that puts an
article word in front of its nouns cites every noun with it, whatever
printed dictionaries do; a noun phrase is a noun and is cited with its
article; translations translate the citation. Measured once more on the
free pool, approved by the operator.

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

## 1. Carry the dictionary citation on new cards

- In `prompt.py`, one rule in the shared unit prompt asks every language for a
  per-meaning `citation`: the form a learner memorises, with the singular
  definite article wherever the language puts an article word in front of nouns
  (even where printed dictionaries use a gender abbreviation), a noun phrase cited
  as a noun with its adjective agreed after the article, an inflected word in its
  dictionary form, and translations of the citation. Article rule 1 heads the
  visible article with the citation and says `word` is that heading without the
  article; rule 2 asks for translations of the heading, not the submitted form.
  Examples come from several languages and none is a bench fixture. No
  language-code switch.
- In `card.py`, `Meaning.citation` holds a citation that passes the one neutral
  check (`_citation_frame`: the headword's outer word unchanged in it, whole
  words added before or after, or letters joined to its first word); anything
  else, or a missing one, cards the plain headword and never refuses the answer.
  `_set_aside` removes what the carded citation adds from the typed wording and
  the suggestion before `_word_relation`; the suggestion is still offered as
  written.
- Keep card display wording (`Note.card_word`) separate from the headword used
  for spelling relations, attestation, context matching, chip navigation, audio
  reuse and follow-up questions. Keep the Anki note type and sentence fields
  intact; the sentences keep their own grammar.
- Tests pin parsing with recorded answers (`tests/data/citation_forms_recorded.json`,
  and `tests/data/citation_headword_with_article_recorded.json` for a headword the
  answer wrote with its article)
  and synthetic ones for all three German articles, plural-only, agreed phrases,
  an article typed in the input, `der See`/`die See`, a verb, article-like
  non-nouns, a missing citation, a citation naming another word, the
  typo-with-article and wrong-gender pipeline cases, French and Spanish typed
  articles, and the e2e correction notice.
- Measure on the free pool with `run-articles` (23 fixtures, French and Spanish
  asked as the editor would add them) and the smoke tier in every language; a
  fresh agent reads every item of the review packets.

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
