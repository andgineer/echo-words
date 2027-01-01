<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { X } from "lucide-vue-next";
import { apiRequest } from "../api/_request.js";
import { applyReceipt, missedChoice, upsertEntry } from "../composables/useEntries.js";
import { useEventStream } from "../composables/useEventStream.js";
import { useLanguage } from "../composables/useLanguage.js";
import { useI18n } from "../i18n/index.js";
import { placeholder } from "../i18n/languageWording.js";
import {
  choicesInFlight,
  createRequestId,
  draft,
  enqueueWord,
  flushQueue,
  isRetryableWordError,
  preview,
  submitWord,
  unsaved,
  useResendQueue,
  withRequestId,
} from "../composables/useResendQueue.js";
import { ServerUnreachable } from "../composables/useServerReach.js";
import EntryCard from "../components/EntryCard.vue";
import LanguagePicker from "../components/LanguagePicker.vue";
import WordRail from "../components/WordRail.vue";

const { t } = useI18n();
const { languages, selected, loadLanguages } = useLanguage();
const {
  entries,
  recover,
  start: startEventStream,
  stop: stopEventStream,
} = useEventStream({ onMoved: followMoved });
const { queuedWords, refusedWords, dismissRefusal } = useResendQueue();

const emit = defineEmits(["navigate"]);

const hint = ref("");
const hintChecks = ref(false);
let hintQueued = false;
const busy = ref(false);
// Which entry each language is showing, so switching back to a language returns to
// the word it was left on rather than to its newest.
const selectedIds = ref({});
const direction = ref(1);
// The entry the reader has just taken off the rail, kept only long enough to offer
// it back. It is hidden rather than dropped so that "return" puts it where it was.
const removedId = ref("");

const railEntries = computed(() =>
  entries.value.filter((entry) => entry.lang === selected.value && !entry.hidden),
);

const selectedId = computed(() => {
  const wanted = selectedIds.value[selected.value];
  if (railEntries.value.some((entry) => entry.entry_id === wanted)) return wanted;
  return railEntries.value[0]?.entry_id || "";
});

const selectedEntry = computed(
  () => railEntries.value.find((entry) => entry.entry_id === selectedId.value) || null,
);

const waitingWords = computed(() => queuedWords.value.map((item) => item.body.word));

function waitingLine(words) {
  return t("add.waiting", { words: words.join(", ") });
}

function clearHint() {
  hint.value = "";
  hintChecks.value = false;
  hintQueued = false;
}

function pasteWord(event) {
  const text = event.clipboardData?.getData("text/plain");
  if (!text || !/[\r\n]/.test(text)) return;
  // A single-line input can discard line breaks before v-model ever sees them.
  event.preventDefault();
  // The editing command preserves native Undo and emits input for v-model.
  document.execCommand("insertText", false, text.replace(/\r\n|\r|\n/g, " "));
}

watch([draft, selected], clearHint);
watch(missedChoice, (entryId) => recover(entryId), { flush: "sync" });

// A hint that the word is saved for later is stale once no word is left waiting.
watch(
  () => queuedWords.value.length,
  (waiting) => {
    if (!waiting && hintQueued) clearHint();
  },
);

const QUEUED_HINTS = {
  offline: "add.queued",
  unreachable: "add.queuedNoAnswer",
  "no-answer": "add.queuedNoAnswer",
  "app-down": "add.queuedAppDown",
};

function queuedHint(error) {
  return error instanceof ServerUnreachable ? QUEUED_HINTS[error.kind] : "add.queuedServerError";
}

// A chip's word was never in the field, and a typed one may have been typed over since,
// so either is named in full: nothing else on the screen need hold it.
function unsavedHint(submittedWord) {
  return draft.value.trim() === submittedWord
    ? t("add.notSaved")
    : t("add.notSavedElsewhere", { word: submittedWord });
}

function showUnsaved({ body, checks }) {
  hint.value = unsavedHint(body.word);
  hintChecks.value = checks;
  hintQueued = false;
}

// The send may have been made on a words screen since left, so what it could not save is
// shown by whichever one is open.
watch(unsaved, (left) => left && showUnsaved(left), { immediate: true });

// Emptying the field is how the reader gives the word up.
watch(draft, (text) => {
  if (!text.trim()) unsaved.value = null;
});

async function refreshLanguages() {
  try {
    await loadLanguages();
  } catch (e) {
    hint.value = e.message;
  }
}

onMounted(() => {
  startEventStream();
  void refreshLanguages();
  window.addEventListener("online", refreshLanguages);
});

onUnmounted(() => {
  // The hint itself sends the reader to another screen, and nothing else holds the word.
  if (!unsaved.value) draft.value = "";
  stopEventStream();
  window.removeEventListener("online", refreshLanguages);
});

function pickLanguage(code) {
  if (code === selected.value) return;
  removedId.value = "";
  // The other language's card has no position relative to this one's, so it simply
  // comes in from the right.
  direction.value = 1;
  selected.value = code;
}

function selectEntry(entryId) {
  removedId.value = "";
  if (entryId === selectedId.value) return;
  const from = railEntries.value.findIndex((entry) => entry.entry_id === selectedId.value);
  const to = railEntries.value.findIndex((entry) => entry.entry_id === entryId);
  direction.value = to >= from ? 1 : -1;
  selectedIds.value = { ...selectedIds.value, [selected.value]: entryId };
}

function swipe(step) {
  const at = railEntries.value.findIndex((entry) => entry.entry_id === selectedId.value);
  const next = railEntries.value[at + step];
  if (next) selectEntry(next.entry_id);
}

function selectNewest(lang, entryId) {
  direction.value = 1;
  selectedIds.value = { ...selectedIds.value, [lang]: entryId };
}

// Input typed on the wrong tab is answered on its own, and a reader still looking at it
// goes there with it; one who has moved on to something else is left where they are.
// What the tab shows is asked, not what was picked on it: an entry is on screen before
// the reply to its own send has been read, and a re-sent one is never picked at all.
function followMoved({ entryId, from, to }) {
  if (selectedId.value === entryId) goWith(entryId, from, to);
}

function goWith(entryId, from, to) {
  if (selected.value !== from) return;
  if (!languages.value.some((item) => item.code === to)) return;
  selectNewest(to, entryId);
  selected.value = to;
}

async function submit() {
  if (busy.value || !draft.value.trim() || !selected.value) return;
  await sendWord(draft.value.trim(), { typed: true });
}

async function analyseSegment(entry, segment) {
  if (busy.value) return;
  // The unit belongs to the text it was found in, whatever the selector shows now.
  await sendWord(segment.label, {
    context: segment.context || "",
    shape: "unit",
    lang: entry.lang,
  });
}

async function chooseWord(entry, word) {
  if (busy.value) return;
  const choiceFrom = entry.entry_id;
  // Only another tap on this link belongs to the same request. A chip for
  // the same word can be an unrelated submission for a different sense.
  if (queuedWords.value.some((item) => item.choiceFrom === choiceFrom && item.body.word === word)) {
    return;
  }
  const pending = entries.value.find(
    (item) => item.choiceFrom === choiceFrom && item.word === word && item.status === "pending" && !item.hidden,
  );
  if (pending) {
    selectEntry(pending.entry_id);
    return;
  }
  // A remount can still await the original send. After a reload only the ID
  // survives, so a retry before either acknowledgement must reuse it.
  const requests = entry.choiceRequests ?? {};
  const resending = Object.hasOwn(requests, word);
  const requestId = resending ? requests[word] : createRequestId();
  if (choicesInFlight.has(requestId)) return;
  choicesInFlight.add(requestId);
  try {
    upsertEntry({ entry_id: choiceFrom, choiceRequests: { ...requests, [word]: requestId } });
    await sendWord(word, {
      shape: "unit",
      lang: entry.lang,
      lookupOnly: !!entry.lookup_only || !entry.word_choices?.includes(word),
      choiceFrom,
      requestId,
      resending,
    });
  } finally {
    choicesInFlight.delete(requestId);
  }
}

// A typed word storage had no room for goes out again as the same submission, because its
// first reply may only have been lost.
function typedSubmission(fields) {
  const left = unsaved.value?.body;
  const same = { ...fields, request_id: left?.request_id };
  return JSON.stringify(same) === JSON.stringify(left) ? left : withRequestId(fields);
}

function forgetUnsaved(body) {
  if (unsaved.value?.body.request_id === body.request_id) unsaved.value = null;
}

// The word is safe elsewhere; what the reader has typed since is theirs.
function clearField(body) {
  forgetUnsaved(body);
  if (draft.value.trim() === body.word) draft.value = "";
}

async function sendWord(
  submittedWord,
  {
    context = "",
    shape = null,
    lang = selected.value,
    lookupOnly = false,
    typed = false,
    choiceFrom = null,
    requestId = null,
    resending = false,
  } = {},
) {
  busy.value = true;
  clearHint();
  removedId.value = "";
  const fields = {
    word: submittedWord,
    lang,
    lookup_only: lookupOnly,
    ...(context ? { context } : {}),
    ...(shape ? { shape } : {}),
    ...(requestId ? { request_id: requestId } : {}),
  };
  const body = typed ? typedSubmission(fields) : withRequestId(fields);
  try {
    // Words saved during an outage go out first, so the cards keep the order they were
    // typed in; a server the first of them could not reach would not take this one.
    const stopped = await flushQueue();
    if (stopped instanceof ServerUnreachable) throw stopped;
    const accepted = await submitWord(body, (receipt) => {
      // What the entry holds is the submission as the server read it — the `?` shortcut
      // stripped and the wording normalized. Guessing it here would put the reader's
      // own typing in the rail and leave it there.
      applyReceipt({
        entry_id: receipt.entry_id,
        word: receipt.word,
        lang,
        language: languages.value.find((item) => item.code === lang)?.name || "",
        lookup_only: receipt.lookup_only,
        context,
        // Kept so a failed entry can be sent again as submitted: `shape` is what the
        // answer turned out to be, which a failed entry never has.
        ...(choiceFrom ? { choiceFrom, request_id: body.request_id } : {}),
        requested_shape: shape,
        requested_reverse: receipt.reverse ?? null,
      }, { resending });
    });
    selectNewest(lang, accepted.entry_id);
    // A move read before this reply found the tab still showing the word picked before
    // the send, so the reader was left behind and is taken along here.
    const landed = entries.value.find((entry) => entry.entry_id === accepted.entry_id)?.lang;
    if (landed && landed !== lang) goWith(accepted.entry_id, lang, landed);
    if (typed) clearField(body);
  } catch (e) {
    const checks = e instanceof ServerUnreachable && e.kind !== "offline";
    if (!isRetryableWordError(e)) {
      forgetUnsaved(body);
      hint.value = e.message;
    } else if (enqueueWord(body, choiceFrom)) {
      if (typed) clearField(body);
      await nextTick();
      hint.value = t(queuedHint(e));
      hintChecks.value = checks;
      hintQueued = true;
    } else if (typed) {
      // The field may have been emptied, or its screen left, while the word was on its way.
      // It is filled first, because a change of it clears the hint the next line brings.
      if (!draft.value.trim()) draft.value = submittedWord;
      unsaved.value = { body, checks };
    } else {
      showUnsaved({ body, checks });
    }
  } finally {
    busy.value = false;
  }
}

async function retry(entry) {
  if (busy.value) return;
  // The server stripped both shortcuts from what it handed back, so they are put back:
  // a failed `!word` is not a word of this tab, and a failed `?word` asked for no card.
  // An entry a lookup has renamed is the word found, however the page learned of it.
  const forced = entry.requested_reverse === "forced" && !entry.typed_word;
  await sendWord(forced ? `!${entry.word}` : entry.word, {
    context: entry.context || "",
    shape: entry.requested_shape ?? null,
    lang: entry.lang,
    lookupOnly: !!entry.lookup_only,
  });
}

// The tab's language refused the word, so it is asked again as a word of the target.
async function lookUpAsTarget(entry) {
  if (busy.value) return;
  await sendWord(`!${entry.word}`, { lang: entry.lang, lookupOnly: !!entry.lookup_only });
}

function removeEntry(entry) {
  upsertEntry({ entry_id: entry.entry_id, hidden: true });
  removedId.value = entry.entry_id;
}

function undoRemove() {
  const wanted = removedId.value;
  removedId.value = "";
  // The rail is capped, so a long session can have trimmed the entry away while the
  // offer stood. Re-adding it then would put a card with no answer on the screen.
  if (!entries.value.some((entry) => entry.entry_id === wanted)) return;
  upsertEntry({ entry_id: wanted, hidden: false });
  selectedIds.value = { ...selectedIds.value, [selected.value]: wanted };
}

// A control lives on a card, so its refusal belongs on that card and not over the
// rail: which entry a refused deletion or a spent daily cap is about is the answer.
async function entryAction(entry, action) {
  upsertEntry({ entry_id: entry.entry_id, control_error: null });
  try {
    await apiRequest(`/api/words/${entry.entry_id}/${action}`, { method: "POST" });
  } catch (e) {
    if (e.status === 410) upsertEntry({ entry_id: entry.entry_id, controls_expired: true });
    else upsertEntry({ entry_id: entry.entry_id, control_error: e.reason ?? e.message });
  }
}

// The paid call takes about ten seconds, so the card and the word's chip say it is
// running from the moment it is asked for rather than when the answer lands.
async function requestDetail(entry) {
  upsertEntry({
    entry_id: entry.entry_id,
    control_error: null,
    detail_error: null,
    detail_pending: true,
  });
  try {
    // The server forgets its entries on restart and the browser does not, so the
    // request carries what the article is about.
    const subject = entry.shape === "text" ? entry.word : entry.detail_word || entry.analysed_as || entry.word;
    const result = await apiRequest(`/api/words/${entry.entry_id}/detail`, {
      method: "POST",
      body: {
        lang: entry.lang,
        shape: entry.shape,
        word: subject,
        context: entry.context || "",
      },
    });
    if (result?.cached) {
      upsertEntry({
        entry_id: entry.entry_id,
        detail_html: result.detail_html,
        detail_pending: false,
      });
    }
  } catch (e) {
    upsertEntry({
      entry_id: entry.entry_id,
      detail_pending: false,
      ...(e.status === 410 ? { controls_expired: true } : { detail_error: e.reason ?? e.message }),
    });
  }
}
</script>

<template>
  <LanguagePicker
    :languages="languages"
    :selected="selected"
    @update:selected="pickLanguage"
    @edit="emit('navigate', 'languages')"
  />

  <section class="card">
    <input
      id="word"
      v-model="draft"
      type="text"
      autocomplete="off"
      autocapitalize="none"
      spellcheck="false"
      :placeholder="placeholder(selected)"
      @paste="pasteWord"
      @keyup.enter="submit"
    />

    <button class="btn btn-primary submit" :disabled="busy || !selected" @click="submit">
      {{ t("add.submit") }}
    </button>

    <p v-if="hint" class="hint">
      {{ hint }}
      <button
        v-if="hintChecks"
        class="btn-inline what-to-check"
        data-testid="what-to-check"
        @click="emit('navigate', 'status')"
      >
        {{ t("add.whatToCheck") }}
      </button>
    </p>
    <p
      v-if="queuedWords.length"
      class="waiting"
      data-testid="waiting-words"
      :title="waitingLine(waitingWords)"
    >
      {{ waitingLine(waitingWords.map(preview)) }}
    </p>
    <p
      v-for="(refused, index) in refusedWords"
      :key="index"
      class="refused"
      data-testid="refused-word"
    >
      <span
        class="refused-text"
        :title="t('add.refused', { word: refused.word, reason: refused.reason })"
      >
        {{ t("add.refused", { word: preview(refused.word), reason: refused.reason }) }}
      </span>
      <button
        class="btn-inline dismiss"
        :title="t('add.dismiss')"
        :aria-label="t('add.dismiss')"
        data-testid="dismiss-refusal"
        @click="dismissRefusal(index)"
      >
        <X :size="14" aria-hidden="true" />
      </button>
    </p>
  </section>

  <section class="switcher">
    <WordRail :entries="railEntries" :selected-id="selectedId" @select="selectEntry" />
    <div v-if="removedId" class="removed">
      <span class="removed-text">{{ t("add.removedFromFeed") }}</span>
      <button class="btn-inline undo-remove" @click="undoRemove">
        {{ t("add.undoRemove") }}
      </button>
    </div>
    <EntryCard
      v-else-if="selectedEntry"
      :entry="selectedEntry"
      :busy="busy"
      :direction="direction"
      @switch="entryAction(selectedEntry, 'switch')"
      @detail="requestDetail(selectedEntry)"
      @delete-card="entryAction(selectedEntry, 'delete-card')"
      @paid-answer="entryAction(selectedEntry, 'rebuild')"
      @retry="retry(selectedEntry)"
      @reverse="lookUpAsTarget(selectedEntry)"
      @choose="chooseWord(selectedEntry, $event)"
      @segment="analyseSegment(selectedEntry, $event)"
      @remove-entry="removeEntry(selectedEntry)"
      @swipe="swipe"
    />
    <p v-else class="empty">{{ t("add.empty") }}</p>
  </section>
</template>

<style scoped>
#word {
  margin-bottom: 1rem;
}

.hint {
  margin-top: 0.75rem;
  font-size: 0.85rem;
  color: var(--warning);
}

.waiting {
  margin-top: 0.75rem;
  font-size: 0.85rem;
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.refused {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin-top: 0.75rem;
  font-size: 0.85rem;
  color: var(--warning);
}

.refused-text {
  flex: 1 1 auto;
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.dismiss {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 32px;
  min-height: 32px;
  padding: 0;
}

.what-to-check {
  min-height: 32px;
  margin-left: 0.25rem;
  padding: 0 0.75rem;
  font-size: 0.8rem;
}

.switcher {
  margin-top: 1rem;
  margin-bottom: 1rem;
}

.removed {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  background: var(--surface);
  border-radius: var(--radius);
  padding: 0.9rem 1rem;
}

.removed-text {
  flex: 1 1 auto;
  font-size: 0.85rem;
  line-height: 1.4;
  color: var(--text-muted);
}

.undo-remove {
  flex: 0 0 auto;
  min-height: 32px;
  padding: 0 0.75rem;
  font-size: 0.8rem;
}

.empty {
  color: var(--text-muted);
  font-size: 0.85rem;
  text-align: center;
  padding: 1.5rem 0;
}
</style>
