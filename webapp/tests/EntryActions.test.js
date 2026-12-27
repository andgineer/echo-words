import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { locale } from "../src/i18n/index.js";
import { EPIC, FEATURE, labelBehavior } from "./allure-taxonomy.js";
import { card, senseEntry, textEntry } from "./entryCards.js";

beforeEach(async () => {
  await labelBehavior(EPIC.VOCABULARY_ANALYSIS, FEATURE.ANSWER_DELIVERY, "The entry card");
  locale.value = "en";
});

afterEach(() => {
  locale.value = "en";
  vi.restoreAllMocks();
});

describe("the row of controls", () => {
  it("shows the Anki result attached to a completed answer", async () => {
    await labelBehavior(EPIC.ANKI_CARDS, FEATURE.COLLECTION, "Card delivery status");
    const wrapper = card({
      entry_id: "entry-1",
      word: "Word",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "<b>Word</b> — meaning",
      card_status: "added",
    });

    expect(wrapper.get(".delete-card").text()).toBe("Anki");
    expect(wrapper.get(".delete-card").attributes("title")).toBe("Delete from Anki");
  });

  it("says a card exists by the control that removes it, not by a count of cards", async () => {
    await labelBehavior(EPIC.ANKI_CARDS, FEATURE.COLLECTION, "Card delivery status");
    const wrapper = card(senseEntry());

    // The count and the four card kinds were noise under the chips: whether there is a
    // card at all is the only question, and the control at the top answers it.
    expect(wrapper.find(".entry-card-status").exists()).toBe(false);
    expect(wrapper.text()).not.toContain("4 cards");
    expect(wrapper.find(".delete-card").exists()).toBe(true);

    locale.value = "ru";
    await wrapper.vm.$nextTick();

    expect(wrapper.get(".delete-card").attributes("title")).toBe("Удалить из Anki");
  });

  it("reports missing card audio separately from submitted-text audio", () => {
    const withNoAudio = card({ ...senseEntry(), card_kinds: [], no_audio: true });
    expect(withNoAudio.get(".delete-card").attributes("title")).toBe(
      "Delete from Anki · 🔇 submitted text has no audio",
    );

    const withNoCardAudio = card({ ...senseEntry(), card_kinds: [], no_card_audio: true });
    expect(withNoCardAudio.get(".delete-card").attributes("title")).toBe(
      "Delete from Anki · 🔇 Anki card has no audio",
    );
  });

  it("offers the full entry and the deletion on a carded word", async () => {
    await labelBehavior(EPIC.ANKI_CARDS, FEATURE.CORRECTION_AND_DETAIL, "Detail control");
    const wrapper = card(senseEntry());

    expect(wrapper.get(".detail").text()).toBe("In depth");
    expect(wrapper.get(".detail").element.disabled).toBe(false);
    // An arrow down onto a line: the article is not here yet and pressing fetches it.
    expect(wrapper.find(".detail .glyph-fetch").exists()).toBe(true);
    // The word says which of the two removals this is; the crossed bin alone read as
    // the same thing as the cross beside it.
    expect(wrapper.get(".delete-card").text()).toBe("Anki");
    expect(wrapper.get(".delete-card").attributes("title")).toBe("Delete from Anki");
    // The rebuild control is gone; nothing in the interface rewrites a note.
    expect(wrapper.find(".rebuild").exists()).toBe(false);
  });

  it("keeps the button once the entry has landed, as the way down to it", () => {
    const wrapper = card({
      ...senseEntry(),
      detail_html: "<p>the long article</p>",
    });

    const button = wrapper.get(".detail");
    expect(button.text()).toBe("In depth");
    // Still pressable, and it buys nothing: the article it would have paid for is
    // already on the card, far below the row that offers it.
    expect(button.element.disabled).toBe(false);
    expect(button.attributes("title")).toBe("Go to the full entry");
    // The arrow would now read as a second download; the page it goes to is a page.
    expect(button.find(".glyph-fetch").exists()).toBe(false);
    expect(button.find(".glyph-goto").exists()).toBe(true);
    expect(wrapper.get(".entry-detail").html()).toContain("the long article");
  });

  it("stops offering what would change the card once the server has forgotten it", () => {
    locale.value = "ru";
    const wrapper = card({
      ...senseEntry(),
      suggestion: "banks",
      paid_answer_available: true,
      controls_expired: true,
    });

    expect(wrapper.get(".controls-expired").text()).toBe(
      "Сервер перезапустился после этого ответа, поэтому его карточку отсюда уже не изменить.",
    );
    expect(wrapper.get(".delete-card").element.disabled).toBe(true);
    expect(wrapper.find(".correction").exists()).toBe(false);
    expect(wrapper.find(".paid-answer").exists()).toBe(false);
    // The deeper article needs nothing the server forgot, so it is still offered.
    expect(wrapper.get(".detail").element.disabled).toBe(false);
  });

  // Every finished word answer can be gone deeper on; only a card can be deleted.
  it("keeps the full entry on a lookup that carded nothing, and offers no deletion", () => {
    const wrapper = card({
      ...senseEntry(),
      lookup_only: true,
      card_status: "lookup_only",
      card_kinds: [],
    });

    expect(wrapper.find(".detail").exists()).toBe(true);
    expect(wrapper.find(".delete-card").exists()).toBe(false);
  });

  it("offers the full entry on every answer read as a word, whatever was refused before", () => {
    // An older version saved with the entry that the cap was spent when it was answered.
    const wrapper = card({
      ...senseEntry(),
      detail_available: false,
      detail_error: "the daily paid-call cap (1) is spent",
    });

    expect(wrapper.get(".detail").element.disabled).toBe(false);
    expect(wrapper.get(".entry-error").text()).toBe("the daily paid-call cap (1) is spent");
  });

  it("offers nothing deeper on an answer that was withheld, failed or in a foreign language", () => {
    const nothing = { ...senseEntry(), shape: null, segments: [], detail_word: null };
    for (const entry of [
      { ...nothing, card_status: "unattested" },
      { ...nothing, card_status: "foreign", foreign_language: "fr" },
      { ...nothing, card_status: "failed" },
      { ...nothing, status: "error", error: "analysis_failed" },
    ]) {
      expect(card(entry).find(".detail").exists()).toBe(false);
    }
  });

  it("offers deep translation on running text", () => {
    const entry = textEntry();
    const wrapper = card({ ...entry, detail_word: entry.word });

    expect(wrapper.get(".detail").text()).toBe("Deep translation");
    expect(wrapper.get(".detail").element.disabled).toBe(false);
    expect(wrapper.find(".delete-card").exists()).toBe(false);
  });

  it("offers the deletion over a note the last answer left standing", () => {
    const wrapper = card({
      ...senseEntry(),
      card_status: "failed",
      card_kept: true,
      card_kinds: [],
    });

    expect(wrapper.find(".delete-card").exists()).toBe(true);
  });

  it("stops offering the deletion once the cards are gone", () => {
    const wrapper = card({ ...senseEntry(), card_status: "deleted", card_kinds: [] });

    expect(wrapper.get(".act-anki-none").attributes("title")).toBe("No card in Anki");
    expect(wrapper.find(".delete-card").exists()).toBe(false);
    expect(wrapper.find(".detail").exists()).toBe(true);
  });

  // Never a modal and never a confirm(): the question replaces the row it came from.
  it("asks inside the card before deleting, and deletes nothing until confirmed", async () => {
    const wrapper = card(senseEntry());

    await wrapper.get(".delete-card").trigger("click");

    expect(wrapper.get(".confirm-text").text()).toBe(
      "Delete the cards for “bank” from Anki? The analysis stays on the screen.",
    );
    // The question opens under the button that raised it; the row it belongs to does
    // not vanish from under the reader's finger.
    expect(wrapper.find(".entry-actions").exists()).toBe(true);
    expect(wrapper.emitted("delete-card")).toBeUndefined();

    await wrapper.get(".confirm-yes").trigger("click");

    expect(wrapper.emitted("delete-card")).toHaveLength(1);
    expect(wrapper.find(".confirm").exists()).toBe(false);
    expect(wrapper.find(".entry-actions").exists()).toBe(true);
  });

  it("closes the question when it is declined", async () => {
    const wrapper = card(senseEntry());

    await wrapper.get(".delete-card").trigger("click");
    await wrapper.get(".confirm-no").trigger("click");

    expect(wrapper.emitted("delete-card")).toBeUndefined();
    expect(wrapper.find(".confirm").exists()).toBe(false);
    expect(wrapper.find(".entry-actions").exists()).toBe(true);
  });

  // Taking the analysis off the screen costs nothing in Anki, so it is offered on
  // every card and asks nothing before it acts.
  it("offers the removal from the list on every card, with no question", async () => {
    const wrapper = card(textEntry());

    expect(wrapper.get(".remove-entry").attributes("title")).toBe("Remove from the list");

    await wrapper.get(".remove-entry").trigger("click");

    expect(wrapper.emitted("remove-entry")).toHaveLength(1);
    expect(wrapper.find(".confirm").exists()).toBe(false);
  });

  it("offers nothing at all while the first answer is still coming", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "Wort",
      lang: "de",
      status: "pending",
    });

    expect(wrapper.find(".entry-actions").exists()).toBe(false);
  });

  it("asks for the full entry when it is pressed", async () => {
    const wrapper = card(senseEntry());

    await wrapper.get(".detail").trigger("click");

    expect(wrapper.emitted("detail")).toHaveLength(1);
  });
});
