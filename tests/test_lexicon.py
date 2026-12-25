"""The dictionary lookup: what counts as absent, and what counts as no answer."""

import httpx
import pytest

from echo_words.__about__ import USER_AGENT, __version__
from echo_words.languages import Language
from echo_words.lexicon import Wikipedia, Wiktionary

pytestmark = pytest.mark.anyio


def responder(pages: dict[str, object]):
    """A transport answering every wiki from one script, keyed by wiki subdomain."""
    asked: list[tuple[str, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        wiki = request.url.host.split(".")[0]
        title = request.url.params["titles"]
        asked.append((wiki, title))
        answer = pages.get(wiki)
        if isinstance(answer, int):
            return httpx.Response(answer)
        found = bool(answer) and title in answer
        page = {"1": {"title": title}} if found else {"-1": {"missing": "", "title": title}}
        return httpx.Response(200, json={"query": {"pages": page}})

    return handle, asked


@pytest.fixture
def wiktionary(monkeypatch):
    def build(pages):
        handle, asked = responder(pages)
        original = httpx.AsyncClient

        def client(**kwargs):
            return original(transport=httpx.MockTransport(handle), **kwargs)

        monkeypatch.setattr("echo_words.lexicon.httpx.AsyncClient", client)
        return Wiktionary(), asked

    return build


async def test_a_wording_the_source_wiki_documents_is_found(languages, wiktionary):
    lookup, asked = wiktionary({"de": ["Kummerspeck"]})

    assert await lookup.documents("Kummerspeck", languages["de"]) is True
    # The English wiki is not asked once the source wiki has answered.
    assert asked == [("de", "Kummerspeck")]


async def test_the_english_wiki_covers_what_the_source_wiki_has_not(languages, wiktionary):
    """It documents every language, and the two together are what the coverage
    measurement rests on: neither wiki alone has all of the registered words."""
    lookup, asked = wiktionary({"de": [], "en": ["Kübel"]})

    assert await lookup.documents("Kübel", languages["de"]) is True
    assert [wiki for wiki, _title in asked] == ["de", "en"]


async def test_a_wording_no_wiki_documents_is_absent(languages, wiktionary):
    lookup, _asked = wiktionary({"sr": [], "en": []})

    assert await lookup.documents("змркалица", languages["sr"]) is False


async def test_an_unreachable_wiki_says_nothing_about_the_word(languages, wiktionary):
    """An absent answer is not an absent word. Reporting a miss on a service outage
    would tell the reader their real word is not one, on our own failure."""
    lookup, _asked = wiktionary({"sr": 503, "en": 503})

    assert await lookup.documents("инат", languages["sr"]) is None


async def test_one_wiki_answering_absent_and_the_other_failing_is_not_a_miss(
    languages,
    wiktionary,
):
    lookup, _asked = wiktionary({"sr": [], "en": 429})

    assert await lookup.documents("вратити се", languages["sr"]) is None


async def test_a_serbian_headword_only_the_serbo_croatian_wiki_has_is_documented(
    languages,
    wiktionary,
):
    """`pregorijevati` is on neither the Serbian nor the English wiki, only on sh."""
    lookup, asked = wiktionary({"sr": [], "sh": ["pregorijevati"], "en": []})

    assert await lookup.documents("pregorijevati", languages["sr"]) is True
    assert asked == [("sr", "pregorijevati"), ("sr", "прегоријевати"), ("sh", "pregorijevati")]


async def test_a_latin_wording_the_serbian_wiki_has_only_in_cyrillic_is_documented(
    languages,
    wiktionary,
):
    lookup, asked = wiktionary({"sr": ["прозор"], "sh": [], "en": []})

    assert await lookup.documents("prozor", languages["sr"]) is True
    assert asked == [("sr", "prozor"), ("sr", "прозор")]


async def test_a_serbian_wording_no_wiki_has_in_either_script_is_absent(languages, wiktionary):
    lookup, asked = wiktionary({"sr": [], "sh": [], "en": []})

    assert await lookup.documents("bookshelfski", languages["sr"]) is False
    assert [wiki for wiki, _title in asked] == ["sr", "sr", "sh", "sh", "en", "en"]


async def test_a_failing_serbo_croatian_wiki_and_misses_elsewhere_is_not_a_miss(
    languages,
    wiktionary,
):
    lookup, asked = wiktionary({"sr": [], "sh": 503, "en": []})

    assert await lookup.documents("pregorijevati", languages["sr"]) is None
    assert asked == [("sr", "pregorijevati"), ("sr", "прегоријевати"), ("sh", "pregorijevati")]


async def test_a_failing_wiki_ends_the_lookup_without_asking_the_rest(languages, wiktionary):
    """Every wiki is one Wikimedia infrastructure: asking the others after a failure
    would only hold the entry's final state for their timeouts."""
    lookup, asked = wiktionary({"sr": 503, "sh": ["pregorijevati"], "en": ["pregorijevati"]})

    assert await lookup.documents("pregorijevati", languages["sr"]) is None
    assert asked == [("sr", "pregorijevati")]


async def test_a_cyrillic_serbian_headword_is_asked_of_the_serbo_croatian_wiki_in_latin(
    languages,
    wiktionary,
):
    lookup, asked = wiktionary({"sr": [], "sh": ["pregorijevati"], "en": []})

    assert await lookup.documents("прегоријевати", languages["sr"]) is True
    assert asked == [
        ("sr", "прегоријевати"),
        ("sr", "pregorijevati"),
        ("sh", "прегоријевати"),
        ("sh", "pregorijevati"),
    ]


@pytest.mark.parametrize("code", ["hr", "bs"])
async def test_croatian_and_bosnian_ask_the_serbo_croatian_wiki(code, wiktionary):
    lookup, asked = wiktionary({code: [], "sh": ["pregorijevati"], "en": []})
    language = Language(code=code, name=code, deck=f"{code}::Vocabulary", script="latin")

    assert await lookup.documents("pregorijevati", language) is True
    assert asked == [(code, "pregorijevati"), ("sh", "pregorijevati")]


async def test_a_language_outside_the_serbo_croatian_group_never_asks_it(languages, wiktionary):
    lookup, asked = wiktionary({"de": [], "sh": ["Fahrradsuppe"], "en": []})

    assert await lookup.documents("Fahrradsuppe", languages["de"]) is False
    assert asked == [("de", "Fahrradsuppe"), ("en", "Fahrradsuppe")]


async def test_an_english_word_is_asked_of_one_wiki_only(languages, wiktionary):
    lookup, asked = wiktionary({"en": []})

    assert await lookup.documents("bookshelfy", languages["en"]) is False
    assert asked == [("en", "bookshelfy")]


async def test_a_wording_is_asked_about_once_per_process(languages, wiktionary):
    lookup, asked = wiktionary({"en": ["ledge"]})

    assert await lookup.documents("ledge", languages["en"]) is True
    assert await lookup.documents("ledge", languages["en"]) is True
    assert len(asked) == 1


@pytest.mark.parametrize(
    "answer",
    [
        None,
        {},
        {"pages": None},
        {"pages": {}},
        {"pages": []},
        {"pages": {"1": None}},
        {"pages": {"1": "ledge"}},
        {"pages": {"1": {}}},
    ],
)
async def test_a_malformed_page_map_is_unknown_and_asked_again(languages, monkeypatch, answer):
    answers = [answer, {"pages": {"1": {"title": "ledge"}}}]
    original = httpx.AsyncClient

    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"query": answers.pop(0)})

    monkeypatch.setattr(
        "echo_words.lexicon.httpx.AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handle), **kwargs),
    )
    lookup = Wiktionary()

    assert await lookup.documents("ledge", languages["en"]) is None
    assert await lookup.documents("ledge", languages["en"]) is True


async def test_an_empty_wording_is_not_asked_about(languages, wiktionary):
    lookup, asked = wiktionary({"en": []})

    assert await lookup.documents("   ", languages["en"]) is None
    assert asked == []


def encyclopedia(payload, asked, queried=None):
    """A transport answering the Wikipedia search, per searched string where scripted."""

    def handle(request: httpx.Request) -> httpx.Response:
        wanted = request.url.params["srsearch"].strip('"')
        asked.append(wanted)
        if queried is not None:
            queried.append(str(request.url))
        answer = payload.get(wanted, payload) if isinstance(payload, dict) else payload
        if isinstance(answer, int):
            return httpx.Response(answer)
        return httpx.Response(200, json={"query": answer})

    return handle


@pytest.fixture
def wikipedia(monkeypatch):
    def build(payload, queried=None):
        asked: list[str] = []
        original = httpx.AsyncClient

        def client(**kwargs):
            transport = httpx.MockTransport(encyclopedia(payload, asked, queried))
            return original(transport=transport, **kwargs)

        monkeypatch.setattr("echo_words.lexicon.httpx.AsyncClient", client)
        return Wikipedia(), asked

    return build


async def test_usage_reports_the_count_and_what_it_found(languages, wikipedia):
    """The count is the whole answer: every invented wording measured occurs nought
    times, and every real one at least six, so the reader can read it themselves."""
    lookup, _asked = wikipedia(
        {
            "водити рачуна": {
                "searchinfo": {"totalhits": 249},
                "search": [
                    {"snippet": 'неопходно је <span class="searchmatch">водити</span> рачуна'},
                ],
            },
            "voditi računa": {"searchinfo": {"totalhits": 0}, "search": []},
        },
    )

    found = await lookup.usage("водити рачуна", languages["sr"])

    assert found.hits == 249
    # The search markup marks the match and is not ours to keep.
    assert found.examples == ["неопходно је водити рачуна"]
    assert found.search_url.startswith("https://duckduckgo.com/?q=")


async def test_the_way_out_of_the_warning_is_a_web_search_for_the_exact_wording(
    languages,
    wikipedia,
):
    """The encyclopedia is the source that just answered nought, and its register
    carries no slang — `иде ми се` is the residual false warning it cannot settle."""
    queried: list[str] = []
    lookup, _asked = wikipedia({"searchinfo": {"totalhits": 0}, "search": []}, queried)

    found = await lookup.usage("иде ми се", languages["sr"])

    assert found.search_url == (
        "https://duckduckgo.com/?q=%22%D0%B8%D0%B4%D0%B5+%D0%BC%D0%B8+%D1%81%D0%B5%22"
    )
    # The count itself is still asked of Wikipedia; only the reader's way out moved.
    assert all(url.startswith("https://sr.wikipedia.org/w/api.php") for url in queried)
    assert all("list=search" in url for url in queried)


async def test_a_two_script_language_is_counted_in_both(languages, wikipedia):
    """The search matches an exact string, so one script counts a fraction of the use:
    `прозор` occurs ten times as often as `prozor`, and a note may carry either."""
    lookup, asked = wikipedia(
        {
            "svraka": {"searchinfo": {"totalhits": 3}, "search": [{"snippet": "gnijezdo"}]},
            "сврака": {"searchinfo": {"totalhits": 87}, "search": [{"snippet": "гнездо"}]},
        },
    )

    found = await lookup.usage("svraka", languages["sr"])

    assert found.hits == 90
    assert asked == ["svraka", "сврака"]


async def test_a_one_script_language_is_asked_once(languages, wikipedia):
    lookup, asked = wikipedia({"searchinfo": {"totalhits": 12}, "search": []})

    await lookup.usage("ledge", languages["en"])

    assert asked == ["ledge"]


async def test_usage_of_a_wording_nobody_writes_is_nought(languages, wikipedia):
    lookup, _asked = wikipedia({"searchinfo": {"totalhits": 0}, "search": []})

    found = await lookup.usage("bookshelfy", languages["en"])

    assert found.hits == 0
    assert found.examples == []


async def test_an_unreachable_encyclopedia_reports_nothing(languages, wikipedia):
    """Nought occurrences and no answer read the same to a reader and mean opposite
    things, so a failed lookup must never be shown as an empty one."""
    lookup, _asked = wikipedia(429)

    assert await lookup.usage("инат", languages["sr"]) is None


async def test_one_script_failing_leaves_the_count_the_other_gave(languages, wikipedia):
    """A second script is extra evidence, not a precondition: losing it must not turn
    a wording the encyclopedia does have into one it says nothing about."""
    lookup, _asked = wikipedia(
        {
            "клупа": {"searchinfo": {"totalhits": 298}, "search": []},
            "klupa": 429,
        },
    )

    found = await lookup.usage("клупа", languages["sr"])

    assert found.hits == 298


@pytest.mark.parametrize("failing", ["klupa", "клупа"])
async def test_a_positive_count_stands_whichever_script_failed(languages, wikipedia, failing):
    counted = {"searchinfo": {"totalhits": 298}, "search": []}
    lookup, asked = wikipedia({"klupa": counted, "клупа": counted, failing: 429})

    found = await lookup.usage("klupa", languages["sr"])

    assert found.hits == 298
    assert asked == ["klupa", "клупа"]


@pytest.mark.parametrize("failing", ["zmrkalica", "змркалица"])
@pytest.mark.parametrize("failure", [429, {"searchinfo": {"totalhits": None}, "search": []}])
async def test_nought_in_one_script_and_no_answer_in_the_other_is_unknown(
    languages,
    wikipedia,
    failing,
    failure,
):
    nought = {"searchinfo": {"totalhits": 0}, "search": []}
    lookup, _asked = wikipedia({"zmrkalica": nought, "змркалица": nought, failing: failure})

    assert await lookup.usage("zmrkalica", languages["sr"]) is None


@pytest.mark.parametrize(
    "answer",
    [
        {"search": []},
        {"searchinfo": None, "search": []},
        {"searchinfo": {}, "search": []},
        {"searchinfo": {"totalhits": None}, "search": []},
        {"searchinfo": {"totalhits": "many"}, "search": []},
        {"searchinfo": {"totalhits": False}, "search": []},
        {"searchinfo": {"totalhits": -1}, "search": []},
        {"searchinfo": {"totalhits": 0}, "search": None},
        {"searchinfo": {"totalhits": 0}, "search": [{"snippet": None}]},
        ["not", "an", "object"],
        None,
    ],
)
async def test_a_malformed_search_answer_is_unknown_and_never_nought(
    languages,
    wikipedia,
    answer,
):
    lookup, asked = wikipedia({"bookshelfy": answer})

    assert await lookup.usage("bookshelfy", languages["en"]) is None
    assert asked == ["bookshelfy"]


async def test_an_empty_wording_is_not_searched_for(languages, wikipedia):
    lookup, _asked = wikipedia({"searchinfo": {"totalhits": 0}, "search": []})

    assert await lookup.usage("  ", languages["en"]) is None


def agents_sent(monkeypatch, answer):
    """Every lookup answered with one query result, and the agent each request named."""
    agents: list[str | None] = []
    original = httpx.AsyncClient

    def handle(request: httpx.Request) -> httpx.Response:
        agents.append(request.headers.get("user-agent"))
        return httpx.Response(200, json={"query": answer})

    def client(**kwargs):
        return original(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr("echo_words.lexicon.httpx.AsyncClient", client)
    return agents


def assert_names_the_app(agents):
    assert agents
    assert all(agent == USER_AGENT for agent in agents)
    assert USER_AGENT.startswith(f"echo-words/{__version__} ")
    assert "https://github.com/andgineer/echo-words" in USER_AGENT


async def test_a_dictionary_lookup_names_the_app_and_where_to_reach_it(languages, monkeypatch):
    """Wikimedia refuses an agent with no contact, and a refused lookup reads as one
    that never answered, so the absence warning would silently never appear."""
    agents = agents_sent(monkeypatch, {"pages": {"-1": {"missing": "", "title": "Fahrradsuppe"}}})

    assert await Wiktionary().documents("Fahrradsuppe", languages["de"]) is False
    assert len(agents) == 2
    assert_names_the_app(agents)


async def test_an_encyclopedia_search_names_the_app_and_where_to_reach_it(
    languages,
    monkeypatch,
):
    agents = agents_sent(monkeypatch, {"searchinfo": {"totalhits": 0}, "search": []})

    assert (await Wikipedia().usage("bookshelfy", languages["en"])).hits == 0
    assert len(agents) == 1
    assert_names_the_app(agents)
