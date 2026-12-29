"""The small subset of English Wiktionary definitions we can interpret."""

import re
import unicodedata
from dataclasses import dataclass, replace
from typing import Literal

from echo_words.languages import Language
from echo_words.wording import validate_word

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
_GLOSS = re.compile(r"(?:[Tt]o (?:be |\(\[\[[^\[\]{}]+]]\) )?)?\[\[[^\[\]{}]+]]")
# Stop each inline reference at the next tag so malformed starts cannot rescan the line.
_HIDDEN = re.compile(
    r"<(?:nowiki|pre|syntaxhighlight|code|gallery|math|includeonly)\b"
    r"|<ref\b(?![^<>\n]*(?:/>|>[^<\n]*</ref>))",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Evidence:
    kind: Literal["form", "headword", "misspelling", "conflict", "unknown"]
    title: str = ""
    revision: int | None = None
    target: str = ""

    def links_to(self, lemma: str) -> bool:
        return self.kind == "form" and self.target == unicodedata.normalize("NFC", lemma)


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


def _sense(line: str, head: str, pos: str, language: Language) -> Evidence:
    code = "sh" if language.code == "sr" else language.code
    if (
        code == "de"
        and pos == "verb"
        and head == "{{head|de|verb form}}"
        and (match := _FORM.fullmatch(line))
    ):
        return Evidence("form", target=match[1])
    if (
        head == "{{head|" + code + "|misspelling}}"
        and (match := _ERROR.fullmatch(line))
        and match[1] == code
    ):
        return Evidence("misspelling", target=match[2])
    header = _HEAD.fullmatch(head)
    if header and header.groups() == (code, pos) and _has_gloss(line, code):
        return Evidence("headword")
    return UNKNOWN


def _visible_lines(text: str) -> list[str]:
    if text.count("<!--") != text.count("-->") or _HIDDEN.search(text):
        return []
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    if "<!--" in text or text.lstrip().lower().startswith("#redirect"):
        return []

    # Skip multiline templates. An unclosed one could conceal another definition.
    lines = []
    depth = 0
    for line in text.splitlines():
        nested = depth
        depth += line.count("{{") - line.count("}}")
        if depth < 0:
            return []
        if not nested and not depth:
            lines.append(line.rstrip())
    return [] if depth else lines


def _senses(text: str, language: Language) -> set[Evidence]:
    selected = False
    pos = head = ""
    found = set()
    for line in _visible_lines(unicodedata.normalize("NFC", text)):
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
            head = line
        elif pos and line.startswith("#"):
            found.add(_sense(line[1:].lstrip(" \t"), head, pos, language))
    found.discard(UNKNOWN)
    return found


def read_definitions(title: str, revision: int, text: str, language: Language) -> Evidence:
    found = _senses(text, language)
    if len(found) > 1:
        return Evidence("conflict", title, revision)
    if not found:
        return UNKNOWN
    sense = found.pop()
    target = sense.target
    if target and (not target.isalpha() or validate_word(target, language)):
        return UNKNOWN
    return replace(sense, title=title, revision=revision)
