import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";

import { locale } from "../src/i18n/index.js";
import { EPIC, FEATURE, labelBehavior } from "./allure-taxonomy.js";
import { card, textEntry } from "./entryCards.js";

beforeEach(async () => {
  await labelBehavior(EPIC.VOCABULARY_ANALYSIS, FEATURE.ANSWER_DELIVERY, "The entry card");
  locale.value = "en";
});

afterEach(() => {
  locale.value = "en";
  vi.restoreAllMocks();
});

describe("the recordings of an entry", () => {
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
});
