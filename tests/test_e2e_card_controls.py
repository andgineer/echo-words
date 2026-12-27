"""The card's controls, driven through a real browser.

What is asserted here is what only a laid-out page can answer: where the row sits
relative to the analysis it acts on, that no browser player is taking the room the
row replaced, that taking an entry off the rail really empties the rail, where the
deeper article is when it starts to arrive, what the controls of an entry the
server has forgotten since do, that the text can be selected on a card that also
moves under a drag, and that the list searched over the whole screen covers it.
"""

import re
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from e2e_app import WORD, Gate, answer, live_app, submit
from fakes import FakeDirectClient, FakeHandle
from playwright.sync_api import Page, ViewportSize, expect

from echo_words.cascade import utc_today
from echo_words.config import Settings

pytestmark = pytest.mark.e2e

ARTICLE = "<b>Schlüssel</b> — ключ"
# Taller than the window, so the deeper article under it starts out of sight.
LONG_ARTICLE = ARTICLE + "".join(f"<p>Beispiel {n}.</p>" for n in range(60))
RAIL = '[role="tablist"][aria-label="Analysed words"] [role="tab"]'

# The rail the PWA restores itself from, read out of the browser's own database.
_STORED_KEYS = """async () => {
  const open = indexedDB.open("echo-words", 1);
  const db = await new Promise((resolve, reject) => {
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
  const saved = await new Promise((resolve, reject) => {
    const read = db.transaction("cache", "readonly").objectStore("cache").get("history");
    read.onsuccess = () => resolve(read.result);
    read.onerror = () => reject(read.error);
  });
  return (saved?.data ?? []).flatMap((entry) => Object.keys(entry));
}"""


def test_the_controls_stand_above_the_analysis_with_no_player_taking_the_room(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The row belongs to the whole card, so it is read before the analysis and never
    among the chips under it. The recording it drives has no visible player of its own."""
    with live_app(settings, monkeypatch, handles=[FakeHandle([answer(ARTICLE)])]) as app:
        submit(page, app.url)
        row = page.locator(".entry-actions")
        article = page.locator(".entry-text")
        expect(article).to_contain_text("ключ")
        expect(row).to_be_visible()

        assert row.bounding_box()["y"] < article.bounding_box()["y"]
        expect(page.locator("audio[controls]")).to_have_count(0)
        expect(page.locator(".entry-card-status")).to_have_count(0)


def test_the_question_before_deleting_opens_under_the_button_that_raised_it(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Asked at the foot of a card the article has made long, the question was nowhere
    near the finger that asked it. It opens under its own row, which stays put."""
    with live_app(settings, monkeypatch, handles=[FakeHandle([answer(ARTICLE)])]) as app:
        submit(page, app.url)
        delete = page.locator(".delete-card")
        expect(delete).to_have_text("Anki")

        delete.click()

        confirm = page.locator(".confirm")
        expect(confirm).to_be_visible()
        expect(page.locator(".entry-actions")).to_be_visible()
        assert confirm.bounding_box()["y"] > page.locator(".entry-actions").bounding_box()["y"]


def test_taking_an_entry_off_the_rail_empties_it_and_the_offer_puts_it_back(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cross removes nothing from Anki, so it asks nothing. What stands in for the
    question is the offer afterwards, and it has to reach the rail as well as the card."""
    with live_app(settings, monkeypatch, handles=[FakeHandle([answer(ARTICLE)])]) as app:
        submit(page, app.url)
        expect(page.locator(RAIL)).to_have_count(1)

        page.locator(".remove-entry").click()

        expect(page.locator(RAIL)).to_have_count(0)
        expect(page.locator(".entry-title")).to_have_count(0)
        expect(page.locator(".removed-text")).to_be_visible()

        page.locator(".undo-remove").click()

        expect(page.locator(RAIL)).to_have_count(1)
        expect(page.locator(".entry-title")).to_have_text(WORD)


def _one_second_of_silence(settings: Settings):
    """A recording the browser will actually play: MPEG-1 Layer III frames of zeroes,
    long enough that the state it puts the card in outlives one assertion."""
    frame = b"\xff\xfb\x90\x00" + bytes(413)

    async def recording(*_args: object, **_kwargs: object) -> Path:
        path = settings.data_dir / "audio" / f"pronunciation-{'a' * 20}.mp3"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(frame * 40)
        return path

    return recording


def test_a_recording_speaks_when_it_arrives_and_never_again_from_history(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A recording is played when it arrives, if the card that owns it is still the one
    on screen. There is nothing to carry forward from that: a card restored by a reload
    has its recording already, so there is no arrival, and the history must hold no mark
    that could hand the moment out a second time."""
    with live_app(
        settings,
        monkeypatch,
        audio=_one_second_of_silence(settings),
        handles=[FakeHandle([answer(ARTICLE)])],
    ) as app:
        submit(page, app.url)
        expect(page.locator(".speak-word")).to_have_attribute("title", "Pause")

        page.reload()
        expect(page.locator(".entry-title")).to_have_text(WORD)
        expect(page.locator(".speak-word")).to_have_attribute("title", "Play")

        # The silence itself proves little here — a reloaded page has had no gesture
        # from the reader, and the browser would refuse the sound whatever the card
        # asked for. What has to hold is that nothing was written down to play from:
        # the restored entry carries no mark of having been fresh.
        assert "just_finished" not in page.evaluate(_STORED_KEYS)


def _stored_once_finished(page: Page) -> None:
    """Wait until the finished answer is in the browser's own database, which is all a
    restart leaves the page. A read of what was written, not a sleep."""
    deadline = time.monotonic() + 10
    while "detail_word" not in page.evaluate(_STORED_KEYS):
        if time.monotonic() > deadline:
            raise TimeoutError("the finished answer never reached the browser's database")
        page.wait_for_timeout(50)


def test_in_depth_brings_its_article_into_view_while_it_is_still_arriving(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The article is appended below an analysis that is often longer than the screen,
    so the press takes the reader down to it and they watch it being written."""
    gate = Gate()
    with live_app(
        settings,
        monkeypatch,
        handles=[FakeHandle([answer(LONG_ARTICLE)])],
        client=FakeDirectClient(["<p>Die ersten Zeilen.</p>"], hold=gate.wait),
    ) as app:
        submit(page, app.url)
        expect(page.locator(".delete-card")).to_be_visible()
        block = page.locator(".entry-detail-block")

        page.locator(".detail").click()

        expect(block).to_be_in_viewport()
        expect(block.locator(".entry-detail")).to_contain_text("Die ersten Zeilen.")
        expect(block.locator(".working")).to_be_visible()

        gate.open()
        expect(block.locator(".working")).to_have_count(0)
        expect(block).to_be_in_viewport()


def test_an_article_refused_under_a_spent_cap_comes_once_the_cap_allows_it(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The word was answered after the day's paid calls were gone. The press is refused on
    its card, and the same button works the next day with no new answer in between."""
    with live_app(
        settings.model_copy(update={"api_daily_cap": 1}),
        monkeypatch,
        handles=[FakeHandle([answer(ARTICLE)]), FakeHandle([answer("Schloss", "Schloss")])],
        client=FakeDirectClient(["<p>Der ganze Artikel.</p>"]),
    ) as app:
        submit(page, app.url)
        detail = page.locator(".detail")
        article = page.locator(".entry-detail")
        detail.click()
        expect(article).to_contain_text("Der ganze Artikel.")

        page.locator("#word").fill("Schloss")
        page.get_by_role("button", name="Analyse").click()
        expect(page.locator(".entry-title")).to_have_text("Schloss")
        expect(page.locator(".delete-card")).to_be_visible()
        answered = len(app.broker.stream_calls)
        expect(detail).to_be_enabled()
        detail.click()
        refused = page.locator(".entry-error")
        expect(refused).to_have_text(
            "The daily paid-call limit is spent. Retry after midnight UTC.",
        )
        page.locator("header select").select_option("ru")
        expect(refused).to_have_text(
            "Суточный лимит платных запросов исчерпан. Повторите после 00:00 UTC.",
        )
        page.locator("header select").select_option("en")
        expect(page.locator(".entry-detail-block")).to_have_count(0)
        expect(detail).to_be_enabled()

        tomorrow = utc_today() + timedelta(days=1)
        monkeypatch.setattr("echo_words.cascade.utc_today", lambda: tomorrow)
        detail.click()

        expect(article).to_contain_text("Der ganze Artikel.")
        expect(page.locator(".entry-error")).to_have_count(0)
        assert app.broker.direct_calls == [settings.detail_model] * 2
        assert "Schloss" in app.broker.client.calls[1]["prompt"]
        assert len(app.broker.stream_calls) == answered


def test_after_a_restart_the_article_still_comes_and_the_card_says_what_expired(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A deploy restarts the server and empties it, while the page keeps the entry. The
    deeper article needs only what the page kept; deleting the card needs the note the
    server has forgotten, and the reader is told so in their own words."""
    with live_app(settings, monkeypatch, handles=[FakeHandle([answer(ARTICLE)])]) as first:
        submit(page, first.url)
        expect(page.locator(".delete-card")).to_be_visible()
        _stored_once_finished(page)
    port = urlsplit(first.url).port

    with live_app(
        settings,
        monkeypatch,
        port=port,
        client=FakeDirectClient(["<p>Der ganze Artikel.</p>"]),
    ) as second:
        page.reload()
        expect(page.locator(".entry-text")).to_contain_text("ключ")

        page.locator(".detail").click()
        expect(page.locator(".entry-detail")).to_contain_text("Der ganze Artikel.")
        assert WORD in second.broker.client.calls[0]["prompt"]

        page.locator(".delete-card").click()
        page.locator(".confirm-yes").click()
        expect(page.locator(".controls-expired")).to_have_text(
            "The server restarted after this answer, so its card can no longer be changed "
            "from here.",
        )
        expect(page.locator(".delete-card")).to_be_disabled()
        expect(page.get_by_text("request expired")).to_have_count(0)


def _settled(page: Page) -> dict:
    """Where the card stands once it has stopped moving. A switch places it to one side
    and slides it in a frame later, so a card with no animation yet may still be off."""
    deck = page.locator(".deck")
    expect(deck).to_have_attribute("style", re.compile(r"translateX\(0px\)"))
    deck.evaluate("(el) => Promise.all(el.getAnimations().map((a) => a.finished))")
    return deck.bounding_box()


# Where a piece of the analysis is drawn, found from its text rather than from the font
# a machine happens to have.
_DRAWN = """(el, piece) => {
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const at = node.data.indexOf(piece);
    if (at < 0) continue;
    const range = document.createRange();
    range.setStart(node, at);
    range.setEnd(node, at + piece.length);
    const box = range.getBoundingClientRect();
    return { x: box.x, y: box.y, width: box.width, height: box.height };
  }
  return null;
}"""

EXAMPLE = "Er steckt den Schlüssel ins Schloss und dreht ihn."


def test_the_text_gives_up_a_word_and_only_the_margin_swipes(
    each_engine_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A word from an example is copied into a new request by selecting it, and a mouse
    selection is the same sideways drag as a swipe. So the card holds still under a drag
    across its text, gives up a word to a double click, and still moves under a drag
    along its margin."""
    page = each_engine_page
    second = "Schloss"
    with live_app(
        settings,
        monkeypatch,
        handles=[FakeHandle([answer(ARTICLE)]), FakeHandle([answer(EXAMPLE, second)])],
    ) as app:
        submit(page, app.url)
        expect(page.locator(".delete-card")).to_be_visible()
        page.locator("#word").fill(second)
        page.get_by_role("button", name="Analyse").click()
        title = page.locator(".entry-title")
        analysis = page.locator(".entry-text")
        expect(title).to_have_text(second)
        expect(analysis).to_contain_text(EXAMPLE)
        _settled(page)

        line = analysis.evaluate(_DRAWN, EXAMPLE)
        across = line["y"] + line["height"] / 2
        page.mouse.move(line["x"] + line["width"] - 3, across)
        page.mouse.down()
        page.mouse.move(line["x"] + 3, across, steps=12)
        expect(page.locator(".deck")).to_have_attribute("style", re.compile(r"translateX\(0px\)"))
        page.mouse.up()
        expect(title).to_have_text(second)

        word = analysis.evaluate(_DRAWN, "Schlüssel")
        page.mouse.dblclick(word["x"] + word["width"] / 2, word["y"] + word["height"] / 2)
        assert page.evaluate("() => getSelection().toString()").strip() == "Schlüssel"

        # With text selected, WebKit may take a mouse drag from the margin for a drag of
        # that selection, and the card never hears the release.
        page.evaluate("() => getSelection().removeAllRanges()")
        deck = _settled(page)
        edge = deck["x"] + deck["width"] - 6
        middle = deck["y"] + deck["height"] / 2
        page.mouse.move(edge, middle)
        page.mouse.down()
        page.mouse.move(edge - 160, middle, steps=12)
        page.mouse.up()

        expect(title).to_have_text(WORD)


def test_a_question_and_its_reply_are_selected_by_a_drag_that_moves_no_card(
    each_engine_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = each_engine_page
    second = "Schloss"
    question = "Was ist ein Generalschlüssel?"
    reply = "Ein Schlüssel für alle Schlösser."
    with live_app(
        settings,
        monkeypatch,
        handles=[FakeHandle([answer(ARTICLE)]), FakeHandle([answer(EXAMPLE, second)])],
        client=FakeDirectClient([reply]),
    ) as app:
        submit(page, app.url)
        expect(page.locator(".delete-card")).to_be_visible()
        page.locator("#word").fill(second)
        page.get_by_role("button", name="Analyse").click()
        title = page.locator(".entry-title")
        expect(title).to_have_text(second)
        page.locator(".ask-field").fill(question)
        page.locator(".ask-field").press("Enter")
        expect(page.locator(".turn")).to_have_attribute("data-state", "done")
        _settled(page)

        for said, text in ((".turn-question", question), (".turn-answer", reply)):
            block = page.locator(said)
            block.scroll_into_view_if_needed()
            line = block.evaluate(_DRAWN, text)
            across = line["y"] + line["height"] / 2
            page.mouse.move(line["x"] + line["width"] - 1, across)
            page.mouse.down()
            page.mouse.move(line["x"] + 1, across, steps=12)
            expect(page.locator(".deck")).to_have_attribute(
                "style", re.compile(r"translateX\(0px\)")
            )
            page.mouse.up()
            assert page.evaluate("() => getSelection().toString()").strip() == text
            page.evaluate("() => getSelection().removeAllRanges()")

        expect(title).to_have_text(second)


LATE_MATCH = (
    "Ich habe gestern den ganzen Abend vergeblich versucht, die alte Haustür leise zu "
    "öffnen, aber sie klemmte und quietschte so laut, dass am Ende alle Nachbarn wach "
    "waren und jemand mir seinen Schlüssel lieh."
)
PHONE: ViewportSize = {"width": 390, "height": 664}

# The browser's own history copy, read when its database holds none.
_SEED_HISTORY = """entries => {
  const now = Date.now();
  localStorage.setItem("echo-words.cache.v1:history", JSON.stringify(
    { key: "history", data: entries, fetchedAt: now, attemptedAt: now, updatedAt: now },
  ));
}"""


def _open_with_history(page: Page, url: str, words: list[str], filler: str = "") -> None:
    history = [
        {
            "entry_id": f"seed-{n}",
            "word": word,
            "lang": "en",
            "language": "English",
            "status": "done",
            "shape": "unit",
            "text": f"article {n}{filler}",
        }
        for n, word in enumerate(words)
    ]
    page.goto(url)
    page.evaluate(_SEED_HISTORY, history)
    page.reload()


def test_a_long_list_is_searched_over_the_whole_screen(
    each_engine_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The strip shows a few entries and cuts a sentence short, so an entry known only
    by a fragment is looked for in a list that takes the whole phone, and a match late in
    a sentence has to be on screen to be recognised."""
    page = each_engine_page
    page.set_viewport_size(PHONE)
    words = [f"Wort {n}" for n in range(1, 41)]
    words[24:24] = [LATE_MATCH, "schließen"]
    with live_app(settings, monkeypatch) as app:
        _open_with_history(page, app.url, words)
        title = page.locator(".entry-title")
        expect(title).to_have_text("Wort 1")
        opener = page.get_by_role("button", name="Search the list")
        expect(opener).to_be_in_viewport(ratio=1)

        opener.click()

        overlay = page.get_by_role("dialog", name="Search the list")
        field = overlay.get_by_role("textbox")
        rows = overlay.locator(".found-row")
        expect(field).to_be_focused()
        assert overlay.bounding_box() == {"x": 0, "y": 0, **PHONE}
        assert page.evaluate(
            "() => !!document.elementFromPoint(innerWidth / 2, 5).closest('dialog')"
        )
        expect(rows).to_have_count(len(words))
        expect(rows.nth(10)).to_be_in_viewport(ratio=1)
        assert len({rows.nth(n).bounding_box()["height"] for n in range(len(words))}) == 1
        rows.last.scroll_into_view_if_needed()
        expect(rows.last).to_be_in_viewport(ratio=1)
        assert page.evaluate("() => scrollY") == 0

        page.keyboard.press("Escape")
        expect(overlay).to_have_count(0)
        expect(opener).to_be_focused()
        expect(title).to_have_text("Wort 1")

        opener.click()
        page.keyboard.type("SCHLUSSEL")

        expect(rows).to_have_text([LATE_MATCH])
        end = rows.first.evaluate(_DRAWN, "Schlüssel")
        row = rows.first.bounding_box()
        assert row["x"] <= end["x"]
        assert end["x"] + end["width"] <= row["x"] + row["width"]
        assert row["y"] <= end["y"]
        assert end["y"] + end["height"] <= row["y"] + row["height"] <= PHONE["height"]

        rows.first.click()

        expect(overlay).to_have_count(0)
        expect(title).to_have_text(LATE_MATCH)
        expect(page.locator(".entry-text")).to_contain_text("article 24")
        expect(page.locator(".chip.active")).to_be_in_viewport(ratio=1)


# How far the selected chip's middle is from the strip's, once the strip stops moving.
_CHIP_OFF_CENTRE = """async () => {
  const strip = document.querySelector(".chips");
  const frame = () => new Promise(requestAnimationFrame);
  for (let still = 0, at = strip.scrollLeft; still < 15; ) {
    await frame();
    still = strip.scrollLeft === at ? still + 1 : 0;
    at = strip.scrollLeft;
  }
  const middle = (element) => {
    const box = element.getBoundingClientRect();
    return box.x + box.width / 2;
  };
  return Math.abs(middle(strip.querySelector(".chip.active")) - middle(strip));
}"""


def test_a_tapped_row_brings_its_chip_to_the_middle_even_when_already_selected(
    each_engine_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Looking up the entry already on the card is a way to find its place in the strip."""
    page = each_engine_page
    page.set_viewport_size(PHONE)
    with live_app(settings, monkeypatch) as app:
        _open_with_history(page, app.url, [f"Wort {n}" for n in range(1, 41)])
        opener = page.get_by_role("button", name="Search the list")
        row = page.get_by_test_id("found-seed-19")
        chip = page.locator(".chip.active")

        opener.click()
        row.click()

        expect(chip).to_have_text("Wort 20")
        near = chip.bounding_box()["width"] / 2
        assert page.evaluate(_CHIP_OFF_CENTRE) < near

        page.locator(".chips").evaluate("strip => { strip.scrollLeft = 0; }")
        expect(chip).not_to_be_in_viewport()
        opener.click()
        row.click()

        expect(page.locator("dialog[open]")).to_have_count(0)
        expect(chip).to_have_text("Wort 20")
        assert page.evaluate(_CHIP_OFF_CENTRE) < near


def test_the_page_stays_still_behind_a_list_too_short_to_scroll(
    each_engine_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A list with nothing to scroll hands the gesture on, and WebKit passes it to the
    page under the dialog."""
    page = each_engine_page
    page.set_viewport_size(PHONE)
    words = [f"Wort {n}" for n in range(1, 6)]
    with live_app(settings, monkeypatch) as app:
        _open_with_history(page, app.url, words, filler=" long paragraph" * 900)
        opener = page.get_by_role("button", name="Search the list")
        expect(opener).to_be_visible()
        assert page.evaluate("() => document.documentElement.scrollHeight > 2 * innerHeight")

        opener.click()
        expect(page.locator(".found-row")).to_have_count(len(words))
        page.mouse.move(PHONE["width"] / 2, PHONE["height"] - 60)
        for _ in range(5):
            page.mouse.wheel(0, 1000)
            page.wait_for_timeout(100)

        assert page.evaluate("() => scrollY") == 0
