import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";

import { catalog, target } from "../src/composables/useTarget.js";
import { locale } from "../src/i18n/index.js";
import { EPIC, FEATURE, labelBehavior } from "./allure-taxonomy.js";
import { card } from "./entryCards.js";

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

describe("an entry for a word typed in the target language", () => {
  beforeEach(() => {
    catalog.value = [
      { code: "en", english: "English", russian: "английский", script: "latin" },
      { code: "ru", english: "Russian", russian: "русский", script: "cyrillic" },
      { code: "fr", english: "French", russian: "французский", script: "latin" },
    ];
    target.value = { code: "ru", name: "Russian" };
  });

  it("says a forced lookup found no word, and offers nothing else", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "фывапр",
      lang: "en",
      status: "done",
      card_status: "reverse_not_a_word",
      text: "",
    });

    expect(wrapper.get(".notice-text").text()).toBe(
      "The model does not take «фывапр» for a word — check the spelling.",
    );
    expect(wrapper.find(".reverse-offer").exists()).toBe(false);
    expect(wrapper.find(".correction").exists()).toBe(false);
  });

  it("heads input in a language no tab teaches as a translation from it", async () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "chaussure",
      lang: "en",
      status: "done",
      card_status: "foreign",
      foreign_language: "fr",
      text: "ботинок",
      segments: [],
    });

    expect(wrapper.get(".notice-text").text()).toBe("Translated from French");
    expect(wrapper.find(".segments").exists()).toBe(false);
    expect(wrapper.find(".delete-card").exists()).toBe(false);

    locale.value = "ru";
    await nextTick();
    expect(wrapper.get(".notice-text").text()).toBe("Перевод с французского");
  });

  it("offers a refused word the target reading, and asks for it on a tap", async () => {
    const refused = {
      entry_id: "entry-1",
      word: "город",
      lang: "sr",
      status: "done",
      card_status: "unattested",
      reverse_offered: true,
      text: "",
    };
    const wrapper = card(refused);

    const offer = wrapper.get(".reverse-offer");
    expect(offer.text()).toBe("Look it up as a word in Russian");
    await offer.trigger("click");
    expect(wrapper.emitted("reverse")).toHaveLength(1);

    locale.value = "ru";
    await nextTick();
    expect(wrapper.get(".reverse-offer").text()).toBe("Искать как русское слово");
    expect(card({ ...refused, reverse_offered: false }).find(".reverse-offer").exists()).toBe(
      false,
    );
  });
});

describe("what the card says before the analysis", () => {
  it("says which word the card is for when a misspelling was corrected onto it", async () => {
    await labelBehavior(EPIC.ANKI_CARDS, FEATURE.COLLECTION, "Card delivery status");
    const wrapper = card({
      entry_id: "entry-1",
      word: "envi",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "<b>envy</b> — зависть",
      card_status: "added",
      card_kinds: ["Recognition"],
      analysed_as: "envy",
      typo_suspected: true,
    });

    expect(wrapper.get(".entry-notice").text()).toBe(
      "“envi” looks like a typo, so the card is for “envy” instead.",
    );
    const html = wrapper.html();
    expect(html.indexOf("entry-notice")).toBeLessThan(html.indexOf("entry-text"));
  });

  it("names a corrected German noun as its card prints it, with its article", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "Schlussel",
      lang: "de",
      status: "done",
      shape: "unit",
      text: "<b>Schlüssel</b> — ключ",
      card_status: "added",
      card_kinds: ["Recognition"],
      analysed_as: "Schlüssel",
      analysed_as_card: "der Schlüssel",
      typo_suspected: true,
    });

    expect(wrapper.get(".entry-notice").text()).toBe(
      "“Schlussel” looks like a typo, so the card is for “der Schlüssel” instead.",
    );
  });

  it("says nothing about the spelling when the card is for the word as typed", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "receive",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "<b>receive</b> — получать",
      card_status: "added",
      card_kinds: ["Recognition"],
    });

    expect(wrapper.find(".entry-notice").exists()).toBe(false);
  });

  it("shows no card and no article for wording the answer would not vouch for", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "blorptium",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "",
      card_status: "unattested",
    });

    expect(wrapper.get(".entry-notice").text()).toBe(
      "“blorptium” — the model does not vouch for this word. No card was made.",
    );
    const marker = wrapper.get(".act-anki-none");
    expect(marker.text()).toBe("Anki");
    expect(marker.attributes("title")).toBe("No card in Anki");
    expect(marker.element.disabled).toBe(true);
    expect(wrapper.find(".entry-text").exists()).toBe(false);
  });

  it("does not tell a lookup that a card was withheld from it", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "blorptium",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "",
      card_status: "unattested",
      lookup_only: true,
    });

    expect(wrapper.get(".entry-notice").text()).toBe(
      "“blorptium” — the model does not vouch for this word.",
    );
  });

  it("sends the reader to a web search for the exact wording, not back to the encyclopedia",
    async () => {
      await labelBehavior(EPIC.ANKI_CARDS, FEATURE.COLLECTION, "Card delivery status");
      const wrapper = card({
        entry_id: "entry-1",
        word: "bookshelfy",
        lang: "en",
        status: "done",
        shape: "unit",
        text: "<b>bookshelfy</b>",
        card_status: "added",
        card_kinds: ["Recognition"],
        not_in_references: true,
        usage_search_url: "https://duckduckgo.com/?q=%22bookshelfy%22",
      });

      const notice = wrapper.get(".entry-notice.unverified");
      expect(notice.text()).toContain("No dictionary has “bookshelfy”");
      expect(notice.get(".usage-search").text()).toBe("Search the web");
      expect(notice.get(".usage-search").attributes("href")).toBe(
        "https://duckduckgo.com/?q=%22bookshelfy%22",
      );
      expect(wrapper.find(".entry-text").exists()).toBe(true);
    });

  it("asks about the word the card carries, not the one that was typed", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "recieve",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "<b>receive</b>",
      card_status: "added",
      analysed_as: "receive",
      not_in_references: true,
    });

    expect(wrapper.get(".entry-notice.unverified").text()).toContain("“receive”");
  });

  it("says nothing when the reference works had the word", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "petrichor",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "<b>petrichor</b>",
      card_status: "added",
      not_in_references: false,
    });

    expect(wrapper.find(".entry-notice.unverified").exists()).toBe(false);
  });

  it("points the offer back once the entry shows the other spelling", async () => {
    await labelBehavior(EPIC.ANKI_CARDS, FEATURE.CORRECTION_AND_DETAIL, "Correction control");
    const wrapper = card({
      entry_id: "entry-1",
      word: "envy",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "<b>envy</b> — зависть",
      card_status: "added",
      card_kinds: ["Recognition"],
      suggestion: "envi",
      showing_other_spelling: true,
    });

    // Calling the learner's own spelling "the usual one" is what the flag prevents.
    expect(wrapper.get(".entry-notice").text()).toContain(
      "This is “envy”, not the “envi” you typed.",
    );
    expect(wrapper.get(".correction").text()).toBe("↩︎ Go back to a card for “envi”");

    await wrapper.get(".correction").trigger("click");
    expect(wrapper.emitted("switch")).toHaveLength(1);
  });

  // Reached after a switch back: the learner returned to their own spelling, this
  // answer accepted it as a word, and the other one stays on offer beside it.
  it("does not call a misspelling a more usual spelling on a lookup", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "recieve",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "<b>recieve</b> — получать",
      card_status: "lookup_only",
      suggestion: "receive",
      typo_suspected: true,
    });

    expect(wrapper.get(".entry-notice").text()).toContain(
      "“recieve” looks like a typo for “receive”",
    );
  });

  it("names the other spelling once the entry is back on the one typed", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "envi",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "<b>envi</b> — зависть",
      card_status: "added",
      card_kinds: ["Recognition"],
      suggestion: "envy",
    });

    expect(wrapper.get(".entry-notice").text()).toContain(
      "The card is for “envi”; “envy” is named the more usual spelling.",
    );
    expect(wrapper.get(".correction").text()).toBe("Replace the card with “envy”");
  });

  it("names the word a card is for when it is not the word that was typed", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "envi",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "<b>environment</b> — окружающая среда",
      card_status: "added",
      card_kinds: ["Recognition"],
      analysed_as: "environment",
      typo_suspected: false,
    });

    // Saying nothing here is how a learner ends up drilling a word they never typed;
    // calling it a typo is how every inflected submission gets accused of one.
    expect(wrapper.get(".entry-notice").text()).toBe(
      "The card is for “environment”, not the “envi” you typed.",
    );
  });

  it("makes no card for a spelling the answer itself called wrong", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "recieve",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "<b>recieve</b> — получать",
      card_status: "misspelled",
      suggestion: "receive",
    });

    expect(wrapper.get(".entry-notice").text()).toContain(
      "“recieve” looks like a typo for “receive”, so no card was made.",
    );
    // There is no card to replace, so the offer says what it will actually do.
    expect(wrapper.get(".correction").text()).toBe("Analyse “receive” instead");
  });

  it("keeps the way back when the switch could not store its card", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "receive",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "<b>receive</b> — получать",
      card_status: "failed",
      card_kept: true,
      suggestion: "recieve",
      showing_other_spelling: true,
    });

    // Without this the entry shows another word than the deck holds, says nothing
    // about it, and leaves retyping as the only way back.
    expect(wrapper.get(".entry-notice").text()).toContain(
      "This is “receive”, not the “recieve” you typed.",
    );
    expect(wrapper.get(".delete-card").attributes("title")).toContain(
      "the card you had is untouched",
    );
  });

  it("says which word a corrected lookup analysed, though it carded nothing", () => {
    const wrapper = card({
      entry_id: "entry-1",
      word: "recieve",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "<b>receive</b> — получать",
      card_status: "lookup_only",
      analysed_as: "receive",
      typo_suspected: true,
    });

    expect(wrapper.get(".entry-notice").text()).toBe(
      "This is “receive”, not the “recieve” you typed.",
    );
  });
});

it("keeps dictionary choices separate from replacement and available after expiry", async () => {
  const entry = {
    word: "Wähl",
    lang: "de",
    status: "done",
    card_status: "unattested",
    word_choices: ["wählen"],
    controls_expired: true,
  };
  const wrapper = card(entry);
  expect(wrapper.get(".choices legend").text()).toBe("Wiktionary headwords");
  expect(wrapper.get(".choices p").text()).toBe("Analyse and add a card if confirmed");
  expect(wrapper.find(".correction").exists()).toBe(false);
  expect(wrapper.get(".choice").attributes("lang")).toBe("de");
  await wrapper.get(".choice").trigger("click");
  expect(wrapper.emitted("choose")).toEqual([["wählen"]]);
  locale.value = "ru";
  await nextTick();
  expect(wrapper.get(".choices p").text()).toContain("добавить карточку");
  expect(card({ ...entry, lookup_only: true }).get(".choices p").text()).toBe(
    "Разобрать без карточки",
  );
  expect(card({ ...entry, word_choices: [] }).find(".choices").exists()).toBe(false);
});

describe("article matches after a refusal", () => {
  const refused = (lang, edition) => ({
    entry_id: "entry-1",
    word: "maizon",
    lang,
    status: "done",
    card_status: "unattested",
    text_matches: [
      { word: "maison", edition, url: `https://${edition}.wikipedia.org/?curid=1`, exact: false },
    ],
  });

  beforeEach(() => {
    catalog.value = [
      { code: "fr", english: "French", russian: "французский", script: "latin" },
      { code: "hr", english: "Croatian", russian: "хорватский", script: "latin" },
    ];
  });

  it("names the edition of any language", async () => {
    const link = card(refused("fr", "fr")).get(".text-match a");
    expect(link.text()).toBe("French Wikipedia");
    locale.value = "ru";
    await nextTick();
    expect(link.text()).toBe("Французская Википедия");
  });

  it("warns about Croatian examples only a reader learning Serbian", () => {
    const warning = "do not confirm Serbian usage";
    expect(card(refused("sr", "hr")).get(".text-matches").text()).toContain(warning);
    const croatian = card(refused("hr", "hr")).get(".text-matches").text();
    expect(croatian).toContain("Croatian Wikipedia");
    expect(croatian).not.toContain(warning);
  });
});
