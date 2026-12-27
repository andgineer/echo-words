# Install on your phone

Open the node's Tailscale HTTPS URL in Safari, tap **Share**, then **Add to Home
Screen**. The installed app opens standalone and its shell stays available
offline. History and language directories are stored in the browser's IndexedDB,
so later starts work without contacting the server. Directories refresh at most
once a day and keep their cached values when the server cannot be reached. A
first visit needs a connection to download the app and directories, and starts
with empty history. PWA updates retain the same database.

## Words submitted with no connection

A word submitted while the server is unreachable stays in a local FIFO queue, and
the waiting words are named under the input, each by its first few characters. They
are sent as soon as the server
answers again: on opening the app or returning to it, on the browser's `online`
event, on any other request the server answers, and by a re-check about every
30 seconds while the app is on screen. A word the server refuses outright is
dropped from the queue; the word and the reason it was refused stay under the input
until you dismiss them with ×. If the browser has no room left to save a word, it
is not queued: it stays in the input with a message, and the words saved before it
are still sent.

Each submission carries a UUID that is stored with the queue item. If the server
accepted a POST but its response was lost, retrying that UUID returns the
original entry instead of repeating the LLM and audio work. This receipt map is
in-memory: it holds at most 4096 accepted IDs for seven days and
resets when the backend restarts. A retry outside that window is a new request,
and since there is no duplicate check it makes a second note. **Delete from
Anki** on that answer removes it, and so does Anki's own browser.

## Share-sheet Shortcut

An iOS Shortcut lets you send a word, an expression or a whole passage straight
from any app that can share text.

1. Create a Shortcut that **accepts text from the Share Sheet**.
2. Build a Dictionary with `word` set to the Shortcut input, `lang` set to a
   configured code such as `en`, and `lookup_only` set to false.
3. Use **Get Contents of URL** to POST that dictionary as JSON to
   `https://<node>.<tailnet>.ts.net/api/words`.
4. Add the shortcut to the Share Sheet.

Tailscale must be connected. The backend decides what the shared text is: a word
or an expression is analysed whole and becomes a card, while shared prose comes
back translated and explained, with the units worth looking up on their own —
without exposing the service publicly.
