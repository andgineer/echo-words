import { watch } from "vue";
import { apiRequest } from "../api/_request.js";
import { entries, isRunning, upsertEntry } from "./useEntries.js";
import { receiptsInFlight } from "./useResendQueue.js";
import { serverReach } from "./useServerReach.js";

const CLOSED = 2;
const FINISHED = ["done", "error"];
export const RECOVERY_TIMEOUT_MS = 10_000;

function find(entryId) {
  return entries.value.find((entry) => entry.entry_id === entryId);
}

function detailOf(entry) {
  return {
    entry_id: entry.entry_id,
    detail_html: entry.detail_html,
    detail_model: entry.detail_model ?? null,
    detail_pending: !!entry.detail_pending,
  };
}

// What only the page keeps about a run. The answer itself, blank or not, is the
// server's to define and arrives whole.
const RUN_BEGUN = {
  detail_pending: false,
  detail_error: null,
  control_error: null,
  controls_expired: false,
};

// What an event says about its entry, as the fields it sets.
const FIELDS = {
  accepted: (data) => data,
  update: (data) => ({ text: data.text ?? data.content ?? "" }),
  reset: (data) => ({
    ...data,
    ...RUN_BEGUN,
    // A reverse lookup found the entry its wording, so from here it is about that
    // wording: a retry sends it, and no longer what was typed.
    ...(Object.hasOwn(data, "typed_word") ? { requested_reverse: null } : {}),
  }),
  // The input is in another of the reader's languages, and is asked again there.
  moved: (data) => ({ ...data, ...RUN_BEGUN, moved: true }),
  done: (data) => ({ ...data, status: "done", controls_expired: false }),
  detail: (data) => ({
    detail_html: data.text,
    detail_model: data.model ?? null,
    detail_error: data.error,
    // The text streams in, so the work is over on the event that carries no more.
    detail_pending: data.streaming === true,
  }),
  control_error: (data) => ({ control_error: data.message }),
  error: (data) => ({ status: "error", error: data.code }),
};

// A snapshot may be older than the events that came while it was on its way, so it
// fills in only what none of them said.
function unheard(snapshot, heard) {
  const said = new Set(Object.keys(heard));
  // A run ends after the last piece of its text: a finished snapshot is the newer one.
  if (snapshot.status !== "pending" && !said.has("status")) said.delete("text");
  // Events tell of a running article by its text alone.
  if (said.has("detail_html")) said.add("detail_pending");
  return Object.fromEntries(Object.entries(snapshot).filter(([field]) => !said.has(field)));
}

function eventData(event) {
  try {
    return JSON.parse(event.data);
  } catch {
    return null;
  }
}

export function useEventStream({
  EventSourceClass = globalThis.EventSource,
  fetchEntry = (id) =>
    apiRequest(`/api/words/${encodeURIComponent(id)}`, { timeoutMs: RECOVERY_TIMEOUT_MS }),
  onMoved = () => {},
} = {}) {
  let source = null;
  // The entries being fetched right now; stopping the stream abandons them all.
  let recoveries = new Map();
  let stopFollowingReach = null;

  // Recover only work this device already knows is unfinished. Other devices'
  // accumulated history is not a reason to download the whole rail again.
  async function refresh() {
    const known = entries.value.filter(isRunning).map((entry) => entry.entry_id);
    await Promise.all([
      ...known.map(recover),
      ...[...receiptsInFlight].map((receipt) => recoverReceived(receipt, known)),
    ]);
  }

  // The answer to a word still being sent may have been given before this stream opened,
  // and only the receipt names the entry it is under.
  async function recoverReceived(receipt, known) {
    const mine = recoveries;
    const accepted = await receipt.catch(() => null);
    if (!accepted || recoveries !== mine || known.includes(accepted.entry_id)) return;
    if (isUnfinished(accepted.entry_id)) await recover(accepted.entry_id);
  }

  function isUnfinished(entryId) {
    const entry = find(entryId);
    return !!entry && isRunning(entry);
  }

  // One request per entry at a time. A reconnect meanwhile may have missed events the
  // request under way is too old to know of, so the entry is fetched once more after it.
  function recover(entryId) {
    const underWay = recoveries.get(entryId);
    if (underWay) {
      underWay.again = true;
      return underWay.finished;
    }
    const recovery = { heard: {}, again: false };
    recoveries.set(entryId, recovery);
    recovery.finished = runRecovery(entryId, recovery);
    return recovery.finished;
  }

  async function runRecovery(entryId, recovery) {
    const mine = recoveries;
    try {
      do {
        recovery.again = false;
        recovery.heard = {};
        const snapshot = await fetchSnapshot(entryId);
        if (recoveries !== mine) return;
        if (snapshot && find(entryId)) learn(entryId, unheard(snapshot, recovery.heard));
      } while (recovery.again && isUnfinished(entryId));
    } finally {
      mine.delete(entryId);
    }
  }

  // What the server knows of an unfinished entry, or null when it could not say: the
  // entry then stays unfinished, and the next reconnect asks again.
  async function fetchSnapshot(entryId) {
    const answered = find(entryId).status !== "pending";
    try {
      const fresh = await fetchEntry(entryId);
      if (!fresh?.entry_id) return null;
      // A finished answer was waiting on its deeper article alone, and a server
      // that restarted since knows nothing else about it.
      return answered ? detailOf(fresh) : fresh;
    } catch (error) {
      if (error.status !== 410) return null;
      return answered
        ? {
            entry_id: entryId,
            detail_html: "",
            detail_model: null,
            detail_pending: false,
            detail_error: "detail_failed",
          }
        : { entry_id: entryId, status: "error", error: "analysis_failed", detail_pending: false };
    }
  }

  // An entry learned to be on another tab has moved there, whichever of an event and a
  // snapshot was first to say so; the other then finds it there and tells nobody.
  function learn(entryId, fields, options) {
    const from = find(entryId)?.lang;
    const moved = !!from && !!fields.lang && fields.lang !== from;
    // Told first: whether the reader is looking at the entry can only be read while
    // it is still on the tab it is leaving.
    if (moved) onMoved({ entryId, from, to: fields.lang });
    upsertEntry({ ...fields, ...(moved ? { moved } : {}), entry_id: entryId }, options);
  }

  function apply(name, event) {
    const data = eventData(event);
    if (!data?.entry_id) return;
    const known = find(data.entry_id);
    if (name !== "accepted" && !known) return;
    // Every run begins with an event that empties the entry, so a piece of text for a
    // finished one is of the run a snapshot has already shown the end of.
    if (name === "update" && FINISHED.includes(known.status)) return;
    const fields = FIELDS[name](data);
    if (name === "accepted" && known?.moved) {
      // Where it was sent, heard after a snapshot had already found it moved.
      delete fields.lang;
      delete fields.language;
    }
    learn(data.entry_id, fields, { newest: name === "accepted" });
    const recovery = recoveries.get(data.entry_id);
    if (recovery) Object.assign(recovery.heard, fields);
  }

  function open() {
    source = new EventSourceClass("/api/events");
    source.addEventListener("open", () => {
      void refresh();
    });
    for (const name of Object.keys(FIELDS)) {
      source.addEventListener(name, (event) => apply(name, event));
    }
  }

  // The browser gives a stream up for good on any answer but 200, such as Tailscale's 502
  // while the app is down; one still connecting or open is the browser's to keep.
  function reopen() {
    if (source?.readyState === CLOSED) open();
  }

  function reopenOnReturn() {
    if (document.visibilityState === "visible") reopen();
  }

  function start() {
    if (source || typeof EventSourceClass !== "function") return source;
    open();
    stopFollowingReach = watch(
      serverReach,
      (reach) => {
        if (!reach.failure) reopen();
      },
      { flush: "sync" },
    );
    window.addEventListener("online", reopen);
    document.addEventListener("visibilitychange", reopenOnReturn);
    return source;
  }

  function stop() {
    source?.close();
    source = null;
    recoveries = new Map();
    stopFollowingReach?.();
    stopFollowingReach = null;
    window.removeEventListener("online", reopen);
    document.removeEventListener("visibilitychange", reopenOnReturn);
  }

  return { entries, recover, refresh, start, stop };
}
