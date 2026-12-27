<script setup>
import { computed, ref, watch } from "vue";
import { useI18n } from "../i18n/index.js";
import { reversing } from "../i18n/languageWording.js";
import { chipLabel, chipNote, visibleSegments } from "../composables/entryChips.js";
import { useRecordings } from "../composables/useRecordings.js";
import { useSwipe } from "../composables/useSwipe.js";
import EntryActions from "./EntryActions.vue";
import EntryNotices from "./EntryNotices.vue";
import EntryQuestions from "./EntryQuestions.vue";

const { t } = useI18n();

const props = defineProps({
  entry: { type: Object, required: true },
  busy: { type: Boolean, default: false },
  // Which side the card comes in from: +1 for a later entry, -1 for an earlier one.
  direction: { type: Number, default: 1 },
});
const emit = defineEmits([
  "switch",
  "detail",
  "delete-card",
  "retry",
  "segment",
  "swipe",
  "paid-answer",
  "remove-entry",
  "reverse",
]);

const isText = computed(() => props.entry.shape === "text");
const isPending = computed(() => props.entry.status === "pending");
const working = computed(() => isPending.value || !!props.entry.detail_pending);
// The reverse lookup is still finding the word the entry will be about.
const isReversing = computed(
  () => isPending.value && !!props.entry.requested_reverse && !props.entry.typed_word,
);
const busyLabel = computed(() => {
  if (isReversing.value) return reversing(props.entry);
  return isPending.value
    ? t("add.analysing", { word: props.entry.word })
    : t(isText.value ? "add.buildingTranslation" : "add.buildingEntry");
});

// What the reader typed in the target language, the word it was read as where that is
// another one, and the wording found for it, which is what the entry is about.
const headline = computed(() =>
  [props.entry.typed_word, props.entry.read_as, props.entry.word].filter(Boolean).join(" → "),
);

const showsDetail = computed(
  () => props.entry.status === "done" && (props.entry.shape === "unit" || isText.value),
);
// The server answered that it no longer has this entry, so the controls that change
// its card cannot act; the deeper article needs nothing the server forgot.
const expired = computed(() => !!props.entry.controls_expired);

const { wordAudio, contextAudio, sounding, progress, toggleAudio, started, stopped, tick } =
  useRecordings(() => props.entry);
const { dragging, deckStyle, onPointerDown, onPointerMove, onPointerUp, onPointerCancel } =
  useSwipe({
    shownId: () => props.entry.entry_id,
    direction: () => props.direction,
    onSwipe: (step) => emit("swipe", step),
  });

const detailSection = ref(null);
// Raised by a press and spent by the section that press opens: the article streams in
// at the foot of a card that is often longer than the screen.
let followDetail = false;

function showDetail() {
  detailSection.value?.scrollIntoView?.({ behavior: "smooth", block: "start" });
}

// Once the deeper article exists the button stops buying a second one and becomes the
// way down to it: it sits at the top of a card the article has made long.
function hitDetail() {
  if (props.entry.detail_html) {
    showDetail();
    return;
  }
  followDetail = true;
  emit("detail");
}

watch(
  detailSection,
  (section) => {
    if (!section || !followDetail) return;
    followDetail = false;
    showDetail();
  },
  { flush: "post" },
);
watch(
  () => props.entry.entry_id,
  () => {
    followDetail = false;
  },
);

const errorText = computed(() =>
  props.entry.error === "analysis_failed" ? t("add.analysisFailed") : props.entry.error,
);

// A refusal to spend on the paid model comes as its code; any other error is somebody
// else's own words and is shown as it came.
function refusalText(error) {
  if (error === "cap") return t("paid.cap");
  if (error === "unavailable") return t("paid.unavailable");
  return error;
}

const detailErrorText = computed(() =>
  props.entry.detail_error === "detail_failed"
    ? t(isText.value ? "add.deepTranslationFailed" : "add.detailFailed")
    : refusalText(props.entry.detail_error),
);

const segments = computed(() => visibleSegments(props.entry));
</script>

<template>
  <article
    class="card deck"
    :class="{ settling: !dragging }"
    :style="deckStyle"
    @pointerdown="onPointerDown"
    @pointermove="onPointerMove"
    @pointerup="onPointerUp"
    @pointercancel="onPointerCancel"
    @pointerleave="onPointerUp"
  >
    <div v-if="working" class="progress"><div class="progress-bar"></div></div>

    <div class="entry-head">
      <span class="entry-title" :class="isText ? 'kind' : 'word selectable'">
        {{ isText ? t("add.sentence") : headline }}
      </span>
      <span v-if="entry.model" class="entry-model">{{ entry.model }}</span>
    </div>

    <EntryNotices
      :entry="entry"
      :busy="busy"
      :expired="expired"
      @switch="emit('switch')"
      @reverse="emit('reverse')"
    />

    <EntryActions
      :entry="entry"
      :busy="busy"
      :expired="expired"
      :shows-detail="showsDetail"
      :sounding="sounding"
      :progress="progress"
      @toggle-audio="toggleAudio"
      @detail="hitDetail"
      @delete-card="emit('delete-card')"
      @remove-entry="emit('remove-entry')"
    />

    <div v-if="isPending" class="working pending">
      <span class="spinner" aria-hidden="true"></span>
      <span>{{ busyLabel }}</span>
    </div>

    <p v-if="isText && entry.text" class="entry-source selectable">{{ headline }}</p>

    <div v-if="entry.text" class="entry-text selectable" v-html="entry.text"></div>

    <section
      v-if="entry.detail_html || entry.detail_pending"
      ref="detailSection"
      class="entry-detail-block"
    >
      <div class="detail-head">
        <span class="detail-title">{{ t(isText ? "add.deepTranslation" : "add.detailSection") }}</span>
        <span v-if="entry.detail_model" class="entry-model">{{ entry.detail_model }}</span>
      </div>
      <div v-if="entry.detail_html" class="entry-detail selectable" v-html="entry.detail_html"></div>
      <div v-if="entry.detail_pending" class="working">
        <span class="spinner" aria-hidden="true"></span>
        <span>{{ busyLabel }}</span>
      </div>
    </section>

    <audio
      v-if="entry.audio_url"
      ref="wordAudio"
      class="entry-audio"
      :src="entry.audio_url"
      preload="none"
      @play="started('word')"
      @pause="stopped('word')"
      @ended="stopped('word')"
      @timeupdate="tick('word', $event)"
    ></audio>
    <audio
      v-if="entry.context_audio_url"
      ref="contextAudio"
      class="entry-audio"
      :src="entry.context_audio_url"
      preload="none"
      @play="started('text')"
      @pause="stopped('text')"
      @ended="stopped('text')"
      @timeupdate="tick('text', $event)"
    ></audio>

    <div v-if="segments.length" class="segments">
      <div
        v-for="(segment, index) in segments"
        :key="`${index}|${segment.label}`"
        class="segment"
      >
        <button class="segment-label" :disabled="busy" @click="emit('segment', segment)">
          {{ chipLabel(entry, segment) }}
        </button>
        <p v-if="chipNote(entry, segment)" class="segment-reason selectable">
          {{ chipNote(entry, segment) }}
        </p>
      </div>
    </div>

    <button
      v-if="entry.paid_answer_available && !expired"
      class="btn-inline paid-answer"
      :disabled="busy"
      @click="emit('paid-answer')"
    >
      {{ t("add.paidAnswer") }}
    </button>

    <div v-if="entry.error" class="entry-error">
      <p class="error-text">{{ errorText }}</p>
      <button v-if="entry.word" class="btn-inline retry" :disabled="busy" @click="emit('retry')">
        {{ t("add.retry", { word: entry.word }) }}
      </button>
    </div>
    <p v-if="entry.card_error" class="entry-error card-error">{{ entry.card_error }}</p>
    <p v-if="entry.detail_error" class="entry-error">{{ detailErrorText }}</p>
    <p v-if="entry.control_error" class="entry-error">{{ refusalText(entry.control_error) }}</p>
    <p v-if="expired" class="entry-error controls-expired">{{ t("add.controlsExpired") }}</p>

    <EntryQuestions v-if="showsDetail" :entry="entry" />
  </article>
</template>

<style scoped>
.deck {
  position: relative;
  /* The page still scrolls vertically; only sideways travel is the card's. */
  touch-action: pan-y;
  user-select: none;
  -webkit-user-select: none;
  cursor: grab;
  margin-bottom: 0;
}

/* A word from an example is copied into a new request, so the reading text is
   selectable; the margins and the row of controls stay handles for the swipe. */
.selectable {
  user-select: text;
  -webkit-user-select: text;
  cursor: text;
}

.deck.settling {
  transition:
    transform 0.18s ease-out,
    opacity 0.18s ease-out;
}

/* A paid call answers in about ten seconds; the strip has to say so at once. */
.progress {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  height: 3px;
  border-radius: var(--radius) var(--radius) 0 0;
  background: color-mix(in srgb, var(--accent) 14%, transparent);
  overflow: hidden;
}

.progress-bar {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 38%;
  background: var(--accent);
  animation: sweep 1.2s ease-in-out infinite;
}

@keyframes sweep {
  0% {
    left: -38%;
  }
  100% {
    left: 100%;
  }
}

.entry-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.6rem;
  margin-bottom: 0.75rem;
}

.entry-title.word {
  font-size: 1.15rem;
  font-weight: 600;
}

.entry-title.kind {
  font-size: 0.75rem;
  font-weight: 500;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-muted);
}

.entry-model {
  flex: 0 0 auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.68rem;
  color: var(--text-muted);
}

.working {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin-top: 0.75rem;
  font-size: 0.8rem;
  color: var(--text-muted);
}

.working.pending {
  margin-top: 0;
  padding: 0.35rem 0 0.5rem;
}

.entry-source {
  margin-top: 0.75rem;
  margin-bottom: 0.5rem;
  padding-left: 0.6rem;
  border-left: 3px solid var(--border);
  white-space: pre-wrap;
}

/* Driven by the row's own buttons; the element is only there to make the sound and
   to speak once by itself on a card just made. */
.entry-audio {
  display: none;
}

.entry-text {
  margin-top: 0.9rem;
  line-height: 1.5;
  white-space: pre-wrap;
}

/* The forms table is the one place the answer is not flowing prose, so it opts
   out of pre-wrap and scrolls on its own rather than widening the page. */
.entry-text :deep(table),
.entry-detail :deep(table) {
  white-space: normal;
  border-collapse: collapse;
  display: block;
  overflow-x: auto;
  max-width: 100%;
  margin: 0.5rem 0;
}

.entry-text :deep(td),
.entry-detail :deep(td) {
  border-top: 1px solid var(--border);
  padding: 0.25rem 0.75rem 0.25rem 0;
  vertical-align: top;
}

.entry-text :deep(tr:first-child td),
.entry-detail :deep(tr:first-child td) {
  border-top: 0;
}

/* A second answer by a second model is a section of its own, titled and signed on one
   line, and not a paragraph that happens to follow the first. */
.entry-detail-block {
  margin-top: 1.5rem;
  border-top: 1px solid var(--border-strong);
  padding-top: 0.95rem;
}

.detail-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.6rem;
  margin-bottom: 0.6rem;
}

.detail-title {
  font-size: 0.75rem;
  font-weight: 500;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-muted);
}

.entry-detail {
  line-height: 1.5;
  white-space: pre-wrap;
}

.detail-head + .working {
  margin-top: 0;
}

/* Filled pills that look pressable; no caption above them. The reason stays: two
   sense chips of the same word are told apart by nothing else. */
.segments {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem 6px;
  margin-top: 1.25rem;
}

.segment {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 0.2rem;
  max-width: 100%;
}

.segment-label {
  min-height: 36px;
  max-width: 100%;
  padding: 0.35rem 0.7rem;
  border-radius: 999px;
  border: none;
  background: var(--surface-2);
  color: var(--text);
  font-family: inherit;
  font-size: 0.85rem;
  font-weight: 500;
  cursor: pointer;
  transition:
    transform 0.1s,
    background 0.12s,
    color 0.12s;
  touch-action: manipulation;
}

.segment-label:hover:not(:disabled) {
  background: var(--accent);
  color: #fff;
}

.segment-label:active {
  transform: scale(0.94);
}

.segment-label:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.segment-reason {
  max-width: 190px;
  padding-left: 0.2rem;
  font-size: 0.75rem;
  color: var(--text-muted);
  line-height: 1.35;
}

.paid-answer {
  margin-top: 0.75rem;
}

.entry-error {
  margin-top: 0.75rem;
  color: var(--error);
}

.entry-error .btn-inline {
  margin-top: 0.4rem;
}
</style>
