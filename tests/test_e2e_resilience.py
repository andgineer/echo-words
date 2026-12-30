"""What the page survives when the connection, not the model, is what fails.

Both cases live only in the browser: one is the event stream dying mid-answer and the
page having to find out what it missed, the other is a word submitted with no network
at all. Neither the Python suite nor the component suite can reach them, because
neither has a browser whose connection can be taken away.

Offline is reached by stopping the server, not by the browser's offline switch: in
WebKit that switch refuses even what the service worker answers from its cache, and an
unreachable server is what the phone meets when the tailnet or the host is down.
"""

import re
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from e2e_app import BUILT_PWA, WORD, Gate, answer, live_app, submit, wait_for_server_entry
from fakes import FakeHandle
from playwright.sync_api import Locator, Page, Playwright, Route, expect

from echo_words.config import Settings

pytestmark = pytest.mark.e2e

ARTICLE = "<b>the finished analysis</b>"
RECONNECT_TIMEOUT_MS = 15_000
SUBMIT_TIMEOUT_MS = 15_000
STATUS_TIMEOUT_MS = 10_000
RECHECK_INTERVAL_MS = 30_000
KEEP_ALIVE_SECONDS = 0.5
# A small phone's width that still leaves room for the wider fonts a Linux browser has.
PHONE = {"width": 375, "height": 740}


@pytest.fixture(params=["chromium", "webkit"])
def unrouted_worker_page(request: pytest.FixtureRequest, playwright: Playwright) -> Iterator[Page]:
    """Playwright cannot route what a service worker fetches, and the app's worker
    passes every `/api/` request through to the network: blocked, the page's own
    requests meet the routed failures, and nothing else about them changes."""
    browser = getattr(playwright, request.param).launch()
    try:
        yield browser.new_context(service_workers="block").new_page()
    finally:
        browser.close()


def _type_word(page: Page) -> None:
    page.locator("#word").fill(WORD)
    with page.expect_request("**/api/words"):
        page.get_by_role("button", name="Analyse").click()


def _bring_server_back(page: Page) -> None:
    page.unroute_all(behavior="ignoreErrors")
    page.get_by_test_id("nav-add").click()
    page.evaluate("() => window.dispatchEvent(new Event('online'))")


def _articles(app) -> int:
    return len(app.broker.stream_calls) - len(app.broker.attestation_calls)


def _queue_word_out_of_reach(page: Page, url: str) -> None:
    """The phone keeps its network while the server drops off the tailnet: its name no
    longer resolves, and nothing tells the browser it went offline."""
    page.goto(url)
    expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()
    page.route("**/api/words", lambda route: route.abort("namenotresolved"))
    _type_word(page)
    expect(page.locator(".hint")).to_contain_text("the word is saved and will be sent later")


def _wait_until(page: Page, reached: Callable[[], bool]) -> None:
    """A route handler runs beside the page, so what it records can land after the page
    has already shown the outcome."""
    for _ in range(STATUS_TIMEOUT_MS // 50):
        if reached():
            return
        page.wait_for_timeout(50)
    assert reached()


def _leave_and_return(page: Page) -> None:
    page.evaluate("""() => {
        for (const state of ['hidden', 'visible']) {
            Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state });
            document.dispatchEvent(new Event('visibilitychange'));
        }
    }""")


def test_cached_startup_shows_languages_and_history_without_downloading_them(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with live_app(settings, monkeypatch, handles=[FakeHandle([answer(ARTICLE)])]) as app:
        submit(page, app.url)
        expect(page.locator(".delete-card")).to_be_visible()
        requests = []

        def refuse_download(route):
            requests.append(route.request.url)
            route.abort()

        for endpoint in ("languages", "languages/config", "languages/catalog", "words/recent"):
            page.route(f"**/api/{endpoint}", refuse_download)
        for _ in range(2):
            page.reload()
            expect(page.locator(".entry-text")).to_contain_text("the finished analysis")
            expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()
            page.locator("#word").fill("another word")
            expect(page.get_by_role("button", name="Analyse")).to_be_enabled()
        assert requests == []


def test_an_expired_language_cache_stays_visible_when_refresh_fails(
    each_engine_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = each_engine_page
    with live_app(settings, monkeypatch) as app:
        page.goto(app.url)
        expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()
        page.evaluate("() => navigator.serviceWorker.ready")
        page.wait_for_function("navigator.serviceWorker.controller !== null")
        # A loaded machine can make the app give up on IndexedDB and keep the languages in
        # localStorage, so the copy is aged wherever it is.
        page.evaluate("""() => new Promise((resolve, reject) => {
            const aged = (saved) => ({ ...saved, fetchedAt: 1, attemptedAt: 1 });
            const fallbackKey = 'echo-words.cache.v1:/api/languages';
            const fallback = localStorage.getItem(fallbackKey);
            if (fallback) {
                localStorage.setItem(fallbackKey, JSON.stringify(aged(JSON.parse(fallback))));
            }
            const request = indexedDB.open('echo-words', 1);
            request.onsuccess = () => {
                const db = request.result;
                const tx = db.transaction('cache', 'readwrite');
                const store = tx.objectStore('cache');
                const get = store.get('/api/languages');
                get.onsuccess = () => {
                    if (get.result) store.put(aged(get.result));
                    else if (!fallback) tx.abort();
                };
                tx.oncomplete = () => { db.close(); resolve(); };
                tx.onabort = () => reject(new Error('the languages were never cached'));
            };
        })""")
    page.reload()
    expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()
    page.locator("#word").fill("word")
    expect(page.get_by_role("button", name="Analyse")).to_be_enabled()
    requests = []
    page.on(
        "request",
        lambda request: (
            requests.append(request.url) if request.url.endswith("/api/languages") else None
        ),
    )
    page.reload()
    expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()
    assert requests == []


def test_the_installed_pwa_starts_offline_with_its_history_and_all_directories(
    each_engine_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = each_engine_page
    with live_app(settings, monkeypatch, handles=[FakeHandle([answer(ARTICLE)])]) as app:
        submit(page, app.url)
        expect(page.locator(".delete-card")).to_be_visible()
        page.evaluate("() => navigator.serviceWorker.ready")
        page.wait_for_function("navigator.serviceWorker.controller !== null")
        # A read transaction after the writes is a commit barrier, not a sleep.
        page.evaluate("""() => new Promise((resolve) => {
            const request = indexedDB.open('echo-words', 1);
            request.onsuccess = () => {
                const db = request.result;
                const tx = db.transaction('cache', 'readonly');
                const get = tx.objectStore('cache').getAllKeys();
                tx.oncomplete = () => { db.close(); resolve(get.result); };
            };
        })""")
    page.reload()
    expect(page.locator(".entry-text")).to_contain_text("the finished analysis")
    expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()
    page.locator('[data-testid="edit-languages"]').click()
    expect(page.locator('[data-testid="row-en"]')).to_be_visible()
    page.locator("#new-lang").fill("Spanish")
    expect(page.locator('[data-testid="add-es"]')).to_be_visible()
    page.locator('[data-testid="open-en"]').click()
    expect(page.locator("#lang-deck")).not_to_have_value("")


def test_a_new_service_worker_and_bundle_keep_the_browser_database(
    each_engine_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    page = each_engine_page
    build = tmp_path / "pwa"
    shutil.copytree(BUILT_PWA, build)
    with live_app(
        settings, monkeypatch, static_build=build, handles=[FakeHandle([answer(ARTICLE)])]
    ) as app:
        submit(page, app.url)
        expect(page.locator(".delete-card")).to_be_visible()
        page.evaluate("() => navigator.serviceWorker.ready")
        page.wait_for_function("navigator.serviceWorker.controller !== null")

        index = (build / "index.html").read_text()
        old_asset = re.search(r'src="/(assets/index-[^"]+\.js)"', index).group(1)
        new_asset = old_asset.replace(".js", "-update.js")
        (build / new_asset).write_text(
            (build / old_asset).read_text() + "\nglobalThis.updatedPwaBuild = true;\n",
        )
        (build / "index.html").write_text(index.replace(old_asset, new_asset))
        worker = (build / "sw.js").read_text().replace(old_asset, new_asset)
        worker, replaced = re.subn(
            r'url:"index.html",revision:"[^"]+"',
            'url:"index.html",revision:"test-update"',
            worker,
        )
        assert replaced == 1
        (build / "sw.js").write_text(worker)
        page.evaluate("""() => new Promise(async (resolve) => {
            navigator.serviceWorker.addEventListener('controllerchange', resolve, { once: true });
            const registration = await navigator.serviceWorker.getRegistration();
            await registration.update();
        })""")
    page.reload()
    page.wait_for_function("globalThis.updatedPwaBuild === true")
    expect(page.locator(".entry-text")).to_contain_text("the finished analysis")
    expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()


def test_an_answer_finished_while_the_page_was_deaf_is_recovered_on_reconnect(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The event stream is the only way an answer reaches the page, and the page stops
    listening when the reader leaves the screen, as it does when the connection dies.
    Everything published meanwhile has to be recovered when it listens again, or the
    entry stays half-written on the screen with the work long since done.

    The browser's offline switch is no way to get there: a stream already open goes on
    delivering through it, and the answer then arrives with nothing recovered."""
    gate = Gate()
    with live_app(
        settings,
        monkeypatch,
        handles=[FakeHandle([answer(ARTICLE)], hold=gate.wait)],
    ) as app:
        submit(page, app.url)
        expect(page.locator(".entry-text")).to_contain_text("the finished analysis")

        page.get_by_test_id("nav-status").click()
        expect(page.locator("#word")).to_have_count(0)
        gate.open()
        wait_for_server_entry(page, app.url, lambda entry: entry["status"] == "done")
        with page.expect_request(re.compile(r"/api/words/\w+$")):
            page.get_by_test_id("nav-add").click()

        expect(page.locator(".delete-card")).to_be_visible(timeout=RECONNECT_TIMEOUT_MS)
        expect(page.locator(".working.pending")).to_have_count(0)


@pytest.mark.parametrize(
    "fail",
    [lambda route: route.fulfill(status=503, body="{}"), lambda route: None],
    ids=["refused", "silent"],
)
def test_one_entry_is_recovered_while_another_cannot_be_fetched(
    unrouted_worker_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    fail: Callable[[Route], None],
) -> None:
    """Two answers finish while the page is not listening, and on its return the server
    gives only one of them. That one has to be shown at once, and the other has to stay
    unfinished rather than failed, so that the next reconnect can still fetch it."""
    monkeypatch.setattr("echo_words.api_words.SSE_KEEP_ALIVE_SECONDS", KEEP_ALIVE_SECONDS)
    page = unrouted_worker_page
    gate = Gate()
    later = "Fenster"
    with live_app(
        settings,
        monkeypatch,
        handles=[
            FakeHandle([answer(ARTICLE)], hold=gate.wait),
            FakeHandle([answer("<b>the later analysis</b>", word=later)]),
        ],
    ) as app:
        submit(page, app.url)
        expect(page.locator(".entry-text")).to_contain_text("the finished analysis")
        page.locator("#word").fill(later)
        page.get_by_role("button", name="Analyse").click()
        chips = page.locator(".chips .chip")
        expect(chips).to_have_count(2)

        page.get_by_test_id("nav-status").click()
        expect(page.locator("#word")).to_have_count(0)
        gate.open()
        wait_for_server_entry(page, app.url, lambda entry: entry["status"] == "done")
        recent = page.request.get(f"{app.url}/api/words/recent").json()
        unfetched = next(entry["entry_id"] for entry in recent if entry["word"] == WORD)
        page.route(f"**/api/words/{unfetched}", fail)
        page.get_by_test_id("nav-add").click()

        expect(page.locator(".entry-text")).to_contain_text("the later analysis")
        expect(page.locator(".delete-card")).to_be_visible()
        chips.filter(has_text=WORD).click()
        expect(page.locator(".working.pending")).to_be_visible()
        expect(page.locator(".entry-error")).to_have_count(0)

        page.unroute_all(behavior="ignoreErrors")
        page.get_by_test_id("nav-status").click()
        page.get_by_test_id("nav-add").click()
        chips.filter(has_text=WORD).click()

        expect(page.locator(".delete-card")).to_be_visible(timeout=RECONNECT_TIMEOUT_MS)
        expect(page.locator(".entry-text")).to_contain_text("the finished analysis")


def test_a_word_submitted_with_no_connection_is_sent_once_when_it_returns(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Offline the submission is kept rather than lost, and coming back online sends it.
    The pool is scripted with exactly one answer, so a resend that submitted the word
    twice would ask for a second and fail here rather than quietly double the card."""
    with live_app(settings, monkeypatch, handles=[FakeHandle([answer(ARTICLE)])]) as app:
        page.goto(app.url)
        expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()
        page.context.set_offline(True)
        page.locator("#word").fill(WORD)
        page.get_by_role("button", name="Analyse").click()
        expect(page.get_by_text("the word is saved and will be sent later")).to_be_visible()

        page.context.set_offline(False)

        expect(page.locator(".entry-text")).to_contain_text(
            "the finished analysis",
            timeout=RECONNECT_TIMEOUT_MS,
        )
        articles = len(app.broker.stream_calls) - len(app.broker.attestation_calls)
        assert articles == 1


def test_a_page_reloaded_mid_answer_picks_the_entry_back_up(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A reload throws away everything the page knew and opens a new event stream onto
    an answer already half delivered. What was written so far has to come back with the
    entry, and the rest has to arrive on the new stream."""
    gate = Gate()
    with live_app(
        settings,
        monkeypatch,
        handles=[FakeHandle([answer(ARTICLE)], hold=gate.wait)],
    ) as app:
        submit(page, app.url)
        expect(page.locator(".entry-text")).to_contain_text("the finished analysis")

        page.reload()

        expect(page.locator(".entry-text")).to_contain_text("the finished analysis")
        expect(page.locator(".working.pending")).to_be_visible()

        gate.open()

        expect(page.locator(".delete-card")).to_be_visible()
        expect(page.locator(".working.pending")).to_have_count(0)


def test_a_second_page_open_on_the_same_server_is_told_the_same_answer(
    page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The event stream fans out to whoever is listening — a phone left open beside the
    laptop is the ordinary case. A page that did not submit the word still has to be
    shown it, or it sits on a rail that never moves again."""
    gate = Gate()
    with live_app(
        settings,
        monkeypatch,
        handles=[FakeHandle([answer(ARTICLE)], hold=gate.wait)],
    ) as app:
        onlooker = page.context.new_page()
        onlooker.goto(app.url)
        submit(page, app.url)
        expect(page.locator(".entry-text")).to_contain_text("the finished analysis")

        gate.open()

        expect(onlooker.locator(".entry-text")).to_contain_text("the finished analysis")
        expect(onlooker.locator(".delete-card")).to_be_visible()
        onlooker.close()


@pytest.mark.parametrize(
    ("fail", "hint", "heading"),
    [
        (
            lambda route: route.abort("namenotresolved"),
            "The server isn't answering",
            "Can't reach the server.",
        ),
        (
            lambda route: route.fulfill(status=502, body=""),
            "echo-words isn't running on the server",
            "The server is on, but echo-words isn't running on it.",
        ),
    ],
    ids=["tailscale-off", "app-down"],
)
def test_a_server_that_fails_at_once_is_named_and_the_word_still_goes_out(
    unrouted_worker_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    fail: Callable[[Route], None],
    hint: str,
    heading: str,
) -> None:
    """A name Tailscale is not there to resolve and a VM whose app is down both fail at
    once, and differently: the hint and the status screen have to say which, and the
    word typed meanwhile still has to become one card when the server is back."""
    page = unrouted_worker_page
    with live_app(settings, monkeypatch, handles=[FakeHandle([answer(ARTICLE)])]) as app:
        page.goto(app.url)
        expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()
        page.route("**/api/words", fail)
        page.route("**/api/status", fail)

        _type_word(page)

        expect(page.locator(".hint")).to_contain_text(hint)
        expect(page.locator(".hint")).to_contain_text("the word is saved and will be sent later")
        expect(page.get_by_test_id("status-alert")).to_be_visible()
        page.get_by_test_id("what-to-check").click()
        expect(page.get_by_test_id("server-reach").locator("h2")).to_have_text(heading)

        _bring_server_back(page)

        expect(page.locator(".entry-text")).to_contain_text(
            "the finished analysis",
            timeout=RECONNECT_TIMEOUT_MS,
        )
        expect(page.get_by_test_id("status-alert")).to_have_count(0)
        assert _articles(app) == 1


def test_a_server_that_never_answers_stops_the_wait_and_says_so(
    unrouted_worker_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stopped VM behind a connected Tailscale does not refuse the request, it never
    answers it, and the browser's own limit is a minute or more. The send has to give
    up on its own time limit and tell the reader the server is silent."""
    page = unrouted_worker_page
    with live_app(settings, monkeypatch, handles=[FakeHandle([answer(ARTICLE)])]) as app:
        page.clock.install()
        page.goto(app.url)
        expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()
        page.route("**/api/words", lambda route: None)
        page.route("**/api/status", lambda route: None)

        _type_word(page)
        expect(page.get_by_role("button", name="Analyse")).to_be_disabled()
        page.clock.run_for(SUBMIT_TIMEOUT_MS)

        expect(page.locator(".hint")).to_contain_text("The server isn't answering")
        expect(page.get_by_test_id("status-alert")).to_be_visible()
        page.get_by_test_id("what-to-check").click()
        page.clock.run_for(STATUS_TIMEOUT_MS)
        expect(page.get_by_test_id("server-reach").locator("h2")).to_have_text(
            "The server isn't answering."
        )

        _bring_server_back(page)

        expect(page.locator(".entry-text")).to_contain_text(
            "the finished analysis",
            timeout=RECONNECT_TIMEOUT_MS,
        )
        assert _articles(app) == 1


def test_a_word_whose_receipt_came_too_late_is_one_entry_after_the_resend(
    unrouted_worker_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The time limit can fire after the server already took the word. The resend
    carries the same request id, so it has to land on the entry the first send made:
    the pool holds exactly one answer, and a second job would fail asking for another."""
    page = unrouted_worker_page
    with live_app(settings, monkeypatch, handles=[FakeHandle([answer(ARTICLE)])]) as app:
        page.clock.install()
        page.goto(app.url)
        expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()
        late: list[Route] = []

        def deliver_too_late(route: Route) -> None:
            route.fetch()
            late.append(route)

        page.route("**/api/words", deliver_too_late)

        _type_word(page)
        page.clock.run_for(SUBMIT_TIMEOUT_MS)
        expect(page.locator(".hint")).to_contain_text("the word is saved and will be sent later")
        _wait_until(page, lambda: bool(late))

        _bring_server_back(page)

        expect(page.locator(".entry-text")).to_contain_text(
            "the finished analysis",
            timeout=RECONNECT_TIMEOUT_MS,
        )
        expect(page.locator(".chips .chip")).to_have_count(1)
        assert _articles(app) == 1


def test_a_word_waiting_on_an_unreachable_server_is_sent_when_the_app_is_returned_to(
    unrouted_worker_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An app on the home screen is returned to, not reopened, and the phone never went
    offline, so neither an open nor an online event comes. The waiting word is named on
    the words screen until the server has taken it, whatever the reader types meanwhile."""
    page = unrouted_worker_page
    with live_app(settings, monkeypatch, handles=[FakeHandle([answer(ARTICLE)])]) as app:
        _queue_word_out_of_reach(page, app.url)
        waiting = page.get_by_test_id("waiting-words")
        expect(waiting).to_have_text(f"Waiting to send: {WORD}")
        page.locator("#word").fill("something else")
        expect(waiting).to_have_text(f"Waiting to send: {WORD}")

        page.unroute_all(behavior="ignoreErrors")
        _leave_and_return(page)

        expect(page.locator(".entry-text")).to_contain_text(
            "the finished analysis",
            timeout=RECONNECT_TIMEOUT_MS,
        )
        expect(waiting).to_have_count(0)
        expect(page.locator(".chips .chip")).to_have_count(1)
        assert _articles(app) == 1


def test_a_word_the_device_has_no_room_for_stays_in_the_field(
    unrouted_worker_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Browser storage runs out while a word is waiting in it. The next word cannot be
    saved, so it must not be named as waiting: the reload would lose it. The word saved
    before outlives the failed write, in storage as on the screen, and is still sent."""
    page = unrouted_worker_page
    later = "Fenster"
    with live_app(settings, monkeypatch, handles=[FakeHandle([answer(ARTICLE)])]) as app:
        _queue_word_out_of_reach(page, app.url)
        page.evaluate("""() => {
            for (let size = 1 << 20; size; size >>= 1) {
                try {
                    for (let at = 0; ; at += 1) {
                        localStorage.setItem(`filler-${size}-${at}`, 'x'.repeat(size));
                    }
                } catch {}
            }
        }""")

        page.locator("#word").fill(later)
        page.get_by_role("button", name="Analyse").click()

        expect(page.locator(".hint")).to_contain_text("this device has no room to save it")
        expect(page.locator("#word")).to_have_value(later)
        waiting = page.get_by_test_id("waiting-words")
        expect(waiting).to_have_text(f"Waiting to send: {WORD}")
        page.reload()
        expect(waiting).to_have_text(f"Waiting to send: {WORD}")

        page.unroute_all(behavior="ignoreErrors")
        _leave_and_return(page)

        expect(page.locator(".entry-text")).to_contain_text(
            "the finished analysis",
            timeout=RECONNECT_TIMEOUT_MS,
        )
        expect(waiting).to_have_count(0)
        assert _articles(app) == 1


def test_a_word_waiting_on_an_app_left_open_is_sent_once_the_server_answers(
    unrouted_worker_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing need happen on the page at all: while a word waits and the app is on
    screen, it asks the server again by itself, and the first answer sends the word."""
    page = unrouted_worker_page
    with live_app(settings, monkeypatch, handles=[FakeHandle([answer(ARTICLE)])]) as app:
        page.clock.install()
        _queue_word_out_of_reach(page, app.url)
        waiting = page.get_by_test_id("waiting-words")

        with page.expect_request("**/api/words"):
            page.clock.run_for(RECHECK_INTERVAL_MS)
        expect(waiting).to_have_text(f"Waiting to send: {WORD}")

        page.unroute_all(behavior="ignoreErrors")
        page.clock.run_for(RECHECK_INTERVAL_MS)

        expect(page.locator(".entry-text")).to_contain_text(
            "the finished analysis",
            timeout=RECONNECT_TIMEOUT_MS,
        )
        expect(waiting).to_have_count(0)
        assert _articles(app) == 1


def test_a_word_typed_once_the_server_is_back_goes_out_behind_the_one_waiting(
    unrouted_worker_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The first word typed after the outage would otherwise reach the server before the
    one saved during it, and the cards would come out of the order they were typed in."""
    page = unrouted_worker_page
    later = "Fenster"
    with live_app(
        settings,
        monkeypatch,
        handles=[FakeHandle([answer(ARTICLE)]), FakeHandle([answer(ARTICLE, word=later)])],
    ) as app:
        _queue_word_out_of_reach(page, app.url)

        page.unroute_all(behavior="ignoreErrors")
        page.locator("#word").fill(later)
        page.get_by_role("button", name="Analyse").click()

        expect(page.locator(".chips .chip")).to_have_count(2)
        expect(page.get_by_test_id("waiting-words")).to_have_count(0)
        recent = page.request.get(f"{app.url}/api/words/recent").json()
        assert [entry["word"] for entry in recent] == [later, WORD]


def _rendered_lines(element: Locator) -> int:
    return element.evaluate("""element => {
        const range = document.createRange();
        range.selectNodeContents(element);
        return new Set([...range.getClientRects()].map((rect) => Math.round(rect.top))).size;
    }""")


def _queue_passage_out_of_reach(page: Page, url: str, passage: str) -> None:
    page.set_viewport_size(PHONE)
    page.goto(url)
    expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()
    page.route("**/api/words", lambda route: route.abort("namenotresolved"))
    page.locator("#word").fill(passage)
    page.get_by_role("button", name="Analyse").click()
    expect(page.get_by_test_id("waiting-words")).to_be_visible()


def test_a_long_passage_waiting_to_be_sent_is_named_on_one_line(
    unrouted_worker_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A waiting passage can run to hundreds of characters, and the line naming it sits
    between the input and the cards: it stays one line, and a phone shows no title, so a
    word queued behind the passage is still in sight."""
    page = unrouted_worker_page
    passage = " ".join(["Er steht jeden Morgen um sechs auf."] * 12)
    with live_app(settings, monkeypatch) as app:
        _queue_passage_out_of_reach(page, app.url, passage)
        page.locator("#word").fill("ledig")
        page.get_by_role("button", name="Analyse").click()

        waiting = page.get_by_test_id("waiting-words")
        expect(waiting).to_have_attribute("title", f"Waiting to send: {passage}, ledig")
        expect(waiting).to_have_text("Waiting to send: Er steht jeden M…, ledig")
        assert _rendered_lines(waiting) == 1
        assert waiting.evaluate("line => line.scrollWidth <= line.clientWidth")


def test_a_refused_long_passage_is_named_on_one_line_until_it_is_dismissed(
    unrouted_worker_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A passage over the length limit is refused only once the queue sends it. Its
    refusal sits between the input and the cards like the waiting line, so it takes one
    line with the button that dismisses it, and nothing but that button takes it away."""
    page = unrouted_worker_page
    passage = " ".join(["Er steht jeden Morgen um sechs auf."] * 15)
    too_long = "This text is too long: no more than 500 characters."
    with live_app(settings, monkeypatch) as app:
        _queue_passage_out_of_reach(page, app.url, passage)
        page.unroute_all(behavior="ignoreErrors")
        _leave_and_return(page)

        refusal = page.get_by_test_id("refused-word")
        said = refusal.locator(".refused-text")
        expect(said).to_have_attribute(
            "title", f"The server did not accept “{passage}”: {too_long}"
        )
        expect(said).to_contain_text("The server did not accept “Er steht jeden M…”")
        expect(page.get_by_test_id("waiting-words")).to_have_count(0)
        assert _rendered_lines(said) == 1
        dismiss = refusal.get_by_role("button", name="Dismiss")
        expect(dismiss).to_be_visible()
        row, button, text = refusal.bounding_box(), dismiss.bounding_box(), said.bounding_box()
        assert row and button and text
        assert button["x"] + button["width"] <= row["x"] + row["width"] + 0.5
        assert (
            button["y"] < text["y"] + text["height"] and text["y"] < button["y"] + button["height"]
        )

        page.reload()
        expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()
        expect(refusal).to_have_count(1)

        dismiss.click()
        expect(refusal).to_have_count(0)
        page.reload()
        expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()
        expect(refusal).to_have_count(0)


@pytest.mark.parametrize("server_seen_back", ["app-returned-to", "next-word-answered"])
def test_an_event_stream_given_up_while_the_app_was_down_is_opened_again(
    unrouted_worker_page: Page,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    server_seen_back: str,
) -> None:
    """Tailscale serve answers the event stream 502 while echo-words is down, and the
    browser gives up on a stream answered so, for good. Answers reach the page over
    nothing else: once the server is seen answering, the stream is opened again, or the
    card waits on an answer the server finished long ago."""
    # WebKit reports a stream open only on its first bytes, and the catch-up waits on that.
    monkeypatch.setattr("echo_words.api_words.SSE_KEEP_ALIVE_SECONDS", KEEP_ALIVE_SECONDS)
    page = unrouted_worker_page
    with live_app(settings, monkeypatch, handles=[FakeHandle([answer(ARTICLE)])]) as app:
        refused: list[Route] = []

        def app_down(route: Route) -> None:
            route.fulfill(status=502, body="")
            refused.append(route)

        page.route("**/api/events", app_down)
        page.goto(app.url)
        expect(page.get_by_role("tab", name="English", exact=True)).to_be_visible()
        _wait_until(page, lambda: bool(refused))
        if server_seen_back == "app-returned-to":
            page.route("**/api/words", lambda route: route.abort("namenotresolved"))
            _type_word(page)
            expect(page.get_by_test_id("waiting-words")).to_have_text(f"Waiting to send: {WORD}")
            page.unroute_all(behavior="ignoreErrors")
            _leave_and_return(page)
        else:
            page.unroute_all(behavior="ignoreErrors")
            _type_word(page)

        expect(page.locator(".delete-card")).to_be_visible(timeout=RECONNECT_TIMEOUT_MS)
        expect(page.locator(".entry-text")).to_contain_text("the finished analysis")
        expect(page.locator(".working.pending")).to_have_count(0)
        expect(page.get_by_test_id("waiting-words")).to_have_count(0)
        assert _articles(app) == 1


def test_repeated_offline_dictionary_choice_is_queued_once_in_the_original_language(
    unrouted_worker_page,
    settings,
    monkeypatch,
):
    page = unrouted_worker_page
    lookups = []

    async def choices(word, language):
        lookups.append((word, language.code))
        return ["Straße", "Strafe"]

    with live_app(
        settings,
        monkeypatch,
        choices=choices,
        handles=[
            FakeHandle([answer("refused", "Strase")]),
            FakeHandle([answer("selected", "Straße")]),
        ],
        attestation='{"used": false, "where": ""}',
    ) as app:
        page.goto(app.url)
        page.get_by_test_id("lang-de").click()
        page.locator("#word").fill("?Strase")
        page.get_by_role("button", name="Analyse").click()
        choice = page.get_by_role("button", name="Straße", exact=True)
        expect(choice).to_be_visible()
        page.route("**/api/words", lambda route: route.abort("namenotresolved"))
        choice.click()
        expect(page.get_by_test_id("waiting-words")).to_have_text("Waiting to send: Straße")
        choice.click()
        expect(page.get_by_test_id("waiting-words")).to_have_text("Waiting to send: Straße")
        page.get_by_test_id("lang-en").click()
        _bring_server_back(page)
        expect(page.get_by_test_id("waiting-words")).to_have_count(0, timeout=RECONNECT_TIMEOUT_MS)
        page.get_by_test_id("lang-de").click()
        page.get_by_role("tab", name="Straße", exact=True).click()
        expect(page.locator(".notice-text")).to_have_text(
            "“Straße” — the model does not vouch for this word."
        )
        expect(page.locator(".choice")).to_have_count(0)
        assert lookups == [("Strase", "de")]
        assert _articles(app) == 2
