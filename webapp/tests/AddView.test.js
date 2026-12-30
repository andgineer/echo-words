import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";

vi.mock("../src/api/_request.js", () => ({ apiRequest: vi.fn() }));

import { apiRequest } from "../src/api/_request.js";
import { entries, restoreEntries } from "../src/composables/useEntries.js";
import {
  _resetForTest as resetQueue,
  enqueueWord,
  flushQueue,
} from "../src/composables/useResendQueue.js";
import { ServerUnreachable } from "../src/composables/useServerReach.js";
import { languages, selected } from "../src/composables/useLanguage.js";
import { catalog, target } from "../src/composables/useTarget.js";
import { locale } from "../src/i18n/index.js";
import AddView from "../src/views/AddView.vue";
import { EPIC, FEATURE, labelBehavior } from "./allure-taxonomy.js";

const OPTIONS = [
  { code: "en", name: "English" },
  { code: "de", name: "Deutsch" },
];

beforeEach(async () => {
  await labelBehavior(EPIC.VOCABULARY_ANALYSIS, FEATURE.INPUT_AND_LANGUAGES, "Word submission");
  languages.value = [];
  entries.value = [];
  selected.value = "";
  catalog.value = [];
  target.value = null;
  locale.value = "en";
  localStorage.clear();
  resetQueue();
  apiRequest.mockReset();
  apiRequest.mockImplementation(async (path) => {
    if (path === "/api/languages") return OPTIONS;
    throw new Error(`Unexpected request: ${path}`);
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  delete document.execCommand;
  locale.value = "en";
  localStorage.clear();
});

const DIRECTORY = [
  { code: "en", english: "English", russian: "английский", script: "latin" },
  { code: "de", english: "German", russian: "немецкий", script: "latin" },
  { code: "ru", english: "Russian", russian: "русский", script: "cyrillic" },
];

class FakeEventSource {
  static last = null;

  constructor() {
    this.listeners = new Map();
    FakeEventSource.last = this;
  }

  addEventListener(name, callback) {
    this.listeners.set(name, [...(this.listeners.get(name) || []), callback]);
  }

  emit(name, data) {
    for (const callback of this.listeners.get(name) || []) callback({ data: JSON.stringify(data) });
  }

  close() {}
}

// The receipt says what the submission became: the `?` shortcut stripped and the
// wording normalized, so the page never has to work that out for itself.
function accepts(entryId, { word = null, lookupOnly = false, reverse = null, before = null } = {}) {
  apiRequest.mockImplementation(async (path, init) => {
    if (path === "/api/languages") return OPTIONS;
    if (path === "/api/words") {
      // What the event stream delivers while the receipt is still on its way.
      before?.();
      return {
        entry_id: entryId,
        word: word ?? init.body.word,
        lookup_only: lookupOnly,
        reverse,
      };
    }
    throw new Error(`Unexpected request: ${path}`);
  });
}

function posted() {
  return apiRequest.mock.calls.find(([path]) => path === "/api/words")[1].body;
}

function unit(entryId, word, lang = "en", extra = {}) {
  return {
    entry_id: entryId,
    word,
    lang,
    language: lang === "de" ? "Deutsch" : "English",
    lookup_only: false,
    status: "done",
    shape: "unit",
    text: `${word} — meaning`,
    card_status: "added",
    card_kinds: ["Recognition"],
    ...extra,
  };
}

function textEntry() {
  return {
    entry_id: "entry-1",
    word: "Er steht jeden Morgen um sechs auf.",
    lang: "de",
    language: "Deutsch",
    lookup_only: false,
    shape: "text",
    status: "done",
    text: "Он встаёт каждое утро в шесть.",
    segment_kind: "text",
    segments: [
      {
        label: "steht auf",
        reason: "Trennbares Verb.",
        context: "Er steht jeden Morgen um sechs auf.",
      },
    ],
  };
}

describe("AddView", () => {
  it.each(["\n", "\r", "\r\n"])("pastes %j as a space and submits the Vue value", async (lineBreak) => {
    accepts("entry-1");
    const wrapper = mount(AddView);
    await flushPromises();
    const input = wrapper.get("#word");
    await input.setValue("before OLD after");
    input.element.setSelectionRange(7, 10);
    const insert = vi.fn((command, showUi, text) => {
      input.element.setRangeText(text, 7, 10, "end");
      input.element.dispatchEvent(new Event("input", { bubbles: true }));
      return true;
    });
    Object.defineProperty(document, "execCommand", { configurable: true, value: insert });
    const event = new Event("paste", { bubbles: true, cancelable: true });
    Object.defineProperty(event, "clipboardData", {
      value: { getData: () => `one${lineBreak}two` },
    });

    input.element.dispatchEvent(event);
    await wrapper.get(".submit").trigger("click");
    await flushPromises();

    expect(event.defaultPrevented).toBe(true);
    expect(insert).toHaveBeenCalledWith("insertText", false, "one two");
    expect(posted().word).toBe("before one two after");
  });

  it.each(["one two", ""])("leaves single-line paste %j to the browser", async (text) => {
    const wrapper = mount(AddView);
    await flushPromises();
    const input = wrapper.get("#word");
    await input.setValue("unchanged");
    const event = new Event("paste", { bubbles: true, cancelable: true });
    Object.defineProperty(event, "clipboardData", { value: { getData: () => text } });

    input.element.dispatchEvent(event);

    expect(event.defaultPrevented).toBe(false);
    expect(input.element.value).toBe("unchanged");
  });

  it("renders the language row, one field, and the empty state", async () => {
    const wrapper = mount(AddView);
    await flushPromises();

    expect(wrapper.findAll(".lang-btn").map((button) => button.text())).toEqual([
      "English",
      "Deutsch",
    ]);
    expect(wrapper.get('[data-testid="lang-en"]').classes()).toContain("active");
    expect(wrapper.get("#word").attributes("placeholder")).toBe("A word or a text");
    expect(wrapper.text()).toContain("Word analyses will appear here");
    // The placeholder carries the whole instruction and the card carries the deletion.
    expect(wrapper.find("label[for='word']").exists()).toBe(false);
    expect(wrapper.find(".lookup").exists()).toBe(false);
    expect(wrapper.find(".chips").exists()).toBe(false);
  });

  it("submits the word for the selected language and shows it pending at once", async () => {
    accepts("entry-1");
    const wrapper = mount(AddView);
    await flushPromises();
    await wrapper.get('[data-testid="lang-de"]').trigger("click");
    await wrapper.get("#word").setValue("Straße");

    await wrapper.get(".submit").trigger("click");
    await flushPromises();

    expect(apiRequest).toHaveBeenCalledWith("/api/words", {
      method: "POST",
      timeoutMs: 15_000,
      body: {
        word: "Straße",
        lang: "de",
        lookup_only: false,
        request_id: expect.any(String),
      },
    });
    // No event has arrived yet: the pending state is the app's own answer to the tap.
    expect(wrapper.get(".entry-title").text()).toBe("Straße");
    expect(wrapper.get(".working").text()).toContain("Analysing “Straße”");
    expect(wrapper.get('[data-testid="chip-entry-1"]').classes()).toContain("running");
    expect(wrapper.get("#word").element.value).toBe("");
  });

  it("shows a backend validation hint without creating an entry", async () => {
    apiRequest.mockImplementation(async (path) => {
      if (path === "/api/languages") return OPTIONS;
      throw new Error("“English” needs the Latin script.");
    });
    const wrapper = mount(AddView);
    await flushPromises();
    await wrapper.get("#word").setValue("слово");

    await wrapper.get(".submit").trigger("click");
    await flushPromises();

    expect(wrapper.get(".hint").text()).toBe("“English” needs the Latin script.");
    expect(wrapper.find(".deck").exists()).toBe(false);
  });

  it("queues a word when its POST cannot reach the backend", async () => {
    apiRequest.mockImplementation(async (path) => {
      if (path === "/api/languages") return OPTIONS;
      throw new ServerUnreachable("offline");
    });
    const wrapper = mount(AddView);
    await flushPromises();
    await wrapper.get("#word").setValue("offline");

    await wrapper.get(".submit").trigger("click");
    await flushPromises();

    const saved = JSON.parse(localStorage.getItem("echo-words-resend-queue"));
    expect(saved[0].body).toEqual({
      word: "offline",
      lang: "en",
      lookup_only: false,
      request_id: expect.any(String),
    });
    const posted = apiRequest.mock.calls.find(([path]) => path === "/api/words")[1].body;
    expect(saved[0].body.request_id).toBe(posted.request_id);
    expect(wrapper.get(".hint").text()).toContain("will be sent later");
    expect(wrapper.get("#word").element.value).toBe("");
  });

  it.each([
    [new ServerUnreachable("offline"), "No connection", false],
    [new ServerUnreachable("unreachable"), "The server isn't answering", true],
    [new ServerUnreachable("no-answer"), "The server isn't answering", true],
    [new ServerUnreachable("app-down"), "echo-words isn't running on the server", true],
    [Object.assign(new Error("Internal Server Error"), { status: 500 }), "ran into an error", false],
  ])("names what failed when a word is saved for later (%s)", async (error, text, checks) => {
    apiRequest.mockImplementation(async (path) => {
      if (path === "/api/languages") return OPTIONS;
      throw error;
    });
    const wrapper = mount(AddView);
    await flushPromises();
    await wrapper.get("#word").setValue("word");

    await wrapper.get(".submit").trigger("click");
    await flushPromises();

    expect(wrapper.get(".hint").text()).toContain(text);
    expect(wrapper.get(".hint").text()).toContain("the word is saved and will be sent later");
    expect(wrapper.find('[data-testid="what-to-check"]').exists()).toBe(checks);
  });

  it("opens the status screen from the hint of a word the server did not take", async () => {
    apiRequest.mockImplementation(async (path) => {
      if (path === "/api/languages") return OPTIONS;
      throw new ServerUnreachable("no-answer");
    });
    const wrapper = mount(AddView);
    await flushPromises();
    await wrapper.get("#word").setValue("word");
    await wrapper.get(".submit").trigger("click");
    await flushPromises();

    await wrapper.get('[data-testid="what-to-check"]').trigger("click");

    expect(wrapper.emitted("navigate")).toEqual([["status"]]);
  });

  it("passes punctuation on a direct single-word submission to server validation", async () => {
    apiRequest.mockImplementation(async (path) => {
      if (path === "/api/languages") return OPTIONS;
      if (path === "/api/words") throw new Error("Letters, spaces, hyphens and apostrophes only.");
      throw new Error(`Unexpected request: ${path}`);
    });
    const wrapper = mount(AddView);
    await flushPromises();
    await wrapper.get("#word").setValue("hello!");

    await wrapper.get(".submit").trigger("click");
    await flushPromises();

    expect(apiRequest.mock.calls.find(([path]) => path === "/api/words")[1].body.word).toBe(
      "hello!",
    );
    expect(wrapper.get(".hint").text()).toBe("Letters, spaces, hyphens and apostrophes only.");
  });

  it("posts a multi-word input whole and never asks which word was meant", async () => {
    accepts("entry-1");
    const wrapper = mount(AddView);
    await flushPromises();
    await wrapper.get('[data-testid="lang-de"]').trigger("click");
    await wrapper.get("#word").setValue("Rad fahren");

    await wrapper.get(".submit").trigger("click");
    await flushPromises();

    expect(apiRequest.mock.calls.find(([path]) => path === "/api/words")[1].body).toEqual({
      word: "Rad fahren",
      lang: "de",
      lookup_only: false,
      request_id: expect.any(String),
    });
  });

  // The checkbox is gone; the shortcut it duplicated is not.
  it("leaves a leading lookup shortcut to the backend", async () => {
    accepts("entry-1");
    const wrapper = mount(AddView);
    await flushPromises();
    await wrapper.get("#word").setValue("? kick the bucket");

    await wrapper.get(".submit").trigger("click");
    await flushPromises();

    const body = apiRequest.mock.calls.find(([path]) => path === "/api/words")[1].body;
    expect(body.word).toBe("? kick the bucket");
    expect(body.lookup_only).toBe(false);
  });

  // Nothing after the receipt carries the word, so a guess here would stay in the rail.
  it("puts the submission in the rail as the backend read it, not as it was typed", async () => {
    accepts("entry-1", { word: "kick the bucket", lookupOnly: true });
    const wrapper = mount(AddView);
    await flushPromises();
    await wrapper.get("#word").setValue("? kick the bucket");

    await wrapper.get(".submit").trigger("click");
    await flushPromises();

    expect(wrapper.get('[data-testid="chip-entry-1"]').text()).toBe("kick the bucket");
    expect(wrapper.get(".entry-title").text()).toBe("kick the bucket");
    expect(entries.value[0].lookup_only).toBe(true);
  });

  describe("the rail", () => {
    it("shows only the selected language's entries, newest first", async () => {
      entries.value = [
        unit("entry-3", "Straße", "de"),
        unit("entry-2", "window", "en"),
        unit("entry-1", "house", "en"),
      ];
      const wrapper = mount(AddView);
      await flushPromises();

      expect(wrapper.findAll(".chip").map((chip) => chip.text())).toEqual(["window", "house"]);
      expect(wrapper.get(".entry-title").text()).toBe("window");

      await wrapper.get('[data-testid="lang-de"]').trigger("click");
      await flushPromises();

      expect(wrapper.findAll(".chip").map((chip) => chip.text())).toEqual(["Straße"]);
      expect(wrapper.get(".entry-title").text()).toBe("Straße");
    });

    it("opens the entry whose chip was tapped", async () => {
      entries.value = [unit("entry-2", "window"), unit("entry-1", "house")];
      const wrapper = mount(AddView);
      await flushPromises();
      expect(wrapper.get(".entry-title").text()).toBe("window");

      await wrapper.get('[data-testid="chip-entry-1"]').trigger("click");
      await flushPromises();

      expect(wrapper.get(".entry-title").text()).toBe("house");
      expect(wrapper.get('[data-testid="chip-entry-1"]').classes()).toContain("active");
    });

    it("walks the rail when the card is swiped, and stops at either end", async () => {
      entries.value = [unit("entry-2", "window"), unit("entry-1", "house")];
      const wrapper = mount(AddView);
      await flushPromises();

      const deck = wrapper.get(".deck");
      await deck.trigger("pointerdown", { clientX: 200 });
      await deck.trigger("pointermove", { clientX: 100 });
      await deck.trigger("pointerup");
      await flushPromises();
      expect(wrapper.get(".entry-title").text()).toBe("house");

      // Nothing older to move on to; the card stays where it is.
      await deck.trigger("pointerdown", { clientX: 200 });
      await deck.trigger("pointermove", { clientX: 100 });
      await deck.trigger("pointerup");
      await flushPromises();
      expect(wrapper.get(".entry-title").text()).toBe("house");

      await deck.trigger("pointerdown", { clientX: 100 });
      await deck.trigger("pointermove", { clientX: 200 });
      await deck.trigger("pointerup");
      await flushPromises();
      expect(wrapper.get(".entry-title").text()).toBe("window");
    });

    it("returns each language to the word it was left on", async () => {
      entries.value = [
        unit("entry-4", "Fenster", "de"),
        unit("entry-3", "Straße", "de"),
        unit("entry-2", "window", "en"),
        unit("entry-1", "house", "en"),
      ];
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get('[data-testid="chip-entry-1"]').trigger("click");
      await wrapper.get('[data-testid="lang-de"]').trigger("click");
      await flushPromises();
      expect(wrapper.get(".entry-title").text()).toBe("Fenster");

      await wrapper.get('[data-testid="lang-en"]').trigger("click");
      await flushPromises();

      expect(wrapper.get(".entry-title").text()).toBe("house");
    });

    it("has no rail and no card for a language with nothing in it yet", async () => {
      entries.value = [unit("entry-1", "house", "en")];
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get('[data-testid="lang-de"]').trigger("click");
      await flushPromises();

      expect(wrapper.find(".chips").exists()).toBe(false);
      expect(wrapper.find(".deck").exists()).toBe(false);
      expect(wrapper.get(".empty").text()).toBe("Word analyses will appear here.");
    });

    // A number and a pair of arrows say less than the chip under the card does.
    it("shows no pager", async () => {
      entries.value = [unit("entry-2", "window"), unit("entry-1", "house")];
      const wrapper = mount(AddView);
      await flushPromises();

      expect(wrapper.text()).not.toContain("1 / 2");
      expect(wrapper.find(".pager").exists()).toBe(false);
    });
  });

  describe("the controls on the open card", () => {
    it("asks the backend to switch onto the suggested spelling", async () => {
      entries.value = [unit("entry-1", "envi", "en", { suggestion: "envy" })];
      apiRequest.mockImplementation(async (path) => {
        if (path === "/api/languages") return OPTIONS;
        if (path === "/api/words/entry-1/switch") return { queued: true };
        throw new Error(`Unexpected request: ${path}`);
      });
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(".correction").trigger("click");
      await flushPromises();

      expect(apiRequest).toHaveBeenCalledWith("/api/words/entry-1/switch", { method: "POST" });
    });

    it("deletes only the open card's own note, and only once confirmed", async () => {
      await labelBehavior(EPIC.ANKI_CARDS, FEATURE.COLLECTION, "Card deletion");
      entries.value = [unit("entry-2", "window"), unit("entry-1", "house")];
      apiRequest.mockImplementation(async (path) => {
        if (path === "/api/languages") return OPTIONS;
        if (path === "/api/words/entry-2/delete-card") return { deleted: "window" };
        throw new Error(`Unexpected request: ${path}`);
      });
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(".delete-card").trigger("click");
      await flushPromises();
      expect(
        apiRequest.mock.calls.filter(([path]) => path.endsWith("/delete-card")),
      ).toHaveLength(0);

      await wrapper.get(".confirm-yes").trigger("click");
      await flushPromises();

      expect(
        apiRequest.mock.calls.filter(([path]) => path.endsWith("/delete-card")),
      ).toEqual([["/api/words/entry-2/delete-card", { method: "POST" }]]);
    });

    // Anki is never touched by this one, so it asks nothing before acting and offers
    // the way back afterwards instead.
    it("takes an analysis off the list without touching Anki, and offers it back", async () => {
      await labelBehavior(EPIC.ANKI_CARDS, FEATURE.COLLECTION, "Card deletion");
      entries.value = [unit("entry-2", "window"), unit("entry-1", "house")];
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(".remove-entry").trigger("click");
      await flushPromises();

      expect(apiRequest.mock.calls.map(([path]) => path)).toEqual(["/api/languages"]);
      expect(wrapper.find(".entry-title").exists()).toBe(false);
      expect(wrapper.get(".removed-text").text()).toBe(
        "Removed from the list — nothing changed in Anki.",
      );
      expect(wrapper.findAll(".chip").map((chip) => chip.text())).toEqual(["house"]);

      await wrapper.get(".undo-remove").trigger("click");
      await flushPromises();

      expect(wrapper.get(".entry-title").text()).toBe("window");
      expect(wrapper.findAll(".chip").map((chip) => chip.text())).toEqual(["window", "house"]);
    });

    it("takes the entry's questions off with it and puts them back on undo", async () => {
      const thread = [{ id: "t-1", question: "Why a window?", answer: "Light.", state: "done" }];
      entries.value = [
        unit("entry-2", "window", "en", { follow_ups: thread, follow_up_draft: "And a door?" }),
        unit("entry-1", "house"),
      ];
      const wrapper = mount(AddView);
      await flushPromises();
      expect(wrapper.get(".turn-question").text()).toBe("Why a window?");

      await wrapper.get(".remove-entry").trigger("click");
      await flushPromises();
      expect(wrapper.find(".turn").exists()).toBe(false);

      await wrapper.get(".undo-remove").trigger("click");
      await flushPromises();

      expect(wrapper.get(".turn-question").text()).toBe("Why a window?");
      expect(wrapper.get(".turn-answer").text()).toBe("Light.");
      expect(wrapper.get(".ask-field").element.value).toBe("And a door?");
    });

    it("opens each entry on its own conversation, and an older one on none", async () => {
      entries.value = [
        unit("entry-2", "window", "en", {
          follow_ups: [{ id: "t-1", question: "Why a window?", answer: "Light.", state: "done" }],
        }),
        unit("entry-1", "house"),
      ];
      const wrapper = mount(AddView);
      await flushPromises();
      expect(wrapper.findAll(".turn")).toHaveLength(1);

      await wrapper.get('[data-testid="chip-entry-1"]').trigger("click");
      await flushPromises();

      expect(wrapper.get(".entry-title").text()).toBe("house");
      expect(wrapper.findAll(".turn")).toHaveLength(0);
      expect(wrapper.get(".ask-field").element.value).toBe("");
    });

    it("drops the offer to undo as soon as another word is opened", async () => {
      entries.value = [unit("entry-2", "window"), unit("entry-1", "house")];
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(".remove-entry").trigger("click");
      await flushPromises();
      await wrapper.get('[data-testid="chip-entry-1"]').trigger("click");
      await flushPromises();

      expect(wrapper.find(".removed-text").exists()).toBe(false);
      expect(wrapper.get(".entry-title").text()).toBe("house");
    });

    it("says on the card itself that its note had already gone", async () => {
      await labelBehavior(EPIC.ANKI_CARDS, FEATURE.COLLECTION, "Card deletion");
      entries.value = [unit("entry-2", "window"), unit("entry-1", "house")];
      apiRequest.mockImplementation(async (path) => {
        if (path === "/api/languages") return OPTIONS;
        if (path === "/api/words/entry-2/delete-card") throw new Error("nothing to delete");
        throw new Error(`Unexpected request: ${path}`);
      });
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(".delete-card").trigger("click");
      await wrapper.get(".confirm-yes").trigger("click");
      await flushPromises();

      expect(wrapper.get(".entry-error").text()).toBe("nothing to delete");
      expect(wrapper.find(".hint").exists()).toBe(false);
    });

    it("marks the paid call as running on the card and on its chip", async () => {
      let settle;
      apiRequest.mockImplementation(async (path) => {
        if (path === "/api/languages") return OPTIONS;
        if (path === "/api/words/entry-1/detail") {
          return new Promise((resolve) => {
            settle = () => resolve({ queued: true });
          });
        }
        throw new Error(`Unexpected request: ${path}`);
      });
      entries.value = [unit("entry-1", "house", "en")];
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(".detail").trigger("click");
      await flushPromises();

      expect(wrapper.find(".progress").exists()).toBe(true);
      expect(wrapper.get(".working").text()).toContain("Building the full entry");
      expect(wrapper.get('[data-testid="chip-entry-1"]').classes()).toContain("running");

      settle();
      await flushPromises();
      // Still running: only the streamed answer ends it.
      expect(wrapper.get('[data-testid="chip-entry-1"]').classes()).toContain("running");
    });

    it("stops saying a paid call is running when it is refused, on the card that asked", async () => {
      apiRequest.mockImplementation(async (path) => {
        if (path === "/api/languages") return OPTIONS;
        if (path === "/api/words/entry-1/detail") throw new Error("the daily cap is spent");
        throw new Error(`Unexpected request: ${path}`);
      });
      entries.value = [unit("entry-1", "house", "en")];
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(".detail").trigger("click");
      await flushPromises();

      // The control lives on the card, so its refusal is read there and not over the rail.
      expect(wrapper.get(".entry-error").text()).toBe("the daily cap is spent");
      expect(wrapper.find(".hint").exists()).toBe(false);
      expect(wrapper.find(".progress").exists()).toBe(false);
      expect(wrapper.get('[data-testid="chip-entry-1"]').classes()).not.toContain("running");
    });

    it.each([
      ["detail", ".detail", {}],
      ["rebuild", ".paid-answer", { card_status: "failed", paid_answer_available: true }],
    ])("words a paid call the server refused by its code (%s)", async (action, button, answer) => {
      apiRequest.mockImplementation(async (path) => {
        if (path === "/api/languages") return OPTIONS;
        if (path === `/api/words/entry-1/${action}`) {
          throw Object.assign(new Error("the daily paid-call cap (1) is spent"), {
            status: 409,
            reason: "cap",
          });
        }
        throw new Error(`Unexpected request: ${path}`);
      });
      entries.value = [{ ...unit("entry-1", "house", "en"), ...answer }];
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(button).trigger("click");
      await flushPromises();
      expect(wrapper.get(".entry-error").text()).toBe(
        "The daily paid-call limit is spent. Retry after midnight UTC.",
      );

      locale.value = "ru";
      await flushPromises();
      expect(wrapper.get(".entry-error").text()).toBe(
        "Суточный лимит платных запросов исчерпан. Повторите после 00:00 UTC.",
      );
    });

    it("shows an article the backend already had without waiting on an event", async () => {
      apiRequest.mockImplementation(async (path) => {
        if (path === "/api/languages") return OPTIONS;
        if (path === "/api/words/entry-1/detail") {
          return { entry_id: "entry-1", detail_html: "<p>kept</p>", cached: true };
        }
        throw new Error(`Unexpected request: ${path}`);
      });
      entries.value = [unit("entry-1", "house", "en")];
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(".detail").trigger("click");
      await flushPromises();

      expect(wrapper.get(".entry-detail").html()).toContain("kept");
      expect(wrapper.find(".progress").exists()).toBe(false);
    });

    it("sends the deeper article what the browser kept, which a restarted server lacks", async () => {
      apiRequest.mockImplementation(async (path) => {
        if (path === "/api/languages") return OPTIONS;
        if (path === "/api/words/entry-1/detail") return { entry_id: "entry-1", queued: true };
        throw new Error(`Unexpected request: ${path}`);
      });
      entries.value = [
        unit("entry-1", "houses", "en", {
          detail_word: "house",
          context: "two houses",
        }),
      ];
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(".detail").trigger("click");
      await flushPromises();

      expect(apiRequest).toHaveBeenCalledWith("/api/words/entry-1/detail", {
        method: "POST",
        body: { lang: "en", shape: "unit", word: "house", context: "two houses" },
      });
    });

    it("asks about the submitted word for an entry saved before it kept the article's", async () => {
      apiRequest.mockImplementation(async (path) => {
        if (path === "/api/languages") return OPTIONS;
        if (path === "/api/words/entry-1/detail") return { entry_id: "entry-1", queued: true };
        throw new Error(`Unexpected request: ${path}`);
      });
      entries.value = [unit("entry-1", "house", "en")];
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(".detail").trigger("click");
      await flushPromises();

      expect(apiRequest.mock.calls.at(-1)[1].body).toEqual({
        lang: "en",
        shape: "unit",
        word: "house",
        context: "",
      });
    });

    it("says in the reader's language, not the server's, that the card can no longer be changed", async () => {
      await labelBehavior(EPIC.ANKI_CARDS, FEATURE.COLLECTION, "Card deletion");
      locale.value = "ru";
      entries.value = [unit("entry-1", "house")];
      apiRequest.mockImplementation(async (path) => {
        if (path === "/api/languages") return OPTIONS;
        if (path === "/api/words/entry-1/delete-card") {
          throw Object.assign(new Error("request expired"), { status: 410 });
        }
        throw new Error(`Unexpected request: ${path}`);
      });
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(".delete-card").trigger("click");
      await wrapper.get(".confirm-yes").trigger("click");
      await flushPromises();

      expect(wrapper.get(".controls-expired").text()).toBe(
        "Сервер перезапустился после этого ответа, поэтому его карточку отсюда уже не изменить.",
      );
      expect(wrapper.text()).not.toContain("request expired");
      expect(wrapper.get(".delete-card").element.disabled).toBe(true);
      expect(entries.value[0].controls_expired).toBe(true);
    });

    it("offers a failed entry back as a chip instead of asking for it to be retyped", async () => {
      entries.value = [
        {
          entry_id: "entry-1",
          word: "Ampel",
          lang: "de",
          language: "Deutsch",
          lookup_only: false,
          context: "Die Ampel ist rot.",
          requested_shape: "unit",
          status: "error",
          error: "analysis_failed",
        },
      ];
      accepts("entry-2");
      const wrapper = mount(AddView);
      await flushPromises();
      await wrapper.get('[data-testid="lang-de"]').trigger("click");
      await flushPromises();

      await wrapper.get(".entry-error .retry").trigger("click");
      await flushPromises();

      expect(apiRequest).toHaveBeenCalledWith("/api/words", {
        method: "POST",
        timeoutMs: 15_000,
        body: {
          word: "Ampel",
          lang: "de",
          lookup_only: false,
          context: "Die Ampel ist rot.",
          shape: "unit",
          request_id: expect.any(String),
        },
      });
    });

    it("posts a tapped chip in the language of its own text, and opens the new entry",
      async () => {
        await labelBehavior(
          EPIC.VOCABULARY_ANALYSIS,
          FEATURE.INPUT_AND_LANGUAGES,
          "Word submission",
        );
        accepts("entry-2");
        entries.value = [textEntry()];
        const wrapper = mount(AddView);
        await flushPromises();
        await wrapper.get('[data-testid="lang-de"]').trigger("click");
        await flushPromises();

        await wrapper.get(".segment-label").trigger("click");
        await flushPromises();

        expect(apiRequest).toHaveBeenCalledWith("/api/words", {
          method: "POST",
          timeoutMs: 15_000,
          body: {
            word: "steht auf",
            lang: "de",
            lookup_only: false,
            context: "Er steht jeden Morgen um sechs auf.",
            shape: "unit",
            request_id: expect.any(String),
          },
        });
        expect(entries.value.find((entry) => entry.entry_id === "entry-2").language).toBe(
          "Deutsch",
        );
        // The tapped word is what the reader wants to read, so it is what opens.
        expect(wrapper.get(".entry-title").text()).toBe("steht auf");
        expect(wrapper.get('[data-testid="chip-entry-2"]').classes()).toContain("active");
      });
  });

  describe("a word of the target language", () => {
    beforeEach(() => {
      catalog.value = DIRECTORY;
      target.value = { code: "ru", name: "Russian" };
    });

    it("says in the empty field what the selected tab takes", async () => {
      const wrapper = mount(AddView);
      await flushPromises();

      expect(wrapper.get("#word").attributes("placeholder")).toBe("Russian or English");

      await wrapper.get('[data-testid="lang-de"]').trigger("click");
      expect(wrapper.get("#word").attributes("placeholder")).toBe("Russian or German");

      locale.value = "ru";
      await flushPromises();
      expect(wrapper.get("#word").attributes("placeholder")).toBe("Русский или немецкий");
    });

    it("says the word is being translated until the reverse lookup has found it", async () => {
      accepts("entry-1", { reverse: "script" });
      const wrapper = mount(AddView);
      await flushPromises();
      await wrapper.get("#word").setValue("стол");

      await wrapper.get(".submit").trigger("click");
      await flushPromises();

      expect(posted()).toMatchObject({ word: "стол", lookup_only: false });
      expect(entries.value[0].requested_reverse).toBe("script");
      expect(wrapper.get(".working.pending").text()).toBe("Translating «стол» into English…");
      expect(wrapper.get(".entry-title").text()).toBe("стол");
    });

    it("keeps the word a lookup found when the receipt is read after it", async () => {
      accepts("entry-1", {
        reverse: "forced",
        // Nothing orders the receipt and the stream: the lookup can land first.
        before: () => {
          entries.value.unshift({
            entry_id: "entry-1",
            word: "table",
            typed_word: "стол",
            context: "The book is on the table.",
            requested_shape: "unit",
            requested_reverse: null,
            lang: "en",
            status: "pending",
          });
        },
      });
      const wrapper = mount(AddView);
      await flushPromises();
      await wrapper.get("#word").setValue("!стол");

      await wrapper.get(".submit").trigger("click");
      await flushPromises();

      expect(entries.value).toHaveLength(1);
      expect(entries.value[0]).toMatchObject({
        word: "table",
        typed_word: "стол",
        context: "The book is on the table.",
        requested_shape: "unit",
        requested_reverse: null,
      });
      expect(wrapper.get(".entry-title").text()).toBe("стол → table");
      expect(wrapper.get('[data-testid="chip-entry-1"]').text()).toBe("table");
    });

    it("sends a failed forced lookup again with both of its shortcuts", async () => {
      entries.value = [
        {
          entry_id: "entry-1",
          word: "стол",
          lang: "en",
          language: "English",
          lookup_only: true,
          requested_shape: null,
          requested_reverse: "forced",
          status: "error",
          error: "analysis_failed",
        },
      ];
      accepts("entry-2", { reverse: "forced", lookupOnly: true });
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(".entry-error .retry").trigger("click");
      await flushPromises();

      // The server handed the word back without its shortcuts, so both are put back.
      expect(posted()).toEqual({
        word: "!стол",
        lang: "en",
        lookup_only: true,
        request_id: expect.any(String),
      });
    });

    it("sends a failed entry a lookup already renamed as the word it found", async () => {
      entries.value = [
        {
          entry_id: "entry-1",
          word: "table",
          typed_word: "стол",
          lang: "en",
          language: "English",
          lookup_only: false,
          context: "The book is on the table.",
          requested_shape: "unit",
          requested_reverse: null,
          status: "error",
          error: "analysis_failed",
        },
      ];
      accepts("entry-2");
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(".entry-error .retry").trigger("click");
      await flushPromises();

      expect(posted()).toMatchObject({
        word: "table",
        shape: "unit",
        context: "The book is on the table.",
      });
    });

    it("sends a renamed entry as the word found when no event said it was renamed", async () => {
      // The stream was down for the rename, so the reconnect's snapshot brought the word
      // found and what the receipt kept is still the `!` the reader typed.
      entries.value = [
        {
          entry_id: "entry-1",
          word: "table",
          typed_word: "стол",
          lang: "en",
          language: "English",
          lookup_only: false,
          context: "The book is on the table.",
          requested_shape: null,
          requested_reverse: "forced",
          status: "error",
          error: "analysis_failed",
        },
      ];
      accepts("entry-2");
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get(".entry-error .retry").trigger("click");
      await flushPromises();

      expect(posted()).toMatchObject({ word: "table", context: "The book is on the table." });
    });

    it("asks a refused word again as a word of the target, keeping it a lookup", async () => {
      selected.value = "de";
      entries.value = [
        unit("entry-1", "город", "de", {
          card_status: "unattested",
          lookup_only: true,
          reverse_offered: true,
          text: "",
          shape: null,
        }),
      ];
      accepts("entry-2", { word: "город", reverse: "forced", lookupOnly: true });
      const wrapper = mount(AddView);
      await flushPromises();

      const offer = wrapper.get(".reverse-offer");
      expect(offer.text()).toBe("Look it up as a word in Russian");
      await offer.trigger("click");
      await flushPromises();

      expect(posted()).toEqual({
        word: "!город",
        lang: "de",
        lookup_only: true,
        request_id: expect.any(String),
      });
    });

    it("follows input typed on the wrong tab to the tab it is answered on", async () => {
      vi.stubGlobal("EventSource", FakeEventSource);
      accepts("entry-1");
      const wrapper = mount(AddView);
      await flushPromises();
      await wrapper.get("#word").setValue("Haus");
      await wrapper.get(".submit").trigger("click");
      await flushPromises();

      FakeEventSource.last.emit("moved", { entry_id: "entry-1", lang: "de", language: "Deutsch" });
      await flushPromises();

      expect(wrapper.get('[data-testid="lang-de"]').classes()).toContain("active");
      expect(wrapper.get('[data-testid="chip-entry-1"]').classes()).toContain("active");
      expect(wrapper.get(".working.pending").text()).toContain("Haus");
      expect(entries.value[0]).toMatchObject({ lang: "de", language: "Deutsch", status: "pending" });
    });

    it("follows an entry whose move is read before the reply to its own send", async () => {
      vi.stubGlobal("EventSource", FakeEventSource);
      accepts("entry-1", {
        before: () => {
          FakeEventSource.last.emit("accepted", {
            entry_id: "entry-1",
            word: "Haus",
            lang: "en",
            language: "English",
            status: "pending",
          });
          FakeEventSource.last.emit("moved", {
            entry_id: "entry-1",
            lang: "de",
            language: "Deutsch",
          });
        },
      });
      const wrapper = mount(AddView);
      await flushPromises();
      await wrapper.get("#word").setValue("Haus");
      await wrapper.get(".submit").trigger("click");
      await flushPromises();

      expect(wrapper.get('[data-testid="lang-de"]').classes()).toContain("active");
      expect(wrapper.get('[data-testid="chip-entry-1"]').classes()).toContain("active");
      expect(entries.value[0]).toMatchObject({ lang: "de", language: "Deutsch" });
    });

    it("follows such an entry from a tab that was showing a word picked earlier", async () => {
      // Until the reply is read the tab still shows the word the reader had picked, so
      // the move finds them looking at something else and only the reply can take them.
      vi.stubGlobal("EventSource", FakeEventSource);
      entries.value = [unit("entry-0", "window", "en"), unit("entry-00", "door", "en")];
      accepts("entry-1", {
        before: () => {
          FakeEventSource.last.emit("accepted", {
            entry_id: "entry-1",
            word: "Haus",
            lang: "en",
            language: "English",
            status: "pending",
          });
          FakeEventSource.last.emit("moved", {
            entry_id: "entry-1",
            lang: "de",
            language: "Deutsch",
          });
        },
      });
      const wrapper = mount(AddView);
      await flushPromises();
      await wrapper.get('[data-testid="chip-entry-00"]').trigger("click");
      await wrapper.get("#word").setValue("Haus");
      await wrapper.get(".submit").trigger("click");
      await flushPromises();

      expect(wrapper.get('[data-testid="lang-de"]').classes()).toContain("active");
      expect(wrapper.get('[data-testid="chip-entry-1"]').classes()).toContain("active");
    });

    it("leaves a reader who has moved on where they are", async () => {
      vi.stubGlobal("EventSource", FakeEventSource);
      entries.value = [unit("entry-0", "window", "en")];
      accepts("entry-1");
      const wrapper = mount(AddView);
      await flushPromises();
      await wrapper.get("#word").setValue("Haus");
      await wrapper.get(".submit").trigger("click");
      await flushPromises();
      await wrapper.get('[data-testid="chip-entry-0"]').trigger("click");

      FakeEventSource.last.emit("moved", { entry_id: "entry-1", lang: "de", language: "Deutsch" });
      await flushPromises();

      expect(wrapper.get('[data-testid="lang-en"]').classes()).toContain("active");
      expect(wrapper.get(".entry-title").text()).toBe("window");
      expect(entries.value.find((entry) => entry.entry_id === "entry-1").lang).toBe("de");
    });

    it("does not let a late receipt take a moved entry back to the tab it left", async () => {
      accepts("entry-1", {
        before: () => {
          entries.value.unshift({
            entry_id: "entry-1",
            word: "Haus",
            lang: "de",
            language: "Deutsch",
            moved: true,
            status: "pending",
          });
        },
      });
      const wrapper = mount(AddView);
      await flushPromises();
      await wrapper.get("#word").setValue("Haus");

      await wrapper.get(".submit").trigger("click");
      await flushPromises();

      expect(entries.value[0]).toMatchObject({ lang: "de", language: "Deutsch" });
    });
  });

  describe("words waiting to be sent", () => {
    const LATIN = "“English” needs the Latin script.";

    function sentWords() {
      return apiRequest.mock.calls
        .filter(([path]) => path === "/api/words")
        .map(([, init]) => init.body.word);
    }

    function wordsAnswer(answer) {
      apiRequest.mockImplementation(async (path, init) => {
        if (path === "/api/languages") return OPTIONS;
        if (path === "/api/words") return answer(init.body);
        throw new Error(`Unexpected request: ${path}`);
      });
    }

    function acceptEach(body) {
      return { entry_id: `entry-${body.word}`, word: body.word, lookup_only: false };
    }

    function mark(wrapper) {
      return wrapper.find('[data-testid="waiting-words"]');
    }

    it("names every waiting word near the input, whatever its language", async () => {
      enqueueWord({ word: "revolting", lang: "en", lookup_only: false });
      enqueueWord({ word: "ledig", lang: "de", lookup_only: false });
      const wrapper = mount(AddView);
      await flushPromises();

      expect(mark(wrapper).text()).toBe("Waiting to send: revolting, ledig");
      locale.value = "ru";
      await flushPromises();
      expect(mark(wrapper).text()).toBe("Ждут отправки: revolting, ledig");
    });

    it("keeps the mark through typing, a language switch, another screen and a reload", async () => {
      enqueueWord({ word: "revolting", lang: "en", lookup_only: false });
      let wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get("#word").setValue("something else");
      expect(mark(wrapper).text()).toContain("revolting");
      await wrapper.get('[data-testid="lang-de"]').trigger("click");
      expect(mark(wrapper).text()).toContain("revolting");

      wrapper.unmount();
      wrapper = mount(AddView);
      await flushPromises();
      expect(mark(wrapper).text()).toContain("revolting");

      wrapper.unmount();
      resetQueue();
      wrapper = mount(AddView);
      await flushPromises();
      expect(mark(wrapper).text()).toContain("revolting");
    });

    it("takes a word off the mark exactly when the server accepts it", async () => {
      enqueueWord({ word: "one", lang: "en", lookup_only: false });
      enqueueWord({ word: "two", lang: "en", lookup_only: false });
      let release;
      const first = new Promise((resolve) => (release = resolve));
      wordsAnswer((body) => {
        if (body.word === "one") return first;
        throw new ServerUnreachable("unreachable");
      });
      const wrapper = mount(AddView);
      await flushPromises();

      const flushing = flushQueue();
      await flushPromises();
      expect(sentWords()).toEqual(["one"]);
      expect(mark(wrapper).text()).toBe("Waiting to send: one, two");

      release({ entry_id: "entry-one" });
      await flushing;
      await flushPromises();

      expect(sentWords()).toEqual(["one", "two"]);
      expect(mark(wrapper).text()).toBe("Waiting to send: two");
    });

    it("drops the mark once the last waiting word is accepted", async () => {
      enqueueWord({ word: "one", lang: "en", lookup_only: false });
      wordsAnswer(acceptEach);
      const wrapper = mount(AddView);
      await flushPromises();

      await flushQueue();
      await flushPromises();

      expect(mark(wrapper).exists()).toBe(false);
    });

    it("sends the words waiting from an outage before a newly typed one", async () => {
      enqueueWord({ word: "house", lang: "en", lookup_only: false });
      wordsAnswer(acceptEach);
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get("#word").setValue("window");
      await wrapper.get(".submit").trigger("click");
      await flushPromises();

      expect(sentWords()).toEqual(["house", "window"]);
      expect(mark(wrapper).exists()).toBe(false);
      expect(wrapper.findAll(".chips .chip").map((chip) => chip.text())).toEqual([
        "window",
        "house",
      ]);
      expect(wrapper.get(".entry-title").text()).toBe("window");
    });

    it("puts a new word behind the waiting ones while the server cannot be reached", async () => {
      enqueueWord({ word: "house", lang: "en", lookup_only: false });
      wordsAnswer(() => {
        throw new ServerUnreachable("unreachable");
      });
      const wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get("#word").setValue("window");
      await wrapper.get(".submit").trigger("click");
      await flushPromises();

      expect(sentWords()).toEqual(["house"]);
      expect(mark(wrapper).text()).toBe("Waiting to send: house, window");
      expect(wrapper.get(".hint").text()).toContain(
        "The server isn't answering — the word is saved and will be sent later.",
      );
      expect(wrapper.get("#word").element.value).toBe("");
    });

    function refusals(wrapper) {
      return wrapper.findAll('[data-testid="refused-word"] .refused-text').map((line) => line.text());
    }

    function storedRefusals() {
      return JSON.parse(localStorage.getItem("echo-words-resend-refused") || "[]");
    }

    it("keeps naming a refused word through typing, a language switch, accepted words and reloads", async () => {
      const said = `The server did not accept “слово”: ${LATIN}`;
      enqueueWord({ word: "слово", lang: "en", lookup_only: false });
      wordsAnswer((body) => {
        if (body.word === "слово") throw Object.assign(new Error(LATIN), { status: 400 });
        return acceptEach(body);
      });
      let wrapper = mount(AddView);
      await flushPromises();

      await wrapper.get("#word").setValue("window");
      await wrapper.get(".submit").trigger("click");
      await flushPromises();
      expect(sentWords()).toEqual(["слово", "window"]);
      expect(mark(wrapper).exists()).toBe(false);
      expect(refusals(wrapper)).toEqual([said]);
      expect(wrapper.get(".entry-title").text()).toBe("window");

      await wrapper.get("#word").setValue("door");
      expect(refusals(wrapper)).toEqual([said]);
      await wrapper.get(".submit").trigger("click");
      await flushPromises();
      expect(wrapper.get(".entry-title").text()).toBe("door");
      expect(refusals(wrapper)).toEqual([said]);

      await wrapper.get('[data-testid="lang-de"]').trigger("click");
      expect(refusals(wrapper)).toEqual([said]);

      enqueueWord({ word: "Haus", lang: "de", lookup_only: false });
      await flushQueue();
      await flushPromises();
      expect(sentWords()).toEqual(["слово", "window", "door", "Haus"]);
      expect(mark(wrapper).exists()).toBe(false);
      expect(refusals(wrapper)).toEqual([said]);

      wrapper.unmount();
      wrapper = mount(AddView);
      await flushPromises();
      expect(refusals(wrapper)).toEqual([said]);

      wrapper.unmount();
      resetQueue();
      wrapper = mount(AddView);
      await flushPromises();
      expect(refusals(wrapper)).toEqual([said]);
    });

    it("shows a refusal the queue met while the words screen was closed", async () => {
      localStorage.setItem(
        "echo-words-resend-refused",
        JSON.stringify([{ word: "слово", reason: LATIN }]),
      );
      const wrapper = mount(AddView);
      await flushPromises();

      expect(refusals(wrapper)).toEqual([`The server did not accept “слово”: ${LATIN}`]);
    });

    it("takes away exactly the refusal dismissed, on screen and in storage", async () => {
      const met = [
        { word: "слово", reason: LATIN },
        { word: "дом", reason: LATIN },
        { word: "слово", reason: LATIN },
      ];
      localStorage.setItem("echo-words-resend-refused", JSON.stringify(met));
      let wrapper = mount(AddView);
      await flushPromises();
      const dismiss = () => wrapper.findAll('[data-testid="dismiss-refusal"]');
      expect(dismiss().map((button) => button.attributes("aria-label"))).toEqual([
        "Dismiss",
        "Dismiss",
        "Dismiss",
      ]);

      await dismiss()[1].trigger("click");

      expect(refusals(wrapper)).toEqual([
        `The server did not accept “слово”: ${LATIN}`,
        `The server did not accept “слово”: ${LATIN}`,
      ]);
      expect(storedRefusals()).toEqual([met[0], met[2]]);
      wrapper.unmount();
      resetQueue();
      wrapper = mount(AddView);
      await flushPromises();
      expect(refusals(wrapper)).toHaveLength(2);

      locale.value = "ru";
      await flushPromises();
      expect(dismiss()[0].attributes("aria-label")).toBe("Скрыть");
      await dismiss()[0].trigger("click");
      expect(refusals(wrapper)).toEqual([`Сервер не принял «слово»: ${LATIN}`]);
      expect(storedRefusals()).toEqual([met[2]]);
    });

    it("drops the hint about a saved word once the queue has sent the last one", async () => {
      enqueueWord({ word: "house", lang: "en", lookup_only: false });
      wordsAnswer(() => {
        throw new ServerUnreachable("unreachable");
      });
      const wrapper = mount(AddView);
      await flushPromises();
      await wrapper.get("#word").setValue("window");
      await wrapper.get(".submit").trigger("click");
      await flushPromises();
      expect(wrapper.get(".hint").text()).toContain("the word is saved and will be sent later");

      wordsAnswer((body) => {
        if (body.word === "house") return acceptEach(body);
        throw Object.assign(new Error("Internal Server Error"), { status: 500 });
      });
      await flushQueue();
      await flushPromises();
      expect(mark(wrapper).text()).toBe("Waiting to send: window");
      expect(wrapper.find('[data-testid="what-to-check"]').exists()).toBe(true);

      wordsAnswer(acceptEach);
      await flushQueue();
      await flushPromises();
      expect(mark(wrapper).exists()).toBe(false);
      expect(wrapper.find(".hint").exists()).toBe(false);
      expect(wrapper.find('[data-testid="what-to-check"]').exists()).toBe(false);
    });

    it("keeps a hint about the word just typed when the queue empties after it", async () => {
      enqueueWord({ word: "house", lang: "en", lookup_only: false });
      wordsAnswer((body) => {
        if (body.word === "house") {
          throw Object.assign(new Error("Internal Server Error"), { status: 500 });
        }
        throw Object.assign(new Error(LATIN), { status: 400 });
      });
      const wrapper = mount(AddView);
      await flushPromises();
      await wrapper.get("#word").setValue("слово");
      await wrapper.get(".submit").trigger("click");
      await flushPromises();
      expect(wrapper.get(".hint").text()).toBe(LATIN);

      wordsAnswer(acceptEach);
      await flushQueue();
      await flushPromises();

      expect(mark(wrapper).exists()).toBe(false);
      expect(wrapper.get(".hint").text()).toBe(LATIN);
    });

    describe("with no room left to save a word", () => {
      const EN = "The word was not sent, and this device has no room to save it. It stays in the field — send it again later.";
      const RU = "Слово не отправлено, и на устройстве нет места, чтобы его сохранить. Оно осталось в поле — отправьте его позже.";

      function fillStorage() {
        const kept = globalThis.localStorage;
        vi.stubGlobal("localStorage", {
          getItem: (key) => kept.getItem(key),
          setItem: () => {
            throw new DOMException("full", "QuotaExceededError");
          },
          clear: () => kept.clear(),
        });
      }

      function failing(error) {
        apiRequest.mockImplementation(async (path) => {
          if (path === "/api/languages") return OPTIONS;
          throw error;
        });
      }

      function outOfReachAndFull() {
        enqueueWord({ word: "house", lang: "en", lookup_only: false });
        fillStorage();
        failing(new ServerUnreachable("no-answer"));
      }

      // The next word sent stays on its way until the returned call settles it.
      function holding() {
        let settle;
        apiRequest.mockImplementation((path) =>
          path === "/api/languages"
            ? Promise.resolve(OPTIONS)
            : new Promise((resolve, reject) => (settle = { resolve, reject })),
        );
        return {
          accept: async (receipt) => {
            settle.resolve(receipt);
            await flushPromises();
          },
          fail: async () => {
            settle.reject(new ServerUnreachable("no-answer"));
            await flushPromises();
          },
        };
      }

      async function open() {
        const wrapper = mount(AddView);
        await flushPromises();
        return wrapper;
      }

      async function send(wrapper, typed) {
        await wrapper.get("#word").setValue(typed);
        await wrapper.get(".submit").trigger("click");
        await flushPromises();
      }

      const field = (wrapper) => wrapper.get("#word").element.value;
      const ELSEWHERE = "“ledig” was not sent, and this device has no room to save it.";

      function answering() {
        apiRequest.mockImplementation(async (path, init) => {
          if (path === "/api/languages") return OPTIONS;
          return { entry_id: init.body.word, word: init.body.word, lookup_only: false };
        });
      }

      const bodies = (word) =>
        apiRequest.mock.calls.flatMap(([path, init]) =>
          path === "/api/words" && init.body.word === word ? [init.body] : [],
        );

      it.each([["en", EN], ["ru", RU]])("leaves it in the field and says so (%s)", async (code, said) => {
        locale.value = code;
        outOfReachAndFull();
        const wrapper = mount(AddView);
        await flushPromises();

        await wrapper.get("#word").setValue("ledig");
        await wrapper.get(".submit").trigger("click");
        await flushPromises();

        expect(wrapper.get("#word").element.value).toBe("ledig");
        expect(wrapper.get(".hint").text()).toContain(said);
        // The word saved before is still waiting, and this one is not said to be.
        expect(wrapper.get('[data-testid="waiting-words"]').text()).toContain("house");
        expect(wrapper.get('[data-testid="waiting-words"]').text()).not.toContain("ledig");
        wrapper.unmount();
      });

      it("still has it in the field after a look at the status screen, and sends it as the same request",
        async () => {
          outOfReachAndFull();
          const left = mount(AddView);
          await flushPromises();
          await flushQueue();
          apiRequest.mockImplementation(async (path) => {
            if (path === "/api/languages") return OPTIONS;
            throw Object.assign(new Error("Internal Server Error"), { status: 500 });
          });
          await left.get("#word").setValue("ledig");
          await left.get(".submit").trigger("click");
          await flushPromises();
          left.unmount();

          const wrapper = mount(AddView);
          await flushPromises();
          expect(wrapper.get("#word").element.value).toBe("ledig");
          answering();
          await wrapper.get(".submit").trigger("click");
          await flushPromises();

          const [lost, taken] = bodies("ledig");
          expect(taken.request_id).toBe(lost.request_id);
          expect(wrapper.get("#word").element.value).toBe("");

          // A word sent once more after it was accepted is a submission of its own.
          await wrapper.get("#word").setValue("ledig");
          await wrapper.get(".submit").trigger("click");
          await flushPromises();
          expect(bodies("ledig")[2].request_id).not.toBe(taken.request_id);
          wrapper.unmount();
        });

      it("names a chip's word and leaves the field and the card as they were", async () => {
        outOfReachAndFull();
        entries.value = [textEntry()];
        selected.value = "de";
        const wrapper = mount(AddView);
        await flushPromises();

        await wrapper.get("#word").setValue("something else");
        await wrapper.get(".segment-label").trigger("click");
        await flushPromises();

        expect(wrapper.get(".hint").text()).toContain(
          "“steht auf” was not sent, and this device has no room to save it. Send it again later.",
        );
        expect(wrapper.get("#word").element.value).toBe("something else");
        expect(wrapper.get(".segment-label").element.disabled).toBe(false);
        wrapper.unmount();
      });

      it.each([
        ["accepted", () => answering()],
        ["refused", () => failing(Object.assign(new Error(LATIN), { status: 400 }))],
        ["not saved either", () => {}],
      ])("still holds the typed word after a tapped chip is %s", async (_, answer) => {
        outOfReachAndFull();
        await flushQueue();
        entries.value = [textEntry()];
        selected.value = "de";
        const left = await open();
        await send(left, "ledig");
        answer();
        await left.get(".segment-label").trigger("click");
        await flushPromises();
        expect(field(left)).toBe("ledig");
        left.unmount();

        const wrapper = await open();
        expect(field(wrapper)).toBe("ledig");
        expect(wrapper.get(".hint").text()).toContain(EN);
        wrapper.unmount();
      });

      it("sends a retried card as a request of its own, and leaves the field alone", async () => {
        outOfReachAndFull();
        await flushQueue();
        failing(Object.assign(new Error("Internal Server Error"), { status: 500 }));
        selected.value = "de";
        const wrapper = await open();
        await send(wrapper, "ledig");
        entries.value = [
          { entry_id: "failed", word: "ledig", lang: "de", status: "error", error: "analysis_failed" },
        ];
        await flushPromises();
        answering();
        await wrapper.get(".retry").trigger("click");
        await flushPromises();

        const [typed, retried] = bodies("ledig");
        expect(retried).toEqual({ ...typed, request_id: expect.any(String) });
        expect(retried.request_id).not.toBe(typed.request_id);
        expect(field(wrapper)).toBe("ledig");
        wrapper.unmount();
      });

      it("is back in the field when its send failed with the words screen closed", async () => {
        fillStorage();
        const sending = holding();
        const left = await open();
        await send(left, "ledig");
        left.unmount();
        await sending.fail();

        const wrapper = await open();
        expect(field(wrapper)).toBe("ledig");
        expect(wrapper.get(".hint").text()).toContain(EN);
        expect(wrapper.find('[data-testid="what-to-check"]').exists()).toBe(true);
        wrapper.unmount();
      });

      it("comes back to the field of a words screen opened again before its send failed", async () => {
        fillStorage();
        const sending = holding();
        const left = await open();
        await send(left, "ledig");
        left.unmount();
        const wrapper = await open();
        expect(field(wrapper)).toBe("");
        await sending.fail();

        expect(field(wrapper)).toBe("ledig");
        expect(wrapper.get(".hint").text()).toContain(EN);
        wrapper.unmount();
      });

      it("is named in full over what was typed since, and both outlive another screen", async () => {
        fillStorage();
        const sending = holding();
        const left = await open();
        await send(left, "ledig");
        left.unmount();
        let wrapper = await open();
        await wrapper.get("#word").setValue("Haus");
        await sending.fail();
        expect(field(wrapper)).toBe("Haus");
        expect(wrapper.get(".hint").text()).toContain(ELSEWHERE);

        wrapper.unmount();
        wrapper = await open();
        expect(field(wrapper)).toBe("Haus");
        expect(wrapper.get(".hint").text()).toContain(ELSEWHERE);
        wrapper.unmount();
      });

      it("comes back to a field emptied while it was on its way", async () => {
        fillStorage();
        const sending = holding();
        const wrapper = await open();
        await send(wrapper, "ledig");
        await wrapper.get("#word").setValue("");
        await sending.fail();

        expect(field(wrapper)).toBe("ledig");
        expect(wrapper.get(".hint").text()).toContain(EN);
        wrapper.unmount();
      });

      it("is given up once the reader empties the field", async () => {
        outOfReachAndFull();
        const left = await open();
        await send(left, "ledig");
        await left.get("#word").setValue("");
        left.unmount();

        const wrapper = await open();
        expect(field(wrapper)).toBe("");
        expect(wrapper.find(".hint").exists()).toBe(false);
        wrapper.unmount();
      });

      it("keeps its message when the queue empties, even in place of one about a saved word", async () => {
        entries.value = [textEntry()];
        selected.value = "de";
        const sending = holding();
        const left = await open();
        await send(left, "ledig");
        left.unmount();
        failing(new ServerUnreachable("no-answer"));
        const wrapper = await open();
        await wrapper.get("#word").setValue("Haus");
        await wrapper.get(".segment-label").trigger("click");
        await flushPromises();
        expect(wrapper.get(".hint").text()).toContain("the word is saved and will be sent later");
        fillStorage();
        await sending.fail();
        expect(wrapper.get(".hint").text()).toContain(ELSEWHERE);

        answering();
        await flushQueue();
        await flushPromises();
        expect(mark(wrapper).exists()).toBe(false);
        expect(wrapper.get(".hint").text()).toContain(ELSEWHERE);
        wrapper.unmount();
      });

      it("does not take away what is typed while a word is on its way to being accepted", async () => {
        const sending = holding();
        const wrapper = await open();
        await send(wrapper, "ledig");
        await wrapper.get("#word").setValue("Haus");
        await sending.accept({ entry_id: "one", word: "ledig", lookup_only: false });

        expect(field(wrapper)).toBe("Haus");
        wrapper.unmount();
      });

      it("does not bring back an ordinary draft", async () => {
        const left = await open();
        await left.get("#word").setValue("ledig");
        left.unmount();

        const wrapper = await open();
        expect(field(wrapper)).toBe("");
        wrapper.unmount();
      });
    });

    it("names each waiting word by a short preview, and the whole of each in the title", async () => {
      const passage = "Er steht jeden Morgen um sechs auf und geht vor der Arbeit spazieren.";
      const another = "Wir gehen heute nach Hause.";
      enqueueWord({ word: passage, lang: "de", lookup_only: false });
      enqueueWord({ word: another, lang: "de", lookup_only: false });
      enqueueWord({ word: "ledig", lang: "de", lookup_only: false });
      const wrapper = mount(AddView);
      await flushPromises();

      expect(mark(wrapper).text()).toBe(
        "Waiting to send: Er steht jeden M…, Wir gehen heute…, ledig",
      );
      expect(mark(wrapper).attributes("title")).toBe(
        `Waiting to send: ${passage}, ${another}, ledig`,
      );
    });

    it("names a refused passage by a short preview, and the whole of it and why in the title", async () => {
      const passage = "Er steht jeden Morgen um sechs auf. ".repeat(15).trim();
      const tooLong = "This text is too long: no more than 500 characters.";
      localStorage.setItem(
        "echo-words-resend-refused",
        JSON.stringify([{ word: passage, reason: tooLong }]),
      );
      const wrapper = mount(AddView);
      await flushPromises();

      expect(refusals(wrapper)).toEqual([
        `The server did not accept “Er steht jeden M…”: ${tooLong}`,
      ]);
      expect(wrapper.get('[data-testid="refused-word"] .refused-text').attributes("title")).toBe(
        `The server did not accept “${passage}”: ${tooLong}`,
      );
    });
  });

  it("has no help panel under the rail", async () => {
    const wrapper = mount(AddView);
    await flushPromises();

    expect(wrapper.find(".about").exists()).toBe(false);
  });
});

it("reopens its own pending choice and leaves another pending submission alone", async () => {
  accepts("selected");
  entries.value = [
    unit("original", "recieve", "en", {
      card_status: "unattested",
      word_choices: ["receive"],
      shape: null,
      text: "",
    }),
    unit("another", "receive", "en", { status: "pending", requested_shape: "unit" }),
  ];
  const wrapper = mount(AddView);
  await flushPromises();
  await wrapper.get(".choice").trigger("click");
  await flushPromises();
  expect(posted()).toEqual({
    word: "receive",
    lang: "en",
    lookup_only: false,
    shape: "unit",
    request_id: expect.any(String),
  });
  await wrapper.get('[data-testid="chip-original"]').trigger("click");
  await wrapper.get(".choice").trigger("click");
  await flushPromises();
  expect(wrapper.get('[data-testid="chip-selected"]').classes()).toContain("active");
  expect(apiRequest.mock.calls.filter(([path]) => path === "/api/words")).toHaveLength(1);
});

it("keeps one request before either acknowledgement, even across leaving and reloading", async () => {
  entries.value = [
    unit("original", "recieve", "en", {
      card_status: "unattested",
      word_choices: ["receive"],
      shape: null,
      text: "",
    }),
  ];
  const sent = [];
  let release;
  const first = new Promise((resolve) => (release = resolve));
  const receipt = { entry_id: "taken", word: "receive", lookup_only: false };
  apiRequest.mockImplementation(async (path, init) => {
    if (path === "/api/languages") return OPTIONS;
    if (path === "/api/words/taken") return unit("taken", "receive");
    if (path !== "/api/words") throw new Error(path);
    sent.push(init.body);
    return sent.length === 1 ? first : receipt;
  });
  const initial = mount(AddView);
  await flushPromises();
  await initial.get(".choice").trigger("click");
  await flushPromises();
  initial.unmount();
  const returned = mount(AddView);
  await flushPromises();
  await returned.get(".choice").trigger("click");
  await flushPromises();
  expect(sent).toHaveLength(1);
  returned.unmount();

  resetQueue();
  restoreEntries();
  const reloaded = mount(AddView);
  await flushPromises();
  await reloaded.get(".choice").trigger("click");
  await flushPromises();
  expect(sent).toEqual([sent[0], sent[0]]);
  release(receipt);
  await flushPromises();
  expect(reloaded.get('[data-testid="chip-taken"]').classes()).toContain("active");
  expect(reloaded.get(".entry-text").text()).toBe("receive — meaning");
  await reloaded.get('[data-testid="chip-original"]').trigger("click");
  await reloaded.get(".choice").trigger("click");
  await flushPromises();
  expect(sent).toHaveLength(3);
  expect(sent[2].request_id).not.toBe(sent[0].request_id);
  reloaded.unmount();
});
