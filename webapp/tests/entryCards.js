import { mount } from "@vue/test-utils";
import EntryCard from "../src/components/EntryCard.vue";

export function card(entry, props = {}) {
  return mount(EntryCard, { props: { entry, ...props } });
}

export function textEntry(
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

export function senseEntry() {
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
