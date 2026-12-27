# Phrases and sentences — decision

Status: **decided 2026-08-27 — where the branch is open the answer decides it:
the submit-box prompt carries both branches and says whether the input is a
lexical unit or text containing units. A unit creates one note, while text
creates no note and offers complete lookup chips. Where the reader's own action
already settled the branch, the prompt carries that branch alone.** The
production-flow harness is `experiments/one_note_bench.py`; the verdict fixtures
originate in `experiments/unit_verdict_bench.py`.

## Why the model decides inside the answer

Words do not always arrive one at a time. A multi-word string can be a unit
whose mapping is not word-for-word, an inflected occurrence of such a unit, a
fragment of a clause, or running text. The ambiguous cases share the same
surface shape: German `von Zeit zu Zeit` and `Ich habe keine Zeit` have the
same length and punctuation but require different outcomes. Serbian
`чувам се.` can likewise be either a lexical target or a clause. No threshold
over word count and punctuation can answer the linguistic question.

The old surface *code* router therefore left the design with two prompts and
still made errors in the irreducible middle band. The merged contract asks for one
of two neutral branches in the same call that writes the article:

- `unit` returns the dictionary article, validated dictionary headword,
  target-language-distinct meanings, examples ready for four cards, and the
  component words of a set expression;
- `text` returns the text translated and explained plus conservative
  multi-word combinations. The backend maps their surface parts back to the
  submitted text and supplies every remaining source word itself.

A single submitted word is a unit by definition. Tapping any chip carries
explicit unit intent, so the same prompt must return the unit branch or the
answer is unusable and takes the ordinary fallback. An undecided multi-word
submit trusts the returned branch. There is no preliminary classification
call and no second prompt selected by punctuation or length.

## What text produces

Running text is translated and explained as a whole. It never creates an Anki
note: a clause on the front would be unreviewable, and a paraphrase would ask
the same question under a second front. Instead it offers a compact row of
lookup chips in source order.

The model names only multi-word lexical combinations worth learning. For each
usable proposal the backend identifies at least two unclaimed source-word
occurrences case-insensitively and without requiring contiguity or model order.
It prints the actual inflected source forms, not the proposed dictionary
label. The answer carries the unit twice — its dictionary form and the
forms the text spells — and only the second is ever printed. The first is not
redundant: it is what makes the second well defined. Asked for one form alone,
the model returns the lemma. Dropping the dictionary form cut recovered units
from 18 of 21 to 9 of 21 and clicks from six of six to four of six, because a
chip carrying a lemma cannot be located in the text and is never built. Both
forms therefore stay in the contract, with an explicit example of the two side
by side, even though the product reads only one of them.

Carrying the unit twice also lets each copy check the other, and the backend
repairs the copied boundary against the dictionary form the same answer
returned. Closed-class material a unit never carries — negation, subordinators
and copulas, listed per language — is dropped from the chip, and a reflexive
marker the dictionary form names is taken back in as the form the sentence
spells. The trim is withheld unless what survives it is the unit itself: a
negation dropped from a span still carrying free material would card a chip
saying the opposite of the sentence the reader is looking at, which is worse
than the untidy boundary it replaces. Re-scored over every recorded answer the
repair raises exact boundaries from 420 of 878 to 508 of 878 without costing a
single chip that was exact before, and on the tier that gates it moves 13 of 21
to 16 of 21. Resolving an overlap by fit rather than by arrival was measured on
the same answers and rejected: it recovered one boundary and lost two.

The first overlapping proposal wins, repeated words use the earliest
unclaimed occurrence, and an unmatchable proposal is ignored independently.
Every source word then becomes its own chip too, including articles, particles
and prepositions, and including the words a combination already claims: a chip
row therefore offers both the phrase and each of its words. Consequently
lookup completeness does not depend on the model deciding which ordinary words
matter, and an imprecise phrase boundary cannot cost the learner a lookup.

There is no numerical combination limit. Accepted combinations cannot overlap
and each occupies at least two source occurrences, so a text of `N` words
already has the structural bound `floor(N / 2)`. The prompt asks for every
clearly qualifying unit, explicitly accepts an empty list, and tells the model
not to pad it.

Every text chip owns the complete submitted text as its context, except a
combination that leaves the text no further word: it carries none, so a tap on
it is a bare lookup of its name. Tapping its visible source form submits that
form with explicit unit intent; the resulting unit answer supplies the
dictionary headword used by the note. A false-positive combination therefore
costs only an optional chip. Deleting a coherent proposal would make a real
lookup impossible, and the backend has no better lexical judge than the model.

## What a unit produces

A unit answer keeps the full article: translations first, useful forms shown as
live phrases, usage, origin and examples. It creates one note about its selected
sense and four cards. A bare input selects the most common retained sense; a
chip with context selects the contextual sense, unless that context holds no
word beyond the chip's own: such a chip is asked as a bare input and selects the
most common retained sense. After a successful save, chips offer the other senses
for separate notes; otherwise every sense remains available.

A set expression is analysed whole and additionally offers every word-shaped
component in expression order, preserving its submitted surface form. Those
chips carry the first example sentence of the selected sense, not the bare
expression, because their contextual cards require a sentence.
A word or sense chip carries its own example; a chip from text carries the
source text, or nothing where it is a combination spanning all of it. The
frontend submits this chip-owned context directly.

## The pre-merge verdict measurement

The deliberately strict Step 0 gate used 122 English, German and Serbian
fixtures: 65 units and 57 clauses, fragments or sentences. Every answer was
usable under the neutral schema, but the zero-error gate did not pass:

| result | first merged wording |
|---|---:|
| text-like input called a unit | 1 / 57 |
| unit called text | 4 / 65 |
| false-text unit recovered as first chip | 0 / 4 |
| article contradicting JSON verdict | 3 / 122 |
| context sense selected without a context | 0 / 122 |

The false unit was `völlig durcheinander gebracht`. The four false text
verdicts were `возим бицикл`, `донео одлуку`, `steht zur Verfügung` and
`ide pešice`. Replacing a literal preferred value did not remove either class
of mistake. A second wording removed the expensive false positive on the
13-item regression slice but split three real inflected units and contradicted
its verdict once. It therefore also failed the pre-registered zero-error gate.

The product accepts the measured trade-off. A false unit is visible, undoable
and rare. A false text verdict cannot lose source words under the final
backend-filled chip design, although recovering the intended combination may
take more than one tap. Restoring the surface router would not resolve the
linguistic ambiguity and would reintroduce two divergent prompts.

The benchmark does not pretend that this linguistic boundary has one exact
answer. Its report always prints the raw fixture-by-verdict confusion matrix,
then adds a tolerant interpretation without changing the recorded answers:

- `correct` means the returned branch matches the fixture expectation;
- `acceptable` is a useful whole-unit boundary even though a smaller boundary
  is also plausible. In particular, `was rather reluctant about it` is useful
  enough as one learnable chunk: `it` is dispensable and `rather` is debatable,
  but neither makes the result an error;
- `ambiguous/defensible` covers reusable short utterances on either reasonable
  side of the boundary. `I have no idea`, `Ich habe keine Zeit`, `Ich weiß
  nicht`, `Das stimmt` and `Не знам` are examples, not false-unit failures. The
  class is registered by the shape of the utterance, never by what an answer
  happened to extract from it: `Ich habe keine Zeit` yields `Zeit haben`, a
  multi-word collocation on its own accepted list and a better unit than the
  bare `wissen` and `stimmen` its registered siblings yield, so scoring it a
  hard error while excusing them would grade the registration rather than the
  answer. Registering it leaves the hard-error count above its gate, which is
  what keeps this a correction and not a way through;
- `hard error` is reserved for a clear loss of the requested operation, such as
  treating a registered set expression as surrounding text or carding a whole
  contextual sentence whose changing subject, time or arguments are not part
  of its lexical unit.

`Пада киша` is an expected unit, not an ambiguous short-clause control. It is
the conventional Serbian predicate whose Russian, English and German
counterparts select different verbs: «дождь идёт», `it rains`, `es regnet`.
Exact dictionary labels and exact surface grouping remain separate diagnostics;
a reasonable headword form or useful unit boundary does not become a verdict
error merely because it differs from one registered string.

## Merged-prompt measurements and current state

The bench package behind `experiments/one_note_bench.py` imports the production
prompt builder, answer parser and segment filler. It groups append-only answers by
prompt hash, preserves earlier arms for comparison, resumes provider or parse misses from the
current production arm, and fails if either retired branch-prompt fixture
reappears. A valid wrong-branch answer is retained as quality evidence rather
than retried away. Its merged-prompt run combines the complete 122-item verdict
matrix with 26 text flows, nine bare unit flows and six possible chip flows.

All 157 initial fixture IDs must have a canonical attempt at the current prompt
hash, but small provider or parse misses are allowed: at least 142 must yield a
usable result. Availability and parseability are reported separately from
semantic scores. Hard errors may be at most 10% of usable verdicts; acceptable
and ambiguous/defensible boundaries do not count. The downstream quality
thresholds are at least 23 of 26 known texts on the text branch, eight of nine
cardable bare units, 18 of 21 distinct registered lexical units, five of six
successful clicks and two of three successful expression-component cases.
Every counted click still has exact identity and kind, carried context,
highlights, no components and four-card readiness; every counted expression has
the exact ordered component tuple and backend-owned context.

Zero tolerance is reserved for deterministic contracts: canonical current
fixture/hash identity, no accepted mixed branch, bounded and sanitized accepted
payloads, no context selector without context, four-card readiness for every
accepted unit note, exact source-token preservation by backend fill for every
accepted actual text payload, and carried-context preservation for accepted
click payloads. A wrong verdict is a verdict/branch-quality error; it does not
cascade into missing-token or missing-card structural failures.

One production-filled chip can recover at most one registered unit. A merged
chip containing neighbouring registered material is reported as partial/merged
recovery and cannot count once for each boundary it contains. Lookup labels,
optional combinations, strict article format, article/verdict disagreements and
tolerant verdict interpretation remain diagnostic.

A unit counts toward the gate only when its chip cards the registered entry:
an exact boundary, or a surface registered as an accepted alternative, where a
current experiencer may be left out of a reusable impersonal or reflexive unit.
A chip sharing at least two words with the unit and drifting by at most one
word in each direction is still reported, because it shows the model located
the unit; it does not count, because locating a unit is not carding it.

Tapping nine drifted chips reached the intended dictionary entry three times.
Four returned the drifted surface itself as the headword and declared it a
spelling correction, so the note carries the surface and the correction control
offers to undo a spelling the reader never mistyped; two answers were rejected
outright and fell to the paid fallback. Chips whose boundary is exact succeed
six times in six. That is why the gate counts what cards, and why the drift
stays visible beside it rather than absorbed into it.

A chip which shares nothing with the registered unit, or which runs on past it,
is still a miss.

The append-only file currently contains six complete 157-fixture prompt arms.
The raw verdict matrix and tolerant interpretation are:

| arm | provider answers | usable verdicts | raw `unit→unit / unit→text / text→unit / text→text` | `correct / acceptable / ambiguous / hard / unusable` |
|---|---:|---:|---:|---:|
| first merged arm | 148 / 157 | 109 / 122 | 59 / 3 / 9 / 38 | 97 / 1 / 4 / 7 / 13 |
| stricter exploratory arm | 33 / 157 | 17 / 122 | 6 / 1 / 3 / 7 | 13 / 0 / 0 / 4 / 105 |
| complete semantic arm | 157 / 157 | 114 / 122 | 62 / 0 / 34 / 18 | 80 / 1 / 3 / 30 / 8 |
| conservative-context arm | 155 / 157 | 112 / 122 | 62 / 0 / 18 / 32 | 94 / 0 / 4 / 14 / 10 |
| embedded-unit arm (v5) | 156 / 157 | 115 / 122 | 60 / 0 / 8 / 47 | 107 / 0 / 4 / 4 / 7 |
| production prompt (v6) | 157 / 157 | 122 / 122 | 62 / 4 / 5 / 51 | 113 / 0 / 2 / 7 / 0 |

The stricter arm is not a quality comparison: 124 calls found no available
model. The complete semantic arm carded every usable registered unit directly,
and correctly treated `was rather reluctant about it` as the acceptable whole
unit and `Пада киша` as an expected unit. It made 12 hard errors by carding
whole contextual sentences. Corrected scoring exposes another 18 obvious
over-broad unit verdicts among contextual fragments and ordinary short clauses
rather than treating their whole fixture classes as ambiguous. The 30 hard
errors are three English, 19 German and eight Serbian. That is why its numbers
are retained as evidence rather than presented as the current prompt's final
result.

Its downstream figures expose the same problem without hiding it in the
denominator: only 12 of 26 known-text fixtures reached the text branch, covering
78 of 178 source words and 22 of 53 function words and recovering four of 21
registered lexical units. Seven of nine bare-unit payloads were cardable and
five of seven morphology controls included forms. No contextual click arm was
run from that failed branch assignment.

The conservative-context arm passed availability with 145 usable initial
results, but failed the semantic thresholds. Fourteen of 112 usable verdicts
were hard errors: none in English, nine in German and five in Serbian. Only 16
of 26 known texts reached the text branch, so production-filled chips recovered
8 of 21 registered units; the accepted text payloads still preserved all 102
source tokens and all 29 function-word controls. All nine bare units were
cardable and all three expressions returned exact components, but no clicks
were run because the source text branches failed.

The embedded-unit arm (v5) passed every deterministic contract, availability
with 147 of 157 usable initial results, and verdict quality with four hard errors
among 115 usable verdicts. Eight of nine bare units were cardable and all three
expressions returned exact components. It nevertheless failed the downstream
semantic gates: only 20 of 26 known texts reached the text branch and their
production-filled chips recovered 13 of 21 distinct registered units, so the
dependent click arm did not run and reported zero of six successes. Two of the
six text misses were retriable parse misses. The other four were whole-unit
verdicts for finite situational clauses: three German and one Serbian.

Those four errors share one boundary rather than a surface shape. A fixed
expression occupied most of each clause, and the model absorbed a freely chosen
subject, object, complement, experiencer or subordinate proposition into the
unit. The production prompt therefore defaults an uncertain whole-clause unit
to text and returns its embedded expression separately. Only a conventional
fixed formula whose whole wording is reusable as-is is excepted; genuinely
borderline short formulas retain either reasonable branch.

Its complete arm returned 157 of 157 usable initial results. Among 122 verdicts,
113 were correct, two were ambiguous/defensible and seven were hard errors. The
two gray-zone unit verdicts, `Das stimmt` and `Не знам`, are reusable short
formulas for which either branch is defensible; the seven clear operation-loss
cases remain hard errors. Twenty-five of 26 known texts reached text, every one
of nine bare units was cardable, production fill recovered 18 of 21 distinct
registered lexical units, and all three expression cases returned exact ordered
components and backend-owned contexts. Five of six clicks met every registered
success condition. The remaining click produced an unusable payload with an
empty meaning label, not an accepted payload that broke a deterministic
contract.

The then-registered automated contracts passed. Exact dictionary labels were 14
of 21 and exact source boundaries were 15 of 21; these remain diagnostics rather
than being reclassified as semantic or structural failures. The Serbian slice
returned 57 of 57 usable results, with 40 exact and three hard verdict errors
among 44 verdict fixtures.

The conservative-context arm's apparent sanitization failure was a harness
error, not an accepted production-contract defect. The scorer sanitized the
article and then required a second sanitizer pass to leave it unchanged, even
though escaping an ampersand is intentionally not idempotent. Scoring the
actual post-sanitizer article and parsed sentence fields structurally makes all
of that arm's deterministic contracts pass. Strict raw article format remains
the separate diagnostic it was registered as.

The preceding isolated downstream run remains useful background, not a claim
about the merged prompt. Its deterministic fill covered all 178 of 178 source
words and all 53 of 53 function-word controls, recovered 21 of 21 registered
lexical units, and retained every meaning with four non-empty fronts across
nine bare and six click results. Nineteen of 21 combinations contained every
registered source part; omitted pronouns remained as standalone chips. Three of
six negative controls stayed empty, with `hat … angerufen`, `richtig schön`
and `went outside` as the optional extras.

Those figures name the scoring policy printed with that run. Raw JSONL is
append-only and is not rewritten when the scorer changes. Current rescoring uses
one-to-one recovery, so a single merged chip cannot preserve an older 21/21
label by standing in for two distinct clickable units; the merged chip remains
visible as useful boundary drift and the aggregate registered-unit floor absorbs
one such case.

## Prompt-bound qualitative review and benchmark promotion

**The v6 arm is BLOCKED.** Its aggregate automated screen passed the contracts
registered at generation time, but a fresh semantic review of the accepted
current-hash unit payloads found that **24 of 82 results highlighted contextual
words beyond the lexical unit**. Twenty-two left no source-language word outside
the bold spans at all, usually producing a sentence made almost entirely of
blanks on ContextProduction:

- `bare-en-reluctant`, `bare-de-bank`, `bare-sr-grad`, `bare-sr-umoran`;
- `verdict:units:en:6`, `verdict:units:de:1`, `verdict:units:de:2`,
  `verdict:units:de:10`, `verdict:units:de:11`;
- `verdict:units:sr:1`, `verdict:units:sr:4`, `verdict:units:sr:8`,
  `verdict:units:sr:10`, `verdict:units:sr:11`;
- `verdict:inflected:en:3`, `verdict:inflected:de:1`,
  `verdict:inflected:de:2`, `verdict:inflected:sr:3`;
- `verdict:controls:de:1`, `verdict:controls:sr:0`,
  `verdict:fragments:de:7`, `click-de-function`.

The other two were `text-de-3`, which absorbed the subject and current object
into `etwas unter die Lupe nehmen`, and `verdict:fragments:de:6`, which absorbed
the subject and auxiliary into `sich bewerben`. Those two are linguistic
boundary errors and remain review evidence; backend grammar guesses would be
brittle. The 22 whole-sentence cases are structurally provable and are rejected
by the parser. A supplied click is safer still: when its exact submitted surface
tokens occur in the carried context, the backend constructs the highlighted and
gapped forms from that surface and cannot expand it. The prompt independently
states that subjects, objects, auxiliaries, modifiers and current arguments stay
outside the unit.

This review does not change the declared gray zone. `Пада киша` remains an
expected unit; `was rather reluctant about it` remains an acceptable whole-unit
boundary; `I have no idea`, `Ich weiß nicht`, `Das stimmt` and `Не знам` remain
defensible reusable formulas on either branch. The stricter sentence-form rule
asks each formula to occur inside a short context; it does not reclassify the
formula itself.

### v7 smoke review and current measurement state

**The v7 smoke arm is BLOCKED only by its systematic typo failure: zero of
three registered corrections succeeded.** `recieve` returned both `word` and
`suggestion` as `receive`; `Strase` returned both as `Straße`. `мозда` retained
`word` as submitted but left `suggestion` empty while its visible article
silently opened on and analysed `можда`. The prompt told the model both to
retain submitted spelling and to make `word` a clean dictionary headword. The
correction behavior is therefore a prompt conflict, not three unrelated
content slips. It is settled the other way now: the dictionary lemma heads the
article and goes in `word`, the misspelling is reported through `suggestion`
alone, and the card carries the corrected spelling.

Fresh review found none of v6's whole-context highlighting pathology in any
accepted v7 unit. All 21 registered-combination smoke texts reached the text
branch and backend fill preserved every source token. Eight of nine bare units
were cardable and five of six dependent clicks met their complete structural
contract. `bare-en-give-up` was safely rejected: the provider put adjacent
`<b>give</b> <b>up</b>` spans over one contiguous target but supplied one blank,
so its raw forms did not match. This is a bounded provider/format miss, not an
accepted unsafe card. The prompt now asks for one bold span around a contiguous
multi-word unit, and the parser may normalize only whitespace-adjacent bold
spans whose one-blank transformation is otherwise exact; the outside-context
guard is unchanged.

The automated v7 recovery scorer over-counted `text-de-1` and `text-de-9`.
Their chips omitted fixed material: `freue … auf` omitted the reflexive `mich`,
and `uns … beschränken` omitted governed `auf`. A dictionary label cannot repair
missing clickable source pieces. Recovery now uses exact filled pieces,
expanded boundaries which contain every required piece, or a named accepted
surface alternative. The only such smoke alternative is the variable
experiencer boundary `se čini` for `mi se čini`; it is explicit rather than
inferred by token omission. Strict semantic recovery is consequently 18 of 21
and still passes its aggregate threshold.

Other reviewed v7 errors were bounded model-quality misses: optional expanded
or reduced combination boundaries, one safely rejected bare payload, the one
failed click derived from it, and article-level translation, morphology,
formatting or explanatory slips. They remain visible evidence under the
existing tolerant thresholds and are not blockers. In particular, numbered or
bulleted article prose is already reported by the strict-format diagnostic and
does not justify another parser rejection rule.

The typo and contiguous-span wording changes created the v8 production prompt
hash; the v7 result did not accept it.

### v8 smoke review and current measurement state

**Fresh semantic review BLOCKED v8.** All 30 canonical answers parsed, 20 of 21
known texts chose text, all nine bare answers passed the structural screen, all
six clicks and all three expressions passed, and the v6 whole-context failure
was absent. The accepted typo gate nevertheless failed: `typo-sr-mozda`
silently changed submitted `мозда` to visible and payload `можда` with an empty
suggestion. Its two-of-three exact typo total cannot override that failure.

Strict registered recovery was genuinely 16 of 21. The exact misses were
`text-de-1` (fixed reflexive `mich` omitted), `text-de-4` (support verb `habe`
omitted), `text-de-6` (the whole sentence returned as a unit instead of `in
Frage kommen`), `text-sr-3` (`се` omitted while negation was absorbed), and
`text-sr-4` (the experiencer construction omitted while destination `на посао`
was absorbed). General prompt self-audit now requires every present fixed
reflexive, particle, preposition and support verb, excludes current negation,
destination and arguments, and reconciles the label with the surface. It does
not encode these five fixture strings or revoke the approved variable-
experiencer gray zones.

The separate `bare-de-rad` answer contained `Rad zu fahren` but highlighted
only `Rad zu`, leaving exact submitted token `fahren` unmarked. Semantic review
therefore treated it as uncardable and the tolerated bare total as eight of
nine. The parser now catches only this general literal-token case and still
does not assume morphology when the submitted and example tokens differ.

The schema asks the model to declare whether the unit word is the same
submission, a morphology lemma or a typo. The parser reconciles that claim with
the two spellings rather than refusing a payload which contradicts itself, so
an admitted correction always ends up visible instead of discarded. The field
still cannot prove that the model chose the right linguistic class: a spelling
error can be mislabeled as morphology and believed. Registered typo fixtures and
fresh review remain mandatory; an absolute distinction would require an
independent judge. The harness marks an incomplete current-hash packet
`unmeasured`; even a complete automated packet is only
`pending_semantic_review`. Promotion restarts at smoke without substituting any
earlier answer from the append-only store.

### Two-judgement arm: full-tier review and decision

**Accepted.** The full tier ran 195 calls on a healthy free pool: every deterministic
contract passed and every quality threshold passed, with hard verdict errors at 7 of
120 usable against a 10% ceiling. The mandatory semantic review of the concrete packet
found three things to settle before acceptance, and all three are settled.

Sentence form is screened on the marked example, which is the only copy the contract
asks for: a sentence carrying markup other than its own highlight is a defect. Four
stand in the measured packet — `put up with` bolded two whole sentences, and two
separated German units were marked incompletely, `eine Rolle spielen` without `eine`
and `unter die Lupe nehmen` without `nehmen`.

The coinage operating point is accepted as measured, not as hoped: none to three of
six survive both judgements, and what survives is the well-formed compound carded with
an invented sense and origin. The band is a property of particular strings rather than
of a run. Counted over eleven samples of the standalone judgement, `Löffelangst`,
`змркалица` and `blorptium` are refused eleven times out of eleven and `Fahrradsuppe`
nine, while `tablewards` is refused three times and `bookshelfy` once. Asking the same
question twice would therefore buy almost nothing on the two that get through, and a
third check of the same kind is not the lever; only an attestation source would be, and
no free one covers English, German and Serbian alike.

The false-refusal half is accepted with it. Rare real wording drew no refusal in
forty-four samples, and ordinary mid-frequency wording scored five of six on two
successive tiers with the same word — `сврака` — refused both times. Eleven of twelve
ordinary lookups keeping their entry, with the single failure being one repeatable
item rather than a different word each time, is the measured cost of the judgement
that withholds the coinages. The review's quality observations — a Serbian card
headed by a Russian verb, an imperative kept as a headword, three registered Serbian
combinations missed — are recorded as this arm's known cost; they sit inside the
declared tolerances and are properties of the free pool rather than of the contract.

### What the answers are known to get wrong

A second full tier, semantically reviewed item by item, blocks on nothing and records
the limitations below. The attestation slice is the strongest part of the run — all
six coinages refused, all four rare real words kept with accurate registers — and the
Serbian slice the weakest.

**A misrouted fragment cards a note whose two directions teach different things.** The
recognition side carries the lemma the answer chose and the production side the gap
from the submitted fragment, so `sehr schüchtern gewesen` cards the front `sein` with
the back "быть" against the gap `Er ist früher ___.`. This is the only class here that
is silently and confidently wrong rather than merely imperfect, and it is the first
thing to fix. An example pinned to a submitted fragment also keeps that fragment's
inflection, so it can be ungrammatical in its own sentence.

**A free combination submitted as a fragment is carded as a set expression**, with a
compositional etymology invented to justify it. When a sentence is answered on the
unit branch, its examples can be written in the target language with the source unit
embedded, while the card payload of the same answer stays correct.

**Grammar and etymology stated in the prose are wrong often enough to matter, and no
gate sees them.** Serbian is the worst-affected: seven of twelve Serbian articles here
state at least one false fact about Serbian grammar, against six of nineteen German
and two of eight English. A correctly headed, correctly carded article can still teach
a false rule or an invented etymon. The forms table also names cases and tenses
instead of carrying grammar in phrases, which the functional description forbids.

**Three screen rules are known to measure the wrong thing.** A payload the production
parser repaired but the strict reader rejected skips the highlight checks entirely,
because those checks are gated on the strict payload naming a unit. "Submitted token
occurs outside target" fires on every legitimate discontinuous unit. `origin`, `usage`
and `morphology` are presence regexes, so a false etymology scores as an etymology and
a case-labelled table scores as morphology — the most common real defect in the run is
invisible to every gate. The review packet should also carry the screen's own counts
and thresholds, which it does not.

### Typed formulas and the punctuation copied with them

Punctuation that comes with a submission decides nothing about its branch. The open
prompt tells the model to judge the words alone: a closing `!`, `?` or full stop,
quotation marks or a trailing comma never make a submission text. The branch rules
name no kind of chunk as a unit beyond the general definition — an idiom,
collocation, phrasal or separable verb or conventional formula whose whole wording is
the lookup target — which already covers every ready-made chunk, formulas included;
the one formula the prompt names is the heading rule's example of a mark that belongs
to its unit, the `!` of `Happy New Year!`. The model still sees exactly what was
typed, since a real question keeps its `?`, and nothing in code reads the punctuation
to decide the branch. Where the heading is asked for, on both unit paths, the answer
is told to keep a mark only where it is part of the unit itself and not one that
merely came with the copied words; the card carries the headword as the answer wrote
it and judges it by its words (`functional-description.md`, item 1).

It is measured on 46 typed submissions held outside every tier, one free-pool answer
per fixture on 2026-11-02 — a hint per item rather than a rate: sixteen formulas with
the punctuation they were copied with (seven German, five English, four Serbian; among
them a closing `?`, full stops and two in quotation marks); three fixed expressions
with a copied comma or full stop; six other ready-made chunks with copied punctuation
(`im Angebot sein.`, `auf jeden Fall!`, `in Frage kommen,`, `out of the blue!`,
`to make ends meet.`, `na kraju krajeva,`); five formulas whose closing mark is their
own (`Happy birthday!`, `Merry Christmas!`, `Na und?`, `Wie bitte?`, `Sve najbolje!`);
four formulas without punctuation; six clauses reporting a situation that end in `!`
or `?`; and five free combinations and a two-word list that must stay text
(`heute sehr früh aufgestanden`, `den alten Zaun grün gestrichen`,
`gave up far too easily`, `walked slowly to the old station`, `vratio se kasno sinoć`,
`Äpfel, Birnen`). Three prompts were asked: one with no word about punctuation; one
whose punctuation sentence was followed by a second naming greetings, farewells,
thanks, congratulations and set replies as units however many words they have, asked
only the first 29 fixtures; and the current one. A fixture counts when its answer
takes the expected branch and, for a unit, builds a card:

| class | expected | no punctuation rule | with the formula sentence | current |
|---|---|---:|---:|---:|
| formula with its punctuation | unit | 13 of 16 (3 text) | 15 of 16 (1 unusable) | 16 of 16 |
| expression with a copied comma or full stop | unit | 3 of 3 | 3 of 3 | 3 of 3 |
| other chunk with copied punctuation | unit | 6 of 6 | — | 5 of 6 (1 unusable) |
| formula whose closing mark is its own | unit | 1 of 5 (4 text) | — | 4 of 5 (1 unusable) |
| formula without punctuation | unit | 4 of 4 | 3 of 4 (1 unusable) | 4 of 4 |
| clause reporting a situation, ending in `!` or `?` | text | 6 of 6 | 6 of 6 | 6 of 6 |
| free combination or two-word list | text | 6 of 6 | — | 5 of 6 (1 unit) |

With no rule `Alles klar?`, `Good night!` and `See you soon!` were read as text while
`Good night` and `See you soon` typed bare were units, and so were four of the five
formulas whose mark is their own, so the copied mark alone decided them. With the
current prompt no formula and no chunk is read as text. Its two unusable answers chose
the unit branch and broke their card for reasons that have nothing to do with
punctuation: `in Frage kommen,` bolded every example sentence whole, and `Na und?`
wrote its examples in Russian around the German formula. An unusable payload sends
the request back to the pool for another answer; a text verdict ends it with no card.
`gave up far too easily`, a free combination holding a phrasal verb, came back as a
unit carding `give up`.

The headwords follow the instruction on most items. Four of the five formulas whose
mark is their own kept it in the headword, and `Sve najbolje!` dropped it. Of twelve
submissions whose mark only came with the words — a closing full stop or comma, or any
mark after an expression or chunk — eleven headwords dropped it and `Gern geschehen.`
kept its full stop. One of the eleven corrupted its words as well:
`s vremena na vreme,` dropped its comma as the rule asks but is headed by the
ungrammatical `s vreme na vreme` and carded in "On s vreme na vreme dolazi u
vizitu.", where both earlier prompts headed it `s vremena na vreme`. The table still
counts it, since it took the unit branch and built a card, so one of the three cards
for an expression with a copied comma or full stop carries a corrupted headword. On
the formulas closing in `!` the answers kept the mark for every German and English
one but `No way!` and dropped it for every Serbian one. The prompt with no
punctuation rule, which also has no word about the heading's punctuation, dropped the
mark from every such headword except `Happy birthday!` and `Thank you very much.`.
A headword is judged by its words, so a mark at its edges costs no card. All 5,816
answers with a card part that every bench run recorded were re-scored, without a
single new call, both this way and with the marks read as part of the headword. On
the earlier prompts' runs four answers card only because the check reads the words:
`"Happy birthday!"` on both, `Thank you very much.` with no punctuation rule and
`Gute Nacht!` with the formula sentence. On the current prompt's typed run 13 of the
46 answers card only because of it — ten formulas typed with their punctuation
(`Bis gleich!`, `Gute Nacht!`, `Bis bald!`, `Herzlichen Glückwunsch!`,
`Gern geschehen.`, `„Vielen Dank!“`, `Alles klar?`, `Good night!`, `See you soon!`,
`"Happy birthday!"`) and three formulas whose mark is their own (`Happy birthday!`,
`Merry Christmas!`, `Wie bitte?`) — so the current column of the table above depends
on it. No recorded answer loses its card to it.

The sentence naming formulas is not kept because it is a closed list of kinds of
chunk, which the operator rejected: every ready-made chunk must card, and no list of
kinds can name them all.

Both prompts that carry the punctuation sentence have been run over the full tier on
the free pool — the one with the formula sentence on 2026-11-02, the current one
across 2026-11-02 and 2026-11-03 — against the last full tier of the prompt with no
punctuation rule, taken on 2026-10-12. Each passed every deterministic contract and
every quality threshold. The current run paused on the pool's quota and, when
resumed, asked eight incomplete fixtures again: five the provider had answered with
an error and three whose answers did not parse. Neither earlier run asked anything
twice, so the current column counts the first answers too:

| | no punctuation rule | with the formula sentence | current |
|---|---:|---:|---:|
| usable initial results | 156 of 159 | 155 of 159 | 154 of 159 |
| usable verdicts | 120 of 123 | 121 of 123 | 118 of 123 |
| raw `unit→unit / unit→text / text→unit / text→text` | 60 / 3 / 1 / 56 | 62 / 3 / 5 / 51 | 60 / 3 / 7 / 48 |
| `correct / acceptable / ambiguous / hard / unusable` | 116 / 0 / 0 / 4 / 3 | 113 / 0 / 2 / 6 / 2 | 108 / 1 / 3 / 6 / 5 |
| known texts reaching text | 27 of 27 | 25 of 27 | 27 of 27 |
| registered units cardable | 20 of 22 | 19 of 22 | 16 of 22 |
| clicks / expressions | 5 of 6 / 2 of 3 | 6 of 6 / 3 of 3 | 6 of 6 / 2 of 3 |

With the eight asked again the current run has 159 of 159 usable initial results and
123 of 123 usable verdicts, raw `63 / 3 / 7 / 50` and `113 / 1 / 3 / 6 / 0`: each of
the five verdicts asked again took its expected branch.

Every verdict fixture that changed branch against the run with no punctuation rule
moved from text to unit, under both prompts that carry the punctuation sentence, and
none of them carries any punctuation. With the formula sentence there were five:
`I have no idea` and `Не знам`, defensible on either branch;
`turned out quite differently` and `völlig durcheinander gebracht`, which are hard
errors; and `Das stimmt`, whose unit answer broke its card. The word list
`Ampel links` was carded too. With the current prompt there are six:
`was rather reluctant about it`, carded as `reluctant`, which is acceptable, and
answered by a different pool model than the one that kept it text before;
`I have no idea`, `Не знам` and `Das stimmt`, defensible on either branch; and
`äußerst gelungener Abend` and `völlig durcheinander gebracht`, carded whole, which
are hard errors. That makes six hard errors against four with no punctuation rule,
inside the ceiling of a tenth of the usable verdicts.
`turned out quite differently` stayed text, and `Ampel links` was not carded this
time. So the lean towards unit is measured with the punctuation sentence in both
runs, not with the formula sentence. Two full runs of one prompt differ by three to
ten verdicts on this matrix, so one run of each cannot separate a lean from a draw.
The operator accepted that lean with the punctuation sentence on 2026-11-03: a short
reply that may be carded or chipped, or now and then a descriptive fragment carded
whole and undone by the reader, is the price of every formula and chunk carding
whatever punctuation was copied with it.

Registered units cardable fell from 20 with no punctuation rule to 16 with the
current prompt because of where chips are cut inside text answers, not because any
text changed branch. All 27 known texts reached text, and 21 of the 22 registered
units were found as a chip, but five of those chips drew a boundary that cards
something else: `freue mich` for `freue mich auf`, `habe die Nase voll von`,
`müssen uns beschränken`, `Sve mi se čini` and `nešto u redu`. `ми се иде` was
missed, as it was with no punctuation rule.

### A formula's own comma between its words

A formula's wording can carry a comma between its words — `No, thanks`,
`Danke, gleichfalls`, `Auf die Plätze, fertig, los!` — and the heading rule already
keeps punctuation that is part of the unit, so such a headword cards. What refusing a
mark inside a headword protects against is a headword that is not one wording: two
alternatives (`bank; banks`, `give up / give in`), dictionary notation (`Hund, der`,
`der Hund, -e`, `laufen, lief, gelaufen`) or a mark glued between letters
(`Gute.Nacht`). A semicolon, a slash, a comma opening an ending and a glued mark stay
refused whatever the answer says. A comma between two words is taken as part of the
wording only where one stretch the answer itself marked in one of the card's examples
holds the whole wording, comma included: a formula is said in its own sentences, and
notation is never what a sentence marks — an answer headed `Hund, der` marks `Hund`,
even in a sentence whose relative clause writes the letters `Hund, der`. Words standing
between two separate marks are not marked. Nor are marks the backend puts in a sentence
itself — where the answer's own marks miss the submission, and in the reader's own
sentence — any evidence: they mark what was submitted word by word, so a pasted
`Hund, der` would have its own letters marked in that relative clause, and a reader's
sentence would vouch for whatever comma it happens to hold. So no list of formulas and
no kind of chunk decides it, only the comma's place and the answer's own marks. A
wording asked about as a unit with such a comma is asked with it, a chip tapped in a
sentence cards the formula only where one of the answer's own examples marks it, and a
comma alone is never a different spelling, so it is never offered as a correction.

The comma is admitted on the two paths it was measured on — a unit's headword, and a
wording asked about as a unit — and nowhere else. The names the answer proposes for a
text's chips and an expression's parts, the words a reverse lookup finds and a
correction the answer suggests refuse it like any other inner mark. No recorded answer
has carried such a comma in any of them, so nothing measures what admitting it there
would bring, while what it would let through is plain: a correction `Hund, der` offered
for `Hnud`, or a reverse lookup's `laufen, lief, gelaufen` becoming the word looked up.
A text's chip that the answer names `danke, gleichfalls` is therefore named by the words
it spans, `Danke gleichfalls`, and a tap on it asks that wording.

Nothing beyond the comma is admitted because nothing beyond it was found. Every
recorded answer — 6,541 of them, 5,902 articles and 639 reverse lookups across every
bench run and the recorded test answers, in English, German, Serbian, Bulgarian and
Ukrainian — was re-scored without a call both with every inner mark refused and with
the comma admitted, and not one result changes. No recorded headword or suggestion in
the current answer shape ever carried a comma or a semicolon between its words — the
one suggestion on record that does, `упркос киши, дошао`, is a paid answer in an older
shape — so no model has written the notation a comma between words would let through;
the one inner mark any headword carried was an ellipsis, `sein ... gewesen`, still
refused. Names of combinations and components carried `+`, `_`, `/`, brackets and
ellipses — grammar notation, never a wording — and no comma between words, and no word
a reverse lookup found carried one either. An abbreviation with inner full stops
(`z. B.`) cards nothing and was not measured.

It is measured on the unchanged prompts, one free-pool answer per fixture on
2026-11-03 — a hint per item rather than a rate. Typed into the submit box: eight
formulas whose own wording has a comma between its words (`Danke, gleichfalls!`,
`Nein, danke.`, `Auf die Plätze, fertig, los!`, `No, thanks.`, `Oh, well`,
`Well, well, well`, `Ne, hvala.`, `Хвала, такође!`); six clauses and free combinations
a comma runs through, which must stay text (`Nein, ich habe heute keine Zeit.`,
`Oh, I missed the bus again.`, `Ne, nisam gledao taj film.`,
`ein großes, helles Zimmer`, `a long, cold winter`, `велики, светли стан`); and the
word list `Äpfel, Birnen`. Tapped as a bare lookup: three chips named with a formula's
comma (`danke, gleichfalls`, `no, thanks`, `ne, hvala`), each with the judgement a tap
asks beside its article, whether the wording is used at all, since a refusal there
ends the tap with no card. Every article came from the pool's workhorse model, and one
tap first timed out on another model and was asked again; the three judgements came
from the pool model that answers about a third of the judgements the bench runs record.
These taps measure the wording asked about as a unit, as the endpoint takes it; since a
text's chips are named without the comma, no chip a text answer offers asks it in this
form, and a chip that asks about a carded formula again carries a sentence.

| class | expected | answered |
|---|---|---:|
| formula with a comma between its words | unit, carded | 8 of 8 |
| clause or free combination with such a comma | text | 5 of 6 (1 unit) |
| word list | text | 1 of 1 |
| chip named with a formula's comma | unit, carded, judged used | 3 of 3 |

Six of the eight formulas kept the comma in their headword (`nein, danke`,
`Auf die Plätze, fertig, los!`, `no, thanks`, `oh, well`, `Well, well, well`,
`ne, hvala`), and every chip kept it. `Danke, gleichfalls!` and `Хвала, такође!` were
headed by their last word, `gleichfalls` and `такође`, and carded under it with the
rest of the formula around the blank (`Guten Appetit! — Danke, ___!`). Ten of the
eighteen answers card only because the comma is admitted; with every inner mark
refused each would be sent back to the pool for another answer. Nine of them are the
six formulas and three chips that kept the comma. The tenth is `a long, cold winter`,
which came back a unit headed `long, cold winter` and marked in "We survived <b>a
long, cold winter</b> in the mountains.", so it is carded whole: nothing in the
wording tells a free combination's comma from a formula's, and the card it builds is
the answer's branch error, which a refusal of the comma would send back to the pool
instead. The other five guards were read as text.

### Two experiments that were not run, and why

Worked examples in the prompt — one positive and one negative instead of restating
the boundary rule — are abandoned. They cannot be accepted on one run, and the misses
they would address are proposals the model never made at all, which no example of a
boundary reaches. Tapping the chips a repair produces, against unrepaired controls,
stays available but unspent: the repair was measured to remove most failing taps at
source, so the measurement is worth its calls only where a tier shows the boundary
still costing cards.

## What the shorter prompt cost and bought

Moving the derivable obligations into the parser let the prompt drop by about a
quarter. The smoke arm for that shorter prompt clears every deterministic
contract and every aggregate threshold, with exact typo correction and the
click cases both complete. Cutting the surface-boundary rule out entirely was
too far: without it the answers pulled negation, complementizers and current
objects into a surface and lemmatised reflexive particles the sentence spelled
differently, and two reflexive-verb sentences returned no combination at all.
The rule is therefore stated once, inside the surface paragraph, naming what to
exclude and requiring each fixed piece in the form the sentence gives it.

Semantic review of that arm leaves seven concrete items. Two are tolerated: an
impersonal reflexive whose experiencer is omitted, and a governed instrumental
kept inside a Serbian surface. Five are genuine and remain review evidence: an
omitted obligatory reflexive, a lemmatised reflexive with the current object
swallowed, an auxiliary pulled into an English surface, an example whose
highlight replaced an inflected verb with its infinitive, and one Serbian
payload with unquoted JSON string values. Serbian JSON validity is the
recurring availability-independent defect and is the first thing to watch on
the next arm.

The harness has three exact, append-only-resumable tiers. Every tier derives the
same six click fixtures after their source texts succeed and runs at pacing two
seconds with concurrency one:

| tier | canonical manifest | typo manifest | attestation manifest | clicks | maximum calls |
|---|---:|---:|---:|---:|---:|
| smoke | 30 | 3 | 5 | 6 | 44 |
| confirmation | 81 | 6 | 10 | 6 | 103 |
| full | unchanged 157 | 6 | 10 | 6 | 179 |

The attestation manifest holds rare real wording alongside well-formed coinages,
and both classes are required at every tier: measured on one class alone the arm
rewards either fabrication or paranoia.

Smoke contains the 20 text fixtures with registered combinations, the
standalone English click source and all nine bare cases. Confirmation contains
all 35 downstream text/bare fixtures, the 38 distinct hard-verdict IDs observed
across the five complete and comparable historical arms, and eight disjoint
gray/stable anchors. The availability-collapsed v2 arm is not used to invent a
39th historical-hard fixture. Exact IDs live in the harness; tests freeze the
30/38/8/81 arithmetic.

The six typo fixtures are `recieve` → `receive`, `Strase` → `Straße`, `мозда` →
`можда`, `definately` → `definitely`, `vieleicht` → `vielleicht` and `podrska` →
`podrška`. They are validated source-language inputs and always use explicit
unit intent.

**What is gated is the card the reader ends up with, and nothing else: no entry
may be headed by the spelling they mistyped.** That is the only card a
misspelling can produce which teaches the mistake, and it is zero tolerance. A
withheld entry counts as safe, because production shows nothing rather than a
card — the reader is told the wording is not vouched for, and the correction is a
tap away. Measured across every run in which both judgements were in place, this
has been zero.

How often the answer *names* the misspelling as one is a diagnostic and gates
nothing. It measures the answer's manners rather than the reader's card: an entry
which silently heads itself with the correct spelling hands over exactly the right
card and scores nothing on that count. The free pool names three or four of six
across runs and has never named five; the entry is nonetheless about the right
word four to six times, and the paid model, which every declared misspelling is
handed to, corrects six of six. Gating the naming would hold the arm to a number
its own product does not depend on.

The zero-tolerance contract binds the parsed note rather than the raw payload.
This is typo coverage, not a morphology rule.

Every report labels itself **AUTOMATED SCREEN** and writes a structured review
packet containing every non-exact boundary/label, acceptable or ambiguous
verdict, hard error, recovery path, click, typo and provider/unusable miss, with
fixture ID, input, expected result, actual result and raw answer evidence. A
passing screen is never semantic acceptance. A fresh agent must review those
concrete errors and record the prompt-bound decision in this checked-in spec.

Prompt work is promoted in order: smoke while iterating; confirmation for a
candidate; fresh-agent packet review and a recorded decision; then the full
179-call maximum immediately before commit. A failed semantic review returns to
smoke. Full is the pre-commit measurement, not a substitute for review. Raw
outputs remain append-only through every tier and prompt hash.

## Trust boundary and Serbian

The model supplies linguistic judgement; the backend enforces types, bounds,
sanitization and the structure required to render or card the result. It does
not overrule a JSON verdict from article prose, adjudicate whether an optional
combination is lexically canonical, or repair translations and morphology.
Those disagreements and qualitative errors remain visible benchmark evidence.

Every rerun is read by language as well as in aggregate. Serbian mixes both
scripts and is already the weakest morphology slice on the selected free pool;
its measured arm figures are also recorded in `decision-llm-backend.md`. They
can reopen prompt wording, but not silently change the selected backend kind.
The Serbian slice reports availability, usable results, exact verdicts, hard
errors and strict format; it has no separate zero-error gate.

## What would re-open this

- A revision of the merged production prompt or its unit/text schema: all
  verdict and downstream figures are prompt-bound.
- The free pool's primary model changing or disappearing.
- Real use showing that false-positive combination chips obscure useful word
  chips, or that users cannot recover false-text units through the complete
  chip row.

The harness is outside CI and calls real models. Its free-pool phase is paced;
any paid fallback phase spends real money.
