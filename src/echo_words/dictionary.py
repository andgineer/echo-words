"""Independent evidence for a submitted word and, if available, a proposed correction."""

import asyncio
import json
import re
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from echo_words.__about__ import USER_AGENT
from echo_words.definitions import (
    UNKNOWN,
    Evidence,
    is_word,
    normalize_candidate,
    read_definitions,
    read_serbian_noun,
    sections,
)
from echo_words.languages import CYRILLIC, LATIN, Language
from echo_words.lexicon import (
    CACHE_LIMIT,
    SERBO_CROATIAN_WIKI,
    UNIVERSAL_WIKI,
    WIKIPEDIA_URL,
    WIKTIONARY_URL,
    usage_search_url,
)
from echo_words.scripts import letter_script, other_script
from echo_words.speller import Guesses
from echo_words.spellings import (
    MIN_FUZZY_LENGTH,
    MIN_GUESS_LENGTH,
    TextMatch,
    highlights,
    in_script,
    rank_matches,
    rank_titles,
)
from echo_words.wording import validate_word

BUDGET_SECONDS = 2.0
MAX_BYTES = 1024 * 1024
CONCURRENCY = 2
_BACKOFF_SECONDS = 5.0
# A title search slower than this share of the budget is given up, so that Hunspell's
# guesses can still be checked.
_TITLES_SHARE = 0.6
_TITLE_LIMIT = 10
_READING_LIMIT = 3
# The Bosnian Wiktionary has no articles.
_TITLE_WIKIS = {"bs": SERBO_CROATIAN_WIKI}
_LOOKUP_ERRORS = (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError, RecursionError)
_UZBEK_LETTER = re.compile("(?<=[og])'", re.IGNORECASE)
type _Key = tuple[str, str]
type _Hits = tuple[tuple[str, int], ...]
type Guess = Callable[[str, Language], Awaitable[Guesses]]


@dataclass(frozen=True)
class Recovery:
    choices: list[str]
    matches: tuple[TextMatch, ...] = ()
    search_url: str | None = None


@dataclass(frozen=True)
class Suggestions:
    titles: tuple[str, ...] = ()
    direct: bool = False


@dataclass(frozen=True)
class Headword:
    wiki: str
    title: str
    revision: int


@dataclass(frozen=True)
class Reading:
    submitted: Evidence = UNKNOWN
    correction: Evidence = UNKNOWN


@dataclass
class _Pending[T]:
    task: asyncio.Task[T]
    readers: int = 0


async def _shared[T](
    pending: dict[_Key, _Pending[T]],
    key: _Key,
    fetch: Callable[[], Coroutine[Any, Any, T]],
) -> T:
    if key not in pending:
        pending[key] = _Pending(asyncio.create_task(fetch()))
    work = pending[key]
    work.readers += 1
    try:
        return await asyncio.shield(work.task)
    finally:
        # Cancellation belongs to one job. Only the last reader can abandon the request.
        work.readers -= 1
        if not work.readers:
            del pending[key]
            work.task.cancel()


@asynccontextmanager
async def _alongside[T](work: Coroutine[Any, Any, T]) -> AsyncIterator[asyncio.Task[T]]:
    """Run work that stops when the block does, and is over before the block is left."""
    task = asyncio.create_task(work)
    try:
        yield task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _remember[T](cache: OrderedDict[_Key, T], key: _Key, value: T) -> None:
    cache[key] = value
    if len(cache) > CACHE_LIMIT:
        cache.popitem(last=False)


def _scripts(word: str, language: Language) -> list[str]:
    titles = [word]
    if language.code == "uz" and "'" in word:
        # A keyboard's apostrophe stands for both the letters oʻ and gʻ and the separate mark ʼ.
        titles.append(_UZBEK_LETTER.sub("ʻ", word).replace("'", "ʼ"))
    other = other_script(word, language)
    # Script conversion casefolds its input, so exclude expansions such as ß to ss.
    if (
        language.code == "sr"
        and other.isalpha()
        and letter_script(other[0]) != letter_script(word[0])
        and word.lower() == word.casefold()
        and validate_word(other, language) is None
    ):
        titles.append(other.capitalize() if word[0].isupper() else other)
    return titles


def _serbian_spellings(titles: list[str], language: Language) -> dict[str, str]:
    if language.code != "sr":
        return {}
    return {
        spelling: title
        for title in titles
        for spelling in _scripts(title, language)
        if letter_script(spelling[0]) == CYRILLIC
    }


def _titles(word: str, language: Language) -> list[str]:
    titles = _scripts(word, language)
    for title in titles.copy():
        initial = title[0].swapcase()
        # Uppercasing ß produces two letters, a different title.
        if len(initial) == 1 and initial != title[0]:
            titles.append(initial + title[1:])
    return titles


def _read_page(page: dict, language: Language, wiki: str) -> Evidence:
    if page.get("missing") is True or "redirect" in page:
        return UNKNOWN
    (revision,) = page["revisions"]
    number = revision["revid"]
    slot = revision["slots"]["main"]
    if type(number) is not int or number <= 0 or slot["contentmodel"] != "wikitext":
        raise ValueError("invalid revision")
    read = read_serbian_noun if wiki == "sr" else read_definitions
    return read(page["title"], number, slot["content"], language)


def _pages(data: dict, titles: list[str]) -> dict[str, dict]:
    query = data["query"]
    if data.get("batchcomplete") is not True or "redirects" in query or "warnings" in data:
        raise ValueError("incomplete revision query")
    pages = query["pages"]
    indexed = {page["title"]: page for page in pages if page["ns"] == 0}
    if len(indexed) != len(pages) or indexed.keys() != set(titles):
        raise ValueError("unexpected page titles")
    return indexed


def _revisions(titles: list[str]) -> dict[str, str]:
    return {
        "prop": "revisions",
        "titles": "|".join(titles),
        "rvprop": "ids|content",
        "rvslots": "main",
    }


def _prefix_titles(data: dict) -> list[str]:
    results = data["query"]["prefixsearch"]
    if not isinstance(results, list) or len(results) > _TITLE_LIMIT or "warnings" in data:
        raise ValueError("invalid prefix search")
    return [r["title"] for r in results if r["ns"] == 0 and isinstance(r["title"], str)]


def _endpoint(wiki: str, params: dict[str, str]) -> str:
    if params.get("list") == "search":
        return WIKIPEDIA_URL.format(lang=wiki)
    return WIKTIONARY_URL.format(wiki=wiki)


def _retry_delay(header: str) -> float:
    if header.isdecimal():
        return float(header)
    try:
        return max(0.0, parsedate_to_datetime(header).timestamp() - time.time())
    except (TypeError, ValueError, OverflowError):
        return _BACKOFF_SECONDS


async def _no_guesses(_word: str, _language: Language) -> Guesses:
    return Guesses()


class Dictionary:
    def __init__(self, budget: float = BUDGET_SECONDS, guess: Guess = _no_guesses) -> None:
        self._budget = budget
        self._guess = guess
        self._slots = asyncio.Semaphore(CONCURRENCY)
        self._resume: dict[str, float] = {}
        self._known: OrderedDict[_Key, Evidence] = OrderedDict()
        self._pending: dict[_Key, _Pending[Evidence | None]] = {}
        self._choices: OrderedDict[_Key, Suggestions] = OrderedDict()
        self._searches: dict[_Key, _Pending[Suggestions]] = {}
        self._texts: OrderedDict[_Key, _Hits] = OrderedDict()
        self._text_searches: dict[_Key, _Pending[_Hits]] = {}

    async def lookup(self, word: str, language: Language) -> Reading:
        submitted = UNKNOWN
        try:
            async with asyncio.timeout(self._budget):
                submitted = await self._one(word, language) or UNKNOWN
                if submitted.kind == "misspelling" and submitted.target:
                    correction = await self._one(submitted.target, language) or UNKNOWN
                    return Reading(submitted, correction)
        except TimeoutError:
            pass
        return Reading(submitted)

    async def _one(self, word: str, language: Language) -> Evidence | None:
        word = normalize_candidate(word.strip())
        if not sections(language) or not is_word(word) or validate_word(word, language):
            return UNKNOWN
        key = (language.code, word)
        if key in self._known:
            self._known.move_to_end(key)
            return self._known[key]
        return await _shared(self._pending, key, lambda: self._fetch(word, language))

    async def _fetch(self, word: str, language: Language) -> Evidence | None:
        titles = _titles(word, language)
        try:
            pages = _pages(await self._request(titles), titles)
            for title in titles:
                evidence = _read_page(pages[title], language, UNIVERSAL_WIKI)
                if evidence != UNKNOWN:
                    _remember(self._known, (language.code, word), evidence)
                    return evidence
        except _LOOKUP_ERRORS:
            return None
        return UNKNOWN

    async def recover(self, word: str, language: Language) -> Recovery:
        word = normalize_candidate(word)
        if not is_word(word) or validate_word(word, language):
            return Recovery([])
        choices = await self.choices(word, language)
        if choices.direct:
            return Recovery(list(choices.titles))
        if len(word) < MIN_FUZZY_LENGTH:
            return Recovery(list(choices.titles), search_url=usage_search_url(word))
        queries = {language.code: word}
        if language.code == "sr":
            for spelling in _scripts(word, language):
                if letter_script(spelling[0]) == LATIN:
                    queries["hr"] = spelling
                else:
                    queries["sr"] = spelling
        hits = await asyncio.gather(*(self._text(wiki, term) for wiki, term in queries.items()))
        ranked = rank_matches(word, language, dict(zip(queries, hits, strict=True)), choices.titles)
        return Recovery(list(choices.titles), tuple(ranked), usage_search_url(word))

    async def _text(self, wiki: str, term: str) -> _Hits:
        key = (wiki, term)
        if key in self._texts:
            self._texts.move_to_end(key)
            return self._texts[key]

        async def search() -> _Hits:
            data = await self._query(
                wiki,
                {"list": "search", "srsearch": f"{term}~1", "srlimit": str(_TITLE_LIMIT)},
            )
            return highlights(data, _TITLE_LIMIT)

        try:
            async with asyncio.timeout(self._budget):
                result = await _shared(self._text_searches, key, search)
        except (TimeoutError, *_LOOKUP_ERRORS):
            return ()
        if result:
            _remember(self._texts, key, result)
        return result

    async def choices(self, word: str, language: Language) -> Suggestions:
        word = normalize_candidate(word)
        if not sections(language) or not is_word(word) or validate_word(word, language):
            return Suggestions()
        key = (language.code, word)
        if key in self._choices:
            self._choices.move_to_end(key)
            return self._choices[key]
        return await _shared(self._searches, key, lambda: self._search(word, language))

    async def _search(self, word: str, language: Language) -> Suggestions:
        checked: dict[str, Headword] = {}
        ranked = []
        english_answered = True
        titles_deadline = asyncio.get_running_loop().time() + self._budget * _TITLES_SHARE
        try:
            async with (
                asyncio.timeout(self._budget),
                _alongside(self._guesses(word, language)) as guessing,
            ):
                evidence = await self._one(word, language)
                target = in_script(evidence.target, word, language) if evidence else ""
                if (
                    target
                    and target.lower() != word.lower()
                    and await self.headwords([target], language)
                ):
                    result = Suggestions((target,), direct=True)
                    _remember(self._choices, (language.code, word), result)
                    return result
                titles = await self._fuzzy_titles(word, language, titles_deadline)
                guesses = await guessing
                # Ties keep this order: the title search ranks the word meant first more often.
                candidates = [t for t in (*titles.words, *guesses.words) if t != target]
                ranked = rank_titles(word, candidates, language)
                if not ranked:
                    return Suggestions()
                try:
                    checked, missing = await self._english_headwords(ranked, language)
                except _LOOKUP_ERRORS:
                    english_answered = False
                    missing = _serbian_spellings(ranked, language)
                if missing:
                    checked.update(await self._serbian_headwords(missing, language))
        except (TimeoutError, *_LOOKUP_ERRORS):
            # Keep completed checks even when the other edition exhausts the shared budget.
            cacheable = False
        else:
            # Retry the original lookup or an unconfirmed correction before reusing fuzzy matches.
            cacheable = (
                titles.complete
                and guesses.complete
                and english_answered
                and evidence is not None
                and not evidence.target
            )
        distinct: dict[str, str] = {}
        for title in ranked:
            if title in checked:
                distinct.setdefault(title.lower(), title)
        result = Suggestions(tuple(distinct.values()))
        if result.titles and cacheable:
            _remember(self._choices, (language.code, word), result)
        return result

    async def _guesses(self, word: str, language: Language) -> Guesses:
        return await self._guess(word, language) if len(word) >= MIN_GUESS_LENGTH else Guesses()

    async def _fuzzy_titles(self, word: str, language: Language, deadline: float) -> Guesses:
        if len(word) < MIN_FUZZY_LENGTH:
            return Guesses()
        params = {
            "list": "prefixsearch",
            "psprofile": "fuzzy",
            "pslimit": str(_TITLE_LIMIT),
            "pssearch": word,
        }
        try:
            async with asyncio.timeout_at(deadline):
                data = await self._query(_TITLE_WIKIS.get(language.code, language.code), params)
                return Guesses(tuple(_prefix_titles(data)))
        except (TimeoutError, *_LOOKUP_ERRORS):
            return Guesses(complete=False)

    async def headwords(self, words: list[str], language: Language) -> dict[str, Headword]:
        if (
            not sections(language)
            or not words
            or len(words) > _READING_LIMIT
            or any(not is_word(word) or validate_word(word, language) for word in words)
        ):
            return {}
        try:
            async with asyncio.timeout(self._budget):
                checked, missing = await self._english_headwords(words, language)
                if missing:
                    checked.update(await self._serbian_headwords(missing, language))
                return checked
        except (TimeoutError, *_LOOKUP_ERRORS):
            return {}

    async def _english_headwords(
        self, ranked: list[str], language: Language
    ) -> tuple[dict[str, Headword], dict[str, str]]:
        variants = {title: _scripts(title, language) for title in ranked}
        titles = list(dict.fromkeys(t for group in variants.values() for t in group))
        pages = _pages(await self._request(titles), titles)
        checked = {}
        missing = {}
        for title, group in variants.items():
            for spelling in group:
                evidence = _read_page(pages[spelling], language, UNIVERSAL_WIKI)
                if evidence != UNKNOWN:
                    break
            if evidence.kind == "headword" and evidence.revision:
                checked[title] = Headword(UNIVERSAL_WIKI, evidence.title, evidence.revision)
            elif evidence == UNKNOWN:
                missing.update(_serbian_spellings([title], language))
        return checked, missing

    async def _serbian_headwords(
        self, missing: dict[str, str], language: Language
    ) -> dict[str, Headword]:
        titles = list(missing)
        data = await self._query("sr", _revisions(titles))
        checked = {}
        for spelling, page in _pages(data, titles).items():
            evidence = _read_page(page, language, "sr")
            if evidence.kind == "headword" and evidence.revision:
                checked[missing[spelling]] = Headword("sr", evidence.title, evidence.revision)
        return checked

    def _backoff(self, url: str, header: str) -> None:
        resume = time.monotonic() + _retry_delay(str(header))
        self._resume[url] = max(self._resume.get(url, 0.0), resume)

    async def _request(self, titles: list[str]) -> dict:
        return await self._query(UNIVERSAL_WIKI, _revisions(titles))

    async def _query(self, wiki: str, params: dict[str, str]) -> dict:
        url = _endpoint(wiki, params)
        async with self._slots:
            if self._resume.get(url, 0.0) > time.monotonic():
                raise ValueError("dictionary backoff")
            data = await self._get(wiki, params)
            if "error" in data:
                self._backoff(url, data["error"].get("retry-after", ""))
                raise ValueError("dictionary unavailable")
            return data

    async def _get(self, wiki: str, params: dict[str, str]) -> dict:
        url = _endpoint(wiki, params)
        params.update(action="query", format="json", formatversion="2", maxlag="5")
        headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
        async with (
            httpx.AsyncClient(timeout=self._budget, headers=headers) as client,
            client.stream("GET", url, params=params) as r,
        ):
            if "Retry-After" in r.headers or r.status_code in {429, 503}:
                self._backoff(url, r.headers.get("Retry-After", ""))
            r.raise_for_status()
            if r.headers.get("Content-Encoding", "identity") != "identity":
                raise ValueError("unexpected compression")
            body = bytearray()
            async for chunk in r.aiter_bytes():
                if len(body) + len(chunk) > MAX_BYTES:
                    raise ValueError("oversized Wikimedia query")
                body.extend(chunk)
            return json.loads(body)
