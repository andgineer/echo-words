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

describe("swiping", () => {
  function swipe(wrapper, distance) {
    const deck = wrapper.get(".deck");
    return deck
      .trigger("pointerdown", { clientX: 200 })
      .then(() => deck.trigger("pointermove", { clientX: 200 + distance }))
      .then(() => deck.trigger("pointerup"));
  }

  it("moves to the next entry when the card is dragged far enough to the left", async () => {
    const wrapper = card(senseEntry());

    await swipe(wrapper, -80);

    expect(wrapper.emitted("swipe")).toEqual([[1]]);
  });

  it("moves back when it is dragged the other way", async () => {
    const wrapper = card(senseEntry());

    await swipe(wrapper, 80);

    expect(wrapper.emitted("swipe")).toEqual([[-1]]);
  });

  it("springs back on a short drag instead of switching", async () => {
    const wrapper = card(senseEntry());

    await swipe(wrapper, -30);

    expect(wrapper.emitted("swipe")).toBeUndefined();
    expect(wrapper.get(".deck").attributes("style")).toContain("translateX(0px)");
  });

  // `touch-action: pan-y` hands a mostly-vertical drag to the page, and the browser
  // says so by cancelling the gesture: committing it would switch the card under a
  // reader who was only scrolling.
  it("switches nothing when the browser cancels the gesture", async () => {
    const wrapper = card(senseEntry());
    const deck = wrapper.get(".deck");

    await deck.trigger("pointerdown", { clientX: 200 });
    await deck.trigger("pointermove", { clientX: 100 });
    await deck.trigger("pointercancel");

    expect(wrapper.emitted("swipe")).toBeUndefined();
    expect(deck.attributes("style")).toContain("translateX(0px)");
  });

  // A press on a button inside the card must stay a press.
  it("ignores a drag that starts on a control", async () => {
    const wrapper = card(senseEntry());
    const button = wrapper.get(".detail");

    await button.trigger("pointerdown", { clientX: 200 });
    await wrapper.get(".deck").trigger("pointermove", { clientX: 100 });
    await wrapper.get(".deck").trigger("pointerup");

    expect(wrapper.emitted("swipe")).toBeUndefined();
  });

  // Selecting a word to copy is a sideways drag too, with the mouse or after a long
  // press, so a press on the text never moves the card.
  it.each([
    [".entry-title", senseEntry],
    [".entry-text", senseEntry],
    [".entry-source", textEntry],
    [".segment-reason", textEntry],
  ])(
    "leaves a drag that starts on %s to the selection",
    async (selector, entry) => {
      const wrapper = card(entry());
      const deck = wrapper.get(".deck");

      await wrapper.get(selector).trigger("pointerdown", { clientX: 200 });
      await deck.trigger("pointermove", { clientX: 100 });
      await deck.trigger("pointerup");

      expect(wrapper.emitted("swipe")).toBeUndefined();
      expect(deck.attributes("style")).not.toContain("translateX(-100px)");
    },
  );
});
