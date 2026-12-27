import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";

import { catalog, target } from "../src/composables/useTarget.js";
import { locale } from "../src/i18n/index.js";
import { EPIC, FEATURE, labelBehavior } from "./allure-taxonomy.js";
import { card, senseEntry, textEntry } from "./entryCards.js";

beforeEach(async () => {
  await labelBehavior(EPIC.VOCABULARY_ANALYSIS, FEATURE.ANSWER_DELIVERY, "The entry card");
  locale.value = "en";
});

afterEach(() => {
  locale.value = "en";
  catalog.value = [];
  target.value = null;
  vi.restoreAllMocks();
});

function reversedEntry(extra = {}) {
  return {
    entry_id: "entry-1",
    word: "table",
    typed_word: "стол",
    read_as: null,
    lang: "en",
    language: "English",
    lookup_only: false,
    shape: "unit",
    status: "done",
    text: "стол",
    card_status: "added",
    context: "The book is on the table.",
    segment_kind: "equivalents",
    segments: [{ label: "desk", reason: "", context: "She works at her desk." }],
    ...extra,
  };
}

describe("an entry for a word typed in the target language", () => {
  beforeEach(() => {
    catalog.value = [
      { code: "en", english: "English", russian: "английский", script: "latin" },
      { code: "ru", english: "Russian", russian: "русский", script: "cyrillic" },
      { code: "fr", english: "French", russian: "французский", script: "latin" },
    ];
    target.value = { code: "ru", name: "Russian" };
  });

  it("is headed by what was typed and the word found for it", () => {
    expect(card(reversedEntry()).get(".entry-title").text()).toBe("стол → table");
  });

  it("also names the word a slip or a form was read as", () => {
    const wrapper = card(reversedEntry({ typed_word: "сотл", read_as: "стол" }));

    expect(wrapper.get(".entry-title").text()).toBe("сотл → стол → table");
  });

  it("offers the other equivalents as chips that carry their own sentence", async () => {
    const wrapper = card(reversedEntry());

    expect(wrapper.findAll(".segment-label").map((chip) => chip.text())).toEqual(["desk"]);
    await wrapper.get(".segment-label").trigger("click");

    expect(wrapper.emitted("segment")[0][0]).toMatchObject({
      label: "desk",
      context: "She works at her desk.",
    });
  });

  it("heads a translated sentence with what was typed and its translation", () => {
    const wrapper = card(
      reversedEntry({
        word: "I am going home.",
        typed_word: "я иду домой",
        shape: "text",
        card_status: "text",
        segment_kind: "text",
        segments: [],
      }),
    );

    expect(wrapper.get(".entry-title").text()).toBe("Sentence");
    expect(wrapper.get(".entry-source").text()).toBe("я иду домой → I am going home.");
  });

  it("says the word is being translated only until the lookup has found it", async () => {
    const waiting = {
      entry_id: "entry-1",
      word: "стол",
      lang: "en",
      language: "English",
      status: "pending",
      requested_reverse: "script",
    };
    const wrapper = card(waiting);
    expect(wrapper.get(".working.pending").text()).toBe("Translating «стол» into English…");

    locale.value = "ru";
    await nextTick();
    expect(wrapper.get(".working.pending").text()).toBe("Перевожу «стол» на английский…");

    await wrapper.setProps({
      entry: { ...waiting, word: "table", typed_word: "стол", requested_reverse: null },
    });
    expect(wrapper.get(".working.pending").text()).toContain("Разбираю «table»");
  });
});

describe("EntryCard", () => {
  it("heads a word entry with the word and the model that answered", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "прозор",
      lang: "sr",
      status: "done",
      shape: "unit",
      text: "окно",
      model: "gemini-2.5-flash",
      card_status: "added",
    });

    expect(wrapper.get(".entry-title").text()).toBe("прозор");
    expect(wrapper.get(".entry-title").classes()).toContain("word");
    expect(wrapper.get(".entry-model").text()).toBe("gemini-2.5-flash");
    // The language is named by the button row above the screen, and the card status
    // says what became of the card: the old meta line repeated both.
    expect(wrapper.find(".entry-meta").exists()).toBe(false);
    expect(wrapper.text()).not.toContain("Serbian");
  });

  it("heads a running-text entry with its kind instead of the whole sentence", () => {
    const wrapper = card(textEntry());

    expect(wrapper.get(".entry-title").text()).toBe("Sentence");
    expect(wrapper.get(".entry-title").classes()).toContain("kind");
    expect(wrapper.get(".entry-source").text()).toBe("Er steht jeden Morgen um sechs auf.");
    const html = wrapper.html();
    expect(html.indexOf("entry-source")).toBeLessThan(html.indexOf("entry-text"));
  });

  it("says no model while the answer is still coming", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "Word",
      lang: "en",
      status: "pending",
      text: "<b>Word</b> — meaning",
    });

    expect(wrapper.find(".entry-model").exists()).toBe(false);
    expect(wrapper.get(".entry-text").html()).toContain("<b>Word</b> — meaning");
  });

  // Decision 4: the tap has to be answered before the network is.
  it("shows the progress strip and how long it takes while an entry is pending", () => {
    const wrapper = card({ entry_id: "entry-1", word: "прозор", lang: "sr", status: "pending" });

    expect(wrapper.find(".progress").exists()).toBe(true);
    expect(wrapper.get(".working").text()).toBe("Analysing “прозор” — usually a couple of seconds");
  });

  it("says the paid call is running from the moment it is asked for", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "прозор",
      lang: "sr",
      status: "done",
      shape: "unit",
      text: "окно",
      card_status: "added",
      detail_pending: true,
    });

    expect(wrapper.find(".progress").exists()).toBe(true);
    expect(wrapper.get(".working").text()).toBe(
      "Building the full entry — usually about 10 seconds",
    );
    // The recording and the deletion have nothing to do with the paid call, so the
    // row stays; only the button that started it is occupied.
    expect(wrapper.find(".entry-actions").exists()).toBe(true);
    expect(wrapper.get(".detail").element.disabled).toBe(true);
    expect(wrapper.find(".detail .spinner").exists()).toBe(true);
  });

  it("shows an Anki failure reason verbatim, and a failed analysis in the interface language",
    async () => {
      await labelBehavior(EPIC.ANKI_CARDS, FEATURE.COLLECTION, "Card delivery status");
      locale.value = "ru";
      const failedCard = card({
        entry_id: "entry-1",
        word: "Word",
        lang: "en",
        status: "done",
        shape: "unit",
        text: "meaning",
        card_status: "failed",
        card_error: "note type EchoWords is misconfigured",
      });
      expect(failedCard.get(".card-error").text()).toBe(
        "note type EchoWords is misconfigured",
      );
      // Amber and crossed rather than muted and crossed: the card was meant to exist.
      expect(failedCard.get(".act-anki-none").classes()).toContain("failed");
      expect(failedCard.get(".act-anki-none").attributes("title")).toBe(
        "Карточку не удалось создать",
      );

      const failedAnalysis = card({
        entry_id: "entry-2",
        word: "Other",
        lang: "en",
        status: "error",
        error: "analysis_failed",
      });
      expect(failedAnalysis.get(".entry-error .error-text").text()).toBe(
        "Не удалось получить разбор.",
      );
    });

  it("offers the paid model to a card that failed, and to nothing else", async () => {
    await labelBehavior(EPIC.ANKI_CARDS, FEATURE.COLLECTION, "Card delivery status");
    // The analysis is on the page and readable; only the card behind it failed, so
    // buying a paid answer over it is the reader's own decision to make.
    const failed = card({
      entry_id: "entry-1",
      word: "Word",
      lang: "en",
      status: "done",
      text: "meaning",
      card_status: "failed",
      paid_answer_available: true,
    });
    expect(failed.get(".paid-answer").text()).toBe("Ask the paid model for a card");

    await failed.get(".paid-answer").trigger("click");
    expect(failed.emitted("paid-answer")).toHaveLength(1);

    const added = card({
      entry_id: "entry-2",
      word: "Word",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "meaning",
      card_status: "added",
    });
    expect(added.find(".paid-answer").exists()).toBe(false);
  });

  // A failed entry is an entry like any other, and one card is all there is to show it in.
  it("keeps a failed entry's retry, and the two control errors, inside the card", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "Ampel",
      lang: "de",
      status: "error",
      error: "analysis_failed",
      detail_error: "the paid model refused",
      control_error: "Anki is not reachable",
    });

    expect(wrapper.get(".entry-error .retry").text()).toBe("Send “Ampel” again");
    expect(wrapper.text()).toContain("the paid model refused");
    expect(wrapper.text()).toContain("Anki is not reachable");
  });

  it("words an article that failed on its own, from the code the backend sent", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "Ampel",
      lang: "de",
      detail_error: "detail_failed",
    });

    expect(wrapper.text()).toContain("Could not finish the full entry.");
  });

  it.each(["detail_error", "control_error"])(
    "words a refused paid call from its code, in the language picked since (%s)",
    async (where) => {
      const wrapper = card({ ...senseEntry(), [where]: "cap" });
      const said = () => wrapper.get(".entry-error").text();

      expect(said()).toBe("The daily paid-call limit is spent. Retry after midnight UTC.");
      locale.value = "ru";
      await nextTick();
      expect(said()).toBe("Суточный лимит платных запросов исчерпан. Повторите после 00:00 UTC.");

      await wrapper.setProps({ entry: { ...senseEntry(), [where]: "unavailable" } });
      expect(said()).toBe("Платная модель не настроена, или для неё нет API-ключа.");
      locale.value = "en";
      await nextTick();
      expect(said()).toBe("The paid model is not configured, or its API key is missing.");
    },
  );

  it("says nothing about a running text's card, because it never had one", () => {
    const wrapper = card({ ...textEntry(), card_status: "text" });

    expect(wrapper.find(".entry-card-status").exists()).toBe(false);
    // Not even a crossed-out marker: a sentence never had a card to be missing.
    expect(wrapper.find(".act-anki").exists()).toBe(false);
  });

  // Filled pills that look pressable say what a caption read once in a lifetime said.
  it("offers the suggested units as chips with no caption over them", () => {
    const wrapper = card(textEntry());

    expect(wrapper.findAll(".segment-label").map((button) => button.text())).toEqual([
      "steht auf",
      "fällt aus",
    ]);
    expect(wrapper.find(".segments-title").exists()).toBe(false);
    expect(wrapper.text()).not.toContain("tap one to analyse");
  });

  // Every sense of one word carries that same word, so a row of them reads as one
  // button repeated, and what tells them apart sits in the caption underneath.
  it("names a sense chip by its meaning rather than repeating the word", () => {
    const wrapper = card(senseEntry());

    expect(wrapper.findAll(".segment-label").map((button) => button.text())).toEqual([
      "банк",
      "склон",
    ]);
    expect(wrapper.findAll(".segment-reason")).toHaveLength(0);
  });

  it("keeps a phrase's own parts on its chips, where the wording already differs", () => {
    const wrapper = card(textEntry());

    expect(wrapper.findAll(".segment-label").map((button) => button.text())).toEqual([
      "steht auf",
      "fällt aus",
    ]);
  });

  it("hides the carded sense by index even when both captions match", async () => {
    const entry = senseEntry();
    entry.carded_sense = 1;
    entry.segments[1].reason = entry.segments[0].reason;
    const wrapper = card(entry);

    expect(wrapper.findAll(".segment-label")).toHaveLength(1);
    await wrapper.get(".segment-label").trigger("click");
    expect(wrapper.emitted("segment")[0][0]).toEqual(entry.segments[0]);
  });

  it("leaves no chip row for the only sense after it is carded", () => {
    const entry = senseEntry();
    entry.segments = entry.segments.slice(0, 1);
    entry.carded_sense = 0;

    expect(card(entry).find(".segments").exists()).toBe(false);
  });

  it.each(["failed", "lookup_only", "deleted"])(
    "keeps the selected sense available when the card status is %s",
    (status) => {
      const entry = { ...senseEntry(), carded_sense: 1, card_status: status };
      expect(card(entry).findAll(".segment-label")).toHaveLength(2);
    },
  );

  it("replaces the hidden sense with the answer and keeps all chips on a failed replacement", async () => {
    const entry = { ...senseEntry(), carded_sense: 0 };
    const wrapper = card(entry);
    expect(wrapper.get(".segment-label").text()).toBe("склон");

    await wrapper.setProps({ entry: { ...entry, carded_sense: 1 } });
    expect(wrapper.get(".segment-label").text()).toBe("банк");

    await wrapper.setProps({
      entry: { ...entry, carded_sense: null, card_status: "failed", card_kept: true },
    });
    expect(wrapper.findAll(".segment-label")).toHaveLength(2);
  });

  it("emits the chip that was tapped, with its own stored context", async () => {
    const wrapper = card(senseEntry());

    await wrapper.get(".segment-label").trigger("click");

    expect(wrapper.emitted("segment")[0][0]).toEqual({
      label: "bank",
      reason: "банк",
      context: "The bank opens at nine.",
    });
  });

  it("renders a suggested unit as text, so model markup can never become markup", () => {
    const wrapper = card(
      textEntry([
        {
          label: "<img src=x onerror=alert(1)>",
          reason: "<script>alert(2)</script><b>steht</b>",
        },
      ]),
    );

    const segment = wrapper.get(".segment");
    expect(segment.get(".segment-label").text()).toBe("<img src=x onerror=alert(1)>");
    expect(segment.html()).toContain("&lt;img src=x onerror=alert(1)&gt;");
    expect(segment.find("img").exists()).toBe(false);
    expect(segment.find("b").exists()).toBe(false);
    expect(segment.find("script").exists()).toBe(false);
  });

  describe("the deeper article", () => {
    it("goes to the article it already has instead of buying a second one", async () => {
      const wrapper = card({
        ...senseEntry(),
        detail_html: "<p>the long article</p>",
      });
      const scrolled = vi.fn();
      wrapper.get(".entry-detail-block").element.scrollIntoView = scrolled;

      await wrapper.get(".detail").trigger("click");

      expect(wrapper.emitted("detail")).toBeUndefined();
      expect(scrolled).toHaveBeenCalledTimes(1);
    });

    it("opens the article's place at once and brings it into view to stream into", async () => {
      await labelBehavior(EPIC.ANKI_CARDS, FEATURE.CORRECTION_AND_DETAIL, "Detail control");
      const scrolled = vi.spyOn(Element.prototype, "scrollIntoView").mockImplementation(() => {});
      const entry = senseEntry();
      const wrapper = card(entry);

      await wrapper.get(".detail").trigger("click");
      expect(wrapper.emitted("detail")).toHaveLength(1);
      await wrapper.setProps({ entry: { ...entry, detail_pending: true } });
      await nextTick();

      // The article lands below a card often longer than the screen; without the
      // scroll the reader watches a spinner at the top and misses it arriving.
      const block = wrapper.get(".entry-detail-block");
      expect(block.get(".working").text()).toBe(
        "Building the full entry — usually about 10 seconds",
      );
      expect(scrolled).toHaveBeenCalledTimes(1);
      expect(scrolled.mock.instances[0]).toBe(block.element);

      await wrapper.setProps({ entry: { ...entry, detail_html: "<p>half an art", detail_pending: true } });
      expect(block.get(".entry-detail").html()).toContain("half an art");
      expect(scrolled).toHaveBeenCalledTimes(1);
    });

    it("does not pull the page down to an article another device asked for", async () => {
      const scrolled = vi.spyOn(Element.prototype, "scrollIntoView").mockImplementation(() => {});
      const entry = senseEntry();
      const wrapper = card(entry);

      await wrapper.setProps({ entry: { ...entry, detail_pending: true } });
      await nextTick();

      expect(wrapper.find(".entry-detail-block").exists()).toBe(true);
      expect(scrolled).not.toHaveBeenCalled();
    });

    it("titles the deeper article as a section of its own, signed by its own model", () => {
      const wrapper = card({
        ...senseEntry(),
        detail_html: "<p>the long article</p>",
        detail_model: "openai-gpt-5.6-luna",
      });

      // Without a heading of its own the model name read as a stray line trailing the
      // short analysis, and the rule under it belonged to nothing.
      const head = wrapper.get(".entry-detail-block .detail-head");
      expect(head.get(".detail-title").text()).toBe("The full entry");
      expect(head.get(".entry-model").text()).toBe("openai-gpt-5.6-luna");
    });
  });
});
