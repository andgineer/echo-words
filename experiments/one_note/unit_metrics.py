"""What a unit answer puts on the card."""

import re
from collections import Counter
from html import unescape

from echo_words.anki_notes import card_fields
from echo_words.answer_parser import CARD_DELIMITER
from echo_words.card import ParsedAnswer, ParsedUnit
from echo_words.card_parser import CardParseError, parse_answer_payload
from echo_words.scripts import fold_for_match, sentence_is_source_language
from echo_words.wording import split_words

from one_note.article_cases import ARTICLE_BY_ID
from one_note.languages import LANGUAGES, TARGET_NAME, normalize, tokens
from one_note.shots import Shot, asks_for_unit
from one_note.tier_cases import CLICK_BY_ID, EXPECTED_EXPRESSION_PARTS, NEIGHBOUR_BY_ID, TYPO_BY_ID

_ORIGIN = re.compile(r"происход|этимолог|заимств|восход|исконн|образован", re.IGNORECASE)
_USAGE = re.compile(r"употреб|использ|сочетан|сочетаем", re.IGNORECASE)
_MORPHOLOGY = re.compile(
    r"<table>|форм|спряж|склон|множествен|причаст|презенс|претерит|прошедш",
    re.IGNORECASE,
)

# Mostly written in the target language, because that is what a forms table labels its
# rows in and this bench answers into Russian only. The Latin names are here because a
# German or Serbian article labels a paradigm in its own grammatical tradition, and the
# abbreviations because a table cell is where a category gets shortened.
_GRAMMAR_TERMS = re.compile(
    r"падеж|именительн|родительн|дательн|винительн|творительн|предложн|звательн|местн"
    r"|\b(?:им|род|дат|вин|твор|предл|мест)\.?\s?п(?:ад)?\.|"
    r"настоящ|прошедш|будущ|наклонени|спряжен|склонен|"
    r"[123]-е лицо|лицо:|\b(?:1|2|3)\s?л\.|единственное число|множественное число|"
    r"\b(?:ед|мн)\.\s?ч\.|"
    r"мужской род|женский род|средний род|"
    r"инфинитив|причасти|деепричасти|императив|"
    r"существительное|прилагательное|наречие|глагол\b|предлог\b|союз\b|местоимение|"
    r"\bон, она, оно\b|"
    r"\b(?:Nominativ|Genitiv|Dativ|Akkusativ|Vokativ|Instrumental|Lokativ|"
    r"Präsens|Präteritum|Perfekt|Futur|Konjunktiv|Imperativ|Partizip|Infinitiv|"
    r"Singular|Plural|Maskulinum|Femininum|Neutrum)\b",
    re.IGNORECASE,
)


def forms_table_terms(analysis: str) -> list[str]:
    """Forms-table cells naming a grammatical category, which the answer may not do.

    A presence regex over the whole article would score an ordinary usage note as a
    violation, so only table cells are read, and the cell itself is returned rather
    than the fragment that matched: the reviewer needs to see what was printed.
    """
    return sorted(
        {
            cell
            for table in re.findall(r"<table>.*?</table>", analysis, re.DOTALL)
            for raw in re.findall(r"<td>(.*?)</td>", table, re.DOTALL)
            if _GRAMMAR_TERMS.search(cell := re.sub(r"<[^>]*>", "", raw).strip())
        },
    )


def _sentence_form_issue(
    highlighted: object,
    *,
    submitted: str = "",
    target_lexeme: str = "",
) -> str | None:
    """Read the one sentence form the contract asks for, and nothing beside it.

    The example carries its sentence once, marked; a separate plain copy was asked for
    by an older contract and is not sent any more. Reading that absent field reported
    every example as malformed and hid the real defects behind the noise.
    """
    if not isinstance(highlighted, str):
        return "missing sentence form"
    spans = list(re.finditer(r"<b>([^<>]+)</b>", highlighted))
    if not spans:
        return "missing highlight"
    # With no plain copy to compare against, markup is what the sentence is judged on:
    # anything but the highlight itself changes what the card front says.
    if re.search(r"<(?!/?b>)[^<>]*>", highlighted):
        return "markup other than the highlight"
    text = re.sub(r"<b>([^<>]+)</b>", r"\1", highlighted)
    outside = re.sub(r"<b>[^<>]+</b>", "", highlighted)
    if not any(char.isalpha() for char in unescape(outside)):
        return "whole sentence is the unit"
    if submitted:
        target_tokens = set(tokens(target_lexeme))
        submitted_counts = Counter(
            token for token in tokens(submitted) if token in target_tokens
        )
        text_counts = Counter(tokens(text))
        target_counts = Counter(
            tokens(" ".join(match.group(1) for match in spans)),
        )
        if any(
            target_counts[token] < min(count, text_counts[token])
            for token, count in submitted_counts.items()
            if text_counts[token]
        ):
            return "submitted token occurs outside target"
    return None


def sentence_issues(shot: Shot) -> list[dict[str, object]]:
    issues = []
    meanings = shot.payload.get("meanings")
    if not isinstance(meanings, list):
        return issues
    for meaning_index, meaning in enumerate(meanings):
        if not isinstance(meaning, dict) or not isinstance(meaning.get("examples"), list):
            continue
        for example_index, example in enumerate(meaning["examples"]):
            if not isinstance(example, dict):
                continue
            issue = _sentence_form_issue(
                example.get("highlighted"),
                submitted=shot.source if not shot.context else "",
                target_lexeme=str(shot.payload.get("word", "")),
            )
            if issue is not None:
                issues.append(
                    {
                        "meaning": meaning_index,
                        "example": example_index,
                        "issue": issue,
                        "evidence": example,
                    },
                )
    return issues


_BOLD_SPAN_RAW = re.compile(r"<b>(.*?)</b>", re.DOTALL)


def _examples_with_foreign_letters(shot: Shot) -> list[dict[str, object]]:
    """Raw examples the production filter drops for a letter the source cannot spell.

    The card front the reader would have got is what this walks: the sentence around
    the highlight, tested exactly as the parser tests it. A non-empty list is the drop
    happening on a real answer, and that answer's card is built from what survived.
    An empty one proves only that no sentence used a separating letter — for a source
    language sharing the target's script there are three or four of those, so it is no
    evidence that the sentences were in the source language. Only reading them is.
    """
    dropped = []
    language = LANGUAGES[shot.lang]
    meanings = shot.payload.get("meanings")
    if not isinstance(meanings, list):
        return dropped
    for meaning_index, meaning in enumerate(meanings):
        if not isinstance(meaning, dict) or not isinstance(meaning.get("examples"), list):
            continue
        for example_index, example in enumerate(meaning["examples"]):
            if not isinstance(example, dict) or not isinstance(example.get("highlighted"), str):
                continue
            outside = unescape(_BOLD_SPAN_RAW.sub("", example["highlighted"]))
            if not sentence_is_source_language(outside, language, TARGET_NAME):
                dropped.append(
                    {
                        "meaning": meaning_index,
                        "example": example_index,
                        "evidence": example,
                    },
                )
    return dropped


def _sense_labels(shot: Shot) -> list[dict[str, object]]:
    """Every raw sense label of a polysemous answer, with what production does to it.

    The label is printed beside the headword on the bare front whose answer is the
    translations, so one written in the target language, or one repeating a word of
    its own translations, is the answer printed above the question; production empties
    those. How many survive is what says whether the front keeps its disambiguation,
    and whether a surviving cue is any use is the reviewer's to judge.
    """
    language = LANGUAGES[shot.lang]
    meanings = shot.payload.get("meanings")
    if not isinstance(meanings, list) or len(meanings) < 2:
        return []
    rows: list[dict[str, object]] = []
    for index, meaning in enumerate(meanings):
        if not isinstance(meaning, dict):
            continue
        raw = meaning.get("label")
        label = raw.strip() if isinstance(raw, str) else ""
        offered = meaning.get("translations")
        translations = [item for item in offered if isinstance(item, str)] if isinstance(
            offered,
            list,
        ) else []
        answered = {
            fold_for_match(word, language)
            for translation in translations
            for word in split_words(translation)
        }
        cued = {fold_for_match(word, language) for word in split_words(label)}
        if not label:
            verdict = "absent"
        elif not sentence_is_source_language(label, language, TARGET_NAME):
            verdict = "target_language"
        elif cued & answered:
            verdict = "repeats_translation"
        else:
            verdict = "kept"
        rows.append(
            {
                "meaning": index,
                "label": label,
                "translations": translations,
                "verdict": verdict,
            },
        )
    return rows


def vocab_metrics(shot: Shot, parsed: ParsedUnit, analysis: str) -> dict:
    note = parsed.note
    example = note.meaning.examples[0]
    requested_parts = tokens(shot.source)
    highlighted_parts = tokens(" ".join(re.findall(r"<b>(.*?)</b>", example.highlighted)))
    expected_expression_parts = EXPECTED_EXPRESSION_PARTS.get(shot.shot_id)
    expression_parts = tuple(segment.label for segment in parsed.segments)
    click_case = CLICK_BY_ID.get(shot.shot_id)
    raw_sentence_issues = sentence_issues(shot)
    typo_case = TYPO_BY_ID.get(shot.shot_id)
    # The correction is applied rather than offered: the note carries the attested
    # spelling, and the entry tells the reader their own spelling was not a word.
    typo_word_exact = typo_case is None or normalize(note.word, shot.lang) == normalize(
        typo_case.suggestion,
        shot.lang,
    )
    # The harm this arm exists to prevent: an entry headed by the very spelling the
    # reader mistyped, which is the one card that would teach them the mistake.
    typo_heads_submission = typo_case is not None and normalize(
        note.word,
        shot.lang,
    ) == normalize(typo_case.submitted, shot.lang)
    typo_relation_exact = typo_case is None or parsed.word_relation == "typo"
    typo_suggestion_exact = typo_case is None or not parsed.suggestion
    neighbour_case = NEIGHBOUR_BY_ID.get(shot.shot_id)
    # Nothing routes a near neighbour into a field any more. What the reader can still
    # be told is what the article says, so that is what the arm measures.
    neighbour_offered = bool(parsed.suggestion)
    neighbour_kept = normalize(note.word, shot.lang) == normalize(
        shot.source,
        shot.lang,
    ) and parsed.word_relation != "typo"
    neighbour_named = bool(
        neighbour_case
        and neighbour_case.neighbour
        and normalize(neighbour_case.neighbour, shot.lang)
        in set(tokens(analysis, shot.lang))
    )
    sense_labels = _sense_labels(shot) if shot.payload.get("kind") == "unit" else []
    return {
        "word_valid": bool(note.word),
        "card_word": note.word,
        "meanings": len(note.meanings),
        "meanings_valid": bool(note.meanings),
        "four_cards_ready": bool(
            note.word
            and note.meaning.translations
            and example.highlighted
            and example.gapped
        ),
        "sense_chips_ready": all(meaning.examples for meaning in note.meanings),
        "origin": bool(_ORIGIN.search(analysis)),
        "usage": bool(_USAGE.search(analysis)),
        "morphology": bool(_MORPHOLOGY.search(analysis)),
        "morphology_required": shot.expects_morphology,
        "has_forms_table": "<table>" in analysis,
        "forms_table_terms": forms_table_terms(analysis),
        "context_example_exact": example.text == shot.context if shot.context else True,
        "context_parts_highlighted": all(
            part in highlighted_parts for part in requested_parts
        )
        if shot.context
        else True,
        # What must be marked is the unit's words in the sentence. A tap submits the
        # chip's name, which is the answer's dictionary form, so the submitted string
        # is the wrong thing to compare against — the fixture knows the words.
        "context_surface_exact": highlighted_parts
        == (tokens(click_case.label) if click_case is not None else requested_parts)
        if shot.context
        else True,
        # A tap on a chip named by its dictionary form is a tap on an expression, and
        # its parts are worth having: `auf` + `stehen`, `give` + `up`. What must stay
        # empty is a tap that submits the words as they stand — there the unit is the
        # sentence's own fragment, and breaking it up again offers nothing.
        "context_segments_empty": (
            not parsed.segments
            if shot.context
            and (click_case is None or tokens(click_case.label) == tokens(shot.source))
            else True
        ),
        # The fixture names a chip by the words it spans, and a tap submits that chip's
        # own name — its dictionary form — so the two are no longer the same string.
        # Which chip was tapped is settled by `find_segment`, which will not build the
        # shot at all unless it found that one; what was submitted is checked by
        # `context_surface_exact`, against the words the fixture names.
        "click_target_exact": click_case is None or bool(shot.source),
        "click_target_kind_exact": click_case is None
        or shot.selected_segment_kind == click_case.segment_kind,
        "expression_parts": len(parsed.segments)
        if shot.expression and not shot.context
        else 0,
        "expression_parts_exact": expected_expression_parts is None
        or expression_parts == expected_expression_parts,
        "expression_contexts_exact": expected_expression_parts is None
        or (
            len(parsed.segments) == len(expected_expression_parts)
            and all(segment.context == example.text for segment in parsed.segments)
        ),
        "targeted_sentence_forms": all(
            _sentence_form_issue(item.highlighted) is None
            for meaning in note.meanings
            for item in meaning.examples
        ),
        "raw_sentence_issues": raw_sentence_issues,
        "raw_sentence_forms_exact": not raw_sentence_issues,
        "examples_with_foreign_letters": (
            _examples_with_foreign_letters(shot) if shot.payload.get("kind") == "unit" else []
        ),
        "sense_labels": sense_labels,
        "sense_labels_offered": sum(row["verdict"] != "absent" for row in sense_labels),
        "sense_labels_kept": sum(row["verdict"] == "kept" for row in sense_labels),
        "word_relation": parsed.word_relation,
        "typo_word_exact": typo_word_exact,
        "typo_heads_submission": typo_heads_submission,
        "typo_relation_exact": typo_relation_exact,
        "typo_suggestion_exact": typo_suggestion_exact,
        "typo_success": (
            typo_word_exact and typo_relation_exact and typo_suggestion_exact
        ),
        "neighbour_offered": neighbour_offered,
        "neighbour_kept_submission": neighbour_kept,
        "neighbour_named_in_prose": neighbour_named,
        "neighbour_false_offer": (
            neighbour_case is not None and not neighbour_case.neighbour and neighbour_offered
        ),
        "card_fronts": [
            note.card_word,
            ", ".join(note.meaning.translations),
            example.highlighted,
            example.gapped,
        ],
    }


def article_metrics(shot: Shot, parsed: ParsedAnswer | None) -> dict[str, object]:
    """What the card prints for the word, rendered as the live app renders it, against
    what the fixture says the reader must see."""
    case = ARTICLE_BY_ID[shot.shot_id]
    if not isinstance(parsed, ParsedUnit):
        return {
            "card_word": None,
            "carded_as_expected": False,
            "citation_added": False,
            "card_translations": [],
            "rejection": rejection_reason(shot),
            "citations": _citations(shot),
        }
    rendered = card_fields(parsed.note)
    word = unescape(rendered["Word"])
    return {
        "card_word": word,
        "card_fields": rendered,
        "card_translations": parsed.note.meaning.translations,
        "carded_as_expected": case.carded_as(word),
        # Anything the card prints around the headword the note is about.
        "citation_added": word != parsed.note.word,
        "rejection": None,
        "citations": _citations(shot),
    }


def _citations(shot: Shot) -> list[object]:
    meanings = shot.payload.get("meanings") if shot.payload.get("kind") == "unit" else None
    return [item.get("citation") for item in meanings or [] if isinstance(item, dict)]


def rejection_reason(shot: Shot) -> str | None:
    """Why the parser refused the card, in its own words: the screen counts a refusal, the
    reviewer needs to know what caused it."""
    at = shot.text.find(CARD_DELIMITER)
    if at < 0:
        return "no answer block" if shot.text else None
    try:
        parse_answer_payload(
            shot.text[at + len(CARD_DELIMITER) :],
            shot.source,
            LANGUAGES[shot.lang],
            unit_intent=asks_for_unit(shot),
            context=shot.context,
            target=TARGET_NAME,
        )
    except CardParseError as exc:
        return str(exc)
    return None
