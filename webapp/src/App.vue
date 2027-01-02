<script setup>
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useI18n } from "./i18n/index.js";
import { apiRequest } from "./api/_request.js";
import { flushQueue, resendWhileWaiting } from "./composables/useResendQueue.js";
import { serverReach } from "./composables/useServerReach.js";
import { refreshReferences } from "./composables/useLanguage.js";
import HeaderNav from "./components/HeaderNav.vue";
import AddView from "./views/AddView.vue";
import LanguageDetailView from "./views/LanguageDetailView.vue";
import LanguagesView from "./views/LanguagesView.vue";
import StatsView from "./views/StatsView.vue";
import StatusView from "./views/StatusView.vue";

const APP_VERSION = typeof __APP_VERSION__ !== "undefined" ? __APP_VERSION__ : "dev";
const [RELEASE, COMMIT] = `v${APP_VERSION}`.split(/(?=\+)/);

const TABS = ["add", "stats", "status"];
const HEALTH_TIMEOUT_MS = 10_000;

const { t, locale, locales } = useI18n();
const view = ref("add");
const editing = ref("");

// The editor is reached from the words screen, not from the navigation: the three
// tabs stay as they are, and both of its screens belong to the words tab.
const tab = computed(() => (TABS.includes(view.value) ? view.value : "add"));

function openLanguage(code) {
  editing.value = code;
  view.value = "language";
}

// A recorded failure would otherwise outlive the outage until the next word is sent:
// opening the app with nothing queued and a fresh cache asks the server nothing.
function recheckServer() {
  if (!serverReach.value.failure) return;
  void apiRequest("/api/health", { timeoutMs: HEALTH_TIMEOUT_MS }).catch(() => {});
}

const visible = ref(document.visibilityState === "visible");

function retryQueuedWords() {
  recheckServer();
  void flushQueue();
  void refreshReferences();
}

// A home-screen app is mostly returned to rather than opened, and the phone may never
// have gone offline while the server was out of reach.
function followVisibility() {
  visible.value = document.visibilityState === "visible";
  if (visible.value) retryQueuedWords();
}

resendWhileWaiting(visible);

onMounted(() => {
  retryQueuedWords();
  window.addEventListener("online", retryQueuedWords);
  document.addEventListener("visibilitychange", followVisibility);
});

onUnmounted(() => {
  window.removeEventListener("online", retryQueuedWords);
  document.removeEventListener("visibilitychange", followVisibility);
});
</script>

<template>
  <header class="app-header">
    <h1>
      echo-words
      <span class="header-version">{{ RELEASE }}<small v-if="COMMIT">{{ COMMIT }}</small></span>
    </h1>
    <div class="header-controls">
      <HeaderNav :view="tab" @update:view="view = $event" />
      <select v-model="locale" class="locale" :aria-label="t('nav.locale')">
        <option v-for="item in locales" :key="item.code" :value="item.code">
          {{ item.label }}
        </option>
      </select>
    </div>
  </header>
  <main class="app-main">
    <AddView v-if="view === 'add'" @navigate="view = $event" />
    <StatsView v-else-if="view === 'stats'" />
    <StatusView v-else-if="view === 'status'" />
    <LanguagesView v-else-if="view === 'languages'" @back="view = 'add'" @open="openLanguage" />
    <LanguageDetailView
      v-else
      :code="editing"
      @back="view = 'languages'"
      @done="view = 'languages'"
    />
  </main>
</template>

<style scoped>
.app-header {
  background: var(--surface);
  padding: 0.75rem 1rem;
  border-bottom: 1px solid var(--border);
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  justify-content: space-between;
  align-items: center;
}

.header-controls {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}

.app-header h1 {
  font-size: 1.1rem;
  font-weight: 600;
  letter-spacing: 0.02em;
  white-space: nowrap;
}

.header-version {
  font-size: 0.7rem;
  font-weight: 400;
  letter-spacing: 0;
  color: var(--text-muted);
  margin-left: 0.35rem;
}

/* The commit of an unreleased build takes its own line: beside the name it pushes
   the controls down on a phone. */
.header-version small {
  display: block;
  font-size: 0.6rem;
}

.locale {
  width: auto;
  font-size: 0.7rem;
  color: var(--text-muted);
  border-color: var(--surface-2);
  border-radius: 6px;
  padding: 0.15rem 1.4rem 0.15rem 0.4rem;
  background-position: right 0.35rem center;
}

.app-main {
  flex: 1;
  padding: 1rem;
  max-width: 640px;
  width: 100%;
  margin: 0 auto;
}
</style>
