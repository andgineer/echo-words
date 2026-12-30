"""Scoring one answer."""

import json
import re

from backend_bench import answer_language, split_answer
from echo_words.answer_parser import (
    CARD_DELIMITER,
    MAX_COMPLETE_ANSWER_CHARS,
    extract_answer,
    parse_attestation,
    parse_reverse,
    parse_submission_language,
)
from echo_words.answer_reading import visible_analysis
from echo_words.card import ParsedAnswer, ParsedText, ParsedUnit
from echo_words.follow_up import reading_text
from echo_words.prompt import MAX_DETAIL_CHARS
from echo_words.sanitizer import sanitize_html

from one_note.languages import LANGUAGES, TARGET_NAME, normalize
from one_note.reverse_metrics import score_reverse
from one_note.shots import (
    ARTICLE_KIND,
    DEEP_TRANSLATION_KIND,
    FOLLOW_UP_KINDS,
    JUDGEMENT_KINDS,
    LANGUAGE_BY_ID,
    LANGUAGE_KIND,
    READINGS_KIND,
    REVERSE_KIND,
    Shot,
    asks_for_unit,
)
from one_note.text_metrics import (
    first_lookup_exact,
    raw_payload,
    recoverable,
    coverage,
    raw_combinations,
)
from one_note.tier_cases import (
    ACCEPTABLE_UNIT_VERDICTS,
    DEFENSIBLE_UNIT_VERDICTS,
    EXPECTED_UNIT_OVERRIDES,
    NO_COMBINATION_SHOTS,
)
from one_note.unit_metrics import sentence_issues, article_metrics, vocab_metrics

_ALLOWED_TAGS = {"b", "i", "table", "tr", "td"}
_BOLD_START = re.compile(r"^<b>[^<]+</b>")
_RAW_TAG = re.compile(r"<[^>]*>|[<>]")

_UNIT_BRANCH_FIELDS = frozenset(
    {"word", "word_relation", "suggestion", "meanings", "context_sense", "segments"},
)
_TEXT_BRANCH_FIELDS = frozenset({"combinations"})


def format_ok(analysis: str) -> bool:
    tags = {tag.casefold() for tag in re.findall(r"</?([A-Za-z][A-Za-z0-9]*)", analysis)}
    markdown = bool(
        re.search(
            # A numbered or bulleted line is prose under pre-wrap and the prompt
            # allows it; only what the prompt forbids counts as a violation.
            r"\*\*|\*[^*\n]+\*|^#{1,6} ",
            analysis,
            re.MULTILINE,
        ),
    )
    return not (tags - _ALLOWED_TAGS) and not markdown


def _mixed_branch(payload: dict) -> bool:
    kind = payload.get("kind")
    return bool(
        (kind == "text" and _UNIT_BRANCH_FIELDS & set(payload))
        or (kind == "unit" and _TEXT_BRANCH_FIELDS & set(payload))
    )


def _sanitized_html_safe(value: str) -> bool:
    stack: list[str] = []
    for token in _RAW_TAG.findall(value):
        opening = re.fullmatch(r"<([a-z]+)>", token)
        if opening is not None and opening.group(1) in _ALLOWED_TAGS:
            stack.append(opening.group(1))
            continue
        closing = re.fullmatch(r"</([a-z]+)>", token)
        if (
            closing is None
            or closing.group(1) not in _ALLOWED_TAGS
            or not stack
            or stack.pop() != closing.group(1)
        ):
            return False
    return not stack


def _parsed_payload_sanitized(parsed: ParsedText | ParsedUnit | None) -> bool:
    if not isinstance(parsed, ParsedUnit):
        return True
    return all(
        _sanitized_html_safe(value)
        for meaning in parsed.note.meanings
        for example in meaning.examples
        for value in (example.highlighted, example.gapped)
    )


def judgement_refused(shot: Shot | None) -> bool:
    """Whether the standalone judgement withheld the wording.

    It is the only call that judges: the article prompt asks for no verdict of its
    own. An unreadable answer is an absent judgement, never a refusal.
    """
    if shot is None:
        return False
    verdict = parse_attestation(shot.text)
    return verdict is not None and not verdict.used


def attested_carded(shot: Shot) -> bool:
    """A dictionary article headed by the submitted wording, which is what cards it."""
    if shot.payload.get("kind") != "unit":
        return False
    return normalize(shot.payload.get("word"), shot.lang) == normalize(shot.source, shot.lang)


def _verdict_outcome(shot: Shot, actual_kind: str | None) -> str | None:
    if shot.expected_kind is None:
        return None
    if actual_kind not in {"unit", "text"}:
        return "unusable"
    if actual_kind == shot.expected_kind:
        return "correct"
    if shot.shot_id in ACCEPTABLE_UNIT_VERDICTS and actual_kind == "unit":
        return "acceptable"
    if shot.shot_id in DEFENSIBLE_UNIT_VERDICTS and actual_kind == "unit":
        return "ambiguous"
    return "hard_error"


def _payload_parses_unrepaired(text: str) -> bool:
    """Whether the card JSON stood on its own, before `extract_answer` repaired it."""
    at = text.find(CARD_DELIMITER)
    if at < 0:
        return False
    try:
        json.JSONDecoder().raw_decode(text[at + len(CARD_DELIMITER) :].lstrip())
    except (json.JSONDecodeError, TypeError):
        return False
    return True


def _wordlist_chips(shot: Shot, parsed: ParsedAnswer | None) -> int:
    """The chips the reader ends with. Nothing judges a submit-box submission, so the
    text branch is the only thing that leaves the reader a chip per word."""
    return len(parsed.segments) if isinstance(parsed, ParsedText) else 0


def score(shot: Shot) -> Shot:
    if shot.kind in FOLLOW_UP_KINDS or shot.kind == READINGS_KIND:
        shot.metrics = {"answered": bool(shot.text.strip()) and not shot.error}
        return shot
    if shot.kind == DEEP_TRANSLATION_KIND:
        rendered = reading_text(sanitize_html(visible_analysis(shot.text)))
        shot.metrics = {
            "answered": bool(shot.text.strip()) and not shot.error,
            "rendered_article": bool(rendered),
            "within_bound": len(shot.text) <= MAX_DETAIL_CHARS,
            "no_card_block": CARD_DELIMITER not in shot.text,
        }
        return shot
    if shot.kind == REVERSE_KIND:
        return score_reverse(shot)
    if shot.kind == LANGUAGE_KIND:
        target = LANGUAGE_BY_ID[shot.shot_id].target
        shot.payload, _raw_error = raw_payload(shot.text)
        shot.metrics = {
            "answered": bool(shot.text) and not shot.error,
            "card_block": CARD_DELIMITER in shot.text,
            "named": str(shot.payload.get("submission_language") or ""),
            "submission_language": parse_submission_language(shot.text, LANGUAGES[shot.lang], target),
        }
        return shot
    if shot.shot_id in EXPECTED_UNIT_OVERRIDES:
        shot.expected_kind = "unit"
    analysis, _raw = split_answer(shot.text)
    shot.payload, raw_error = raw_payload(shot.text)
    unit_intent = asks_for_unit(shot)
    parsed = extract_answer(
        shot.text,
        shot.source,
        LANGUAGES[shot.lang],
        unit_intent=unit_intent,
        context=shot.context,
        target=TARGET_NAME,
    )
    semantic_parsed = parsed
    unit_intent_wrong_branch = False
    if parsed is None and unit_intent and shot.payload.get("kind") == "text":
        candidate = extract_answer(
            shot.text,
            shot.source,
            LANGUAGES[shot.lang],
            context=shot.context,
        )
        if isinstance(candidate, ParsedText):
            semantic_parsed = candidate
            unit_intent_wrong_branch = True
    actual_kind = semantic_parsed.kind if semantic_parsed is not None else None
    verdict_outcome = _verdict_outcome(shot, actual_kind)
    article_unit = bool(_BOLD_START.match(analysis.strip()))
    within_answer_bound = len(shot.text) <= MAX_COMPLETE_ANSWER_CHARS
    sanitized_analysis = sanitize_html(analysis)
    raw_sentence_issues = sentence_issues(shot) if shot.payload.get("kind") == "unit" else []
    common = {
        "answered": bool(shot.text) and not shot.error,
        "raw_parse_error": raw_error,
        "payload_valid": parsed is not None,
        "payload_repaired": parsed is not None and not _payload_parses_unrepaired(shot.text),
        "semantic_payload_valid": semantic_parsed is not None,
        "unit_intent_wrong_branch": unit_intent_wrong_branch,
        "actual_kind": actual_kind,
        "verdict_correct": actual_kind == shot.expected_kind,
        "verdict_outcome": verdict_outcome,
        "hard_verdict_error": verdict_outcome == "hard_error",
        "answer_language": answer_language(analysis) if shot.text else None,
        "format_ok": format_ok(analysis) if shot.text else False,
        "article_chars": len(analysis),
        "article_unit": article_unit,
        "article_matches": actual_kind is not None
        and article_unit is (actual_kind == "unit"),
        "mixed_branch": _mixed_branch(shot.payload),
        "within_answer_bound": within_answer_bound,
        "accepted_payload_safe": parsed is None
        or (
            within_answer_bound
            and _sanitized_html_safe(sanitized_analysis)
            and _parsed_payload_sanitized(parsed)
        ),
        "context_sense_leak": (
            "context_sense" in shot.payload and not shot.context
        ),
        "raw_sentence_issues": raw_sentence_issues,
        "raw_sentence_forms_exact": not raw_sentence_issues,
        # A word list has no unit to extract, so carding one as a dictionary entry is
        # the failure. A refusal is not: production reads a refused multi-word
        # submission as text and leaves the reader a chip for each word.
        "wordlist_carded": shot.kind == "wordlist" and isinstance(parsed, ParsedUnit),
        "wordlist_chips": _wordlist_chips(shot, semantic_parsed)
        if shot.kind == "wordlist"
        else 0,
    }
    if isinstance(semantic_parsed, ParsedText):
        raw_items = raw_combinations(shot)
        shot.metrics = {
            **common,
            **coverage(shot, semantic_parsed),
            "segments": len(semantic_parsed.segments),
            "combination_contract_valid": isinstance(
                shot.payload.get("combinations"),
                list,
            ),
            "negative_control_clean": not raw_items
            if shot.shot_id in NO_COMBINATION_SHOTS
            else True,
            "minimal_combination_contract": all(
                set(item).issubset({"label", "surface", "why"})
                for item in raw_items
            ),
            "no_card_fields": not (
                {"word", "meanings", "segments"} & set(shot.payload)
            ),
            "recoverable": recoverable(shot),
            "first_lookup_exact": first_lookup_exact(shot),
        }
    elif isinstance(semantic_parsed, ParsedUnit):
        shot.metrics = {
            **common,
            **vocab_metrics(shot, semantic_parsed, analysis),
        }
    else:
        shot.metrics = common
    if shot.kind == ARTICLE_KIND:
        shot.metrics.update(article_metrics(shot, parsed))
    return shot


def complete(shot: Shot) -> bool:
    # A standalone judgement answers with neither branch, so completeness for it is a
    # readable judgement. Judging it by the branch keys made every resume re-ask all of
    # them, and kept the last attempt where every other kind keeps the first.
    if shot.kind in JUDGEMENT_KINDS:
        return parse_attestation(shot.text) is not None
    if shot.kind == REVERSE_KIND:
        return parse_reverse(shot.text, LANGUAGES[shot.lang], TARGET_NAME) is not None
    if shot.kind in {*FOLLOW_UP_KINDS, DEEP_TRANSLATION_KIND, READINGS_KIND}:
        return bool(shot.metrics.get("answered"))
    if shot.kind == LANGUAGE_KIND:
        return bool(shot.metrics.get("card_block"))
    return bool(
        shot.metrics.get("answered")
        and (
            shot.metrics.get("payload_valid")
            or shot.metrics.get("semantic_payload_valid")
        )
        and shot.metrics.get("actual_kind") in {"unit", "text"}
    )
