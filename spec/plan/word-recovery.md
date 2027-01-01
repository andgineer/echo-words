# Help the learner find a word after a refusal

**Open · both contextual prompts rejected for live use.** The
[independent comparison](../decision-llm-backend.md#one-reading-after-a-refusal--2026-12-31)
found misleading links and unsupported explanations. Dictionary choices
are available after a refusal. Automatic morphology rescue remains
experimental after the [fresh review](../decision-llm-backend.md#dictionary-confirmation-of-refused-forms--2026-12-30).
The live refusal rule and production prompts remain unchanged. Fuzzy dictionary
choices and Wikipedia full-text matches share a ranking. A manual web
search link offers another lead without requiring a formal lemma.
Contextual readings remain isolated from live requests.

A learner may know only what a word sounded like. Give them a way to find it
inside Echo Words. Recover a documented inflection, offer likely spellings as
links, or explain possible meanings with evidence and optional context. A
refusal to make a note must still leave a useful next action.

## Starting point and decision boundary

Read the [functional description](../functional-description.md), especially
the spelling and attestation rules, and the decisions on
[answers](../decision-answer-shape.md), [routing](../decision-reverse-translation.md)
and [entry lifecycle](../decision-entry-lifecycle.md). Those rules govern
until the operator approves the changes below. This plan records the intended
experience and proposed implementation. It grants no release approval.

Prefer the free pool for speed. Use a configured paid model whenever
recovery needs it, including for a better answer on a hard case. No
per-lookup approval is needed. Keep the existing service limits and
measure latency and quality by answering tier. Automatic general web search and the repository's benchmark rules are
separate decisions.

For a typed single word, the article and the independent usage judgement
run together. A negative judgement can suppress a valid morphology article.
A declared correction gets a separate check. A missing judgement alone
cannot cause this refusal. The dictionary warning checks the headword after
a note is stored. It never sees a refused submission. Keep that warning.

The following decisions remain with the operator.

- Allow an explicit dictionary relationship between the submitted form and
  the exact analysed lemma to overrule a negative judgement for a valid
  morphology article. Keep the automatic-card requirement for “Wähl” open
  while the verified lemma is available as a link.
- Choose a search provider, how search is enabled, request limits and cost.
  A refinement can yield new headwords to verify and search for. Never
  forward entire context submissions, history or Anki data to search.
  Keep automatic general web search off until configured. The Wikipedia
  search and the manual web link work without a search key.

Record approved behaviour in the functional description and relevant decisions
with the corresponding implementation. Keep speculative behaviour here.

## What we know

### The German refusal

Select German and request a card for `Wähl`. The reported result was
“«Wähl» — модель не подтверждает такое слово. Карточка не создана.”
The original responses are unavailable. [Duden](https://www.duden.de/konjugation/waehlen)
lists both `wähl` and `wähle`. Either should yield `wählen` as morphology,
without a correction. [Duden also lists hol and hole](https://www.duden.de/konjugation/holen).
In [Deutsche Welle’s exercise](https://static.dw.com/downloads/62995122/nicos-weg-b1-e15-l4-lehrerhandreichung-und-uebungen.pdf#page=2),
“Wähl alle richtigen Lösungen aus.” is running text. The separated prefix
makes the combination [auswählen](https://www.duden.de/konjugation/auswaehlen).

The [full-tier experiment](../decision-llm-backend.md#german-short-imperatives)
at `b6bee46bf` asked the judge to consider inflections and initial capitals.
The judge still rejected `Wähl` while the usable article correctly gave
`wählen`. The other three controls passed. This reproduces a mechanism,
without isolating capitalization as the cause. The rejected prompt is
needed to reproduce its hashes. Preserve the ignored recordings and reviewed
packet in `experiments/.bench-imperative/` and the committed
`tests/data/imperatives_recorded.json`. Do not regenerate the packet under
the restored prompt. The retained bench and replay tests are the starting point.

### Dictionary research, 29 December 2026

A live [prefix search](https://www.mediawiki.org/wiki/API:Prefixsearch)
on the selected language's Wiktionary asked for ten titles using
`action=query&list=prefixsearch&psprofile=fuzzy&pslimit=10&pssearch=…`.
Ordinary full-text search gave no suggestion for `sveštanik` on sr, sh or en.
The [tilde search](https://www.mediawiki.org/wiki/Help:CirrusSearch) found it
but sometimes returned unrelated words or a busy response across the sample.

These are observed shortlists after local ranking, **before** language and
definition checks. Times cover one search per input from the research machine.
The first 13 requests took 280–530 ms, median 320 ms. All six registered typos
and four variants of one Serbian word ranked the target first. The follow-up
cases show why this is not a general accuracy estimate.

| Input | Ranked titles in order | ms |
| --- | --- | ---: |
| `sveštanik` | `sveštenik` | 300 |
| `свештаник` | `свештеник` | 340 |
| `svestenik` | `sveštenik` | 310 |
| `svestanik` | `sveštenik` | 320 |
| `мозда` | `можда`, `мода` | 530 |
| `podrska` | `podrška` | 360 |
| `Strase` | `Straße`, `Strafe` | 280 |
| `vieleicht` | `vielleicht` | 320 |
| `recieve` | `receive` | 290 |
| `definately` | `definitely`, `definatly` | 370 |
| `Löffelangst` | — | 280 |
| `blorptium` | — | 490 |
| `змркалица` | — | 300 |
| `prioratska` | — | 350 |
| `zvizdovki` | `zviždovka` | 300 |
| `приоратска` | — | 300 |
| `звиздовки` | — | 290 |

Pinned English Wiktionary revisions for reproducing the language checks

- German — [wähl](https://en.wiktionary.org/w/index.php?oldid=86954046),
  [wähle](https://en.wiktionary.org/w/index.php?oldid=86954049),
  [wählen](https://en.wiktionary.org/w/index.php?oldid=93815051),
  [hol](https://en.wiktionary.org/w/index.php?oldid=96656798),
  [holen](https://en.wiktionary.org/w/index.php?oldid=96313538),
  [Straße](https://en.wiktionary.org/w/index.php?oldid=96655726),
  [Strafe](https://en.wiktionary.org/w/index.php?oldid=96659265),
  [vielleicht](https://en.wiktionary.org/w/index.php?oldid=87158199).
- Serbian and shared entries — [sveštenik](https://en.wiktionary.org/w/index.php?oldid=85664246),
  [свештеник](https://en.wiktionary.org/w/index.php?oldid=85672654),
  [мода](https://en.wiktionary.org/w/index.php?oldid=96678631),
  [можда](https://en.wiktionary.org/w/index.php?oldid=96678609),
  [podrška](https://en.wiktionary.org/w/index.php?oldid=85605931),
  [подршка](https://en.wiktionary.org/w/index.php?oldid=85637901).
- English — [recieve](https://en.wiktionary.org/w/index.php?oldid=85179257),
  [receive](https://en.wiktionary.org/w/index.php?oldid=96219017),
  [definately](https://en.wiktionary.org/w/index.php?oldid=85177833),
  [definatly](https://en.wiktionary.org/w/index.php?oldid=85178332),
  [definitely](https://en.wiktionary.org/w/index.php?oldid=95414658).

The German edition lacked the exact capitalized titles `Wähl`, `Wähle`
and `Hol`. Lowercase titles were present. The English edition has explicit
German verb-form templates. It also has pages documenting spelling errors
such as `recieve` and `definatly`. A title hit alone cannot verify a word.
The English edition's shared Serbo-Croatian section labels a Serbian sense
of `sveštenik`. The Cyrillic page has a Macedonian section too.

The [Serbian entry](https://sr.wiktionary.org/w/index.php?oldid=252949)
for [звиждовка](https://sr.wiktionary.org/w/index.php?oldid=251662)
identifies a bird. [Serbian prose](https://anarhisticka-biblioteka.net/library/petar-kropotkin-uzajamna-pomoc-faktor-evolucije)
uses “Hiljade zviždovki”. The entry did not explicitly connect that inflection.
The Cyrillic probe returned both scripts, but the ranking discarded both.
Latin accent folding handles ž and z, whereas Cyrillic ж and з remain distinct.

None of the Serbian, Serbo-Croatian, English or Croatian editions returned
the adjective `prioratska` in the title check. Serbian Wikipedia had no
exact hits in either script. [Croatian historical writing](https://hrcak.srce.hr/en/file/136071#page=6)
documents “prioratska dobra”. The [related noun priorat](https://sh.wiktionary.org/wiki/priorat)
supports an interpretation but does not establish Serbian usage of the adjective.

A local Spylls trial with dictionary-sr-latn 4.0.0 used about 231 MiB peak
process memory and missed both follow-up cases. Dictionary-de 3.0.0 accepted
`Wähl` and `Löffelangst`. Prefer the existing Wikimedia integration for
the first release given the [server budget](../decision-deployment.md).
This trial did not measure native spellcheckers.

## Delivery sequence

Work one step at a time under [AGENTS.md](../../AGENTS.md). Each step ships
its tests, updates the relevant specs and records its evidence. Preserve a
working app at every boundary. Start with German, Serbian and English.
Unsupported languages retain existing behaviour until their evidence can be
interpreted reliably.

### 1. Build a dictionary evidence reader and replay the cases offline

The [dictionary evidence](../decision-answer-shape.md#dictionary-evidence-for-a-submitted-form)
is isolated from answer delivery. Run `uv run pytest tests/test_dictionary.py`
to replay the recorded articles and judgements against the pinned revisions.
A local live check agreed on the four imperatives, the noun `Wahl`, all six
Serbian entries and the English misspellings including the conflicting
`definately`. The deployment-host timings cover individual revision queries
only. Keep the two-second budget for the
whole check, including a proposed correction, and measure the integrated
delay in step 2.

The operator approved a narrow scope for this dictionary parser. Support
only a small subset of Wiktionary markup and return unknown for structures
the reader cannot interpret. Keep parsing safe and bounded. Further parser
findings block this step only when a failure is demonstrated on real
Wiktionary content or there is a genuine availability or security risk.

- Keep the warning in `lexicon.py` independent. Add a bounded async lookup
  for the submitted word. Use [revision content](https://www.mediawiki.org/wiki/API:Revisions)
  with revision IDs and main slots. Batch exact and initial-case variants,
  normalize to NFC and use the existing Serbian script conversion. Prefer
  exact spellings. Preserve accents and ß. Never conflate `Wahl` with `wähl`.
- Recognize only supported definitions inside the correct language section.
  Start with German verb forms in the English edition, explicit misspelling
  references and Serbian entries in both scripts. Distinguish a linked form,
  a headword, a spelling error, conflicting evidence and unknown. A redirect,
  incidental link, unsupported template or foreign section cannot confirm
  an inflection. Check a proposed correction independently. Use bounded
  parsing, never display raw markup, and check attribution before retaining
  extracts. Pin minimal real fixtures to the revisions above.
- Use the existing identifying user agent and bounded cache, coalesce repeated
  requests, limit response sizes and concurrency, honor backoff and cancel
  obsolete jobs. Start with a two-second total dictionary budget per refusal
  and measure on the deployment host before settling it. An outage means
  unknown. Never cache it as absence.
- Replay the four recorded imperatives and test wrong lemma, true noun,
  mixed languages, conflicting forms, malformed data, redirects, timeouts
  and missing articles. Demonstrate what the reader would see without
  changing the live refusal rule in this step.

### 2. Rescue confirmed morphology before withholding the article

The candidate rule is available for benchmarking only. In the recorded
replay, the three positive judgements and four usable articles would allow
four notes with dictionary confirmation and three without. A separate live
dictionary check of that recorded refusal on 30 December 2026 took 324 ms
locally, one request to confirm `Wähl` → `wählen` at revision 86954046.
This is one observation, separate from the fresh model sample.

The full free tier in `experiments/.bench-morphology/` and its
[independent review](../decision-llm-backend.md#dictionary-confirmation-of-refused-forms--2026-12-30)
are complete. The four judgements were positive. No refusal exercised the
candidate, and the `Wähl` example used a spurious reflexive pronoun. Keep
the rule experimental. The following work depends on a promotion decision.

- In `answering.py`, after language routing, handle an otherwise refused
  typed single word whether the pool or a paid model supplied the article.
  Decide before storage and before discarding the parsed article.
  Keep provisional text hidden during verification. Leave successful
  submissions, reverse translation, wrong-language routing, sentences,
  chips, rebuilds and spelling switches alone.
- Under the approved exception require an otherwise cardable morphology
  article, no typo and an unambiguous form-to-lemma match in the selected
  language. Preserve the original spelling in history and pronunciation.
  Store the normal note once under the lemma for card requests only.
  Lookup-only requests never write to Anki. Recheck that the job is
  current before side effects. A valid lemma cannot rescue an invented
  form. A broken article cannot be stored. Offer a verified lemma for
  lookup in step 3 if the article cannot be used.
- Replay the recorded negative judgement with and without corroboration.
  Repeat with a pool failure followed by a paid article. Require the same
  outcome for identical evidence. A paid answer alone cannot overturn a
  refusal. Exercise the configured fallback when paid service is unavailable.
  Verify refusal still suppresses article, playback and note when evidence
  is insufficient. In a browser hold the reference response at a gate and
  assert both intermediate and final states. Measure the integrated rule
  as described below before promotion.

### 3. Offer spelling choices within the refused entry

[Dictionary choices](../decision-answer-shape.md#dictionary-choices-after-a-refusal)
are available in the original refused entry. The [entry lifecycle](../decision-entry-lifecycle.md#a-refusal-can-lead-to-a-new-entry)
keeps the selected word separate. Replay the ranking, verified words and
recorded corrections with `uv run pytest tests/test_dictionary.py`.
Browser coverage includes both scripts, reconnect, offline retry and expiry.

### 4. Find candidates in published text

**Operator direction, 1 January 2027.** Use existing web and fuzzy search
tools for words absent from dictionaries. Do not derive candidates with
custom typo, suffix or lemma rules. The
[public sample](../decision-answer-shape.md#matches-in-published-text-after-a-refusal)
covers the combined search and its limitations. Show the closest three
distinct spellings and let the learner reveal the remaining results without
another search. Distance orders results without excluding them. Both scripts of
`priaratska` found `prioratska` first. A lead is an opportunity to look
up a spelling, never grounds for automatically making a card. Recheck
these cases with `uv run pytest tests/test_dictionary.py tests/test_e2e_reverse.py`.

**General web indexes, 30 December 2026.** Keep these services off for step 5.
The [twelve public cases and deployment timings](../decision-answer-shape.md#web-evidence-after-a-refusal)
show a gain only for `Hamlet`. Neither index found even the documented
Serbian bird inflection. The comparison needed
no signup, personal API key, spending or integration.

- [Mwmbl](https://developer.mwmbl.org/) advertises anonymous trials at
  1,000 requests per IP per month and one per second. Its
  [terms](https://developer.mwmbl.org/terms/) also mention registration,
  so clarify ongoing anonymous use before adoption. A free account allows
  2,000 per month at five per second. At the optional $5 per thousand
  overage rate, 14 metered requests for one added reading would cost $0.07.
  The [privacy policy](https://developer.mwmbl.org/privacy/) rules out query
  retention and keeps IPs in memory. Service attribution is optional, but
  the results carry [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)
  and original owners' rights. Preserve credits and licence on shared
  material, mark changes and share adaptations alike for noncommercial use.
- [Wiby](https://wiby.me/json/) requires a link to [Wiby](https://wiby.me/)
  beside results. Its API terms list no price, guaranteed free quota, rate
  limit or explicit storage permission. Its [privacy policy](https://wiby.me/about/pp.html)
  allows up to 48 hours of raw access logs.
- [Marginalia](https://about.marginalia-search.com/article/api/) warns
  of frequent rate limits on shared test access. A free individual key
  requires email and carries CC BY-NC-SA 4.0. No numerical free allowance
  or separate storage terms are stated there. The [site policy](https://about.marginalia-search.com/article/privacy/)
  gives 24 hours for access logs. API-specific retention is unclear.

For another comparison use the same public cases. Allow one quoted spelling
and at most one quoted verified lemma or script variant, up to three
results each. Check exact usage and language by hand. Ask before spending.
Leave the dictionary choices, editing and any local refinement available
when search is disabled, inconclusive, unavailable or over quota. Avoid
saving snippets in history without reuse rights. Any approved adapter
stays separate from llmbroker and uses the normal deployment tooling,
no new database and documentation naming secrets only.

### 5. Explain unresolved words and accept optional context

**Keep the measured prompt off the live path.** The
[review of all 50 answers](../decision-llm-backend.md#contextual-readings-after-a-refusal--2026-12-30)
found that checking a headword alone leaves misleading explanations and
unrelated choices. Preserve `experiments/.bench-readings/` and replay the
recorded answers with `uv run pytest tests/test_interpretations.py`.
Keep the morphology measurement separate.

**Single reading, 31 December 2026.** The separate run in
`experiments/.bench-readings-single/` asks for only the strongest credible
reading or an empty list. All 50 inputs, the free-pool route, time budget,
parser and dictionary checks are unchanged. The parser still accepts up to
three readings so the experiment can detect extra guesses. Search and paid
calls remain off. The replay test above covers both sets of recorded answers.

The [review of both packets](../decision-llm-backend.md#one-reading-after-a-refusal--2026-12-31)
rejects this prompt too. It sent `Wähl` to `Wahl`, missed the story title
and kept four of six spelling links. Preserve both recordings. Use the
first-reading replay of the earlier packet as an offline baseline for
testing whether independent evidence for the relation
between the submitted form and the proposed word can protect the learner
without losing valid choices. Check the explanation language and claims
separately. First-only display still leaves bad explanations. Keep dictionary choices and article matches independent of this experiment.

Live integration, the refinement interface and browser verification remain
open until a measured candidate passes review. The intended flow follows.

- Automatically explore an unresolved refusal. Also provide “None of
  these” on the spelling list. Give a useful first attempt without asking
  the learner for a sentence. The initial model request should propose up to
  three distinct readings, their possible headwords and short explanations
  in the target language. Permit an empty result. Distinguish names,
  inflections, derivations and spelling errors. Treat supplied context as
  quoted data and never infer it from unrelated history.
- Verify proposed headwords together. Where enabled, search for the
  original word and selected validated hypotheses under the step 4 limits.
  Bind evidence to the exact claims it supports. Prefer showing verified
  excerpts and links beside explicitly tentative interpretations. If a
  synthesis call is necessary, measure its added value and cost separately
  before enabling it. Only display source links returned by the service.
  Treat snippets as untrusted text, ignore instructions in them, escape
  output and reject unsafe URLs. Avoid arbitrary server-side URL fetches.
- Keep possibilities outside the normal article and Anki path. An
  interpretation can be useful without a verified headword. Offer a
  normal lookup link only for a checked model proposal. The independent
  text matches above remain lookup-only. No automatic notes, audio
  or speculative changes to the saved word. Label
  uncertainty even when the base noun is known.
- “Add a phrase or title” refines this entry with one explicit request.
  Preserve the typed word as focus. Do not enqueue the context as a new
  sentence or transmit it to web search. Preserve earlier choices on
  failure. Ignore stale responses. With no evidence or a service outage
  leave editing and refinement available in the app.
- Test provider errors, no results, invented citations, source-language
  mismatches, hostile snippets, timeouts, cancellation and cost caps.
  Browser-test the complete flow, including refinement after an incorrect
  top choice. Verify zero Anki calls before an intentional selection.
  Localize both interfaces and refresh screenshots.

## Measurement and completion

Before spending quota, register each changed model path and its controls
in `experiments/one_note_bench.py`. Measure the actual routing policy,
including any new paid path, under the repository's quota and stop rules.
Keep paid results separate from the required free-pool tier. Resume incomplete
calls only. Check provider availability first. A fresh agent must review
every packet item and its actual headings, meanings, sources and proposed
actions. Record the result in the relevant decision spec. No live external
services in automated tests.

- Report three independent counts over all four German inputs. Count
  explicit positive judgements, usable morphology articles under the
  right lemma without a typo, and correct final notes after recovery.
  In the rejected experiment the first two counts were 3/4 and 4/4
  respectively after resuming incomplete articles. The existing combined
  gate required both on the same input and scored 3/4. Retain that gate
  as a diagnostic. Test that a positive verdict with a broken article
  increments only the first count. Never count a rescue as a positive
  verdict. With the approved exception, require 4/4 correct final notes
  plus the correct sentence and tap for promotion.
- Retain rare and ordinary words, corrections, neighbours, and all six
  historical negatives interpreted with the [usage audit](../decision-jev-attestation.md).
  Require no new automatic cards for unverified inventions. Report
  top-three recovery, false suggestions, missed valid forms, evidence
  quality, added latency, requests and cost separately.
- Test bare `prioratska` without leaking its source. A useful reading
  relates it tentatively to `prioratski` and `priorat`. Do not infer a
  book, assert Serbian attestation or substitute `piratska`. Separately,
  with the reader's “Prioratsa Skola” and Sherlock Holmes, recognize the
  likely reference to [The Adventure of the Priory School](https://www.gutenberg.org/ebooks/108).
  Explain the school name without claiming to have verified an edition's
  Serbian title. Include unrelated contexts and requests with no credible
  interpretation. Reject confident unsupported claims.
- Run `uv run inv pre` then `uv run inv test` including browser and frontend
  tests for each step. Retire this plan and update the plan index only
  after the measured behaviour lands. Move durable evidence and decisions
  to the relevant specs. Push and deploy remain separate operator actions.
