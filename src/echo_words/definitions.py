"""The small subset of Wiktionary definitions we can interpret."""

import re
import unicodedata
from dataclasses import dataclass, replace
from typing import Literal

from echo_words.language_catalog import catalog_language
from echo_words.languages import Language
from echo_words.lexicon import SERBO_CROATIAN, SERBO_CROATIAN_WIKI
from echo_words.scripts import other_script
from echo_words.wording import MAX_WORD_LENGTH, validate_word

# Where Wiktionary's section names and template codes differ from the language directory.
_OTHER_SECTIONS = {
    **dict.fromkeys(SERBO_CROATIAN, {"Serbo-Croatian": SERBO_CROATIAN_WIKI}),
    "no": {"Norwegian": "no", "Norwegian Bokmål": "nb", "Norwegian Nynorsk": "nn"},
}
_PART = re.compile(
    r"adjective|adverb|article|circumposition|conjunction|determiner|interjection|noun|numeral"
    r"|particle|postposition|preposition|pronoun|proper noun|verb",
    re.IGNORECASE,
)
# Headword templates may shorten the same names.
_PART_NAME = re.compile(
    rf"(?:{_PART.pattern}|adj|adv|art|conj?|det|int|interj|intj|num|pcl|postp|prep|pron|propn?)s?"
)
_HEADING = re.compile(r"(={2,6})([^=]+)\1")
# A mark after any depth of numbering makes an example or a quotation, not a definition.
_DEFINITION = re.compile(r"#+(?![#:*])")
_HEAD = re.compile(r"\{\{([^{}|]+)(?:\|([^{}|]*))?(?:\|([^{}|]*))?")
_TAG = r"(?:1//3|1|2|3|s|p|pres|past|ind|sub|II|I|imp)"
_FORM = re.compile(
    r"\{\{verb form of\|de\|([^|{}]+)\|\|" + _TAG + r"(?:(?:\|;)?\|" + _TAG + r")*}}\.?"
)
_ERROR = re.compile(r"\{\{misspelling of\|([^|{}]+)\|([^|{}]+)}}\.?")
_BRACES = re.compile(r"\{\{|}}")
_LABELS = {"lb", "lbl", "label", "tlb"}
# These templates print the definition they are given.
_DEFINITIONS = {"n-g", "ng", "non-gloss", "non-gloss definition", "tcl"}
# Entries often gloss a word with a link to the English one.
_LINKS = {"l", "link", "ll"}
# Names of people and places are not vocabulary.
_NAMES = {"place", "surname", "given name"}
# These boxes link a word's other alphabets, and may stand before the headword line.
_ALPHABETS = ("{{az-variant|", "{{uz-variant|")
# Words in their own right, defined through another word. Every other definition of this
# shape names an inflection, an error or an outdated spelling.
_RELATED = {
    "alternative form of",
    "alternative spelling of",
    "alt form",
    "alt form of",
    "altform",
    "alt sp",
    "augmentative of",
    "clip of",
    "clipping of",
    "diminutive of",
    "ellipsis of",
    "endearing diminutive of",
    "female equivalent of",
    "femeq",
    "standard spelling of",
    "syn of",
    "synonym of",
    "verbal noun of",
}
# SLDE is Swiss spelling, where `Strasse` is right. German taught elsewhere calls it an error.
_NOT_CURRENT = re.compile(r"from\d*=(?:SLDE|.*\b(?:obsolete|archaic|rare)\b)")
_NOT_WORDING = re.compile(r"\[\[[^\[\]|:]*:[^\[\]]*]]|\([^()]*\)")
_LETTER = re.compile(r"[^\W\d_]")
_SERBIA = r"Serbian?|sr|Ekavian|Vojvodina"
_CROATIA = r"Croatian?|hr|Dalmatian?|Istria|Slavonia|Ikavian|Kajkavian|Chakavian|Čakavian"
_BOSNIA = r"Bosnian?|bs|Herzegovina"
_MONTENEGRO = r"Montenegro|Montenegrin|cnr"
_IJEKAVIAN = r"I?[Jj]ekavian"


def _varieties(*names: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\w-])(?:{'|'.join(names)})(?![\w-])")


# The varieties that keep a definition for each learner, then those that exclude it otherwise.
# Ijekavian is standard in Croatia and Bosnia, so alone it excludes only Serbian.
_REGIONS = {
    "sr": (_varieties(_SERBIA), _varieties(_CROATIA, _BOSNIA, _MONTENEGRO, _IJEKAVIAN)),
    "hr": (_varieties(_CROATIA), _varieties(_SERBIA, _BOSNIA, _MONTENEGRO)),
    "bs": (_varieties(_BOSNIA), _varieties(_SERBIA, _CROATIA, _MONTENEGRO)),
}
# English Wiktionary titles use the plain one, except in Uzbek.
_APOSTROPHES = str.maketrans("’ʼʻ", "'''")
_TAGS = re.compile(
    r"<(/?)(nowiki|pre|syntaxhighlight|source|code|gallery|math|includeonly|ref)(?=[\s/>])"
    r"[^<>]*(>?)",
    re.IGNORECASE,
)
# Wikitext cannot contain control characters, so these cannot be mistaken for its own.
_REFERENCE = "\x01"
_LITERAL = "\x02"


def normalize_candidate(word: str) -> str:
    # Allow decomposed letters, but bound the quadratic cost of reordering long runs of marks.
    if len(word) > 4 * MAX_WORD_LENGTH:
        return ""
    return unicodedata.normalize("NFC", word).translate(_APOSTROPHES)


def is_word(text: str) -> bool:
    """Letters alone, or with an apostrophe between them as in Ukrainian `здоров'я`."""
    return all(part.isalpha() for part in text.split("'"))


@dataclass(frozen=True)
class Evidence:
    kind: Literal["form", "headword", "misspelling", "conflict", "unknown"]
    title: str = ""
    revision: int | None = None
    target: str = ""

    def links_to(self, lemma: str) -> bool:
        return self.kind == "form" and self.target == normalize_candidate(lemma)


UNKNOWN = Evidence("unknown")


def _templates(line: str) -> tuple[str, list[list[str]]]:
    """The wording outside templates, and each outermost template split into its parts."""
    wording = []
    templates = []
    start = depth = 0
    for brace in _BRACES.finditer(line):
        if brace[0] == "{{":
            if not depth:
                wording.append(line[start : brace.start()])
                start = brace.end()
            depth += 1
        else:
            depth -= 1
            if depth < 0:
                return "", []
            if not depth:
                templates.append(line[start : brace.start()].split("|"))
                start = brace.end()
    return " ".join([*wording, line[start:]]), templates


def sections(language: Language) -> dict[str, str]:
    """The Wiktionary sections about a language, each with the code its templates carry."""
    entry = catalog_language(language.code)
    return _OTHER_SECTIONS.get(language.code) or ({entry.english: entry.code} if entry else {})


def _elsewhere(templates: list[list[str]], language: Language) -> bool:
    """Whether regional labels restrict a word to varieties other than the learner's."""
    if language.code not in _REGIONS:
        return False
    included, excluded = _REGIONS[language.code]
    labels = " ".join(part for name, *parts in templates if name in _LABELS for part in parts)
    return bool(excluded.search(labels)) and not included.search(labels)


def _defines_word(line: str, code: str, language: Language) -> bool:
    wording, templates = _templates(line.lstrip("# \t"))
    names = {name for name, *_ in templates}
    related = {
        name
        for name, *parts in templates
        if name in _RELATED and not any(map(_NOT_CURRENT.match, parts))
    }
    if names & _NAMES or any(name.endswith(" of") for name in names - related):
        return False
    if any(parts[:1] != [code] for name, *parts in templates if name in _LABELS):
        return False
    if _elsewhere(templates, language):
        return False
    glossed = any(name in _LINKS and parts[:1] == ["en"] for name, *parts in templates)
    return bool(
        related or glossed or names & _DEFINITIONS or _LETTER.search(_NOT_WORDING.sub("", wording))
    )


def _head_kind(line: str, pos: str, code: str) -> str | None:
    if code == "de" and pos == "verb" and line == "{{head|de|verb form}}":
        return "form"
    header = _HEAD.match(line)
    if not header:
        return None
    name, first, second = header.groups()
    if name == "head":
        part = second if first == code else None
    elif name in {f"{code}-head", f"{code}-pos"}:
        # Without a part of speech the template takes the one in the heading above it.
        part = first if first and first[0].isalpha() and "=" not in first else pos
    elif name.startswith(f"{code}-"):
        part = name.removeprefix(f"{code}-")
        # Only the part of speech matters in `sv-verb-reg`. `sv-verb-form` is an inflected form.
        if "form" not in part:
            part = part.split("-", 1)[0]
    else:
        return None
    if name == "head" and part == "misspelling":
        return "misspelling"
    return "headword" if part and _PART_NAME.fullmatch(part) else ""


def _sense(line: str, head: str | None, code: str, language: Language) -> Evidence:
    line = line.rstrip(f"{_REFERENCE} \t")
    if head == "form" and (match := _FORM.fullmatch(line)):
        return Evidence("form", target=match[1])
    if head == "misspelling" and (match := _ERROR.fullmatch(line)) and match[1] == code:
        return Evidence("misspelling", target=match[2])
    # The headword line may sit under a heading that is not read, such as Contraction (`gimmie`).
    if head == "misspelling" or "{{misspelling of|" in line:
        return Evidence("misspelling")
    if head == "headword" and _defines_word(line, code, language):
        return Evidence("headword")
    return UNKNOWN


def _checked(sense: Evidence, language: Language) -> Evidence:
    if not sense.target:
        return sense
    target = normalize_candidate(sense.target)
    valid = is_word(target) and not validate_word(target, language)
    return replace(sense, target=target if valid else "")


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


def _without_tags(text: str) -> str:
    # Like comments, scan once. Mark each place so that removal cannot create new markup.
    parts = []
    start = 0
    inside = ""
    for tag in _TAGS.finditer(text):
        name = tag[2].lower()
        if inside and inside != "ref" and not (tag[1] and name == inside):
            continue
        if not tag[3]:
            return ""
        if inside:
            if not tag[1] or name != inside:
                return ""
            inside = ""
        else:
            if tag[1]:
                return ""
            parts += text[start : tag.start()], _REFERENCE if name == "ref" else _LITERAL
            if not tag[0].endswith("/>"):
                inside = name
        start = tag.end()
    parts.append(text[start:])
    return "" if inside else "".join(parts)


def _visible_lines(text: str) -> list[str]:
    text = _without_tags(_without_comments(text))
    if "<!--" in text or text.lstrip().lower().startswith("#redirect"):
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


def _senses(text: str, language: Language) -> list[Evidence]:
    codes = sections(language)
    code = ""
    pos = ""
    head = None
    found = []
    for line in _visible_lines(text):
        if line.startswith("=="):
            pos = ""
            head = None
            heading = _HEADING.fullmatch(line)
            if not heading:
                code = ""
            elif heading[1] == "==":
                code = codes.get(heading[2].strip(), "")
            elif code and _PART.fullmatch(heading[2].strip()):
                pos = heading[2].strip().lower()
        elif pos and line.startswith("{{") and not line.startswith(_ALPHABETS):
            # Other templates may sit between the headword line and its definitions.
            if head is None:
                head = _head_kind(line, pos, code)
            if _elsewhere(_templates(line)[1], language):
                head = ""
        elif code and _DEFINITION.match(line):
            found.append(_checked(_sense(line[1:].lstrip(" \t"), head, code, language), language))
    return found


def read_definitions(title: str, revision: int, text: str, language: Language) -> Evidence:
    senses = _senses(text, language)
    if Evidence("headword") in senses:
        # Everyday words are often also an error for another word, listed after their own
        # meanings (`advice`).
        first = next(s.kind for s in senses if s.kind in {"headword", "misspelling"})
        return Evidence("headword" if first == "headword" else "conflict", title, revision)
    links = {sense for sense in senses if sense.target}
    if len(links) > 1:
        return Evidence("conflict", title, revision)
    # A link must be the only definition.
    if not links or links != set(senses):
        return UNKNOWN
    return replace(links.pop(), title=title, revision=revision)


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
            r"# [А-Яа-яЉЊЏЂЈЋљњџђјћ][^{}<>\[\]]+", _without_tags(lines[7]).rstrip(_REFERENCE)
        )
        and lines[8] == "}}"
    ):
        return Evidence("headword", title, revision)
    return UNKNOWN
