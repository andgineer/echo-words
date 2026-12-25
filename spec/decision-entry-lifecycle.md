# Entry lifecycle and answer delivery

An entry is the reader's record of one submission. The same entry can be
seen while it streams, after a reconnect, in local history or on another
open device. The note it creates lives in Anki. The most important property
of the architecture is that those views agree on what happened to the note
and what the reader can still do.

This document records the rationale and acceptance criteria for the
refactoring. The observations below describe the review baseline at
`603458b91` on 25 December 2026. They identify defects to correct. They
do not establish accepted limitations or claim that the changes have shipped.
The [functional description](functional-description.md) governs behavior.

## Goals and boundaries

| Responsibility | Decision | Evidence of success |
| --- | --- | --- |
| Collection | Anki owns note identity, mutation, media safety and sync. | A committed write survives a failed auxiliary operation. A real write failure stays visible. |
| Work in progress | One worker owns ordering, admission, cancellation and replacement of work. History chooses what can be evicted using that activity. | A paid request either finishes or has an explicit reason for ending. Refused work costs no history slot. |
| Public answer | The server defines the answer once for live delivery and recovery. | A reader sees the same warning, wording and card controls on both paths. |
| Browser | The device owns drafts, conversations, selection, hidden entries and pending sends. | A stale response cannot undo newer actions. A word is only identified as saved for later when the device has saved it. |
| Evaluation | The benchmark describes the answer shown and the note produced separately from the acceptance criteria. | A reviewer can distinguish an article without a card from a withheld article without weakening a quality gate. |

Keep a single process and FIFO worker on the 1 GB host. Anki remains the
only durable collection. In-memory controls expire on restart. The local
history remains usable offline. A second server database, distributed
queue or new client state framework would add coordination and deployment
cost without addressing the observed disagreements.

## A saved note is a fact the app must preserve

The review simulated an ordinary successful Anki add followed by an
encyclopedia response with HTTP 200 and a null hit count. The worker
reported analysis failure, the store recorded one add and the entry had no
controls. Retrying could create a second note. The reader has no way to
distinguish that situation from a request that failed before saving.

The [product decision](decision-product.md) allows the same word to be sent
twice. Those sends can teach different senses. Deduplicating by word would
prevent legitimate submissions and leave the false failure on screen.
Instead, a successful write determines the note identity, controls and undo.
Optional diagnostics may change the warning. They cannot reverse the write.
An add failure must still be visible, and a failed replacement must leave
the original note and recording usable.

Removal has the same boundary. An injected media trash error occurred
after the note had been removed. Sync was never scheduled and the caller
could still believe the note existed. A leftover orphan can be diagnosed
and cleaned up. Losing a recording shared with another note is worse.
Check ownership under the existing collection lock, preserve media when
ownership is uncertain and keep the committed removal visible and syncable.

Deleting the displayed card and undoing the last send select different
notes. Both must describe a successful removal the same way. In the review,
API undo removed the note and cleared its control, but the snapshot still
claimed it was added and open pages saw no update. Keep the last-send rule
per language, including later lookups, pending sends, moved entries and
repairs. Only clear state that still belongs to the removed note. A
simulation allowing a newer ordinary add to finish inside an ongoing removal
ignored the shared collection lock. That scenario does not justify a new
locking scheme. Restoring a hidden rail entry is a local UI action with no
Anki effect.

## Reference evidence has to reach the reader

The [answer-shape decision](decision-answer-shape.md) explains why a
dictionary miss alone is too weak. Ordinary set expressions can be absent
from a dictionary. Even two negative sources can miss real wording. Warn
only on definite absence, keep the article and card, and let the reader
check the exact wording with the existing search link.

In a test with both sources faked empty for `bookshelfy`, the server held
the warning and search URL. Chromium showed no warning either on completion
or after reload. Separate tests for the server object and the component
passed because each had the right data in isolation. The live completion
omitted the two values, and a finished entry stays in the browser cache.
A periodic history download would add traffic and violate the
[offline history decision](decision-interface.md). A shared public answer
and a browser test of the complete path address the actual gap.

The warning belongs to the headword searched. An inflection, a corrected
spelling or a punctuation mark can make it differ from the submission.
Reusing an entry must clear the previous warning. A deletion changes only
the card information. Sending a whole answer again on deletion could
overwrite newer information that belongs to another operation.

Malformed or unavailable evidence is unknown. For `клупа`, a simulated
zero in one script and HTTP 429 in the other yielded a definitive zero.
That would warn a reader despite an incomplete search. Conversely, 298
occurrences in one script still establish use if the other search fails.
Do not discard positive evidence or remember a malformed reply as absence.

## Activity, admission and eviction must agree

History holds 50 entries per source language, with temporary overflow for
unfinished work. A finished base answer can still be receiving a paid
article. In a reduced-limit server test a new submission after the first
paid fragment removed the article's entry. The worker stopped without a
terminal update. At the real limit the browser also discarded the oldest
entry on send 51 while it still showed the running indicator.

Protect admitted detail from queueing through its final update. Trim
again when work settles. This keeps long-running work visible without
permanently raising the bound or making one language evict another.
A change of spelling can supersede an article. Late work for the older
spelling must neither repaint the entry nor release protection for newer
work.

A restored article has another hazard. At a limit of one, a request refused
by the paid cap displaced a live entry and its controls. With every slot
pending, restoration instead evicted itself and the request expired. Check
availability first, then reconsider what happened during that wait. Two
simultaneous taps should obtain one article. An admitted restoration can
use the browser's subject after restart without reviving expired card
controls.

The review also queued a paid repair of a failed card behind work in
another language. Filling the original language's history silently dropped
the repair before a paid call started. A pending repair needs protection
even while the original answer stays on screen. Blanking it at the time
of the tap would lose a useful answer if the cap runs out before admission.
Keep the distinction between an offered repair of a failed card and the
API-only rebuilding of an existing card.

## Recovery is per entry

When one recovered answer was complete, one had expired and one request
returned HTTP 503, all three entries stayed pending. Live events still
arrived. The failure affected the snapshots needed for events missed
while disconnected. Waiting for every request to settle would still let
a silent request hold up a successful one. Bound the wait and apply usable
results independently. A finished entry waiting only on detail keeps its
base answer when the detail expires.

During a separate probe the same move produced three navigation callbacks,
from English to German, back to English, then to German again. The final
tab alone hid the problem. Newer events must win over stale snapshots,
and applying the same information twice must never move the reader twice.
Keep the wait for submission receipts already in flight, recover only
locally known unfinished work and leave a reader who has moved on alone.
These are the existing [interface guarantees](decision-interface.md).

Recovery also needs the meaning of a retry. In a simulated reverse lookup
of `сдаться`, the first equivalent was `give up` and its analysis failed.
The live page learned that this was one vocabulary unit. A page that missed
the rename recovered the phrase but could retry it as ordinary typed text.
That changes the prompt and permits a different kind of answer. A translated
sentence can legitimately take the text path. Inferring the intent from
word count would repeat the classification mistake ruled out in the
[input-shape decision](decision-phrases-and-sentences.md). Preserve the
resolved choice and verify the downstream request against real models
under the [model evaluation rules](decision-llm-backend.md).

## Paid availability and offline submission

With paid service enabled, the review simulated a missing card-model key
and a working detail model. The word button was disabled although the
detail request itself returned an article. A cached refusal can also
outlive yesterday's cap. The current detail service can explain a refusal
at the moment of the tap. Keep the global paid switch, the shared daily
cap, the separate card repair decision and free access to an already
cached article. No automatic paid request is implied.

With browser storage readable but writes failing for lack of space, loading
the queue hid a stored word. A new enqueue threw, and the next flush reported
success without sending anything. The original stored copy remained. The
failure was in rewriting data during a read. Keep readable items visible,
make new writes explicit, and let the reader keep unsaved input. Stable
request identities matter when the server accepts a send and the reply is
lost. Do not send a legacy item under a fresh identity on every attempt.
Preserve the accepted possibility of a duplicate when a lost reply and a
server restart coincide. This work introduces no durable server ledger.

## Where reducing duplication is valuable

The review found no cycle in direct Python package imports. File length
helped locate responsibilities that change for different reasons. It is
a poor acceptance criterion on its own.

| Baseline area | Evidence | Expected gain and limit |
| --- | --- | --- |
| Answer pipeline | 1,868 lines, including a 284-line operation spanning streaming, routing, audio, storage, optional checks and publication. Two branches assemble the same undo information. | A warning has one public definition and a note has one bookkeeping path. Keep distinct selection rules and a single owner of ordering and cancellation. |
| Pipeline tests | 5,894 lines and 182 test functions. Two expectations duplicated 26 lines and missed the same warning. | Group contract and detail tests around the behavior they protect. Keep expected results independent of production. Avoid a wholesale move that obscures changed assertions. |
| Evaluation harness | 5,130 lines. Three paths enumerate the same seven fixture groups. | One ordered source keeps selection and replay aligned. Preserve separate extra families, dependent calls, archived generations and frozen tier sizes. |
| Collection integration | 1,119 lines, with the longest operation spanning 37. | Share orphan handling. Splitting offline maintenance from live operations can wait until that boundary changes. |
| Answer component | 1,062 lines, 458 from the style block onward. | Correct the data and availability decisions first. Split audio or gestures only when those interactions need independent changes. |

The scripted test cascade can pay for an unusable payload where production
keeps the article and rates it down. The paid scripts inspected exercised
valid answers. There is no evidence of an unintended production charge.
Exercise routing through the real cascade with fake providers instead of
maintaining another copy of its decisions.

### What reaches the reviewer

Two **separate** local recordings illustrate why article visibility and
card creation need distinct descriptions. The spelling answer in
`experiments/.bench-one-note-post/answers.jsonl` line 1104 retained
`recieve` and suggested `receive`. The judgement in
`experiments/.bench-attest-full/answers.jsonl` line 221 refused the typed
spelling. Replaying them together without paid replacement produced 987
characters of article and no note. The evaluation described the article
as withheld.

Across 106 local answer files and 222 typo attempts, none of the 77 latest
same-file pairs with an initial refusal exhibited this combination. The
combined case establishes a reachable discrepancy. It supplies no evidence
that a past promotion was wrong. Correct the description without counting
an uncarded misspelling as a note or relaxing the zero-tolerance rule for
cards teaching a misspelling. A threshold change is an operator decision.
Keep the original recordings and historical review packets intact.

## Verification and scope of the evidence

Four fresh Astra 6.3 sessions conducted two review and challenge rounds.
The first pair checked the findings. The second checked proposed fixes
against admission timing, real collection serialization, recovery and UI
reachability. The local baseline passed the static checks, 1,560 Python
tests including the browser suite, and 382 frontend tests. Probes used
fake services, local recordings and a built PWA in Chromium. They show
which states are reachable, without estimating how often users see them.

Local browser tests can serve an old build when a bundle already exists.
CI builds first. A fresh local build took about a second in the review.
Rebuilding is simpler than maintaining a second way to identify every
input that can invalidate a bundle. The separate push and CI boundary
for each stage makes failures attributable to one change and gives the
next implementation session a verified starting point.

Other proposals remain outside the refactoring scope.

- Route registration, preference storage and two maintenance workflows
  contain repeated patterns. Different fallback rules and destructive
  confirmations argue against a generic abstraction. The two submission
  receipt paths can share mapping when needed. A missing fallback display
  name is independent of queue persistence.
- Rewriting cached history on draft changes or streamed text may have
  a cost. Measure it on the target device before redesigning storage.
- At the baseline, 233 tracked paths totalled 5,312,314 bytes. The largest
  file was the Python lockfile at 495,321 bytes. The separate local
  `origin/gh-pages` snapshot at `37d933ce5` contained 49,534 test report files
  totalling 832,827,634 uncompressed bytes, with a largest history file of
  9,826,981 bytes. Git packs across the clone occupied 169.41 MiB. Report
  retention is a publishing concern. No Git history rewrite is warranted.
