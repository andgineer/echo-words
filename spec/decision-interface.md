# User interface: PWA over Tailscale replaces the Telegram bot — decision

Status: **decided 2026-08-16 — the user interface is a PWA (a single
static page served by the backend itself), reachable only inside the
owner's Tailscale tailnet. A Telegram bot is rejected as the interface.
Do not re-open without new requirements.**

## Context

`decision-chat-interface.md` (2026-07-17) settled "Telegram vs
self-hosted Mattermost" — Mattermost remains rejected on that analysis.
A minimal own web UI was dismissed there in one paragraph ("pays for
auth, hosting, distribution, and push") without the same rigor, so the
present question — Telegram bot vs a small PWA — had never actually been
evaluated. The owner's requirements that frame it:

- add words from the phone **and** the computer;
- no native iOS app;
- a maximally light backend whose home is an always-on Oracle Cloud
  Free Tier micro instance (1 GB RAM);
- single user (family use dropped — see below).

## Why Telegram's strongest advantages dissolved

1. **Zero-ops ingress.** The bot's long polling needed no public IP,
   domain, TLS, or auth code — the decisive argument against any web UI.
   Tailscale removes it symmetrically: `tailscale serve` publishes the
   backend's localhost port as HTTPS **inside the tailnet only**, with an
   automatic certificate. No domain, no open ports, no login page —
   tailnet membership *is* the authentication, at zero code. Checked
   against the owner's situation: no other VPN occupies the iPhone's
   single personal-VPN slot, and there is exactly one user, so nobody
   else needs tailnet onboarding.
2. **24 h message buffering.** Telegram would deliver words sent while
   the backend was down. But buffering only rescues the *secondary*
   effect (the word eventually becomes a card) — never the *primary* one
   (the explanation, wanted right now; with the backend down Telegram
   shows no answer either). The product's value is the immediate answer,
   so an answer hours later is worth little. The card half is covered in
   the PWA by a small local resend queue (words that failed to send are
   kept in browser storage, named on the words screen while they wait,
   and re-sent as soon as the server is seen answering again).
3. **Mobile push.** Push mattered when answers took tens of seconds
   through CLI coding agents. The llmbroker pool answers in seconds while
   the user is looking at the screen; push is not needed for the core
   flow.

## What the PWA wins

- **Setup UX.** The supergroup + forum topics + BotFather privacy-mode +
  `topic_id`-per-language configuration — the clumsiest part of the
  Telegram design — collapses into a language selector on the page.
- **No platform-fighting code.** The placeholder-edit streaming bridge
  with Telegram's edit rate limits, the sanitizer targeting Telegram's
  HTML parser, the 4096-char message limit, the 64-byte `callback_data`
  gymnastics, and the `python-telegram-bot` dependency all disappear.
  Answer delivery becomes a plain SSE feed into the page; the correction
  button, stats and status become ordinary UI controls backed by small
  API endpoints.
- **No external service in the interface layer.** The stack is fully the
  owner's own (matching the llmbroker choice on the LLM side).
- **A history view.** Recent words with their finished analyses are
  saved in the device's IndexedDB and restored on reload. A new browser
  database starts empty; the PWA never downloads the server's whole history.

The core of the system is untouched: the LLM contract, card building,
headless Anki integration, and the audio chain are interface-agnostic.

## Accepted costs

- A small frontend to write and maintain. Cheaper than it looks: the
  author's `dinary` is an already-working PWA on the same Oracle shape,
  reached the same way over Tailscale, so its design system, PWA build
  wiring and client composables were ported rather than invented.
  Streaming is the one part with no precedent there.
- **Tailscale becomes a system dependency** on the phone, the computer,
  and the server. Its client must be connected for the app to work.
- **iOS share sheet:** Safari does not implement Web Share Target, so
  the PWA cannot appear in "Share" directly. Copy/paste works as
  anywhere; the documented share-sheet path is a one-time iOS Shortcut
  that POSTs the shared text to the API over the tailnet.
- **SSE drops when Safari backgrounds the tab.** Mitigated by the
  server's in-memory job state: on reconnect the client retrieves only its
  known unfinished entries, including accumulated text and deeper analysis.
  Each is asked for by itself and for a limited time, so one the server is
  slow or fails to give holds back none of the others; it stays unfinished,
  since a failure to ask says nothing about the answer, and is asked for
  again at the next reconnect rather than on a timer. A reconnect that comes
  while an entry is being fetched asks for it once more, because the reply
  under way may be older than what was missed.
  What an event said while an entry was being fetched stands over the
  response, which may be older and only fills in the rest; a response that
  shows the answer finished is in turn newer than any piece of its text. An
  entry that moved to another tab takes the reader along once, whether an
  event, the response or both tell of the move. A word
  whose submission is still on its way when the stream opens counts as
  known: the catch-up waits for its receipt, because a stream that opened
  after the server finished the answer has no other way to learn of it —
  the queue resent on opening or returning to the app is the ordinary
  case. A stream answered with anything but success — Tailscale serve's
  502 while the app is down — is given up by the browser for good rather
  than retried, so the page opens it again itself at the moments the
  resend queue is flushed (returning to the app, coming back online, any
  answered request), and only when the browser has given it up: a stream
  the browser is still reconnecting is left to it. There is no catch-up
  with history accumulated by other devices while closed.
- **Backend down ⇒ new answers unavailable.** Saved history and directories
  still render. The local resend queue turns words submitted during an
  outage into cards as soon as the server is seen answering again: on
  opening or returning to the app, on the device coming back online, on
  any other answered request, and by a re-check about every 30 seconds
  while the app is on screen and words wait. A phone that kept its own
  network while the server dropped off the tailnet sees no online event,
  and a home-screen app is returned to rather than reopened, so neither
  of those alone would ever send the word. The waiting words stay named
  on the words screen, each by a short preview so every one fits the
  single line a phone shows without a tooltip, until the server accepts
  them. One the server refuses outright leaves the queue rather than
  holding back every word behind it, and its refusal stays named, with
  the reason, until the reader dismisses it: the queue sends words while
  the reader looks elsewhere, so no later action of theirs proves the
  refusal was read. A word is named as waiting only once storage holds it:
  one shown on the strength of memory alone would vanish with the next
  reload, after the reader had been told it was saved. One that does not fit
  is therefore handed back in the input field, and sending it again repeats
  the same submission, since the first may have arrived with only its reply
  lost. The browser cannot see why
  the server is gone, but the ways it goes are distinguishable from the
  page: with Tailscale off the server's name does not resolve and the
  request fails at once; with Tailscale on and the VM stopped the request
  is never answered (75 s measured against an offline tailnet machine
  before the connection gave up); with the VM up and the app down Tailscale
  serve answers 502, which the app never sends itself. The hint and the
  status screen use that to order the checks they offer — the reader is
  the only one who can open Tailscale's machine list or the Oracle console,
  so the app's job is to point there rather than to diagnose.

## Durable browser cache and offline startup

History and the three language directories use IndexedDB under a stable database
identity, independent of the release and Workbox's asset caches. Service-worker
updates do not delete application data. The app requests persistent storage where
the browser supports it, and uses localStorage as a fallback if IndexedDB fails.
The browser can still clear data on explicit user action, and changing the origin
creates a separate storage space.

Startup waits only for local storage, never for a server response. The first
online visit fills every directory, including the editor's catalog; later starts
render cached values immediately. Automatic refresh attempts have a 24-hour TTL,
following dinary's timestamp policy, and an unsuccessful attempt keeps the old
snapshot and also consumes that day's attempt. A missing snapshot can retry on
connectivity recovery. Editing a language on this device invalidates the affected
lists immediately. Stats and operational status remain live on their own screens.

The history has no network refresh schedule. It is populated by submissions and
the live event stream and bounded to 50 entries per source language, retaining
every entry whose answer or deeper article is still coming.
Server restart still expires the controls that change a card; it does not erase the
device's history, and the deeper article is asked for from what that history
holds. No history file or application database is added to the server.

## The interface language is the client's, and so is every wording

The PWA carries an interface-language selector (English and Russian) whose
choice is remembered per browser. It governs the whole interface, including
text about work the backend did — the Anki result on an answer, a failed
analysis, a missing recording.

**The client owns the wording; the API carries codes, not sentences.** An
answer's Anki outcome travels as a status code and the client renders the
label. Two reasons, in order of weight:

- Word history outlives the request that created it. A sentence rendered by
  the backend would freeze at the language that was active when the card was
  made, so switching the selector would leave older entries in the old
  language. A code re-renders with the rest of the interface.
- Much of this text never passes through a response the client can put a
  language on: results arrive over SSE, which carries no request headers.

Two kinds of text stay on the backend, because no code can stand in for
them: the analysis itself, and a foreign error quoted verbatim — what Anki
or a provider reported. They are shown as they came.

The backend keeps a message catalogue only for what it must render in the
response itself: validation refusals of a submitted word. Those are answers
to one request, never stored, and the request carries `Accept-Language` set
from the selector.

## The words screen is a rail of words over one swipeable card

Status: **decided 2026-09-03 against an interactive design canvas.**

The screen was first built for one word at a time with a feed of finished
answers under it. In use there are a couple of dozen entries, usually one
studied language, and a reader who wants the word they read a minute ago.
A feed answers that by making them scroll past every expanded card in
between; a carousel with dots answers it no better past three entries,
because a dot cannot say which word is behind it.

**The rail is the index and the card is the reader.** A horizontal strip of
word chips sits over a single card. The eye scans words; one tap opens any of
them. There is no page counter and no arrows: position is which chip is
centred and highlighted, which says more than a number and does not duplicate
the swipe.

**Looking for one entry is a separate, full-screen mode.** The strip suits
going back to a recent word and costs one line of the screen, but it shows only
a few entries at once, and a sentence is cut to the width of a chip, so finding
one by a fragment means scrolling past all the others. A search button beside
the strip therefore lays the same entries out as a dense vertical list over the
whole app, filtered as the reader types. It is a mode rather than a permanent
list or a field above the strip because it is needed rarely and the card needs
the room the rest of the time. Case and diacritics are ignored, since a phone
keyboard often has no quick way to type the letters of the language being
studied. The text searched is the one shown on the row, never the translation,
so every match is explained by what the reader sees.

**Selecting text outranks the swipe.** A word met in an example is asked about
by copying it into a new request, and the reader cannot do without that; the
swipe is a convenience the rail already covers. On a card that moves under a
drag the two collide, because selecting is a sideways drag too. Handing a press
to the selection only once the browser reports one starting relies on engines
agreeing, and they do not: WebKit starts a selection from a mouse drag that
begins on the margin and crosses the text, Chromium does not, and whether iOS
reports a long press to the page at all is not something the app can check. So
the reading text — the word, the notices, the analysis, the deeper article, the
notes under chips, the questions and their replies — is selectable, a press on it
belongs to the selection outright, and the card is swiped from its margins and its
row of controls.

Accepted by the operator on 2026-09-26 as a limitation: while text on the card
is selected, WebKit may take a mouse drag from the margin for a drag of that
selection, and the card does not switch. It touches only a mouse — a quick swipe
of a finger starts no drag — and the rail switches cards regardless. It was seen
in WebKit on Linux, intermittently, and not on macOS.

**Languages are buttons above the whole screen, not a dropdown inside the
form.** There is rarely more than one studied language, so two clicks to
change something that is usually fixed is wrong, and a `<select>` hides how
many there are. The row sits above everything because it filters the input
*and* the rail. With one language it is a single full-width button that still
names the language, and the pencil beside it stays reachable.

**Every tap is answered before the network is.** A press state, then motion,
then — where a model is being asked — a progress strip, a line saying roughly
how long it takes, and a pulsing dot on that word's chip, so the reader can
swipe away and still see the work running. This holds for the fast free call
as much as for the ten-second paid one. A switch is always a movement: the
card arrives from the side it came from, because a tap that silently swaps
text reads as nothing having happened.

**Nothing on the card is said twice.** The model name sits in its top right;
the language is already named by the active button; the bottom meta line is
gone. Whether a note exists is not spelled out either: the control that
removes it says so by standing there, and a sentence card, which never had a
note, carries no such control. The chips carry no caption either:
"tap one to analyse it" is read once in a lifetime and occupies space forever,
and filled pills that look pressable say it instead. Sense chips are named by
their translations. After a successful save, they offer only the other senses:
the selected sense is already in the deck, and a sole carded sense needs no chip
row. An answer that returns two senses with the same content still shows the
uncarded one as a chip; the operator accepted that on 2026-10-15 with the other card
faults in `decision-answer-shape.md`. Failed saves and lookups keep every sense available. Older browser history
without a recorded selection keeps its chips, because their wording cannot
identify which sense was carded.

**Every control the card offers is one row under the word.** Reading the
answer and acting on it are different moments, so the actions do not hide
among the sense chips at the foot of a long article: playing the recording,
going deeper and getting rid of the entry sit together above the analysis they
act on. The recording has no browser player of its own — a full-width
transport bar costs more room than a button and offers nothing the button
does not.

**Two removals, and only one of them asks.** Deleting the note is per card,
because the card in front of the reader is what they mean; a control over the
last word sent would ask them to remember which word that was. It names Anki on
its face, because beside a second removal an unlabelled bin says nothing about
which of the two it is; it asks its question under its own button, and leaves the
analysis on the screen. Where no note exists that control keeps its place,
crossed through and unpressable, so the absence is read rather than inferred.
Taking the entry off the rail changes nothing in Anki, so it asks nothing and
offers the way back afterwards instead. Because every card carries the
deletion, the
"lookup only" checkbox earned nothing: Anki calls are not worth saving, and a
reader who has just typed a word does not yet know whether it is worth
learning. The `?` prefix keeps that path for whoever wants it at no cost in
pixels.

**One paid action, named for what it adds.** The button says only that there
is more to read; the extended prompt behind it — every sense, origin, shades,
usage — opens inside the card without touching Anki, as a section of its own,
titled and signed by the model that wrote it rather than trailing the first
answer as an unheaded paragraph. Once that article exists the button stops
buying a second one and becomes the way down to it, because the article it
paid for is what pushed itself off the screen. It is never greyed out for want of a
paid model or of the day's allowance: an entry outlives both, so what was affordable when
the word was answered says nothing about the press, and only the server's reason, shown
on the card, tells the reader what to wait for. Rewriting an existing note with the paid model is
**deferred, not built**: the reader never sees the note, and the plain
translation a card needs is what the free model gets right the first time. The
endpoint and its pipeline path stand; only the button went.

**A question about the entry is a chat line at its foot.** Under every finished word,
expression or sentence there is one text field and a Send button, always visible
without a toggle, a separate view or a mode. The exchanges stack between the entry and
the field, the reader's question at once and the reply streaming under it, both shown
as plain text whatever they contain. The field and the replies belong to typing and
selection, like the reading text, so the card is still swiped from its margins and
its row of controls; Enter sends. While one reply is still coming in, Send waits, and
each conversation stays with its entry rather than with the screen: a reader who
swipes away mid-reply finds it finished on return. A reply that never finished is not
dropped and not silently repeated: it is marked as cut off, or as not sent, with a
Retry in its own place. If the paid detail model is unavailable or the daily cap
is spent, the reason appears beside Retry. The conversation lives in the browser's
history beside the entry and lasts as long as that entry does.

## The theme follows the system

Status: **decided 2026-09-03.** Pinning dark was never a decision, only a
default nobody revisited.

The dark values stay the base in `:root`, so a scoped block written against
them degrades to the old screen rather than to an unstyled one, and only the
tokens are overridden under `prefers-color-scheme: light`. Light darkens the
accent: white text on the brand `#e94560` reads about 3.9:1, under the 4.5:1
floor, where `#c81e42` reaches 5.6:1. The brand red is not to be restored
there.

The browser chrome follows through two media-queried `theme-color` tags. A
web-app manifest carries one colour and cannot be media-queried, so its
`theme_color` and `background_color` stay dark; they govern only the installed
app's splash.

## The language editor stops short of the prompt

Status: **decided 2026-09-03.**

Adding a language was a file edit and a restart, which is the wrong shape for
something a reader does from a phone. The editor covers everything they
actually do: add a language, remove one, and fix its deck, voice engine, voice
and recordings prefix.

**A language is picked from a directory, not named.** The directory holds the
languages the app can reach — those written in the Latin or the Cyrillic script,
which are the scripts the input validator can check — each with its endonym, its
English and Russian names for the search, its script, and the prefix its human
recordings are filed under.
The reader searches it by any of those names and presses a row.

**Reaching a language is not evidence about its answers, and the directory says
which is which.** Three languages are measured and their answers read — English,
German and Serbian. Two more were measured and a fresh review refused most of
what came back, and forty-five nobody has looked at (`decision-llm-backend.md`).
A fluent invention reads exactly like an answer, so the directory carries what is
known — vouched for, measured and unreliable, or unmeasured — the search row says
it where the language is picked, and the editor repeats it in full afterwards.
Nothing is hidden and no language is withheld: what the app cannot vouch for, it
declines to imply.

Three fields are the directory's for the same reason: their value is not the
reader's opinion, and a mistake in them is unfixable from the app. The **code**
addresses Wikipedia, Wiktionary, the audio cache and the per-language word
tables, and it cannot be changed after a language exists — a language added as
`ge` would query an encyclopedia that is not there, for good. The **name** is
what the prompt calls the source language, so a free-text box for it is a
free-text box in the prompt. The names the directory holds are the endonyms
already in the shipped table, so nothing a model is asked changes with it. The
**script** is the alphabet the input field and the card sentences are tested
against, which is a fact about the language rather than a preference: the reader
cannot make Bulgarian Latin by asking, and a script that disagrees with the
directory only makes the two tests disagree with each other. The editor shows it
and refuses a submission that carries it, as it refuses one carrying a name, and
refuses a code the directory does not hold — except when the languages table
already has one, which keeps a language configured by hand editable, script
included.

**A voice is offered where the app can install it, and only then.** A Piper voice
reaches the server as one of the app's own pinned downloads or not at all, so the
editor lists those and refuses anything else: a typed voice would save, download
nothing and leave the language silent, with a line in a log the reader never sees
as the only trace. A voice already in the languages file is left alone — it may
have been installed by hand. Edge voices are the other way round, hundreds of
them and none installed by the app, so that field stays a text box.

**It exposes neither `api_model` nor `prompt_hints`, and refuses a request
carrying either.** Every other field it shows is inert data with a visible,
immediate, reversible effect — a wrong deck name shows up on the next card, a
wrong voice is heard at once. Those two are not:

- `prompt_hints` is interpolated into the prompt, so the string in the
  languages table is literally part of what the model is asked. A bad hint
  degrades every later answer for that language quietly, and only a bench run
  would find it. Keeping it in the repository keeps a change to it under
  review and under the bench gate, instead of turning it into a text box with
  nothing to catch it.
- `api_model` builds the broker's direct map when the process starts, so
  writing it would mean rebuilding the broker under a live app. Leaving it out
  means no write can invalidate the broker.

Both are also set once per language by whoever tunes prompts, not by whoever
adds a language. The editor round-trips them untouched, so saving a voice can
never silently drop a hint. Tuning either stays a configuration edit and a
restart: that is the intended split, not a gap to close later. A save rewrites
the whole table, so comments in the file do not survive one.

**A voice engine is offered only where the app has a voice to install for that
language.** The Piper choice is closed, with the reason, where Piper does not
voice the language at all and where this build ships no download for it; an
engine that could only ever be silence is not a setting the editor accepts
(`decision-tts.md`).

Removing a language never deletes its Anki deck — the cards are the reader's,
and the confirmation says so — and the last remaining language cannot be
removed, because the table cannot be empty. Both deletions ask inside the row
they came from; neither uses a modal or a `confirm()`.

## Consequences

- The backend's home is the **always-on micro instance**; the laptop is a
  development environment, not a deployment target. Nothing that needs a
  laptop is part of the design — which rules out a CLI coding agent as an
  LLM backend, the paid llmbroker direct client covering that quality
  role, and rules out any TTS engine too heavy for the instance (see
  `decision-tts.md`).
- Multiple **users** were already out of scope; the tailnet-as-auth
  model additionally assumes the single owner.
- If the UI ever needs to grow (review exercises, richer views), the
  growth path is more of the same page — no Telegram Mini App, no app
  store, no separate platform.

References: Tailscale Serve docs (tailnet-only HTTPS with automatic
certificates); Apple iOS one-active-personal-VPN behavior; Web Share
Target API support tables (absent in Safari/iOS); iOS Shortcuts
"Receive input from Share Sheet" + "Get Contents of URL" (the POST
workaround). Why a self-hosted Mattermost server is not the interface:
`decision-chat-interface.md`.
