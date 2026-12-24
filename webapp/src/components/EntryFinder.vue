<script setup>
import { computed, ref, watch } from "vue";
import { Search, X } from "lucide-vue-next";
import { isRunning } from "../composables/useEntries.js";
import { useI18n } from "../i18n/index.js";

const { t } = useI18n();

const props = defineProps({
  entries: { type: Array, default: () => [] },
  selectedId: { type: String, default: "" },
});
const emit = defineEmits(["select"]);

const opener = ref(null);
const dialog = ref(null);
const field = ref(null);
const list = ref(null);
const open = ref(false);
const query = ref("");

const needle = computed(() => fold(query.value.trim()));
const found = computed(() =>
  props.entries.filter((entry) => fold(entry.word || "").includes(needle.value)),
);

// Unicode does not decompose a stroke through a letter, unlike an accent above it.
const STROKED = { Đ: "D", Ł: "L", Ø: "O" };

function fold(text) {
  return text
    .normalize("NFD")
    .replace(/\p{Diacritic}/gu, "")
    .toUpperCase()
    .replace(/[ĐŁØ]/g, (letter) => STROKED[letter]);
}

watch(needle, () => {
  if (list.value) list.value.scrollTop = 0;
});

// iOS raises the keyboard only for a focus made inside the tap itself, so the field is
// always in the page and nothing here waits for a render.
function show() {
  query.value = "";
  open.value = true;
  dialog.value.showModal();
  field.value.focus();
}

function pick(entryId) {
  emit("select", entryId);
  dialog.value.close();
}

// Safari does not focus a tapped button, so the dialog has nothing to return focus to.
function closed() {
  open.value = false;
  opener.value?.focus();
}
</script>

<template>
  <button
    ref="opener"
    type="button"
    class="opener"
    :title="t('find.open')"
    :aria-label="t('find.open')"
    aria-haspopup="dialog"
    data-testid="find-open"
    @click="show"
  >
    <Search :size="16" aria-hidden="true" />
  </button>

  <dialog ref="dialog" class="finder" :aria-label="t('find.open')" @close="closed">
    <!-- v-model would hold the filter back until the keyboard stops composing the word. -->
    <div class="finder-bar">
      <input
        ref="field"
        :value="query"
        type="text"
        autocomplete="off"
        autocapitalize="none"
        spellcheck="false"
        :placeholder="t('find.placeholder')"
        :aria-label="t('find.placeholder')"
        data-testid="find-field"
        @input="query = $event.target.value"
      />
      <button
        type="button"
        class="finder-close"
        :title="t('find.close')"
        :aria-label="t('find.close')"
        data-testid="find-close"
        @click="dialog.close()"
      >
        <X :size="20" aria-hidden="true" />
      </button>
    </div>
    <!-- The on-screen keyboard covers the last rows without resizing the page. -->
    <ul
      v-if="open && found.length"
      ref="list"
      class="found"
      :class="{ filtered: needle }"
      @touchmove.passive="field.blur()"
    >
      <li v-for="entry in found" :key="entry.entry_id">
        <button
          type="button"
          class="found-row"
          :class="{ active: entry.entry_id === selectedId, running: isRunning(entry) }"
          :aria-current="entry.entry_id === selectedId ? 'true' : undefined"
          :data-testid="`found-${entry.entry_id}`"
          @click="pick(entry.entry_id)"
        >
          <span class="found-text">{{ entry.word }}</span>
        </button>
      </li>
    </ul>
    <p v-else-if="open" class="nothing" role="status">{{ t("find.nothing") }}</p>
  </dialog>
</template>

<style scoped>
.opener {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 32px;
  /* Centred on the chips beside it without making their row taller. */
  margin: -3px 0 5px;
  border: 1px solid var(--border-strong);
  border-radius: 999px;
  background: var(--field);
  color: var(--text-muted);
  cursor: pointer;
  touch-action: manipulation;
  /* Chromium leaves the tap's highlight fading on top of the list that just opened. */
  -webkit-tap-highlight-color: transparent;
}

.opener:active {
  color: var(--text);
  background: var(--field-deep);
}

.finder {
  position: fixed;
  inset: 0;
  width: 100%;
  height: 100%;
  max-width: none;
  max-height: none;
  border: none;
  padding: env(safe-area-inset-top) env(safe-area-inset-right) 0 env(safe-area-inset-left);
  background: var(--bg);
  color: var(--text);
}

.finder[open] {
  display: flex;
  flex-direction: column;
}

:global(html:has(dialog[open])) {
  overflow: hidden;
}

.finder-bar {
  flex: 0 0 auto;
  display: flex;
  gap: 0.5rem;
  padding: 0.5rem 0.75rem;
  border-bottom: 1px solid var(--border);
}

.finder-bar input {
  flex: 1 1 auto;
  min-width: 0;
  background: var(--surface);
}

.finder-close {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 44px;
  border: none;
  background: none;
  color: var(--text-muted);
  cursor: pointer;
  touch-action: manipulation;
}

.found {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-bottom: env(safe-area-inset-bottom);
  list-style: none;
}

.found-row {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  width: 100%;
  min-height: 38px;
  padding: 0.4rem 1rem;
  border: none;
  border-bottom: 1px solid var(--border);
  background: none;
  color: var(--text);
  font-family: inherit;
  font-size: 0.95rem;
  line-height: 1.35;
  text-align: left;
  cursor: pointer;
  touch-action: manipulation;
}

.found-row:active {
  background: var(--field-deep);
}

.found-row:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: -2px;
}

.found-row.active {
  background: color-mix(in srgb, var(--accent) 14%, transparent);
  box-shadow: inset 3px 0 var(--accent);
  font-weight: 600;
}

.found-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.filtered .found-text {
  white-space: normal;
  overflow-wrap: anywhere;
}

.found-row.running::after {
  content: "";
  flex: 0 0 auto;
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--accent);
  animation: pulse 1.1s ease-in-out infinite;
}

.nothing {
  padding: 1.5rem 1rem;
  font-size: 0.85rem;
  text-align: center;
  color: var(--text-muted);
}

@keyframes pulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.2;
  }
}
</style>
