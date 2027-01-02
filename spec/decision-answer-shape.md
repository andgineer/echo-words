# The shape of an answer — decision

Status: **decided 2026-08-27 — one neutral contract returns either a full
dictionary article for a unit or a translation and explanation for text. Unit
articles open on meaning, never name a part of speech, and show useful
inflection as live phrases. The prompt asking for it carries only the branches
the request can still be in: a selected unit gets the unit contract alone, and
the submit box gets both.** The production-prompt harness is
`experiments/one_note_bench.py`; the original forms study remains in
`experiments/forms_bench.py`.

## The problem

An answer that opened `наречие, разговорное: позавчера` made the reader work
past metadata to reach the thing they asked for. The part of speech is the
worse piece: it takes the most prominent space while adding little a reader
cannot infer.

Forms are the opposite case — genuinely wanted and easy to state badly. A
learner of German needs to recognise `du nimmst`, and a learner of English
needs `brought`, not a grammatical inventory. A short phrase teaches the form;
the terminology does not.

The same input box also accepts running text. It needs a coherent translation
and explanation, not a dictionary article or a card payload. Selecting one of
two prompts *in code* before asking the model reproduced a classification
problem that surface punctuation and length cannot solve, so where the branch
is open it belongs to the answer itself. Where it is not open the question
never arises: a tapped chip and a one-word submission are units by the action
that made them.

Nor does a model call of its own decide it. A classifier ahead of the
specialised prompt would put a third call in sequence on the one path whose
complaint is waiting, and its mistakes are the expensive kind: an answer that
branches wrongly is still an answer, while a prompt chosen wrongly for it has
no other branch to fall back on — the unit prompt states no text contract at
all.

## The one answer contract, asked by the prompt the request needs

Every attempt ends with a bounded JSON object whose neutral `kind` is `unit`
or `text`. The contract is one; which of its branches the prompt states is not.

- A unit article starts with the meanings that require different words in the
  configured target language, ordered most common first. A register mark
  follows the translation it qualifies. Usage, origin and examples follow;
  a set expression also explains its parts and why the whole means what it
  does.
- A forms section appears only when a changing shape is useful to recognise or
  produce. It is a table of short everyday phrases with translations. Person,
  number, gender, case, tense and part-of-speech headings are not printed.
  Invariable units get no table.
- A text article translates and explains the submission as a whole, focusing
  on what is difficult in that text rather than walking through every word.
  Its JSON names only conservative multi-word combinations; the backend adds a
  chip for every source word alongside them. A combination chip carries the name
  the answer gave it — the dictionary form — and the words it spans separately.
  The name is taken as given. Whether it is a real form of what it spans is not
  checked by comparing the two: a written comparison cannot tell a truncated
  `ћи се` from the correct `ићи се` — it rejects both, and `fahren` over `fährt`
  with them. A name that is not a word is caught where it can be, by the
  judgement a tap already asks, which answers "no such word" rather than carding
  one. The one rule left is the submission endpoint's own: a name it would refuse
  is no lookup, and falls back to the words.
  The backend once rebuilt the name out of the sentence instead, which put
  `steht auf` on a chip whose lemma is `aufstehen` and left the lemma unreachable;
  it was rebuilding from a split on whitespace, which is not a theory of words
  worth holding against an answer that has already named the unit.
- Unit JSON carries the validated dictionary headword, its claimed `same`,
  `morphology` or `typo` relation to the submitted spelling, advisory spelling
  suggestion, all retained meanings, finished highlighted examples, optional
  contextual-sense index and expression components. Text JSON carries
  none of those card fields. Mixed branches are unusable.
- Every meaning of a unit answer also carries its citation: the unit as a
  learner memorises it in that sense — a noun, or a noun phrase, with its
  singular definite article wherever the language puts an article word in
  front of its nouns, even where printed dictionaries of that language mark
  gender with an abbreviation instead. One rule asks it of every language,
  with examples from several, and no language has a section of its own. The
  headword stays the dictionary form standing alone and never carries the
  article, so the two are asked as different things rather than one copied
  into the other. The visible article is headed by that citation in bold and
  its translations translate the citation, not the submitted inflection; it
  still names no part of speech.

The visible article may use `<b>`, `<i>`, `<table>`, `<tr>` and `<td>`. No tag
has attributes. JSON sentence strings use only the allowed emphasis and blank
marker required for the four cards. The sanitizer matches whole literals, so
the model has no general HTML surface.

### Markdown bold reads as bold

The prompt asks for bold as a tag, and some models write it the Markdown way
anyway, the words between doubled asterisks. The pool's main model
(gemini-3.5-flash-lite) and the paid model never do. The pool's other models do
in 281 articles of the 6,880 recorded bench answers: gpt-oss-120b 117,
nemotron-3-ultra 99, glm-4.7-flash 45, laguna-s-2.1 20. Those models write about
one production answer in seven, so about one article in thirty would show the
reader its asterisks.

Such a pair is shown as bold, in the article and in a card's example alike, on
rules the reader can rely on:

- Only a doubled pair is bold. A single asterisk prints as written, because it is
  how an etymology writes a reconstructed form (`*or-*`) or an answer writes an
  italic.
- A pair still open prints as written — while the answer streams, until its
  closing pair arrives, and for good if it never does.
- A bold never crosses a table cell or another tag, and never spans a line break.
- A mark left open never pairs with a later bold across punctuation: in
  `**ništa* … (**ničega**)` only `ničega` is bold.
- A bold may hold an italic or another bold.
- A bracket the answer wrote beside a bold stays (`*mirъ* <**мир**`). A bracket
  doubling the answer's own bold tag (`<<b>разказвам</b>>`) is dropped, in the
  article and in a card's example.

Measured on 2026-10-15 by re-reading all 6,880 recorded answers through this
reading, with no model called. 281 articles show bold where the model wrote
doubled asterisks, and in none of them is a word added, lost or moved. A fresh
reviewer read all 1,170 new bold spans, and every one is what the model meant. One
more article, from gpt-oss-120b, leaves a pair unclosed, and it prints as written.
The doubled bracket occurred in one answer, in its article and in its Bulgarian
card's example. The example is kept on the card, and the card is better for it,
because the answer's two other examples both put the verb in the wrong person.

### Two prompts, because half of one of them could never apply

A chip tap was asked with 8,787 characters, of which the text branch, the
branch decision it had already made, the leading verdict and the near-spelling
search were 47% that could not apply to it. A fast free model was being asked
to hold two contracts in view and obey whichever turned out to be live.

The selected-unit prompt now states the unit contract and nothing else — no
text branch, no branch-decision paragraph — and runs 4,651 characters; the
submit box keeps both branches at 7,205. Both are built from the same
fragments, so a rule that applies to both is written once.

Measured over a full tier: every selected-unit article call answered on the
unit branch, all six clicks kept their context and surface exactly, and usable
results rose to 156 of 157 against 147 on the merged prompt. Known text reached
the text branch 26 times of 26 against 24, cardable registered units 19 of 21
against 17, and obvious hard verdict errors fell to 6 of 121 usable verdicts
from 10 of 113. Nothing measured here got worse. The registered-unit count sits
above the 13-17 spread six earlier runs measured, on one sample, which is a hint
and not a new floor.

A rule that only ever mattered to one branch belongs in that branch's prompt.
The three rules added on the tier before the split — source-language examples,
heading-and-gloss coherence, and a clause with its own subject and finite verb
read as text — were checked against that: the first two apply to any unit
article and stay in both, and the clause rule is part of the branch decision,
so it now sits only where a branch is still to be decided.

## What was measured

The original, vocabulary-only forms study covered 29 English, German and
Serbian inputs: 22 with recorded informative forms and seven invariable
controls. Its free pool returned a table for every inflecting unit, included at
least one informative form in 94%, every expected form in 89%, invented no
registered trap form, and added no table to an invariable control. That result
motivated the phrase-table design, but the merged production prompt supersedes
its prompt-bound percentages.

The append-only production-flow run in
`experiments/.bench-one-note-post/` measures nine bare unit flows alongside the
unit/text verdict matrix and derives six contextual chip flows only after the
text branch is confirmed. The v6 prompt returned a usable result for all 157
initial fixtures. Its 122 usable verdicts comprised 113 correct, two
ambiguous/defensible and seven hard errors. Its automated scorer sent 25 of 26
known texts to the text branch, called all nine bare units cardable, recovered 18 of 21 distinct
registered lexical units, and returned exact components and backend-owned
contexts for all three expression cases. Exact raw dictionary labels were 14
of 21 and exact source boundaries were 15 of 21; both remain diagnostics because
useful headword normalization and boundary variation do not break the answer
contract. The Serbian slice returned 57 of 57 usable results, with 40 exact and
three hard errors among its 44 verdict fixtures.

The automated v6 screen initially counted five of six dependent clicks and all
nine bare cases as cardable. Fresh semantic review blocked that arm: many of
those nominally complete card fronts marked context beyond the requested unit.
The prompt and structural parser therefore changed, and those aggregate v6
figures are evidence for the failure rather than acceptance evidence for the
current prompt.

The production gate does not require a perfect model sample. Its smoke,
confirmation and full tiers contain 55, 125 and 216 calls respectively; the full
tier keeps the canonical 157 unchanged and adds six typo, sixteen attested,
twenty-two attestation, six near-neighbour, three word-list and six click calls.
A handful of derived second judgements sit outside those totals, because how many
of them a run needs is the draw's to decide and not the manifest's. Aggregate
availability and semantic thresholds tolerate bounded model misses. Every accepted unit still has four-card readiness and safe targeted
sentence forms, every counted click has exact target identity/kind, context,
surface and empty components, and every accepted typo cards the corrected
spelling. Strict article format, morphology, usage and origin percentages remain
diagnostics, including in the Serbian slice. A fresh-agent review of the
structured error packet is mandatory even when the automated screen passes.

Sanitization alone is insufficient for card sentence fields. Accepted forms
must also be exact transformations of the plain example and must retain a real
word of sentence context outside the unit. The post-sanitizer structural check
remains distinct from strict raw article formatting.

Qualitative linguistic mistakes stay visible evidence rather than being
silently repaired by deterministic code. A prompt arm with invalid or missing
answers is reported as such; availability misses are never counted as content
quality and an earlier hash is never substituted for the current prompt.

### The near neighbour is prose, not an offer

A commoner word one or two letters from the submission is named in the article
if the answer notices it, and there is no field for it. Six fixtures measure
what the reader gets: three real words a letter or two from a markedly commoner
one, three ordinary words that must be offered nothing.

A field of its own was built and measured first, because the shared
`suggestion` field produced nothing — models fill a field with that name only
for a spelling they are calling wrong. The separate field did appear, and only
where it should: non-empty exactly once in 201 answers, on one registered pair,
no ordinary word or coinage drawing an offer. What it bought was one tap on one
of three pairs, and it carried a premise the answer was not held to — on a later
tier `definately` filled it with `defiantly`, the rarer word of the two, which
reached no reader only because a declared correction outranks the offer.

A paragraph in the most expensive position in the prompt, plus its schema field
and its rule, is a large price for an offer that arrives once in 201 answers.
Both came out, and the tier that followed measured the loss: the article prose
names the commoner word on two of the three registered pairs — `casual` beside
`causal`, `wieder` beside `wider`, with `место` beside `месо` named by nothing.
That is more often than the field ever fired, and better: the previous tier's
prose named `weiter` for `wider`, the wrong word, while this one names the right
one. No ordinary word was told its spelling was wrong, and a non-empty
`suggestion` now appears only on a spelling the answer is correcting.

What is lost is real and bounded: the hint is a clause the reader has to notice
and retype, where the field was one tap. Nothing downstream ever depended on the
offer's presence, and the inverted-premise failure is now structurally
impossible.

A fixture instantiates this requirement only when the submission is wording the
answer will vouch for. One the standalone judgement refuses as unused never
reaches the branch that names a neighbour, and measures the refusal instead.

### Origin is asked for only where it is known, and that is not the fix

"Origin: always include it" was the suspected cause of confident invented
etymologies: told to supply one for every word, the answer supplies one for the
words that have none. The rule now asks for it only where the answer knows it and
says to leave it out rather than reason one out from a word's parts.

Measured over a full tier, that is not what invented etymology turns on. It does
stop an origin being manufactured for a shape that plainly has no history:
`blorptium` carries none, and the coinages that reached a reader carry a note on
how the suffix works rather than a past. Five unit articles omit the section
entirely where every article used to carry one, and origin on ordinary real words
is unchanged at eight of nine.

It does not stop a confident false etymology about a real, common word. Fresh
review read every origin in the tier: twenty were accurate, and the fabrications
are about words that exist — an invented Indo-European base meaning for `прозор`,
an invented narrative for `give up`. Two of them reach a reader. The rest of the
fabricated ones are withheld, and by the judgement rather than by this rule: an
answer that gives `vieleicht` an origin from Old High German `fior` "four" is
withheld because the wording was refused, not because it was asked to keep quiet.

So the rule is kept for what it does — an article about a shape with no history
no longer manufactures one — and credited with nothing else. What stands between
a learner and an invented etymology is the judgement, and reading the answers.
Nothing in the automated screen can see this: its origin count matches the word
"этимология", not the truth of the sentence around it.

### Where the free pool's answers stand against fresh review

The deterministic contracts pass, the answers around them are uneven, and the
gap is invisible to the screen: every defect below satisfies every contract.
Roughly half of a review packet's items carry a defect the learner would read,
and a quarter of the packet one they would drill. The classes, worst first:

- **A misspelling carded as if correct.** The article keeps the misspelled
  wording, calls the relation `same`, and spells the non-word in every example.
  Nothing in the card contract can catch it. What catches it is the parallel
  judgement, which refuses the wording separately and withholds the note — the
  measured case where that safety net is the only thing standing between the
  learner and four cards teaching a word that does not exist.
- **Cards headed by the wrong word** — a copula glossed with the adjective's
  sense, an article headed by a different verb than the one submitted.
- **Ungrammatical or bilingual example sentences**, some of them on card fronts:
  wrong adjective declension after a determiner, a wrong auxiliary, a Russian
  subject with a German predicate.
- **Etymology invented with a straight face**, stated as fact rather than hedged.

None of these classes is created by the answer contract, and the review found
nothing in the packet arguing against it. They are the free pool's own quality,
and they are why fresh semantic review is mandatory rather than advisory: the
screen certifies conformance, and conformance is not correctness.

Two findings sit in our own code rather than the model's, and they are not the
same kind of thing. Repairing a payload whose string values are unquoted is
deliberate and earns its keep — a repaired card reaches the learner where a
rejected one does not; what is wrong is that the screen counts the repaired
answer as a parseable one, so a measurement of how well models follow the
contract silently includes answers that did not. The other is a product
strictness: a contextual analysis correct in every other respect is discarded
because it reproduced the supplied sentence without its final period.

### Two reference works are asked, and the reader is told rather than overruled

Neither model tier reaches "no card ever carries a word nobody says". Over the same
fixtures, six notes of 42 on the free pool and four of 42 on `gpt-fast` carry
something a learner would memorise wrong, and the class no model fixes is
well-formed nonsense carded with a confident sense. Requiring both models to vouch
buys nothing: both vouch for `bookshelfy` and both for `tablewards`, so the blind
spot is shared and agreement cannot separate a productive derivation from a word.

The lever is a source outside the models, and two exist, free and without a key.
**Wiktionary** covers English, German and Serbian — the source-language wiki for what
it has, the English one, which documents every language, for the rest. Serbian,
Croatian and Bosnian also ask the Serbo-Croatian Wiktionary, which has headwords the
others lack, such as `pregorijevati`, and a language written in two scripts is looked
up in both, because the Serbian wiki titles its entries mostly in Cyrillic. Present in
any of them under either spelling is present. **The encyclopedia in that language**
answers the other question: not whether a wording was written down, but whether anyone
writes it — how often the exact wording occurs, with the fragments that show it in
use. One lookup is 183 ms at the median against a 2.5 s answer.

**A dictionary alone cannot carry the warning.** It answers for headwords, and a
learner's set expressions are not headwords. Over 31 registered wordings the wikis
lack sixteen; twelve of the sixteen are real — `у реду`, the commonest Serbian
phrase, `водити рачуна`, `нема на чему`, `сваки дан`, `zur Verfügung stehen`,
`es geht um` among them — against four coinages they rightly lack. Three warnings in
four were false, and the ones they fell on were the everyday phrases a learner
submits most.

**The count separates what the dictionary cannot.** Over the same 31, every coinage
occurs **nought** times — `bookshelfy`, `tablewards`, `змркалица`, `Fahrradsuppe`,
`прозорити се`, `водити змркало`, `Tischwärts gehen` — and every real wording but one
at least once: `правити се луд` 1, `хвала лепо` 4, `Kummerspeck` 6, `како се зовеш`
15, `сврака` 90, `водити рачуна` 314, `у реду` 1183, `zur Verfügung stehen` 5241.

**So the entry says so only where both come back empty**, and the residual is one
wording in 31: `иде ми се`, a colloquial clause the encyclopedia has no register for.
Against the dictionary alone that is twelve false warnings reduced to one, with all
four coinages still caught.

**Both are asked about the headword's words.** A card keeps the `!` of `Happy
birthday!`, and no dictionary titles the formula with it, so the punctuation at a
headword's edges is left out of the question.

**The check warns and never withholds.** Withholding on absence would refuse the
false alarm that remains, and the product's own rule is that a false refusal costs
the reader more than a warning they can act on. An unreachable wiki is not a miss,
on the same rule as the judgement: silence is not an objection, so a lookup that did
not answer never confirms one that did. The first wiki that does not answer ends the
lookup as unknown: every wiki is one Wikimedia infrastructure, and asking the rest
would only hold the entry's final state for their timeouts. Nought occurrences and a
failed search read alike to a reader and mean opposite things.

**And the way out of the warning leads somewhere that can answer.** Both sources have
already been asked by the time the warning appears, so linking the encyclopedia search
would send the reader to the query that just returned nought, on the one source whose
register cannot carry slang — which is exactly what the residual `иде ми се` is. The
entry links a general web search for the exact quoted wording instead. The warning
states what was established and nothing more — no dictionary has the wording, and this
language's encyclopedia never writes it.

**The count is evidence about a wording, never a threshold.** It is not comparable
across languages — the same bird is `сврака` 90 in the Serbian encyclopedia against
`magpie` 5315 and `Elster` 6416, which measures the size of the three encyclopedias
and nothing about the word — and it is per exact string, so inflected forms are
counted apart from the lemma. Only nought against not-nought separates anything in
what has been measured.

A language written in two scripts is searched in both and the counts added, because
one script alone counts a fraction of the use: `прозор` occurs 1846 times against
`prozor` 170, and `сврака` 90 against `svraka` 3. A note carries whichever script the
answer wrote, so without this a real Serbian word in Latin could come back near
nought — the number a coinage returns.

The question is asked of the headword rather than the submission, because the
headword is what the note teaches. It is an existence check and nothing more: a
wrong gloss on a real word passes it untouched, and that class stays open.

### Dictionary evidence for a submitted form

An independent check on English Wiktionary reads definitions in the selected
language. The live refusal rule and the warning on a stored note do not use
this check. Only an explicit German verb-form definition can establish a link
to a lemma. A spelling error may point to a correction, which needs evidence of
its own. Conflicting links leave the choice open. A missing page, an
unsupported reading or a failed request leaves the answer unknown.

A headword has its own definition in the selected language, under any part of
speech. Function words and proper nouns count alongside nouns and verbs. The
dictionary must itself present the word as an entry of its own. These do not
count:

- A page that only describes an inflected form, such as `occurred`, `liebe` or
  `mali`. A word that is also a form of another still counts: `bitte` and `weiß`
  have meanings of their own.
- A spelling the page records as an error before giving it any meaning of its
  own, even where rare senses follow. `grammer` is an error for `grammar` first
  and a rare word for a grandmother after that.
- An obsolete or reformed spelling, and the Swiss `Strasse`, which is an error in
  the German taught elsewhere.
- A page that only names a person or a place, such as `Kafka`. For countries and
  cities the result depends on how the entry is written: `Deutschland`, `Berlin`
  and `Srbija` count, while `Wien`, `Nemačka`, `Beograd` and the English `Serbia`
  do not.

A page whose real meaning comes first counts, whatever errors it records later.
Wiktionary notes on many everyday words that they are also written by mistake for
another: `advice` for `advise`, `are` for `our`, `Buchse` for `Buxe`. The order of
the page separates these from common errors that share their letters with a rare
word. The cost is that an error counts where the rare word is listed first, as
with `villian` and `nickle`.

A word defined through another counts where it is a word in its own right: an
alternative form (`stići`), a feminine (`Ärztin`), a British spelling (`colour`).

The submitted spelling takes priority, with alternatives for initial case and
the other Serbian script. Accents and ß remain distinct. An apostrophe between
letters belongs to the word, as in Ukrainian `здоров'я`. The Macedonian
definition of a shared Cyrillic title is no evidence for Serbian.

Serbian, Croatian and Bosnian share one Serbo-Croatian section, so regional
labels decide which definitions count for the language being learned. One
labelled only for other countries does not: `srećan` counts for Serbian alone,
and the Latin page of `đevojka`, labelled for Montenegro, gives no evidence for
any of the three. A definition
labelled only Ijekavian counts for Croatian and Bosnian, one labelled only
Ekavian for Serbian. Where Wiktionary gives no label, all three accept the
word, so Croatian also accepts `uvek`.

Serbian is read from the pages in both scripts, and one of them is enough.
The Latin page limits `tisuća` to Croatia and `kahva` to Bosnia, while the
Cyrillic page of each has no label. Croatian therefore accepts `tisuća`,
Bosnian accepts `kahva`, and Serbian accepts both. Serbian alone accepts
`đevojka`, whose Cyrillic page is labelled Serbian and Montenegrin.

Every language in the directory is read by the same rules, under the section
English Wiktionary gives it. Norwegian covers Bokmål and Nynorsk. A
language configured by hand outside the directory has no dictionary evidence.
Explicit links from a form to its lemma are read for German only, where
their format was checked.

On 2 January 2027 the check recognised all 72 everyday words of a registered
list, 24 for each language across nouns, verbs, adjectives and function words.
Not every everyday word is recognised. Of 665 further common words, 653 were: 182
of 186 English, 275 of 280 German and 196 of 199 Serbian. Nine of the other twelve
are entered only as forms of another word, such as `children` and `besser`.
`veliki` has no page, and the pages for `family` and `market` have broken markup.
Of 169 English and German pages that give a spelling both a meaning and a recorded
error, 153 count. On fifteen of the rest the error comes first. On `scrapping` it
follows a verb form and precedes the noun.
Precision was checked on 1,481 pages Wiktionary files as misspellings, inflected
forms, superseded spellings, or words of Croatian, Macedonian, Bulgarian or
Russian. Each accepted page carries an entry of its own in the selected
language, though sometimes an obscure one: `went` counts for an obsolete noun
meaning a path. An offer can therefore include an everyday inflected form.

**Every directory language, 2 January 2027.** Nine everyday nouns, verbs,
adjectives and function words were checked for each of the 50 languages. 431 of
450 were recognised, with all nine in 39 languages. Most misses are gaps in
English Wiktionary itself:

| Language | Recognised | Missed |
| --- | --- | --- |
| Kyrgyz | 6 of 9 | `бактылуу` and `дайыма` have no page, `бирок` no Kyrgyz section |
| Tatar | 6 of 9 | `бәхетле`, `ләкин` and `һәрвакыт` have no page |
| Uzbek | 6 of 9 | `unutmoq`, `chiroyli` and `baxtli` have no page |
| Malay | 7 of 9 | `menulis` and `melupakan` have only Indonesian sections |
| Tajik | 7 of 9 | `фаромӯш` and `аммо` have no page |
| Kazakh, Lithuanian, Mongolian | 8 of 9 each | `бақытты`, `pamiršti` and `гэхдээ` have no page |
| Slovak | 8 of 9 | `vždy` has only a Czech section |
| Indonesian, Welsh | 8 of 9 each | `melupakan` and `bob` are entered only as forms |

Precision was checked on 2,464 pages that Wiktionary files as inflected forms or
misspellings in 45 of the added languages. 196 counted, and each has a definition of
its own in that language beside the form or error. These samples show that the
pages are read correctly. They say nothing about how well models judge or
explain words in these languages.

In the [German replay](decision-llm-backend.md#german-short-imperatives),
the dictionary corroborates all four article lemmas. `Wähl`, `wähl` and
`Wähle` point to `wählen`, and `Hol` points to `holen`. Only three of the
four judgements were positive. The reader still sees a refusal for the
recorded `Wähl` answer. `Wahl` is a noun. In English, `recieve` points to
`receive`, while `definately` points to both `definitely` and `defiantly`.

On 29 December 2026 the deployment host completed ten revision queries with
fresh connections, one each for `Wähl`, `wähl`, `Wähle`, `Hol`, `sveštenik`,
`recieve`, `definately`, `Straße`, `Wahl` and `подршка`. Each query included
the initial-case variants and, for Serbian, the other script. All ten
succeeded in 184–583 ms, median 222 ms. The 3.5-second total budget leaves
room for a second query to check a correction in this sample.

The [abridged revisions](../tests/data/wiktionary.json) credit the English
and Serbian Wiktionary contributors, link each revision and carry the
[CC BY-SA 4.0 licence](https://creativecommons.org/licenses/by-sa/4.0/)
under the [Wikimedia reuse terms](https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use#7._Licensing_of_Content).
The check retains the result and its source without storing the page text.

### Dictionary choices after a refusal

Recovery offers another lookup. A dictionary link does not override a
negative judgement or create a note automatically. The
[morphology experiment](decision-llm-backend.md#dictionary-confirmation-of-refused-forms--2026-12-30)
and [contextual readings](decision-llm-backend.md#one-reading-after-a-refusal--2026-12-31)
remain outside the live flow.

The search starts from the original typed word in its selected language.
No withheld analysis, conversation or context is shared. A single explicit
correction or lemma takes priority and its definition is checked independently.
Otherwise a word of at least five letters can use the first ten fuzzy title
matches on the source language's Wiktionary. Bosnian uses the Serbo-Croatian
edition, because its own has no articles. Shorter fuzzy title searches have
no supporting measurement. A word of at least three letters also takes the
first ten suggestions of [Hunspell](#hunspell-suggestions). Choices require a headword definition in the right
language on English Wiktionary. For Serbian nouns, the Serbian edition also
supplies evidence where the English edition lacks it. The
[bird entry](https://sr.wiktionary.org/w/index.php?oldid=251662) supports
`звиждовка` as a choice for `звиздовки` without confirming that inflection.
These checks establish a headword, with no reliable short explanation in the
learner's target language. The links therefore carry only the words.

Exclude the submission itself from dictionary choices. Check the remaining
titles and suggestions together and keep every verified headword for the combined ranking.
A budget of 3.5 seconds covers Hunspell and all dictionary requests together,
for every language. A slow or unavailable Serbian edition leaves English
Wiktionary's verified headwords usable. Either source of spellings may fail or
run late without the other. The title search stops after 1.2 seconds, so a
slow Wikimedia search does not use the time meant for Hunspell. Hunspell stops
after 2.5 seconds, which leaves a second to check what has arrived. A source
that finishes early costs no further wait. When English Wiktionary is
unavailable, offer the Serbian nouns that the Serbian edition confirms. Repeat
incomplete checks on the next lookup.

**Title search alone.** [Unfiltered title lists](../tests/data/wiktionary_titles.json)
recorded on 30 December 2026 contain the intended word for all six registered typos, four
spellings of `sveštenik` and both scripts of `zvizdovki`. A live check with
fresh caches on 2 January 2027 offered it for all twelve, first for eleven.
For `svestanik` the nearer real word `svestan` precedes `sveštenik`. Other real
words of similar spelling follow the intended one: `мозда` also offers `мода`,
and `Strase` also offers `Strafe`. The misspelling-only page `definatly` is
never offered. Both scripts of `prioratska`, plus `змркалица`, `Löffelangst` and
`blorptium`, offered nothing. All four German imperative probes linked to their
lemmas, and typing `definatly` led directly to `definitely`. These 22 checks took
483–1,255 ms each, median 841 ms, with 65 public dictionary requests in total,
two to four per word, and no model calls. Seven further typos of everyday words
all offered the intended word first: `nähmlich`, `glüklich`, `beatiful`,
`zanimjiv`, `srecan`, and by a direct correction `becuase` and `begining`. An
eighth, `gramer`, offered only `gramercy`, because Wiktionary's title search did
not return `grammar`. This sample measures the dictionary alone. In the
[recorded correction](../tests/data/mozda_recorded.json), the second
judgement accepts `можда` and the normal note proceeds without this search.

On 2 January 2027 one to four invented typos of everyday words were tried
in each of 47 other languages, 107 in all. The intended word was among the
first three spellings for 93, and a verified headword for 82. Checks took 1.13
seconds at the median and 1.71 at most. Ten intended words never appeared.
Among them are French `demian` for `demain`, Spanish `ospital` for
`hospital`, Italian `aqua`, which is too short for a fuzzy search, Bulgarian `къшта` for `къща`, Turkish
`yarin` for `yarın` and Vietnamese `nguoi` for `người`. Most of these typos
were one edit away, so this is no estimate for real learner errors.

### Hunspell suggestions

Title and text searches miss easy typos such as `wierd`, `zelezo` and
`сутрда`. Hunspell is the standard spelling checker of LibreOffice and
Firefox, and its dictionaries carry each language's usual mistakes. Use it as it is and add no
correction rules. It also invents: `Rotmus` for `Rytmus`. So its suggestions
pass the same headword check as the titles, and phrases and split words are
dropped. The check proves that a word exists, not that it was meant:
`blorptium` offers the real word `corruptible`.

Rank titles and suggestions together by distance. Titles come first among
ties: on the held-out typos below, 31 intended headwords then lead the list, against
27 with suggestions first. Hunspell's own order is not used further.
It names `helyes` first for `hejes`, but five nearer spellings
precede it, and it appears seventh.

The binding blocks the whole program while it loads a dictionary or
searches, up to 270 ms in one call, and cannot be interrupted. It therefore runs in a
separate process that is ended when its time is up. Nothing stays loaded, so
the [server memory budget](decision-deployment.md) carries one dictionary for
2.5 seconds at most. Spylls, a Python version of Hunspell, peaked at
about 231 MiB with the Serbian Latin dictionary.

The public [LanguageTool](https://dev.languagetool.org/public-http-api)
service is not used, because it forbids automated requests and lacks Serbian.
Exa is not used, because it returns pages, not corrections.

Dictionaries are used for 47 of the 50 directory languages. None was found for
Kyrgyz and Tatar. Basque is left out because its dictionary takes about a
second to load on a development Mac. The Malay one is the older and smaller of
two: the newer knows about as many of the 2,000 commonest words, and most of
what it adds among common words is English, names and slang.

Uzbek writes the letters `oʻ` and `gʻ` and a separate mark `ʼ`. The reader's
input takes only an ordinary apostrophe, so suggestions are offered with one
and checked against the Wiktionary title that has the proper signs.

Each file is pinned and verified before use, and is downloaded at startup and
when a language is added, with three retries over about an hour. The
dictionaries keep
[their own licences](../docs/src/en/configuration.md#spelling-dictionaries),
several of them the GPL, and are never part of the app or its repository.

**Public sample, 2 January 2027.** The held-out typos and the short words were
chosen before any result was seen. The former are three each in French,
Spanish, Italian, Polish, Dutch, Ukrainian, Russian, Turkish, Czech, Hungarian
and Portuguese, and four in Swedish. The 42 typos in six languages helped to
choose their dictionaries; the 24 beside them were chosen before any result
was seen.

| Typos | Intended word in the first three, without Hunspell | With Hunspell | Offered as a headword, without | With |
| --- | --- | --- | --- | --- |
| 33 in English, German and Serbian | 30 | 32 | 28 | 31 |
| 37 held out in twelve other languages | 32 | 34 | 31 | 36 |
| 40 of three or four letters in thirteen languages | 0 | 31 | 0 | 31 |
| 42 in Azerbaijani, Finnish, Kazakh, Malay, Tajik and Uzbek | 26 | 34 | 22 | 37 |
| 24 held out in the same six languages | 16 | 20 | 15 | 22 |

One intended word left the first three: Finnish `kauppa` for `kaupa`, which
is still offered further down. Among the words still never offered are `kuća`
for `kucha`, Turkish `sürpriz` for `supriz`, Uzbek `kitob` for `kitb`, Finnish
`syödä` for `syoda`, Kazakh `достық` for `достк` and Tajik `ҷавон` for `чавон`.
Short words that lack only an accent fail most often: `nino`, `nar`, `sut` and
`gun` do not lead to `niño`, `när`, `süt` and `gün`, nor Tajik `руз`, `хаво`
and `дуст` to `рӯз`, `ҳаво` and `дӯст`. Eleven of twelve short inventions, such
as `vrop`, now offer unrelated real words. Twelve complete lookups took
0.49–1.76 seconds, median 1.12. Hunspell took 0.06–0.40 of that, alongside the
other requests.

**On the server, 2 January 2027.** The limit of 2.5 seconds follows the slowest
dictionary measured on the deployment host, Serbian Cyrillic. The time is that of
the whole separate process:

| Dictionary | Runs | Seconds |
| --- | --- | --- |
| Serbian Cyrillic | 6 | 1.22–1.89 |
| Serbian Latin | 3 | 0.99–1.40 |
| German | 2 | 0.30 and 0.57 |
| English | 2 | 0.23 and 0.28 |

Serbian Cyrillic spends 0.46–0.77 of that on loading and 0.66–1.00 on
suggestions. Without its answer `сутрда` offers `стран`, `страх` and `страшан`
in place of `сутра`. The other languages have not been timed there.

Whole lookups were timed there under two pairs of limits. With 1.2 seconds for
Hunspell and 2.0 in all, they took 0.75 seconds for `teh`, 1.26 for `wierd`, 1.39
for `Gescheft` and 1.84 for `zelezo`.

With 2.5 seconds for Hunspell and 3.5 in all, ten Serbian typos were tried: `сутрда`,
`железоо`, `хваал`, `пријатл` and `кнјига` in Cyrillic, and `prijatl`, `sutrda`,
`hvaal`, `devojak` and `skola` in Latin. The intended word was among the first three
for all ten and first for eight. `пријатељ` and `prijatelj` came third. Whole lookups
took 1.66–2.74 seconds and Hunspell 0.59–1.73 of that, and none was stopped.

### Matches in published text after a refusal

A dictionary may miss the intended spelling even when it supplies other
verified words. Unless an explicit lemma or correction is confirmed, search
running text too. Use [CirrusSearch](https://www.mediawiki.org/wiki/Help:CirrusSearch)
on Wikipedia with its one-edit fuzzy search for the whole word. Keep the
five-letter minimum for fuzzy search. Never generate candidate words
from spelling rules. Each language uses its own edition.
Serbian uses the Serbian edition and the Croatian edition in parallel,
with script conversion where possible. Allow two more seconds in total.
A slow or unavailable edition leaves any other results usable. When a
server reports that it is busy, leave that one alone for as long as it asks
and keep using every other edition of both Wiktionary and Wikipedia.

Read only highlighted alphabetic words from up to ten articles per edition.
Combine these with the checked fuzzy dictionary titles. Compare in the
learner's script, ignoring case. Rank by Damerau–Levenshtein distance
using RapidFuzz. Adjacent swaps count as one edit. Use no distance cutoff.
Script conversion can turn a single Cyrillic letter into two Latin letters,
and search can highlight inflected forms. Merge duplicates and break ties
by source, then search order. Verified headwords come first among ties.
Serbian articles take precedence over Croatian ones. Show three spellings
initially and offer the rest on demand.

Name each source. Link to the article under the edition's name and keep
the match and its provenance without storing snippets. A link supports
checking a spelling in context. It establishes neither language nor
meaning. Names, foreign quotes and errors can all match. Only dictionary
choices can carry the original card intent. DuckDuckGo receives the
original quoted word only if the reader follows the general search link.

**Public sample, 1 January 2027.** Twenty-five local checks with fresh
caches took 547–2,155 ms each, median 1,575 ms. The 116 Wikimedia requests
included 38 full-text searches on 23 inputs, adding 264–563 ms per
searched input, median 392 ms. Five searches returned busy errors.
No provider key, payment or model calls were involved. These timings
exclude the original answer and measure retrieval only.

| Input | Result |
| --- | --- |
| Serbian `priaratska`, `приаратска` | Both scripts placed `prioratska` from [Bartol Berislavić](https://hr.wikipedia.org/?curid=343139) first, then the unrelated `prigratska`. |
| Serbian `prioratska`, `приоратска` | The same Croatian occurrence came first. [Приоратски](https://sr.wikipedia.org/?curid=2552) ranked second for Latin input. For Cyrillic input the Serbian search was busy. The recorded responses from both editions place it second in either script. |
| Serbian `ljubkana`, `bakaluka` | [Ljubljana](https://sr.wikipedia.org/?curid=7750) ranked third and [Banjaluka](https://sr.wikipedia.org/?curid=133203) second. Both are two edits away in Latin. |
| German `Faust`, English `Hamlet` | [Faust](https://de.wikipedia.org/?curid=17095) and [hamlet](https://en.wikipedia.org/?curid=396395) came first. The verified [Faustkampf](https://en.wiktionary.org/w/index.php?oldid=90717874) ranked seventh. |
| English `hamelt` | `Hamel`, `hamelet` and `Hameln` came first. [Hamlet](https://en.wikipedia.org/?curid=13554) tied on distance and was available seventh under **Show more**. |
| `Löffelangst`, `blorptium`, `змркалица` | No leads. |
| Six registered typos, four spellings of `sveštenik`, both scripts of `zvizdovki` | All twelve targets appeared in the first three. Eleven ranked first. `svestanik` placed `sveštenik` third after two article spellings. The German search was busy for `Strase`, Croatian for `svestenik`, and both editions for `zvizdovki`. |
| German `Wähl` and English `recieve` | The explicit dictionary links to `wählen` and `receive` bypassed fuzzy search. The latter counts among the six registered typos above. |

### Web evidence after a refusal

On 30 December 2026 two independent web indexes each added a plausible
reading for **one of twelve** public inputs beyond the app's dictionary
choices. Both found the same English title. Neither added a German or
Serbian reading. Neither index is used automatically.

The comparison ran the dictionary on each word with a fresh cache. It
offered the bird lemma on four inputs and no choices on the other eight.
Each index received the same twelve quoted spellings, plus the verified
lemma in each script for the two unaccented bird queries. We inspected the
first three results per query. To count, a source had to use the exact form
in the selected language and support a reading the dictionary choices
lacked. A title can suggest a possible reading without proving intent.
We checked the linked sources for the counted readings by hand.

| Language and input | Dictionary alone | [Mwmbl](https://mwmbl.org/) | [Wiby](https://wiby.me/) |
| --- | --- | --- | --- |
| Serbian `prioratska`, `приоратска` | None | No results | No results |
| Serbian `zvizdovki`, `звиздовки` | `zviždovka`, `звиждовка` respectively | Only the Latin lemma search returned a [shared dictionary entry](https://sh.wiktionary.org/wiki/zvi%C5%BEdovka) | No results for forms or lemmas |
| Serbian `zviždovki`, `звиждовки` | Same two choices by script | No results | No results |
| English `Hamlet` | None | [Shakespeare's play and its protagonist](https://en.wikipedia.org/wiki/Hamlet) at rank 1 | [Play title](https://darkwing.uoregon.edu/~rbear/ren.htm) at rank 2, flanked by lowercase uses for a settlement |
| German `Faust` | Headword, no choice | [Legendary character](https://en.wikipedia.org/wiki/Faust) in English | English snippets about software, the tragedy and a surname |
| German `Bank` | Headword, no choice | English relatives such as [banking](https://www.nasa.gov/?p=949470) | Exact spelling in [English](https://calpaterson.com/bank-python.html). Neither index distinguishes a bench from a financial institution in German |
| German `Gift` | Headword, no choice | [English verb](https://www.eff.org/neongift) | [English noun](http://www.railgamefans.com/rbp/giftfaq.htm). Neither supports German “poison” |
| German `Löffelangst`, English `blorptium` | None | No results | No results |

Both indexes missed [Serbian prose using the inflection](https://anarhisticka-biblioteka.net/library/petar-kropotkin-uzajamna-pomoc-faktor-evolucije).
[Croatian usage](https://hrcak.srce.hr/en/file/136071#page=6) of `prioratska`
leaves Serbian usage open. Empty results on the inventions cannot establish
absence either. Quotation alone failed to exclude related spellings and
false friends. The manual screen admitted no unsupported readings. This
sample measures retrieval only, with no model or automatic acceptance.

From the deployment host, each request used a fresh connection. Times
include reading the response and exclude pacing. The dictionary alone
took 419–1,331 ms per word locally, median 632.5 ms. These are separate
measurements, with no end-to-end latency estimate.

| Index | Deployment host, first pass | Added readings | Search spend per added entry |
| --- | --- | ---: | ---: |
| Mwmbl anonymous | 14/14 responses, 63–202 ms, median 85.5 ms | 1 | $0 |
| Wiby | 14/14 responses, 403–604 ms, median 440 ms | 1 | $0 |
| Marginalia public test access | HTTP 429 after 237 ms on `prioratska`, stopped | Unknown | Unknown |

The first pass recorded only timings and result counts for Wiby.
We repeated the four nonempty searches to read their results, bringing
its total to 18 requests. No index received learner context.

### The verdict gate is read as it stands, never re-labelled to pass

Some counted hard errors card exactly the extraction their own fixture registers
as accepted, and behave identically to sibling fixtures the manifest already
lists as defensible; the difference between them is the registration, not the
answer. Re-labelling them would be an argued change to the manifest, and it is
never one to make in the same breath as accepting a feature the same run was
measuring — the party defending a result does not get to move the line it is
judged against. A manifest change is its own piece of work, argued on its own.

## Trust boundary

The parser normalizes harmless singular/list variation, drops an independently
malformed meaning and sanitizes the printed strings. The highlighted form must
be the plain example with bold spans added and nothing else changed, and must
not consume the entire sentence; the blanked form is then derived from it, so
the two cannot disagree. Adjacent bold spans separated only by whitespace are
merged into one contiguous span in preference to keeping them apart, and the
same outside-context guard applies to the result, so splitting every word
cannot bypass whole-sentence rejection. The claimed word relation is
reconciled rather than enforced. An admitted correction produces a typo whose
headword is the wording the answer analysed — the same wording its meanings,
examples and gapped sentence describe. A `same` claim contradicted by a differing
word produces morphology instead: a dictionary form for an inflected submission is
by far the commoner reading of that contradiction, and calling it a misspelling
would accuse the learner on a large share of everything they submit. The card is
the same either way; only what the entry says about it differs. A suggestion that
merely repeats the headword is dropped, because it would offer the reader the word
already carded.

The carded meaning's citation is trusted only as far as it is about the headword: the
headword's outer word — the noun of a phrase whose adjective may change after its
article — must stand in it unchanged, with whole words added before or after it, or
letters joined to its first word, as French `l'école`. A citation that names another
word (`die Bücher` for `Buch`), adds nothing, is missing, or is not a wording at all is
dropped, and the card prints the plain headword. No answer is refused over its
citation: a bare noun teaches less than a noun with its gender, but a lost card
teaches nothing, and no word list or ending rule in the app could say which article
is right. The other meanings are not checked, since the note does not card them.
Whatever the carded citation adds around the headword is set aside once, as the
answer is read, from the typed wording and from the suggestion, and everything after
— the relation, the suggestion, the misspelling and correction notices, the second
judgement of a corrected wording — compares the bare words. So an article typed before
the headword is never a misspelling, a typed wrong gender (`die Hund`) is the same
word, carded with its right article and no notice of its own, and a misspelling typed
with its article (`die Strase`) is judged exactly as `Strase` is. A unit cited exactly
as it is headed, as `das heißt` is, adds nothing, so its typed wording is compared as
typed. The suggestion is still offered as the answer wrote it, `die Straße`. A
headword the answer writes with its own article cannot be told apart from its
citation without a list of articles, so it is carded once and the note's identity
carries the article: an open defect, not accepted as a limitation, released by the
operator's decision (2026-11-30) because the measured prompt produced it in none of
twenty German noun answers. Such a note's card is right, but its audio is asked for the
wording with the article, and it is a different word from a bare save of the same noun.

The reader has room for one piece of advice about their spelling, and only the
correction field carries one. It is a consistency boundary, not an independent
spelling judge: a model can still call a misspelling morphology, so registered
typo fixtures and fresh review remain required.

**A declared correction is wording nothing has vouched for yet.** The relation
`typo` is the one claim that replaces the submission with another word, and the
note is then about that other word. Where the judgement refused the submission,
the claim alone used to be enough to discard the refusal — so an answer that
"corrected" the coinage `змркалица` into `сумралица`, itself not a word, stored
four cards under the second invention and told the reader they had misspelled it.
Neither the card contract nor the screen could see it: the payload was clean, and
the arm counted the fixture as withheld. The correction is therefore put to the
same judgement, and the refusal stands unless that wording comes back used.

**What the answers are known to get wrong, and what no contract catches.** The
structural checks bind the shape of a note, never its content, so these are found
by reading answers and not by any gate. The product accepts these as the free
pool's own quality, measured and not hoped for; the fixtures and the mandatory
review stay because the numbers move with the prompt.

An article can invert the sense of the unit it heads — `Zeit haben` glossed "не
иметь времени", `wissen` glossed "не знаю". The cause is a branch call rather than
a translation slip: a clause the answer should have read as text is read as a unit,
and the answer then names the positive lemma while glossing the whole clause,
negation included. Where the branch is right no card is made and nothing is
inverted. The prompt therefore asks for the heading, the translations and the
examples to be about one and the same wording, and reads a clause with its own
subject and finite verb as text.

An article can state grammar that is simply false: a wrong case, an invented
pronoun form, `es` described as `er`. It can give a confident etymology for a word
that has none. It can put
a table on an invariable word or print a bare part of speech. A forms table naming
case, tense or person is the one of these the prompt now forbids in those words:
naming a grammatical category in a table fell from 26% to 11% of tables when the
rule was stated, measured over 139 tables before and 56 after.

It can give the near-neighbour warning in one answer and not in another (`causal`
warned of `casual`; `wider` never named `wieder`), invent a collocation
(`wider Erwachten` for `wider Erwarten`), translate an example as its opposite
(`He was reluctant to sign the contract.` as «Он неохотно подписал контракт.»), and
let its prose slip into another language or script (`сыat по горло`, an English
example half in Russian). The prompt already asks for an origin to be left out where
it is not known, and the answers do not obey it. The operator accepted all of these
with the rest of this section on 2026-10-15.

These are article defects rather than card defects — the payload is usually clean
while the visible prose carries them — and the mandatory semantic review is the
only thing that sees them. Over a reviewed full tier, roughly half of a packet's
items carry a defect the reader would read and about a fifth one that reaches a
card they would drill.

**A card can teach something false while every field is filled and in the right
alphabet, and the operator accepted that on 2026-10-15 as the free pool's quality.**
The reviewed runs found it in between one note in nine and about one in five: a
citation form wedged into sentences that need another person (Bulgarian
`Той често разказвам…`), a word spelt in two scripts (`lepiх`, Latin with a Cyrillic
х), a Russian word inside a Serbian or Ukrainian sentence (`красивом`,
`ти розмовляешь`), a homograph read as another language's word (German `wider`
carded as English *wider*), a translation wrong or in the wrong language
(`приймать`, `вина` for `Verantwortung`), the false friend `неділя` carded as
«воскресенье, неделя», Serbian look-alikes carded with the Russian sense (`врач` as a
doctor, `сто` with no table), a real word answered as another (`Most` carded as
`meist`), and a sense chip whose content repeats the carded sense. No check the app
runs sees any of it. The specialised attestation model was measured as such a check
on Serbian equivalents and rejected (`decision-reverse-translation.md`), and a second
reading of each finished card by the paid model, at about a dollar a month and a few
seconds per card, was weighed and declined. The fixtures and the mandatory review
stay, because these numbers move with the prompt and the model.

For an explicit context request, the answer is not asked to
reproduce the sentence at all. It names the sense the unit carries there, the
words the unit is in that sentence, and what the sentence means; the backend
builds the contextual example from its own sentence and its own marking of it.
Nothing is copied, so nothing is compared and a rewrite cannot occur. The
translation is asked for and is not a condition of the card, because no card
field carries an example's translation. The parser does not verify morphology, infer the
linguistic boundary of a generated example, or decide whether prose agrees with
`kind`. The complete response is bounded at
16,000 characters before JSON decoding and segment filling. Streaming exposes
at most that prefix while draining any excess to provider settlement; the
settled pool call is rated as unusable, and a final oversized attempt cannot
make a note from its truncated prefix.

## The marking on an example is the backend's — 2026-09-09

Where the model's own marking of an example is unusable, the highlighted and gapped
forms are rebuilt from the submitted tokens against the sentence the answer wrote.
The two faults this covers are the same fault: the whole line wrapped in one span,
and one token marked of a two-token surface. The sentence and the wording asked
about are both the backend's, so the marking is the backend's too; only a sentence
the submitted tokens cannot be found in is beyond it, and the rebuilt marking faces
the same source-language test as the model's own.

Measured on the smoke tier, 55 attempts and 55 provider answers, with the workhorse
present (google-gemini-3.5-flash-lite 46, groq-gpt-oss-120b 8), so the pool was not
exhausted. Every deterministic contract passed, including "accepted unit examples
target less than the whole sentence"; registered units cardable 20/21, clicks 6/6,
bare units 9/9.

A fresh agent read all 42 items of the review packet. **The repair fired three times
and never mis-marked.** Each was a click on the backend's own carried context, where
the model had marked only part of the submitted unit: `steht auf`, `се вратио` and
`gave up` were each rebuilt so the bold covers the submitted tokens and nothing else,
with intervening words left outside the blanks. The stronger evidence is negative —
for two answers whose examples were target-language sentences with the source word
wedged in, the repair *declined* to rescue them and both payloads were refused
outright, so it did not turn a wrong-language example into a card.

**What this run does not establish.** The repair never fired on a model-invented
example, so "it marks a sentence that was never about the submitted word" is untested
rather than shown safe. The other half of the change — reporting a dropped contextual
sense instead of falling back to sense 0 — never fired either: every click returned
`context_sense: 0` and no sense was dropped.

Answer quality, on the same reading: 17 of 42 items carry a defect a reader would
notice and 3 of 27 notes carry one that reaches a card they drill. That is better
than the roughly-a-fifth this document records for the free pool, and none of the
three came from the parser. Two are Serbian sentences carrying a non-word
(`Моратите`) and a Russianism (`красивом`); the third is recorded below.

**A false friend confirmed on the card's translations field.** `неділя` was carded
with translations `воскресенье, неделя`. The Ukrainian word means Sunday; the word
for week is `тиждень`. This is worse than an article defect, because the translations
field is a card field and the fixture exists to catch exactly this. The false-friend
pair is not vouched for on the strength of this run — `стол` passed and `неділя`
failed — and the fault is accepted with the other card faults recorded above.

## The context sentence is not copied — 2026-09-09

The answer names the sense the unit carries in the reader's sentence, the unit's own
words as they stand there, and what the sentence means. The backend builds the
contextual example from its own sentence and its own marking. The letter-for-letter
comparison this replaced was the most common rejection in production — ten of fifteen,
almost all of them a capital letter or a doubled space — and it protected nothing the
card depended on, because the card never carried the copy.

Measured on the smoke tier. The prompt changed only where a context is supplied, so
the context-free fixtures kept their fingerprints and their answers; the six click
fixtures are what this run bought. All six answered, on the workhorse. Every
deterministic contract passed, clicks 6/6, "clicked context is example 1" 6/6,
"clicked surface exact" 6/6, registered units 21/22.

A fresh agent read all 42 packet items. Every click returned a correct sense, a
correct set of words and a correct translation, and each built a correct card —
including the German separated verb, whose front reads
`Er ___ jeden Morgen um sechs ___.` with the two pieces apart and the words between
them outside the blanks. Nothing the old comparison caught was seen slipping through:
the rewrite it existed to reject is now impossible by construction.

**What this run does not establish, and must not be read as establishing.**

- **The field was never load-bearing here, and a click cannot make it so.** In all six
  clicks the words the answer named were byte-identical to the submitted string, so the
  fallback would have built the same card. That is not a gap in the fixtures: the chip
  labels a reader taps are rebuilt from the sentence's own words, so a tap always
  submits what is already in the sentence. The case the field exists for is reached by
  the other road — a card rebuilt from an existing note is asked for under that note's
  headword, which is the lemma, with the note's context still attached. `aufstehen`
  against `Er steht jeden Morgen um sechs auf.` is that road, and it is pinned in the
  parser's own tests, where it is deterministic: given the words, the marking follows.
  What is measured on models is that they name the words correctly, which all six did.
- **The bench's `surface_exact` screen compares against the submitted string**, which is
  right for every fixture a tap can produce and would be wrong for one on that other
  road. Worth knowing before such a fixture is added.
- **The chosen sense lost its corroboration.** An answer that ignored the context used
  to fail the equality check; the index is now taken on trust, and all six returned
  `0`, which is also the fallback. The run says nothing about a non-zero selection.
- **A missing translation no longer rejects the answer**, because no card field carries
  an example's translation. Asking for a field nothing reads is left standing and
  recorded rather than defended.

Answer quality on the same reading: 23 of 42 items carry a defect a reader would
notice, and 4 of 29 notes one that reaches a card. Two readers with different
thresholds counted this and the run before it, so that is not a measured regression.
Three of the four are the free pool's already-recorded Serbian and Ukrainian failures
on the same fixtures, `неділя` among them, the fixture built to catch that false
friend having failed it twice.

## What a rejected payload is worth — measured in production

Fifteen payloads were rejected between the service's first boot on 21 Aug 2026 and
8 Sep 2026. Each was replayed through the parser with the language row and the target
the app uses, and fourteen carried content a reader would have accepted: a copy of the
context sentence that missed by a capital letter or a doubled space, a whole line
wrapped in one bold span, one token marked of a two-token surface. The exception —
examples written in the target language — is the only one a reader would have refused,
and the paid answer bought on that occasion was unreadable too.

So the verdict of the parser says little about the article behind it, which is why a
payload the app cannot read does not buy a paid answer by itself, and why the repairs
above address exactly those shapes. Ten of the fifteen were the letter-for-letter
comparison of the context, which no longer exists.

## The chip is named by the answer — 2026-09-09

Measured on the smoke tier after the change, with six click answers bought fresh
because the change alters what a tap submits. Every deterministic contract passed,
clicks 6/6, the marking of the context 6/6.

**The lemma tap is now the road that is measured, and the field that serves it is
load-bearing at last.** A tap submits the chip's name — the answer's dictionary form
— so `aufstehen`, `give up` and `вратити се` reach the model with the sentence
attached, and the submitted word is not in that sentence. All six named the sentence's
own words correctly, and removing that field from the three lemma payloads leaves them
with no card at all: the cards exist because the answer named the words.

A tap on a dictionary form also returns the unit's parts — `auf` + `stehen`,
`give` + `up`, `вратити` + `се` — and they are worth having, so the screen that
required a click to carry no components now requires it only where the tap submits
the words as they stand.

**Costs recorded rather than accepted.** The reader's chip is no longer guaranteed to
be a word of the sentence, and one answer in the packet truncated `ићи се` to `ћи се`.
Such a chip stands, and is judged when it is tapped. The `context_translation` field is still read by
nothing, and two German answers rendered `jeden Morgen` as "каждый день"; the reader
pays nothing today, and would if that field were ever shown.

Answer quality on the same reading: 21 of 42 items carry a defect a reader would
notice, 3 of 29 notes one that reaches a card — in line with the run before it, and
none of the three from this change. `неділя` was carded as "воскресенье, неделя" for
the third consecutive run: the false-friend fixture is not vouched for, and saying so
a third time is the point of recording it.

## What would re-open this

- Another production-prompt revision, because both the branch and answer-shape
  measurements are prompt-bound.
- The pool's primary model changing.
- Repeated learner-visible invented forms. The first response should be prompt
  and model evaluation, not hardcoded morphology.

## Why a combination never consumes its words

A word which a combination claims keeps its own chip, so the chip list holds
both the phrase and each of its parts. Tapping the phrase looks up the whole
construction; tapping a part looks up that word alone. Both are useful, and the
learner chooses.

This is what makes an imprecise phrase boundary cheap. When an answer omits an
obligatory reflexive particle, drags in an auxiliary or lemmatises a piece, the
phrase chip is merely less good — no lookup disappears, because every word is
still there on its own. The prompt therefore states the surface rule once and
does not spend paragraphs defending a boundary whose cost is now bounded.
