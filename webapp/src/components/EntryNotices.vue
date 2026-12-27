<script setup>
import { computed } from "vue";
import { useI18n } from "../i18n/index.js";
import { reverseOffer, translatedFrom } from "../i18n/languageWording.js";

const { t } = useI18n();

const props = defineProps({
  entry: { type: Object, required: true },
  busy: { type: Boolean, default: false },
  expired: { type: Boolean, default: false },
});
const emit = defineEmits(["switch", "reverse"]);

const spellingNotice = computed(() => {
  // Whatever the answer did with the spelling is said above the analysis, because
  // the analysis may be of another word and the card was made without asking.
  const entry = props.entry;
  if (entry.status !== "done") return "";
  if (entry.card_status === "reverse_not_a_word") {
    return t("add.reverseNotAWord", { word: entry.word });
  }
  if (entry.card_status === "foreign") return translatedFrom(entry.foreign_language);
  if (entry.card_status === "unattested") {
    // A lookup asked for no card, so it is not one that was withheld.
    return entry.lookup_only
      ? t("add.unattestedLookup", { word: entry.word })
      : t("add.unattested", { word: entry.word });
  }
  if (entry.card_status === "misspelled") {
    return t("add.misspelled", { word: entry.word, suggestion: entry.suggestion });
  }
  if (entry.analysed_as) {
    // Always said, whatever the difference is called: the reader typed one wording and
    // is reading about another. Only a suspected misspelling is named as one.
    const named = entry.analysed_as_card || entry.analysed_as;
    if (entry.card_status !== "added") {
      return t("add.analysedInstead", { word: entry.word, shown: named });
    }
    return entry.typo_suspected
      ? t("add.cardedInstead", { word: entry.word, carded: named })
      : t("add.otherWordCard", { word: entry.word, carded: named });
  }
  if (entry.suggestion) {
    if (entry.showing_other_spelling) {
      return t("add.showingOther", { word: entry.word, submitted: entry.suggestion });
    }
    // Only an answer that vouched for the wording can call another one "more usual".
    // One that called it a misspelling says that instead, and says it without
    // claiming a card the entry may not have.
    return entry.typo_suspected
      ? t("add.misspelled", { word: entry.word, suggestion: entry.suggestion })
      : t("add.moreCommon", { word: entry.word, suggestion: entry.suggestion });
  }
  return "";
});

// The wording the note actually teaches, which is what the dictionary was asked about.
const taughtWord = computed(
  () => props.entry.analysed_as || props.entry.shown_spelling || props.entry.word,
);

const correctionLabel = computed(() => {
  // The offer points back to the reader's own spelling once the entry shows another,
  // and its wording follows the card: there is nothing to replace without one.
  const entry = props.entry;
  if (entry.showing_other_spelling) return t("add.revert", { word: entry.suggestion });
  return entry.card_status === "added"
    ? t("add.replaceCard", { word: entry.suggestion })
    : t("add.analyseInstead", { word: entry.suggestion });
});
</script>

<template>
  <div v-if="spellingNotice" class="entry-notice">
    <p class="notice-text selectable">{{ spellingNotice }}</p>
    <button
      v-if="entry.suggestion && !expired"
      class="btn-inline correction"
      @click="emit('switch')"
    >
      {{ correctionLabel }}
    </button>
    <button
      v-if="entry.reverse_offered"
      class="btn-inline reverse-offer"
      :disabled="busy"
      @click="emit('reverse')"
    >
      {{ reverseOffer() }}
    </button>
  </div>

  <div v-if="entry.not_in_references" class="entry-notice unverified">
    <p class="notice-text selectable">{{ t("add.notInReferences", { word: taughtWord }) }}</p>
    <a
      v-if="entry.usage_search_url"
      class="btn-inline usage-search"
      :href="entry.usage_search_url"
      target="_blank"
      rel="noopener noreferrer"
      >{{ t("add.seeUsageSearch") }}</a
    >
  </div>
</template>

<style scoped>
/* Said before the analysis, which may be about another word than the one typed. */
.entry-notice {
  border-left: 3px solid var(--accent);
  padding: 0.1rem 0 0.1rem 0.6rem;
  margin-bottom: 0.75rem;
}

.notice-text {
  font-size: 0.9rem;
}

.entry-notice .btn-inline {
  margin-top: 0.4rem;
}

/* The card refuses selection for the swipe, and its text takes it back. */
.selectable {
  user-select: text;
  -webkit-user-select: text;
  cursor: text;
}

/* Unverified wording is marked apart from a spelling notice: one is about how the
   word is written, the other about whether it is a word. */
.entry-notice.unverified {
  border-left-color: var(--warning);
}
</style>
