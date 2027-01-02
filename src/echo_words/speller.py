"""Spelling suggestions from Hunspell, for the languages whose dictionary is on the server."""

import asyncio
import json
import logging
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import httpx

from echo_words.definitions import is_word, normalize_candidate
from echo_words.downloads import install_pinned
from echo_words.languages import Language
from echo_words.scripts import letter_script
from echo_words.spelling_dictionaries import SPELLING_DICTIONARIES, SpellingDictionary

SUGGESTION_LIMIT = 10
# Leaves the rest of the lookup budget to check the suggestions, and the titles found beside them.
SUGGESTION_SECONDS = 2.5
# A server can run for months, so a failed download cannot wait for its next start.
RETRY_SECONDS = (60, 600, 3600)
_ERROR_TAIL = 300
_WORKER = Path(__file__).with_name("spell_worker.py")

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Guesses:
    words: tuple[str, ...] = ()
    # Whether asking again could find more.
    complete: bool = True


class Speller:
    def __init__(self, directory: Path, limit: float = SUGGESTION_SECONDS) -> None:
        self.directory = directory
        self._limit = limit
        # Only files verified since the start are used: a pair half replaced would not match.
        self._ready: set[str] = set()
        self._installing = asyncio.Lock()
        # One dictionary in memory at a time.
        self._asking = asyncio.Semaphore(1)
        self._reported: set[str] = set()

    async def suggest(self, word: str, language: Language) -> Guesses:
        script = letter_script(word[0])
        wanted = [
            dictionary.name
            for dictionary in SPELLING_DICTIONARIES.get(language.code, ())
            if dictionary.script in (None, script)
        ]
        names = [name for name in wanted if name in self._ready]
        if not names:
            return Guesses(complete=not wanted)
        try:
            async with asyncio.timeout(self._limit), self._asking:
                answers = await self._ask(word, names)
        except (TimeoutError, OSError, ValueError) as exc:
            self._report_once(f"Hunspell could not answer for {' and '.join(names)}", exc)
            return Guesses(complete=False)
        found: list[str] = []
        for answer in answers:
            # Hunspell also offers the word split in two, which is not a spelling of it.
            words = [word for word in map(normalize_candidate, answer) if is_word(word)]
            found += words[:SUGGESTION_LIMIT]
        return Guesses(tuple(found), complete=names == wanted)

    def _report_once(self, problem: str, exc: Exception) -> None:
        if problem not in self._reported:
            self._reported.add(problem)
            logger.warning("%s: %s: %s", problem, type(exc).__name__, exc)

    async def _ask(self, word: str, names: list[str]) -> list[list[str]]:
        question = {"word": word, "directory": str(self.directory), "names": names}
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            str(_WORKER),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        assert process.stdin and process.stdout and process.stderr
        try:
            process.stdin.write(json.dumps(question).encode())
            process.stdin.close()
            answer, errors = await asyncio.gather(process.stdout.read(), _tail(process.stderr))
            await process.wait()
        finally:
            if process.returncode is None:
                process.kill()
                # wait() alone never returns while a pipe still holds unread output.
                await process.communicate()
        if process.returncode:
            raise ValueError(" ".join([f"exit status {process.returncode}", *errors.split()]))
        return json.loads(answer)

    async def install(
        self, dictionaries: Iterable[SpellingDictionary], client: httpx.AsyncClient
    ) -> bool:
        """Fetch whatever is missing or damaged. False when any of it still is."""
        complete = True
        async with self._installing:
            for dictionary in dictionaries:
                if dictionary.name in self._ready:
                    continue
                try:
                    self.directory.mkdir(parents=True, exist_ok=True)
                    for name, url, sha256 in dictionary.files:
                        await install_pinned(url, sha256, self.directory / name, client)
                except (httpx.HTTPError, OSError, ValueError) as exc:
                    self._report_once(
                        f"could not prepare the spelling dictionary {dictionary.name}", exc
                    )
                    complete = False
                else:
                    self._ready.add(dictionary.name)
        return complete


async def _tail(stream: asyncio.StreamReader) -> str:
    tail = b""
    while chunk := await stream.read(64 * 1024):
        tail = (tail + chunk)[-_ERROR_TAIL:]
    return tail.decode(errors="replace")


async def prepare_dictionaries(speller: Speller, languages: Iterable[Language]) -> None:
    dictionaries = [
        dictionary
        for language in languages
        for dictionary in SPELLING_DICTIONARIES.get(language.code, ())
    ]
    if not dictionaries:
        return
    for delay in (*RETRY_SECONDS, None):
        async with httpx.AsyncClient() as client:
            if await speller.install(dictionaries, client):
                return
        if delay is None:
            return
        await asyncio.sleep(delay)
