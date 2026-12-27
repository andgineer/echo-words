"""What a text answer covers: its words, its chips, and the units registered for the sentence."""

import re

from backend_bench import parse_json_object, split_answer
from echo_words.card import ParsedText
from echo_words.segments import Segment, fill_text_segments
from echo_words.wording import split_words, unit_context

from one_note.languages import LANGUAGES, normalize, tokens
from one_note.shots import Shot
from one_note.tier_cases import (
    ACCEPTED_SURFACE_ALTERNATIVES,
    EXPECTED_LOOKUPS,
    EXPECTED_SURFACE_GROUPS,
    FUNCTION_WORDS,
)

# A chip the learner would card wrong is not a unit recovered, so the gate counts
# only the two match kinds that card the registered entry: an exact chip, and a
# surface registered in ACCEPTED_SURFACE_ALTERNATIVES. An expanded or partial
# boundary is reported beside it as a diagnostic and gates nothing.
CARDABLE_MATCHES = frozenset({"exact", "accepted alternative"})
MIN_SHARED_WORDS = 2
MAX_BOUNDARY_DRIFT = 1


def _raw_payload(text: str) -> tuple[dict, str | None]:
    _analysis, raw = split_answer(text)
    value, error = parse_json_object(raw)
    return value or {}, error


def raw_combinations(shot: Shot) -> list[dict]:
    raw = shot.payload.get("combinations")
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def _match_label(label: str, source: list[str], claimed: set[int], lang: str) -> list[int]:
    available = [index for index in range(len(source)) if index not in claimed]
    matched: list[int] = []
    for part in split_words(label):
        wanted = normalize(part, lang)
        found = next(
            (index for index in available if normalize(source[index], lang) == wanted),
            None,
        )
        if found is None:
            return []
        matched.append(found)
        available.remove(found)
    return sorted(matched)


def _carried_context(shot: Shot, segment: Segment) -> str:
    """The text, except for a combination that leaves it no further word, which
    carries none."""
    spans = segment.surface or segment.label
    if len(split_words(spans)) > 1:
        return unit_context(shot.source, spans, LANGUAGES[shot.lang])
    return shot.source


def coverage(shot: Shot, parsed: ParsedText) -> dict:
    source = split_words(shot.source)
    claimed: set[int] = set()
    unmatched: list[str] = []
    # The one-word chips must walk the source left to right; a combination repeats
    # words which already have their own chip, so it is only located, never consumed.
    cursor = 0
    for segment in parsed.segments:
        # A chip is named by the answer — a dictionary form — and carries the words it
        # spans separately. What has to be found in the sentence is those words.
        spans = segment.surface or segment.label
        parts = split_words(spans)
        if len(parts) > 1:
            if not _match_label(spans, source[cursor:], set(), shot.lang):
                unmatched.append(segment.label)
            continue
        if cursor < len(source) and normalize(source[cursor], shot.lang) == normalize(
            parts[0] if parts else segment.label,
            shot.lang,
        ):
            claimed.add(cursor)
            cursor += 1
        else:
            unmatched.append(segment.label)
    function_indices = {
        index
        for index, token in enumerate(source)
        if normalize(token) in FUNCTION_WORDS[shot.lang]
    }
    expected = EXPECTED_SURFACE_GROUPS.get(shot.shot_id, ())
    combination_labels = _filled_combination_labels(shot)
    lookups = [tokens(item.get("label", ""), shot.lang) for item in raw_combinations(shot)]
    expected_lookups = EXPECTED_LOOKUPS.get(shot.shot_id, ())
    registered = _registered_unit_matches(
        shot,
        expected,
        combination_labels,
        standalone={normalize(source[index], shot.lang) for index in claimed},
    )
    return {
        "words_total": len(source),
        "words_covered": len(claimed),
        "coverage": len(claimed) / len(source) if source else 1.0,
        "missing": [word for index, word in enumerate(source) if index not in claimed],
        "unmatched_labels": unmatched,
        "source_order": len(claimed) == len(source),
        "function_total": len(function_indices),
        "function_covered": len(function_indices & claimed),
        "contexts_exact": all(
            segment.context == _carried_context(shot, segment) for segment in parsed.segments
        ),
        "labels_valid": all(bool(segment.label) for segment in parsed.segments),
        "expected_found": registered["exact"],
        "expected_total": len(expected),
        "registered_units_found": registered["found"],
        "registered_units_cardable": registered["cardable"],
        "registered_units_total": len(expected),
        "registered_unit_matches": registered["matches"],
        "registered_unit_misses": registered["misses"],
        "registered_merged_neighbor_chips": registered["merged"],
        "expected_lookups_found": sum(
            _lookup_named(tokens(label, shot.lang), lookups)
            for label in expected_lookups
        ),
        "expected_lookups_total": len(expected_lookups),
    }


def _lookup_named(wanted: list[str], returned: list[list[str]]) -> bool:
    # A label may name the unit with its object or subject slot spelled out. A label
    # missing one of the expected parts still names a different, narrower entry.
    # Closing up the internal spaces also accepts `infrage` for `in Frage`.
    joined = "".join(wanted)
    return any(
        set(wanted) <= set(found) or "".join(found) == joined
        for found in returned
        if found
    )


def _filled_combination_labels(shot: Shot) -> list[tuple[int, str]]:
    tagged = []
    for index, item in enumerate(raw_combinations(shot)):
        value = dict(item)
        value["why"] = f"__bench_combination_{index}__"
        tagged.append(value)
    filled = fill_text_segments(tagged, shot.source, LANGUAGES[shot.lang])
    result = []
    for segment in filled:
        match = re.fullmatch(r"__bench_combination_(\d+)__", segment.reason)
        if match is not None:
            # These are compared against the sentence's own words, so a chip named by
            # its dictionary form is represented here by the words it spans.
            result.append((int(match.group(1)), segment.surface or segment.label))
    return result


def _registered_unit_matches(
    shot: Shot,
    expected_surfaces: tuple[tuple[str, ...], ...],
    filled: list[tuple[int, str]],
    *,
    standalone: set[str] | None = None,
) -> dict[str, object]:
    claimed: set[int] = set()
    matches: list[dict[str, object]] = []
    misses: list[str] = []
    for position, group in enumerate(expected_surfaces):
        wanted_ordered = tuple(normalize(word, shot.lang) for word in group)
        wanted = {normalize(word, shot.lang) for word in group}
        candidates: list[tuple[int, int, str, str]] = []
        for raw_index, visible in filled:
            if raw_index in claimed:
                continue
            visible_ordered = tuple(tokens(visible, shot.lang))
            visible_parts = set(tokens(visible, shot.lang))
            if visible_ordered == wanted_ordered:
                candidates.append((0, raw_index, visible, "exact"))
                continue
            if wanted.issubset(visible_parts):
                candidates.append((1, raw_index, visible, "expanded boundary"))
                continue
            alternatives = ACCEPTED_SURFACE_ALTERNATIVES.get(
                (shot.shot_id, position),
                (),
            )
            if visible_ordered in {
                tuple(normalize(word, shot.lang) for word in alternative)
                for alternative in alternatives
            }:
                candidates.append((2, raw_index, visible, "accepted alternative"))
                continue
            omitted = wanted - visible_parts
            if (
                len(wanted & visible_parts) >= MIN_SHARED_WORDS
                and len(omitted) <= MAX_BOUNDARY_DRIFT
                and len(visible_parts - wanted) <= MAX_BOUNDARY_DRIFT
                and omitted <= (standalone or set())
            ):
                candidates.append((3, raw_index, visible, "partial boundary"))
        if not candidates:
            misses.append(" ".join(group))
            continue
        _priority, raw_index, visible, match_kind = min(candidates)
        claimed.add(raw_index)
        matches.append(
            {
                "expected": " ".join(group),
                "chip": visible,
                "match": match_kind,
            },
        )

    merged: list[dict[str, object]] = []
    for _raw_index, visible in filled:
        visible_parts = set(tokens(visible, shot.lang))
        contained = [
            " ".join(group)
            for group in expected_surfaces
            if {normalize(word, shot.lang) for word in group}.issubset(visible_parts)
        ]
        if len(contained) > 1:
            merged.append({"chip": visible, "contains": contained})

    return {
        "found": len(matches),
        "exact": sum(match["match"] == "exact" for match in matches),
        "cardable": sum(match["match"] in CARDABLE_MATCHES for match in matches),
        "matches": matches,
        "misses": misses,
        "merged": merged,
    }


def _registered_units_found(
    shot: Shot,
    expected_surfaces: tuple[tuple[str, ...], ...],
    filled: list[tuple[int, str]],
) -> int:
    return int(_registered_unit_matches(shot, expected_surfaces, filled)["found"])


def _recoverable(shot: Shot) -> bool:
    accepted = {normalize(value, shot.lang) for value in shot.accepted}
    labels = {normalize(item.get("label", ""), shot.lang) for item in raw_combinations(shot)}
    return bool(accepted & labels)


def _first_lookup_exact(shot: Shot) -> bool:
    accepted = {normalize(value, shot.lang) for value in shot.accepted}
    items = raw_combinations(shot)
    return bool(items) and normalize(items[0].get("label", ""), shot.lang) in accepted
