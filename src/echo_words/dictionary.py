"""Independent evidence for a submitted word and, if available, a proposed correction."""

import asyncio
import json
import time
from collections import OrderedDict
from dataclasses import dataclass
from email.utils import parsedate_to_datetime

import httpx

from echo_words.__about__ import USER_AGENT
from echo_words.definitions import (
    SECTIONS,
    UNKNOWN,
    Evidence,
    normalize_candidate,
    read_definitions,
)
from echo_words.languages import Language
from echo_words.lexicon import CACHE_LIMIT, UNIVERSAL_WIKI, WIKTIONARY_URL
from echo_words.scripts import letter_script, other_script
from echo_words.wording import validate_word

BUDGET_SECONDS = 2.0
MAX_BYTES = 256 * 1024
CONCURRENCY = 2
_BACKOFF_SECONDS = 5.0
type _Key = tuple[str, str]


@dataclass(frozen=True)
class Reading:
    submitted: Evidence = UNKNOWN
    correction: Evidence = UNKNOWN


@dataclass
class _Pending:
    task: asyncio.Task[Evidence]
    readers: int = 0


def _titles(word: str, language: Language) -> list[str]:
    titles = [word]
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
    for title in titles.copy():
        initial = title[0].swapcase()
        # Uppercasing ß produces two letters, a different title.
        if len(initial) == 1 and initial != title[0]:
            titles.append(initial + title[1:])
    return titles


def _read_page(page: dict, language: Language) -> Evidence:
    if page.get("missing") is True or "redirect" in page:
        return UNKNOWN
    (revision,) = page["revisions"]
    number = revision["revid"]
    slot = revision["slots"]["main"]
    if type(number) is not int or number <= 0 or slot["contentmodel"] != "wikitext":
        raise ValueError("invalid revision")
    return read_definitions(page["title"], number, slot["content"], language)


def _read_batch(data: dict, titles: list[str], language: Language) -> Evidence:
    query = data["query"]
    if data.get("batchcomplete") is not True or "redirects" in query or "warnings" in data:
        raise ValueError("incomplete revision query")
    pages = query["pages"]
    indexed = {page["title"]: page for page in pages if page["ns"] == 0}
    if len(indexed) != len(pages) or indexed.keys() != set(titles):
        raise ValueError("unexpected page titles")
    for title in titles:
        evidence = _read_page(indexed[title], language)
        if evidence != UNKNOWN:
            return evidence
    return UNKNOWN


def _retry_delay(header: str) -> float:
    if header.isdecimal():
        return float(header)
    try:
        return max(0.0, parsedate_to_datetime(header).timestamp() - time.time())
    except (TypeError, ValueError, OverflowError):
        return _BACKOFF_SECONDS


class Dictionary:
    def __init__(self, budget: float = BUDGET_SECONDS) -> None:
        self._budget = budget
        self._slots = asyncio.Semaphore(CONCURRENCY)
        self._resume = 0.0
        self._known: OrderedDict[_Key, Evidence] = OrderedDict()
        self._pending: dict[_Key, _Pending] = {}

    async def lookup(self, word: str, language: Language, *, correction: str = "") -> Reading:
        submitted = UNKNOWN
        try:
            async with asyncio.timeout(self._budget):
                submitted = await self._one(word, language)
                if not correction and submitted.kind == "misspelling":
                    correction = submitted.target
                if correction:
                    return Reading(submitted, await self._one(correction, language))
        except TimeoutError:
            pass
        return Reading(submitted)

    async def _one(self, word: str, language: Language) -> Evidence:
        word = normalize_candidate(word.strip())
        if language.code not in SECTIONS or not word.isalpha() or validate_word(word, language):
            return UNKNOWN
        key = (language.code, word)
        if key in self._known:
            self._known.move_to_end(key)
            return self._known[key]
        if key not in self._pending:
            self._pending[key] = _Pending(asyncio.create_task(self._fetch(word, language)))
        pending = self._pending[key]
        pending.readers += 1
        try:
            return await asyncio.shield(pending.task)
        finally:
            # Cancellation belongs to one job. Only the last reader can abandon the request.
            pending.readers -= 1
            if not pending.readers:
                del self._pending[key]
                pending.task.cancel()

    async def _fetch(self, word: str, language: Language) -> Evidence:
        titles = _titles(word, language)
        async with self._slots:
            if self._resume > time.monotonic():
                return UNKNOWN
            try:
                data = await self._request(titles)
                if "error" in data:
                    self._backoff(data["error"].get("retry-after", ""))
                    return UNKNOWN
                result = _read_batch(data, titles, language)
            except (
                httpx.HTTPError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                RecursionError,
            ):
                return UNKNOWN
        if result != UNKNOWN:
            self._known[language.code, word] = result
            if len(self._known) > CACHE_LIMIT:
                self._known.popitem(last=False)
        return result

    def _backoff(self, header: str) -> None:
        self._resume = max(self._resume, time.monotonic() + _retry_delay(str(header)))

    async def _request(self, titles: list[str]) -> dict:
        params = {
            "action": "query",
            "prop": "revisions",
            "titles": "|".join(titles),
            "rvprop": "ids|content",
            "rvslots": "main",
            "format": "json",
            "formatversion": "2",
            "maxlag": "5",
        }
        headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
        async with (
            httpx.AsyncClient(timeout=self._budget, headers=headers) as client,
            client.stream("GET", WIKTIONARY_URL.format(wiki=UNIVERSAL_WIKI), params=params) as r,
        ):
            if "Retry-After" in r.headers or r.status_code in {429, 503}:
                self._backoff(r.headers.get("Retry-After", ""))
            r.raise_for_status()
            if r.headers.get("Content-Encoding", "identity") != "identity":
                raise ValueError("unexpected compression")
            body = bytearray()
            async for chunk in r.aiter_bytes():
                if len(body) + len(chunk) > MAX_BYTES:
                    raise ValueError("oversized revision query")
                body.extend(chunk)
            return json.loads(body)
