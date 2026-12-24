import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { mount } from "@vue/test-utils";

import WordRail from "../src/components/WordRail.vue";
import { locale } from "../src/i18n/index.js";
import { EPIC, FEATURE, labelBehavior } from "./allure-taxonomy.js";

const SENTENCE = "Сутра идем на посао, а данас читам књигу код куће.";

function rail(entries, selectedId = "entry-1") {
  return mount(WordRail, { props: { entries, selectedId } });
}

beforeEach(async () => {
  await labelBehavior(EPIC.VOCABULARY_ANALYSIS, FEATURE.HISTORY, "Word rail");
  locale.value = "en";
});

describe("WordRail", () => {
  it("lists a chip per entry in the order given and marks the selected one", () => {
    const wrapper = rail(
      [
        { entry_id: "entry-2", word: "прозор", status: "done" },
        { entry_id: "entry-1", word: "кућа", status: "done" },
      ],
      "entry-1",
    );

    expect(wrapper.findAll(".chip").map((chip) => chip.text())).toEqual(["прозор", "кућа"]);
    expect(wrapper.get('[data-testid="chip-entry-1"]').classes()).toContain("active");
    expect(wrapper.get('[data-testid="chip-entry-2"]').classes()).not.toContain("active");
  });

  it("emits the entry a chip stands for when it is tapped", async () => {
    const wrapper = rail([
      { entry_id: "entry-1", word: "кућа", status: "done" },
      { entry_id: "entry-2", word: "прозор", status: "done" },
    ]);

    await wrapper.get('[data-testid="chip-entry-2"]').trigger("click");

    expect(wrapper.emitted("select")).toEqual([["entry-2"]]);
  });

  // The chip is bounded by CSS, not by cutting the text: the full sentence stays
  // readable through the tooltip and the rail keeps its place in the DOM.
  it("keeps a sentence chip's whole text while bounding its width", () => {
    const wrapper = rail([{ entry_id: "entry-1", word: SENTENCE, status: "done" }]);

    const chip = wrapper.get(".chip");
    expect(chip.text()).toBe(SENTENCE);
    expect(chip.attributes("title")).toBe(SENTENCE);
  });

  it("marks a pending entry and one whose paid call is running as live", () => {
    const wrapper = rail(
      [
        { entry_id: "entry-1", word: "кућа", status: "pending" },
        { entry_id: "entry-2", word: "прозор", status: "done", detail_pending: true },
        { entry_id: "entry-3", word: "радити", status: "done" },
      ],
      "entry-3",
    );

    expect(wrapper.get('[data-testid="chip-entry-1"]').classes()).toContain("running");
    expect(wrapper.get('[data-testid="chip-entry-2"]').classes()).toContain("running");
    expect(wrapper.get('[data-testid="chip-entry-3"]').classes()).not.toContain("running");
  });

  // A failed entry is finished, not running.
  it("leaves a failed entry's chip still", () => {
    const wrapper = rail([
      { entry_id: "entry-1", word: "кућа", status: "error", error: "analysis_failed" },
    ]);

    expect(wrapper.get(".chip").classes()).not.toContain("running");
  });

  it("renders no strip at all when the language has nothing yet", () => {
    const wrapper = rail([], "");

    expect(wrapper.find(".chips").exists()).toBe(false);
  });

  it("scrolls the selected chip towards the middle when the selection moves", async () => {
    const wrapper = rail(
      [
        { entry_id: "entry-1", word: "кућа", status: "done" },
        { entry_id: "entry-2", word: "прозор", status: "done" },
      ],
      "entry-1",
    );
    const strip = wrapper.get(".chips").element;
    const scrolled = [];
    strip.scrollTo = (options) => scrolled.push(options);
    Object.defineProperty(strip, "clientWidth", { configurable: true, value: 300 });
    const chip = wrapper.get('[data-testid="chip-entry-2"]').element;
    Object.defineProperty(chip, "offsetLeft", { configurable: true, value: 400 });
    Object.defineProperty(chip, "offsetWidth", { configurable: true, value: 80 });

    await wrapper.setProps({ selectedId: "entry-2" });
    await wrapper.vm.$nextTick();

    expect(scrolled).toEqual([{ left: 290, behavior: "smooth" }]);
  });
});

describe("searching the list", () => {
  const ENTRIES = [
    { entry_id: "entry-1", word: "kuća", status: "done" },
    { entry_id: "entry-2", word: "Das ist aber SCHÖN geworden.", status: "done" },
    { entry_id: "entry-3", word: "đak", status: "pending" },
    { entry_id: "entry-4", word: "кућа", status: "done", detail_pending: true },
  ];
  let wrapper;

  const words = () => wrapper.findAll(".found-row").map((row) => row.text());
  const dialog = () => wrapper.get("dialog").element;
  const opener = () => wrapper.get('[data-testid="find-open"]');
  const field = () => wrapper.get('[data-testid="find-field"]');

  async function openList(entries = ENTRIES, selectedId = "entry-1") {
    wrapper = mount(WordRail, { props: { entries, selectedId }, attachTo: document.body });
    await opener().trigger("click");
  }

  afterEach(() => wrapper.unmount());

  it("opens every entry in the strip's order with the field ready to type in", async () => {
    await openList();

    expect(opener().attributes("aria-label")).toBe("Search the list");
    expect(dialog().open).toBe(true);
    expect(document.activeElement).toBe(field().element);
    expect(words()).toEqual(ENTRIES.map((entry) => entry.word));
  });

  it.each([
    ["kuca", ["kuća"]],
    ["KUĆ", ["kuća"]],
    ["  schon ", ["Das ist aber SCHÖN geworden."]],
    ["dak", ["đak"]],
    ["кућ", ["кућа"]],
    ["   ", ENTRIES.map((entry) => entry.word)],
  ])("filters by %j", async (typed, expected) => {
    await openList();

    await field().setValue(typed);

    expect(words()).toEqual(expected);
  });

  // Android keyboards compose ordinary words, so no compositionend comes while typing.
  it("filters while the keyboard is still composing the word", async () => {
    await openList();

    await field().trigger("compositionstart");
    field().element.value = "kuc";
    await field().trigger("input");

    expect(words()).toEqual(["kuća"]);
    expect(field().element.value).toBe("kuc");
  });

  it("goes back to the top of the list when the filter changes", async () => {
    await openList();
    const list = wrapper.get(".found").element;
    list.scrollTop = 120;

    await field().setValue("k");

    expect(wrapper.get(".found").element).toBe(list);
    expect(list.scrollTop).toBe(0);
  });

  it("finds an unaccented word by an accented query", async () => {
    await openList([{ entry_id: "entry-1", word: "kuca", status: "done" }]);

    await field().setValue("kuća");

    expect(words()).toEqual(["kuca"]);
  });

  it("says so when nothing matches", async () => {
    await openList();

    await field().setValue("zzz");

    expect(words()).toEqual([]);
    expect(wrapper.get(".nothing").text()).toBe("Nothing in the list matches.");
  });

  it("selects the tapped entry, closes, and gives focus back to the button", async () => {
    await openList();

    await wrapper.get('[data-testid="found-entry-2"]').trigger("click");

    expect(wrapper.emitted("select")).toEqual([["entry-2"]]);
    expect(dialog().open).toBe(false);
    expect(document.activeElement).toBe(opener().element);
  });

  it("closes without touching the selection and opens unfiltered the next time", async () => {
    await openList();
    await field().setValue("kuca");

    await wrapper.get('[data-testid="find-close"]').trigger("click");

    expect(dialog().open).toBe(false);
    expect(wrapper.emitted("select")).toBeUndefined();

    await opener().trigger("click");

    expect(field().element.value).toBe("");
    expect(words()).toHaveLength(ENTRIES.length);
  });

  // On a phone the keyboard covers the last rows, and nothing else takes it away.
  it("lets go of the field when the list is dragged", async () => {
    await openList();

    await wrapper.get(".found").trigger("touchmove");

    expect(document.activeElement).not.toBe(field().element);
    expect(dialog().open).toBe(true);
  });

  it("marks the selected entry and the running ones", async () => {
    await openList();

    const marked = (name) =>
      wrapper
        .findAll(".found-row")
        .filter((row) => row.classes(name))
        .map((row) => row.text());
    expect(marked("active")).toEqual(["kuća"]);
    expect(wrapper.findAll('[aria-current="true"]').map((row) => row.text())).toEqual(["kuća"]);
    expect(marked("running")).toEqual(["đak", "кућа"]);
  });

  it("follows entries that arrive or are renamed while it is open and filtered", async () => {
    await openList();
    await field().setValue("kuc");

    await wrapper.setProps({
      entries: [
        { entry_id: "entry-5", word: "kućica", status: "pending" },
        ...ENTRIES.slice(0, 3),
        { ...ENTRIES[3], word: "iza kuće" },
      ],
    });

    expect(words()).toEqual(["kućica", "kuća", "iza kuće"]);
  });
});
