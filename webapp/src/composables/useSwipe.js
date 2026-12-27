import { computed, onMounted, ref, watch } from "vue";

const SWIPE_THRESHOLD = 55;
const ARRIVAL_OFFSET = 44;
const FADE_TRAVEL = 420;

export function useSwipe({ shownId, direction, onSwipe }) {
  const dragX = ref(0);
  const dragging = ref(false);
  let startX = 0;
  let held = false;

  watch(shownId, arrive);
  // The card is mounted afresh whenever the language it belongs to had nothing to show
  // a moment ago, and that switch is a switch like any other.
  onMounted(arrive);

  // A tap that silently swaps the text reads as nothing having happened, so every
  // switch is a movement: the card is placed to one side without a transition, then
  // released into the settle the drag itself uses.
  function arrive() {
    dragging.value = true;
    dragX.value = direction() >= 0 ? ARRIVAL_OFFSET : -ARRIVAL_OFFSET;
    const settle = () => {
      dragging.value = false;
      dragX.value = 0;
    };
    // Two frames so the offset is painted before it is released. The timer is the
    // fallback: a hidden tab throttles rAF, and a card left 44px off-centre until
    // the tab comes back would be worse than skipping the animation.
    if (typeof requestAnimationFrame === "function") {
      requestAnimationFrame(() => requestAnimationFrame(settle));
    }
    setTimeout(settle, 60);
  }

  // `setPointerCapture` is deliberately not called: in Chrome it lands the click on
  // the capturing element and eats every tap on the buttons inside the card.
  // A press on the text belongs to selection, itself a sideways drag: no engine is
  // trusted to report when a long press turns into one.
  function onPointerDown(event) {
    if (event.target.closest("button, a, audio, input, textarea, select, .selectable")) return;
    startX = event.clientX;
    held = true;
    dragging.value = true;
    dragX.value = 0;
  }

  function onPointerMove(event) {
    if (!held) return;
    dragX.value = event.clientX - startX;
  }

  function onPointerUp() {
    if (!held) return;
    const shift = release();
    if (shift <= -SWIPE_THRESHOLD) onSwipe(1);
    else if (shift >= SWIPE_THRESHOLD) onSwipe(-1);
  }

  // `touch-action: pan-y` hands a mostly-vertical drag to the page, and the browser
  // says so by cancelling the gesture. Committing its sideways part would switch the
  // card under a reader who was only scrolling.
  function onPointerCancel() {
    if (held) release();
  }

  function release() {
    held = false;
    const shift = dragX.value;
    dragging.value = false;
    dragX.value = 0;
    return shift;
  }

  const deckStyle = computed(() => ({
    transform: `translateX(${dragX.value}px)`,
    opacity: String(1 - Math.min(Math.abs(dragX.value) / FADE_TRAVEL, 0.4)),
  }));

  return { dragging, deckStyle, onPointerDown, onPointerMove, onPointerUp, onPointerCancel };
}
