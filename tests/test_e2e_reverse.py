"""A word typed in the target language, driven through a real browser.

What the reader is left looking at while the reverse lookup runs, once it has found
its word, when the tab's language refuses a word that may be the target's, and when
no model answers — each held at a gate, so the provisional state is asserted and not
raced.
"""

import asyncio
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from e2e_app import Gate, answer, live_app, wait_for_server_entry
from fakes import DictionarySource, FakeDirectClient, FakeHandle
from llmbroker import LLMTimeoutError
from playwright.sync_api import Page, expect

from echo_words.anki_store import AnkiStore
from echo_words.config import Settings
from echo_words.dictionary import Dictionary
from echo_words.language_catalog import BY_CODE
from echo_words.languages import load_languages
from echo_words.speller import Speller, prepare_dictionaries

pytestmark = pytest.mark.e2e

RAIL = '[role="tablist"][aria-label="Analysed words"] [role="tab"]'
REFUSED = '{"used": false, "where": ""}'
VOUCHED = '{"used": true, "where": "everyday"}'
TABLE = ("table", "The book is on the table.")
DESK = ("desk", "She works at her desk.")
GRAD = ("grad", "Ovo je lep grad.")


def reverse_words(*equivalents: tuple[str, str], read_as: str) -> str:
    return json.dumps(
        {
            "verdict": "word",
            "read_as": read_as,
            "equivalents": [
                {"word": word, "example": sentence, "form": word} for word, sentence in equivalents
            ],
        },
        ensure_ascii=False,
    )


def article(
    text: str,
    word: str,
    sentence: str = "",
    citation: str = "",
    **fields: str,
) -> str:
    """The tab's answer about a word: for one met in a sentence, with what the prompt
    asks about that sentence; for typed input, with the language it names."""
    payload = json.loads(answer("", word, citation=citation).split("===CARD===", 1)[1])
    if sentence:
        payload.update(context_sense=0, context_translation="Перевод.", context_surface=word)
    payload.update(fields)
    return f"{text}===CARD==={json.dumps(payload, ensure_ascii=False)}"


def type_word(page: Page, word: str) -> None:
    page.locator("#word").fill(word)
    page.get_by_role("button", name="Analyse").click()


def in_russian(page: Page) -> None:
    page.add_init_script("localStorage.setItem('echo-words.locale', 'ru')")


def test_a_target_word_is_translated_first_and_then_becomes_the_entry_for_its_word(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cyrillic on the English tab is nothing English could be, so it is looked up in
    reverse with no shortcut. While that call runs the page says what it is doing; once
    it lands the entry is the one for «table», headed by what was typed."""
    gate = Gate()
    handles = [
        FakeHandle([reverse_words(TABLE, DESK, read_as="стол")], hold=gate.wait),
        FakeHandle([article("<b>table</b> — стол", "table", TABLE[1])]),
    ]
    with live_app(settings, monkeypatch, handles=handles) as app:
        page.goto(app.url)
        expect(page.locator("#word")).to_have_attribute("placeholder", "Russian or English")
        type_word(page, "стол")

        expect(page.locator(".working.pending")).to_have_text("Translating «стол» into English…")
        expect(page.locator(".entry-title")).to_have_text("стол")

        gate.open()

        expect(page.locator(".entry-title")).to_have_text("стол → table")
        expect(page.locator(RAIL)).to_have_text(["table"])
        expect(page.locator(".entry-text")).to_contain_text("table — стол")
        expect(page.locator(".segment-label")).to_have_text(["desk"])
        expect(page.locator(".delete-card")).to_be_visible()
        assert 'Wording: "стол"' in app.broker.stream_calls[0]["prompt"]


def test_a_word_the_tab_refuses_is_offered_the_target_reading_with_one_tap(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Serbian and Russian share Cyrillic, so «город» on the Serbian tab is answered as
    Serbian first. When the judgement refuses it, the page offers the Russian reading,
    and the tap sends the same word with its shortcut."""
    in_russian(page)
    handles = [
        FakeHandle(
            [article("<b>город</b>", "город", submission="город", submission_language="sr")]
        ),
        FakeHandle([reverse_words(GRAD, read_as="город")]),
        FakeHandle([article("<b>grad</b> — город", "grad", GRAD[1])]),
    ]
    with live_app(
        settings,
        monkeypatch,
        handles=handles,
        attestations=[REFUSED, VOUCHED],
    ) as app:
        page.goto(app.url)
        page.get_by_test_id("lang-sr").click()
        expect(page.locator("#word")).to_have_attribute("placeholder", "Текст или !русский текст")
        page.locator("#word").fill("город")
        page.get_by_role("button", name="Разобрать").click()

        offer = page.locator(".reverse-offer")
        expect(offer).to_have_text("Искать как русское слово")
        expect(page.locator(".entry-text")).to_have_count(0)

        with page.expect_request("**/api/words") as sent:
            offer.click()

        assert sent.value.post_data_json["word"] == "!город"
        expect(page.locator(".entry-title")).to_have_text("город → grad")
        expect(page.locator(".entry-text")).to_contain_text("grad — город")
        expect(page.locator(".chips .chip")).to_have_text(["grad", "город"])


def test_a_lookup_no_model_answers_says_so_and_its_retry_keeps_the_shortcut(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without its `!` the retried word would be read as Serbian, which is the one
    reading the reader has already said it is not."""
    handles = [
        FakeHandle(["neither model"]),
        FakeHandle([reverse_words(GRAD, read_as="город")]),
        FakeHandle([article("<b>grad</b> — город", "grad", GRAD[1])]),
    ]
    with live_app(
        settings,
        monkeypatch,
        handles=handles,
        client=FakeDirectClient(["wrote a lookup"]),
    ) as app:
        page.goto(app.url)
        page.get_by_test_id("lang-sr").click()
        type_word(page, "!город")

        expect(page.locator(".error-text")).to_have_text("Could not get the analysis.")
        expect(page.locator(".entry-title")).to_have_text("город")
        # The paid model was asked without the reader being asked: nothing was on the page.
        assert len(app.broker.direct_calls) == 1

        with page.expect_request("**/api/words") as sent:
            page.locator(".entry-error .retry").click()

        assert sent.value.post_data_json["word"] == "!город"
        expect(page.locator(".entry-title")).to_have_text("город → grad")


def test_input_typed_on_the_wrong_tab_takes_the_reader_to_its_own_tab(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """German typed on the English tab is answered by the English tab's rules first,
    because nothing but that answer says what language it is in. The entry then moves
    to the German tab, and the reader looking at it goes there with it."""
    gate = Gate()
    typed_on_english = article(
        "<b>the English tab's answer</b>",
        "Haus",
        submission="Haus",
        submission_language="de",
    )
    handles = [
        FakeHandle([typed_on_english], hold=gate.wait),
        FakeHandle([article("<b>Haus</b> — дом", "Haus", citation="das Haus")]),
    ]
    with live_app(settings, monkeypatch, handles=handles) as app:
        page.goto(app.url)
        type_word(page, "Haus")
        expect(page.get_by_test_id("lang-en")).to_have_class(re.compile(r"\bactive\b"))
        expect(page.locator(".entry-text")).to_contain_text("the English tab's answer")

        gate.open()

        expect(page.get_by_test_id("lang-de")).to_have_class(re.compile(r"\bactive\b"))
        expect(page.locator(".entry-text")).to_contain_text("Haus — дом")
        expect(page.locator(".entry-text")).not_to_contain_text("the English tab's answer")
        expect(page.locator(".chips .chip")).to_have_text(["Haus"])
        expect(page.locator(".delete-card")).to_be_visible()

        # Nothing of it is left behind on the tab it was typed on.
        page.get_by_test_id("lang-en").click()
        expect(page.locator(".chips .chip")).to_have_count(0)


def test_a_move_made_while_the_reader_was_on_another_screen_takes_them_along(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The move is told by an event, and the page stops listening when the reader leaves
    the screen. Back on it the entry is on another tab, and a reader left on the one it
    was typed on would find their word gone and nothing in its place."""
    gate = Gate()
    typed_on_english = article(
        "<b>the English tab's answer</b>",
        "Haus",
        submission="Haus",
        submission_language="de",
    )
    handles = [
        FakeHandle([typed_on_english], hold=gate.wait),
        FakeHandle([article("<b>Haus</b> — дом", "Haus", citation="das Haus")]),
    ]
    with live_app(settings, monkeypatch, handles=handles) as app:
        page.goto(app.url)
        type_word(page, "Haus")
        expect(page.locator(".entry-text")).to_contain_text("the English tab's answer")

        page.get_by_test_id("nav-status").click()
        expect(page.locator("#word")).to_have_count(0)
        gate.open()
        # Everything about the move went out to a page that was not listening.
        wait_for_server_entry(
            page,
            app.url,
            lambda entry: (entry["lang"], entry["status"]) == ("de", "done"),
        )
        page.get_by_test_id("nav-add").click()

        expect(page.get_by_test_id("lang-de")).to_have_class(re.compile(r"\bactive\b"))
        expect(page.locator(".entry-text")).to_contain_text("Haus — дом")


def test_input_in_a_language_no_tab_teaches_is_headed_as_a_translation(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nobody here is learning French, so the answer stays as written under a heading
    that says what it is: no card, and no refusal for a word English rightly lacks."""
    french = article(
        "<b>chaussure</b> — ботинок",
        "chaussure",
        submission="chaussure",
        submission_language="fr",
    )
    with live_app(
        settings,
        monkeypatch,
        handles=[FakeHandle([french])],
        attestation=REFUSED,
    ) as app:
        page.goto(app.url)
        type_word(page, "chaussure")

        expect(page.locator(".notice-text")).to_have_text("Translated from French")
        expect(page.locator(".entry-text")).to_contain_text("chaussure — ботинок")
        expect(page.locator(".delete-card")).to_have_count(0)
        expect(page.locator(".segment-label")).to_have_count(0)
        expect(page.locator(".reverse-offer")).to_have_count(0)


def _directory_tabs(path: Path) -> list[str]:
    """Tabs for the languages whose names are the longest the hint can be asked to
    carry, in either interface language, and the three whose names do not decline."""
    longest_russian = sorted(BY_CODE.values(), key=lambda entry: -len(entry.russian))[:4]
    longest_english = sorted(BY_CODE.values(), key=lambda entry: -len(entry.english))[:4]
    chosen = {entry.code: entry for entry in (*longest_russian, *longest_english)}
    for code in ("en", "de", "sr", "af", "eo", "sw"):
        chosen[code] = BY_CODE[code]
    path.write_text(
        "".join(
            f'[languages.{entry.code}]\nname = "{entry.name}"\n'
            f'deck = "{entry.deck}"\nscript = "{entry.script}"\n\n'
            for entry in chosen.values()
        ),
        encoding="utf-8",
    )
    return list(chosen)


FITS = """
(input) => {
  const style = getComputedStyle(input);
  const room =
    input.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
  const pen = document.createElement("canvas").getContext("2d");
  pen.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
  return { room, width: pen.measureText(input.placeholder).width, hint: input.placeholder };
}
"""


@pytest.mark.parametrize("interface", ["ru", "en"])
def test_the_input_hint_fits_a_phone_for_the_longest_language_names(
    each_engine_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    interface: str,
) -> None:
    """The hint is the only instruction the field has, and a clipped one loses the
    shortcut or the second language. Measured in the field's own font at 360 px."""
    page = each_engine_page
    page.set_viewport_size({"width": 360, "height": 740})
    page.add_init_script(f"localStorage.setItem('echo-words.locale', '{interface}')")
    tabs = _directory_tabs(tmp_path / "many.toml")
    wide = settings.model_copy(update={"languages_config": tmp_path / "many.toml"})
    with live_app(wide, monkeypatch) as app:
        page.goto(app.url)
        field = page.locator("#word")
        expect(field).not_to_have_attribute("placeholder", "")
        measured = []
        for code in tabs:
            page.get_by_test_id(f"lang-{code}").click()
            measured.append(field.evaluate(FITS))

    assert len({item["hint"] for item in measured}) > len(tabs) // 2
    clipped = [item for item in measured if item["width"] > item["room"]]
    assert clipped == []


@pytest.mark.parametrize(
    ("submitted", "alternatives", "lookup"),
    [
        ("мозда", ["можда", "мода"], False),
        ("sveštanik", ["sveštenik"], True),
    ],
)
def test_dictionary_choice_is_an_independent_unit_even_after_a_missed_refusal(
    page, settings, monkeypatch, submitted, alternatives, lookup
):
    gate = Gate()
    calls = []
    writes = []
    add = AnkiStore.add_note

    async def track_add(self, note, deck, audio_path):
        writes.append((note.word, deck))
        return await add(self, note, deck, audio_path)

    async def choices(word, language):
        calls.append((word, language.code))
        await gate.wait()
        return alternatives

    monkeypatch.setattr(AnkiStore, "add_note", track_add)
    chosen = alternatives[0]
    handles = [
        FakeHandle(
            [article("must stay hidden", submitted, submission=submitted, submission_language="sr")]
        ),
        FakeHandle([answer("the selected word", chosen)]),
    ]
    with live_app(
        settings, monkeypatch, choices=choices, handles=handles, attestations=[REFUSED, VOUCHED]
    ) as app:
        page.goto(app.url)
        page.get_by_test_id("lang-sr").click()
        type_word(page, ("?" if lookup else "") + submitted)
        expect(page.locator(".working.pending")).to_be_visible()
        expect(page.locator(".entry-text")).to_have_count(0)
        expect(page.locator(".choice")).to_have_count(0)
        page.get_by_test_id("nav-status").click()
        expect(page.locator("#word")).to_have_count(0)
        gate.open()
        wait_for_server_entry(page, app.url, lambda entry: entry["status"] == "done")
        page.get_by_test_id("nav-add").click()
        page.get_by_test_id("lang-sr").click()
        expect(page.locator(".choice")).to_have_text(alternatives)
        expect(page.locator(".entry-text, .correction, audio, .delete-card")).to_have_count(0)
        expect(page.locator(".reverse-offer")).to_have_count(0 if lookup else 1)
        assert not writes

        page.reload()
        page.get_by_test_id("lang-sr").click()
        page.locator(".remove-entry").click()
        expect(page.locator(".choice")).to_have_count(0)
        page.locator(".undo-remove").click()
        expect(page.locator(".choice")).to_have_text(alternatives)
        page.locator("#word").fill("keep this draft")
        with page.expect_request("**/api/words") as sent:
            page.get_by_role("button", name=chosen, exact=True).press("Enter")
        body = sent.value.post_data_json
        assert (body["word"], body["lang"], body["lookup_only"], body["shape"]) == (
            chosen,
            "sr",
            lookup,
            "unit",
        )
        page.get_by_test_id("lang-de").click()
        wait_for_server_entry(page, app.url, lambda entry: entry["status"] == "done")
        expect(page.locator(".entry-title")).to_have_count(0)
        page.get_by_test_id("lang-sr").click()
        expect(page.locator("#word")).to_have_value("keep this draft")
        expect(page.locator(".entry-text")).to_have_text("the selected word")
        expect(page.locator(RAIL)).to_have_text([chosen, submitted])
        assert writes == ([] if lookup else [(chosen, "Serbian::Vocabulary")])
        if not lookup:
            page.locator(".delete-card").click()
            page.locator(".confirm-yes").click()
            expect(page.locator(".delete-card")).to_have_count(0)
        page.get_by_role("tab", name=submitted, exact=True).click()
        expect(page.locator(".choice")).to_have_text(alternatives)
        assert calls == [(submitted, "sr")]


def test_a_choice_after_server_expiry_can_be_refused_without_recursive_search(
    page,
    settings,
    monkeypatch,
    recorded_imperatives,
):
    key = "imperative-de-waehl-capital"
    calls = []

    async def choices(word, language):
        calls.append((word, language.code))
        return ["wählen"]

    with live_app(
        settings,
        monkeypatch,
        choices=choices,
        handles=[FakeHandle([recorded_imperatives[key]["answer"]])],
        attestation=recorded_imperatives[f"attestation-{key}"]["answer"],
    ) as first:
        page.goto(first.url)
        page.get_by_test_id("lang-de").click()
        type_word(page, "Wähl")
        expect(page.locator(".choice")).to_have_text("wählen")
        expect(page.locator(".entry-text, .delete-card")).to_have_count(0)
    port = urlsplit(first.url).port

    with live_app(
        settings,
        monkeypatch,
        port=port,
        choices=choices,
        handles=[FakeHandle([answer("must stay hidden", "wählen")])],
        attestation=REFUSED,
    ) as second:
        page.reload()
        page.get_by_test_id("lang-de").click()
        page.locator(".choice").evaluate("(button) => { button.click(); button.click(); }")
        expect(page.locator(".entry-title")).to_have_text("wählen")
        expect(page.locator(".notice-text")).to_contain_text("No card was made")
        expect(page.locator(".entry-text, .choice, .delete-card")).to_have_count(0)
        assert len(second.broker.attestation_calls) == 1
        assert len(page.request.get(f"{second.url}/api/words/recent").json()) == 1
        assert calls == [("Wähl", "de")]
        page.get_by_role("tab", name="Wähl", exact=True).click()
        expect(page.locator(".choice")).to_have_text("wählen")


@pytest.mark.parametrize("reload_page", [False, True])
def test_reopening_words_before_a_choice_receipt_keeps_one_pending_selection(
    page, settings, monkeypatch, reload_page
):
    gate = Gate()

    async def choices(word, language):
        return ["Straße"]

    with live_app(
        settings,
        monkeypatch,
        choices=choices,
        handles=[
            FakeHandle([answer("refused", "Strase")]),
            FakeHandle([answer("first selection", "Straße")], hold=gate.wait, hold_before=0),
            FakeHandle([answer("second selection", "Straße")]),
        ],
        attestations=[REFUSED, VOUCHED, VOUCHED],
    ) as app:
        page.goto(app.url)
        page.get_by_test_id("lang-de").click()
        type_word(page, "Strase")
        choice = page.get_by_role("button", name="Straße", exact=True)
        expect(choice).to_be_visible()
        hold_receipt(page)
        sent = []

        def record_submission(request):
            if request.url == f"{app.url}/api/words" and request.method == "POST":
                sent.append(request.post_data_json)

        page.on("request", record_submission)
        try:
            choice.click()
            page.wait_for_function("!!window.releaseReceipt")
            expect(page.locator(RAIL)).to_have_text(["Straße", "Strase"])
            if reload_page:
                page.reload()
            else:
                page.get_by_test_id("nav-status").click()
                page.get_by_test_id("nav-add").click()
            page.get_by_test_id("lang-de").click()
            page.get_by_role("tab", name="Strase", exact=True).click()
            choice.click()
            expect(page.locator(".entry-title")).to_have_text("Straße")
            expect(page.locator(".working.pending")).to_be_visible()
            expect(page.locator(".submit")).to_be_enabled()
            assert len(sent) == 1
        finally:
            page.evaluate("window.releaseReceipt?.()")
            gate.open()
        expect(page.locator(".entry-text")).to_have_text("first selection")
        expect(page.locator(".delete-card")).to_be_visible()
        page.get_by_role("tab", name="Strase", exact=True).click()
        choice.click()
        expect(page.locator(".entry-text")).to_have_text("second selection")
        expect(page.locator(RAIL)).to_have_text(["Straße", "Straße", "Strase"])
        assert len(sent) == 2
        assert sent[0]["request_id"] != sent[1]["request_id"]


def hold_receipt(page: Page, *, before_send: bool = False) -> None:
    page.evaluate(
        """beforeSend => {
        const send = window.fetch;
        window.fetch = async (...args) => {
            if (args[0] !== "/api/words" || window.releaseReceipt) return send(...args);
            if (beforeSend) await new Promise(resolve => { window.releaseSend = resolve; });
            const response = await send(...args);
            await new Promise(resolve => { window.releaseReceipt = resolve; });
            return response;
        };
    }""",
        before_send,
    )


def observe_stream(page: Page) -> None:
    page.add_init_script("""window.EventSource = class extends EventSource {
        constructor(...args) {
            super(...args);
            this.addEventListener('open', () => { window.streamOpen = true; });
        }
    };""")


@pytest.mark.parametrize("queued", [False, True])
def test_resending_a_choice_after_missing_both_receipt_and_events_recovers_its_answer(
    page, settings, monkeypatch, queued
):
    async def choices(word, language):
        return ["Straße"]

    with live_app(
        settings,
        monkeypatch,
        choices=choices,
        handles=[
            FakeHandle([answer("refused", "Strase")]),
            FakeHandle([answer("the selected word", "Straße")]),
        ],
        attestations=[REFUSED, VOUCHED],
    ) as app:
        page.goto(app.url)
        page.get_by_test_id("lang-de").click()
        type_word(page, "Strase")
        choice = page.get_by_role("button", name="Straße", exact=True)
        expect(choice).to_be_visible()
        hold_receipt(page, before_send=True)
        choice.click()
        page.wait_for_function("!!window.releaseSend")
        page.get_by_test_id("nav-status").click()
        expect(page.locator("#word")).to_have_count(0)
        with page.expect_request("**/api/words") as first:
            page.evaluate("window.releaseSend()")
        page.wait_for_function("!!window.releaseReceipt")
        wait_for_server_entry(
            page, app.url, lambda entry: entry["word"] == "Straße" and entry["action"] == "added"
        )

        # A receipt in flight when the stream opens is already recovered on open.
        observe_stream(page)
        page.reload()
        page.get_by_test_id("lang-de").click()
        page.wait_for_function("window.streamOpen")
        expect(page.locator(RAIL)).to_have_text(["Strase"])
        if queued:
            page.evaluate("""() => {
                const send = window.fetch;
                window.fetch = (...args) => {
                    if (args[0] !== "/api/words") return send(...args);
                    window.fetch = send;
                    return Promise.reject(new TypeError("offline"));
                };
            }""")
            choice.click()
            expect(page.get_by_test_id("waiting-words")).to_be_visible()
        with page.expect_request("**/api/words") as retried:
            if queued:
                page.evaluate("window.dispatchEvent(new Event('online'))")
            else:
                choice.click()
        assert retried.value.post_data_json == first.value.post_data_json
        expect(page.locator(RAIL)).to_have_text(["Straße", "Strase"])
        page.get_by_role("tab", name="Straße", exact=True).click()
        expect(page.locator(".entry-text")).to_have_text("the selected word")
        expect(page.locator(".delete-card")).to_be_visible()
        assert len(page.request.get(f"{app.url}/api/words/recent").json()) == 2


def test_choice_retries_remain_units_when_only_the_stream_acknowledges_them(
    page, settings, monkeypatch
):
    calls = []

    async def choices(word, language):
        calls.append(word)
        return ["Straße"]

    failed = [
        FakeHandle([answer("failed", "Straße")], error=LLMTimeoutError("timed out"))
        for _ in range(2)
    ]
    with live_app(
        settings.model_copy(update={"api_model": ""}),
        monkeypatch,
        choices=choices,
        handles=[
            FakeHandle([answer("refused", "Strase")]),
            *failed,
            FakeHandle([answer("selected", "Straße")]),
        ],
        attestations=[REFUSED, VOUCHED, VOUCHED, REFUSED],
    ) as app:
        page.goto(app.url)
        page.get_by_test_id("lang-de").click()
        type_word(page, "Strase")
        observe_stream(page)
        button = page.get_by_role("button", name="Straße", exact=True)
        for count in (1, 2):
            expect(button).to_be_enabled()
            hold_receipt(page)
            with page.expect_request("**/api/words") as sent:
                button.click()
            assert sent.value.post_data_json.get("shape") == "unit"
            page.wait_for_function("!!window.releaseReceipt")
            expect(page.locator(RAIL)).to_have_text(["Straße"] * count + ["Strase"])
            page.locator(RAIL).first.click()
            expect(page.locator(".entry-error")).to_be_visible()
            page.reload()
            page.get_by_test_id("lang-de").click()
            page.wait_for_function("window.streamOpen")
            button = page.locator(".entry-error .retry")
        with page.expect_request("**/api/words") as sent:
            button.click()
        assert sent.value.post_data_json.get("shape") == "unit"
        expect(page.locator(".notice-text")).to_contain_text("No card was made")
        expect(page.locator(".choice")).to_have_count(0)
        assert calls == ["Strase"]


@pytest.mark.parametrize(
    ("word", "choice", "source", "accepted"),
    [
        ("priaratska", "prioratska", "Croatian Wikipedia", True),
        ("приоратска", "Приоратски", "Хорватская Википедия", False),
    ],
)
def test_refusal_keeps_text_sources_and_only_allows_lookups(
    page, settings, monkeypatch, word, choice, source, accepted
):
    choices = [choice, "Prioratski"] if accepted else [choice]
    gate = Gate()
    writes = []
    searches = []
    reader = Dictionary(budget=10)
    if not accepted:
        in_russian(page)

    async def track_add(self, note, deck, audio_path):
        writes.append(note.word)

    async def get(wiki, params):
        if "titles" in params:
            pages = [
                {"ns": 0, "title": title, "missing": True} for title in params["titles"].split("|")
            ]
            return {"batchcomplete": True, "query": {"pages": pages}}
        if params["list"] == "prefixsearch":
            return {"query": {"prefixsearch": []}}
        searches.append(params["srsearch"])
        await gate.wait()
        match, page_id = ("prioratska", 343139) if wiki == "hr" else ("Приоратски", 2552)
        hit = {"ns": 0, "pageid": page_id, "snippet": f'<span class="searchmatch">{match}</span>'}
        return {"query": {"search": [hit]}}

    monkeypatch.setattr(reader, "_get", get)
    monkeypatch.setattr(AnkiStore, "add_note", track_add)
    handles = [
        FakeHandle([article("withheld", word, submission=word, submission_language="sr")]),
        FakeHandle([answer("selected spelling", choice)]),
    ]
    with live_app(
        settings,
        monkeypatch,
        choices=reader.recover,
        handles=handles,
        attestations=[REFUSED, VOUCHED if accepted else REFUSED],
    ) as app:
        page.goto(app.url)
        page.get_by_test_id("lang-sr").click()
        page.locator("#word").fill(word)
        page.locator(".submit").click()
        expect(page.locator(".working.pending")).to_be_visible()
        expect(page.locator(".entry-text, .text-match")).to_have_count(0)
        gate.open()
        expect(page.locator(".text-matches .choice")).to_have_text(choices)
        expect(page.locator(".entry-text, .correction, audio, .delete-card")).to_have_count(0)
        page.reload()
        page.get_by_test_id("lang-sr").click()
        label = "without adding a card" if accepted else "без карточки"
        expect(page.locator(".text-matches")).to_contain_text(label)
        link = page.get_by_role("link", name=source)
        expect(link).to_have_attribute("href", "https://hr.wikipedia.org/?curid=343139")
        expect(link).to_have_attribute("rel", "noopener noreferrer")
        web = urlsplit(page.locator(".usage-search").get_attribute("href"))
        assert web.hostname == "duckduckgo.com" and parse_qs(web.query) == {"q": [f'"{word}"']}
        if not accepted:
            expect(page.locator(".text-match strong")).to_have_text(word)
            expect(page.locator(".text-matches")).to_contain_text("не подтверждают")
        assert not writes
        with page.expect_request("**/api/words") as sent:
            page.get_by_role("button", name=choice, exact=True).click()
        body = sent.value.post_data_json
        assert (body["word"], body["lang"], body["lookup_only"], body["shape"]) == (
            choice,
            "sr",
            True,
            "unit",
        )
        if accepted:
            expect(page.locator(".entry-text")).to_have_text("selected spelling")
        else:
            expect(page.locator(".notice-text")).to_contain_text(choice)
            expect(page.locator(".text-match, .usage-search")).to_have_count(0)
        expect(page.locator(".delete-card")).to_have_count(0)
        assert len(searches) == 2
        assert not writes
        page.get_by_role("tab", name=word, exact=True).click()
        expect(page.locator(".text-matches .choice")).to_have_text(choices)


def test_a_word_only_hunspell_finds_is_offered_and_opens(page, settings, monkeypatch):
    source = DictionarySource(monkeypatch)
    source.add("de", "de", ["Straße", "Strabe"], aff="SET UTF-8\nTRY bß\n")
    speller = Speller(settings.data_dir / "spelling", limit=10)
    german = load_languages(settings.languages_config)["de"]
    with ThreadPoolExecutor() as pool:
        pool.submit(asyncio.run, prepare_dictionaries(speller, [german])).result()
    reader = Dictionary(budget=10, guess=speller.suggest)
    data = Path(__file__).parent / "data" / "wiktionary.json"
    entry = json.loads(data.read_text())["articles"]["Straße"]
    checked = []

    async def get(wiki, params):
        if "titles" not in params:
            return {"query": {params["list"]: []}}
        titles = params["titles"].split("|")
        checked.append(titles)
        pages = [{"ns": 0, "title": title, "missing": True} for title in titles]
        for record in pages:
            if record["title"] == "Straße":
                main = {"contentmodel": "wikitext", "content": entry["content"]}
                del record["missing"]
                record["revisions"] = [{"revid": entry["revision"], "slots": {"main": main}}]
        return {"batchcomplete": True, "query": {"pages": pages}}

    monkeypatch.setattr(reader, "_get", get)
    with live_app(
        settings,
        monkeypatch,
        choices=reader.recover,
        handles=[
            FakeHandle([answer("withheld", "Strase")]),
            FakeHandle([answer("selected", "Straße")]),
        ],
        attestations=[REFUSED, VOUCHED],
    ) as app:
        page.goto(app.url)
        page.get_by_test_id("lang-de").click()
        page.locator("#word").fill("Strase")
        page.locator(".submit").click()
        expect(page.locator(".choice")).to_have_text(["Straße"])
        expect(page.locator(".choices legend")).to_have_text("Wiktionary headwords")
        assert {"Straße", "Strabe"} in map(set, checked)
        page.get_by_role("button", name="Straße", exact=True).click()
        expect(page.locator(".entry-text")).to_have_text("selected")


@pytest.mark.parametrize(
    ("selected", "more", "lookup"),
    [("Fausto", "Show more", True), ("Faustkampf", "Показать ещё", False)],
)
def test_show_more_keeps_mixed_sources_and_selection_intent_after_reload(
    page, settings, monkeypatch, selected, more, lookup
):
    requests = []
    writes = []
    add = AnkiStore.add_note
    reader = Dictionary(budget=10)
    data = Path(__file__).parent / "data"
    titles = json.loads((data / "wiktionary_titles.json").read_text())["de"]["Faust"]
    entry = json.loads((data / "wiktionary.json").read_text())["articles"]["Faustkampf"]
    if not lookup:
        in_russian(page)

    async def track_add(self, note, deck, audio_path):
        writes.append(note.word)
        return await add(self, note, deck, audio_path)

    async def get(wiki, params):
        requests.append((wiki, params))
        if "titles" in params:
            pages = []
            for title in params["titles"].split("|"):
                record = {"ns": 0, "title": title}
                if title == "Faustkampf":
                    main = {"contentmodel": "wikitext", "content": entry["content"]}
                    record["revisions"] = [{"revid": entry["revision"], "slots": {"main": main}}]
                else:
                    record["missing"] = True
                pages.append(record)
            return {"batchcomplete": True, "query": {"pages": pages}}
        if params["list"] == "prefixsearch":
            return {"query": {"prefixsearch": [{"ns": 0, "title": t} for t in titles]}}
        matches = [
            (5238007, "Faustner"),
            (664646, "Fausts"),
            (17095, "Faust"),
            (25439, "Fausts"),
            (177540, "Fausti"),
            (446105, "Fausto"),
        ]
        hits = [
            {"ns": 0, "pageid": number, "snippet": f'<span class="searchmatch">{word}</span>'}
            for number, word in matches
        ]
        return {"query": {"search": hits}}

    monkeypatch.setattr(reader, "_get", get)
    monkeypatch.setattr(AnkiStore, "add_note", track_add)
    with live_app(
        settings,
        monkeypatch,
        choices=reader.recover,
        handles=[
            FakeHandle([answer("withheld", "Faust")]),
            FakeHandle([answer("selected", selected)]),
        ],
        attestations=[REFUSED, VOUCHED],
    ) as app:
        page.goto(app.url)
        page.get_by_test_id("lang-de").click()
        page.locator("#word").fill("Faust")
        page.locator(".submit").click()
        toggle = page.get_by_role("button", name=more, exact=True)
        expect(toggle).to_have_attribute("aria-expanded", "false")
        expect(page.locator(".text-match strong")).to_have_text("Faust")
        expect(page.locator(".choice")).to_have_text(["Fausts", "Fausti"])
        page.reload()
        page.get_by_test_id("lang-de").click()
        toggle.press("Enter")
        expect(page.locator(".more-choices")).to_have_attribute("aria-expanded", "true")
        expect(page.locator(".choice")).to_have_text(
            ["Fausts", "Fausti", "Fausto", "Faustner", "Faustkampf"]
        )
        expect(page.locator(".text-match a")).to_have_count(5)
        expect(page.locator(".choices:not(.text-matches) legend")).to_have_text(
            "Wiktionary headwords" if lookup else "Слова из Викисловаря"
        )
        page.locator(".more-choices").click()
        expect(page.locator(".choice")).to_have_count(2)
        toggle.click()
        assert not writes
        with page.expect_request("**/api/words") as sent:
            page.get_by_role("button", name=selected, exact=True).click()
        body = sent.value.post_data_json
        assert (body["word"], body["lookup_only"], body["shape"]) == (selected, lookup, "unit")
        expect(page.locator(".entry-text")).to_have_text("selected")
        expect(page.locator(".delete-card")).to_have_count(0 if lookup else 1)
        assert writes == ([] if lookup else [selected])
        assert len(requests) == 4
