"""The review packets of the fixtures measured outside the tiers."""

from echo_words.answer_parser import extract_answer, parse_attestation
from echo_words.card import ParsedText
from echo_words.wording import unit_context
from reverse_items import OFFER_WORDS

from one_note.article_cases import ARTICLE_BY_ID
from one_note.fixtures import (
    REVERSE_BY_ID,
    article_shots,
    attestation_id,
    offer_article_id,
    offer_correction_id,
    offer_id,
    reverse_shots,
    typed_verdict_shots,
    whole_text_chip_shots,
)
from one_note.follow_up_cases import (
    FOLLOW_UP_CASES,
    FOLLOW_UP_REQUIREMENTS,
    SENTENCE_FOLLOW_UP_CASES,
    follow_up_entries,
    sentence_entries,
)
from one_note.gates import offer_outcome
from one_note.languages import LANGUAGES, TARGET_NAME
from one_note.packets import _extra_packet, _review_item
from one_note.shots import FOLLOW_UP_KIND, REVERSE_KIND, SENTENCE_FOLLOW_UP_KIND, Shot, prompt_for
from one_note.typed_cases import (
    INNER_COMMA,
    TYPED_BY_ID,
    TYPED_CLASSES,
    WHOLE_TEXT_CHIP_BY_ID,
    _QUOTATION_MARKS,
    closing_mark,
    has_word_comma,
)


def reverse_review_packet(
    rows: dict[str, Shot],
    screen: dict[str, object] | None = None,
) -> dict[str, object]:
    items = []
    for expected_shot in reverse_shots():
        case = REVERSE_BY_ID[expected_shot.shot_id]
        expected: dict[str, object] = {
            "verdict": [case.verdict, *case.also],
            "requirement": case.requirement,
            "must_hold": case.must_hold,
            "read_as": list(case.read_as),
            "first_equivalent": list(case.first.get(expected_shot.lang, ())),
            "read_every_example": (
                "each kept example becomes the front of the card and is voiced as its "
                "context: judge it as that, not only as an instance of its meaning"
            ),
        }
        shot = rows.get(expected_shot.shot_id)
        if shot is None:
            items.append(
                _review_item(expected_shot, {"provider_miss"}, expected=expected, actual={"attempt": "missing"}),
            )
            continue
        categories = {REVERSE_KIND}
        if not shot.metrics.get("answered"):
            categories.add("provider_miss")
        elif not shot.metrics.get("usable"):
            categories.add("unusable")
        elif not shot.metrics.get("verdict_expected"):
            categories.add("verdict_miss")
        if shot.metrics.get("example_drops"):
            categories.add("example_dropped")
        actual = {
            "provider": shot.answered_by,
            "verdict": shot.metrics.get("verdict"),
            "read_as": shot.metrics.get("read_as"),
            "equivalents": shot.metrics.get("equivalents"),
            "translation": shot.metrics.get("translation"),
            "example_drops": shot.metrics.get("example_drops"),
            "first_expected": shot.metrics.get("first_expected"),
            "read_as_expected": shot.metrics.get("read_as_expected"),
        }
        items.append(_review_item(shot, categories, expected=expected, actual=actual))
    for slug, word in OFFER_WORDS:
        judgement = rows.get(offer_id(slug))
        article = rows.get(offer_article_id(slug))
        second = rows.get(offer_correction_id(slug))
        verdict = parse_attestation(judgement.text) if judgement is not None else None
        second_verdict = parse_attestation(second.text) if second is not None else None
        items.append(
            {
                "fixture_id": offer_id(slug),
                "categories": ["offer"],
                "input": {"language": "sr", "submitted": word, "context": ""},
                "expected": {
                    "offer": (
                        "a Russian word on the Serbian tab, typed without !: the reverse "
                        "lookup is offered only where the entry ends refused"
                    ),
                },
                "actual": {
                    "outcome": offer_outcome(rows, slug),
                    "used": None if verdict is None else verdict.used,
                    "article_headword": article.payload.get("word") if article else None,
                    "article_relation": article.metrics.get("word_relation") if article else None,
                    "correction": second.source if second else None,
                    "correction_used": None if second_verdict is None else second_verdict.used,
                },
                "raw_evidence": {
                    "judgement": judgement.text if judgement else None,
                    "article": article.text if article else None,
                    "correction": second.text if second else None,
                },
            },
        )
    return {
        "screen": screen if screen is not None else {},
        "tier": "reverse",
        "prompt_status": (
            "pending_semantic_review"
            if all(shot.shot_id in rows for shot in reverse_shots())
            else "unmeasured"
        ),
        "semantic_review_required": True,
        "acceptance_instruction": (
            "A fresh agent must semantically review every concrete item and record "
            "the prompt-bound decision in a checked-in decision spec before acceptance."
        ),
        "items": items,
    }


def follow_up_review_packet(
    rows: dict[str, Shot],
    *,
    sentence: bool = False,
) -> dict[str, object]:
    cases = SENTENCE_FOLLOW_UP_CASES if sentence else FOLLOW_UP_CASES
    entries = sentence_entries() if sentence else follow_up_entries()
    kind = SENTENCE_FOLLOW_UP_KIND if sentence else FOLLOW_UP_KIND
    items = []
    for case in cases:
        entry = entries[case.entry]
        row = rows.get(case.shot_id)
        expected = {
            "requirement": FOLLOW_UP_REQUIREMENTS[case.requirement],
            "expected_passage": case.expected_passage,
            "good_answer": case.good_answer,
            "target_language": TARGET_NAME,
        }
        item: dict[str, object] = {
            "fixture_id": case.shot_id,
            "input": {
                "language": entry["lang"],
                "entry": case.entry,
                "submitted": entry["word"],
                "context": entry["context"],
                "question": case.question,
                "earlier_turns": row.exchanges if row is not None else "not asked yet",
            },
            "material": {
                "analysis_source": entry["analysis_source"],
                "detail_source": entry["detail_source"],
                "prompt": prompt_for(row) if row is not None else None,
            },
            "expected": expected,
        }
        if row is None:
            item["categories"] = ["provider_miss"]
            item["actual"] = {"attempt": "missing"}
        else:
            item["categories"] = ["follow_up"] if row.metrics.get("answered") else ["provider_miss"]
            item["actual"] = {"answered_by": row.answered_by, "error": row.error, "reply": row.text}
        items.append(item)
    return _extra_packet(kind, rows, frozenset(case.shot_id for case in cases), items)


def _whole_text_chips(shot: Shot) -> list[dict[str, object]]:
    """The chips a text answer offers, and whether a tap on each is a bare lookup."""
    language = LANGUAGES[shot.lang]
    parsed = extract_answer(shot.text, shot.source, language)
    if not isinstance(parsed, ParsedText):
        return []
    return [
        {"chip": segment.label, "bare": not unit_context(segment.context, segment.label, language)}
        for segment in parsed.segments
    ]


def _branch_actual(shot: Shot) -> dict[str, object]:
    actual: dict[str, object] = {
        "kind": shot.metrics.get("actual_kind"),
        "provider": shot.answered_by,
        "payload_valid": shot.metrics.get("payload_valid"),
        "headword": shot.payload.get("word"),
        "carded": bool(shot.metrics.get("four_cards_ready")),
        "card_fronts": shot.metrics.get("card_fronts"),
        "payload_kind": shot.payload.get("kind"),
    }
    if shot.metrics.get("actual_kind") == "text":
        actual["chips"] = _whole_text_chips(shot)
    return actual


def headword_mark(shot: Shot) -> str:
    """Whether a unit headword kept the mark its submission closes on, or nothing where
    there is no unit headword or no mark."""
    word = shot.payload.get("word")
    mark = closing_mark(shot.source)
    if shot.payload.get("kind") != "unit" or not isinstance(word, str) or not mark:
        return ""
    return "kept" if closing_mark(word) == mark else "dropped"


def headword_comma(shot: Shot) -> str:
    """Whether a unit headword kept the comma its submission has between two words, or
    nothing where there is no unit headword or no such comma."""
    word = shot.payload.get("word")
    if shot.payload.get("kind") != "unit" or not isinstance(word, str) or not has_word_comma(shot.source):
        return ""
    return "kept" if has_word_comma(word) else "dropped"


def headword_quoted(shot: Shot) -> bool:
    word = shot.payload.get("word")
    if shot.payload.get("kind") != "unit" or not isinstance(word, str) or not word.strip():
        return False
    word = word.strip()
    return word[0] in _QUOTATION_MARKS or word[-1] in _QUOTATION_MARKS


def _availability_categories(shot: Shot, category: str) -> set[str]:
    categories = {category}
    if not shot.metrics.get("answered"):
        categories.add("provider_miss")
    elif not shot.metrics.get("payload_valid"):
        categories.add("unusable")
    return categories


def _judged(row: Shot | None) -> dict[str, object] | str:
    """What the judgement a tap asks beside its article said, where this directory asked it."""
    if row is None:
        return "not asked"
    verdict = parse_attestation(row.text)
    return {
        "used": verdict.used if verdict is not None else None,
        "answered_by": row.answered_by,
        "error": row.error,
        "answer": row.text,
    }


def whole_text_review_packet(
    rows: dict[str, Shot],
    asked: frozenset[str],
    judgements: dict[str, Shot],
) -> dict[str, object]:
    items = []
    for expected_shot in whole_text_chip_shots():
        if expected_shot.shot_id not in asked:
            continue
        shot = rows.get(expected_shot.shot_id)
        chip = WHOLE_TEXT_CHIP_BY_ID[expected_shot.shot_id]
        expected: dict[str, object] = {
            "kind": "unit",
            "carried_context": chip.carried,
            "asked_as": (
                "a bare lookup of the chip's wording: the text it carries holds no "
                "word beyond the chip's own, so the app asks with no context"
            ),
            "read_the_card": (
                "the card is built from the answer's own examples: judge the sense, "
                "the translations and each example sentence as a card front"
            ),
        }
        judged = _judged(judgements.get(attestation_id(expected_shot.shot_id)))
        if judged != "not asked":
            expected["judgement"] = "used: a refusal ends the tap with no card"
        if shot is None:
            items.append(
                _review_item(
                    expected_shot,
                    {"provider_miss"},
                    expected=expected,
                    actual={"attempt": "missing"},
                ),
            )
            continue
        categories = _availability_categories(shot, "whole_text_chip")
        actual = _branch_actual(shot)
        if judged != "not asked":
            actual["judgement"] = judged
        items.append(_review_item(shot, categories, expected=expected, actual=actual))
    return _extra_packet("whole-text", rows, asked, items)


def typed_review_packet(rows: dict[str, Shot], asked: frozenset[str]) -> dict[str, object]:
    items = []
    for expected_shot in typed_verdict_shots():
        if expected_shot.shot_id not in asked:
            continue
        shot = rows.get(expected_shot.shot_id)
        case = TYPED_BY_ID[expected_shot.shot_id]
        expected: dict[str, object] = {
            "kind": case.expected_kind,
            "class": TYPED_CLASSES[case.klass],
            "asked_as": (
                "typed into the submit box exactly as shown, punctuation included, "
                "where the answer decides unit or text"
            ),
        }
        if closing_mark(case.typed) and case.expected_kind == "unit":
            expected["headword_mark"] = case.headword_mark or "either"
        if case.klass == INNER_COMMA:
            expected["headword_comma"] = "kept"
        if shot is None:
            items.append(
                _review_item(
                    expected_shot,
                    {"provider_miss"},
                    expected=expected,
                    actual={"attempt": "missing"},
                ),
            )
            continue
        categories = _availability_categories(shot, "typed_verdict")
        if shot.metrics.get("hard_verdict_error"):
            categories.add("wrong_branch")
        actual = _branch_actual(shot)
        if headword_mark(shot):
            actual["headword_mark"] = headword_mark(shot)
        if headword_comma(shot):
            actual["headword_comma"] = headword_comma(shot)
        items.append(_review_item(shot, categories, expected=expected, actual=actual))
    return _extra_packet("typed", rows, asked, items)


def article_review_packet(rows: dict[str, Shot], asked: frozenset[str]) -> dict[str, object]:
    items = []
    for expected_shot in article_shots():
        if expected_shot.shot_id not in asked:
            continue
        case = ARTICLE_BY_ID[expected_shot.shot_id]
        expected: dict[str, object] = {
            "card_word": case.carded,
            "also_correct": list(case.also),
            "requirement": case.requirement,
            "asked_as": (
                "a chip tapped in the sentence shown, asked as the selected-unit prompt"
                if case.context
                else "typed into the submit box exactly as shown"
            ),
            "read_the_card": (
                "judge the article and the headword on the word sides, whether the translations "
                "of the carded sense translate that dictionary form rather than the typed "
                "inflection, and each example sentence as a card front: its own articles, case "
                "and endings stay as written"
            ),
        }
        shot = rows.get(expected_shot.shot_id)
        if shot is None:
            items.append(
                _review_item(
                    expected_shot,
                    {"provider_miss"},
                    expected=expected,
                    actual={"attempt": "missing"},
                ),
            )
            continue
        categories = _availability_categories(shot, "noun_article")
        if shot.metrics.get("payload_valid") and not shot.metrics.get("carded_as_expected"):
            categories.add("card_word_differs")
        actual = {
            **_branch_actual(shot),
            "word_relation": shot.metrics.get("word_relation"),
            "card_word": shot.metrics.get("card_word"),
            "card_fields": shot.metrics.get("card_fields"),
            "headword": shot.payload.get("word"),
            "card_translations": shot.metrics.get("card_translations"),
            "citations": shot.metrics.get("citations"),
            "rejection": shot.metrics.get("rejection"),
            "context_sense": shot.payload.get("context_sense"),
        }
        items.append(_review_item(shot, categories, expected=expected, actual=actual))
    return _extra_packet("articles", rows, asked, items)
