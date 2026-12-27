import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiRequest } from "../src/api/_request.js";

vi.mock("../src/api/_request.js", () => ({ apiRequest: vi.fn() }));

import { entries, replaceEntries } from "../src/composables/useEntries.js";
import { RECOVERY_TIMEOUT_MS, useEventStream } from "../src/composables/useEventStream.js";
import { receiptsInFlight, submitWord } from "../src/composables/useResendQueue.js";
import {
  _resetForTest as resetReach,
  noteAnswer,
  noteFailure,
} from "../src/composables/useServerReach.js";
import { EPIC, FEATURE, labelBehavior } from "./allure-taxonomy.js";

const CONNECTING = 0;
const OPEN = 1;
const CLOSED = 2;

class FakeEventSource {
  static instances = [];

  constructor(url) {
    this.url = url;
    this.listeners = new Map();
    this.closed = false;
    this.readyState = CONNECTING;
    FakeEventSource.instances.push(this);
  }

  addEventListener(name, callback) {
    const callbacks = this.listeners.get(name) || [];
    callbacks.push(callback);
    this.listeners.set(name, callbacks);
  }

  emit(name, data = null) {
    const event = data === null ? {} : { data: JSON.stringify(data) };
    for (const callback of this.listeners.get(name) || []) callback(event);
  }

  close() {
    this.closed = true;
    this.readyState = CLOSED;
  }
}

// The empty answer as the server sends it at the start of a run.
const BLANK_ANSWER = {
  action: "pending",
  status: "pending",
  text: "",
  error: null,
  model: null,
  shape: null,
  shown_spelling: "",
  suggestion: null,
  segments: [],
  segment_kind: null,
  carded_sense: null,
  card_status: null,
  card_kinds: [],
  audio_url: null,
  not_in_references: false,
  usage_search_url: null,
  detail_html: "",
  detail_model: null,
};

beforeEach(async () => {
  await labelBehavior(EPIC.APPLICATION_PLATFORM, FEATURE.ANSWER_DELIVERY, "SSE recovery");
  entries.value = [];
  localStorage.clear();
  apiRequest.mockReset();
  FakeEventSource.instances = [];
  resetReach();
});

it("replaces accumulated text when an update arrives", () => {
  entries.value = [{ entry_id: "one", text: "old" }];
  const stream = useEventStream({ EventSourceClass: FakeEventSource });
  stream.start();
  FakeEventSource.instances[0].emit("update", { entry_id: "one", text: "whole answer" });

  expect(entries.value[0].text).toBe("whole answer");
});

it("keeps deeper analysis in its own appended block", () => {
  entries.value = [{ entry_id: "one", text: "short answer" }];
  const stream = useEventStream({ EventSourceClass: FakeEventSource });
  stream.start();
  FakeEventSource.instances[0].emit("detail", { entry_id: "one", text: "deep answer" });

  expect(entries.value[0].text).toBe("short answer");
  expect(entries.value[0].detail_html).toBe("deep answer");
});

it("keeps the paid call marked as running until its last piece has arrived", () => {
  entries.value = [{ entry_id: "one", text: "short answer", detail_pending: true }];
  const stream = useEventStream({ EventSourceClass: FakeEventSource });
  stream.start();
  const source = FakeEventSource.instances[0];

  source.emit("detail", { entry_id: "one", text: "half an", streaming: true });
  expect(entries.value[0]).toMatchObject({ detail_html: "half an", detail_pending: true });

  source.emit("detail", { entry_id: "one", text: "half an article" });
  expect(entries.value[0]).toMatchObject({
    detail_html: "half an article",
    detail_pending: false,
  });
});

it("starts with an empty history without downloading server entries", async () => {
  apiRequest.mockResolvedValue([]);
  const stream = useEventStream({ EventSourceClass: FakeEventSource });
  stream.start();

  FakeEventSource.instances.at(-1).emit("open");

  await stream.refresh();
  expect(apiRequest).not.toHaveBeenCalled();
  expect(entries.value).toEqual([]);
});

it("does not create incomplete history from work that began before this device connected", () => {
  useEventStream({ EventSourceClass: FakeEventSource }).start();
  FakeEventSource.instances[0].emit("update", { entry_id: "unknown", text: "half" });
  FakeEventSource.instances[0].emit("done", { entry_id: "unknown", text: "finished" });
  expect(entries.value).toEqual([]);
});

it("clears deeper analysis when a correction switch resets the entry", () => {
  entries.value = [{
    entry_id: "one",
    text: "old",
    detail_html: "old detail",
    shape: "unit",
    segment_kind: "senses",
    carded_sense: 0,
    segments: [{ label: "word", context: "sentence" }],
    card_status: "added",
    card_kinds: ["Recognition"],
  }];
  const source = new FakeEventSource();
  useEventStream({ EventSourceClass: class { constructor() { return source; } } }).start();

  source.emit("reset", { entry_id: "one", ...BLANK_ANSWER });

  expect(entries.value[0].detail_html).toBe("");
  expect(entries.value[0]).toMatchObject({
    shape: null,
    segment_kind: null,
    carded_sense: null,
    segments: [],
    card_status: null,
    card_kinds: [],
  });
});

it.each([
  ["reset", {}],
  ["moved", { lang: "de", language: "Deutsch" }],
])("leaves nothing of the answer and all of the reader's own state on %s", (name, about) => {
  const own = {
    follow_up_draft: "and why",
    follow_ups: [{ id: "q", question: "why", answer: "because", state: "done" }],
    hidden: true,
    requested_shape: "unit",
    requested_reverse: "forced",
  };
  // As a device saved it from an earlier version, with a key the server no longer sends.
  entries.value = [{
    entry_id: "one",
    word: "bookshelfy",
    lang: "en",
    ...own,
    ...BLANK_ANSWER,
    status: "done",
    text: "old",
    analysis_html: "old",
    not_in_references: true,
    usage_search_url: "https://example.invalid/search",
    audio_url: "/api/audio/old.mp3",
    suggestion: "bookish",
    detail_pending: true,
    detail_error: "detail_failed",
    control_error: "the cap is spent",
    controls_expired: true,
  }];
  useEventStream({ EventSourceClass: FakeEventSource }).start();

  FakeEventSource.instances[0].emit(name, { entry_id: "one", ...about, ...BLANK_ANSWER });

  expect(entries.value[0]).toMatchObject({
    word: "bookshelfy",
    ...own,
    ...BLANK_ANSWER,
    detail_pending: false,
    controls_expired: false,
    detail_error: null,
    control_error: null,
  });
});

it("shows why a rebuild was refused, which began no run and so sent no reset", () => {
  const kept = { entry_id: "one", ...BLANK_ANSWER, status: "done", text: "kept answer" };
  entries.value = [{ ...kept, detail_error: "detail_failed" }];
  useEventStream({ EventSourceClass: FakeEventSource }).start();
  const source = FakeEventSource.instances[0];

  source.emit("accepted", kept);
  source.emit("control_error", { entry_id: "one", message: "the paid model is down" });

  expect(entries.value[0]).toMatchObject({
    ...kept,
    detail_error: "detail_failed",
    control_error: "the paid model is down",
  });
});

it("surfaces a queued control refusal on its entry", () => {
  entries.value = [{ entry_id: "one", text: "kept answer", status: "done" }];
  const stream = useEventStream({ EventSourceClass: FakeEventSource });
  stream.start();
  FakeEventSource.instances[0].emit("control_error", {
    entry_id: "one",
    message: "the daily paid-call cap is spent",
  });

  expect(entries.value[0]).toMatchObject({
    text: "kept answer",
    status: "done",
    control_error: "the daily paid-call cap is spent",
  });
});

it("keeps finished local entries without network calls on reconnect", async () => {
  replaceEntries([{ entry_id: "one", text: "current", status: "done" }]);
  const stream = useEventStream({ EventSourceClass: FakeEventSource });
  stream.start();
  const source = FakeEventSource.instances[0];

  source.emit("open");
  await stream.refresh();
  source.emit("open");
  await stream.refresh();
  expect(apiRequest).not.toHaveBeenCalled();
  expect(entries.value).toEqual([{ entry_id: "one", text: "current", status: "done" }]);
});

it("recovers only known unfinished entries and replays newer live events", async () => {
  replaceEntries([
    { entry_id: "pending", status: "pending", text: "partial" },
    { entry_id: "finished", status: "done", text: "kept" },
  ]);
  let resolveEntry;
  const fetchEntry = vi.fn(() => new Promise((resolve) => { resolveEntry = resolve; }));
  const stream = useEventStream({ EventSourceClass: FakeEventSource, fetchEntry });
  stream.start();
  const refreshing = stream.refresh();
  FakeEventSource.instances[0].emit("done", { entry_id: "pending", text: "finished live" });
  resolveEntry({ entry_id: "pending", status: "pending", text: "stale" });
  await refreshing;
  expect(fetchEntry).toHaveBeenCalledTimes(1);
  expect(fetchEntry).toHaveBeenCalledWith("pending");
  expect(entries.value[0]).toMatchObject({ text: "finished live", status: "done" });
  expect(entries.value[1].text).toBe("kept");
});

it("waits for a receipt on its way before deciding what is unfinished", async () => {
  // The stream opened after the server finished the answer and before the page read
  // the receipt: the catch-up is the only place that answer can still come from.
  let receive;
  apiRequest.mockImplementation(() => new Promise((resolve) => { receive = resolve; }));
  const fetchEntry = vi.fn(async () => ({ entry_id: "late", status: "done", text: "the answer" }));
  const sending = submitWord({ word: "late", lang: "en" }, (receipt) => {
    entries.value = [{ entry_id: receipt.entry_id, status: "pending" }];
  });
  const stream = useEventStream({ EventSourceClass: FakeEventSource, fetchEntry });
  stream.start();

  const refreshing = stream.refresh();
  receive({ entry_id: "late" });
  await sending;
  await refreshing;

  expect(fetchEntry).toHaveBeenCalledWith("late");
  expect(entries.value[0]).toMatchObject({ status: "done", text: "the answer" });
});

it("does not wait on a receipt that never came", async () => {
  apiRequest.mockRejectedValue(new TypeError("Load failed"));
  const sending = submitWord({ word: "lost", lang: "en" }, () => {});
  replaceEntries([{ entry_id: "pending", status: "pending" }]);
  const fetchEntry = vi.fn(async () => ({ entry_id: "pending", status: "done", text: "done" }));

  await Promise.all([sending.catch(() => {}), useEventStream({ fetchEntry }).refresh()]);

  expect(fetchEntry).toHaveBeenCalledWith("pending");
});

it("ends a spinner when the server no longer has the pending entry", async () => {
  replaceEntries([{ entry_id: "lost", status: "pending" }]);
  const fetchEntry = vi.fn().mockRejectedValue(Object.assign(new Error("expired"), { status: 410 }));
  await useEventStream({ fetchEntry }).refresh();
  expect(entries.value[0]).toMatchObject({ status: "error", error: "analysis_failed" });
});

it("keeps a finished analysis when a restart interrupted its detail stream", async () => {
  replaceEntries([{
    entry_id: "read",
    status: "done",
    text: "the analysis",
    detail_html: "unfinished article",
    detail_model: "gpt",
    detail_pending: true,
  }]);
  const fetchEntry = vi.fn().mockRejectedValue(Object.assign(new Error("expired"), { status: 410 }));
  await useEventStream({ fetchEntry }).refresh();
  // The analysis was never in doubt; the article can simply be asked for again.
  expect(entries.value[0]).toMatchObject({
    status: "done",
    text: "the analysis",
    detail_pending: false,
    detail_error: "detail_failed",
    detail_html: "",
    detail_model: null,
  });
  expect(entries.value[0].error).toBeUndefined();
});

it("takes only the article from a server that knows a finished entry by it alone", async () => {
  replaceEntries([
    { entry_id: "read", status: "done", text: "the analysis", card_status: "added", detail_pending: true },
  ]);
  const fetchEntry = vi.fn().mockResolvedValue({
    entry_id: "read",
    status: "done",
    text: "",
    card_status: null,
    detail_html: "<p>deep</p>",
    detail_model: "gpt",
    detail_pending: false,
  });
  await useEventStream({ fetchEntry }).refresh();
  expect(entries.value[0]).toMatchObject({
    text: "the analysis",
    card_status: "added",
    detail_html: "<p>deep</p>",
    detail_model: "gpt",
    detail_pending: false,
  });
});

it("stops calling the card expired once the server answers for the entry again", () => {
  replaceEntries([{ entry_id: "one", status: "done", text: "kept", controls_expired: true }]);
  const stream = useEventStream({ EventSourceClass: FakeEventSource });
  stream.start();
  FakeEventSource.instances[0].emit("done", { entry_id: "one", text: "kept" });
  expect(entries.value[0].controls_expired).toBe(false);
});

it("keeps a cached answer on a network failure", async () => {
  replaceEntries([{ entry_id: "kept", status: "pending", text: "partial" }]);
  const fetchEntry = vi.fn().mockRejectedValue(new Error("offline"));
  await useEventStream({ fetchEntry }).refresh();
  expect(entries.value[0]).toMatchObject({ text: "partial", status: "pending" });
});

it("replays live events after a stale reconnect snapshot", async () => {
  replaceEntries([{ entry_id: "one", status: "pending", text: "old" }]);
  let resolveRecent;
  const fetchEntry = vi.fn(() => new Promise((resolve) => {
    resolveRecent = resolve;
  }));
  const stream = useEventStream({ EventSourceClass: FakeEventSource, fetchEntry });
  stream.start();
  const source = FakeEventSource.instances[0];

  source.emit("open");
  source.emit("update", { entry_id: "one", text: "new live text" });
  resolveRecent({ entry_id: "one", text: "stale snapshot" });
  await vi.waitFor(() => expect(entries.value[0]?.text).toBe("new live text"));
});

it("renames the entry for the word a reverse lookup found", () => {
  entries.value = [
    {
      entry_id: "one",
      word: "сотл",
      lang: "en",
      status: "pending",
      requested_shape: null,
      requested_reverse: "forced",
    },
  ];
  const stream = useEventStream({ EventSourceClass: FakeEventSource });
  stream.start();

  FakeEventSource.instances[0].emit("reset", {
    entry_id: "one",
    ...BLANK_ANSWER,
    word: "table",
    typed_word: "сотл",
    read_as: "стол",
    context: "The book is on the table.",
    requested_shape: "unit",
  });

  // From here a retry sends the word found as the chip it is, without the shortcut.
  expect(entries.value[0]).toMatchObject({
    word: "table",
    typed_word: "сотл",
    read_as: "стол",
    context: "The book is on the table.",
    requested_shape: "unit",
    requested_reverse: null,
    status: "pending",
    text: "",
  });
});

it("leaves the word and what a retry sends alone on an ordinary reset", () => {
  entries.value = [
    {
      entry_id: "one",
      word: "стол",
      context: "",
      requested_shape: null,
      requested_reverse: "forced",
      text: "partial",
    },
  ];
  const stream = useEventStream({ EventSourceClass: FakeEventSource });
  stream.start();

  FakeEventSource.instances[0].emit("reset", { entry_id: "one", ...BLANK_ANSWER });

  expect(entries.value[0]).toMatchObject({
    word: "стол",
    requested_shape: null,
    requested_reverse: "forced",
    text: "",
  });
});

it("moves an entry to the tab its input is written in, and says so", () => {
  entries.value = [
    {
      entry_id: "one",
      word: "Haus",
      lang: "en",
      language: "English",
      text: "the English tab's answer",
      status: "pending",
    },
  ];
  const onMoved = vi.fn();
  const stream = useEventStream({ EventSourceClass: FakeEventSource, onMoved });
  stream.start();

  FakeEventSource.instances[0].emit("moved", {
    entry_id: "one",
    lang: "de",
    language: "Deutsch",
    ...BLANK_ANSWER,
  });

  expect(entries.value[0]).toMatchObject({
    word: "Haus",
    lang: "de",
    language: "Deutsch",
    moved: true,
    text: "",
    status: "pending",
  });
  expect(onMoved).toHaveBeenCalledWith({ entryId: "one", from: "en", to: "de" });
});

it("says an entry moved when a reconnect finds it on another tab", async () => {
  // The stream was down for the move, so the snapshot is the only word of it.
  replaceEntries([
    { entry_id: "one", word: "Haus", lang: "en", language: "English", status: "pending" },
  ]);
  let leaving;
  const onMoved = vi.fn(() => { leaving = entries.value[0].lang; });
  const fetchEntry = vi.fn(async () => ({
    entry_id: "one",
    word: "Haus",
    lang: "de",
    language: "Deutsch",
    status: "done",
    text: "the answer",
  }));
  const stream = useEventStream({ EventSourceClass: FakeEventSource, fetchEntry, onMoved });
  stream.start();

  await stream.refresh();

  expect(onMoved).toHaveBeenCalledWith({ entryId: "one", from: "en", to: "de" });
  // Told while the entry is still on the tab it is leaving.
  expect(leaving).toBe("en");
  expect(entries.value[0]).toMatchObject({ lang: "de", moved: true, status: "done" });
});

it("moves nothing when a reconnect finds the entry where it was", async () => {
  replaceEntries([{ entry_id: "one", word: "house", lang: "en", status: "pending" }]);
  const onMoved = vi.fn();
  const fetchEntry = vi.fn(async () => ({
    entry_id: "one",
    word: "house",
    lang: "en",
    status: "done",
  }));
  const stream = useEventStream({ EventSourceClass: FakeEventSource, fetchEntry, onMoved });
  stream.start();

  await stream.refresh();

  expect(onMoved).not.toHaveBeenCalled();
  expect(entries.value[0].moved).toBeUndefined();
});

describe("each unfinished entry recovers by itself", () => {
  let stream;

  function pending(...ids) {
    replaceEntries(ids.map((id) => ({ entry_id: id, status: "pending", text: "partial" })));
  }

  function shown(id) {
    return entries.value.find((entry) => entry.entry_id === id);
  }

  function connect(options = {}) {
    stream = useEventStream({ EventSourceClass: FakeEventSource, ...options });
    stream.start();
    return FakeEventSource.instances.at(-1);
  }

  function deferred() {
    const parts = {};
    parts.promise = new Promise((resolve, reject) => Object.assign(parts, { resolve, reject }));
    return parts;
  }

  const answerTo = (id) => ({ entry_id: id, status: "done", text: `answer to ${id}` });

  afterEach(() => {
    stream?.stop();
    stream = null;
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("takes an answer, an expiry, a failure and a silence each for its own entry", async () => {
    vi.useFakeTimers();
    const { apiRequest: realRequest } = await vi.importActual("../src/api/_request.js");
    apiRequest.mockImplementation(realRequest);
    let failing = true;
    const reply = (status, body) => ({
      ok: status === 200,
      status,
      headers: { get: () => null },
      json: async () => body,
    });
    const fetched = vi.fn((path, { signal } = {}) => {
      const id = path.split("/").at(-1);
      if (!failing || id === "answered") return Promise.resolve(reply(200, answerTo(id)));
      if (id === "expired") return Promise.resolve(reply(410, { detail: "request expired" }));
      if (id === "failed") return Promise.resolve(reply(503, { detail: "busy" }));
      return new Promise((_, reject) => {
        signal?.addEventListener("abort", () => reject(new DOMException("", "AbortError")));
      });
    });
    vi.stubGlobal("fetch", fetched);
    pending("silent", "failed", "expired", "answered");
    const source = connect();

    source.emit("open");
    await vi.advanceTimersByTimeAsync(0);

    expect(shown("answered")).toMatchObject({ status: "done", text: "answer to answered" });
    expect(shown("expired")).toMatchObject({ status: "error", error: "analysis_failed" });
    expect(shown("failed")).toEqual({ entry_id: "failed", status: "pending", text: "partial" });
    expect(shown("silent").status).toBe("pending");

    await vi.advanceTimersByTimeAsync(RECOVERY_TIMEOUT_MS);
    expect(shown("silent")).toEqual({ entry_id: "silent", status: "pending", text: "partial" });
    // Nothing is asked again until the stream has reconnected.
    await vi.advanceTimersByTimeAsync(10 * RECOVERY_TIMEOUT_MS);
    expect(fetched).toHaveBeenCalledTimes(4);
    expect(FakeEventSource.instances).toHaveLength(1);

    failing = false;
    source.emit("open");
    await vi.advanceTimersByTimeAsync(0);

    expect(fetched).toHaveBeenCalledTimes(6);
    expect(shown("failed")).toMatchObject({ status: "done", text: "answer to failed" });
    expect(shown("silent")).toMatchObject({ status: "done", text: "answer to silent" });
  });

  it("asks once more after a reconnect that came while the entry was being fetched", async () => {
    pending("one");
    const [stale, fresh] = [deferred(), deferred()];
    const fetchEntry = vi.fn().mockReturnValueOnce(stale.promise).mockReturnValueOnce(fresh.promise);
    const source = connect({ fetchEntry });

    source.emit("open");
    source.emit("open");
    source.emit("open");
    expect(fetchEntry).toHaveBeenCalledTimes(1);
    stale.resolve({ entry_id: "one", status: "pending", text: "older" });
    await vi.waitFor(() => expect(fetchEntry).toHaveBeenCalledTimes(2));
    fresh.resolve(answerTo("one"));

    await vi.waitFor(() => expect(shown("one").status).toBe("done"));
    expect(fetchEntry).toHaveBeenCalledTimes(2);
  });

  it("recovers what became unfinished while another entry was being fetched", async () => {
    pending("slow");
    const slow = deferred();
    const fetchEntry = vi.fn((id) => (id === "slow" ? slow.promise : Promise.resolve(answerTo(id))));
    const source = connect({ fetchEntry });

    source.emit("open");
    entries.value.push({ entry_id: "later", status: "pending" });
    source.emit("open");

    await vi.waitFor(() => expect(shown("later").status).toBe("done"));
    expect(shown("slow").status).toBe("pending");
  });

  it("does not hold the others back for a receipt that is slow to come", async () => {
    apiRequest.mockImplementation(() => new Promise(() => {}));
    void submitWord({ word: "stuck", lang: "en" }, () => {});
    pending("one");
    const source = connect({ fetchEntry: async (id) => answerTo(id) });

    source.emit("open");

    await vi.waitFor(() => expect(shown("one").status).toBe("done"));
    receiptsInFlight.clear();
  });

  it("keeps what the reader typed on an entry the server turned out to have forgotten", async () => {
    pending("one");
    const lost = deferred();
    connect({ fetchEntry: () => lost.promise }).emit("open");

    entries.value[0] = { ...entries.value[0], follow_up_draft: "and why" };
    lost.reject(Object.assign(new Error("expired"), { status: 410 }));

    await vi.waitFor(() => expect(shown("one").status).toBe("error"));
    expect(shown("one").follow_up_draft).toBe("and why");
  });

  it("drops a reply that comes after the words screen has been left", async () => {
    pending("one");
    const left = deferred();
    connect({ fetchEntry: () => left.promise }).emit("open");
    stream.stop();

    connect({ fetchEntry: async (id) => answerTo(id) }).emit("open");
    await vi.waitFor(() => expect(shown("one").status).toBe("done"));
    left.resolve({ entry_id: "one", status: "pending", text: "older" });
    await new Promise((resolve) => setTimeout(resolve));

    expect(shown("one")).toMatchObject(answerTo("one"));
  });
});

describe("an event against a snapshot of the same entry", () => {
  const MOVED = { entry_id: "one", lang: "de", language: "Deutsch", ...BLANK_ANSWER };
  let stream;
  let source;
  let arrive;
  let onMoved;

  // One entry is being fetched: `arrive` delivers what the server made of it.
  function fetching(entry = {}) {
    replaceEntries([
      { entry_id: "one", word: "Haus", lang: "en", language: "English", status: "pending", ...entry },
    ]);
    onMoved = vi.fn(({ entryId, from }) => {
      // The reader is followed only while the entry is still on the tab it is leaving.
      expect(entries.value.find((item) => item.entry_id === entryId).lang).toBe(from);
    });
    let answer;
    const fetchEntry = vi.fn(() => new Promise((resolve) => { answer = resolve; }));
    stream = useEventStream({ EventSourceClass: FakeEventSource, fetchEntry, onMoved });
    stream.start();
    source = FakeEventSource.instances[0];
    const refreshing = stream.refresh();
    arrive = async (snapshot) => {
      answer({ entry_id: "one", word: "Haus", lang: "en", language: "English", ...snapshot });
      await refreshing;
    };
  }

  afterEach(() => stream.stop());

  it("announces a move once when an older snapshot still has the entry on its first tab", async () => {
    fetching();
    source.emit("moved", MOVED);
    await arrive({ status: "pending", text: "the English tab's answer" });

    expect(onMoved.mock.calls).toEqual([[{ entryId: "one", from: "en", to: "de" }]]);
    expect(entries.value[0]).toMatchObject({ lang: "de", language: "Deutsch", moved: true, text: "" });
  });

  it("announces a move once when the event and the snapshot both tell of it", async () => {
    fetching();
    source.emit("moved", MOVED);
    await arrive({ lang: "de", language: "Deutsch", status: "pending", text: "" });

    expect(onMoved).toHaveBeenCalledTimes(1);
  });

  it("announces a move once when its events come after the snapshot that showed it", async () => {
    fetching();
    await arrive({ lang: "de", language: "Deutsch", status: "pending", text: "" });
    source.emit("accepted", {
      entry_id: "one", word: "Haus", lang: "en", language: "English", ...BLANK_ANSWER,
    });
    expect(entries.value[0].lang).toBe("de");
    source.emit("moved", MOVED);

    expect(onMoved.mock.calls).toEqual([[{ entryId: "one", from: "en", to: "de" }]]);
    expect(entries.value[0]).toMatchObject({ lang: "de", language: "Deutsch", moved: true });
  });

  it("announces two moves that follow one another as two", async () => {
    fetching();
    source.emit("moved", MOVED);
    source.emit("moved", { ...MOVED, lang: "fr", language: "Français" });
    await arrive({ status: "pending", text: "" });

    expect(onMoved.mock.calls).toEqual([
      [{ entryId: "one", from: "en", to: "de" }],
      [{ entryId: "one", from: "de", to: "fr" }],
    ]);
    expect(entries.value[0].lang).toBe("fr");
  });

  it("learns a move from the snapshot when the events of the entry say nothing of it", async () => {
    fetching();
    source.emit("done", { entry_id: "one", ...BLANK_ANSWER, action: "added", text: "the answer" });
    await arrive({ lang: "de", language: "Deutsch", status: "pending", text: "" });

    expect(onMoved.mock.calls).toEqual([[{ entryId: "one", from: "en", to: "de" }]]);
    expect(entries.value[0]).toMatchObject({ lang: "de", status: "done", text: "the answer" });
  });

  it("starts over with the event that says so, whatever the older snapshot holds", async () => {
    fetching();
    source.emit("reset", { entry_id: "one", ...BLANK_ANSWER });
    source.emit("update", { entry_id: "one", text: "the new" });
    await arrive({ ...BLANK_ANSWER, status: "done", text: "the old answer", card_status: "added" });

    expect(entries.value[0]).toMatchObject({ status: "pending", text: "the new", card_status: null });
  });

  it("keeps the whole of a finished answer over a piece of it heard before", async () => {
    fetching();
    source.emit("update", { entry_id: "one", text: "half an" });
    await arrive({ status: "done", text: "half an answer" });
    expect(entries.value[0]).toMatchObject({ status: "done", text: "half an answer" });

    // Nor does a piece still on its way cut it short again.
    source.emit("update", { entry_id: "one", text: "half an ans" });
    expect(entries.value[0].text).toBe("half an answer");
  });

  it("keeps an article heard to its end over a snapshot with half of it", async () => {
    fetching({ status: "done", text: "the analysis", detail_pending: true });
    source.emit("detail", { entry_id: "one", text: "whole", model: "gpt" });
    await arrive({ detail_html: "wh", detail_model: "gpt", detail_pending: true });

    expect(entries.value[0]).toMatchObject({
      text: "the analysis",
      detail_html: "whole",
      detail_pending: false,
    });
  });

  it("does not take back an article asked for since the answer was heard", async () => {
    fetching();
    source.emit("done", { entry_id: "one", ...BLANK_ANSWER, action: "added", text: "the answer" });
    entries.value[0] = { ...entries.value[0], detail_pending: true };
    await arrive({ ...BLANK_ANSWER, detail_pending: false });

    expect(entries.value[0]).toMatchObject({ status: "done", text: "the answer", detail_pending: true });
  });
});

describe("a stream the browser has given up on", () => {
  let stream;

  function opened(options = {}) {
    stream = useEventStream({ EventSourceClass: FakeEventSource, ...options });
    stream.start();
    return FakeEventSource.instances[0];
  }

  // What the browser does with any answer but 200, such as Tailscale's 502.
  function refuse(source) {
    source.readyState = CLOSED;
    source.emit("error");
  }

  function turnPage(state) {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
    document.dispatchEvent(new Event("visibilitychange"));
  }

  afterEach(() => {
    stream?.stop();
    stream = null;
    delete document.visibilityState;
  });

  it("is opened again on the first answer the server gives, and catches up on the way", async () => {
    replaceEntries([{ entry_id: "sent", status: "pending", text: "" }]);
    const fetchEntry = vi.fn(async () => ({ entry_id: "sent", status: "done", text: "the answer" }));
    refuse(opened({ fetchEntry }));

    noteFailure("app-down");
    expect(FakeEventSource.instances).toHaveLength(1);
    noteAnswer();
    expect(FakeEventSource.instances).toHaveLength(2);

    FakeEventSource.instances[1].emit("open");
    await vi.waitFor(() =>
      expect(entries.value[0]).toMatchObject({ status: "done", text: "the answer" }),
    );
    expect(fetchEntry).toHaveBeenCalledWith("sent");
  });

  it.each([
    ["the page is returned to", () => turnPage("visible")],
    ["the device comes back online", () => window.dispatchEvent(new Event("online"))],
  ])("is opened again when %s", (_, moment) => {
    refuse(opened());

    moment();

    expect(FakeEventSource.instances).toHaveLength(2);
    expect(FakeEventSource.instances[1].url).toBe("/api/events");
  });

  it("is not opened again when the page is only left", () => {
    refuse(opened());

    turnPage("hidden");

    expect(FakeEventSource.instances).toHaveLength(1);
  });

  it.each([
    ["still reconnecting", CONNECTING],
    ["open", OPEN],
  ])("leaves a stream %s to the browser", (_, state) => {
    opened().readyState = state;

    noteAnswer();
    turnPage("visible");
    window.dispatchEvent(new Event("online"));

    expect(FakeEventSource.instances).toHaveLength(1);
  });

  it("opens a single stream however many moments say the server is back", () => {
    refuse(opened());

    noteAnswer();
    turnPage("visible");
    window.dispatchEvent(new Event("online"));
    noteAnswer();

    expect(FakeEventSource.instances).toHaveLength(2);
  });

  it("opens nothing once the words screen has stopped it", () => {
    refuse(opened());
    stream.stop();

    noteAnswer();
    turnPage("visible");
    window.dispatchEvent(new Event("online"));

    expect(FakeEventSource.instances).toHaveLength(1);
  });

  it("waits, once opened again, for the receipt whose answer opened it", async () => {
    // The server's answer is noted before its receipt is read, so the new stream can
    // open while the word it is there for is still unknown to the page.
    let receive;
    apiRequest.mockImplementation(() => {
      noteAnswer();
      return new Promise((resolve) => { receive = resolve; });
    });
    const fetchEntry = vi.fn(async () => ({ entry_id: "late", status: "done", text: "the answer" }));
    refuse(opened({ fetchEntry }));

    const sending = submitWord({ word: "late", lang: "en" }, (receipt) => {
      entries.value = [{ entry_id: receipt.entry_id, status: "pending" }];
    });
    expect(FakeEventSource.instances).toHaveLength(2);
    FakeEventSource.instances[1].emit("open");
    receive({ entry_id: "late" });
    await sending;

    await vi.waitFor(() =>
      expect(entries.value[0]).toMatchObject({ status: "done", text: "the answer" }),
    );
    expect(fetchEntry).toHaveBeenCalledWith("late");
  });
});
