# Entry lifecycle and answer delivery

An entry is the reader's record of one submission. The same entry is seen
while it streams, after a reconnect, in the device's history and on another
open device, while the note it created lives in Anki. What matters most is
that those views agree on what happened to the note and on what the reader
can still do.

These are the rules the code is held to, and a gap is a defect unless it is
listed as accepted at the end. The
[functional description](functional-description.md) governs behaviour.

## Who owns what

| Owner | Owns |
| --- | --- |
| Anki collection | Notes, their media and their sync. The only durable state. |
| Server worker | Order, admission, cancellation and replacement of work. One queue, one worker. |
| Server history | The answer as every page is told it, and which entries may be evicted. |
| Browser | Drafts, conversations, selection, hidden entries and unsent words. |

One process with one queue fits the 1 GB host. A second database, a
distributed queue or a client state framework would add coordination without
making those owners agree any better.

## A saved note is a fact

A successful write to the collection decides the note's identity and its
controls. Work that follows it, such as a reference lookup or media cleanup,
may add or omit a warning and can never turn the save into a failure. The
reader would otherwise retry and get a second note, because
[the same word may be sent twice](decision-product.md) and nothing would stop
it. A write that did fail stays visible, and a failed replacement leaves the
original note and recording usable. A replacement acts on the note as it stands
when the answer is ready to store, not as it stood when the work was asked for:
where the reader has deleted the card meanwhile, the answer makes a new note or
none, and nothing is said to have been kept.

Removal follows the same rule: once the note is gone the reader is told so and
the change is synced, whatever happens to its recording. A leftover recording
costs disk space; trashing one another note shares silences a card, so
uncertain ownership keeps the file.

## One definition of an answer

The server defines the answer once, and both live delivery and recovery use
that definition. Separate lists of the same facts drift apart, and a test on
each list passes while the reader sees nothing. A new run of an entry starts
from an empty answer, so nothing of the previous one can remain. Deleting a
card changes only what is said about the card: resending the whole answer
could overwrite something newer.

## A refusal can lead to a new entry

Dictionary choices and tentative matches from articles travel with the
refused answer through reconnect and local history. Expanding the initial
three reveals the remaining spellings in order without a new request.
A dictionary choice keeps the original intent. A match from an article
always starts a lookup without a card. The original spelling links only
to its source.
Neither selection triggers another search for alternatives. The selected
word starts a separate submission in the original tab, so the links still
work after a server restart. Hiding the refusal or deleting a note made
from a choice leaves the other entry alone.
While a selection is in flight or queued offline, another tap on it does not
send a second copy. Once it has finished, the reader may ask again as usual.

## Unknown is not absence

The reader is warned that no reference has a wording only when every source
answered and none has it. An unreachable service, a malformed reply or half of
a two-script search is unknown and says nothing. Occurrences found in one
script are evidence even if the other search failed. The reasoning for asking
two sources is in [what an answer contains](decision-answer-shape.md).

## Work protects its entry

An entry with queued or running work is never evicted, whichever kind of work
it is. The history may exceed its bound while that work lasts and is trimmed
when it settles. A paid request therefore always ends in front of the reader,
with its result or with a reason. A queued rebuild leaves the old answer on
screen until the new one begins, because the paid call may still be refused.

## Recovery is per entry

After a reconnect each unfinished entry is recovered by itself, so one that
has expired or cannot be fetched does not hold back the rest. A newer event
wins over an older snapshot, and hearing the same thing twice never moves the
reader twice. Only work the device knows to be unfinished is fetched, as the
[offline history decision](decision-interface.md) requires.

A word is shown as saved for later only when the device has saved it. When
storage is full, stored words stay visible and an unsaved one stays in the
input field.

## How the code is divided

The rule for the answer holds for all of the code: each fact is defined once
and logic is not copied, because copies drift apart unnoticed. A module has one
reason to change, and state belongs to the step that changes it. A part is
handed what it uses rather than the whole pipeline, and parts are combined by
composition, not inheritance.

A file too long to maintain is split even when it does one job. The cut follows
responsibilities, never a line count: a boundary that leaves two parts reaching
into each other has only moved the problem.

## Accepted as too unlikely to matter

The operator accepted these three cases:

- a deeper article requested after a restart while the server's history is full;
- a retry sent as ordinary text after the page missed the event of a failed
  reverse lookup;
- the bench's wording for an article shown without a card, which no recorded
  answer has produced.
