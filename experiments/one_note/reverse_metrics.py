"""What a reverse lookup answers with."""

import unicodedata

from echo_words.answer_parser import json_object, parse_reverse, reverse_example_issue
from echo_words.wording import plain_unit
from reverse_items import ReverseCase

from one_note.fixtures import REVERSE_BY_ID
from one_note.languages import LANGUAGES, TARGET_NAME, normalize
from one_note.shots import Shot


def _clean(value: object) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split()) if isinstance(value, str) else ""


def _raw_equivalents(payload: dict) -> list[dict]:
    items = payload.get("equivalents")
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _reverse_example_drops(shot: Shot, kept: dict[str, str]) -> list[dict[str, object]]:
    """Every example `parse_reverse` dropped from an equivalent it kept, and why."""
    language = LANGUAGES[shot.lang]
    drops: list[dict[str, object]] = []
    seen: set[str] = set()
    for item in _raw_equivalents(shot.payload):
        word = plain_unit(_clean(item.get("word")))
        if word not in kept or word in seen:
            continue
        seen.add(word)
        if kept[word]:
            continue
        example, form = _clean(item.get("example")), _clean(item.get("form"))
        drops.append(
            {
                "word": word,
                "example": example,
                "form": form,
                "reason": reverse_example_issue(example, form, word, language, TARGET_NAME),
            },
        )
    return drops


def _lowercased_headwords(payload: dict) -> list[str]:
    """Headwords the answer wrote lower case where their own sentence capitalises them
    mid-sentence — as the model wrote them, before the parser takes the sentence's case."""
    found = []
    for item in _raw_equivalents(payload):
        word, example = plain_unit(_clean(item.get("word"))), _clean(item.get("example"))
        first = word.split()[0] if word.split() else ""
        later = [token.strip(".,;:!?«»\"'") for token in example.split()[1:]]
        if first[:1].islower() and first[:1].upper() + first[1:] in later:
            found.append(word)
    return found


def score_reverse(shot: Shot) -> Shot:
    case: ReverseCase | None = REVERSE_BY_ID.get(shot.shot_id)
    parsed = parse_reverse(shot.text, LANGUAGES[shot.lang], TARGET_NAME)
    shot.payload = json_object(shot.text) or {}
    kept = {item.word: item.example for item in parsed.equivalents} if parsed else {}
    words = list(kept)
    read_as = parsed.read_as if parsed is not None else ""
    readings = {normalize(value) for value in case.read_as} if case else set()
    accepted = {normalize(value, shot.lang) for value in case.first.get(shot.lang, ())} if case else set()
    shot.metrics = {
        "answered": bool(shot.text) and not shot.error,
        "usable": parsed is not None,
        "verdict": parsed.verdict if parsed is not None else _clean(shot.payload.get("verdict")),
        "verdict_expected": parsed is not None
        and (parsed.verdict == shot.expected_kind or bool(case and parsed.verdict in case.also)),
        "read_as": read_as,
        "read_as_expected": normalize(read_as) in readings if readings else None,
        "equivalents": [{"word": word, "example": example} for word, example in kept.items()],
        "translation": parsed.translation if parsed is not None else "",
        "first_expected": (bool(words) and normalize(words[0], shot.lang) in accepted)
        if accepted
        else None,
        "raw_equivalents": len(_raw_equivalents(shot.payload)),
        "examples_kept": sum(bool(example) for example in kept.values()),
        "example_drops": _reverse_example_drops(shot, kept),
        "lowercased_headwords": _lowercased_headwords(shot.payload),
    }
    return shot
