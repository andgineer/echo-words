import { ref, watch } from "vue";

export function useRecordings(entry) {
  const wordAudio = ref(null);
  const contextAudio = ref(null);
  // Which recording is sounding, so the two share one pair of controls and one progress
  // line: starting either one stops the other.
  const sounding = ref("");
  const progress = ref(0);

  function player(which) {
    return which === "word" ? wordAudio.value : contextAudio.value;
  }

  function toggleAudio(which) {
    const element = player(which);
    if (!element) return;
    if (sounding.value === which) {
      element.pause();
      return;
    }
    player(which === "word" ? "text" : "word")?.pause();
    element.currentTime = 0;
    void element.play?.()?.catch?.(() => {});
  }

  function started(which) {
    sounding.value = which;
  }

  function stopped(which) {
    if (sounding.value !== which) return;
    sounding.value = "";
    progress.value = 0;
  }

  function tick(which, event) {
    if (sounding.value !== which) return;
    const element = event.target;
    progress.value = element.duration ? (element.currentTime / element.duration) * 100 : 0;
  }

  // The recording is played the moment it arrives, if the card that owns it is still
  // the one on screen. Nothing is remembered and nothing is stored: a card opened again,
  // or restored by a reload, has no arrival to react to and waits for the button.
  watch(
    () => [entry().entry_id, entry().audio_url],
    ([id, url], [shownId, hadUrl]) => {
      if (!url || hadUrl || id !== shownId) return;
      void wordAudio.value?.play?.()?.catch?.(() => {});
    },
    { flush: "post" },
  );

  watch(
    () => entry().entry_id,
    () => {
      sounding.value = "";
      progress.value = 0;
    },
  );

  return { wordAudio, contextAudio, sounding, progress, toggleAudio, started, stopped, tick };
}
