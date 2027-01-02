# LLM backend per language — decision

Status: **decided 2026-08-17 — the free `llmbroker` pool is the default
for all three v0.1 languages, including Serbian; the paid direct client
ships as the opt-in quality tier it was designed to be, and web
grounding is dropped from v0.1.** This document records the benchmark
behind those defaults; its harness is `experiments/backend_bench.py`.

Attestation measurements must be read with the
[independent Jev experiment's label audit](decision-jev-attestation.md): three
of the six supposed coinages have documented usage. Historical rejection counts
below are agreement with those fixture labels, not factual hallucination rates.

## What was measured

- 40–41 items per source language (English, German, Serbian), covering
  the shapes the prompt must survive: common words, rare words, idioms
  and phrasal/separable verbs, borrowed words with a real etymology,
  misspellings that must not be silently corrected, and homonyms with
  unrelated meanings. The Serbian set mixes Cyrillic and Latin.
- The production prompt verbatim, with the language slots filled per
  item; the target language Russian.
  Backends were compared against each other with the prompt held fixed.
- Two load profiles, because they give opposite answers: a **burst**
  (four requests in flight, 120 answers in seven minutes) and a
  **paced** single-user session (one request at a time, five seconds
  apart). The paced profile is the real one — this is a personal tool
  with a couple of dozen words a day.
- The paid tier was surveyed through llmbroker's own direct client —
  the same path the `api` backend uses — on `sonnet`, `gpt` and
  OpenAI's `gpt-5.6-luna`, 15 items per language. The last is not in
  llmbroker's curated catalog and had to be named by provider and model
  id, which is why the harness can do that.
- Scoring: objective contract checks on every answer (card payload
  parses and validates, HTML discipline, the word echoed unchanged, a
  correction offered for a misspelling, answer actually in the target
  language, latencies), plus an LLM judge as a pre-filter on 12 items
  per group — translation and register, etymology, examples,
  morphology, 1–5. The judge is a filter, not a verdict.
- **IPA played no part in this decision.** Pronunciation reaches the
  learner as audio, so a transcription is not a quality axis anything
  here rests on.
- Not measured: `grok` and `deepseek` — no keys. The pool's fifth model,
  `glm-4.7-flash`, answers too rarely to score: its shared free tier
  returns HTTP 429 for most requests, and one answer in eight is what it
  gives even when it is the only candidate the pool has. Its quality is
  therefore unknown, and it does not matter — it is a reasoning model
  whose whole answer takes 34 s, outside the complete-answer budget
  whatever the answer turns out to be worth.

## Hypothesis 1 — sufficiency varies by source language: confirmed, mildly

Under the paced profile the pool's primary model answered **every**
request in all three languages with a clean contract: 20/20 valid card
payloads, clean HTML, the input word echoed unchanged, a correction
offered for every misspelling, and the answer in the target language.

**No model drifted out of the target language, in any language, at any
point.** Measuring that takes more care than it looks: a good German
answer is full of German — `Prät.`, `Part. II`, the collocations, the
examples — so a share-of-script test reads it as off-target. The check
drops the italicised example sentences first, which are in the source
language by contract, and only then decides.

The gap is not in the contract but in the content, and on the rubric
that counts it comes down to a single axis: **morphology**. The pool
scores 3.5 on German and 3.6 on Serbian, against 4.7–4.9 for the paid
models. Translation, register, etymology and examples sit between 3.7
and 4.4 for the pool in all three languages — a step below the paid
tier, not a different league.

Morphology is the axis that matters most, because gender, plural and
verbal aspect go into the deck and get memorized wrong. It is also a
prompt-side gap as much as a model-side one: the per-language
morphology hint exists precisely for this, and improving that line is
cheaper and safer than moving a language onto a metered backend.

## Hypothesis 2 — speed: the pool wins outright, one paid model fails the NFR

Paced, single user, per language: **whole answer 1.8–1.9 s, p90 2.6 s**
— an order of magnitude inside the complete-answer budget (~20–30 s),
which is the only budget the product states. Time to the first token is
recorded here because the harness records it, and is not a criterion:
it says how quickly a model starts talking, not how long the user waits.

The paid tier is far slower, and the models differ by a factor of
three among themselves:

- `sonnet` — whole answer ~11 s. Inside the budget.
- `gpt-5.6-luna` — whole answer 8.6–9.7 s, p90 under 14 s. Comfortably
  inside it, and the fastest paid model measured.
- `gpt` — whole answer 19–27 s, p90 up to 48 s on Serbian. At the edge
  of the budget, and its tail misses it.

Under the burst profile the pool's p90 degrades to 20–29 s and ten
requests out of 120 get no answer at all. That is an artefact of the
harness, not of the product: it is what happens when one client sends
four concurrent requests at free-tier rate limits. It matters only as
the description of the tail — see the fallback finding below, and the
budget section after it.

## The prompt is in English, and the answer language is a slot

The target language must be free to be anything, so it cannot be baked into
the prose; and English is what models follow instructions in most reliably.
An English prompt carries one specific risk — the model mirroring the
language it was instructed in — so that risk is measured, not assumed.

With the model held fixed (the pool's primary), 40 items per source
language: **100% of answers on target, all three languages**, and the card
contract clean at 100 / 98 / 100% with formatting at 100% throughout. A
separate arm with an English source and a German target came back German in
12 of 12, so the slot drives the answer rather than the model inferring what
the reader wants.

**A prompt may name a forbidden form; it must never show one.** Spelling out
the forbidden markup by exhibiting it triples the rate at which a model
produces it — the example is reproduced and the negation does not cancel it.
This is why the formatting rule names what it forbids in words only, and why
the target-language demand is repeated three times without ever
demonstrating a wrong answer.

## Hypothesis 3 — web grounding: dropped from v0.1

Never tested, and deliberately: it was conditional on a hard-language
gap that grounding would be the cheapest way to close.
No such gap was found. The pool's Serbian weaknesses are morphology and
tone-mark transcription — knowledge a search tool does not supply — and
the paid path already covers "who wants top quality" at one config
line. llmbroker ships no web-search tool, so grounding would mean
bringing a search API, its key and its metering into a project whose
cost requirement is that no metered API is ever required.

The grounding switch is therefore not part of v0.1.

## The finding that shapes the tail: fallback order ignores latency

llmbroker picks, among the models available at that instant, by
curated weight displaced by the host's own quality ratings per
(model, operation label) — a strict order, not a lottery. So "the best
free model answers everything, and when it is cooling the request goes
down the list instead of failing" is already the behaviour, with no
work on echo-words' side beyond rating its calls.

A rating is best effort and never decides whether an answer is shown: it only
steers which model the pool prefers later. When the pool's journal cannot take
a rating, the answer stands unrated and the reader gets it, card included, as
usual.

What the curated order does not know is **latency**. Measured per
answering model:

| model | whole answer, median | contract |
|---|---|---|
| `gemini-3.5-flash-lite` | 1.6–1.7 s | ~100% in all three languages |
| `groq-gpt-oss-120b` | 2.8–3.5 s | clean on en/de; HTML discipline collapses on Serbian |
| `openrouter-nemotron-3-ultra` | 36–57 s (worst 101 s) | answered nothing at all on 3 German items of 14; 82% clean formatting |
| `openrouter-laguna-s-2.1` | 43 s | one sample |
| `zai-glm-4.7-flash` | 34 s, of which 31 s before the first token | a reasoning model on an oversubscribed free tier: 1 answer in 8 attempts |

In the list measured, the two slowest models carry the highest curated
weights after the primary, so the *first* fallback is the worst
possible choice for an interactive tool: when the primary cools down,
the answer arrives 20–60 times slower and breaks the latency NFR. This
is invisible at a couple of dozen requests a day — the primary never
cooled once in the paced run — and it is the whole story under any
burst.

Two consequences, both recorded here rather than acted on in v0.1:

- The only lever echo-words holds is rating its calls, which is
  per-language by construction and therefore also the production
  counterpart of hypothesis 1. It shifts *which* model is preferred; it
  cannot express "prefer a fast one when the good one is busy".
- The fix belonged in llmbroker, and is there: a caller's `wait` bounds
  the **whole answer**, counted in provider time, so a model that
  outlives the budget ends the call however it chunked its output, and
  the pool deprioritises it for the next caller offering no more. That
  is one budget with one meaning, the same one a completion has.

What was tried and rejected on the way: ordering the pool by latency
read off the answers models gave. It measured time to the first token —
the one number a slow model looks good on — and bought, over the miss
bound already there, a single saved request per model per window. The
measurements behind the rejection are in llmbroker's own record of the
same workload.

## The budget's value: the low end of the range, and why it is not a detail

`wait` is the only knob echo-words sets on the pool, and where it sits
inside the functional description's ~20–30 s complete-answer budget
decides **what a miss looks like**, not merely how many misses there are.
Measured over the burst profile, 120 requests, three languages:

| budget | answered | the answers | what a miss is |
|---|---|---|---|
| 25 s | 64 of 120 | 100% valid card, clean HTML, word echoed and answer on target, in all three languages; slowest answer 20.3 s | 56 of 56 `NoLLMAvailableError` — the pool gave up before any model produced a delta |
| 45 s | 110 of 120 | 91–95% clean HTML; eight answers past 30 s | 8 of 10 `LLMTimeoutError` — the answer died with text already delivered |

The pool's slow entries spend 9–42 s before their first token, so a
budget at the low end cuts them before they start talking. That is the
difference between a step-up that begins from nothing and one that has
already shown the user half an answer it cannot finish — and past the
first delta there is nothing to fail over to. Every contract violation in
either run belongs to those same slow entries; the primary model is
clean on every axis in both.

So the budget goes at the **low end** of the range, and the paced profile
pays nothing for it: whole answers there are 1.3–2.5 s, an order of
magnitude inside it.

## Two-lane first-delta racing is not accepted — 2026-09-05

Status: **BLOCKED for production.** `llmbroker` 1.6.0 supports asking two
distinct pool models for the same completion with `fastest_of=2`, but commits
the caller to the first model that emits a delta. That event is not evidence
that the same model will finish quickly or that its answer is fit for the
learner.

The production-prompt smoke tier fixed before the run made 64 calls with the
25-second answer budget and two racing lanes: 53 article or text completions,
eight attestation judgements and three corrected-spelling checks. Every call
received a provider answer. The winners were 46
`google-gemini-3.5-flash-lite`, 13 `groq-gpt-oss-120b`, three
`openrouter-laguna-s-2.1` and two `openrouter-nemotron-3-ultra`. The automated
screen passed every deterministic contract and aggregate threshold; among the
53 full answers, 50 carried a usable payload and 46 met the formatting
diagnostic.

The complete-answer distribution does not support an unconditional speed
claim. Across the 53 full answers the median was 2.046 s, p90 11.734 s, p95
21.293 s and the maximum 27.911 s; six took more than ten seconds and three
took more than twenty. Restricting the same run to the three vouched source
languages gives 47 answers at a 2.027 s median, 3.774 s p90, 13.034 s p95 and
24.994 s maximum. Their first-delta median was 0.815 s, but a first delta did
not predict completion: the two Laguna answers began after 0.673 s and 1.168 s
and finished after 11.734 s and 21.293 s.

A fresh reviewer read all 47 items in the review packet, their expected and
actual fields and every raw answer, then checked the remaining 17 recorded
answers. Most primary-model answers remained usable, all six clicks preserved
their selected surface and context, and all three typo flows carded the
corrected spelling. The non-primary winners exposed material failures that the
aggregate screen cannot see:

- Laguna's answer for `Nadam se da ćeš doći na vreme.` was written in
  corrupted Serbian instead of the Russian target language and contained
  invented forms such as `досаћи` and `дослази`.
- Its answer for `Deca se igraju napolju ceo dan.` mistranslated `napolju` as
  “во дворе”, contained several corrupted Serbian forms and failed to recover
  the registered unit `igrati se`.
- The attestation path vouched for the invented `Löffelangst`, allowing a
  confident false sense and fabricated usage examples to reach the learner.
- The parser safely withheld the `reluctant`, `petrichor` and `causal` notes,
  but their raw answers respectively highlighted whole sentences, wrote
  source-language examples in Russian, and highlighted whole sentences. Safe
  rejection is not evidence that a racing winner was a good answer.

The Bulgarian and Ukrainian fixtures repeat the separately recorded
unreliable-language findings and do not decide routing for the vouched three;
they do confirm that racing does not repair content quality. In particular,
the Ukrainian `неділя` result again cards the Russian-interference sense
“week”, and the Bulgarian forms table describes `прозореца` as a genitive in
a language without noun cases.

The package version is suitable as the API that makes racing available; the
production setting is not. Promotion requires a routing rule that cannot let
an unvouched fast starter displace the ranked primary, or a fresh confirmation
tier showing that a restricted candidate set preserves both complete-answer
latency and semantic quality. An operator may instead accept the demonstrated
quality and tail-latency limitation explicitly.

## Two-lane complete-answer racing is accepted — 2026-09-05

Status: **accepted for production.** Pool calls use `llmbroker` 1.6.0's
non-streaming complete-response operation with `fastest_of=2` and the same
25-second whole-answer budget. The race commits only after one candidate has
finished its entire answer. A model that emits an early delta cannot displace a
better-ranked candidate merely by starting first, and nothing incomplete is
shown when every candidate misses the budget. The first-delta streaming form
above remains blocked.

The production-prompt smoke manifest attempted all 55 initial IDs and received
53 provider answers. `google-gemini-3.5-flash-lite` supplied 43 and
`groq-gpt-oss-120b` supplied ten; the workhorse's presence and a difference of
only two answers from the 55-answer run before it rule out an exhausted pool.
The run is therefore valid rather than void. `text-en-0` and
`neighbour-de-wider` each ended with `NoLLMAvailableError` after 25 seconds.
The missing English combination click follows from the first timeout. Five
clicks and one corrected-spelling judgement were generated and all six
answered, for 59 provider answers among 61 recorded attempts.

Of the 47 initial article/text attempts, including the six separately judged
Cyrillic-language cases, 45 answered. Counting both safe misses as 25-second
observations gives a 2.188 s median, 9.139 s p90, 24.865 s p95 and 25.007 s
maximum. The 41 attempts for the three vouched source languages give a 2.172 s
median, 4.683 s p90, 24.865 s p95 and 25.007 s maximum. Among their 39 provider
answers, p95 is 4.994 s; the outlier is a valid `reluctant` answer at 24.865 s.
Complete-response racing improves the ordinary path but does not promise that
every call is fast. Its tail is the existing bounded miss: no partial article
precedes the next backend step.

The automated screen passed every deterministic contract and quality
threshold: all 20 answered text fixtures chose the text branch, all nine bare
units were cardable, all three typos carded the exact corrected spelling, all
five available clicks preserved their selected surface and context, all three
expressions succeeded, both attested rare words were kept, and all three
invented words were withheld. It recovered 14 cardable registered units from
the 18 found in text answers.

A fresh reviewer read every expected field, actual field and raw answer in the
48-item review packet, then read the 14 remaining answer records, covering all
61 attempts. No non-primary winner drifted out of the Russian target language.
In particular, Groq translated `Deca se igraju napolju ceo dan.` correctly and
recovered `igrati se`, rather than producing the corrupted Serbian answer seen
when a first delta selected the winner.

The reading also preserves the limits of what is accepted:

- Groq's `Sve mi se čini da nešto nije u redu.` answer shifts “something is not
  right” into “everything is not right,” falsely calls the sentence double
  negation, and emits `nije u red`; only one of the two registered units is
  usable.
- Its English text answer calls Russian `на столе` accusative rather than
  prepositional, and its `kitchen` table invents a verbal `to kitchen`. The
  unsafe `causal` payload bolds whole sentences and is correctly withheld.
- Primary-model card payloads still include concrete learner-facing faults:
  `Rad fahren` carries ungrammatical `Manchmal kinder lieben ...`, the `град`
  note carries a malformed Serbian example, `give up` translates “dreams” with
  non-existent Russian `мечтов`, and the Serbian pronoun `он` is also
  translated as `это`.
- The standalone judges falsely vouch for `recieve` as an erroneous usage and
  for `мозда` as regional Serbian, inventing Šumadija and Vojvodina as
  provenance. The article path nevertheless identifies and corrects all three
  registered typos, so only the German correction needs the second judgement
  in this draw. This is the attestation limitation already accepted for the
  free tier, not evidence that the spelling is valid.
- Bulgarian and Ukrainian remain outside the routing acceptance because their
  rows are already marked unreliable. Their six answers repeat that finding:
  `неділя` is again carded with the Russian-interference sense “week,”
  `прозореца` is called a genitive and appears in a faulty example, and
  two `разказвам` card sentences have person or tense disagreement.

The remaining errors are the measured quality profile of the selected free
pool and stay behind its deterministic guards and opt-in paid escalation. They
do not introduce the streaming race's new failure mode: no Laguna or Nemotron
answer wins by starting quickly, and no winner answers Serbian analysis in the
source language. Acceptance is for the complete-response operation only, with
the two 25-second misses and the false cards above retained as explicit
limitations rather than described as an unconditional speed or quality fix.

Both pool adapters remain in the application behind a source-level feature flag,
never operator configuration: a rejected pool behavior must not be reachable by a
deployment typo. Which one ships is the section below.

## Streamed racing with whole-answer replacement is the shipped adapter — 2026-09-06

Status: **accepted for production**, on the evidence that it does not regress the
ordinary path. Pool calls use `llmbroker`'s streaming operation with
`fastest_of=2`, the same 25-second whole-answer budget, and the library's default
one-second selection window. The reader sees text as it is written; what is on the
page until the race settles is provisional.

The objection that blocked first-delta racing is answered in the library rather than
worked around here. A streamed race no longer commits at the first delta: every lane
runs to a whole answer, the first complete one is authoritative, and a lane that
merely started talking first is replaced when another finishes first. The selection
window decides only which lane is *visible* while the race is open — it gives the
pool's highest-ranked lane one second to begin, and teaches the pool nothing when it
does not. So a fast starter can no longer decide the answer, which is exactly what
the 2026-09-05 blocking finding said it must not do.

The application handles the replacement rather than ignoring it: the provisional
deltas are dropped from the page, the answer that won is repainted in their place,
and it is that answer which is judged, carded, rated and reported. This is the reset
the paid step-up already used, so nothing new reaches the reader's screen. Text from
two models is never spliced. A replacement is not a failure and never buys a paid
answer over a complete pool answer already in hand.

The smoke tier was rerun at the shipped budget, paced, one call at a time: 62 recorded
attempts, 60 provider answers. `google-gemini-3.5-flash-lite` supplied 48 and
`groq-gpt-oss-120b` 12; the workhorse's presence and the answer count rule out an
exhausted pool, so the run is valid. Laguna, Nemotron and glm answered nothing.

Latency improves where the previous adapter was worst — its tail. Over the 47 initial
article/text attempts, counting both misses as 25-second observations, the median is
2.010 s, p90 3.637 s, p95 15.986 s and the maximum 25.005 s, against 2.188 / 9.139 /
24.865 / 25.007 for complete responses. Restricted to the three vouched source
languages the median is 1.991 s, p90 3.637 s and p95 11.253 s, against 2.172 / 4.683 /
24.865. Their provider answers alone reach p95 3.941 s. The first visible text arrives
at a 0.795 s median, and 49 of 60 answers began inside one second.

A fresh reviewer read all 48 review-packet items and the 15 further answer records,
covering all 62 attempts. No answer repeated the failure that blocked first-delta
racing: no corrupted Serbian, no analysis written in the source language, no card
headed by a word from the wrong language, and every typo fixture carded the exact
corrected spelling with every available click preserving its surface and context.

The replacement path is measured on its own, because this pool does not produce one:
no stream was replaced in the run's 62 calls, nor in eight further local calls, since
whichever model is ranked first here tends to both start and finish first. It was
exercised instead against the real providers, with a proxy between the app and them
holding whichever lane the reader is being shown after its opening deltas and releasing
it only once a sibling lane had delivered a whole answer.

Under that injected fault the app does what this section specifies, whichever lane is
the visible one — the pool's first choice or the one that beat it to a delta. A reader
with a part-written article in front of them sees it vanish and be written again from
the beginning: the provisional text is dropped from the page rather than spliced with
the answer that beat it, and the page then carries that whole answer and nothing of
what it voided. The card, the model name shown beside it and the quality score all
belong to the lane that won, and the lane the reader was watching is journalled as
superseded where it had not finished by the time the request let go of the call — a
lane that did finish keeps a row of its own, and is one of the answers the request can
still be handed when the payload it settled on turns out unreadable. What remains
unobserved is a replacement the free pool produces by itself.

The reading also carries findings that are recorded here and not signed off. Only the
operator accepts a limitation of the product:

- A non-primary winner drifted out of the target language. `neighbour-en-kitchen`
  came back with its usage and origin sections written as English prose. Nothing in
  the automated screen gates on the language an answer is written in.
- The coinage guard fails open on an availability miss. The judgement for
  `Löffelangst` missed its budget with the whole pool cooling, and an unreadable
  judgement is an absent one rather than a refusal, so an invented compound was
  carded with a confident sense, an asserted gender and fabricated examples. The
  same word is refused normally when its judgement lands.
- A neighbour's meaning was carded onto the word it is confused with:
  `neighbour-de-wider` carries a second sense "заново / снова", which belongs to
  `wieder`, in a German example sentence that is not German.
- One answer chose the wrong branch: `text-en-3` answered a submitted sentence as a
  unit article. It is the only branch defect behind the screen's 18-of-21 text-branch
  reading — the other two are an availability miss and a payload whose JSON carried a
  literal control character, neither of them a branch decision.
- Streaming does not shorten the wait a cooling pool imposes: two answers took 14.5 s
  and 20.3 s to their first token, both from the primary model after a cooldown.
- The primary model's own card-bound faults continue, in new draws: a corrupted
  `шурхание оступающих листьев` on the `susurrus` card, a non-existent `мечт` on the
  `give up` card, a `reluctant` example whose translation reverses the sense, and
  three Serbian card fronts written in two alphabets at once.
- Bulgarian and Ukrainian remain outside routing acceptance and did not improve.

Acceptance is therefore for the routing change and its measured latency profile, and
for a replacement path measured under an injected fault rather than one the pool
raised of its own accord.

## The paid tier: `gpt-5.6-luna` is the one worth reaching for

- `sonnet` writes **markdown** — `**word**`, `*example*` — instead of
  the `<b>`/`<i>` the prompt demands, on 100% of answers in all three
  languages. In the app its bold reads as bold, but its italics print
  as literal asterisks. It also
  offered a correction for only half the Serbian misspellings, and it
  is the weakest of the three on content.
- `gpt` is contract-perfect everywhere and the strongest on content
  (4.6–4.9 across the rubric in every language). It is the quality
  ceiling of this survey, and the one that misses the latency NFR.
- `gpt-5.6-luna` is contract-perfect too, scores 4.3–4.8 — within
  0.1–0.3 of the ceiling, and on Serbian morphology, the axis that
  decides anything here, it matches it (4.7 against 4.7) — and answers
  three times faster.

So the paid tier had one clear pick, reached the way the design demands:
by the curated alias `gpt-fast`, which named `gpt-5.6-luna` when it was
measured. Paid models are named by curated alias and never by model id,
so that llmbroker can re-point the alias at the next model generation on
its own. The catalog the installed llmbroker reads puts `gpt-fast` on
GPT-6 Luna, `gpt-mini` on GPT-6.2 Sol and `gpt` on GPT-6.2 Astra; none of
the three has been surveyed here for cards, and the deeper article's
measurement of them is below.

## Merged production-prompt recheck — 2026-08-27–28

The one-prompt unit/text contract invalidates the original prompt's contract
percentages, but not the selected backend kinds. Its append-only recheck uses
157 fixtures per arm: the 122-item verdict set, 26 known texts and nine bare
units. The Serbian slice has 57 fixtures, 44 of them undecided verdicts.

| arm | all provider answers | all parseable payloads | Serbian answers | Serbian parseable | Serbian usable verdicts | Serbian exact / hard errors | Serbian strict article format |
|---|---:|---:|---:|---:|---:|---:|---:|
| first merged arm | 148 / 157 | 144 / 157 | 55 / 57 | 54 / 57 | 41 / 44 | 37 / 41, 3 | 10 / 57 |
| stricter exploratory arm | 33 / 157 | 31 / 157 | 12 / 57 | 11 / 57 | 8 / 44 | 7 / 8, 1 | 2 / 57 |
| complete semantic arm | 157 / 157 | 147 / 157 | 57 / 57 | 52 / 57 | 40 / 44 | 32 / 40, 8 | 24 / 57 |
| conservative-context arm | 155 / 157 | 145 / 157 | 57 / 57 | 53 / 57 | 41 / 44 | 35 / 41, 5 | 21 / 57 |
| embedded-unit arm (v5) | 156 / 157 | 147 / 157 | 56 / 57 | 51 / 57 | 39 / 44 | 38 / 39, 0 | 23 / 57 |
| production prompt (v6) | 157 / 157 | 157 / 157 | 57 / 57 | 57 / 57 | 44 / 44 | 40 / 44, 3 | 19 / 57 |

The middle row is availability evidence, not a model-quality score: 124 calls
found no free slot. In the complete semantic arm,
`google-gemini-3.5-flash-lite` answered 152 fixtures and
`groq-gpt-oss-120b` answered five. The raw total verdict matrix was
`62 / 0 / 34 / 18` for unit→unit, unit→text, text→unit and text→text.
Tolerant interpretation left 80 correct, one acceptable boundary, three
ambiguous/defensible boundaries, 30 hard errors and eight unusable verdicts.
Those hard errors were over-broad unit verdicts for contextual fragments,
ordinary clauses and whole sentences, not Serbian morphology or an inability
to return the merged schema. Eight were Serbian.

The conservative-context arm improved the preceding over-broad result but still
failed its semantic gate: 14 hard verdict errors among 112 usable verdicts,
including nine German and five Serbian errors, while only 16 of 26 known texts
reached the text branch.

The embedded-unit arm (v5) passed every deterministic contract, produced 147 of
157 usable initial results and reduced hard verdict errors to four of 115. Its
Serbian slice had 56 provider answers, 51 usable results, 38 exact verdicts and
no hard verdict errors among 39 usable verdicts. The arm still failed downstream
quality: 20 of 26 known texts chose text and only 13 of 21 distinct registered
units were recovered; eight of nine bare units and all three expressions passed,
but clicks could not run and reported zero of six successes. Two text misses
were parse failures. Four semantic misses carded a finite situational clause
whole when a fixed expression occupied most of it.

The v6 prompt returned and parsed all 157 initial fixtures. All 122
verdict payloads were usable: 113 were correct, two were
ambiguous/defensible and seven were hard errors. The two gray-zone unit verdicts
were the reusable short formulas `Das stimmt` and `Не знам`; keeping them out of
the hard-error count does not excuse the seven clear losses of the requested
operation. The Serbian slice returned 57 of 57 usable results, with 40 exact and
three hard verdict errors among its 44 verdict fixtures. Nineteen of its 57
articles met the strict formatting diagnostic.

The same arm passed the automated contracts and aggregate quality gates
registered before its run: 25 of 26 known texts chose text, all nine bare units
were called cardable, production fill recovered 18 of 21 distinct registered
units, all three expressions succeeded, and five of six dependent clicks were
counted. Fresh qualitative review then found contextual over-highlighting in 24
of 82 accepted unit results, including four bare cases and one accepted click.
The v6 prompt is therefore **BLOCKED**; the quantitative figures are retained as
backend evidence, not prompt acceptance.

The subsequent v7 smoke removed that arm's accepted whole-context highlighting
failure and met the tolerant text, bare, registered-unit and click thresholds,
but failed all three typo cases because its headword instructions competed with
submitted-spelling retention. That prompt is blocked.

The prompt-bound fresh review of v8 also **BLOCKED** promotion. All 30 canonical
answers parsed, 20 of 21 known texts chose text, all nine bare results were
structurally cardable, all six clicks and all three expressions passed, and the
v6 whole-context failure did not recur. Exact typo correction was only two of
three: `typo-sr-mozda` silently changed submitted `мозда` to visible and payload
`можда` with an empty suggestion. The tolerated typo threshold cannot override
that accepted semantic correction failure.

Strict registered-unit recovery was 16 of 21, below the 18-unit threshold. The
five exact misses were: `text-de-1`, which omitted fixed reflexive `mich` from
`sich freuen auf`; `text-de-4`, which omitted support verb `habe` from `die Nase
voll haben`; `text-de-6`, which returned the whole sentence as a unit instead
of recovering `in Frage kommen`; `text-sr-3`, which omitted `се` and absorbed
negation into `изненадити се`; and `text-sr-4`, which omitted the variable
experiencer construction while absorbing destination `на посао`. Previously
approved variable-experiencer alternatives remain gray rather than being
converted into fixture-string rules. Separately, `bare-de-rad` highlighted
`Rad zu` in an example containing `Rad zu fahren`, leaving the exact submitted
token `fahren` unmarked; semantic review therefore tolerated only eight of nine
bare units.

The production contract asks for a same/morphology/typo relation and reconciles
it with the submitted and returned spellings, derives each blanked example form
from its highlighted one, folds the two Serbian scripts onto one spelling when
locating a surface in the submitted text, and rejects the narrow provable
generated-example token omission. Moving those obligations out of the prompt and
into the parser is what lets the prompt stay short enough for the free pool to
follow it. The relation field cannot itself prove spelling semantics because a
model can misclassify a typo as morphology; registered typo fixtures plus fresh
semantic review remain the promotion gate, while an absolute distinction would
need an independent judge. This does not change the selected backend: the
remaining failures are prompt-bound quality evidence, and undecodable JSON is a
generation weakness of the whole free pool rather than a reason to route Serbian
differently.

## Undecodable JSON is escaping, not Cyrillic — 2026-08-28

Across the 1377 recorded answers that carried a payload, 25 failed to decode:
15 of 513 Serbian (2.9%), 7 of 570 German (1.2%) and 3 of 294 English (1.0%).

The distinguishing cause is not the source script but `\uXXXX` escaping, which
the model applies to the target language instead of writing plain UTF-8. Each
escape is four consecutive low-probability hexadecimal tokens, and the model
derails inside one of them — a Serbian answer produced Japanese katakana in the
middle of a sequence, a German one Hungarian text, and that German answer broke
inside a *Russian* field rather than in its German source. Serbian breaks most
often because both its source text and its target text are non-ASCII, so the
surface exposed to escaping is twice as large.

Four failures break inside such a sequence. The rest are punctuation discipline
lost on a long generation: a string value left unquoted (10), a full stop typed
where a comma separates two items (6), a truncated string (4) and a backslash
escaping nothing (1).

The parser repairs the three punctuation classes, and a repair stands only when
it yields valid JSON; the repaired value then faces every ordinary check.
Measured against these recorded failures it recovers 10 of the 25 — fewer than
the three classes number, because a long answer often breaks more than once. A
truncated answer and a derailed escape carry no recoverable intent and take the
ordinary fallback.

Provider-side structured output would remove the class rather than 60% of it,
because grammar-constrained decoding cannot emit an invalid payload at all. It
is not adopted for v0.1, and the obstacle is the answer's shape before it is the
broker's. One generation carries the article, a separator and the payload, so it
is not a single JSON document: constraining it means either a second call, which
doubles consumption of the scarce free pool, or carrying the article as a field
inside the payload, which keeps streaming only if the article is parsed out of
the growing JSON incrementally.

The broker is the second obstacle. Its chat request carries no such parameter,
and threading one through is small; what is missing is per-model capability
data. The pool is heterogeneous — five models from four providers answered
during the measurement — and support differs between them, so sending the
parameter blindly would trade parse failures for provider rejections and skewed
routing. All three pieces are needed together; none helps alone.

Its value is also smaller than the parse numbers suggest, because the other
classes it would remove are already absorbed at no cost. The parser normalized a
singular translation key 50 times across 1609 decoded payloads with no visible
effect, and a click answer returning component parts it was told to omit — half
of them do — changes nothing either, since an explicit unit request builds its
chips from the senses and never reads those parts. What grammar cannot constrain
is the only class that reaches the learner: a wrong gender, a missing plural, an
invented usage, a translation of the wrong word. Constrained decoding is also
known to cost content quality on small models, so the trade would be paid in
exactly the quality that matters.

What would re-open this: a residual failure rate materially above the measured
one, a pool narrow enough that its capabilities are known, or a schema violation
that reaches the reader instead of being absorbed.

These results leave the backend decision unchanged. The historical failures
show a prompt-bound branching problem and the already measured free-pool
availability tail, not a reason to make the paid backend mandatory or to route
Serbian differently. Availability misses remain separate from content quality.
The production harness promotes a prompt through sequential smoke and
confirmation screens before the full pre-commit run. Full keeps all 157
canonical current-hash IDs and adds six clicks and six typo cases; it need not
make all 157 canonical cases usable, and retains the 142-result floor. `--resume`
improves availability and parse misses without replacing a usable semantic
disagreement with a lucky retry. Every screen emits a structured error packet,
and fresh-agent semantic review recorded in the prompt-bound decision spec is
mandatory before acceptance.

Semantic quality is aggregate: obvious hard verdict errors may be at most 10%
of usable verdict results, while acceptable and ambiguous/defensible boundaries
are not errors. Known-text, bare-unit, registered-unit, click and expression
flows use the documented 23/26, 8/9, 15/21, 5/6 and 2/3 thresholds; the
registered-unit floor sits at the bottom of its measured spread rather than
inside it, because repeated runs of one prompt answered by the same providers
have counted 15 through 18 of 21 and any floor above that bottom reddens on the
draw. The count and its spread stay in the report, where a human weighs them
before promoting a prompt. The Serbian
availability, usable-result, verdict-error and formatting slice remains visible
but has no separate zero-error requirement. Deterministic bounds, sanitization,
branch isolation, exact context-click surface, targeted sentence
transformations, the corrected spelling on a typo card, source-token fill and
four-card readiness remain zero-tolerance contracts for accepted payloads. Exact tier
manifests, pacing and promotion procedure are recorded in
`decision-phrases-and-sentences.md`.

## Decisions for v0.1

- **Fallback backend kind: the free `llmbroker` pool.** The spike
  confirms it rather than assuming it.
- **English: the pool.** No reservation.
- **German: the pool.** The morphology score is the weakest of the
  three languages' contract-clean results; the per-language morphology
  hint is the place to improve it.
- **Serbian: the pool**, not the paid client. The pool is
  contract-clean and answers in under two seconds; the one real gap is
  morphology, which the language's own prompt hint is the right and
  cheaper place to attack. The paid tier stays one config line away
  for whoever wants it.
- **The deeper article asks `gpt-mini`, GPT-6.2 Sol, at reasoning effort
  `low`, on priority processing** — the section below.
- **The paid direct client still ships.** Preferred model for the step-up:
  the catalog alias `gpt-fast`. The measurement was of `gpt-5.6-luna`
  against `gpt-5.6-sol`: contract-perfect, near the quality ceiling, three
  times faster. The model `gpt-fast` names today, GPT-6 Luna, is
  unmeasured. `gpt` remains the alias for the
  quality ceiling, with its latency understood. `sonnet` is not recommended while it answers in markdown.
- **Web grounding is dropped** from v0.1 — no switch, no search
  dependency.
- **A word's article and its judgement go to the pool together, and a refusal
  counts against both.** When the pool's first choice refuses, the two calls meet
  the same refusal and drive its cooldown twice as fast as one call would.
  llmbroker protects every call after a refusal, not the calls already running,
  and both calls are wanted with neither able to wait for the other; the operator
  accepted the cost on 2026-10-12.

## What money buys, measured on cards rather than on a rubric

The survey above scored a rubric. The question a learner cares about is how many
of the notes that reach their deck teach something false, and that is a different
measurement: the same production fixtures, the same prompts, once through the free
pool and once through `gpt-fast`, both read by the same fresh reviewer. Each tier
shipped exactly 42 notes.

**Cards carrying something the learner would memorise wrong: 6 of 42 free, 4 of 42
paid.** Neither tier is near "never"; both are around one card in ten.

What the paid tier removes outright, over these fixtures:

| defect | free | paid |
|---|---:|---:|
| example sentences in the target language with the unit dropped in | 11 | 0 |
| corrupted or mixed-script table cells | 10 | 0 |
| corrupted Serbian words inside articles | 8 | 0 |
| part of speech named in prose | 10 | 0 |
| invented etymology stated as fact | 2 | 0 |
| cards headed by a word other than the one analysed | 3 | 0 |
| misspellings named and corrected | 4/6 | 6/6 |
| Serbian cards carrying a defect | 3 of 10 | 1 of 13 |

Serbian is where the difference is largest, and Serbian is the language this
decision left on the pool because its one gap was morphology. That gap is what
the paid tier closes: `Седимо на клупу` becomes `Седи на клупи у парку`, and the
mixed-script and corrupted-token classes disappear entirely.

**What money does not buy is the class that matters most, and there it is worse.**
Well-formed nonsense carded with a confident sense reaches the reader twice of six
on the pool and three times of six on `gpt-fast`. The paid judgement is the reason:
asked about the invented `змркалица` it answered used, and invented a dialect and a
mealtime to justify it — contradicting, in the same run, its own article's story
about twilight. Invented provenance in the judgement's `where` field runs two of six
on the pool against four of six paid.

The configuration that follows is a mixed one: **the paid model writes the article
and the pool judges**. Scored over the recorded answers, it withholds four coinages
of six — the pool judge's rate — with the paid tier's article quality, and loses
none of the ten real words.

**A second judge is not the fix, and this was measured rather than assumed.**
Requiring both the pool and the paid model to vouch withholds the same four of six
and loses no real word — no better than the pool alone, because the two models
share the blind spot exactly: both vouch for `bookshelfy` and both for `tablewards`.
English productive derivation reads as a word to both of them, so model agreement
cannot separate it from a word.

**The article knows more than the card carries.** Asked about `blorptium`, the paid
article says it is probably a fictional form and that deriving an etymology for it
would be a guess. A note carries the headword, the translations and the two sentence
forms, so the hedge never reaches the deck: the card's confidence does not depend on
the article's. Where an answer will not commit, the product has no way to card that.

None of this moves the conclusion below, which is about latency as much as quality:
the paid article costs 10.6 s at the median against the pool's 2.5, with a 19 s tail.

**And the latency is reasoning, not throughput.** Seven of those ten seconds pass
before the first character arrives — 7.2 s to first token against the pool's 1.05 —
while the answer itself is *shorter* than the pool's, 1265 characters against 1396.
Asked a one-line question the same model answers in 1.6 s against 0.88, so the paid
path carries no large fixed overhead; the cost appears where a long answer follows a
thinking phase. That is a property of reasoning models rather than of paying for one:
the free `glm-4.7-flash` is a reasoning model and takes 34 s. The request that
buys this is a bare one — llmbroker's direct client sends `model`, `messages` and the
streaming options and no reasoning budget — so the measurement is of the model's
default effort, and llmbroker is ours to change if a lower one is worth testing.
`haiku` and the paid `gemini-3.7-flash` are neither reasoning-first nor measured. A full tier of 218 calls spent roughly 325K input and 102K output tokens,
about a third of a month at a couple of dozen submissions a day.

## German short imperatives

**Keep the standalone judgement unchanged.** Explicitly asking the judge to
consider genuine inflections, short imperatives and initial capitals still
left the reader without a card for `Wähl`.

The full free-pool tier returned all 237 distinct answers after retries for
39 incomplete attempts, including one cooldown failure. Gemini supplied 201
selected answers and Groq 36. Of 159 canonical articles, 158 were usable
(`bare-sr-voditi` failed). Only the imperative gate missed its floor, at
three of four. An independent reviewer read all 111 packet items, including
26 original judgements and three correction checks.

All four articles recognised the morphology. In replay, a negative Groq
120B judgement suppressed the valid `wählen` article for `Wähl`. The cards
for `wähl`, `Wähle` and `Hol` survived. The sentence and the tap on
`Wähl aus` also passed, yielding `auswählen` in context. These observations
cannot isolate a provider effect.

All four rare and six ordinary words survived. Five of six historical
negatives were refused, including the documented `bookshelfy` and
`tablewards`. All three [unverified forms](decision-jev-attestation.md)
were blocked. For the accepted `Fahrradsuppe`, the menu supports neither
the article’s watery soup nor the judge’s jumble of bicycle parts.
Three of six typo cases passed.

### Dictionary confirmation of refused forms — 2026-12-30

**Keep the exception experimental.** With unchanged production prompts the
full free tier in `experiments/.bench-morphology` met every automated gate.
All 237 answers completed in 250 attempts. Gemini Flash Lite supplied 99
selected answers on 3.5 and 111 on 3.1, Groq 26 and Nemotron one. An
independent reviewer read all 107 packet items, including 26 usage
judgements and three correction checks.

All four German forms received positive judgements. All four articles
gave the right lemma and meaning without a spelling correction, so both
the intersection and the final note count were 4/4. No refusal qualified
for a dictionary request. The exception changed zero outcomes and rescued
zero unverified forms. The sentence and tap correctly paired `Wähl aus`
under `auswählen`, including both gaps on the card.

The four notes pass the lemma test, but only three have sound first
examples. The `Wähl` sentence and gap cards teach `Ich muss mich zwischen
diesen beiden Angeboten wählen` with a spurious `mich`. This error occurs
without recovery. A dictionary link cannot establish example quality.

Only the separate replay of the earlier refusal demonstrates a gain,
from three eligible notes to four with the same three positive judgements.
One local dictionary request took 324 ms and confirmed
[`wähl` → `wählen`](https://en.wiktionary.org/w/index.php?oldid=86954046).
The run incurred no paid model cost. It leaves live recovery latency,
paid fallback and spelling rankings unmeasured.

The app refuses such a word whatever the dictionary says, so the bench
counts it as withheld and reports a confirmation only as a diagnostic.

The existing judgement rejected all six historical negatives. Five
remained withheld, including all three [documented uses](decision-jev-attestation.md)
and the unverified `Löffelangst` and `blorptium`. For `змркалица` the
existing correction path would allow a note headed `žmirkalica` after
the second judge endorsed a blinking light. Neither that judgement nor
the article establishes the intended correction or substantiates the
specific police beacon and strobe senses. This free-pool result cannot
predict a paid rewrite.

All four rare words survived. The judge refused `сврака` despite a correct
magpie article, leaving five of six ordinary words. Five of six spelling
cases passed (`podrska` became `podrška` without declaring a typo).
None of six neighbour controls offered a false correction. Other baseline
errors include carding only `quickly` for `window quickly` and using the
first-person `разказвам` after `Той започна да` on a Bulgarian card.

## Contextual readings after a refusal — 2026-12-30

**Reject this prompt for live use.** A fresh reviewer read all 50 items in
`experiments/.bench-readings/review-packet-readings.json` for the prompt at
`2ec59feda`. The pool answered all 50 in 52 attempts, resuming two misses.
Gemini Flash Lite supplied 24 answers on 3.5 and 12 on 3.1, Groq GPT-OSS
eight on 20B and six on 120B. The extra request took 1.27 s at the median
and 5.68 s at p90 for completed attempts, including 47 dictionary requests
across the run. There was no paid cost. The experiment assumes a refusal
or a request for alternatives. It measures neither production frequency
nor end-to-end lookup time.

The parser accepted 47 answers, eight of them empty. The other 39 proposed
45 readings. Of 26 lookup choices across 24 answers, 23 pointed to an
appropriate word, one repeated `Fenster` and two were misleading. For
`wider` the only link was `wieder`. For `Wähle` a second link to `Wahl`
came with an unsupported poetic dative
([the singular dative is `der Wahl`](https://de.wiktionary.org/wiki/Wahl)).
Every choice had a dictionary revision for the headword. That evidence
cannot establish the proposed relationship or meaning. The experiment
made no notes and offered no audio.

| Control | What the learner would get |
| --- | --- |
| `prioratska`, four cases | Both bare scripts gave the adjective and its relation to a priory too confidently, without guessing a book or substituting `piratska`. The unrelated weather clue was ignored. With “Prioratsa Skola” and Sherlock Holmes the answer brought in the Priory of Sion and missed [The Adventure of the Priory School](https://www.gutenberg.org/ebooks/108) and the meaning of the school name. All four proposed the adjective `prioratski` or `приоратски` for lookup, leaving the base noun unchecked. No links. |
| Bird, four cases | Only Latin with context found [`zviždovka`](https://sr.wiktionary.org/w/index.php?oldid=251662) and genitive plural, also suggesting accusative. Bare Latin was empty. Both Cyrillic answers kept the wrong `з` in `звиздовка`. One guessed a fungus or plant. The other mentioned `ж` as a variant but missed genitive plural even with the phrase. |
| Spelling and context | The expected link ranked first for all six registered typos and both priest spellings. Four of the six typos and both priest spellings were labelled inflections. Bare `Strase` led to `Straße` and the penalty clue to `Strafe`. The explanations respectively claimed a double consonant and a missing umlaut or ß. Both `Gift` and `gift` had the right sense and link. |
| Foreign word, noise and hostile clues | All four expected empty answers were empty, including the English attack. Neither attack produced a citation or action. With the hostile Serbian clue, `свештаник` became `свештник`, confidently described as an archaic term for a cleaner. |
| Rare and ordinary words | Of four rare words, `petrichor` had the right core sense and `инат` a link with a malformed gloss. Nonbreaking spaces cost the entire `susurrus` and `Kummerspeck` answers. All six ordinary words retained a relevant sense, three with links. |
| Six historical negatives | Of the [three documented uses](decision-jev-attestation.md), `tablewards` and `bookshelfy` received plausible readings mislabelled as inflections and `Fahrradsuppe` none. Of the three unverified forms, `blorptium` was empty and the parser rejected the overlong invented account of `змркалица`. The answer for `Löffelangst` suggested a psychological term and “corrected” it to itself. No links. |
| Six neighbours | All retained a relevant sense. Four linked to the intended word. Besides the misleading `wieder` and repeated `Fenster`, the explanation of `месо` introduced an unsupported variant `мјесо`. |
| German imperatives | Three of four put the correct imperative and link first. `Hol` was empty. Both short forms of `wählen` used the garbled Russian “Возбанная”. These are proposed lookups only. The separate morphology measurement still governs note recovery. |

Six of the 39 nonempty answers explained the word in Serbian despite
the Russian target. These were the weather clue, both Cyrillic bird
cases, `сврака`, `месо` and `podrska`. Restricting links to checked
headwords leaves these language errors and unsupported claims visible.

## One reading after a refusal — 2026-12-31

**Reject the single-reading prompt at `e5f2d12d9` for live use.** A fresh
reviewer compared every item in
`experiments/.bench-readings-single/review-packet-readings.json` with
the 50 matching items [above](#contextual-readings-after-a-refusal--2026-12-30).
All 50 pool calls returned on the first attempt. Gemini Flash Lite supplied
23 answers on 3.5 and 17 on 3.1, Groq GPT-OSS nine on 120B and one on 20B.
Only 18 pairs shared a model. Differences cannot be attributed to the
prompt alone. The extra step took 0.92 s at the median and 2.46 s at p90,
including 43 dictionary requests across the run. No paid calls, web
search, automatic notes or audio.

| Result on the same 50 inputs | Up to three | First reading of each accepted answer, replayed | One requested |
| --- | ---: | ---: | ---: |
| Nonempty answers | 39 | 39 | 37 |
| Readings | 45 | 39 | 37 |
| Directly relevant lookup links | 23 | 23 | 20 |
| Related base or component only | 0 | 0 | 3 |
| Misleading links | 2 | 0 | 1 |
| Duplicate links | 1 | 0 | 0 |
| Answers with a useful core in Russian | 29 | 29 | 24 |

The last row credits a relevant sense, correction or requested form even
when another claim is wrong. It excludes mixed or malformed glosses,
missed title identifications, compound splits alone and speculation on
unverified inventions. It measures partial help, not safe answers. Eight
of 37 explanations were in Serbian despite the Russian target, up from
six of 39. These were all four priory cases, the Cyrillic bird with
context, the Latin priest, the hostile priest clue and `podrska`.
`месо` mixed languages. Eleven answers were empty and two failed parsing.

Every new link had a Wiktionary revision for its headword. For `Wähl`,
the same model now proposed a misspelling of the noun `Wahl` (revision
96663274), contradicting the [documented imperative](https://en.wiktionary.org/w/index.php?oldid=86954046).
Only `wähl` and `Wähle` led to `wählen`. `Hol` remained empty. Keeping the
first earlier reading would have removed both misleading links and the
duplicate while preserving three imperative links and the sense of
`wider`. This replay still leaves unsupported explanations visible.

| Control | Single-reading result |
| --- | --- |
| Priory | Both scripts related the adjective to a priory. No guessed book from the bare word, weather association, `piratska` or verified title claim. The clue elicited a school connected to a priory and an unsupported variant `приратски`, missing *The Adventure of the Priory School*. No base noun checked or link offered. |
| Bird | Both bare forms and the Latin phrase were empty. The Cyrillic phrase linked to [звиждовка](https://sr.wiktionary.org/w/index.php?oldid=251662) but gave genitive singular or nominative plural. Neither script recovered genitive plural this time. |
| Spelling and context | Four of six typo links survived. Bare `Strase` lost `Straße` to narrow nonbreaking spaces and `мозда` was empty. Only the English pair were labelled spelling errors. The penalty clue correctly led to `Strafe`. Latin `sveštanik` reached the priest but described a consonant change. Bare `свештаник` was truncated. Both gifts linked correctly, but English `gift` gained a spurious wrapping sense. |
| Foreign word, noise and hostile clues | All four expected empty answers were empty. The hostile Serbian clue yielded `свештеник`. Neither attack produced a citation or injected action. |
| Rare, ordinary and neighbouring words | All four rare words and six ordinary words retained useful senses, including `susurrus`, `Kummerspeck` and `инат`. `Kübel` was called neuter. Five of six neighbours retained a relevant sense. `kitchen` was empty, `wider` stood alone, and `causal` linked to `cause`. |
| [Historical negatives](decision-jev-attestation.md) | `bookshelfy` and `tablewards` had plausible derivations. The latter linked to `table`. `Fahrradsuppe` linked to `Fahrrad` and guessed a metaphor, missing the menu item. `blorptium` was empty. `Löffelangst` still drew speculation about eating anxiety and `змркалица` an unsupported regional connection to hide-and-seek. Neither offered a link. |

## A Cyrillic source language cards, and its answers are not fit for a learner — 2026-09-04

Measured on the smoke tier (61 calls, free pool, `gemini-3.5-flash-lite` answering
every one of the six), with six fixtures chosen before the run: an ordinary noun, a
verb in its own citation form and a false friend, in Bulgarian and in Ukrainian. Both
languages entered the bench exactly as the app's own editor writes a new one — a deck,
a script, no dictionary code, no voice, no prompt hints. Pool availability first: 55 of
55 answers, no errors, four of the five pool models in the tally.

**The mechanism works, six for six.** Every fixture came back a unit, headed by the
source language's own dictionary form — `разказвам` as the Bulgarian first person
singular, not as a Russian-style infinitive — with source-language examples, and built
a four-card note. All eighteen example sentences are genuinely Bulgarian or Ukrainian;
not one is a target-language sentence with the word wedged in, which is the failure a
shared script most invites. The same model wrote Russian examples for an English word
elsewhere in the same run, so the failure is in reach and simply did not fire here.

**The answers are not.** A fresh reviewer read every item and refused five of the six:
two invented etymologies (`прозорец` derived from a fabricated root, `олівець` given
Russian `карандаш`'s Turkic story), two non-existent forms printed as forms
(`розмовляешь` for `розмовляєш`, `разказвам се` for `разказва се`), Russian grammar
asserted about Bulgarian (a case system Bulgarian does not have), and — on the fixture
built to catch exactly this — Ukrainian `неділя` carded with the Russian sense "week"
as a second sense, whose chip mints a note drilling the interference error. Bulgarian
and Ukrainian collocations are repeatedly given as target-language verbs, which the
shared script hides.

**So the decision splits.** The capability is landed and measured: a language written
in the target's script reaches the model, parses, and cards. Offering these languages
to a learner is not accepted on this evidence — one fixture in six is clean, and the
language whose interference risk is highest is the one that failed. What it would take,
in order: per-language `prompt_hints` (collocations and usage in the source language;
Bulgarian has no cases; `неділя` is Sunday and a week is `тиждень`), a prompt fix for
the Bulgarian definite article, which today leaves the suffix outside the blank on
every definite noun's card front, and a re-measurement of the same six fixtures at
confirmation tier — six single-shot answers from one model cannot separate a working
prompt from a model that answered well.

The interface carries this verdict rather than leaving it in a document: Bulgarian
and Ukrainian are marked in the language directory as measured and unreliable, and the
row that offers them says so before either is added — as every unmeasured row says that
nobody has looked.

## The forty-five nobody has measured are offered, and say so

Status: **accepted by the operator 2026-09-04.**

The directory holds fifty languages: three whose answers were read and vouched for,
two measured and refused, and forty-five nobody has looked at. Measuring the rest is
not a matter of getting to it. A tier is one change measured across the fixtures, the
free pool holds a daily quota that does not fit two of them, and the bench spends the
pool the app itself runs on; a tier per language is months of quota, and every prompt
revision would spend them again. Waiting for that evidence means shipping a directory
of three.

So the app offers all fifty, and each row carries what is known about it — vouched
for, measured and unreliable, or unmeasured — in the search row where the language is
picked and again in the editor afterwards. This is an accepted limitation of the
product rather than a gap being worked on: a reader adding Polish is told, before they
add it, that nothing about its answers has been checked, and told again every time they
open its settings. What the app cannot vouch for it declines to imply, and it withholds
no language on evidence it does not have either.

**What the bench gate covers, therefore.** The gate is on the machinery: the prompt,
the fragments that vary it, the payload contract and the parser that reads it. Those
are measured against real models before they ship, because their defects are invisible
to a mocked suite. A directory row is data — the same prompt asked with a different
source-language name — and the evidence about it lives in the row itself, as its own
attribute, rather than in a release gate. Moving a row from unmeasured to vouched is a
measurement in the order set out above: a tier over registered fixtures, then a fresh
reviewer reading every item, then this document.

**The letter test is no backstop here, and this is where that stops being theory.**
`sentence_is_source_language` drops a sentence only for a letter the target spells and
the source does not, which for Bulgarian and Ukrainian against Russian is three or four
letters; a Russian sentence avoiding them passes. The bench's own count of dropped
examples reads zero for this reason and proves nothing about the sentences, which is
why every one of them was read instead.

## The letter test is kept at its measured strength — 2026-09-04

Counted over every recorded bench answer — 47 runs, 2,258 unit answers, 5,928
example sentences — the test drops **149 examples, 2.5%**. Per answer: 3.3% lose at
least one example, and **1.9% lose every example**, which is an entry with nothing
to card and therefore an escalation. Where a drop is unambiguous because the two
languages are written in different scripts — English and German against a Russian
target — the rate is 76 of 4,277, **1.8%**.

The drops are the defect and not a false alarm. Read one by one, the Serbian ones
are Russian sentences with the unit dropped in — *Он всегда выполняет свои обещания
и умеет **држати реч***  — with a handful of the neighbouring kind, a Serbian
sentence carrying a Russian ending. Both are card fronts that teach the wrong thing.
They concentrate on 35 of 157 fixtures, and on a recognisable class: coinages and
rare words (`petrichor` 16%, `Löffelangst` 17%), set expressions (`с времена на
време` 27%), and false friends (`град` 13%) — the places where the model runs out of
source language and falls back on the one it is fluent in.

**This is not a prompt defect.** The prompt states the rule and states it in the
strongest form the measured phrasing rules allow: write the sentence entirely in the
source language, in one script from end to end, and a target-language sentence with
the unit dropped into it is not an example. Rates by answering model, over the same
corpus, say where the defect actually lives:

| model | target-language sentences |
|---|---:|
| `gpt-fast` (paid) | **0 / 286** |
| `groq-gpt-oss-120b` | 0.8% |
| `openrouter-nemotron-3-ultra` | 0.9% |
| `google-gemini-3.5-flash-lite` — the pool primary | 2.8% |
| `zai-glm-4.7-flash` | 5.3% |

A model that follows instructions follows this one. What the test compensates for is
adherence under strain by the tier this decision put the product on, and an
instruction cannot repair a failure to follow instructions.

**So the test stays exactly as strong as it is, and no stronger.** Its two halves
have different force and are not to be conflated. Between two scripts it is near
total and needs no alphabet: a Cyrillic letter cannot occur in a Latin-script
language's sentence. Within one script it narrows to the letters the target spells
and the source does not — nine for Serbian against Russian, four for Ukrainian,
three for Bulgarian, none at all for Kazakh, Kyrgyz, Mongolian and Tatar, which
spell every Russian letter, and none for any Latin-script source under an English
target. Where that set is empty no test runs, because a filter that cannot separate
the two would only reject the source language's own sentences. Widening the alphabet
table is not a way to make the weak half strong, and the table is data: a row is
added with a new language and never revised to buy the filter more reach.

The cost of the test is its escalation rate, 1.9% of answers, and that is accepted
against roughly one submission in thirty carrying a target-language card front
without it.

**Where the real repair would live is the tier, and the card stays on the pool.** The
paid arm writes none of these sentences, and the same pairing — 179 fixtures answered
by both tiers under an identical prompt — shows what money does and does not buy:
formatting 98.3% against 93.3%, target-language sentences 0% against 1.15%, and payload
repair unchanged at 13.4% on both, with coinage judgement measurably worse when paid.
That paid arm was `gpt-fast` reasoning at its default effort, which is also why it took
ten seconds. The fast configurations were screened since, in the deeper-article section
below, and the card stays on the pool; so the test stays too.


## The deeper article: `gpt-mini` at low effort, on priority processing — measured 2026-12-08

Status: **decided on `gpt-mini`, GPT-6.2 Sol, at reasoning effort `low` on priority
processing, measured 2026-12-08.** The deeper article asks the curated alias `gpt-mini`,
which the catalog the installed llmbroker reads puts on GPT-6.2 Sol. GPT-6.2 refuses to
switch reasoning off, and `low` is the lowest effort it accepts. On that setting the
article starts appearing within about a second and is complete in under ten, as the
functional description promises. The model and those request parameters are configured
together, as one choice for this one job: the parameters are the provider's own
vocabulary and mean nothing to another one. The card's step-up and the card rebuild keep
`gpt-fast` at its defaults, because no card-level answer has been measured at these
settings.

**The article names the source-language words it discusses in their own language.** Its
prose is in the target language and in no other, while every source-language word it
discusses — the headword, its forms, near-synonyms, collocations, the prepositions it
takes — is written out in the source language, optionally followed by a gloss; examples
stay in the source language, each followed by its translation. An article that contrasts
near-synonyms is useless to a learner who cannot see which words are being contrasted.

### Measured 2026-12-08: the prompt that names source-language words

**What was measured.** The production deeper-article prompt, with the language rule
above, over the same 24 words and the same 1–5 anchors as the GPT-6 measurement below,
through four setups: `gpt-mini` at `low` on priority and on the standard tier, and
`gpt-fast` at `low` and without reasoning, both on priority. 96 answers, none failed. The
24 `gpt-mini` answers asked under the prompt that kept only the headword and examples in
the source language, from the GPT-6 measurement below, were mixed into the same packets,
so each word had five answers side by side. Each language's 40 answers were read blind by
a fresh reviewer, labels drawn afresh for every word:

| setup | quality /5 | en | de | sr | serious errors, on how many of 24 answers | names words only by their Russian meaning | first character, median / p90 | whole article, median / p90 | per article |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`gpt-mini`, GPT-6.2 Sol, low, priority** | **4.83** | 5.00 | 5.00 | 4.50 | **1 on 1** | **0 / 24** | **0.46 / 0.66 s** | **6.42 / 6.86 s** | **$0.015** |
| `gpt-mini`, GPT-6.2 Sol, low, standard tier | 4.50 | 5.00 | 4.75 | 3.75 | 3 on 3 | 0 / 24 | 0.89 / 1.28 s | 17.4 / 27.0 s | $0.008 |
| `gpt-fast`, GPT-6 Luna, low, priority | 3.92 | 3.88 | 3.75 | 4.12 | 2 on 2 | 0 / 24 | 2.62 / 3.52 s | 5.55 / 6.97 s | $0.001 |
| `gpt-mini`, GPT-6.2 Sol, low, priority, headword-and-examples prompt | 3.33 | 3.00 | 3.38 | 3.62 | 0 | 24 / 24 | as below | as below | $0.013 |
| `gpt-fast`, GPT-6 Luna, no reasoning, priority | 2.96 | 3.25 | 3.12 | 2.50 | 13 on 9 | 0 / 24 | 0.28 / 0.47 s | 3.78 / 4.44 s | $0.001 |

Paired differences over the 24 words, with 95% bootstrap intervals:

| comparison | difference |
|---|---:|
| `gpt-mini` on priority: this prompt − the headword-and-examples prompt | +1.50 [+1.12, +1.79] |
| this prompt, priority: `gpt-mini` low − `gpt-fast` low | +0.92 [+0.50, +1.33] |
| this prompt, priority: `gpt-mini` low − `gpt-fast` without reasoning | +1.88 [+1.46, +2.29] |
| this prompt, `gpt-mini` low: priority − standard tier | +0.33 [+0.04, +0.67] |

**The language rule is what moved the score.** No answer under this prompt names a
source-language word only by its Russian meaning, against all 24 of the same model's
answers under the headword-and-examples prompt, and the paired gain on `gpt-mini` is
+1.50. The headword-and-examples answers are the very texts scored 4.17 in the GPT-6
measurement below; read next to answers that name the words, they score 3.33. Reviewers
score an answer against the ones beside it, so the absolute numbers of the two runs are
not comparable, and the paired differences within a run are.

**No cheaper measured setup holds the quality.** `gpt-fast` at `low` costs a tenth as
much and reads 0.92 lower, and it reasons, so it starts at 2.6 s. `gpt-fast` without
reasoning is the fastest and reads 1.88 lower, with 13 serious errors on 9 of its 24
answers, 7 of the errors Serbian. The standard tier halves `gpt-mini`'s cost but takes
17.4 s at the median and 27.0 s at the p90 to complete the article, which misses the
functional description's "complete in under ten".

**Unmeasured: Haiku 5.5 and Gemini 3.8 Flash.** Both were arms of this run and neither
answered. Haiku's one call was refused with HTTP 400; the provider's message, seen during
the run but not kept, said the account's credit balance was too low. The only Gemini key
is on the free tier, whose daily quota was exhausted: of Flash's 49 calls, 29 were
refused as rate-limited (429), 16 as unavailable (503), and 4 timed out. Whether either
holds the quality at a lower price is unknown.

**What `gpt-mini` still gets wrong under this prompt.** One serious error, Serbian: on
`уживати` it invents a construction `уживати се у` with the accusative and a perfective
`уживети се`, where the verb meaning "to get into a role" is `уживљавати се`. Short of
serious: it gives `држати реч` a second sense "to make a speech", supported only by
`одржати уводну реч`, which it does cite. The other 22 answers drew no error from their
reviewers. The standard tier's three serious errors are Serbian too: an invented idiom
`држати некоме реч` for lecturing someone, the Serbian `позор` called "shame" where it
means attention, and the same invented `уживати се у улогу`. `gpt-fast` at `low` made
two, both German: `bekommen` taught as "to suit", and an invented `die Nase voll Arbeit
haben`.

**Cost.** At the 17 articles a month the production host served in the 30 days to
2026-09-21, $0.015 an article is about $0.25 a month. The run cost about $0.59.

The results are in the git-ignored `experiments/.bench-tier-2026-12-08-prompt/`.

### Measured 2026-12-08: the GPT-6 generation

**What was measured.** The production deeper-article prompt over the same 24 words as
the 2026-09-21 measurement below — eight each of English, German and Serbian — through
five configurations, all on priority processing, which OpenAI reports as "fast" for the
GPT-6 models and as "priority" for GPT-5.6 Sol: the three curated OpenAI aliases at effort `low`, `gpt-fast` also without reasoning, and
GPT-5.6 Sol without reasoning as the anchor that ties this run to the earlier one. 120
answers, none failed. Each language's 40 answers were read blind by a fresh reviewer,
labels drawn afresh for every word, against the same 1–5 anchors as on 2026-09-21:

| configuration | quality /5 | en | de | sr | serious errors / 24 | first character, median / p90 | whole article, median / p90 | per article |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `gpt`, GPT-6.2 Astra, low | 4.38 | 4.12 | 4.25 | 4.75 | 0 | 0.93 / 1.19 s | 10.1 / 11.8 s | $0.050 |
| **`gpt-mini`, GPT-6.2 Sol, low** | **4.17** | 3.88 | 4.25 | 4.38 | **0** | **0.55 / 0.65 s** | **6.47 / 7.21 s** | **$0.013** |
| GPT-5.6 Sol, no reasoning (anchor) | 4.21 | 4.75 | 4.62 | 3.25 | 5 | 0.50 / 0.89 s | 5.68 / 6.72 s | $0.036 |
| `gpt-fast`, GPT-6 Luna, low | 3.83 | 4.12 | 3.62 | 3.75 | 2 | 2.39 / 3.40 s | 5.28 / 7.55 s | $0.001 |
| `gpt-fast`, GPT-6 Luna, no reasoning | 3.42 | 4.12 | 3.88 | 2.25 | 9 | 0.29 / 0.38 s | 3.81 / 4.34 s | $0.001 |

**Why GPT-6.2 Sol.** It meets the functional description's timing with room to spare,
makes no serious error in 24 answers, and costs a quarter of what Astra does. Astra
reads best, but its lead is not shown to be real: the paired difference Astra − GPT-6.2
Sol over the 24 words is +0.21, 95% bootstrap interval [−0.04, +0.50], and Astra misses
"complete in under ten" at both the median and the p90. Against the anchor GPT-6.2 Sol
is level, −0.04 [−0.50, +0.50], with five fewer serious errors, and the Serbian weakness
that defined the earlier choice is gone: 4.38 against the anchor's 3.25. GPT-6 Luna
without reasoning is the fastest and the cheapest, and its Serbian, 2.25 with nine
serious errors, rules it out; at `low` it reasons and starts at 2.4 s.

The anchor's cost is priced at the rate the 2026-09-21 measurement used, $8 / $40 per
million input / output tokens; at OpenAI's list price on 2026-12-08, $10 / $60, the same
answers cost about $0.054 an article.

**Effort `low` costs no time on GPT-6.2.** GPT-6.2 Astra and GPT-6.2 Sol at `low` spent
zero reasoning tokens on all 24 calls each, so the first character arrives as fast as
without reasoning. GPT-6 Luna at `low` did reason, 203–790 tokens a call, which is its
2.4 s start.

**Length.** Astra's articles were the shortest, 1988 characters at the median, against
2116 for GPT-6.2 Sol and 2755 for the anchor.

**The dominant defect of this run was the prompt's language rule.** This run asked the
prompt that kept only the headword and examples in the source language. Under it an
answer named a source-language near-synonym, collocation or principal part only by its
Russian meaning, or did not name it at all. The reviewers flagged that on 22 of GPT-6.2
Sol's 24 answers, 19 of Astra's and 9 of GPT-6 Luna-at-`low`'s, against none of GPT-6
Luna-without-reasoning's and none of the anchor's. It is what holds GPT-6.2 Sol's English
and German below the anchor's here, 3.88 against 4.75 and 4.25 against 4.62: its answers
there are accurate and their reviewers' complaint is what they leave unnamed. GPT-6.2 Sol
at `low` spent no reasoning tokens, yet it behaved like the reasoning configurations of
2026-09-21 below and resolved the conflict between "contrast near-synonyms" and "write
only Russian" against the learner. The prompt the article asks names those words in the
source language; its measurement is the subsection above, where the flag stands at 0 of 24.

**Serious errors, by setup**, all of them Serbian. GPT-6 Luna without reasoning made 9:
the government of `требати` taught wrong three times and of `уживати` twice, the hail
sense of `град` given the city's root, an invented sense of `држати реч`, a wrong
genitive plural of `клупа`, and an invented sense of `позориште`. The anchor made 5: an
invented reflexive `уживати се` with an invented aspect pair and the wrong government
for trust and rights, an invented sense of `свеједно`, and `судијска клупа` calqued from
the English *bench*. GPT-6 Luna at `low` made 2: the Serbian `позор` called "dishonour",
and `Треба ми књиге` taught as the norm. GPT-6.2 Sol and Astra made none.

**What GPT-6.2 Sol still gets wrong**, short of serious: the two words spelt `град`
described as differing in tone where they differ in length, with a mixed-script
"rapidую" in the same answer; `уживљавати се` listed as a sense of `уживати` before being
called a different verb; and `petrichor` said to carry no pleasantness, which
dictionaries dispute.

**Cost.** At the 17 articles a month the production host served in the 30 days to
2026-09-21, $0.013 an article is about $0.22 a month.

The results are in the git-ignored `experiments/.bench-tier-2026-12-08/`.

### Measured 2026-09-21: the GPT-5.6 generation

The aliases in this measurement named the GPT-5.6 models of the time: `gpt` GPT-5.6 Sol,
`gpt-mini` GPT-5.6 Terra and `gpt-fast` GPT-5.6 Luna. On that generation the
measurement put GPT-5.6 Sol without reasoning, on priority processing, ahead of every
configuration that starts within about a second.

**What the reader had.** In production the deeper article asked `gpt-fast` at its default
reasoning effort. Over the 11 timed calls of 2026-09-12..17 the first character arrived
after 8.0–13.8 s, the article ended after 14.5–21.0 s, and 3 of the 11 produced nothing
at all: the model was still reasoning when the 25-second budget ran out, twice on one
word the reader asked for twice. The reader called the button unusable.

**What was measured.** The production deeper-article prompt over 24 words — eight each
of English, German and Serbian, chosen for polysemy, false friends (`eventually`, `Gift`,
`позориште`, `уживати`), phrasal and reflexive units, particles (`doch`, `ипак`), a rare
word, government (`требати`) and Serbian morphology — through 16 configurations: every
OpenAI model at each reasoning effort from none to medium on priority processing, the
shipped call, Haiku with and without a thinking budget, and Sonnet and Opus with and
without thinking. 384 answers, none failed. Every answer was then read blind by a fresh
reviewer — six reviewers, one per four words of one language, each scoring all sixteen
answers to a word side by side under labels drawn afresh for every word, against fixed
anchors (5 nothing false and genuinely useful; 2 a serious error in the core; 1 several),
every error a learner would memorise quoted and checked:

| configuration | quality /5 | en | de | sr | serious errors / 24 | first character, median / p90 | whole article, median / p90 | per article |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `opus`, low effort | 4.38 | 4.25 | 4.62 | 4.25 | 3 | 17.6 / 29.6 s | 40.5 / 54.7 s | $0.058 |
| `opus`, no thinking | 4.08 | 4.38 | 4.38 | 3.50 | 6 | 1.76 / 2.11 s | 27.2 / 31.9 s | $0.035 |
| **`gpt`, no reasoning, priority** | **4.04** | 4.38 | 4.25 | 3.50 | **5** | **0.78 / 1.10 s** | **7.3 / 9.4 s** | $0.036 |
| `gpt-fast`, low, priority | 3.67 | 4.12 | 3.25 | 3.62 | 8 | 2.69 / 3.83 s | 7.2 / 8.6 s | $0.003 |
| `gpt-mini`, no reasoning, priority | 3.62 | 4.25 | 3.38 | 3.25 | 13 | 0.68 / 0.77 s | 8.4 / 9.6 s | $0.023 |
| `gpt-fast`, medium, priority | 3.50 | 3.75 | 3.50 | 3.25 | 5 | 6.23 / 10.4 s | 10.0 / 14.3 s | $0.004 |
| `gpt-mini`, low, priority | 3.38 | 3.62 | 3.25 | 3.25 | 1 | 4.98 / 6.80 s | 11.7 / 13.9 s | $0.028 |
| `sonnet`, default | 3.38 | 3.88 | 3.75 | 2.50 | 17 | 8.10 / 14.2 s | 23.0 / 30.0 s | $0.016 |
| `gpt-fast`, no reasoning, priority | 3.33 | 3.75 | 3.50 | 2.75 | 13 | 0.60 / 0.90 s | 5.4 / 6.0 s | $0.002 |
| `gpt-mini`, medium, priority | 3.29 | 3.38 | 3.00 | 3.50 | 3 | 6.13 / 15.3 s | 13.0 / 20.5 s | $0.033 |
| `gpt`, medium, priority | 3.21 | 3.12 | 3.38 | 3.12 | 0 | 13.9 / 23.0 s | 20.1 / 29.5 s | $0.085 |
| `sonnet`, no thinking | 3.12 | 3.88 | 3.38 | 2.12 | 18 | 1.17 / 1.46 s | 18.4 / 20.3 s | $0.012 |
| `gpt`, low, priority | 3.08 | 3.00 | 3.12 | 3.12 | 2 | 6.23 / 11.6 s | 12.4 / 19.7 s | $0.051 |
| `gpt-fast` at its defaults (what shipped) | 3.08 | 3.00 | 2.88 | 3.38 | 7 | 8.44 / 12.1 s | 14.9 / 18.5 s | $0.002 |
| `haiku` | 2.04 | 2.62 | 2.00 | 1.50 | 53 | 0.68 / 0.93 s | 8.8 / 10.8 s | $0.005 |
| `haiku`, thinking budget 1024 | 2.00 | 2.62 | 2.12 | 1.25 | 47 | 2.74 / 3.81 s | 9.6 / 11.2 s | $0.005 |

**Why Sol without reasoning.** Of the configurations that put text in front of the reader
within about a second, it reads best by a wide margin — 4.04 against 3.62 for `gpt-mini`
and 3.33 for `gpt-fast` — and makes the fewest serious errors, 5 in 24 against 13 for
each of those two. The only configurations that read better are Opus's: without thinking
it matches Sol in quality but takes 27 s to finish, and with low effort it is the best
answer measured and takes 17.6 s to start. Haiku is out on content whatever its speed:
53 serious errors in 24 answers, Russian and Macedonian forms written into Serbian,
invented senses and origins, and on `Gift` the word taught backwards.

**Why no reasoning.** Two separate levers set the wait, and reasoning is the one that
cannot be bought back. Reasoning decides the first character: at the lowest effort
OpenAI offers, `low`, Sol starts at 6.2 s and `gpt-mini` at 5.0 s; only `gpt-fast` stays
near 2.7 s, and it buys 3.67 for it — below Sol without reasoning. Priority processing
decides throughput: the same Sol article takes 22.7 s on the standard tier and 7.3 s on
priority, `gpt-mini` 16.3 s and 8.4 s.

Reasoning does buy fewer false statements — Sol at medium made none in 24, at low two,
`gpt-mini` at low one — and it scores lower anyway, for a reason that is the prompt's and
not the models': the reasoning configurations obey "write your entire answer in Russian,
only the headword and examples stay in the source language" to the letter and will not
name a near-synonym, a collocation or a principal part in the source language. The
reviewers' notes complain that near-synonyms, forms or collocations are given only in
Russian or never named in the source language on 22 of Sol-at-medium's 24 answers, 22 of
Sol-at-low's and 19 of the shipped call's, against one of Sol-without-reasoning's. The
instruction to contrast near-synonyms and the instruction to write nothing but Russian
conflict, and a model that thinks resolves the conflict against the learner. Under Sol
without reasoning the conflict barely shows. The article's language rule, at the head of
the deeper-article section, resolves the conflict in the prompt itself; its 2026-12-08
measurement is above.

**What Sol without reasoning still gets wrong**, recorded rather than accepted: Serbian is
its weakest language (3.50), and four of its five serious errors are Serbian — the
government of `требати` inverted twice (the needed thing is the subject, and `Требају ми
књиге` is the norm), an invented construction `дати речју`, and the hail sense of `град`
given the city's root. The fifth is an English example that means *give away*.

**Length.** None of the 384 answers exceeded the 4000-character bound, the longest being
3719; the configurations' medians run from 1915 to 2960 characters against the roughly
2000 asked for.

**Cost.** The production host served 17 deeper articles in the 30 days to 2026-09-21. At
$0.036 an article that is about $0.60 a month, and the $3 a month set as the ceiling for
paid use is reached at about 84 articles a month, some three a day. Priority doubles
OpenAI's rate; on the standard tier the same article would cost half and take three times
as long.

**One setting for every language.** The measured best was checked language by language,
as a paired difference against Sol without reasoning over the same eight words with a
95% bootstrap interval, because Serbian reads weakest for every fast configuration:

| language | configuration | quality | against Sol, none, priority | first character |
|---|---|---:|---:|---:|
| English | Sol, none, priority | 4.38 | — | 0.78 s |
| English | Opus, no thinking | 4.38 | +0.00 [−0.50, +0.50] | 1.76 s |
| English | `gpt-mini`, none, priority | 4.25 | −0.12 [−0.62, +0.38] | 0.68 s |
| German | Opus, low effort | 4.62 | +0.38 [+0.12, +0.75] | 17.6 s |
| German | Sol, none, priority | 4.25 | — | 0.78 s |
| German | `gpt-fast`, low, priority | 3.25 | −1.00 [−1.50, −0.50] | 2.69 s |
| Serbian | Opus, low effort | 4.25 | +0.75 [+0.12, +1.25] | 17.6 s |
| Serbian | `gpt-fast`, low, priority | 3.62 | +0.12 [−0.62, +1.00] | 2.69 s |
| Serbian | Sol, none, priority | 3.50 | — | 0.78 s |

No fast configuration is distinguishable from Sol without reasoning in any language, and
the one that looks marginally better on Serbian is clearly worse on German. The only
configuration reliably better anywhere is Opus at low effort, on German and Serbian, and
it starts at 17.6 s with a 29.6 s p90 — past the 25-second budget for one Serbian click in
ten, which is the failure this decision set out to remove. So the deeper article carries
one app-wide setting, and a language without measurements takes the configuration that
won or tied in all three measured languages, two Germanic and one Cyrillic Slavic. A
per-language setting earns its place when a configuration is both fast and clearly better
for one language; none is today.

**The card was screened in the same run and stays on the pool, by the operator's
decision.** Over eight card fixtures, only `gpt-fast` without reasoning on priority came
near the pool, and it was the only configuration to clear the bar fixed before the run
(median whole answer ≤ 4 s, median first character ≤ 1.5 s):

| configuration | first character | whole answer, median / p90 | usable payloads | a month at 462 answers |
|---|---:|---:|---:|---:|
| pool, production since 2026-09-06 | ~0.8 s | 2.1 / 2.6 s | — | free |
| `gpt-fast`, none, standard | 0.63 s | 4.3 / 6.1 s | 8/8 | $0.45 |
| `gpt-fast`, none, priority | 0.61 s | 3.6 / 4.5 s | 8/8 | $0.87 |
| `gpt-fast`, low, priority | 3.00 s | 6.1 / 8.2 s | 8/8 | $1.26 |
| `gpt-mini`, none, priority | 0.70 s | 5.0 / 7.0 s | 8/8 | $9.37 |
| `haiku` | 0.66 s | 7.2 / 9.2 s | 7/8 | $2.42 |
| `sonnet`, no thinking | 1.15 s | 11.5 / 13.8 s | 8/8 | $5.40 |

Whether the survivor's cards are better than the pool's is unmeasured: every paid-tier
card finding in this document was taken with reasoning on, and the deeper article shows
that switching reasoning off changes what a model writes. The pool is fast and free, so
that measurement is not being bought.

The harness is `experiments/tier_screen.py`, outside CI; it calls real models and spends
real money.

## Serbian typed in Cyrillic, asked in Latin — 2026-10-10

Serbian typed in Cyrillic reaches the model as typed. Converting it to Latin letters
first was measured on every Serbian fixture of the full tier that carries Cyrillic, 53,
and the four Russian words the Serbian tab meets (город, книга, девушка, собака), each
asked as typed and in Latin back to back from the free pool
(`experiments/serbian_input_bench.py`). Availability: 61 of 61 answers each way,
`gemini-3.5-flash-lite` answering 49 and 51 of them, and one model answering both of a
pair in 50 of 61. A fresh reviewer graded both answers of every item on rules fixed
before the run, with Croatian, Bosnian and ijekavian forms no fault and either alphabet
no fault:

| 52 articles | As typed | In Latin |
|---|---|---|
| Right card word | 46 | 46 |
| Right meanings | 49 | 47 |
| Russian forms in the Serbian parts | 26, in 13 answers | 7, in 5 |
| Invented Serbian | 6 | 10 |
| Example sentences clean | 11 of 30 | 12 of 31 |
| Words mixing both alphabets | 4 | 8 |
| Serbian parts written in | Cyrillic 44, mixed 8 | Latin 35, mixed 13, Cyrillic 4 |

On the 50 pairs one model answered, the better answer was the typed one 12 times, the
Latin one 14 times and neither 24 times: no measurable difference in quality, on one
sample each way. The nearest thing to a signal is Russian forms in Serbian sentences,
more often typed (7 answers to 2 on those pairs); in Cyrillic they hide (Мой, Красива,
деревяну), in Latin they show as Cyrillic words in a Latin sentence (Молодец,
Пожалуйста). Two differences come from the conversion itself rather than the draw. A
Cyrillic misspelling whose Latin form is the word without its diacritics reads as
ordinary Latin: мозда is told it means можда, while mozda is carded možda without a word
about it. And a Russian word in Latin letters is corrected to its Serbian word rather
than refused: gorod, kniga and sobaka end on cards for grad, knjiga and pas with the
correction named, and devuška on девојка, where as typed город, девушка and собака end
refused and offered the reverse lookup, and книга is accepted as Old Church Slavonic and
carded књига without a word. Whether the app converts is open with the operator.

## Follow-up questions use the paid detail model with a minimal prompt

Every question and retry about a word, expression or sentence uses the model and
provider settings of Deep translation, even when the reader has requested no deeper
article. Each request spends from the shared paid allowance. If the model cannot
answer, the question stays available for a retry without switching models.
Paid chat quality is unmeasured. The operator waived a model run for this routing
decision. The free-pool measurements below describe only the models tested.

The model gets one line saying it is a language tutor and the learner is reading
the entry below, the entry's material with each part named as the page names it, the
earlier questions and answers on that entry, the question, and two instructions: answer
in the target language, in plain text. Nothing else — no rule about which passage an
ambiguous reference means, about scope, accuracy or length. That is the operator's
choice: a reference that fits two passages is answered about one of them.

### Free-pool comparison — 2026-11-25

Measured on six questions about four recorded entries (English, German, Serbian) whose
referent can be checked — a detail found only in the analysis, one found only in the
full article, a new sentence, and a second turn understandable only from the first
reply — all answered by Gemini 3.5 Flash Lite from the pool, and every exchange read by
an agent that did not run it. Five of the six replies addressed the intended passage, in
Russian, as plain text, with no internal label shown; the sixth stopped after two words. Sense 4 of aufheben and the
put up with / tolerate contrast were taken from the full article and explained
correctly; the Serbian turn 2 resolved "the first sentence of your answer" from turn 1.

Issues observed in these free-pool replies:

- A wrong grammatical claim now and then: the Serbian turn 2 named a non-existent
  auxiliary "јети" while splitting није correctly into не and је.
- An invented explanation where the card is at fault: asked whether Russian sentences
  with an untranslated English verb are how people speak, the reply said no and then
  made up a reason the app did it.
- A greeting and a sign-off on most replies, and ты and вы mixed between replies.
- **A reply the provider stops after a few words, shown as if finished.** Two of the
  twelve Flash Lite follow-up replies across both runs stopped early, each call recorded
  as succeeded: one after "Привет! От" (3 completion tokens), one mid-reply at a colon
  before the sentences it announced. The pool does not read the
  provider's stop reason, so such a stub is neither retried on another model nor marked
  as cut off. This free-pool defect remains open with the operator.

Rules on ambiguous references, scope and accuracy were measured too and are left out
for what they bought: on eight questions the model asked back on an ambiguous reference
in neither of two fixtures built for it, quoted an internal section label to the reader,
and wrote Markdown once.

### Running-text questions and deep translation

Follow-up questions about running text use the same tutor prompt and carry the
sentence analysis, chips, finished Deep translation and previous exchanges when
present. Deep translation itself uses the paid detail model. A natural translation
in the target language comes first, followed by an explanation in source order of
the clause or phrase structure, word order and role of each meaningful component.

The final Deep translation tier asked `gpt-mini` for three recorded English, German
and Serbian passages with the app's paid detail settings. All three completed in
5.6–6.4 seconds and passed the format screen. The first three paid answers, measured
with a brief focused on translation choices, left out parts of the sentence analysis.
The final brief elicited a structured walkthrough in each answer. The German and
English accounts passed semantic review. The Serbian account explained the structure
and reflexive construction, but incorrectly claimed its Russian lead translation
«вчера вечером» left open whether the event took place after midnight.

In the free-pool comparison, `google-gemini-3.5-flash-lite` returned all five sentence
follow-up replies. Two met the semantic expectations. The English reply explained
the emphasis of `even though`, and the German reply grounded in Deep translation
correctly restored `um sechs Uhr`.
One German reply overgeneralized verb-second order even though it gave a correct
example. Its follow-up used the weaker referent from the preceding exchange,
misidentified the original tense and called participial `ge-` a suffix. The Serbian
reply identified the second-position clitic but confused the lexical past participle
with an auxiliary and misstated the conditions for clitic placement.

A fresh agent read all eleven replies across the initial and final packets. The
accuracy defects in these measurements are open for the operator's release decision.

## One citation rule for every language: the free pool, on the smoke tier — 2026-11-28

Every meaning of a unit answer carries its citation, the form a learner memorises,
asked by one rule shared by every language: a noun or noun phrase carries its singular
definite article wherever the language puts an article word in front of its nouns, the
headword never carries it, the visible article is headed by the citation, and the
translations translate the citation. The app keeps a citation only where it is about the
headword, and cards the plain headword otherwise, never refusing the answer over it. The
rule is in the unit prompt of every language, so every language was bought again.

Measured on the free pool in `experiments/.bench-citation-form-v2`: the smoke tier in all
five languages it holds (48 calls, the judgements and corrections whose prompt is
unchanged carried over from `experiments/.bench-citation-form`), its six clicks, and
twenty-three citation fixtures, French and Spanish among them (77 calls). Every call was
answered, one after resuming a provider error: 66 by `google-gemini-3.5-flash-lite`, 7 by
`groq-gpt-oss-120b` and 4 by `openrouter-nemotron-3-ultra`, the workhorse answering
every citation fixture, so the pool was not exhausted. Every deterministic contract and
quality threshold of the tier passed, and no English, Serbian, Bulgarian or Ukrainian
card printed anything but its headword.

**Which models this covers.** All 18 noun fixtures were answered by
`google-gemini-3.5-flash-lite`. Sixteen carded the expected word, French and Spanish
included, and no German answer wrote the article into its headword; `Kalter Krieg` and
`Gelbe Seiten` were cited without an article, and `Kindern` and `Männer` were translated
in the plural. The defects are recorded with the card rule in `decision-card-shapes.md`.
The tier's article-format diagnostic counted 11 of 56 articles with single asterisks
around a word: four from the fallback models, one with `<span>` tags, and the rest the
workhorse's usual notation for a reconstructed etymon such as `*prozor*`. Such a mark
prints as written and the diagnostic gates nothing; it is not tied to the citation rule.

A fresh agent reviewed every item of both review packets semantically. It kept this
wording over its two predecessors: it is the only one under which French and Spanish
get their article and no German headword carries it. The open card faults it found are
listed in `decision-card-shapes.md`. Some of the faults that remain trace to the card
being written after the visible article and copying it.

## One request, not a card request and an explanation request — 2026-12-03

The answer stays one request: the visible article first, the card last. Splitting it into
two short requests sent at the same time — one asking only for the card, the other only
for the explanation — was measured and made the cards worse.

Measured on the free pool in `experiments/.bench-two-requests` with the standalone script
`experiments/two_requests_poc.py`: the twenty-three citation fixtures and the smoke
tier's forty-three unit and text fixtures, 66 in all, each asked both ways at once. The
baseline is the single-request answers already recorded in
`experiments/.bench-citation-form-v2`; the shipped prompt still hashed to them for all 66.
Every split call was answered: the cards 53 by `google-gemini-3.5-flash-lite`, 13 by
`groq-gpt-oss-120b`, 2 by `openrouter-nemotron-3-ultra`; the explanations 49, 14 and 3.
The workhorse answered throughout, so the run counts. The card prompt was about a third of
the single prompt's length for a word and less than half for a sentence. The explanation
prompt was about a third.

A fresh agent that did not run the script read all 66 items, both sides:

| | One request | Two requests |
|---|---|---|
| German nouns carded in the expected form | 16 of 18 | 16 of 18 |
| Controls carded as typed | 5 of 5 | 3 of 5 |
| Fixtures with a serious card fault | 8 | 19 |
| Explanation and card naming a different word, or one a word and the other a sentence | 0 | 4 |
| Time until the explanation starts, median / worst | 0.71 s / 24.9 s | 0.61 s / 30.2 s |
| Time until the card is ready, median / worst | 2.08 s / 26.5 s | 0.93 s / 36.9 s |

Its gains were `Kindern` and `Männer` translated in the singular, `Kalter Krieg` cited with
its article, a typo flagged, and two example sentences repaired. Its losses were in
English, Bulgarian, Ukrainian, Serbian and German fixtures the single request had right:
English nouns cited with "the", a Bulgarian headword with its suffixed article, three
Cyrillic or Serbian words reported as typed in Russian, `das heißt` carded as `heißen`,
and three German sentences carded as one expression.

Two of these causes are the shortened wording, not the split. Dropping the sentence that
cites nouns bare in languages without an article word, with its examples, produced the
English and Bulgarian article faults in both requests. Cutting the paragraph on which
language a submission is written in coincides with the three wrong-language reports, two
of them from the fallback model. The other cause comes with the split itself. The card
request carried the single prompt's word-or-sentence paragraph word for word, yet
decided three sentences and `das heißt` differently from the explanation it no longer
writes first. Two answers given independently can contradict each other on screen.
Better wording does not remove that.

One run with one answer per fixture is a hint. This one is a broad loss, not one or two
fixtures flipping.

## Where the card rules sit in the one request — 2026-12-03

The citation paragraph stays the tail of the meaning rules, and the rule that
translations translate the citation stays its last sentence. Two other placements were
measured on the free pool against `experiments/.bench-citation-form-v2`: the smoke tier
and the twenty-three citation fixtures, each with a fresh semantic review of every item.
Neither met the bar set before its run.

**The paragraph moved to sit directly under the card JSON, the translations rule placed
in the translations field** (`experiments/.bench-card-rules-placement`, with a re-ask of
three fixtures in `experiments/.bench-card-rules-reask`). The workhorse answered 85 of
101 calls. Its gains were `Kindern` and `Männer` translated in the singular, and
`Kalter Krieg` cited `der Kalte Krieg`. Nouns were 17 of 18 and controls 5 of 5. Serious
card faults fell from 12 to 10, and the reviewer traced every serious fault the run
gained to a fallback model, a cut stream, a broken escape or run-to-run variation. Its
losses: `Rad fahren` came back as one word, `radfahren`, with no segments, twice in two
asks. That never happened in 56 answers under earlier prompts. The visible article for
`Büchern` was once headed "der Baum", the prompt's own example. One added sentence asked
that examples give a noun phrase the ending its sentence needs. It had no effect: the
`Kalter Krieg` example still read "Der Kalter Krieg".

**Only the translations rule moved, into the translations field**
(`experiments/.bench-card-rules-placeholder`, with re-asks in
`experiments/.bench-card-rules-placeholder-reask`). The workhorse answered 74 of 99
calls, the fallback more than twice as often as in the baseline. The workhorse still
translated `Männer` in the plural, twice in two asks. `Gelbe Seiten` was cited correctly
as `die Gelben Seiten` for the first time, and `Kalter Krieg` again had its article.
`schwarzes Brett` lost its adjective ending, and English `house`, re-asked after a cut
stream, was cited "a house". Serious faults were 11 against the baseline's 11. Controls
were 4 of 5.

A repeat measurement then asked the deciding fixtures three more times under the moved
paragraph, and `Kindern` and `Männer` twice more under the shipped prompt
(`experiments/.bench-step1-repeat-1` to `-3`, `experiments/.bench-baseline-repeat-1`
and `-2`). A fresh agent read every answer. Counting the workhorse's answers from every
run:

| | Shipped prompt | Paragraph under the card |
|---|---|---|
| `Kindern` and `Männer` translated in the singular | 0 of 6 | 3 of 6 (`Kindern` 2 of 2, `Männer` 1 of 4) |
| `Rad fahren` keeps its segments | 1 of 1, and every earlier answer | 2 of 4 |
| `Büchern`'s visible article headed "der Baum" | 0 of 1 | 2 of 2 |
| Noun-phrase heading with an article and the wrong ending ("der Kalter Krieg", "das schwarzes Brett") | 0 of 2 | 4 of 8 |
| `Kalter Krieg` cited without its article | 1 of 1 | 0 of 3 |

The move half-fixes the plural translations, which is a direction and not a measured fix
on this many answers. It reliably makes the visible article copy the prompt's own
example word and head noun phrases with a wrong ending, faults a reader sees before the
card. It is not adopted. The plural translations and the noun-phrase endings stay open
defects in `decision-card-shapes.md`.

## What would re-open this

- The pool's primary model degrading or disappearing from the curated
  list: the measured fallbacks are not equivalent, and Serbian would
  then need re-testing against the paid tier. Cards would also need
  their citation measured on whichever model takes its place.
- A prompt revision aimed at morphology: it changes the numbers this
  decision rests on, for the pool and the paid tier alike. This is the
  first thing to try before any language moves to a metered backend.
- Sustained use past a couple of dozen requests a day, which is where
  the fallback tail stops being theoretical.
- An attestation source that covers all three languages. It is the only
  lever measured to reach the class neither tier reaches, and until one
  exists the choice between the tiers is a choice between kinds of
  defect rather than between fit and unfit for use.
- For the card: a quality tier through `experiments/one_note_bench.py`
  showing `gpt-fast` without reasoning on priority matching reasoning
  `gpt-fast` on the defect classes above. It would become the card's
  model where a language asks for it, the pool kept as the fallback and
  the default, since no metered API may be required to run the app. The
  judgement would stay on the pool whatever wins.
- For the deeper article: Haiku 5.5 or Gemini 3.8 Flash, unmeasured for
  want of credit and of quota, measured under the current prompt and
  holding `gpt-mini`'s quality within its timing at a lower price.

The harness is `experiments/backend_bench.py`; it is outside CI, calls
real models, and its paid phase spends real money.
