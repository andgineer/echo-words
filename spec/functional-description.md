# echo-words — Functional Description

The source of truth for *what* to build. Together with the
`decision-*.md` records it is the complete specification for the
project.

## Purpose

A personal vocabulary assistant. The user types or pastes a word or
short phrase in one of the configured source languages into a small web
app — a PWA pinned to the phone's home screen, or the same page in a
desktop browser — and gets back, within seconds, a rich explanation in
the target language (Russian): translations, usage, origin, examples.
At the same time a compact flashcard is added automatically to the
user's Anki collection (synced to their devices via AnkiWeb), so every
word looked up during the day becomes review material with zero extra
effort.

## Design goals

The four requirements every design decision is weighed against:

1. **Several source languages, one Anki deck per language.** Adding a
   language is a configuration change, never a code change.
2. **A maximally light backend whose home is an always-on Oracle Cloud
   Free Tier micro instance** (`VM.Standard.E2.1.Micro`, 1 GB RAM +
   swap). Anything that cannot run there is out of the design; the
   user's laptop is a development environment, not a deployment target.
   The backend keeps **no database of its own**: everything worth
   keeping is already in the Anki collection, so state that is not a
   card lives in memory and is expendable on restart.
3. **Rich, dictionary-beating explanations from an LLM.** A plain
   dictionary answer is not enough — that is the reason this project
   exists. Free models often struggle with Serbian; which model tier
   each language needs is settled by experiment
   (`spec/decision-llm-backend.md`), not by assumption.
4. **LLM access goes through the author's own `llmbroker`** — its
   free-tier model pool for ordinary lookups, its paid direct client for
   recovery and explicit paid requests. Everyday study works without a
   metered API. Deeper articles, Deep translation and chat use the same
   paid model.

## System context

- **PWA — the only user interface.** A chat interface, whether a Telegram
  bot or a self-hosted Mattermost server, is rejected — see
  `decision-interface.md` and `decision-chat-interface.md`. A small app
  served by the
  backend itself: a source-language selector (the choice persists
  between visits), an input box, the completed answer, playable
  pronunciation, and a history of recent words. Installed on the phone
  via "Add to Home Screen"; opened as a normal browser tab on the
  computer. The app is reachable **only inside the user's Tailscale
  tailnet**: `tailscale serve` publishes the backend's localhost port
  as HTTPS with an automatic certificate, and tailnet membership *is*
  the authentication — no login page, no auth code, no public exposure.
  Single user by design. On iOS the share sheet cannot target a PWA
  (Safari lacks Web Share Target); copy/paste works as anywhere, and
  the documented share-sheet path is a one-time iOS Shortcut that POSTs
  the shared text to the API over the tailnet.
- **Backend** — a single headless service whose home is an always-on
  micro instance (1 GB RAM + swap). It serves the API and the built PWA
  on a localhost port that Tailscale proxies; nothing else is exposed.
  No public IP, domain, or certificate management is needed. It stores
  **no database**: the Anki collection is the only durable state it
  keeps, alongside cached audio and voice models — everything else
  (recent answers, counters) is in-memory and expendable.
- **LLM** — one cascade, not a per-language choice. Both steps are plain
  text→text calls through the author's `llmbroker`: the **free-tier model
  pool** streams (many free, rate-limited models with automatic
  failover) and takes ordinary lookups, while a **paid frontier model**
  streams through llmbroker's *direct client* behind it. The paid step is
  reached on latency (the pool did not finish the answer inside its
  attempt budget), on a reverse lookup asked before anything else that the
  pool's main model did not answer, and on explicit requests for deeper
  analysis, deep translation, chat or a card rebuild. The free pool is
  un-metered. Paid calls are capped and optional for ordinary lookups.
  The per-language benchmarks for lookups are recorded in
  `spec/decision-llm-backend.md`.
- **Anki** — a server-side Anki collection maintained by the backend
  itself through the headless Anki Python library (pylib) — no Anki
  application and no AnkiConnect run next to the backend. The backend
  adds notes to its own collection in-process and synchronizes it with
  **AnkiWeb**; the user reviews in AnkiDroid / AnkiMobile / Anki
  desktop exactly as before, syncing from AnkiWeb. (Decision record:
  `decision-spaced-repetition.md`.)

## Core flow

1. The user picks the source language from a row of buttons above the whole
   screen (the row remembers the last choice, and filters both the input and
   the rail of analysed words) and submits exactly the word, expression,
   fragment or text they want analysed. A lookup-only request — the answer and
   audio arrive as usual but no Anki note is created — is made by prefixing the
   text with `?`. A leading `!` asks for the text to be read as the target
   language instead of the selected one (item 2), and the two shortcuts combine
   in either order.
   Every compact answer ends in one hidden discriminated payload, and the
   prompt that asks for it carries only the branches the request can still be
   in. A single source word is a known vocabulary unit, and so is a tapped
   chip: those are asked with the unit contract alone, since nothing about
   text can apply to them. For an ordinary multi-word submit-box request the
   branch is unknown, so that prompt carries both and the model decides, in
   that same answer, whether the input is one lexical `unit` or `text`
   containing units; no punctuation or word-count classifier and no
   preliminary model call exist.
   The boundary is semantic rather than grammatical and deliberately
   conservative. An ordinary utterance with a freely chosen participant,
   current argument, time, place, degree or other surrounding event detail is
   text even when it contains a reusable lexical unit. A finite clause with a
   particular subject, object, complement, experiencer or subordinate
   proposition remains text even when a fixed expression occupies most of it;
   the expression is offered separately as a combination. Uncertainty between
   a whole-clause unit and text containing a unit resolves to text. The only
   finite-clause exception is a conventional fixed formula whose whole wording
   is reusable as-is; genuinely borderline reusable short formulas may still
   reasonably take either branch.
   Borderline reusable chunks are expected; the backend does not overrule the
   returned branch from article wording or an exact dictionary-boundary check.
   A unit answer shows the full dictionary article. A bare word shows every
   target-language-distinct sense and cards the most common one; a set
   expression explains both its meaning and its components and cards the
   expression itself. A text answer translates and explains the whole text,
   makes no note, and offers every source word as a chip, with a chip for each
   non-overlapping lexical combination alongside them.
   Tapping any chip submits the chip's visible label with explicit unit intent
   and the context stored on that chip. A chip under text carries the complete
   submitted text, except a combination that leaves the text no further word,
   which carries none and is a bare lookup; a sense chip carries one of that
   sense's examples exactly when it fits the 500-character context bound, and
   otherwise becomes a bare lookup; component chips under a set expression
   preserve every word-shaped part in expression order and carry the first
   example of the expression's carded sense. A chip whose context holds no
   word beyond the chip's own words is likewise asked and carded as a bare
   lookup of its label. A combination's own words are the words of the text it
   spans, whatever name the answer gives it, and words are compared however
   often they repeat and whatever their letter case, punctuation or script (a
   Serbian word is the same word in Cyrillic and in Latin). A formula such as
   `Bis gleich!` read as text offers its whole wording as a chip, and a text
   such as `fährt Rad` offers a chip spanning all of it named by its
   dictionary form, `Rad fahren`: either sentence would leave the card no word
   outside the unit. A context with even one further word is used as it
   stands. The model must then return a unit answer. A context unit
   answer leads with the sense used there, keeps the remaining senses below
   it, and cards the named sense (the first retained sense if the index is
   unusable). After a note is successfully saved, its selected sense is omitted
   from the visible chips; a sole carded sense leaves no chip row. A lookup or
   failed save keeps every sense available. Selection follows the sense used
   for that answer's note, never a comparison of chip wording.
   The raw submission remains the history entry and the PWA audio target. The
   validated dictionary headword returned by a unit answer is the identity
   used by the note and its Anki audio. This is what lets an inflected or
   separated chip such as `gave up` become a note for `give up` without
   rewriting what the user submitted. Spelling correction remains a separate,
   advisory control. The card prints that headword as a learner memorises the
   carded sense — a noun with its article in a language that puts an article
   word in front of nouns (see "Anki cards") — and the identity stays the headword alone:
   the spelling relation, the judgement, the reference lookups, the chips, a
   rebuild, the audio and a question asked about the entry are all about
   `Hund`, while the card reads `der Hund`.
   A headword keeps punctuation that is part of its chunk — the `!` of
   `Happy birthday!`, the `?` of `Na und?` — and drops a mark that merely came
   with the copied words, such as the full stop of `im Angebot sein.`. Which is
   which is the answer's judgement: the backend neither strips nor classifies
   it, and the card shows the headword as the answer wrote it. Whatever the
   backend checks or looks up about a headword reads its words without the
   punctuation at its edges. A mark there never costs the card. Inside a
   headword a wording carries the hyphens and apostrophes its words are
   written with (`mother-in-law`, `don't`) and one mark more: a comma between
   two of its words — `No, thanks`, `Danke, gleichfalls`, `Well, well, well`.
   That comma stands only where the answer itself marks the whole wording,
   comma and all, as one stretch of one of the card's examples, as a formula's
   own sentences do and dictionary notation such as `Hund, der` or
   `laufen, lief, gelaufen` never does. Marks the backend puts in a sentence
   itself are no such evidence, the reader's own sentence included, so a chip
   tapped in a sentence cards a formula only where one of the answer's own
   examples marks it. Every other mark inside a headword costs the card: a
   semicolon or slash joining alternatives (`bank; banks`,
   `give up / give in`), a comma that opens an ending (`der Hund, -e`), and a
   mark glued between letters (`Gute.Nacht`). A correction the answer suggests
   never carries a comma between its words, so one written as notation
   (`Hund, der` for `Hnud`) is not offered. A headword and a submission that
   differ only by marks at their edges or by a comma between their words are
   one spelling, never a correction; and the dictionary, the encyclopedia and
   the recordings are asked about the wording without the marks at its edges.

2. The backend validates the input against the selected language's
   allowed script (Latin with accented letters — café, naïve, Straße —
   for English and German; Latin or Cyrillic for Serbian) and length
   within a small limit. Punctuation clinging to the edges of a unit is
   dropped before it is judged, because a shared selection carries it:
   “Straße.” is the word Straße. Inside a unit only letters, spaces, hyphens
   and apostrophes are taken; a unit asked about as one — a tapped chip —
   also keeps a comma between two of its words, so a chip that asks about a
   carded formula again (`no, thanks`) is asked with it. Every other mark
   inside a unit is refused, and so is that comma in the names the answer
   proposes for a text's chips and an expression's parts and in the words a
   reverse lookup finds: a text's chip whose proposed name carries it is named
   by the words it spans (`Danke gleichfalls`), and such a part or such a word
   is left out. Running text is held to the same
   script rule word by word — so it keeps its commas, digits and
   quotation marks — and to a longer 500-character length bound, the same one
   that caps the context a suggested unit is submitted with. Anything else —
   including a language code not present in the configuration — gets a
   short hint instead of an LLM call.

   **The tab chooses the deck and the language being learned; what was typed
   may still be in another language.** Three things can say so, and no code
   ever reads a word's letters to guess:

   - *The reader.* A leading `!` has the text read as the target language,
     whatever it is written in and with no check of its letters; only an empty
     text and one over the text bound are refused.
   - *The alphabet, where it cannot be confused.* Text holding a letter of an
     alphabet the target language writes and the selected one does not —
     Cyrillic on the English tab with a Russian target — can only be the
     target's, and needs no `!`. Text in an alphabet the selected language
     alone writes is never read as the target's. Whole alphabets decide and
     never single letters: a keyboard for one language types another with its
     own letters, so a letter proves nothing. A target language the directory
     does not carry has no known alphabet, and there only `!` and the answer
     decide.
   - *The answer, where the alphabets overlap.* The answer to anything typed
     also names the language the typed text is written in: the selected
     language for any word or form of it however rare, any national standard,
     any misspelling and any letters a foreign keyboard put in place of missing
     ones, and another language only when the text cannot be read as the
     selected one at all. It costs no call of its own. A chip is never asked:
     its text comes from the app's own answer.

   **Text read as the target language is looked up in reverse** by one call,
   before anything else is asked. A word or a fixed expression comes back as
   the selected language's words for it — one for each meaning that needs a
   different word, the commonest first, each with one everyday sentence using
   it — and an inflected form or a slip of a letter or two is read as the word
   meant. The first is carded, with its sentence as the front of the card, and
   the entry becomes the entry a tap on a chip for that word would have made:
   its rail label, card, audio, controls and messages are all about that word,
   the typed word is never spoken, and every later run of the entry starts
   from that word. Only its heading says what was typed («стол → table», or
   «сотл → стол → table» when the typed text was read as another word). The
   other words are the entry's chips and stay its chips through every later
   run; a lookup that found one word keeps that word's own sense chips.
   Running text comes back as one translation into the selected language, and
   that translation goes down the ordinary text path: explained, no note, a
   chip for each unit in it. Text needs no list of equivalents, because its own
   context picks the meaning. While the lookup runs, the entry says the text
   is being translated. When the lookup finds no word of the target language
   in what the reader explicitly asked to be read as one, the entry says so
   and nothing is stored.

   **Where the answer names the target language**, the reverse lookup is the
   last resort: a wrong one throws away the word the reader wanted, and a
   missed one costs a tap. It runs only in an alphabet both languages write;
   text is looked up, and a single word only when the standalone judgement
   also finds it unused in the selected language, because the named language
   alone still takes a rare word of the tab spelled like a common target word
   for the target's. The selected language's answer is kept in hand meanwhile
   and is the floor: when the lookup finds no target word, or no model answers
   it, or only a pool model other than the main one does, that answer goes on
   exactly as it would have, with nothing asked twice.

   **Where the answer names another language the reader has a tab for**, the
   entry moves to that tab and is asked again there, once, by that language's
   own rules; the page follows it when the reader is still looking at it.
   Croatian or Bosnian named by the answer counts as Serbian for a reader who
   has a Serbian tab and no tab for the language named: the models name words
   both languages spell alike by either, and to that reader they are one
   language. **Where it names a language no tab teaches**, the answer stays as
   written under a heading that says what it is («Перевод с французского»),
   with no card, no chips and nothing spoken, and the selected language's
   judgement withholds none of it.

   **A single typed word the selected language refuses**, in an alphabet both
   languages write, is offered the target reading with one tap. The tap
   submits the same word with `!`, keeping a `?`. A chip is never offered it,
   and neither is a word whose lookup has just answered that it is no word of
   the target language.

   **The empty field says what the tab takes**: both languages by name where
   their alphabets differ («Русский или английский»), and the shortcut where
   they overlap («Текст или !русский текст»).
3. The word immediately appears in the answer area as a pending entry
   ("⏳ *word* …"), so the user sees the request was accepted.
4. The entry fills in as the free-pool answer arrives over the server-sent
   event stream. Ordinary lookups go to two distinct models in the **free
   pool first**, and the first *complete* answer wins. What is on the page
   until then is provisional: it comes from whichever of the two started
   talking, and when the other one finishes the whole answer first the page is
   cleared and shows that answer instead. Text from two models is never
   spliced. The request moves to
   the **paid model** when the pool does not deliver a *complete* answer
   within the latency budget — whether it never started or started at
   once and then kept going — and the user sees a slower answer, not an
   error. An answer that arrives in time but carries no usable hidden
   payload — an unusable unit or text branch, including a text verdict for
   an explicit unit-intent request — is not complete either: a free model
   that writes a good analysis and then botches the payload costs the user
   the requested result, which is the point of the request. That answer is
   rated down, so the router learns which model does this, and then **the
   same pool request is asked for another whole answer**. It has more than
   one to give: the models it raced are still holding what they wrote, and
   the ones it never reached are still open to it. Each further answer is
   judged the same way and rated on its own account, all of them inside the
   one latency budget the request was given.
   **A payload that no answer of that request could carry does not buy a
   paid one by itself.** The article is worth reading even when the card
   behind it failed, so it stays on the page, the entry says the card
   failed, and the paid answer is *offered* — spending it is the user's own
   decision. The verdict being appealed is about the hidden payload, and a
   payload the app cannot read is far more often a sound article with one
   botched field than a bad answer; buying a second answer on that verdict
   spends the daily cap and a second budget of waiting on a coin flip, and
   throws away an analysis the user was already reading. Only the pool
   failing to answer at all takes the paid step without being asked,
   because then there is nothing on the page and nothing to judge.
   A reverse lookup asked before anything else is the same case and takes the
   same step: an answer the pool cannot make usable is bought from the paid
   model without asking, because nothing is on the page yet. **Which pool model
   answered a lookup matters too**: the pool's other models card wrong words
   where its main one does not, so a lookup asked before anything else that one
   of them answered is set aside unseen and bought from the paid model the same
   way. The set-aside answer stands only when the paid step is unavailable or
   gives no usable lookup. A lookup asked because the answer named the target language
   buys nothing: the selected language's answer is in hand, so a lookup another
   pool model answered counts as none, and a refused word is still offered the
   target reading with one tap. Which pool models are main is the operator's
   setting; by default it is the one model the lookup was measured on.
   **Nothing already written is cleared to make room for a step that has
   produced nothing yet.** A paid answer reaches the page only once it has
   arrived whole and can be read, and it replaces what was there in one
   stroke, so text from two models is still never spliced. A paid step that
   fails, or that answers as unusably as the one it took over from, leaves
   the user with the analysis they were already reading rather than an
   empty page. Which model answered is visible on the entry, and the card
   is built from whichever answer arrived. Every rejected payload is logged
   with the reason it was rejected and the payload itself, since nothing
   else keeps it.
   The step-up is failure recovery, not part of the normal latency path.
   The paid model starts a new attempt with the same full complete-answer
   budget as the pool; time already lost waiting for the failed pool does
   not make the paid model capable of answering faster. A recovered request
   may therefore take two complete-answer windows end to end. This is the
   explicit emergency exception to the normal latency target, not a shared
   deadline split between the two models.
   **How fast the first token arrives decides nothing.** It is the easiest
   number in the system to look good on and the least related to what the user
   waits for: a model that emits one token immediately and the rest over a
   minute has answered slowly. It buys a lane the right to be the visible one
   and nothing more — the race is settled on the first *complete* answer, and
   only a complete answer is judged, carded or rated.
5. Words are processed one at a time, in the order submitted — never as
   parallel LLM runs.
6. The LLM produces both outputs in one generation: the full visible
   article and one hidden `unit` or `text` payload. The payload is never
   shown. A unit payload contains the validated dictionary headword, its
   claimed relation to the submitted spelling (`same`, `morphology` or
   `typo`), the advisory spelling suggestion, every target-language-distinct
   sense, a marked-up form for every example, the contextual sense when
   applicable, and expression components. Every sense also carries its
   citation: the unit as a learners' dictionary cites it in that sense. The
   same request is made of every language. The plain sentence and the blanked
   form are both derived from the marked-up one, so an example carries its
   sentence once and the three forms cannot disagree. A text payload contains
   only proposed multi-word lexical combinations. Each proposal keeps a distinct
   unit separate and copies every lexical surface piece token for token from the
   submitted text in its original script and capitalization. The backend builds
   the visible chip list from those proposals **and** every submitted source
   word, so a word which a combination also claims still gets its own chip.
   A complete response is
   limited to 16,000 characters before JSON decoding or chip filling. No
   attempt exposes more than that prefix; excess output is drained so the pool
   call settles and can be rated down. An oversized free-pool answer is unusable
   and takes the ordinary paid fallback, while an oversized final attempt cannot
   create a note from a valid-looking truncated prefix.
7. In parallel with the LLM call, the backend obtains audio for exactly the
   submitted text. Once a unit answer supplies its dictionary headword, that
   audio is reused for Anki only when the NFC-normalized strings are exactly
   equal, including case; otherwise the backend separately obtains audio for
   the carded headword. Context audio is a third, independent path where a chip
   carries surrounding text. After generation, every outstanding role is
   resolved concurrently under one shared hard maximum of ten seconds; a
   timeout or failure yields the corresponding missing-audio status and cannot
   hold storage or completion for the old per-role timeout.
8. When generation completes, the entry gains its submitted-text
   pronunciation. A usable unit answer creates one note unless the request is
   lookup-only; a text answer creates none. Every accepted note generates all
   four templates. The collection lives in-process, so adding a note cannot fail because
   Anki is not running; delivery to other devices happens through the debounced
   AnkiWeb sync.

Finished and in-progress entries live in a server-side history (see
"UI actions"), so closing the app mid-generation, an interrupted event
stream, or opening the page on another device never loses an answer
while the backend is up.

## Analysis content (the answer)

The answer contains, in this order:

- **Translations into the target language** (Russian by default; the
  target language is an app-wide configuration setting), ordered by
  likelihood in everyday speech, and nothing in front of them: the
  answer opens on the meaning, because that is what was asked for. A
  register mark (neutral / colloquial / formal / slang) follows the
  translation it belongs to, where it matters. The part of speech is
  never named — it costs a line at the top and tells the reader what
  they already knew.
- **Forms**, when and only when the word changes shape in a way the
  reader has to recognise or produce. A compact table whose cells are
  short everyday phrases with their translations: the phrases carry the
  grammar, so no person, number, gender, case or tense is ever named.
  An invariable word gets no table at all — the section is a signal, not
  a fixture.
- **Usage notes**: typical collocations and prepositions, common
  confusions with similar words, countability when relevant.
- **Origin**: if the word was borrowed into the source language from
  another language, a short story of where it came from and how it
  traveled; otherwise a one-line note on origin. No forced etymology
  essays for native words.
- **Examples**: 2–4 short sentences from everyday contexts, each with a
  Russian translation.

Additional behavior:

- If the input looks misspelled, the card is made for the corrected wording and
  the entry says so above the analysis — or no card at all, when the answer would
  not correct the spelling it calls wrong; if the wording is not used at all, no
  card and no article are made. See "Spelling: the card carries the word that
  was analysed".
- For idioms and phrasal verbs: the meaning, literal vs figurative sense,
  and typical situations where it is used.
- The answer stays compact (~3,500 characters at most) — it is a
  lookup, not an essay.

**A running-text answer** is a different shape: the text rendered whole
in the target language, then a short list of what is hard *in this
particular text* — a construction, the word order, a case or a mood, a
set expression, a word that is not what it looks like. It is never a
word-by-word walk-through. Its hidden payload proposes every clear
multi-word unit worth learning whole, with no numerical cap and an empty list
when none qualifies. The backend maps each usable proposal to the source
occurrences, displays those exact inflected forms in source order, ignores an
unmatchable proposal, resolves overlap in favour of the first proposal, and
adds every source word as its own chip whether or not a combination claims it.
Repeated occurrences stay separate.

## Spelling: the card carries the word that was analysed

Two different failures live here, and they need different answers. A **misspelling**
means a real word was meant and written wrong. A **coinage** means no word was meant
at all — a string that is merely well formed, which a model asked for a dictionary
article will invent one for, complete with origin and usage examples. Measured on the
free pool, an article prompt refuses none of six such strings; the paid models refuse
none either. Intelligence is not the lever here, the question is.

**A unit submission is judged by a pool call that does nothing else.** It asks
whether the submitted wording is used — and where — and answers with that and nothing
more. A refusal means no article, no card and no audio, and the entry says the wording
is not vouched for. Rarity is never a reason to refuse; wording real speakers use in
any register, field, dialect or period is used, however uncommon.

**The question is asked apart because the framing is what decides the answer.** The
same instruction, on the same free pool and the same fixtures: prose inside the
article rules withheld none of six coinages, a verdict at the head of the article call
withholds two, and the standalone question withholds three to six over six samples. A
model already writing a dictionary entry has an entry to produce; asked on its own it
has nothing to produce but the judgement. Rare real wording survived every run of all
three. What the standalone call reaches are the well-formed compounds nobody says —
`Fahrradsuppe`, `Löffelangst` — which the article's own verdict never withheld and
this one refuses in most runs, though not in all of them.

**Only a unit submission is judged at all.** The question is about one lexical unit,
so it is asked only where the submission is one — a tapped chip, or a single word. A
submit-box request the model reads as text is not judged by anything, and the reader
gets its translation and a chip for each source word. Over three registered word-list
fixtures — two content words with no unit between them — that is what happens: none
was carded as a dictionary entry and each left the reader its chips. What this leaves
unguarded is a multi-word submit-box submission the model answers on the unit branch:
it is carded with no judgement anywhere in the loop, and the branch decision is the
only thing standing behind it.

Nothing is shown until the wording has been vouched for: the complete article is held
and released only once the judgement lands, because briefly showing a fabrication and
blanking it afterwards is the reader having seen it. The judgement is one line and
normally arrives first, and the two calls run together, so the reader waits for the
slower of the two rather than for their sum. A judgement that never arrives is treated
as no objection: closing on the model's silence would refuse real words, which is the
worse error. The question about a correction fails open the same way, and it is the
same choice made twice — a correction nothing could be asked about reaches the reader
rather than being withheld on a refusal the answer itself disputes.

**A judgement about the submitted wording is overruled only by a correction the same
question vouches for.** The judgement refuses four of six registered misspellings —
being unused is what a misspelling is — so taking it at face value would answer every
typo with "no such word" instead of the correction. An answer that declares the
misspelling is about another wording, and that wording is what the note would carry,
so it is asked about in its turn. `receive` and `Straße` came back used and their notes
stood; `сумралица`, offered as the correction of the coinage `змркалица`, came back
unused and nothing was shown — the one case where the refusal used to be discarded
with nothing put in its place, and four cards for an invented word were stored under a
second invented word. The extra question is asked only on that path, and only where
the first judgement refused.

**A refused word can still lead to a new lookup.** For a single word typed
in any language, the refusal can offer dictionary headwords in the same
language and script. Where English Wiktionary has no section for the
language, article matches and the web search remain. A verified, explicit dictionary correction
or lemma takes priority. German `Wähl` can point directly to `wählen`
without calling the form a mistake.

Otherwise, for a single word of at least five letters, combine
Wiktionary's fuzzy title matches and Hunspell's spelling suggestions with
Wikipedia's whole-word fuzzy search. For three or four letters use Hunspell
alone. Of the titles and suggestions, show only those confirmed as dictionary
headwords. The dictionary Hunspell needs arrives in the background for every
language the reader has. A lookup never waits for it, and a language without
one keeps the other two sources.
Order the spellings by the number of edits from the submitted word in the
learner's script. Distance determines order only. Show the closest three
distinct results. When there are more, **Show more** reveals the rest of
the results already found. If a source fails or times out, keep suggestions
from the others and retry the unavailable source on the next lookup.
Keep the original refusal and any offer to look up a target-language word
visible.

Label dictionary words and unverified article matches separately. A
verified headword takes precedence when both sources offer a spelling.
A dictionary choice like `Straße` or `Strafe` for `Strase` opens a separate
entry with the original card or lookup-only intent. The usual usage check
still applies. An article match needs no dictionary entry. Show the edition
and a link to the source. An exact match links only to the article. A
different spelling opens a separate lookup without a card. For Serbian,
include Croatian articles with a warning that these do not establish
Serbian usage.

No selection starts another search for alternatives. The refused entry
has no note or playable audio. A web search link lets the reader search
the original word even on a service failure or for shorter words. Only the
word goes to search, never the learner's context, history or notes.

**A note is stored only for the wording its answer analysed.** Where the answer
analysed another spelling, the card is for that word — applied, not offered, because
a note pairing the learner's spelling with another word's meanings, examples and gap
teaches a word no sentence on it contains. Nothing is silent about it: whenever the
entry is about wording other than what was submitted, it says so above the analysis,
for a lookup and a failed card as much as for a stored one, and the card's own
deletion removes what was stored. Only a misspelling the answer declares is *named* as one — a dictionary lemma
for an inflected form is the ordinary case, and calling it a typo would accuse the
learner on a large share of everything they submit. Whatever the carded sense's
citation adds around the headword — an article — is set aside from the typed wording
and the suggestion before they are compared, in every language. So a noun typed with
its article (`der Hund`, `la maison`) or with the wrong one (`die Hund`) is the same
word, whatever the answer calls it, and a misspelled noun typed with its article
(`die Strase`) is judged exactly as the bare misspelling would be. A unit cited exactly
as it is headed — `das heißt`, `die Wahrheit sagen` — is compared as typed. The parser keeps the analysed
headword and drops a suggestion that merely repeats it.

**An answer that calls the submission misspelled and still heads itself with that
spelling cards nothing.** Its only card would teach the spelling the same answer
calls wrong. The article stands, the entry says the wording looks misspelled, and
the correction stays one tap away. The prompt asks for the citation in the heading, but
nothing verifies the visible heading against the stored wording: the card is bound to
the parsed answer, not to the prose.

Where the answer analysed the submitted wording and still names another spelling, the
card is the learner's and the entry offers to replace it with the other one.

**A declared misspelling is handed to the paid model, and a refusal is not.** The
paid models are measurably better at exactly one thing here: six of six registered
misspellings corrected against the pool's four. They withhold no coinages at all, so
a refusal sent up for review would be overturned by the weaker judge of the two, and
it stays with the pool. Ordinary wording never reaches the paid model. The cost is
therefore one paid call per suspected misspelling, inside the daily cap, and none for
the vast majority of submissions. Stepping up on this policy is not a complaint about
the answer, so the pool model that produced it keeps its rating.

**A card sentence must be written in the language being learned.** An example whose
sentence is in the target language with the source word wedged into it — "Мы должны
receive письмо" — is a card front that teaches nothing, and answers produce them. The
prompt asks for the sentence to be written entirely in the source language and in one
script from end to end.

Behind that, the sentence outside the highlight is tested for the letters of the
**configured** target language that the source language does not spell, and an example
failing it is dropped; an entry left with no usable example is unusable, and takes the
road every unusable payload takes.
The target language is configuration, so the test follows it rather than assuming
Russian: with a target the language directory does not know, its alphabet is unknown
and no letter test runs at all.

How much that catches depends on the pair, and on the two alphabets rather than on
the two scripts: what a language writes is the directory's, letter by letter. Where the
two are written in different scripts the test is near-total: with the default Russian
target, no letter of a Latin-script language's sentence may be Cyrillic. Where they
share a script it narrows to the letters the target has and the source does not — with
a Russian target, three for Bulgarian, four for Ukrainian, nine for Serbian and for
Macedonian; between two Latin-script languages, the target's own letters beyond the
plain twenty-six, which is nine for a Polish target against an English source. Where
that set is empty the test does not run: Kazakh, Kyrgyz, Mongolian and Tatar spell every
Russian letter, Russian itself is the target, and an English target is written in
letters every Latin-script source also writes. A filter that cannot separate the two
would only reject the source language's own sentences.

That test is therefore a filter and not a proof, and where the scripts are shared it
is barely a filter at all. With the default Russian target, "Он живет в великом граду
на берегу реки" passes as Serbian, "Кошка сидит на окне." passes as Bulgarian and
"Мама читает книгу дома." passes as Ukrainian: none of them spells one of the three or
four letters that separate the pair, so a target-language sentence walks onto the card
front. Writing the sentence in the right language is the answer's job; no
deterministic test can finish it, and widening this one is not the way to try. What
this means in practice is that a source language written in the target's script rests
on the answer alone, and is only as good as the model is at not drifting into the
target language.

**None of this proves linguistic intent, and the operating point is accepted rather
than solved.** A model can still call a coinage attested: none to three of six survive
both judgements, one of them carded with an invented register and an invented
etymology on the most recent tier, and what survives is the well-formed compound — `Fahrradsuppe`,
`bookshelfy`, `tablewards` — carded with an invented sense, an invented register and
an invented origin. That is the measured cost of what no model catches. A
dictionary is therefore asked as well — Wiktionary covers all three languages free
and without a key; Serbian, Croatian and Bosnian also ask the Serbo-Croatian
Wiktionary, and a wording is looked up in both scripts where the language has two —
and where no wiki has the wording a note carries, the entry says
so and runs, on one tap, the search the reader would have run: how often the exact
wording occurs in that language's encyclopedia, with the fragments that show it in
use. Measured over the registered fixtures, every invented wording occurs nought
times there and every real one at least six. It warns and
never withholds, because the one measured false alarm is a real Serbian set
expression, and refusing that would cost more than the warning does. Registered fixtures of
both classes — real rare wording and well-formed nonsense — plus fresh semantic review
of the concrete answers stay part of every prompt promotion gate, because the number
moves with the prompt and cannot be read off the code.

Behavior is fixed, not configurable:

- The raw submission remains visible in history and is voiced as submitted —
  except wording the answer would not vouch for, where no recording is offered.
  Speech is fetched while the answer is generated, so the file may already exist and
  stay in the cache; what the refusal withholds is the player, not the bytes.
- A valid suggestion is held to the same language and input rules as typed unit
  text, and lookup-only stays lookup-only.
- A switch replaces the note and card audio it had, and a switch that stores
  nothing leaves the previous note and its media exactly as they were, and says so.
- The controls that change the card — the switch, the offered paid answer and
  the deletion — act on their own in-memory history entry and expire on restart. An
  entry kept by the browser across a restart then says, in the interface
  language, that its card can no longer be changed from there, and stops
  offering those controls rather than answering them with a server error. The
  deeper analysis is not one of them: it never touches the card, so the browser
  sends what it asks about with the request, and it still works after a restart.

## Pronunciation audio

Audio is a core feature, not an add-on: every word gets pronunciation
both in the answer entry and on the flashcard.

- **Scope**: everything the user submits is voiced — a word, a phrase and
  a running text alike. Example sentences inside an answer are never
  voiced — a final decision, not a deferral: cards must stay light and
  generation fast.
- **The app never voices less than what was submitted.** A note can only
  carry the audio of what is on it, so when the card holds a unit taken
  out of a longer text, the entry offers the unit's pronunciation *and*,
  beside it, the whole text that unit came from. Running text, which
  makes no note at all, is still voiced whole in the app.
- **Source priority**: a real native-speaker recording from Wikimedia
  Commons when one exists, for every language the directory carries a
  recording prefix for; Turkish and Serbian carry none, because Commons
  has next to no word recordings of either. When no recording exists
  (phrases, rare words, a language with no prefix), generate audio with
  a free TTS engine, **local where a usable voice model exists** — local
  so that audio keeps working with no external service to break: Piper
  for English and German (Piper's voices fit the 1 GB host). Serbian
  has no usable local voice model at all (the decision record
  `decision-tts.md` documents why — the one model labeled Serbian is in
  fact Lower Sorbian), so Serbian audio comes from a free online TTS
  (Microsoft Edge neural voices via edge-tts) — acceptable because
  audio is generated once per word and stored with the card, so an
  outage only affects words added during it. If the chosen engine fails
  for any reason, the free online TTS is tried as a last resort for
  every language.
- **A voice is never borrowed from another language.** The last resort
  speaks only where a voice is configured for that language, or where the
  app-wide default voice is that language's own; a language added without
  one has no recording at all until it gets one. A word read aloud in the
  wrong language is worse than a word with no recording: the entry says a
  recording is missing, while a fluent English reading of a Bulgarian word
  is a lesson in the wrong pronunciation, and it is carded.
- **The recording belongs to the cache, not to a card.** A file is addressed
  by its language and its text, so one recording serves every entry and every
  note for that wording. Nothing deletes it: removing a card takes the note and
  the copy in the Anki collection and leaves the app's own recording where it
  is, still played by the entry on the screen and reused by the next send of
  the same word. A shared file has no one owner to delete it on, and the cache
  is disposable in any case: every file in it is fetched again, one word at a
  time, the next time that word is asked for.
- **Delivery**:
  - In the app: the pronunciation is attached to the answer entry —
    one tap to hear, replayable from the history. Where the whole text
    is voiced beside a unit, it has a button of its own, drawn to say that
    what it plays is the text and not the word. A recording plays by
    itself when it arrives, and only if the card that owns it is still the
    one on screen. That is the whole rule: nothing is written down and
    nothing is remembered, so a card opened from the rail, switched back to,
    or restored by a reload has no arrival to react to and waits for the
    button. A recording that plays every time the entry is shown is noise the
    user did not ask for.
  - Anki: the audio of the carded unit is attached to the card front, so
    it plays during review. The audio of a surrounding text never is.
- **Resilience**: submitted-text audio starts in parallel with the LLM call
  and must never fail the answer. After parsing, it is reused for the note only
  when the validated dictionary headword is the same NFC-normalized,
  case-sensitive text; otherwise card audio starts separately. Submitted,
  context and newly known headword audio share one concurrent post-generation
  wait capped at ten seconds. Rebuild reuses card audio only while the returned
  headword is exactly unchanged, and correction always fetches for the newly
  selected spelling. A slow or failed role is cancelled independently, the note
  and answer go out without that audio, and the status distinguishes missing
  submitted-text audio in the PWA from missing headword audio on the Anki card.

## Anki cards

- **Running text never produces a note.** A sentence or clause is not one
  stable vocabulary stimulus. Its all-word and combination chips are the path
  from reading to a unit note.
- **One submission creates at most one note, about one sense.** A bare word
  cards its most common retained sense; explicit unit intent with context cards
  the retained sense the answer names as the one used there, falling back to
  the first.
  Senses mean distinctions that need different target-language words, not every
  subdivision a monolingual dictionary might list. The same word may be
  submitted again and creates another note; there is no deduplication.
- **Every accepted note generates exactly four cards:**
  1. word, optional short sense label and audio → translations;
  2. translations and optional short sense label → word and audio;
  3. the complete sentence with every surface part of the unit highlighted →
     translations, word and audio;
  4. translations plus the complete sentence with every surface part replaced
     by `___` → word and audio.
  The label appears on the two bare fronts only when the unit answer retains
  several cardable senses. Cardability is established before that requirement,
  so a malformed sibling cannot make an otherwise valid singleton with an empty
  label disappear. The sentence itself disambiguates the two contextual fronts.
- The sentence is the supplied context for a chip/card request and otherwise
  the first example of the carded sense. For supplied context, the backend maps
  the exact submitted click surface into that exact context in source order and
  constructs both fronts when every selected token can be found. This prevents
  the model from expanding a selected word or combination to its subject,
  object or surrounding clause. Otherwise the model returns the highlighted form
  alone. The backend accepts it only when it is exactly the plain example with
  one or more bold spans added and at least one source-language word remains
  outside the unit, and then builds the gapped form by replacing those spans
  with blanks. It does not infer
  morphology or decide which words linguistically belong to a generated unit.
  For an example generated without supplied context, there is one narrower
  structural check: any submitted-unit token which also occurs in the returned
  headword and literally occurs in the example must occur in the highlighted
  target. This catches an unmarked unchanged component without assuming that a
  differing token is an inflection of the unit.
- **The card's word is the form a learners' dictionary cites.** The word
  on the recognition front and on every back that shows it is the carded
  sense's citation, asked of every language by one rule. Where the language
  puts an article word in front of its nouns, a noun carries its singular
  definite article — `der Hund`, `die Katze`, `das Haus`, `la maison`,
  `el perro` — whatever printed dictionaries of that language do; where the
  article is an ending or there is none, the card shows the bare headword
  (`house`, `kuća`). An inflected word is carded in its
  dictionary form (`Kindern` is `das Kind`, `perros` is `el perro`), and
  only a noun used only in the plural keeps the plural (`die Ferien`); its
  translations translate that dictionary form, not the typed inflection. A
  noun phrase is a noun, fixed or not: it is cited with its article and its
  adjective takes the ending it has after that article (`schwarzes Brett` is
  carded `das schwarze Brett`), and a sense genuinely
  used with either gender shows both (`der/das Joghurt`). The citation is
  the carded sense's own, so a spelling whose genders mean different things
  is carded by the sense selected: `See` tapped in a sentence about the sea
  is `die See`, and bare it is `der See`, its commonest sense. A noun typed
  with its article is carded with it once and is not a misspelling of the
  headword without it; one typed with the wrong article is carded with the
  right one and no separate notice. The sentences on the two context cards
  keep their own articles, case and endings. Every unit that is no noun — a
  verb, an adjective, a pronoun or article in its own right, a set expression
  that is no noun phrase even where it opens with an article-like word — is
  cited, and carded, exactly as headed. The headword itself never carries
  the article, and the analysis on the screen is headed by the citation.
  The citation is the answer's to give and is never guessed from the word.
  The app checks only that it is about the headword — the headword's outer
  word stands in it unchanged — and otherwise, or where it is missing, the
  card prints the plain headword; no answer is refused over its citation.
  An entry that names the word its card is for names it as the card prints
  it.
- The visible article remains the full dictionary explanation with all retained
  senses, forms where useful, usage, origin and examples. The six Anki fields
  contain only the selected sense's word, audio, optional label, translations,
  highlighted sentence and gapped sentence. The translations are listed with
  commas between them, or with semicolons where one of them holds a comma
  itself (`нет, спасибо; спасибо, не надо`), and a sense chip names its sense
  by the same list.
- Deleting the card removes the note with all four cards.

- **One deck per source language**, set in the languages configuration
  (e.g. `EchoWords: English`, `EchoWords: German`,
  `EchoWords: Serbian`). The language selected at submission determines
  the deck — there is no per-word deck switching, and the deck is never
  guessed from the word itself.
- **Sync**: after cards are added the backend synchronizes its collection
  (including media) with AnkiWeb, so new cards reach the user's devices
  (e.g. the phone) without manual action. Sync is debounced and retried;
  its failures are only logged and never affect the answer or the card
  status — the collection is a local file, so an added card is never
  lost: unsynced changes survive restarts and are delivered by the next
  successful sync. Can be turned off in configuration for setups without
  an AnkiWeb account.

## UI actions

Kept minimal — everything beyond typing a word:

- **The empty field's hint** — the only instruction on the screen: what the
  selected tab takes, and the `!` shortcut where it is needed. There is no help
  panel; the `?` and `!` shortcuts are described in the documentation.
- **Send it again** — a failed entry is resent as it was submitted, with its
  `?` and its `!` put back; one a reverse lookup had already renamed is resent
  as the word found.
- **The rail and the card** — the analysed words of the selected language sit
  as a scrollable strip of chips above a single card, newest first. The chip
  is the index and the card is the reader: one tap opens any entry, and the
  card is swiped sideways between neighbours. The selected chip scrolls itself
  to the middle, so a word from the middle of two dozen is one tap away. A chip
  whose entry is still being answered, or whose paid call is running, carries a
  live dot, so the reader can move away and still see the work continuing.
  There is no page counter and no arrows: position is which chip is centred.
  A search button beside the strip, always in reach however far the strip is
  scrolled, opens the same entries as a vertical list over the whole screen,
  with a field that is ready to type in. Every keystroke keeps only the
  entries whose word or sentence contains the typed text, ignoring case and
  diacritics; an empty field keeps them all. Rows are one line each until
  something is typed and show their whole text from then on, so a match late
  in a sentence can be read. Tapping a row opens that entry and closes the
  list; closing it any other way leaves the selection alone, and it always
  opens unfiltered. It follows the entries while open, like the strip.
  The card's reading text, with the questions and replies under it, can be
  selected and copied, so a word from an example can be asked about in turn; a
  drag that starts on the text selects it and never switches the card, which is
  swiped from its margins instead.
- **Chips** — under a text answer, every source word plus one chip for each
  accepted combination, each combination standing before its first word; under a set
  expression, its component words; under a single word or any explicit card
  request, every retained sense except the one successfully carded from that
  answer. Each chip submits its own stored context and
  explicit unit intent rather than making the frontend reconstruct either.
- **History** — the rail holds recent words with their finished analyses,
  pronunciation, and status; an entry still being answered shows its text
  accumulated so far. The PWA keeps history in the browser's IndexedDB and
  restores it on startup without contacting the backend. A fresh browser
  database starts with empty history; there is no initial or periodic download
  of the server's recent entries. Both sides bound each source language's
  entries to 50 on its own, so a busy language never empties another's rail or
  expires its controls. Neither evicts an entry with work still queued or running for it,
  be it the answer, its deeper article or a rebuilt card: such an entry may stand over the
  bound until that work ends. The backend retains only the
  in-memory state needed by current jobs and their controls, with no JSON
  persistence. On reconnect the PWA retrieves only locally known unfinished
  entries, each on its own: an expired job becomes retryable, and an entry the
  server fails to give, or is silent about, stays unfinished until the next
  reconnect asks again, while the others are shown at once. The existing live event broadcast
  continues, but catching up with entries accumulated by other devices while
  closed is out of scope. The cards it produced are unaffected; a word whose
  analysis fell off the end can always be looked up again.
- **Offline startup and reference cache** — configured languages, language
  settings and the full language directory are loaded into IndexedDB on first
  use. Later starts render the local data without waiting for the server.
  Automatic refresh attempts happen at most once per 24 hours, including
  failed attempts; a failure retains the previous data. A first load without
  cached data may retry when connectivity returns. Successful edits on this
  device invalidate the affected lists immediately. Operational status and
  statistics remain live requests on their own screens.
  The browser database has a stable identity independent of app releases and
  service-worker caches. Updates never delete it. The app requests persistent
  browser storage where supported and falls back to localStorage if IndexedDB
  cannot be used. Browser storage clearance or origin changes are not an app
  update and can still remove the local history.
- **Delete this card** — on the entry in front of the reader, remove the Anki
  note that entry created and the media it put in the collection. The analysis
  stays on the screen, the entry stays in the rail and the word stays audible;
  only the cards go, and the question is asked inside the card rather than in a
  modal. It acts on the entry being read rather than on whichever word happened
  to be last, and it is offered only where a note actually exists to delete. An entry whose note
  has already gone is told so rather than answered with silence.
- **Deeper analysis** — on a finished word answer, a control that asks the
  same word again from a paid model of its own, chosen for this job rather than
  for the card's step-up, with a fuller brief: every sense
  the word has rather than the card-worthy few, a real etymology, more
  usage and register detail, more examples. **It never touches the
  card** — the note already added stands exactly as it was, and the
  deeper text lives in the app only, appended to the answer rather than
  replacing it. That is the whole point of the split: the deck stays
  compact and reviewable while the app can go as deep as the reader
  wants. Asking twice for the same word costs nothing — the text is kept
  with the history entry and shown again. The control can be pressed on every
  answer read as a word, a phrase or a text, whatever could be bought when it was
  answered; an answer that was withheld, failed or is in a language no tab teaches
  has nothing to go deeper into and offers no control. When no paid model is
  configured or the daily cap is spent, the press is refused with the reason on that
  card instead of being quietly answered from the pool: the user asked for the better
  model. The same press works as soon as the model can be asked again, with no new answer.
  A finished running-text answer has **Deep translation**, which uses the same
  paid detail model, daily cap and cache. It translates the complete submitted
  text naturally into the target language first, then explains its structure:
  the clauses or phrases and how they fit together, word order, and the role
  of each meaningful component in source order, including relevant inflection
  and idioms. It quotes the original wording and explains alternative readings
  when they change the meaning or tone. The result is appended to that entry
  and does not create a note. A browser history entry can request its detail
  after a server restart. The article starts appearing within about a second and is
  complete in under ten; pressing it changes the card at once: a progress
  strip, a live dot on that word's chip in the rail, and the article's own
  section opened under the analysis with a line saying roughly how long it
  takes. The page scrolls that section into view, so the reader watches the
  article being written rather than a spinner at the top of a long card.
- **Follow-up questions** — under every finished word, expression or running-text
  entry, lookups and entries whose Anki save failed included, stands a question
  field with a Send button. A question is about anything on that
  entry, answered in the target language from what the reader is looking at: the
  analysis, the chips under it, the deeper article or deep translation when present, and the
  questions already answered on that entry, in order. The page sends all of it with
  each question, so an entry kept in the browser can still be asked about after a
  restart has emptied the server. A question sent while the deeper article is still
  being written waits for the entry to finish, and so does one already waiting when
  the analysis is run again; it is sent with the entry as it then stands; if the entry fails instead, nothing is
  sent and the question is marked as having no reply. The question shows under the entry
  at once and the reply streams in beneath it, both as plain text; the exchanges stack
  above the field. Each entry keeps its own conversation and its unsent draft in the
  browser's history: they survive a reload, stay readable offline, leave with the
  entry when it is removed or evicted and come back with it on undo; an entry from
  before the field existed opens with none. One question is answered at a time per
  entry, and a reply keeps to the entry that asked it while the reader is on another
  card. A reply cut off by a lost connection, a reload or the reply's size bound, a
  question sent with no connection and a failed request all leave the question in
  place, marked as such. Retry fills that same place. Only finished replies
  are given to the next question.
  Every question and retry goes directly to the same paid model with the same
  settings as Deep translation, even without a deeper article. Each call counts
  against the shared daily cap. If the model is disabled, its key is missing or the
  cap is spent, the question shows the reason beside Retry. Chat never falls back
  to another model. Asking never touches the card, its audio, the deeper article
  or the analysis. A question too long, or an entry and conversation too long for a
  model to be given, is refused with its limit before any model is asked; the refusal
  shows under the field and the question goes back into it, ahead of anything typed
  there since.
- **Rebuild the card** — rewriting an existing note with the paid model. The
  pipeline path and its endpoint stand, but **no control offers it**: the
  reader never sees the note, and the plain translation a card needs is what
  the free model gets right the first time. The small chance that the paid
  model would translate differently does not earn a button. It uses the
  entry's context when there is one, reuses the stored unit headword and
  explicit unit intent, replaces the note that entry produced, and reuses card
  audio only when the rebuilt answer returns the same headword. Bounded by the
  same daily cap, and refused with a reason when the cap is spent or no paid
  model is configured. It does not apply to running text, which produced no
  card to rebuild.
- **Language editor** — reached from the pencil beside the language row, not
  from the navigation. A list with add and remove, and a settings screen per
  language: the deck above, with the script beside it as a fact rather than a
  choice, and voice engine, voice and recordings prefix behind "Advanced". A
  Piper voice is picked from the ones this build can install, never typed: the
  editor accepts only a voice the server can actually put on disk, so choosing
  one is never choosing silence. An Edge voice stays free text — there are
  hundreds of them and the app installs none. Both deletions ask inside the
  row they came from rather than in a modal. A write replaces the languages
  table on disk atomically and takes effect without a restart; a new voice is
  fetched in the background. Removing a language **never** deletes its Anki
  deck — the cards are the reader's — and the last remaining language cannot
  be removed, because the app does not start without one. Entries already in
  history for a removed language stay; the rail filters by language, so they
  simply stop being reachable.
- **The language directory** — a language is added by searching a reference
  table of the languages the app can **reach** and pressing the one wanted; it
  is found by its own name, its English name, its Russian name or its code.
  The table gives the language its **code**, its **name**, its script and the
  prefix its recordings are filed under, and the deck is named after it.
  Reaching a language is not vouching for its answers, and the two are never
  conflated: every row carries what is known about that language — vouched
  for, measured and unreliable, or nobody has looked — and says it in the row
  where the language is picked and again in its editor afterwards, because a
  reader cannot tell a fluent invention from an answer. The code and the name
  are the directory's rather than the reader's, and a submission carrying a
  name is refused: the code addresses the encyclopedia, the dictionary and the
  audio cache and cannot be changed once the language exists, and the name is
  what the prompt calls the source language. Under a code the directory does
  carry, the name and the script are the directory's whatever the file says,
  from the moment the table is read rather than from the next save: the input
  field, the card-sentence filter, the editor and the prompt have to be
  testing one alphabet and naming one language, and a file disagreeing is
  logged and overridden. A language configured by hand under a code the
  directory does not carry stays editable and keeps its own name.
  The editor does **not** expose `api_model` or `prompt_hints`, and refuses a
  request that carries either. They are the two fields whose value reaches
  machinery the editor can neither show nor check: a prompt hint is
  interpolated into the prompt, so a bad one degrades every later answer for
  that language with nothing to catch it, and `api_model` builds the paid-model
  map when the process starts, so no write can invalidate a broker the app is
  already running on. Both are preserved untouched across every save, so
  changing a voice cannot silently drop a hint. Tuning either stays a
  configuration edit and a restart — that is the intended split, not a gap.
- **Status view** — backend health, AnkiWeb sync state (last result,
  whether unsynced changes are waiting).
- **Version in the header** — the version of the build the page is
  running, beside the app name. It comes from the package version baked
  into the bundle at build time, so a page still served from the PWA
  cache after a deploy can be told apart from the freshly deployed one.
- **Stats view** — how many words were added today, over the last
  7 days, and in total, broken down by source language; these are
  counted from the Anki collection itself, so they are accurate
  regardless of restarts. Lookup-only sends create no card and are
  therefore counted in memory, labeled as being since the last restart.
There is no plain "run it again" control: re-rolling the same model on the
same prompt is not how a weak answer gets fixed.

## Non-functional requirements

- **Latency**: on the normal path, **complete answer within ~20–30 s**.
  This is the complete-answer budget of one model attempt, and the only
  latency number worth stating. The emergency pool → paid recovery gives
  the paid attempt a fresh budget of the same size, so a recovered request
  may take ~40–60 s end to end; requiring the paid model to consume only
  whatever time the failed pool left behind would not make it answer faster.
  For the paid attempt the budget bounds silence, not the whole answer: its
  text reaches the page as it is written, so an answer still arriving at the
  budget is let finish, and only a paid model that has said nothing for the
  whole budget is given up on. Of 63 paid answers from 2026-09-01 to
  2026-10-15 the slowest finished in 16.5 s, and the one that failed had said
  nothing for 25 s. The card is added within ~5 s after generation ends. Outstanding audio roles
  are waited concurrently under that same hard maximum and cannot extend it.
  Time to the first token is deliberately not a requirement: it measures
  how quickly a model starts talking, not how long the user waits, and
  bounding it would prefer, among the pool's racing models, one that
  trickles for a minute over one that thinks briefly and then answers at
  once.
- **Cost**: ordinary lookups start on the free-tier `llmbroker` model
  pool and can run without a metered API. A paid
  per-token model is reached in these situations, all bounded by a
  daily cap (`ECHOWORDS_API_DAILY_CAP`): when the pool delivers no
  complete answer within its attempt budget; when a reverse
  lookup asked before anything else was not answered by the pool's main
  model; when the pool's answer declares the submission a misspelling;
  when the user takes the paid answer offered on a failed card; when the
  user explicitly asks for deeper analysis or deep translation, sends a chat
  question or retries one, and when a card is rebuilt, which no control offers. With no
  paid key configured, or with the cap spent, none of them happens — the
  pool timing out then reports a failure instead, a reverse lookup another
  pool model answered keeps that answer, and deeper analysis, deep translation
  and chat explain why they are unavailable.
- **Safety**: both LLM backends are plain text→text API calls — no
  shell, no filesystem, and no arbitrary network reach — so a prompt
  hijacked by malicious input has nothing to exfiltrate with: the
  indirect-prompt-injection risk that shaped earlier designs is
  structurally absent. The one place untrusted LLM output meets the
  user is rendering: the answer's HTML is reduced to the whitelisted
  `<b>`/`<i>` tags before it reaches the page, and a `suggestion` must
  pass the same validation as typed input before its button is offered.
  The app itself is reachable only inside the tailnet — no public
  attack surface.
- **Resilience**: the backend host is always-on but can still fail (a
  free-tier instance may be reclaimed). When it is unreachable the app
  cannot answer — accepted: the product's value is the immediate
  explanation, and an answer hours later is worth little. Words
  submitted while unreachable are kept in the app's local queue, and
  the words screen names them until the server has accepted each one;
  typing, switching language or screen, and reloading the app leave
  that line in place. Only a word the device has saved is named so: when
  its storage is full or refuses to be written, the words already saved
  stay named and are still sent, and the new one stays in the input field
  under a message that it was neither sent nor saved, also when the reader
  has been to another screen meanwhile. A word that did not come from the
  field, such as a tapped chip or a retry, or whose place there has been
  typed over since, is named in that message instead. The line stays one line and names every waiting
  word by its first few characters, so a long passage never pushes the
  words typed after it out of sight; the whole of each is in the line's
  tooltip where the device shows one. They are re-sent automatically, in order, as soon
  as the server is seen answering again — on opening the app, on
  returning to it, on the device coming back online, when any other
  request is answered, and, while the app is on screen and words wait,
  by a re-check about every 30 seconds — so they still become cards
  without the app being reopened. Their answers reach the words screen
  as promptly: answers arrive over a live connection, which the browser
  abandons for good once the server answers it with an error while the
  app is down; the app opens it again at those same moments, and on
  opening it fetches the answers of every word still unfinished on this
  device. When a word is typed while older ones wait, the waiting words
  are tried first. While the server still cannot be reached, the new
  word joins the queue behind them; a waiting word the server itself
  fails on stays waiting, and the new word is still sent. A waiting
  word the server refuses outright is taken off the queue, since sent
  again it would only be refused again and would hold back every word
  behind it. The words screen then names the refused word, by its
  first few characters, and says why, on one line beside a button that
  dismisses it. The note stays — through words sent and accepted
  afterwards, typing, switching language or screen, and reloads —
  until the reader dismisses it: a refusal can be met while the app is
  closed or on another screen, and a note that left by itself could go
  unread. A word re-sent after the server already saved it
  is recognised as the same save only while the server keeps running:
  re-sent after a server restart, it is saved again as a second note.
  The operator accepted that duplicate as a limitation (2026-11-30): it
  needs a lost reply and a restart in the same moment, and a duplicate
  note costs a few repeated reviews. The collection is a local file: cards added while AnkiWeb sync was failing survive
  restarts and reach the devices on the next successful sync. Nothing
  else on the backend is durable by design — a restart clears
  server-side job state, the card controls and counters.
  The PWA's saved history and reference data remain on the device and can be
  read while the backend is unreachable.
  An unreachable backend is never reported as a generic lost connection. A
  submission gives up after a bounded wait instead of the browser's own minute,
  and the reader is told what the failure looked like — the device offline, the
  server's name not reachable, the server silent, or the VM up with the app not
  running — together with when the server last answered on this device and an
  ordered list of what to check, the stopped VM's **Start** button among them.
  The kind of failure decides which check comes first; the app never claims to
  know the cause. While the server is on record as not answering, the status
  tab carries a mark, and opening the app asks the server again so the mark
  does not outlive the outage.
- **Single instance, single user.** Tailnet membership is the only
  access control; the design assumes the owner is the only user. No
  horizontal scaling concerns.
- **Languages**: multiple **source** languages (each its own deck), a
  single **target** language for all explanations and translations
  (Russian by default), both set in configuration. Adding a language is
  a config change (a languages-table entry), not a code change. The
  **interface language** is a separate, per-device choice between English
  and Russian, offered in the app's header and defaulting to English. It
  covers the app's own strings and the input hints the backend returns to
  that request, and it never changes the target language. Prompt
  scaffolding and everything the backend streams into the shared history —
  card statuses and the analysis itself — follow the target language,
  because that history is broadcast to every client at once.
- **Accent**: applies to English audio. The recordings prefix set per
  language chooses the accent of the human recording; the app-wide accent
  setting chooses the default TTS voice. American by default in both.
  Never two recordings per card.

## Out of scope — final

These are decisions, not deferrals: chat-platform interfaces (the
Telegram bot included — see `decision-interface.md`), native mobile
apps, public internet exposure (the app lives inside the tailnet),
multiple **users** (multiple **source languages** with separate decks
for the single user ARE supported), example-sentence audio, Docker.
