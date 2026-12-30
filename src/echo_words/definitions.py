"""The small subset of Wiktionary definitions we can interpret."""

import re
import unicodedata
from dataclasses import dataclass, replace
from typing import Literal

from echo_words.languages import Language
from echo_words.scripts import other_script
from echo_words.wording import MAX_WORD_LENGTH, validate_word

SECTIONS = {"de": "German", "en": "English", "sr": "Serbo-Croatian"}
_POS = {"Noun": "noun", "Adverb": "adv", "Verb": "verb"}
_HEADING = re.compile(r"(={2,6})([^=]+)\1")
_HEAD = re.compile(r"\{\{(de|sh|en)-(noun|adv|verb)(?:\|[^{}]*)?}}")
_TAG = r"(?:1//3|1|2|3|s|p|pres|past|ind|sub|II|I|imp)"
_FORM = re.compile(
    r"\{\{verb form of\|de\|([^|{}]+)\|\|" + _TAG + r"(?:(?:\|;)?\|" + _TAG + r")*}}\.?"
)
_ERROR = re.compile(r"\{\{misspelling of\|(de|sh|en)\|([^|{}]+)}}\.?")
_LABEL = re.compile(r"\{\{lb\|(de|sh|en)\|([^{}]+)}} ")
_WORDS = r"[A-Za-z]+(?: [A-Za-z]+)*"
_LINK = rf"\[\[{_WORDS}(?:\|{_WORDS})?]]"
_GLOSS = re.compile(rf"(?:[Tt]o (?:be |\({_LINK}\) )?)?{_LINK}")
# Stop each inline reference at the next tag so malformed starts cannot rescan the line.
_REFERENCE = r"[^<>\n]*(?:/>|>[^<\n]*</ref>)"
_TRAILING_REFERENCE = re.compile(r"<ref\b" + _REFERENCE + r"\Z", re.IGNORECASE)
_HIDDEN = re.compile(
    r"<(?:nowiki|pre|syntaxhighlight|source|code|gallery|math|includeonly)\b"
    r"|<ref\b(?!" + _REFERENCE + r")",
    re.IGNORECASE,
)


def normalize_candidate(word: str) -> str:
    # Allow decomposed letters, but bound the quadratic cost of reordering long runs of marks.
    return unicodedata.normalize("NFC", word) if len(word) <= 4 * MAX_WORD_LENGTH else ""


@dataclass(frozen=True)
class Evidence:
    kind: Literal["form", "headword", "misspelling", "conflict", "unknown"]
    title: str = ""
    revision: int | None = None
    target: str = ""

    def links_to(self, lemma: str) -> bool:
        return self.kind == "form" and self.target == normalize_candidate(lemma)


UNKNOWN = Evidence("unknown")


def _has_gloss(line: str, code: str) -> bool:
    if label := _LABEL.match(line):
        if label[1] != code:
            return False
        # A regional restriction on a shared page may exclude Serbian.
        if code == "sh" and not set(label[2].split("|")) <= {"Serbian", "uncountable"}:
            return False
        line = line[label.end() :]
    return bool(_GLOSS.match(line))


def _head_kind(line: str, pos: str, code: str) -> str:
    if code == "de" and pos == "verb" and line == "{{head|de|verb form}}":
        return "form"
    if line == "{{head|" + code + "|misspelling}}":
        return "misspelling"
    header = _HEAD.fullmatch(line)
    return "headword" if header and header.groups() == (code, pos) else ""


def _sense(line: str, head: str, code: str) -> Evidence:
    line = _TRAILING_REFERENCE.sub("", line).rstrip()
    if head == "form" and (match := _FORM.fullmatch(line)):
        return Evidence("form", target=match[1])
    if head == "misspelling" and (match := _ERROR.fullmatch(line)) and match[1] == code:
        return Evidence("misspelling", target=match[2])
    if head == "headword" and _has_gloss(line, code):
        return Evidence("headword")
    return UNKNOWN


def _without_comments(text: str) -> str:
    # Scan delimiters once. Searching for an end at each unmatched start is quadratic.
    parts = []
    start = 0
    inside = False
    for marker in re.finditer(r"<!--|-->", text):
        if marker[0] == "<!--":
            if inside:
                return ""
            parts.append(text[start : marker.start()])
            inside = True
        else:
            if not inside:
                return ""
            start = marker.end()
            inside = False
    parts.append(text[start:])
    return "" if inside else "".join(parts)


def _visible_lines(text: str) -> list[str]:
    text = _without_comments(text)
    if "<!--" in text or _HIDDEN.search(text) or text.lstrip().lower().startswith("#redirect"):
        return []

    # Skip multiline templates. An unclosed one could conceal another definition.
    lines = []
    depth = 0
    # Only LF starts a wiki line, including inside reference markup.
    for line in text.split("\n"):
        nested = depth
        depth += line.count("{{") - line.count("}}")
        if depth < 0:
            return []
        if not nested and not depth:
            lines.append(line.rstrip())
        elif not nested and line.startswith("#") and not line.startswith(("#:", "#*")):
            # Keep a multiline definition as unreadable evidence against a unique target.
            lines.append("#")
    return [] if depth else lines


def _senses(text: str, language: Language) -> set[Evidence]:
    code = "sh" if language.code == "sr" else language.code
    selected = False
    pos = head = ""
    found = set()
    for line in _visible_lines(text):
        if line.startswith("=="):
            head = pos = ""
            heading = _HEADING.fullmatch(line)
            if not heading:
                selected = False
            elif heading[1] == "==":
                selected = heading[2].strip() == SECTIONS[language.code]
            elif selected:
                pos = _POS.get(heading[2].strip(), "")
        elif pos and line.startswith("{{"):
            head = _head_kind(line, pos, code)
        elif selected and line.startswith("#") and not line.startswith(("#:", "#*")):
            sense = _sense(line[1:].lstrip(" \t"), head, code)
            if sense.target:
                target = normalize_candidate(sense.target)
                if not target.isalpha() or validate_word(target, language):
                    return set()
                sense = replace(sense, target=target)
            found.add(sense)
    return found


def read_definitions(title: str, revision: int, text: str, language: Language) -> Evidence:
    senses = _senses(text, language)
    found = senses - {UNKNOWN}
    if len(found) > 1:
        return Evidence("conflict", title, revision)
    if not found:
        return UNKNOWN
    sense = found.pop()
    # A gloss can establish a headword on its own. A link must be unambiguous.
    if sense.target and UNKNOWN in senses:
        return UNKNOWN
    return replace(sense, title=title, revision=revision)


def read_serbian_noun(title: str, revision: int, text: str, language: Language) -> Evidence:
    # The Serbian edition also has Latin cross-references. Require the Cyrillic
    # entry itself and a definition, not just the link to its other spelling.
    latin = other_script(title, language)
    heading = (
        f"== {title} ([[Викиречник:Српски|српски]], [[Викиречник:Latinica|lat.]] [[{latin}]])) =="
    )
    lines = text.split("\n", 9)
    minimum_lines = 9
    if (
        len(lines) >= minimum_lines
        and lines[:4] == [f"'''{title}'''", heading, "", "=== Именица ==="]
        and re.fullmatch(r"\{\{српски-именица\|род=[мжс]}}", lines[4])
        and lines[5:7] == ["", "{{Значење|"]
        and re.fullmatch(
            r"# [А-Яа-яЉЊЏЂЈЋљњџђјћ][^{}<>\[\]]+", _TRAILING_REFERENCE.sub("", lines[7])
        )
        and lines[8] == "}}"
    ):
        return Evidence("headword", title, revision)
    return UNKNOWN
