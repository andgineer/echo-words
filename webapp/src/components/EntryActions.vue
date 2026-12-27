<script setup>
import { computed, ref, watch } from "vue";
import { useI18n } from "../i18n/index.js";

const { t } = useI18n();

const props = defineProps({
  entry: { type: Object, required: true },
  busy: { type: Boolean, default: false },
  expired: { type: Boolean, default: false },
  showsDetail: { type: Boolean, default: false },
  sounding: { type: String, default: "" },
  progress: { type: Number, default: 0 },
});
const emit = defineEmits(["toggle-audio", "detail", "delete-card", "remove-entry"]);

const confirming = ref(false);

const isText = computed(() => props.entry.shape === "text");
// Nothing in the row can be acted on while the first answer is still coming: there is
// no recording, no card and nothing to go deeper into.
const showsRow = computed(() => props.entry.status !== "pending");

const detailReady = computed(() => !!props.entry.detail_html);
// Whether the paid model can be asked is known only when it is asked: the cap and the keys
// change while an entry stays in history, and the server's refusal shows on the card.
const detailDisabled = computed(
  () => !detailReady.value && (!!props.entry.detail_pending || props.busy),
);
const detailLabel = computed(() => t(isText.value ? "add.deepTranslation" : "add.detail"));
const detailTitle = computed(() =>
  detailReady.value
    ? t(isText.value ? "add.deepTranslationGoto" : "add.detailGoto")
    : detailLabel.value,
);

// Which of the three shapes the Anki control takes. A text entry never had a card to
// speak of, so it gets no control rather than a permanently empty one.
const ankiSlot = computed(() => {
  const entry = props.entry;
  if (isText.value || !entry.card_status) return "";
  if (entry.card_status === "added" || entry.card_kept) return "delete";
  if (entry.card_status === "failed") return "failed";
  return "absent";
});

const ankiTitle = computed(() => {
  const entry = props.entry;
  const parts = [];
  if (ankiSlot.value === "delete") parts.push(t("add.deleteCard"));
  else if (ankiSlot.value === "failed") parts.push(t("add.cardNotMade"));
  else parts.push(t("add.noCard"));
  if (entry.card_kept) parts.push(t("card.kept"));
  if (entry.no_audio) parts.push(t("card.noAudio"));
  if (entry.no_card_audio) parts.push(t("card.noCardAudio"));
  return parts.join(" · ");
});

watch(
  () => props.entry.entry_id,
  () => {
    confirming.value = false;
  },
);

function confirmDelete() {
  confirming.value = false;
  emit("delete-card");
}
</script>

<template>
  <div v-if="showsRow" class="entry-actions">
    <div v-if="entry.audio_url || entry.context_audio_url || showsDetail" class="act-group">
      <button
        v-if="entry.audio_url"
        class="act act-square speak-word"
        :title="sounding === 'word' ? t('add.pauseAudio') : t('add.speakWord')"
        :aria-label="t('add.speakWord')"
        @click="emit('toggle-audio', 'word')"
      >
        <svg v-if="sounding === 'word'" class="glyph" viewBox="0 0 24 24" aria-hidden="true">
          <rect x="7" y="5" width="3.6" height="14" rx="1.2" fill="currentColor" />
          <rect x="13.4" y="5" width="3.6" height="14" rx="1.2" fill="currentColor" />
        </svg>
        <svg v-else class="glyph" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M11 5 6.5 9H3v6h3.5L11 19V5Z" />
          <path d="M15 9.5a4 4 0 0 1 0 5" />
          <path d="M17.8 6.8a8 8 0 0 1 0 10.4" />
        </svg>
      </button>

      <button
        v-if="entry.context_audio_url"
        class="act act-wide speak-text"
        :title="sounding === 'text' ? t('add.pauseAudio') : t('add.speakText')"
        :aria-label="t('add.speakText')"
        @click="emit('toggle-audio', 'text')"
      >
        <svg v-if="sounding === 'text'" class="glyph" viewBox="0 0 24 24" aria-hidden="true">
          <rect x="7" y="5" width="3.6" height="14" rx="1.2" fill="currentColor" />
          <rect x="13.4" y="5" width="3.6" height="14" rx="1.2" fill="currentColor" />
        </svg>
        <svg v-else class="glyph glyph-wide" viewBox="0 0 33 24" aria-hidden="true">
          <path d="M10 5.5 6.5 8.8H3.8v6.4h2.7L10 18.5V5.5Z" />
          <path d="M15.5 8.8h15.5M15.5 12.5h15.5M15.5 16.2h9.5" stroke-width="2.1" />
        </svg>
      </button>

      <button
        v-if="showsDetail"
        class="act detail"
        :disabled="detailDisabled"
        :title="detailTitle"
        @click="emit('detail')"
      >
        <span v-if="entry.detail_pending" class="spinner" aria-hidden="true"></span>
        <svg v-else-if="detailReady" class="glyph glyph-goto" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M6 3.5h7l5 5v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-16a1 1 0 0 1 1-1Z" />
          <path d="M13 3.5v5h5" />
          <path d="M8.5 13h7" />
          <path d="M8.5 16.5h4.5" />
        </svg>
        <svg v-else class="glyph glyph-fetch" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 4v10" />
          <path d="m7.5 9.5 4.5 4.5 4.5-4.5" />
          <path d="M5.5 19.5h13" />
        </svg>
        {{ detailLabel }}
      </button>

      <span v-if="sounding" class="act-progress" :style="{ width: `${progress}%` }"></span>
    </div>

    <div class="act-side">
      <button
        v-if="ankiSlot === 'delete'"
        class="act act-anki delete-card"
        :title="ankiTitle"
        :disabled="expired"
        @click="confirming = true"
      >
        <svg class="glyph" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M4 6.5h16" />
          <path d="M9.5 6.5V4.6h5v1.9" />
          <path d="M6.6 6.5 7.6 20a1.2 1.2 0 0 0 1.2 1.1h6.4A1.2 1.2 0 0 0 16.4 20l1-13.5" />
          <path d="M10.2 10.4v6.8M13.8 10.4v6.8" />
        </svg>
        Anki
      </button>
      <button
        v-else-if="ankiSlot"
        class="act act-anki act-anki-none"
        :class="{ failed: ankiSlot === 'failed' }"
        :title="ankiTitle"
        disabled
      >
        <svg v-if="ankiSlot === 'failed'" class="glyph" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 4.6 21.4 20H2.6L12 4.6Z" />
          <path d="M12 10.6v3.8" />
          <path d="M12 17.2v.2" />
        </svg>
        <svg v-else class="glyph" viewBox="0 0 24 24" aria-hidden="true">
          <rect x="3.2" y="6" width="17.6" height="12" rx="2.4" />
          <path d="M5 19 19 5" />
        </svg>
        Anki
      </button>
      <button
        class="act act-square act-close remove-entry"
        :title="t('add.removeFromFeed')"
        :aria-label="t('add.removeFromFeed')"
        @click="emit('remove-entry')"
      >
        <svg class="glyph" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M6.5 6.5 17.5 17.5M17.5 6.5 6.5 17.5" />
        </svg>
      </button>
    </div>
  </div>

  <div v-if="confirming" class="confirm">
    <p class="confirm-text">{{ t("add.deleteCardConfirm", { word: entry.word }) }}</p>
    <div class="confirm-actions">
      <button class="confirm-yes" @click="confirmDelete">
        {{ t("add.deleteCardYes") }}
      </button>
      <button class="btn-inline confirm-no" @click="confirming = false">
        {{ t("add.deleteCardNo") }}
      </button>
    </div>
  </div>
</template>

<style scoped>
/* Every control the card offers, in one row under the word. The two groups say what
   they do to: the left acts on the answer, the right gets rid of it. */
.entry-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem;
}

.act-group {
  position: relative;
  display: flex;
  align-items: center;
  overflow: hidden;
  border: 1px solid var(--border-strong);
  border-radius: 9px;
  background: var(--field);
}

.act-side {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 4px;
}

.act {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 36px;
  padding: 0 9px;
  border: none;
  background: none;
  color: var(--text);
  font-family: inherit;
  font-size: 0.8rem;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition:
    background 0.12s,
    color 0.12s,
    border-color 0.12s;
  touch-action: manipulation;
}

.act-group .act + .act {
  border-left: 1px solid var(--border-strong);
}

.act:hover:not(:disabled) {
  background: color-mix(in srgb, var(--text) 8%, transparent);
}

.act:active:not(:disabled) {
  transform: scale(0.96);
}

.act:disabled {
  color: var(--text-muted);
  cursor: not-allowed;
}

.act-square {
  width: 38px;
  padding: 0;
}

/* Wider than the plain speaker so the lines of text beside it read as lines of text
   rather than as more of the same sound waves. */
.act-wide {
  width: 54px;
  padding: 0;
}

.glyph {
  width: 16px;
  height: 16px;
  flex: 0 0 auto;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.7;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.glyph-wide {
  width: 23px;
  stroke-width: 1.8;
}

.act-progress {
  position: absolute;
  left: 0;
  bottom: 0;
  height: 2px;
  background: var(--accent);
}

.act-anki {
  border: 1px solid var(--border-strong);
  border-radius: 9px;
  color: var(--text-muted);
}

.act-anki:hover:not(:disabled) {
  background: none;
  color: var(--error);
  border-color: var(--error);
}

/* No card to delete, so nothing to press: a dashed outline and the crossed card say
   which of the two removals is unavailable and why. */
.act-anki-none {
  border-style: dashed;
}

.act-anki-none.failed {
  color: var(--warning);
  border-color: color-mix(in srgb, var(--warning) 55%, transparent);
}

.act-close {
  border: 1px solid var(--border-strong);
  border-radius: 9px;
  width: 34px;
  color: var(--text-muted);
}

.act-close:hover {
  color: var(--text);
  border-color: color-mix(in srgb, var(--text) 30%, transparent);
}

/* The question belongs under the button that asked it, not at the end of the card. */
.confirm {
  margin-top: 0.6rem;
  border: 1px solid color-mix(in srgb, var(--error) 45%, transparent);
  background: color-mix(in srgb, var(--error) 8%, transparent);
  border-radius: 9px;
  padding: 0.7rem 0.75rem;
}

.confirm-text {
  font-size: 0.85rem;
  line-height: 1.4;
}

.confirm-actions {
  display: flex;
  gap: 0.4rem;
  margin-top: 0.6rem;
}

.confirm-yes {
  min-height: 34px;
  padding: 0 0.9rem;
  border: none;
  border-radius: 8px;
  background: var(--error);
  color: #fff;
  font-family: inherit;
  font-size: 0.8rem;
  font-weight: 600;
  cursor: pointer;
  touch-action: manipulation;
}

.confirm-no {
  min-height: 34px;
  padding: 0 0.9rem;
  font-size: 0.8rem;
}
</style>
