"""What reference works outside the models say about a wording.

Both model tiers vouch for the same well-formed nonsense, so agreement between them
cannot separate a coinage from a word (spec/decision-llm-backend.md). Two questions
can, and neither needs a key: whether a dictionary has an entry, and whether the
wording occurs in running text at all.
"""

import logging
import re
from collections import OrderedDict
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote_plus

import httpx

from echo_words.__about__ import USER_AGENT
from echo_words.languages import Language
from echo_words.scripts import other_script
from echo_words.wording import plain_unit

# The English wiki documents every language, and the source-language wiki holds what
# it has not reached yet — `вратити се` is in the Serbian wiki and not the English one.
UNIVERSAL_WIKI = "en"
# The Serbo-Croatian wiki has headwords the others lack, such as `pregorijevati`, so
# every language of that group asks it too.
SERBO_CROATIAN_WIKI = "sh"
SERBO_CROATIAN = frozenset({"sr", "hr", "bs"})
WIKTIONARY_URL = "https://{wiki}.wiktionary.org/w/api.php"
LOOKUP_TIMEOUT_SECONDS = 4.0
CACHE_LIMIT = 2048
WIKIPEDIA_URL = "https://{lang}.wikipedia.org/w/api.php"
# The reader is sent to a general web search rather than back to the encyclopedia,
# whose register carries no slang: it is the one source that just answered nought.
USAGE_SEARCH_URL = "https://duckduckgo.com/?q={query}"
USAGE_EXAMPLES = 3
_TAGS = re.compile(r"<[^>]*>")

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Usage:
    """How often a wording occurs in the encyclopedia, and where the reader can see it.

    A count rather than a judgement: the reader decides what nought occurrences means
    about a word the dictionary also lacks.
    """

    hits: int
    examples: list[str]
    search_url: str


DictionaryLookup = Callable[[str, Language], Coroutine[Any, Any, bool | None]]
UsageLookup = Callable[[str, Language], Coroutine[Any, Any, Usage | None]]


def usage_search_url(wording: str) -> str:
    return USAGE_SEARCH_URL.format(query=quote_plus(f'"{wording}"'))


class Wikipedia:
    """Occurrences of a wording in running text, which no dictionary can bound.

    A dictionary answers whether a word was written down; this answers whether anyone
    writes it. Measured over the registered fixtures, every invented wording occurs
    nought times and every real one at least six, colloquial and Serbian alike.
    """

    def __init__(self, timeout: float = LOOKUP_TIMEOUT_SECONDS) -> None:
        self._timeout = timeout

    async def usage(self, word: str, language: Language) -> Usage | None:
        """What the encyclopedia has, or None where the question could not be asked.

        A language written in two scripts is searched in both and the counts added:
        the search matches an exact string, so one script alone counts a fraction of
        what a wording is used in — `прозор` occurs ten times as often as `prozor`.
        Nought is reported only when every script answered it.
        """
        wording = word.strip()
        if not wording:
            return None
        searches = [await self._search(each, language) for each in _spellings(wording, language)]
        answered = [search for search in searches if search is not None]
        hits = sum(count for count, _examples in answered)
        if not hits and len(answered) < len(searches):
            return None
        return Usage(
            hits=hits,
            examples=[text for _count, texts in answered for text in texts][:USAGE_EXAMPLES],
            search_url=usage_search_url(wording),
        )

    async def _search(self, wording: str, language: Language) -> tuple[int, list[str]] | None:
        """The count and the fragments for one exact string, or None for no usable answer."""
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                headers={"User-Agent": USER_AGENT},
            ) as client:
                response = await client.get(
                    WIKIPEDIA_URL.format(lang=language.code),
                    params={
                        "action": "query",
                        "list": "search",
                        "srsearch": f'"{wording}"',
                        "srwhat": "text",
                        "srlimit": USAGE_EXAMPLES,
                        "format": "json",
                    },
                )
                response.raise_for_status()
                found = response.json()["query"]
                examples = [_plain(item.get("snippet", "")) for item in found.get("search", [])]
                return _total_hits(found), examples
        except Exception as exc:  # noqa: BLE001 - every lookup boundary degrades to unknown
            logger.warning("wikipedia lookup failed for %s/%r: %s", language.code, wording, exc)
            return None


def _total_hits(found: dict) -> int:
    hits = found["searchinfo"]["totalhits"]
    if type(hits) is not int or hits < 0:
        raise ValueError(f"malformed totalhits: {hits!r}")
    return hits


def _plain(snippet: str) -> str:
    """The search fragment as text. Its markup marks the match and is not ours to keep."""
    return " ".join(_TAGS.sub("", snippet).replace("&quot;", '"').replace("&amp;", "&").split())


def _spellings(wording: str, language: Language) -> list[str]:
    """The wording as given, then in the language's other script where it has one."""
    alternate = other_script(wording, language)
    return [wording, alternate] if alternate and alternate != wording.casefold() else [wording]


def _documented(pages: dict[str, dict]) -> bool:
    # The API returns a page for every title asked, a missing one included.
    if not pages or not all(isinstance(page, dict) and "title" in page for page in pages.values()):
        raise ValueError(f"malformed page map: {pages!r}")
    return any("missing" not in page for page in pages.values())


def _wikis_for(language: Language) -> list[str]:
    """The Wiktionaries asked about a language, in the order they are asked."""
    wikis = [language.code]
    if language.code in SERBO_CROATIAN:
        wikis.append(SERBO_CROATIAN_WIKI)
    if language.code != UNIVERSAL_WIKI:
        wikis.append(UNIVERSAL_WIKI)
    return wikis


class Wiktionary:
    """The lookup and its cache, kept together so a process asks each wording once."""

    def __init__(self, timeout: float = LOOKUP_TIMEOUT_SECONDS) -> None:
        self._timeout = timeout
        self._known: OrderedDict[tuple[str, str], bool] = OrderedDict()

    async def documents(self, word: str, language: Language) -> bool | None:
        """True where a wiki has the wording in either script, False where none has it,
        None where the question could not be asked — an unreachable service is not evidence."""
        wording = word.strip()
        if not wording:
            return None
        spellings = _spellings(wording, language)
        async with httpx.AsyncClient(
            timeout=self._timeout,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            for wiki in _wikis_for(language):
                for spelling in spellings:
                    found = await self._in_wiki(client, wiki, spelling)
                    # Every wiki is one Wikimedia infrastructure: the rest would fail
                    # the same way, each holding the entry's final state for a timeout.
                    if found is None:
                        return None
                    if found:
                        return True
        return False

    async def _in_wiki(self, client: httpx.AsyncClient, wiki: str, wording: str) -> bool | None:
        cached = self._known.get((wiki, wording))
        if cached is not None:
            self._known.move_to_end((wiki, wording))
            return cached
        try:
            response = await client.get(
                WIKTIONARY_URL.format(wiki=wiki),
                params={
                    "action": "query",
                    "titles": wording,
                    "format": "json",
                    "redirects": "1",
                },
            )
            response.raise_for_status()
            found = _documented(response.json()["query"]["pages"])
        except Exception as exc:  # noqa: BLE001 - every lookup boundary degrades to unknown
            logger.warning("wiktionary lookup failed for %s/%r: %s", wiki, wording, exc)
            return None
        self._known[wiki, wording] = found
        if len(self._known) > CACHE_LIMIT:
            self._known.popitem(last=False)
        return found


async def absent_from_references(
    headword: str,
    language: Language,
    dictionary: DictionaryLookup,
    usage: UsageLookup,
) -> tuple[bool, str | None]:
    """Whether no reference work outside the models has the wording, and where the
    reader can see the search that came back empty.

    A dictionary alone accuses set expressions no wiki carries: over the registered
    fixtures the wikis lack `у реду`, `zur Verfügung stehen` and ten more, against
    four coinages they rightly lack. So a miss is only reported once the
    encyclopedia has also never written the wording, which every coinage measured
    satisfies and every real wording but a colloquial clause does not.

    Only a definite absence is reported: an unreachable service says nothing.
    """
    # Asked by its words alone: a dictionary titles a formula without the `!` its card keeps.
    wording = plain_unit(headword)
    try:
        if await dictionary(wording, language) is not False:
            return False, None
        found = await usage(wording, language)
    except Exception:
        # The note is already saved: failing the entry here would invite a second one.
        logger.exception("reference lookup failed for %s/%r", language.code, wording)
        return False, None
    if found is None or found.hits:
        return False, None
    return True, found.search_url
