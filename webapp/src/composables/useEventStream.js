import { watch } from "vue";
import { apiRequest } from "../api/_request.js";
import { entries, upsertEntry } from "./useEntries.js";
import { receiptsInFlight } from "./useResendQueue.js";
import { serverReach } from "./useServerReach.js";

const CLOSED = 2;

function detailOf(entry) {
  return {
    entry_id: entry.entry_id,
    detail_html: entry.detail_html,
    detail_model: entry.detail_model ?? null,
    detail_pending: !!entry.detail_pending,
  };
}

// What a fresh run of an entry starts from: nothing of the answer before it.
const BLANK = {
  text: "",
  status: "pending",
  error: null,
  shape: null,
  segments: [],
  segment_kind: null,
  carded_sense: null,
  card_status: null,
  card_kinds: [],
  no_audio: false,
  no_card_audio: false,
  detail_pending: false,
  controls_expired: false,
};

// A reverse lookup found the entry its wording, so from here it is about that wording:
// a retry sends it, and no longer what was typed.
const REVERSAL_FIELDS = ["word", "typed_word", "read_as", "context", "requested_shape"];

function reversal(data) {
  if (!Object.hasOwn(data, "typed_word")) return {};
  const fields = { requested_reverse: null };
  for (const key of REVERSAL_FIELDS) {
    if (Object.hasOwn(data, key)) fields[key] = data[key];
  }
  return fields;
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
  fetchEntry = (id) => apiRequest(`/api/words/${encodeURIComponent(id)}`),
  onMoved = () => {},
} = {}) {
  let source = null;
  let activeRefresh = null;
  let stopFollowingReach = null;

  async function refresh() {
    if (activeRefresh) return;
    const refreshState = { events: [] };
    activeRefresh = refreshState;
    try {
      if (receiptsInFlight.size) await Promise.allSettled([...receiptsInFlight]);
      // Recover only work this device already knows is unfinished. Other devices'
      // accumulated history is not a reason to download the whole rail again.
      const unfinished = entries.value.filter(
        (entry) => entry.status === "pending" || entry.detail_pending,
      );
      const snapshot = await Promise.all(unfinished.map(async (entry) => {
        const answered = entry.status !== "pending";
        try {
          const fresh = await fetchEntry(entry.entry_id);
          // A finished answer was waiting on its deeper article alone, and a server
          // that restarted since knows nothing else about it.
          return answered ? detailOf(fresh) : fresh;
        } catch (error) {
          if (error.status !== 410) throw error;
          return answered
            ? {
                entry_id: entry.entry_id,
                detail_html: "",
                detail_model: null,
                detail_pending: false,
                detail_error: "detail_failed",
              }
            : { ...entry, status: "error", error: "analysis_failed", detail_pending: false };
        }
      }));
      if (activeRefresh !== refreshState) return;
      for (const entry of snapshot) upsertEntry(arrived(entry));
      activeRefresh = null;
      for (const { name, data } of refreshState.events) applyData(name, data);
    } finally {
      if (activeRefresh === refreshState) activeRefresh = null;
    }
  }

  // The stream can be down for a move, and then the snapshot is the only word of it.
  function arrived(fresh) {
    const known = entries.value.find((entry) => entry.entry_id === fresh.entry_id);
    if (!fresh.lang || !known?.lang || fresh.lang === known.lang) return fresh;
    onMoved({ entryId: fresh.entry_id, from: known.lang, to: fresh.lang });
    return { ...fresh, moved: true };
  }

  function applyData(name, data) {
    if (name === "accepted") {
      upsertEntry(data, { newest: true });
    } else if (name === "update") {
      const text = data.text ?? data.content ?? "";
      upsertEntry({ entry_id: data.entry_id, text });
    } else if (name === "reset") {
      upsertEntry({
        entry_id: data.entry_id,
        ...BLANK,
        ...(Object.hasOwn(data, "detail_html") ? { detail_html: data.detail_html } : {}),
        ...reversal(data),
      });
    } else if (name === "moved") {
      // The input is in another of the reader's languages, and is asked again there.
      const from = entries.value.find((entry) => entry.entry_id === data.entry_id)?.lang;
      // Told first: whether the reader is looking at the entry can only be read while
      // it is still on the tab it is leaving.
      onMoved({ entryId: data.entry_id, from, to: data.lang });
      upsertEntry({
        entry_id: data.entry_id,
        ...BLANK,
        lang: data.lang,
        language: data.language,
        moved: true,
      });
    } else if (name === "done") {
      upsertEntry({ ...data, status: "done", controls_expired: false });
    } else if (name === "detail") {
      upsertEntry({
        entry_id: data.entry_id,
        detail_html: data.text,
        detail_model: data.model ?? null,
        detail_error: data.error,
        // The text streams in, so the work is over on the event that carries no more.
        detail_pending: data.streaming === true,
      });
    } else if (name === "control_error") {
      upsertEntry({ entry_id: data.entry_id, control_error: data.message });
    } else if (name === "error") {
      upsertEntry({ entry_id: data.entry_id, status: "error", error: data.code });
    }
  }

  function apply(name, event) {
    const data = eventData(event);
    if (!data?.entry_id) return;
    if (name !== "accepted" && !entries.value.some((entry) => entry.entry_id === data.entry_id)) return;
    applyData(name, data);
    activeRefresh?.events.push({ name, data });
  }

  function open() {
    source = new EventSourceClass("/api/events");
    source.addEventListener("open", () => {
      void refresh().catch(() => {});
    });
    for (const name of [
      "accepted",
      "update",
      "reset",
      "moved",
      "done",
      "detail",
      "control_error",
      "error",
    ]) {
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
    stopFollowingReach?.();
    stopFollowingReach = null;
    window.removeEventListener("online", reopen);
    document.removeEventListener("visibilitychange", reopenOnReturn);
  }

  return { entries, refresh, start, stop };
}
