import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from echo_words.languages import Language
from echo_words.submissions import (
    Submission,
    SubmissionRefusedError,
    SubmissionRegistry,
    read_submission,
)
from echo_words.wording import MAX_CONTEXT_LENGTH, MAX_TEXT_LENGTH, MAX_WORD_LENGTH


@pytest.mark.anyio
async def test_submission_receipts_expire_on_a_deterministic_retry_window():
    now = [100.0]
    registry = SubmissionRegistry(ttl_seconds=10, max_entries=2, clock=lambda: now[0])
    enqueue = AsyncMock(return_value=SimpleNamespace(entry_id="first"))
    request_id = UUID("a7237d5b-2b51-443d-bdb7-1b6e4259d10a")
    fingerprint = ("en", "receive", False, "")

    assert await registry.accept(request_id, fingerprint, enqueue) == "first"
    now[0] = 109.0
    assert await registry.accept(request_id, fingerprint, enqueue) == "first"
    enqueue.return_value = SimpleNamespace(entry_id="after-expiry")
    now[0] = 110.0
    assert await registry.accept(request_id, fingerprint, enqueue) == "after-expiry"
    assert enqueue.await_count == 2


@pytest.mark.anyio
async def test_submission_receipts_evict_the_oldest_at_the_hard_limit():
    now = [100.0]
    registry = SubmissionRegistry(ttl_seconds=100, max_entries=2, clock=lambda: now[0])
    ids = [
        UUID("a7237d5b-2b51-443d-bdb7-1b6e4259d10a"),
        UUID("31471d2e-eb22-46ba-8544-401ea599ee3c"),
        UUID("dd0cf2cd-f176-46f4-8c3a-5730896d72c6"),
    ]
    enqueue = AsyncMock()
    for index, request_id in enumerate(ids):
        enqueue.return_value = SimpleNamespace(entry_id=f"entry-{index}")
        await registry.accept(request_id, ("en", f"word-{index}", False, ""), enqueue)
        now[0] += 1

    enqueue.return_value = SimpleNamespace(entry_id="oldest-again")
    result = await registry.accept(ids[0], ("en", "word-0", False, ""), enqueue)

    assert result == "oldest-again"
    assert enqueue.await_count == 4


@pytest.mark.anyio
async def test_submission_receipt_lock_coalesces_concurrent_same_id_retries():
    registry = SubmissionRegistry(ttl_seconds=10, max_entries=2)
    request_id = UUID("a7237d5b-2b51-443d-bdb7-1b6e4259d10a")
    started = asyncio.Event()
    release = asyncio.Event()

    async def enqueue():
        started.set()
        await release.wait()
        return SimpleNamespace(entry_id="one-entry")

    first = asyncio.create_task(registry.accept(request_id, ("en", "word", False, ""), enqueue))
    await started.wait()
    retry = asyncio.create_task(registry.accept(request_id, ("en", "word", False, ""), enqueue))
    release.set()

    assert await asyncio.gather(first, retry) == ["one-entry", "one-entry"]


@pytest.fixture
def read(languages: dict[str, Language]):
    def read_in(lang: str, text: str, target_lang: str = "Russian", **options) -> Submission:
        return read_submission(text, languages[lang], target_lang=target_lang, **options)

    return read_in


@pytest.mark.parametrize(
    ("text", "flag", "word", "lookup_only", "reverse"),
    [
        ("receive", False, "receive", False, None),
        ("? receive", False, "receive", True, None),
        ("receive", True, "receive", True, None),
        ("! receive", False, "receive", False, "forced"),
        ("?!стол", False, "стол", True, "forced"),
        ("! ?стол", False, "стол", True, "forced"),
        ("receive?", False, "receive", False, None),
    ],
)
def test_the_shortcuts_are_read_off_the_front(read, text, flag, word, lookup_only, reverse):
    asked = read("en", text, lookup_only=flag)
    assert (asked.word, asked.lookup_only, asked.reverse) == (word, lookup_only, reverse)


@pytest.mark.parametrize(
    ("text", "word", "intent"),
    [
        ("Straße.", "Straße", "unit"),
        ("Rad fahren", "Rad fahren", None),
        ("Der Zug\u202e kommt\n\n heute  an, sagt sie.", "Der Zug kommt heute an, sagt sie.", None),
    ],
)
def test_one_word_is_a_unit_and_anything_longer_is_undecided(read, text, word, intent):
    asked = read("de", text)
    assert (asked.word, asked.intent, asked.typed) == (word, intent, True)


def test_a_chip_is_a_unit_however_many_words_it_has(read):
    asked = read("sr", "не пада ми на памет", shape="unit")
    assert (asked.word, asked.intent, asked.typed) == ("не пада ми на памет", "unit", False)


def test_only_a_chip_may_carry_a_comma_between_its_words(read):
    assert read("de", "danke, gleichfalls", shape="unit").word == "danke, gleichfalls"
    with pytest.raises(SubmissionRefusedError, match="Letters, spaces"):
        read("en", "bank; banks", shape="unit")
    with pytest.raises(SubmissionRefusedError, match="Letters, spaces"):
        read("de", "danke,gleichfalls")


@pytest.mark.parametrize(
    ("lang", "text", "shape", "target", "reverse", "shared", "offered"),
    [
        # An alphabet only the target writes, both write, and only the tab writes.
        ("en", "стол", None, "Russian", "script", False, False),
        ("de", "Я иду домой.", None, "Russian", "script", False, False),
        ("sr", "город", None, "Russian", None, True, True),
        ("sr", "мы идём домой", None, "Russian", None, True, False),
        ("sr", "grad", None, "Russian", None, False, False),
        # Asked for outright, there is nothing left to offer.
        ("sr", "!город", None, "Russian", "forced", True, False),
        # A chip's alphabet says nothing, whatever it is.
        ("sr", "город", "unit", "Russian", None, False, False),
        # With no alphabet known for the target, none can decide by itself.
        ("en", "table", None, "Japanese", None, True, True),
    ],
)
def test_the_alphabet_decides_whose_word_it_is(
    read,
    lang,
    text,
    shape,
    target,
    reverse,
    shared,
    offered,
):
    asked = read(lang, text, target, shape=shape)
    assert (asked.reverse, asked.shared_script, asked.offers_reverse) == (reverse, shared, offered)


@pytest.mark.parametrize(
    ("text", "options", "hint"),
    [
        ("   ", {}, "Enter a word."),
        ("...", {}, "Enter a word."),
        ("?!", {}, "Enter a word."),
        ("!...", {}, "Enter a word."),
        ("a" * (MAX_WORD_LENGTH + 1), {}, "Too long"),
        ("a word " * MAX_TEXT_LENGTH, {}, "This text is too long"),
        ("!" + "слово " * MAX_TEXT_LENGTH, {}, "This text is too long"),
        ("слово", {"shape": "unit"}, "“English” needs the Latin script."),
        ("слово", {"shape": "unit", "locale": "ru"}, "Для «English» нужна латиница."),
        ("слово", {"target_lang": "Japanese"}, "“English” needs the Latin script."),
    ],
)
def test_what_cannot_be_asked_about_is_refused_with_its_hint(read, text, options, hint):
    with pytest.raises(SubmissionRefusedError) as refused:
        read("en", text, **options)
    assert str(refused.value).startswith(hint)


@pytest.mark.parametrize("text", ["!ねこ", "!123", "!sto стол", "!" + "я" * (MAX_WORD_LENGTH + 1)])
def test_a_forced_reading_answers_to_none_of_the_tabs_rules(read, text):
    asked = read("en", text)
    assert (asked.word, asked.reverse) == (text[1:], "forced")


@pytest.mark.parametrize(
    ("text", "shape", "context", "kept"),
    [
        ("bucket", None, "  he kicked  the\tbucket ", "he kicked the bucket"),
        ("bucket", None, "x" * (MAX_CONTEXT_LENGTH + 100), "x" * MAX_CONTEXT_LENGTH),
        # A context holding no word beyond the unit's own could never card.
        ("bucket", None, "Bucket!", ""),
        ("kick the bucket", "unit", "Kick the bucket!", ""),
        ("kick the bucket", None, "Kick the bucket!", "Kick the bucket!"),
    ],
)
def test_the_context_is_cleaned_and_kept_only_where_it_says_more(read, text, shape, context, kept):
    assert read("en", text, shape=shape, context=context).context == kept


def test_a_resend_is_the_same_work_only_when_everything_asked_is_the_same(read):
    first = read("sr", "град").fingerprint
    assert read("sr", " град. ").fingerprint == first
    others = [
        read("sr", "?град"),
        read("sr", "!град"),
        read("sr", "град", shape="unit"),
        read("sr", "град", context="леп град"),
        read("sr", "село"),
        read("en", "grad"),
        read("de", "grad"),
    ]
    assert len({first, *(other.fingerprint for other in others)}) == len(others) + 1
