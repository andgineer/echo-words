"""Hunspell suggestions from dictionaries of our own: the real ones are never fetched here."""

import asyncio
import logging
import os
import re
import time
from pathlib import Path

import httpx
import pytest
from fakes import DictionarySource
from fastapi.testclient import TestClient

from echo_words import speller
from echo_words.api import create_app
from echo_words.language_catalog import CATALOG, catalog_language
from echo_words.languages import Language
from echo_words.speller import Guesses, Speller, prepare_dictionaries
from echo_words.spelling_dictionaries import SPELLING_DICTIONARIES

pytestmark = pytest.mark.anyio


def learned(code):
    entry = catalog_language(code)
    return Language(code, entry.name, entry.deck, entry.script)


@pytest.fixture
def source(monkeypatch):
    return DictionarySource(monkeypatch)


@pytest.fixture
def reader(tmp_path):
    return Speller(tmp_path / "spelling", limit=10)


def worker(monkeypatch, tmp_path, code):
    path = tmp_path / "worker.py"
    path.write_text(code, encoding="utf-8")
    monkeypatch.setattr(speller, "_WORKER", path)


async def test_suggestions_are_whole_words(source, reader):
    source.add("en", "en", ["weird", "a", "lot", "allot"])
    await prepare_dictionaries(reader, [learned("en")])
    assert await reader.suggest("wierd", learned("en")) == Guesses(("weird",))
    (raw,) = await reader._ask("alot", ["en"])
    assert {"a lot", "a-lot"} & set(raw)
    assert set((await reader.suggest("alot", learned("en"))).words) == {"lot", "allot"}


async def test_a_serbian_word_is_read_in_its_own_script(source, reader, monkeypatch):
    cyrillic = "SET UTF-8\nTRY аеиоуржзслнтд\n"
    source.add("sr", "sr", ["железо"], aff=cyrillic, script="cyrillic")
    source.add("sr", "sr-Latn", ["železo"], aff="SET UTF-8\nTRY ž\n", script="latin")
    await prepare_dictionaries(reader, [learned("sr")])
    assert await reader.suggest("zelezo", learned("sr")) == Guesses(("železo",))
    assert await reader.suggest("зелезо", learned("sr")) == Guesses(("железо",))

    async def ask(word, names):
        return [names]

    monkeypatch.setattr(reader, "_ask", ask)
    monkeypatch.setattr(speller, "is_word", lambda _word: True)
    assert await reader.suggest("zelezo", learned("sr")) == Guesses(("sr-Latn",))
    assert await reader.suggest("зелезо", learned("sr")) == Guesses(("sr",))


async def test_both_forms_of_norwegian_are_asked_and_neither_crowds_out_the_other(source, reader):
    source.add("no", "nb", [f"hus{letter}" for letter in "abcdefghijklmn"])
    source.add("no", "nn", ["husz"])
    await prepare_dictionaries(reader, [learned("no")])
    found = (await reader.suggest("husq", learned("no"))).words
    assert "husz" in found
    assert len(found) == speller.SUGGESTION_LIMIT + 1


async def test_a_letter_outside_the_dictionary_alphabet_finds_nothing(source, reader):
    source.add("bs", "bs", ["kuća"], aff="SET ISO8859-2\nTRY ć\n", encoding="iso8859-2")
    await prepare_dictionaries(reader, [learned("bs")])
    assert await reader.suggest("kuca", learned("bs")) == Guesses(("kuća",))
    assert await reader.suggest("kuñа", learned("bs")) == Guesses()


@pytest.mark.parametrize(
    ("code", "typed", "word", "found"),
    [
        ("az", "isiq", "işıq", "işıq"),
        ("uz", "oqituvchi", "oʻqituvchi", "o'qituvchi"),
        ("uz", "mano", "maʼno", "ma'no"),
    ],
)
async def test_a_plain_keyboard_finds_the_letters_of_the_language(
    source, reader, code, typed, word, found
):
    source.add(code, code, [word], aff="SET UTF-8\nTRY oqituvchişıʻʼ\nMAP 2\nMAP iı\nMAP sş\n")
    await prepare_dictionaries(reader, [learned(code)])
    assert await reader.suggest(typed, learned(code)) == Guesses((found,))


async def test_a_missing_dictionary_is_not_a_complete_answer_but_none_existing_is(source, reader):
    source.add("en", "en", ["weird"])
    assert await reader.suggest("wierd", learned("en")) == Guesses(complete=False)
    assert await reader.suggest("үй", learned("ky")) == Guesses(complete=True)
    assert not source.requests


async def test_a_bad_download_is_never_used_and_is_tried_again(source, reader, monkeypatch, caplog):
    source.add("en", "en", ["weird"])
    url = "https://dictionaries.test/en.dic"
    good, source.files[url] = source.files[url], b"1\nwired\n"
    waits = []

    async def sleep(seconds, yielding=asyncio.sleep):
        if not seconds:
            return await yielding(0)
        waits.append(seconds)
        assert await reader.suggest("wierd", learned("en")) == Guesses(complete=False)
        assert [path.name for path in reader.directory.iterdir()] == ["en.aff"]
        if len(waits) == 2:
            source.files[url] = good

    monkeypatch.setattr(speller.asyncio, "sleep", sleep)
    with caplog.at_level(logging.WARNING):
        await prepare_dictionaries(reader, [learned("en")])
    assert waits == [60, 600]
    assert [r.message for r in caplog.records if "spelling dictionary en" in r.message] == [
        "could not prepare the spelling dictionary en: ValueError: checksum mismatch for en.dic"
    ]
    assert await reader.suggest("wierd", learned("en")) == Guesses(("weird",))


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (500, "HTTPStatusError"),
        (httpx.ConnectError("offline"), "ConnectError"),
        (None, "PermissionError"),
    ],
    ids=["server", "network", "disk"],
)
async def test_a_failed_download_leaves_nothing_behind_and_is_tried_again(
    source, reader, monkeypatch, caplog, failure, reason
):
    source.add("en", "en", ["weird"])
    source.failure = failure
    reader.directory.mkdir()
    if not failure:
        reader.directory.chmod(0o500)
    waits = []

    async def sleep(seconds, yielding=asyncio.sleep):
        if not seconds:
            return await yielding(0)
        waits.append(seconds)
        assert not list(reader.directory.iterdir())
        assert await reader.suggest("wierd", learned("en")) == Guesses(complete=False)
        if len(waits) == 2:
            source.failure = None
            reader.directory.chmod(0o700)

    monkeypatch.setattr(speller.asyncio, "sleep", sleep)
    await prepare_dictionaries(reader, [learned("en")])
    assert waits == [60, 600]
    (report,) = [r.message for r in caplog.records if "spelling dictionary en" in r.message]
    assert report.startswith(f"could not prepare the spelling dictionary en: {reason}: ")
    assert await reader.suggest("wierd", learned("en")) == Guesses(("weird",))


@pytest.mark.parametrize("failure", [500, httpx.ConnectError("offline"), None])
def test_the_app_starts_and_stops_while_dictionaries_cannot_be_prepared(
    source, settings, monkeypatch, caplog, failure
):
    source.add("en", "en", ["weird"])
    source.failure = failure
    if not failure:
        settings.data_dir.mkdir()
        (settings.data_dir / "spelling").write_text("a file where the directory belongs")
    monkeypatch.setattr("echo_words.api_languages.prepare_dictionaries", prepare_dictionaries)
    with TestClient(create_app(settings)) as client:
        deadline = time.monotonic() + 5
        while "could not prepare the spelling dictionary en" not in caplog.text:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert client.get("/api/health").status_code == 200
        (waiting,) = client.app.state.provision_tasks
        assert waiting.get_name() == "Dictionary provisioning"
    assert "failed unexpectedly" not in caplog.text


async def test_downloads_stop_after_the_last_retry(source, reader, monkeypatch):
    source.add("en", "en", ["weird"])
    source.files["https://dictionaries.test/en.aff"] = b"wrong"
    monkeypatch.setattr(speller, "RETRY_SECONDS", (0, 0))
    await prepare_dictionaries(reader, [learned("en")])
    assert len(source.requests) == 3


async def test_a_damaged_file_is_replaced_and_good_ones_are_kept(source, reader, tmp_path):
    source.add("en", "en", ["weird"])
    await prepare_dictionaries(reader, [learned("en")])
    reader.directory.joinpath("en.dic").write_bytes(b"garbage")
    source.requests.clear()

    restarted = Speller(reader.directory, limit=10)
    assert await restarted.suggest("wierd", learned("en")) == Guesses(complete=False)
    await prepare_dictionaries(restarted, [learned("en")])
    assert source.requests == ["https://dictionaries.test/en.dic"]
    assert await restarted.suggest("wierd", learned("en")) == Guesses(("weird",))


async def test_simultaneous_preparations_download_once(source, reader):
    source.add("en", "en", ["weird"])
    await asyncio.gather(*(prepare_dictionaries(reader, [learned("en")]) for _ in range(3)))
    assert len(source.requests) == 2


async def test_a_language_without_a_dictionary_downloads_nothing(source, reader):
    await prepare_dictionaries(reader, [learned("ky")])
    assert not source.requests and not reader.directory.exists()


def running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def started(path):
    while not (path.exists() and path.read_text()):
        await asyncio.sleep(0.01)
    return int(path.read_text())


SLOW = "import os, pathlib, time\npathlib.Path({!r}).write_text(str(os.getpid()))\ntime.sleep(60)\n"


async def test_a_slow_dictionary_is_stopped_at_its_limit(
    source, reader, monkeypatch, tmp_path, caplog
):
    source.add("en", "en", ["weird"])
    await prepare_dictionaries(reader, [learned("en")])
    worker(monkeypatch, tmp_path, SLOW.format(str(tmp_path / "pid")))
    reader._limit = 1
    for _ in range(2):
        answer = await asyncio.wait_for(reader.suggest("wierd", learned("en")), 5)
        assert answer == Guesses(complete=False)
        assert not running(int((tmp_path / "pid").read_text()))
    assert len([r for r in caplog.records if "Hunspell could not answer" in r.message]) == 1


async def test_why_the_process_failed_is_logged_in_one_short_line(
    source, reader, monkeypatch, tmp_path, caplog
):
    source.add("en", "en", ["weird"])
    await prepare_dictionaries(reader, [learned("en")])
    code = "import sys\nsys.stderr.write('noise\\n' * 1_000_000)\nimport no_such_binding\n"
    worker(monkeypatch, tmp_path, code)
    assert await reader.suggest("wierd", learned("en")) == Guesses(complete=False)
    (report,) = [r.message for r in caplog.records if "Hunspell could not answer" in r.message]
    assert "exit status 1 " in report
    assert report.endswith("ModuleNotFoundError: No module named 'no_such_binding'")
    assert len(report.splitlines()) == 1
    assert len(report) < 400


async def test_endless_complaints_are_stopped_at_the_limit(source, reader, monkeypatch, tmp_path):
    source.add("en", "en", ["weird"])
    await prepare_dictionaries(reader, [learned("en")])
    code = SLOW.replace("time.sleep(60)", "import sys\nwhile True: sys.stderr.write('x' * 9999)")
    worker(monkeypatch, tmp_path, code.format(str(tmp_path / "pid")))
    reader._limit = 1
    answer = await asyncio.wait_for(reader.suggest("wierd", learned("en")), 5)
    assert answer == Guesses(complete=False)
    assert not running(int((tmp_path / "pid").read_text()))


async def test_an_abandoned_lookup_leaves_no_process(source, reader, monkeypatch, tmp_path):
    source.add("en", "en", ["weird"])
    await prepare_dictionaries(reader, [learned("en")])
    worker(monkeypatch, tmp_path, SLOW.format(str(tmp_path / "pid")))
    lookup = asyncio.create_task(reader.suggest("wierd", learned("en")))
    pid = await asyncio.wait_for(started(tmp_path / "pid"), 5)
    lookup.cancel()
    with pytest.raises(asyncio.CancelledError):
        await lookup
    assert not running(pid)


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        # SIGKILL ends it as abruptly as a crash would, without a macOS crash report.
        ("import os, signal; os.kill(os.getpid(), signal.SIGKILL)", "exit status -9"),
        ("print('not json')", "JSONDecodeError"),
    ],
)
async def test_a_dictionary_that_breaks_hunspell_breaks_nothing_else(
    source, reader, monkeypatch, tmp_path, caplog, code, reason
):
    source.add("en", "en", ["weird"])
    await prepare_dictionaries(reader, [learned("en")])
    with monkeypatch.context() as patch:
        worker(patch, tmp_path, code)
        for _ in range(2):
            assert await reader.suggest("wierd", learned("en")) == Guesses(complete=False)
    (report,) = [r for r in caplog.records if "Hunspell could not answer" in r.message]
    assert reason in report.message
    assert await reader.suggest("wierd", learned("en")) == Guesses(("weird",))


async def test_only_one_dictionary_is_loaded_at_a_time(source, reader, monkeypatch):
    source.add("en", "en", ["weird"])
    await prepare_dictionaries(reader, [learned("en")])
    loaded = []

    async def ask(word, names):
        loaded.append(word)
        assert len(loaded) == 1
        await asyncio.sleep(0)
        loaded.remove(word)
        return [[word]]

    monkeypatch.setattr(reader, "_ask", ask)
    words = ["one", "two", "three"]
    answers = await asyncio.gather(*(reader.suggest(word, learned("en")) for word in words))
    assert [answer.words for answer in answers] == [("one",), ("two",), ("three",)]


def test_the_pinned_dictionaries_cover_the_directory_except_where_none_is_usable():
    codes = {entry.code for entry in CATALOG}
    assert codes - SPELLING_DICTIONARIES.keys() == set(["eu", "ky", "tt"])
    assert SPELLING_DICTIONARIES.keys() <= codes
    pinned = [entry for entries in SPELLING_DICTIONARIES.values() for entry in entries]
    assert len({entry.name for entry in pinned}) == len(pinned)
    for entry in pinned:
        for _, url, sha256 in entry.files:
            assert re.search(r"/[0-9a-f]{40}/", url)
            assert re.fullmatch(r"[0-9a-f]{64}", sha256)


def test_the_guide_names_the_licence_of_every_pinned_dictionary():
    for language in ("en", "ru"):
        guide = Path(__file__).parents[1] / "docs" / "src" / language / "configuration.md"
        rows = re.findall(r"^\| ([^|]*`[^|]*) \| [^|]+ \|$", guide.read_text("utf-8"), re.MULTILINE)
        listed = [name for row in rows for name in re.findall(r"`([\w-]+)`", row)]
        names = [entry.name for entries in SPELLING_DICTIONARIES.values() for entry in entries]
        assert sorted(set(names) - set(listed)) == []
