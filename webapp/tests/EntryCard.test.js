import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import { nextTick } from "vue";

import EntryCard from "../src/components/EntryCard.vue";
import { catalog, target } from "../src/composables/useTarget.js";
import { locale } from "../src/i18n/index.js";
import { EPIC, FEATURE, labelBehavior } from "./allure-taxonomy.js";

function card(entry, props = {}) {
  return mount(EntryCard, { props: { entry, ...props } });
}

function textEntry(
  segments = [
    {
      label: "steht auf",
      reason: "Trennbares Verb.",
      context: "Er steht jeden Morgen um sechs auf.",
    },
    {
      label: "fällt aus",
      reason: "Trennbares Verb.",
      context: "Er steht jeden Morgen um sechs auf.",
    },
  ],
) {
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
    segments,
  };
}

function senseEntry() {
  return {
    entry_id: "entry-1",
    word: "bank",
    lang: "en",
    language: "English",
    lookup_only: false,
    shape: "unit",
    status: "done",
    text: "берег",
    card_status: "added",
    card_kinds: ["Recognition", "Recall", "ContextRecognition", "ContextProduction"],
    context: "We sat on the bank.",
    segment_kind: "senses",
    segments: [
      { label: "bank", reason: "банк", context: "The bank opens at nine." },
      { label: "bank", reason: "склон", context: "The bank of the hill is steep." },
    ],
  };
}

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

  it("attaches a replayable pronunciation to a completed answer", async () => {
    await labelBehavior(EPIC.PRONUNCIATION, FEATURE.AUDIO_DELIVERY, "Playback");
    const wrapper = card({
      entry_id: "entry-1",
      word: "Word",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "<b>Word</b> — meaning",
      audio_url: "/api/audio/pronunciation-aabbccddeeff00112233.mp3",
    });

    const player = wrapper.get("audio.entry-audio");
    expect(player.attributes("src")).toBe("/api/audio/pronunciation-aabbccddeeff00112233.mp3");
    // The full-width browser player is gone: the element only makes the sound, and the
    // button in the row above starts and stops it.
    expect(player.attributes()).not.toHaveProperty("controls");
    expect(wrapper.get(".speak-word").attributes("aria-label")).toBe("Play");
    // Reopened, not just made: it waits to be pressed.
    expect(player.attributes()).not.toHaveProperty("autoplay");
  });

  it("plays a recording the moment it arrives, on the card that is open", async () => {
    await labelBehavior(EPIC.PRONUNCIATION, FEATURE.AUDIO_DELIVERY, "Playback");
    const play = vi.spyOn(window.HTMLMediaElement.prototype, "play").mockResolvedValue();
    const pending = { entry_id: "entry-1", word: "Word", lang: "en", status: "pending" };
    const wrapper = card(pending);
    await nextTick();

    expect(play).not.toHaveBeenCalled();

    await wrapper.setProps({
      entry: {
        ...pending,
        status: "done",
        shape: "unit",
        text: "<b>Word</b> — meaning",
        audio_url: "/api/audio/pronunciation-aabbccddeeff00112233.mp3",
      },
    });
    await nextTick();

    expect(play).toHaveBeenCalledTimes(1);
  });

  it("stays silent on a card that already had its recording when it was opened", async () => {
    await labelBehavior(EPIC.PRONUNCIATION, FEATURE.AUDIO_DELIVERY, "Playback");
    const play = vi.spyOn(window.HTMLMediaElement.prototype, "play").mockResolvedValue();
    const finished = {
      entry_id: "entry-1",
      word: "Word",
      lang: "en",
      status: "done",
      shape: "unit",
      text: "<b>Word</b> — meaning",
      audio_url: "/api/audio/pronunciation-aabbccddeeff00112233.mp3",
    };

    // Opened from the rail, or restored by a reload: the recording was there before the
    // card was, so there is no arrival to react to.
    const wrapper = card(finished);
    await nextTick();
    expect(play).not.toHaveBeenCalled();

    // Switching to another finished word is not an arrival either.
    await wrapper.setProps({
      entry: {
        ...finished,
        entry_id: "entry-2",
        audio_url: "/api/audio/pronunciation-1122334455667788990a.mp3",
      },
    });
    await nextTick();

    expect(play).not.toHaveBeenCalled();
  });

  it("plays the whole text beside the pronunciation of the unit taken from it", async () => {
    await labelBehavior(EPIC.PRONUNCIATION, FEATURE.AUDIO_DELIVERY, "Playback");
    const wrapper = card({
      entry_id: "entry-1",
      word: "aufstehen",
      lang: "de",
      status: "done",
      shape: "unit",
      text: "<b>aufstehen</b> — вставать",
      context: "Er steht jeden Morgen um sechs auf.",
      audio_url: "/api/audio/pronunciation-aabbccddeeff00112233.mp3",
      context_audio_url: "/api/audio/pronunciation-1122334455667788990a.mp3",
    });

    const players = wrapper.findAll("audio.entry-audio");
    expect(players.map((player) => player.attributes("src"))).toEqual([
      "/api/audio/pronunciation-aabbccddeeff00112233.mp3",
      "/api/audio/pronunciation-1122334455667788990a.mp3",
    ]);
    // Two players may not talk over each other: only the unit's own audio starts by itself.
    expect(players[1].attributes()).not.toHaveProperty("autoplay");
    expect(wrapper.find(".context-audio-title").exists()).toBe(false);
    expect(wrapper.get(".speak-word").attributes("aria-label")).toBe("Play");
    expect(wrapper.get(".speak-text").attributes("aria-label")).toBe("Play the whole text");
  });

  it("leaves a text answer with the single player that voices it whole", async () => {
    await labelBehavior(EPIC.PRONUNCIATION, FEATURE.AUDIO_DELIVERY, "Playback");
    const wrapper = card({
      ...textEntry(),
      audio_url: "/api/audio/pronunciation-1122334455667788990a.mp3",
    });

    const players = wrapper.findAll("audio.entry-audio");
    expect(players).toHaveLength(1);
    expect(players[0].attributes("src")).toBeTruthy();
    expect(wrapper.find(".context-audio-title").exists()).toBe(false);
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

  describe("actions", () => {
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
});
