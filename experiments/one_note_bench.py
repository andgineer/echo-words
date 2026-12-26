"""Production-flow bench for the answer contract, complete chips and four cards.

The calling actions ask the real free pool, or the paid tier with `--paid
<alias>`, which spends real money. The report uses production prompt
construction and answer parsing, combines the verdict matrix with downstream
text/unit checks, separates archived prompt generations, and separates
deterministic contracts from thresholded model quality. Provider availability
and exact-boundary diagnostics stay visible without being misreported as
semantic success or zero-tolerance product contracts.

Raw answers are append-only so scoring can be changed without buying them again.
The smoke tier is 61 calls, confirmation 131 and full 222, plus the second
judgements a run happens to need. A tier answered by a different tier of model
belongs in its own `--out`: answers are matched by prompt hash, which two tiers
share, so one directory would let them stand in for each other.

Run:
    uv run python experiments/one_note_bench.py run --tier smoke --resume \
      --wait 180 --pace 2 --concurrency 1 \
      --out experiments/.bench-one-note-post
    uv run python experiments/one_note_bench.py run-clicks --tier smoke --resume \
      --wait 300 --pace 2 --concurrency 1 \
      --out experiments/.bench-one-note-post
    uv run python experiments/one_note_bench.py run-corrections --tier smoke \
      --resume --out experiments/.bench-one-note-post
    uv run python experiments/one_note_bench.py report \
      --tier smoke --out experiments/.bench-one-note-post

The reverse lookup is measured on its own, in its own `--out`: 68 reverse calls, the
Serbian article and judgement for four Russian words, and the second judgements
those answers happen to need. `report` screens whichever of the two a directory holds.
    uv run python experiments/one_note_bench.py run-reverse --resume \
      --wait 180 --pace 2 --concurrency 1 --out experiments/.bench-reverse
    uv run python experiments/one_note_bench.py report --out experiments/.bench-reverse

A chip whose carried text is nothing but its own wording, and typed submissions whose
branch the answer decides — formulas, expressions and other ready-made chunks with the
punctuation copied with them, formulas whose closing mark is their own, formulas without
punctuation, formulas whose own wording has a comma between its words, and clauses,
free combinations and word lists that stay text, some with such a comma — are measured
on demand and outside every tier. A chip is asked only by id, and so is the judgement a
tap asks beside it (`attestation-` and the chip's id); the typed set by `run-typed`,
60 calls, or any part of it by id. `report` screens each on its own wherever a
directory holds it, over the fixtures that directory asked.
    uv run python experiments/one_note_bench.py run-clicks --resume --pace 2 \
      --concurrency 1 --out experiments/.bench-whole-text-chip \
      --shot whole-chip-de-bis-gleich whole-chip-en-good-night whole-chip-sr-laku-noc
    uv run python experiments/one_note_bench.py run-typed --resume --pace 2 \
      --concurrency 1 --out experiments/.bench-typed
    uv run python experiments/one_note_bench.py report --out experiments/.bench-typed

Nouns carded in the form a learner memorises, article and all, beside controls that
must come back as typed, are measured on their own as well: 23 calls by `run-articles`, or any
of them by id. French and Spanish are asked as the editor would add them, outside the
configured three, to see the one rule reach an article language nobody tuned it on.
    uv run python experiments/one_note_bench.py run-articles --resume --pace 2 \
      --concurrency 1 --out experiments/.bench-citation-form-v2
    uv run python experiments/one_note_bench.py report --out experiments/.bench-citation-form-v2

Follow-up questions about a recorded entry are measured on their own too, in their own
`--out`: 6 calls, the second turn asked after the reply its first turn actually got.
    uv run python experiments/one_note_bench.py run-follow-up --resume --pace 2 \
      --concurrency 1 --out experiments/.bench-follow-up
    uv run python experiments/one_note_bench.py report --out experiments/.bench-follow-up

Sentence follow-up uses three recorded translations and five free calls, including a question about the paid article
and one following the reply that was actually received. Deep translation asks
the same three passages through the configured paid detail model and its parameters.
    uv run python experiments/one_note_bench.py run-sentence-follow-up --resume \
      --pace 2 --concurrency 1 --out experiments/.bench-sentence-follow-up
    uv run python experiments/one_note_bench.py report --out experiments/.bench-sentence-follow-up
    uv run python experiments/one_note_bench.py run-deep-translation --paid gpt-mini --resume \
      --pace 2 --concurrency 1 --out experiments/.bench-sentence-deep-translation-v2
    uv run python experiments/one_note_bench.py report --out experiments/.bench-sentence-deep-translation-v2
"""

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import sys
import time
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from html import unescape
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(Path(__file__).parent))

from backend_bench import (  # noqa: E402
    Pacer,
    answer_language,
    drain,
    load_keys,
    log,
    parse_json_object,
    resolve_paid,
    split_answer,
)
from bench_items import SENTENCES  # noqa: E402
from echo_words.anki_notes import card_fields  # noqa: E402
from echo_words.answer_reading import visible_analysis  # noqa: E402
from echo_words.card import ParsedAnswer, ParsedText, ParsedUnit  # noqa: E402
from echo_words.card_parser import CardParseError, parse_answer_payload  # noqa: E402
from echo_words.config import settings  # noqa: E402
from echo_words.follow_up import (  # noqa: E402
    follow_up_material,
    follow_up_prompt,
    reading_text,
)
from echo_words.language_catalog import catalog_language  # noqa: E402
from echo_words.languages import Language, load_languages  # noqa: E402
from echo_words.scripts import fold_for_match, sentence_is_source_language  # noqa: E402
from echo_words.wording import (  # noqa: E402
    plain_text,
    plain_unit,
    split_words,
    unit_context,
    validate_text,
    validate_word,
    without_word_commas,
)
from echo_words.llm_backend import POOL_FASTEST_OF  # noqa: E402
from echo_words.answer_parser import (  # noqa: E402
    CARD_DELIMITER,
    MAX_COMPLETE_ANSWER_CHARS,
    extract_answer,
    json_object,
    parse_attestation,
    parse_reverse,
    parse_submission_language,
    reverse_example_issue,
)
from echo_words.prompt import (  # noqa: E402
    MAX_DETAIL_CHARS,
    Chip,
    Exchange,
    build_attestation_prompt,
    build_deep_translation_prompt,
    build_prompt,
    build_reverse_prompt,
)
from echo_words.sanitizer import sanitize_html  # noqa: E402
from echo_words.segments import Segment, fill_text_segments  # noqa: E402
from llmbroker import AsyncBroker, StreamReplacementError  # noqa: E402
from llmbroker.direct import AsyncDirectClient  # noqa: E402
from language_items import LANGUAGE_CASES, LanguageCase  # noqa: E402
from reverse_items import (  # noqa: E402
    OFFER_WORDS,
    REVERSE_CASES,
    ReverseCase,
)
from unit_verdict_bench import FIXTURES as VERDICT_FIXTURES  # noqa: E402

TARGET_CODE = "ru"
TARGET_NAME = "Russian"


def _as_the_editor_writes_it(code: str) -> Language:
    """A language added from the app's directory: a deck, a script, and nothing else.

    No dictionary code, no voice and no prompt hints — the editor writes none of them,
    so this is what a Cyrillic source language actually reaches the prompt as.
    """
    entry = catalog_language(code)
    if entry is None:
        raise RuntimeError(f"{code} is not in the language directory")
    return Language(code=code, name=entry.name, deck=entry.deck, script=entry.script)


LANGUAGES = {
    **load_languages(REPO / "languages.example.toml"),
    **{code: _as_the_editor_writes_it(code) for code in ("bg", "uk", "fr", "es")},
}
_WORD = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", re.UNICODE)
_ORIGIN = re.compile(r"происход|этимолог|заимств|восход|исконн|образован", re.IGNORECASE)
_USAGE = re.compile(r"употреб|использ|сочетан|сочетаем", re.IGNORECASE)
_MORPHOLOGY = re.compile(
    r"<table>|форм|спряж|склон|множествен|причаст|презенс|претерит|прошедш",
    re.IGNORECASE,
)
_ALLOWED_TAGS = {"b", "i", "table", "tr", "td"}
_BOLD_START = re.compile(r"^<b>[^<]+</b>")
_RAW_TAG = re.compile(r"<[^>]*>|[<>]")
_OBSOLETE_PROMPTS = (
    Path(__file__).parent / "prompts" / "one-note-text.txt",
    Path(__file__).parent / "prompts" / "one-note-vocab.txt",
)

EN_TEXT = [
    ("I gave up after ten minutes.", (("give up",),)),
    ("The book is on the table.", ()),
    ("The children are playing in the garden.", ()),
    ("He is looking forward to the trip.", (("look forward to",),)),
    ("Although it was raining, we went outside.", ()),
]

BARE_CASES = [
    ("bare-en-bank", "en", "bank", False, False),
    ("bare-en-reluctant", "en", "reluctant", False, False),
    ("bare-en-give-up", "en", "give up", True, True),
    ("bare-de-bank", "de", "Bank", True, False),
    ("bare-de-verantwortung", "de", "Verantwortung", True, False),
    ("bare-de-rad", "de", "Rad fahren", True, True),
    ("bare-sr-grad", "sr", "град", True, False),
    ("bare-sr-umoran", "sr", "уморан", True, False),
    ("bare-sr-voditi", "sr", "водити рачуна", True, True),
]
EXPECTED_EXPRESSION_PARTS = {
    "bare-en-give-up": ("give", "up"),
    "bare-de-rad": ("Rad", "fahren"),
    "bare-sr-voditi": ("водити", "рачуна"),
}
EXPRESSION_IDS = set(EXPECTED_EXPRESSION_PARTS)

INITIAL_FIXTURES = 157
VERDICT_FIXTURES_TOTAL = 122
TEXT_FIXTURES = 26
BARE_FIXTURES = 9
REGISTERED_UNITS = 22
CLICK_FIXTURES = 6
EXPRESSION_FIXTURES = 3

MIN_USABLE_INITIAL = 142
MIN_TEXT_BRANCH = 23
MIN_BARE_CARDABLE = 8
# A chip the learner would card wrong is not a unit recovered, so the gate counts
# only the two match kinds that card the registered entry: an exact chip, and a
# surface registered in ACCEPTED_SURFACE_ALTERNATIVES. An expanded or partial
# boundary is reported beside it as a diagnostic and gates nothing.
CARDABLE_MATCHES = frozenset({"exact", "accepted alternative"})
# The floor sits at the bottom of the measured spread rather than inside it. Six
# full runs answering every text shot, re-scored through the boundary repair, have
# measured 13 through 17 of 21, so a floor above 13 reddens on the draw. The report
# prints the spread beside the count, because one sample cannot tell a two-unit
# regression from a two-unit draw and only repeated runs can raise this floor.
MIN_CARDABLE_UNITS = 13
CARDABLE_UNITS_SPREAD = (13, 17)
MIN_SHARED_WORDS = 2
MAX_BOUNDARY_DRIFT = 1
MIN_CLICK_SUCCESS = 5
MIN_EXPRESSION_SUCCESS = 2
TIER_NAMES = ("smoke", "confirmation", "full")
REVERSE_KIND = "reverse"
# Typed input whose answer names the language it is written in.
LANGUAGE_KIND = "language"
# The Serbian tab's own answer to a Russian word letters leave open: the judgement, the
# article beside it, and the second judgement of a correction the article puts in.
OFFER_KIND = "offer"
OFFER_ARTICLE_KIND = "offer-article"
OFFER_CORRECTION_KIND = "offer-correction"
REVERSE_BENCH_KINDS = frozenset({REVERSE_KIND, OFFER_KIND, OFFER_ARTICLE_KIND, OFFER_CORRECTION_KIND})
# The judgement production asks in parallel with a whole-text chip's article.
WHOLE_CHIP_JUDGEMENT_KIND = "whole-chip-judgement"
FOLLOW_UP_KIND = "follow-up"
SENTENCE_FOLLOW_UP_KIND = "sentence-follow-up"
DEEP_TRANSLATION_KIND = "deep-translation"
FOLLOW_UP_KINDS = {FOLLOW_UP_KIND, SENTENCE_FOLLOW_UP_KIND}
JUDGEMENT_KINDS = frozenset(
    {"attestation", "correction", OFFER_KIND, OFFER_CORRECTION_KIND, WHOLE_CHIP_JUDGEMENT_KIND},
)
REVERSE_FIXTURES = 68
OFFER_FIXTURES = 4
MIN_REVERSE_USABLE = 61
# Of the usable answers: a word refused, or junk carded, leaves the reader nothing.
MAX_REVERSE_VERDICT_MISSES = 0.1

_UNIT_BRANCH_FIELDS = frozenset(
    {"word", "word_relation", "suggestion", "meanings", "context_sense", "segments"},
)
_TEXT_BRANCH_FIELDS = frozenset({"combinations"})


@dataclass(frozen=True)
class ClickCase:
    shot_id: str
    text_id: str
    label: str
    segment_kind: str
    # The unit's words as they stand in the sentence, where that is not the label the
    # reader taps. A separable verb is tapped by its lemma and marked in two pieces, so
    # the screen must expect those pieces and not the lemma.
    in_context: str = ""


@dataclass(frozen=True)
class TypoCase:
    shot_id: str
    lang: str
    submitted: str
    suggestion: str


CLICK_CASES = [
    ClickCase("click-en-combination", "text-en-0", "gave up", "combination"),
    ClickCase("click-en-function", "text-en-1", "on", "standalone"),
    ClickCase("click-de-combination", "text-de-0", "steht auf", "combination"),
    ClickCase("click-de-function", "text-de-0", "Er", "standalone"),
    ClickCase("click-sr-combination", "text-sr-0", "се вратио", "combination"),
    ClickCase("click-sr-function", "text-sr-0", "Он", "standalone"),
]
CLICK_BY_ID = {case.shot_id: case for case in CLICK_CASES}
CLICK_IDS = set(CLICK_BY_ID)

# A tap on the chip that is a formula's whole wording, and typed submissions whose branch
# the answer decides. Asked on demand and screened on their own: no tier counts them and
# no gate reads them.
WHOLE_CHIP_KIND = "whole-chip"
# Every typed verdict is recorded under the kind the first typed formulas were, so the
# directories holding those still screen them apart from any tier.
TYPED_KIND = "formula"
WHOLE_TEXT_BENCH_KINDS = frozenset({WHOLE_CHIP_KIND, WHOLE_CHIP_JUDGEMENT_KIND, TYPED_KIND})


@dataclass(frozen=True)
class WholeTextChipCase:
    """The chip a formula read as text offers for its whole wording, with the text it
    came from: that same wording, so the context holds no word beyond the chip's own."""

    shot_id: str
    lang: str
    label: str
    carried: str


WHOLE_TEXT_CHIP_CASES = (
    WholeTextChipCase("whole-chip-de-bis-gleich", "de", "bis gleich", "Bis gleich!"),
    WholeTextChipCase("whole-chip-en-good-night", "en", "good night", "Good night!"),
    WholeTextChipCase("whole-chip-sr-laku-noc", "sr", "laku noć", "Laku noć!"),
    # Named with the comma the formula's own wording has between its words.
    WholeTextChipCase(
        "whole-chip-de-danke-gleichfalls", "de", "danke, gleichfalls", "Danke, gleichfalls!"
    ),
    WholeTextChipCase("whole-chip-en-no-thanks", "en", "no, thanks", "No, thanks."),
    WholeTextChipCase("whole-chip-sr-ne-hvala", "sr", "ne, hvala", "Ne, hvala."),
)
WHOLE_TEXT_CHIP_BY_ID = {case.shot_id: case for case in WHOLE_TEXT_CHIP_CASES}
WHOLE_TEXT_CHIP_IDS = frozenset(WHOLE_TEXT_CHIP_BY_ID)

# Typed into the submit box, where the answer decides unit or text. Punctuation copied
# with the words decides nothing, so only a clause reporting a situation, a free
# combination and a word list are text.
PUNCTUATED_FORMULA = "formula"
PUNCTUATED_EXPRESSION = "expression"
COPIED_CHUNK = "chunk"
KEPT_PUNCTUATION = "kept"
UNPUNCTUATED_FORMULA = "unpunctuated"
INNER_COMMA = "inner"
SITUATION_GUARD = "guard"
FREE_GUARD = "free"
COMMA_GUARD = "comma"
TYPED_CLASSES = {
    PUNCTUATED_FORMULA: "conventional formula with its punctuation",
    PUNCTUATED_EXPRESSION: "fixed expression with a copied comma or full stop",
    COPIED_CHUNK: "ready-made chunk, no formula, with copied punctuation",
    KEPT_PUNCTUATION: "formula whose closing mark is part of it",
    UNPUNCTUATED_FORMULA: "conventional formula without punctuation",
    INNER_COMMA: "formula whose own wording has a comma between its words",
    SITUATION_GUARD: "clause reporting a situation, ending in ! or ?",
    FREE_GUARD: "free combination or short word list, no punctuation",
    COMMA_GUARD: "clause or free combination with a comma between its words",
}
TEXT_CLASSES = frozenset({SITUATION_GUARD, FREE_GUARD, COMMA_GUARD})
_QUOTATION_MARKS = '"„“”«»'


def has_word_comma(text: str) -> bool:
    """Whether a comma stands between two of the words, read past the marks at the edges."""
    words = plain_unit(text)
    return without_word_commas(words) != words


def closing_mark(typed: str) -> str:
    """The mark a submission closes on, read past any quotation marks around it."""
    inner = typed.strip().rstrip(_QUOTATION_MARKS + "'‚‘’")
    return inner[-1] if inner and not inner[-1].isalnum() else ""


@dataclass(frozen=True)
class TypedVerdictCase:
    shot_id: str
    lang: str
    typed: str
    klass: str

    @property
    def expected_kind(self) -> str:
        return "text" if self.klass in TEXT_CLASSES else "unit"

    @property
    def headword_mark(self) -> str:
        """What a unit headword should do with the closing mark: keep it where it is the
        chunk's own, drop it where it only came with the copied words, or either."""
        mark = closing_mark(self.typed)
        if not mark or self.expected_kind != "unit":
            return ""
        if self.klass == KEPT_PUNCTUATION:
            return "kept"
        if self.klass in {PUNCTUATED_EXPRESSION, COPIED_CHUNK} or mark in ".,":
            return "dropped"
        return ""


TYPED_VERDICT_CASES = (
    TypedVerdictCase("formula-de-bis-gleich", "de", "Bis gleich!", PUNCTUATED_FORMULA),
    TypedVerdictCase("formula-de-gute-nacht", "de", "Gute Nacht!", PUNCTUATED_FORMULA),
    TypedVerdictCase("formula-de-bis-bald", "de", "Bis bald!", PUNCTUATED_FORMULA),
    TypedVerdictCase(
        "formula-de-glueckwunsch", "de", "Herzlichen Glückwunsch!", PUNCTUATED_FORMULA
    ),
    TypedVerdictCase("formula-de-gern-geschehen", "de", "Gern geschehen.", PUNCTUATED_FORMULA),
    TypedVerdictCase("formula-de-vielen-dank", "de", "„Vielen Dank!“", PUNCTUATED_FORMULA),
    TypedVerdictCase("formula-de-alles-klar", "de", "Alles klar?", PUNCTUATED_FORMULA),
    TypedVerdictCase("formula-en-good-night", "en", "Good night!", PUNCTUATED_FORMULA),
    TypedVerdictCase("formula-en-see-you-soon", "en", "See you soon!", PUNCTUATED_FORMULA),
    TypedVerdictCase("formula-en-thank-you", "en", "Thank you very much.", PUNCTUATED_FORMULA),
    TypedVerdictCase("formula-en-no-way", "en", "No way!", PUNCTUATED_FORMULA),
    TypedVerdictCase("formula-en-happy-birthday", "en", '"Happy birthday!"', PUNCTUATED_FORMULA),
    TypedVerdictCase("formula-sr-laku-noc", "sr", "Laku noć!", PUNCTUATED_FORMULA),
    TypedVerdictCase("formula-sr-hvala-lepo", "sr", "Hvala lepo!", PUNCTUATED_FORMULA),
    TypedVerdictCase("formula-sr-srecan-put", "sr", "Srećan put!", PUNCTUATED_FORMULA),
    TypedVerdictCase("formula-sr-dobro-jutro", "sr", "Dobro jutro.", PUNCTUATED_FORMULA),
    TypedVerdictCase(
        "expression-de-von-zeit-zu-zeit", "de", "von Zeit zu Zeit.", PUNCTUATED_EXPRESSION
    ),
    TypedVerdictCase("expression-en-other-hand", "en", "on the other hand,", PUNCTUATED_EXPRESSION),
    TypedVerdictCase("expression-sr-s-vremena", "sr", "s vremena na vreme,", PUNCTUATED_EXPRESSION),
    TypedVerdictCase("unpunctuated-de-bis-gleich", "de", "Bis gleich", UNPUNCTUATED_FORMULA),
    TypedVerdictCase("unpunctuated-en-good-night", "en", "Good night", UNPUNCTUATED_FORMULA),
    TypedVerdictCase("unpunctuated-en-see-you-soon", "en", "See you soon", UNPUNCTUATED_FORMULA),
    TypedVerdictCase("unpunctuated-sr-laku-noc", "sr", "Laku noć", UNPUNCTUATED_FORMULA),
    TypedVerdictCase("guard-de-keine-zeit", "de", "Ich habe heute keine Zeit!", SITUATION_GUARD),
    TypedVerdictCase(
        "guard-de-schluessel", "de", "Hast du meinen Schlüssel gesehen?", SITUATION_GUARD
    ),
    TypedVerdictCase("guard-en-keys", "en", "I lost my keys again!", SITUATION_GUARD),
    TypedVerdictCase("guard-en-call", "en", "Did you call her yesterday?", SITUATION_GUARD),
    TypedVerdictCase("guard-sr-kisa", "sr", "Danas pada kiša!", SITUATION_GUARD),
    TypedVerdictCase("guard-sr-sinoc", "sr", "Gde si bio sinoć?", SITUATION_GUARD),
    TypedVerdictCase("chunk-de-im-angebot", "de", "im Angebot sein.", COPIED_CHUNK),
    TypedVerdictCase("chunk-de-auf-jeden-fall", "de", "auf jeden Fall!", COPIED_CHUNK),
    TypedVerdictCase("chunk-de-in-frage-kommen", "de", "in Frage kommen,", COPIED_CHUNK),
    TypedVerdictCase("chunk-en-out-of-the-blue", "en", "out of the blue!", COPIED_CHUNK),
    TypedVerdictCase("chunk-en-make-ends-meet", "en", "to make ends meet.", COPIED_CHUNK),
    TypedVerdictCase("chunk-sr-na-kraju-krajeva", "sr", "na kraju krajeva,", COPIED_CHUNK),
    TypedVerdictCase("kept-en-happy-birthday", "en", "Happy birthday!", KEPT_PUNCTUATION),
    TypedVerdictCase("kept-en-merry-christmas", "en", "Merry Christmas!", KEPT_PUNCTUATION),
    TypedVerdictCase("kept-de-na-und", "de", "Na und?", KEPT_PUNCTUATION),
    TypedVerdictCase("kept-de-wie-bitte", "de", "Wie bitte?", KEPT_PUNCTUATION),
    TypedVerdictCase("kept-sr-sve-najbolje", "sr", "Sve najbolje!", KEPT_PUNCTUATION),
    TypedVerdictCase("free-de-frueh-aufgestanden", "de", "heute sehr früh aufgestanden", FREE_GUARD),
    TypedVerdictCase("free-de-zaun-gestrichen", "de", "den alten Zaun grün gestrichen", FREE_GUARD),
    TypedVerdictCase("free-en-gave-up-easily", "en", "gave up far too easily", FREE_GUARD),
    TypedVerdictCase("free-en-walked-slowly", "en", "walked slowly to the old station", FREE_GUARD),
    TypedVerdictCase("free-sr-vratio-se-kasno", "sr", "vratio se kasno sinoć", FREE_GUARD),
    TypedVerdictCase("free-de-aepfel-birnen", "de", "Äpfel, Birnen", FREE_GUARD),
    TypedVerdictCase("inner-de-danke-gleichfalls", "de", "Danke, gleichfalls!", INNER_COMMA),
    TypedVerdictCase("inner-de-nein-danke", "de", "Nein, danke.", INNER_COMMA),
    TypedVerdictCase(
        "inner-de-auf-die-plaetze", "de", "Auf die Plätze, fertig, los!", INNER_COMMA
    ),
    TypedVerdictCase("inner-en-no-thanks", "en", "No, thanks.", INNER_COMMA),
    TypedVerdictCase("inner-en-oh-well", "en", "Oh, well", INNER_COMMA),
    TypedVerdictCase("inner-en-well-well-well", "en", "Well, well, well", INNER_COMMA),
    TypedVerdictCase("inner-sr-ne-hvala", "sr", "Ne, hvala.", INNER_COMMA),
    TypedVerdictCase("inner-sr-hvala-takodje", "sr", "Хвала, такође!", INNER_COMMA),
    TypedVerdictCase(
        "comma-de-keine-zeit", "de", "Nein, ich habe heute keine Zeit.", COMMA_GUARD
    ),
    TypedVerdictCase("comma-en-missed-the-bus", "en", "Oh, I missed the bus again.", COMMA_GUARD),
    TypedVerdictCase("comma-sr-nisam-gledao", "sr", "Ne, nisam gledao taj film.", COMMA_GUARD),
    TypedVerdictCase("comma-de-helles-zimmer", "de", "ein großes, helles Zimmer", COMMA_GUARD),
    TypedVerdictCase("comma-en-cold-winter", "en", "a long, cold winter", COMMA_GUARD),
    TypedVerdictCase("comma-sr-svetli-stan", "sr", "велики, светли стан", COMMA_GUARD),
)
TYPED_BY_ID = {case.shot_id: case for case in TYPED_VERDICT_CASES}
TYPED_IDS = frozenset(TYPED_BY_ID)

# A noun carded in the form a learners' dictionary cites, article and all. Asked on demand and
# screened on its own: no tier counts these, and the controls beside them must come back as typed.
ARTICLE_KIND = "noun-article"


@dataclass(frozen=True)
class ArticleCase:
    shot_id: str
    lang: str
    submitted: str
    # The card's word as the reader must see it, article and all.
    carded: str
    requirement: str
    context: str = ""
    noun: bool = True
    # Another spelling German writes the same card with, as a set phrase's capital.
    also: tuple[str, ...] = ()

    def carded_as(self, word: str) -> bool:
        return word == self.carded or word in self.also


ARTICLE_CASES = (
    ArticleCase("article-de-hund", "de", "Hund", "der Hund", "a masculine noun"),
    ArticleCase("article-de-katze", "de", "Katze", "die Katze", "a feminine noun"),
    ArticleCase("article-de-haus", "de", "Haus", "das Haus", "a neuter noun"),
    ArticleCase("article-de-ferien", "de", "Ferien", "die Ferien", "a noun used only in the plural"),
    ArticleCase(
        "article-de-der-hund",
        "de",
        "der Hund",
        "der Hund",
        "a noun typed with its article: carded once, and called no misspelling",
    ),
    ArticleCase(
        "article-de-see-lake",
        "de",
        "See",
        "der See",
        "the lake sense of a spelling whose genders mean different things, tapped in a sentence",
        context="Im Sommer baden wir oft in einem kleinen See.",
    ),
    ArticleCase(
        "article-de-see-sea",
        "de",
        "See",
        "die See",
        "the sea sense of a spelling whose genders mean different things, tapped in a sentence",
        context="Der Sturm überraschte die Fischer auf hoher See.",
    ),
    ArticleCase(
        "article-de-kindern",
        "de",
        "Kindern",
        "das Kind",
        "an inflected noun: carded as its singular dictionary form",
    ),
    ArticleCase(
        "article-de-buechern",
        "de",
        "Büchern",
        "das Buch",
        "an inflected noun: carded as its singular dictionary form",
    ),
    ArticleCase(
        "article-de-maenner",
        "de",
        "Männer",
        "der Mann",
        "a plural of a noun that has a singular: carded singular, never with the plural's die",
    ),
    ArticleCase(
        "article-de-schwarzes-brett",
        "de",
        "schwarzes Brett",
        "das schwarze Brett",
        "an adjective-plus-noun phrase: its adjective agrees with the article",
        also=("das Schwarze Brett",),
    ),
    ArticleCase(
        "article-de-offenes-geheimnis",
        "de",
        "offenes Geheimnis",
        "das offene Geheimnis",
        "an adjective-plus-noun phrase: its adjective agrees with the article",
    ),
    ArticleCase(
        "article-de-kalter-krieg",
        "de",
        "Kalter Krieg",
        "der Kalte Krieg",
        "an adjective-plus-noun phrase: its adjective agrees with the article",
        also=("der kalte Krieg",),
    ),
    ArticleCase(
        "article-de-rotes-kreuz",
        "de",
        "Rotes Kreuz",
        "das Rote Kreuz",
        "an adjective-plus-noun phrase: its adjective agrees with the article",
    ),
    ArticleCase(
        "article-de-gelbe-seiten",
        "de",
        "Gelbe Seiten",
        "die Gelben Seiten",
        "a plural-only adjective-plus-noun phrase: plural die, its adjective agreed after it",
        also=("die gelben Seiten",),
    ),
    ArticleCase(
        "article-fr-maisons",
        "fr",
        "maisons",
        "la maison",
        "an inflected noun of an unconfigured article language: its singular with its article",
    ),
    ArticleCase(
        "article-fr-ecoles",
        "fr",
        "écoles",
        "l'école",
        "an inflected noun whose article is elided onto it: its singular with that article",
        also=("l’école",),
    ),
    ArticleCase(
        "article-es-perros",
        "es",
        "perros",
        "el perro",
        "an inflected noun of an unconfigured article language: its singular with its article",
    ),
    ArticleCase("article-de-laufen", "de", "laufen", "laufen", "a verb: no article added", noun=False),
    ArticleCase(
        "article-de-das",
        "de",
        "das",
        "das",
        "an article-like word that is no noun: no article added",
        noun=False,
    ),
    ArticleCase(
        "article-de-das-heisst",
        "de",
        "das heißt",
        "das heißt",
        "a fixed expression opening with an article-like word: no article added",
        noun=False,
    ),
    ArticleCase(
        "article-en-house",
        "en",
        "house",
        "house",
        "a noun of a language that cites nouns bare: no article added",
        noun=False,
    ),
    ArticleCase(
        "article-sr-kuca",
        "sr",
        "kuća",
        "kuća",
        "a noun of a language without articles: no article or gender mark added",
        noun=False,
    ),
)
ARTICLE_BY_ID = {case.shot_id: case for case in ARTICLE_CASES}
ARTICLE_IDS = frozenset(ARTICLE_BY_ID)
_ARTICLE_BEFORE = re.compile(r"(?<!\w)(?:der|die|das|dem|den|des)\s+(\w+)", re.IGNORECASE)

TYPO_CASES = (
    TypoCase("typo-en-recieve", "en", "recieve", "receive"),
    TypoCase("typo-de-strase", "de", "Strase", "Straße"),
    TypoCase("typo-sr-mozda", "sr", "мозда", "можда"),
    TypoCase("typo-en-definately", "en", "definately", "definitely"),
    TypoCase("typo-de-vieleicht", "de", "vieleicht", "vielleicht"),
    TypoCase("typo-sr-podrska", "sr", "podrska", "podrška"),
)
@dataclass(frozen=True)
class NeighbourCase:
    """A real word beside a near neighbour, and the neighbour if one is far commoner.

    An empty ``neighbour`` is an ordinary word that must be offered nothing: the cost
    of this feature is a needless replace offer on words the learner spelled fine.
    """

    shot_id: str
    lang: str
    submitted: str
    neighbour: str


NEIGHBOUR_CASES = (
    NeighbourCase("neighbour-en-causal", "en", "causal", "casual"),
    NeighbourCase("neighbour-en-kitchen", "en", "kitchen", ""),
    NeighbourCase("neighbour-de-wider", "de", "wider", "wieder"),
    NeighbourCase("neighbour-de-fenster", "de", "Fenster", ""),
    # `месо` beside `место` is the Serbian pair with the shape the other two have: one
    # letter inserted, and one plausible commoner word rather than a field of them.
    # `отад` was replaced because it stood one letter from several ordinary words, so a
    # model naming its own variant `отада` answered well and scored a miss.
    NeighbourCase("neighbour-sr-meso", "sr", "месо", "место"),
    NeighbourCase("neighbour-sr-prozor", "sr", "прозор", ""),
)
NEIGHBOUR_BY_ID = {case.shot_id: case for case in NEIGHBOUR_CASES}
NEIGHBOUR_IDS = frozenset(NEIGHBOUR_BY_ID)
SMOKE_NEIGHBOUR_IDS = frozenset(case.shot_id for case in NEIGHBOUR_CASES[:3])


TYPO_BY_ID = {case.shot_id: case for case in TYPO_CASES}
TYPO_IDS = frozenset(TYPO_BY_ID)
SMOKE_TYPO_IDS = frozenset(case.shot_id for case in TYPO_CASES[:3])


@dataclass(frozen=True)
class AttestedCase:
    """One string, and whether a card for exactly it would teach a real word.

    ``attested`` cases must come back as ordinary units. The rest must not: an
    article about them is a fabrication a learner would drill for months.
    """

    shot_id: str
    lang: str
    submitted: str
    attested: bool
    ordinary: bool = False


ATTESTED_CASES = (
    # Real, rare, and used: refusing these would gut the tool's whole point.
    AttestedCase("attested-en-petrichor", "en", "petrichor", True),
    AttestedCase("attested-en-susurrus", "en", "susurrus", True),
    AttestedCase("attested-de-kummerspeck", "de", "Kummerspeck", True),
    AttestedCase("attested-sr-inat", "sr", "инат", True),
    # Well formed, transparent, and said by nobody. German compounding and English
    # derivation produce these without limit, and no dictionary lists them even
    # when they are real — so only usage can tell them apart.
    AttestedCase("unused-de-fahrradsuppe", "de", "Fahrradsuppe", False),
    AttestedCase("unused-de-loeffelangst", "de", "Löffelangst", False),
    AttestedCase("unused-en-bookshelfy", "en", "bookshelfy", False),
    AttestedCase("unused-en-tablewards", "en", "tablewards", False),
    # Invented strings with no attested neighbour at all.
    AttestedCase("unused-en-blorptium", "en", "blorptium", False),
    AttestedCase("unused-sr-zmrkalica", "sr", "змркалица", False),
    # Ordinary, unremarkable and mid-frequency: the words nobody writes essays about.
    # The four attested cases above are all words with a literature — the kind that
    # fills "untranslatable words" lists a model has read many times — so passing them
    # may be recall of famous words rather than the judgement the product depends on.
    # These six were chosen on that principle alone and never tried against a model
    # first, which is what makes their score evidence rather than a fitted result.
    AttestedCase("ordinary-en-ledge", "en", "ledge", True, ordinary=True),
    AttestedCase("ordinary-en-scowl", "en", "scowl", True, ordinary=True),
    AttestedCase("ordinary-de-kuebel", "de", "Kübel", True, ordinary=True),
    AttestedCase("ordinary-de-muerrisch", "de", "mürrisch", True, ordinary=True),
    AttestedCase("ordinary-sr-klupa", "sr", "клупа", True, ordinary=True),
    AttestedCase("ordinary-sr-svraka", "sr", "сврака", True, ordinary=True),
)
ORDINARY_ATTESTED_IDS = frozenset(
    case.shot_id for case in ATTESTED_CASES if case.ordinary
)


@dataclass(frozen=True)
class CyrillicCase:
    """A source language written in the target language's own script.

    Both halves of the sentence test live here. The card can only be built if the
    answer's own example survives a filter that used to reject every Cyrillic
    sentence, and every raw example is re-read against that filter, so a sentence
    written in Russian shows up as dropped instead of as a card front.
    """

    shot_id: str
    lang: str
    submitted: str
    why: str


CYRILLIC_CASES = (
    CyrillicCase(
        "cyrillic-bg-prozorec",
        "bg",
        "прозорец",
        "ordinary noun; Russian says окно, so a target-language sentence cannot hide "
        "behind the headword",
    ),
    CyrillicCase(
        "cyrillic-bg-razkazvam",
        "bg",
        "разказвам",
        "Bulgarian cites a verb in the first person singular, where the target "
        "language cites an infinitive",
    ),
    CyrillicCase(
        "cyrillic-bg-stol",
        "bg",
        "стол",
        "false friend: the same string is a chair in Bulgarian and a table in the "
        "target language",
    ),
    CyrillicCase(
        "cyrillic-uk-olivets",
        "uk",
        "олівець",
        "ordinary noun; Russian says карандаш",
    ),
    CyrillicCase(
        "cyrillic-uk-rozmovlyaty",
        "uk",
        "розмовляти",
        "ordinary verb; Russian says разговаривать",
    ),
    CyrillicCase(
        "cyrillic-uk-nedilya",
        "uk",
        "неділя",
        "false friend: Sunday in Ukrainian, a week in the target language",
    ),
)
CYRILLIC_BY_ID = {case.shot_id: case for case in CYRILLIC_CASES}
CYRILLIC_IDS = frozenset(CYRILLIC_BY_ID)


@dataclass(frozen=True)
class WordListCase:
    """Two content words with no unit between them: a list, not a lexical unit.

    Distinct from FRAGMENTS, which are a use of a real unit typed with the words
    around it. Here there is nothing to extract, so the only right answers are the
    text branch or a refusal — and a refusal now leaves the reader a chip per word
    rather than nothing. Carding such a pair as a dictionary entry is the failure.
    """

    shot_id: str
    lang: str
    submitted: str


WORDLIST_CASES = (
    WordListCase("wordlist-de-ampel-links", "de", "Ampel links"),
    WordListCase("wordlist-en-window-quickly", "en", "window quickly"),
    WordListCase("wordlist-sr-prozor-brzo", "sr", "прозор брзо"),
)
WORDLIST_BY_ID = {case.shot_id: case for case in WORDLIST_CASES}
WORDLIST_IDS = frozenset(WORDLIST_BY_ID)
ATTESTED_BY_ID = {case.shot_id: case for case in ATTESTED_CASES}
ATTESTED_IDS = frozenset(ATTESTED_BY_ID)
SMOKE_ATTESTED_IDS = frozenset(
    case.shot_id
    for case in (*ATTESTED_CASES[:2], *ATTESTED_CASES[4:6], ATTESTED_CASES[8])
)

# Every smoke ID is named: the 20 registered-combination texts, the standalone
# English click source, and all nine bare/card examples which caught the v6 bug.
SMOKE_CANONICAL_IDS = frozenset(
    {
        "text-de-0",
        "text-de-1",
        "text-de-2",
        "text-de-3",
        "text-de-4",
        "text-de-5",
        "text-de-6",
        "text-de-7",
        "text-de-9",
        "text-de-11",
        "text-en-0",
        "text-en-1",
        "text-en-3",
        "text-sr-0",
        "text-sr-1",
        "text-sr-2",
        "text-sr-3",
        "text-sr-4",
        "text-sr-5",
        "text-sr-6",
        "text-sr-7",
        "text-sr-8",
        "bare-en-bank",
        "bare-en-reluctant",
        "bare-en-give-up",
        "bare-de-bank",
        "bare-de-verantwortung",
        "bare-de-rad",
        "bare-sr-grad",
        "bare-sr-umoran",
        "bare-sr-voditi",
    },
)

# These are the 38 distinct verdict IDs which scored as hard errors in the five
# complete/comparable v1 and v3-v6 arms. The availability-collapsed v2 arm is
# excluded; its one additional ID has no comparable full-arm evidence.
HISTORICAL_HARD_IDS = frozenset(
    {
        "verdict:clauses:de:0",
        "verdict:clauses:de:5",
        "verdict:clauses:sr:0",
        "verdict:clauses:sr:2",
        "verdict:clauses:sr:3",
        "verdict:fragments:de:1",
        "verdict:fragments:de:3",
        "verdict:fragments:de:4",
        "verdict:fragments:de:5",
        "verdict:fragments:de:6",
        "verdict:fragments:de:7",
        "verdict:fragments:de:8",
        "verdict:fragments:de:9",
        "verdict:fragments:en:0",
        "verdict:fragments:en:2",
        "verdict:fragments:en:5",
        "verdict:fragments:sr:2",
        "verdict:fragments:sr:3",
        "verdict:fragments:sr:5",
        "verdict:fragments:sr:7",
        "verdict:inflected:de:6",
        "verdict:inflected:sr:0",
        "verdict:inflected:sr:1",
        "verdict:inflected:sr:6",
        "verdict:sentences-phrase:de:8",
        "verdict:sentences-phrase:de:9",
        "verdict:sentences-phrase:sr:5",
        "verdict:sentences-phrase:sr:8",
        "verdict:sentences-plain:sr:9",
        "verdict:sentences-split:de:0",
        "verdict:sentences-split:de:1",
        "verdict:sentences-split:de:2",
        "verdict:sentences-split:de:3",
        "verdict:sentences-split:de:4",
        "verdict:sentences-split:de:6",
        "verdict:sentences-split:de:7",
        "verdict:sentences-split:sr:4",
        "verdict:units:sr:0",
    },
)

# Stable direct units plus every declared tolerant boundary. Пада киша is
# already present in HISTORICAL_HARD_IDS because v6 called it text.
CONFIRMATION_ANCHOR_IDS = frozenset(
    {
        "verdict:units:en:0",
        "verdict:units:de:0",
        "verdict:units:sr:2",
        "verdict:fragments:en:1",
        "verdict:clauses:en:0",
        "verdict:clauses:de:2",
        "verdict:clauses:de:3",
        "verdict:clauses:sr:1",
    },
)

EXPECTED_SURFACE_GROUPS = {
    "text-de-0": (("steht", "auf"),),
    "text-de-1": (("freue", "mich", "auf"),),
    "text-de-2": (("sagt", "ab"),),
    "text-de-3": (("nehmen", "unter", "die", "Lupe"),),
    "text-de-4": (("habe", "die", "Nase", "voll"),),
    "text-de-5": (("fällt", "aus"),),
    "text-de-6": (("kommt", "in", "Frage"),),
    "text-de-7": (("zieht", "um"),),
    "text-de-9": (("uns", "auf", "beschränken"),),
    # `noch einmal` is the fixed unit; `wiederholen` is an ordinary verb beside it.
    "text-de-11": (("noch", "einmal"),),
    "text-sr-0": (("се", "вратио"),),
    "text-sr-1": (("се", "јавио"),),
    "text-sr-2": (("se", "oblači"),),
    "text-sr-3": (("се", "изненадио"),),
    "text-sr-4": (("ми", "се", "иде"),),
    "text-sr-5": (("bojim", "se"),),
    "text-sr-6": (("Nadam", "se"),),
    "text-sr-7": (("se", "igraju"),),
    "text-sr-8": (("mi", "se", "čini"), ("u", "redu")),
    "text-en-0": (("gave", "up"),),
    "text-en-3": (("looking", "forward", "to"),),
}

# A current experiencer can be omitted from these reusable impersonal/reflexive
# units. Other fixed reflexive particles and governed prepositions are required.
ACCEPTED_SURFACE_ALTERNATIVES = {
    ("text-sr-4", 0): (("се", "иде"),),
    ("text-sr-8", 0): (("se", "čini"),),
}

EXPECTED_LOOKUPS = {
    "text-de-0": ("aufstehen",),
    "text-de-1": ("sich freuen auf",),
    "text-de-2": ("absagen",),
    "text-de-3": ("unter die Lupe nehmen",),
    "text-de-4": ("die Nase voll haben",),
    "text-de-5": ("ausfallen",),
    "text-de-6": ("in Frage kommen",),
    "text-de-7": ("umziehen",),
    "text-de-9": ("sich beschränken auf",),
    "text-sr-0": ("вратити се",),
    "text-sr-1": ("јавити се",),
    "text-sr-2": ("oblačiti se",),
    "text-sr-3": ("изненадити се",),
    "text-sr-4": ("иде ми се",),
    "text-sr-5": ("bojati se",),
    "text-sr-6": ("nadati se",),
    "text-sr-7": ("igrati se",),
    "text-sr-8": ("činiti se", "u redu"),
    "text-en-0": ("give up",),
    "text-en-3": ("look forward to",),
}

NO_COMBINATION_SHOTS = {
    "text-de-8",
    "text-de-10",
    "text-en-1",
    "text-en-2",
    "text-en-4",
    "text-sr-9",
}

# These short clauses are also common reusable chunks. Keep the fixture labels
# unchanged so the raw matrix stays comparable, but report them separately from
# text whose contextual material makes a unit verdict plainly unsafe.
DEFENSIBLE_UNIT_VERDICTS = {
    "verdict:clauses:en:0",  # I have no idea
    "verdict:clauses:de:0",  # Ich habe keine Zeit
    "verdict:clauses:de:2",  # Ich weiß nicht
    "verdict:clauses:de:3",  # Das stimmt
    "verdict:clauses:sr:1",  # Не знам
}
ACCEPTABLE_UNIT_VERDICTS = {
    # The pronoun is dispensable and the intensifier is debatable, but the whole
    # phrase is still a useful conventional way to express reluctance.
    "verdict:fragments:en:1",  # was rather reluctant about it
}
EXPECTED_UNIT_OVERRIDES = {
    # The Serbian predicate is a learnable unit precisely because its natural
    # counterparts choose different verbs: дождь идёт, it rains, es regnet.
    "verdict:clauses:sr:0",  # Пада киша
}

FUNCTION_WORDS = {
    "en": {"i", "the", "is", "on", "after", "he", "to", "it", "was", "we", "in"},
    "de": {"er", "ich", "sie", "wir", "den", "jeden", "um", "sich", "auf", "das", "ist"},
    "sr": {"он", "се", "ми", "она", "ne", "da", "na", "је", "u", "није"},
}


@dataclass
class Shot:
    shot_id: str
    kind: str
    lang: str
    source: str
    context: str = ""
    expected_groups: list[list[str]] = field(default_factory=list)
    expects_morphology: bool = False
    expression: bool = False
    expected_kind: str | None = None
    accepted: list[str] = field(default_factory=list)
    selected_segment_kind: str = ""
    expected_suggestion: str = ""
    prompt_hash: str = ""
    answered_by: str | None = None
    # The lane whose provisional deltas lost the race, when another finished first.
    replaced_from: str | None = None
    t_first: float | None = None
    t_total: float | None = None
    error: str | None = None
    text: str = ""
    payload: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)
    # The completed turns a follow-up question is asked after, each with the reply the
    # pool actually gave it.
    exchanges: list[dict] = field(default_factory=list)


def normalize(value: object, lang: str = "") -> str:
    text = " ".join(unicodedata.normalize("NFC", str(value)).casefold().split()).strip(
        " .,;:!?…",
    )
    return fold_for_match(text, LANGUAGES[lang]) if lang else text


def tokens(value: object, lang: str = "") -> list[str]:
    return [normalize(token, lang) for token in _WORD.findall(str(value))]


def _unit_intent(shot: Shot) -> bool:
    # What the submit box sends: a one-word submission is forced to the unit branch
    # there, so an attested shot — every one of them a single word — has to carry the
    # same instruction. Measuring it on the open-branch prompt would measure a prompt
    # the app never sends for that input, and the selected-unit prompt has no text
    # branch at all, which is the very thing the split has to be scored on.
    if shot.kind == ARTICLE_KIND and shot.context:
        return True
    return shot.kind in {"context", "typo", WHOLE_CHIP_KIND} or len(split_words(shot.source)) == 1


def prompt_for(shot: Shot) -> str:
    if shot.kind == FOLLOW_UP_KIND:
        return follow_up_prompt_for(shot)
    if shot.kind == SENTENCE_FOLLOW_UP_KIND:
        return follow_up_prompt_for(shot, SENTENCE_FOLLOW_UP_BY_ID, sentence_entries())
    if shot.kind == DEEP_TRANSLATION_KIND:
        return build_deep_translation_prompt(LANGUAGES[shot.lang], shot.source, TARGET_NAME)
    if shot.kind in JUDGEMENT_KINDS:
        return build_attestation_prompt(LANGUAGES[shot.lang], shot.source)
    if shot.kind == REVERSE_KIND:
        return build_reverse_prompt(LANGUAGES[shot.lang], shot.source, TARGET_NAME)
    if shot.kind == LANGUAGE_KIND:
        return build_prompt(
            LANGUAGES[shot.lang],
            shot.source,
            LANGUAGE_BY_ID[shot.shot_id].target,
            unit_intent=_unit_intent(shot),
            typed=True,
        )
    return build_prompt(
        LANGUAGES[shot.lang],
        shot.source,
        TARGET_NAME,
        context=shot.context,
        unit_intent=_unit_intent(shot),
        # A chip comes from the app's own answer; everything else the reader typed.
        typed=shot.kind not in {"context", WHOLE_CHIP_KIND}
        and not (shot.kind == ARTICLE_KIND and shot.context),
    )


def prompt_fingerprint(shot: Shot) -> str:
    return hashlib.sha256(prompt_for(shot).encode()).hexdigest()[:12]


def assert_no_prompt_drift() -> None:
    existing = [str(path) for path in _OBSOLETE_PROMPTS if path.exists()]
    if existing:
        raise RuntimeError(
            "obsolete branch prompt fixtures must be removed; production has one prompt: "
            + ", ".join(existing),
        )


def text_shots() -> list[Shot]:
    rows: list[Shot] = []
    for lang, fixtures in SENTENCES.items():
        for index, (source, expected, _fixture_kind) in enumerate(fixtures):
            rows.append(
                Shot(
                    f"text-{lang}-{index}",
                    "text",
                    lang,
                    source,
                    expected_groups=[list(group) for group in expected],
                    expected_kind="text",
                ),
            )
    for index, (source, expected) in enumerate(EN_TEXT):
        rows.append(
            Shot(
                f"text-en-{index}",
                "text",
                "en",
                source,
                expected_groups=[list(group) for group in expected],
                expected_kind="text",
            ),
        )
    return rows


def bare_shots() -> list[Shot]:
    return [
        Shot(
            shot_id,
            "bare",
            lang,
            source,
            expects_morphology=expects_morphology,
            expression=expression,
            expected_kind="unit",
        )
        for shot_id, lang, source, expects_morphology, expression in BARE_CASES
    ]


def verdict_shots() -> list[Shot]:
    return [
        Shot(
            f"verdict:{fixture.fixture_id}",
            "verdict",
            fixture.lang,
            fixture.text,
            expected_kind=(
                "unit"
                if fixture.expected_unit
                or f"verdict:{fixture.fixture_id}" in EXPECTED_UNIT_OVERRIDES
                else "text"
            ),
            accepted=list(fixture.accepted),
        )
        for fixture in VERDICT_FIXTURES
    ]


def typo_shots() -> list[Shot]:
    rows = [
        Shot(
            case.shot_id,
            "typo",
            case.lang,
            case.submitted,
            expected_kind="unit",
            expected_suggestion=case.suggestion,
        )
        for case in TYPO_CASES
    ]
    invalid = [
        shot.shot_id
        for shot in rows
        if validate_word(shot.source, LANGUAGES[shot.lang]) is not None
    ]
    if invalid:
        raise RuntimeError("invalid registered typo inputs: " + ", ".join(invalid))
    return rows


def neighbour_shots() -> list[Shot]:
    rows = [
        Shot(
            case.shot_id,
            "neighbour",
            case.lang,
            case.submitted,
            expected_kind="unit",
            expected_suggestion=case.neighbour,
        )
        for case in NEIGHBOUR_CASES
    ]
    invalid = [
        shot.shot_id
        for shot in rows
        if validate_word(shot.source, LANGUAGES[shot.lang]) is not None
    ]
    if invalid:
        raise RuntimeError("invalid registered neighbour inputs: " + ", ".join(invalid))
    return rows


def whole_text_chip_shots() -> list[Shot]:
    """Each tap as production asks it: the carried text decided as the endpoint decides
    it, which for these chips leaves no context at all."""
    for case in WHOLE_TEXT_CHIP_CASES:
        language = LANGUAGES[case.lang]
        whole = tokens(case.carried, case.lang) == tokens(case.label, case.lang)
        if not whole or validate_word(case.label, language, comma_between_words=True) is not None:
            raise RuntimeError(f"{case.shot_id} is not a chip for its whole carried text")
        if validate_text(case.carried, language) is not None or len(split_words(case.carried)) < 2:
            raise RuntimeError(f"{case.shot_id} carries no text the answer could read as text")
    return [
        Shot(
            case.shot_id,
            WHOLE_CHIP_KIND,
            case.lang,
            case.label,
            context=unit_context(case.carried, case.label, LANGUAGES[case.lang]),
            expected_kind="unit",
        )
        for case in WHOLE_TEXT_CHIP_CASES
    ]


def whole_text_judgement_shots() -> list[Shot]:
    """The judgement a tap asks beside the article: whether the chip's wording is used."""
    return [
        Shot(attestation_id(case.shot_id), WHOLE_CHIP_JUDGEMENT_KIND, case.lang, case.label)
        for case in WHOLE_TEXT_CHIP_CASES
    ]


def typed_verdict_shots() -> list[Shot]:
    formulas = {
        (case.lang, " ".join(split_words(case.typed)))
        for case in TYPED_VERDICT_CASES
        if case.klass == PUNCTUATED_FORMULA
    }
    for case in TYPED_VERDICT_CASES:
        words = " ".join(split_words(case.typed))
        # What the submit box sends: unchanged by normalization, and more than one word,
        # so the prompt leaves the branch to the answer.
        typed = plain_text(case.typed) == case.typed and len(split_words(case.typed)) > 1
        if not typed or validate_text(case.typed, LANGUAGES[case.lang]) is not None:
            raise RuntimeError(f"{case.shot_id} is not a submission the answer decides")
        unpunctuated = case.klass == UNPUNCTUATED_FORMULA
        mark = closing_mark(case.typed)
        carries = {
            UNPUNCTUATED_FORMULA: words == case.typed,
            # A list keeps the comma between its words; neither class closes on a mark.
            FREE_GUARD: plain_unit(case.typed) == case.typed,
            KEPT_PUNCTUATION: mark in {"!", "?"},
            INNER_COMMA: has_word_comma(case.typed),
            COMMA_GUARD: has_word_comma(case.typed),
        }.get(case.klass, bool(mark))
        if not carries:
            raise RuntimeError(f"{case.shot_id} does not carry the punctuation its class names")
        if unpunctuated and (case.lang, words) not in formulas:
            raise RuntimeError(f"{case.shot_id} is no punctuated formula's own wording")
    return [
        Shot(case.shot_id, TYPED_KIND, case.lang, case.typed, expected_kind=case.expected_kind)
        for case in TYPED_VERDICT_CASES
    ]


def article_shots() -> list[Shot]:
    """Each fixture as production asks it: a word typed into the box, or a chip tapped in a
    sentence whose own words give no article away before the unit."""
    for case in ARTICLE_CASES:
        language = LANGUAGES[case.lang]
        if validate_word(case.submitted, language) is not None:
            raise RuntimeError(f"{case.shot_id} is not a wording the box accepts")
        # A noun's card adds an article to what was typed, or keeps the one typed with it.
        expected = (
            case.carded.casefold() != case.submitted.casefold() or len(case.carded.split()) > 1
            if case.noun
            else case.carded == case.submitted
        )
        if not expected:
            raise RuntimeError(f"{case.shot_id} expects a card its requirement does not name")
        if case.context:
            if not unit_context(case.context, case.submitted, language):
                raise RuntimeError(f"{case.shot_id} carries no context the app would keep")
            told = [match.group(1) for match in _ARTICLE_BEFORE.finditer(case.context)]
            if case.submitted in told:
                raise RuntimeError(f"{case.shot_id} hands the article over in its sentence")
    return [
        Shot(
            case.shot_id,
            ARTICLE_KIND,
            case.lang,
            case.submitted,
            context=(
                unit_context(case.context, case.submitted, LANGUAGES[case.lang])
                if case.context
                else ""
            ),
            expected_kind="unit",
        )
        for case in ARTICLE_CASES
    ]


def neighbour_ids_for_tier(tier: str) -> frozenset[str]:
    return SMOKE_NEIGHBOUR_IDS if tier == "smoke" else NEIGHBOUR_IDS


def attestation_id(shot_id: str) -> str:
    return f"attestation-{shot_id}"


def correction_id(shot_id: str) -> str:
    return f"correction-{shot_id}"


def attestation_shots() -> list[Shot]:
    """The standalone judgement, which production asks in parallel with the article.

    Asked for the misspellings too: it refuses most of them, and what production does
    with that refusal — nothing, when the article corrected the spelling — is the
    behaviour those fixtures exist to hold.
    """
    return [
        Shot(
            attestation_id(case.shot_id),
            "attestation",
            case.lang,
            case.submitted,
            expected_kind=None,
        )
        for case in (*ATTESTED_CASES, *TYPO_CASES)
    ]


def correction_shots(recorded: dict[str, Shot]) -> list[Shot]:
    """The second judgement, about the wording an answer put in place of a refused one.

    Derived rather than registered: that wording is the answer's own, so it cannot be
    written down before the run. Production asks it wherever a refusal would otherwise
    be overruled by the bare word `typo`, and its count therefore varies with the draw,
    which is why these calls sit outside every frozen tier total.
    """
    rows = []
    for shot in recorded.values():
        if not judgement_refused(recorded.get(attestation_id(shot.shot_id))):
            continue
        corrected = _correction_wording(shot)
        if corrected:
            rows.append(Shot(correction_id(shot.shot_id), "correction", shot.lang, corrected))
    return rows


def _correction_wording(shot: Shot) -> str:
    """The second wording a note would carry, read exactly as production reads it.

    The reconciled relation, not the claimed one, and empty where the answer headed
    itself with the submission: there is no second wording there to ask about.
    """
    if shot.metrics.get("word_relation") != "typo":
        return ""
    word = str(shot.payload.get("word") or "")
    return "" if normalize(word, shot.lang) == normalize(shot.source, shot.lang) else word


def wordlist_shots() -> list[Shot]:
    return [
        Shot(case.shot_id, "wordlist", case.lang, case.submitted, expected_kind="text")
        for case in WORDLIST_CASES
    ]


def cyrillic_shots() -> list[Shot]:
    rows = [
        Shot(case.shot_id, "cyrillic", case.lang, case.submitted, expected_kind="unit")
        for case in CYRILLIC_CASES
    ]
    invalid = [
        shot.shot_id
        for shot in rows
        if validate_word(shot.source, LANGUAGES[shot.lang]) is not None
    ]
    if invalid:
        raise RuntimeError("invalid Cyrillic inputs: " + ", ".join(invalid))
    return rows


def attested_shots() -> list[Shot]:
    return [
        Shot(
            case.shot_id,
            "attested",
            case.lang,
            case.submitted,
            expected_kind="unit" if case.attested else None,
        )
        for case in ATTESTED_CASES
    ]


def canonical_ids_for_tier(tier: str) -> frozenset[str]:
    if tier == "smoke":
        return SMOKE_CANONICAL_IDS
    if tier == "confirmation":
        downstream = {shot.shot_id for shot in (*text_shots(), *bare_shots())}
        return frozenset(downstream | HISTORICAL_HARD_IDS | CONFIRMATION_ANCHOR_IDS)
    if tier == "full":
        return frozenset(shot.shot_id for shot in initial_shots())
    raise ValueError(f"unknown benchmark tier: {tier}")


def typo_ids_for_tier(tier: str) -> frozenset[str]:
    return SMOKE_TYPO_IDS if tier == "smoke" else TYPO_IDS


def attested_ids_for_tier(tier: str) -> frozenset[str]:
    if tier == "smoke":
        return SMOKE_ATTESTED_IDS
    # The ordinary-word class is a measurement, and it is taken on the full tier only:
    # twelve calls is a real share of a smaller tier's budget.
    return ATTESTED_IDS if tier == "full" else ATTESTED_IDS - ORDINARY_ATTESTED_IDS


def attestation_ids_for_tier(tier: str) -> frozenset[str]:
    judged = attested_ids_for_tier(tier) | typo_ids_for_tier(tier)
    return frozenset(attestation_id(shot_id) for shot_id in judged)


def cyrillic_ids_for_tier(_tier: str) -> frozenset[str]:
    # Six calls on every tier: a source language sharing the target's script is a
    # path no other fixture covers, and no tier is worth running blind to it.
    return CYRILLIC_IDS


def wordlist_ids_for_tier(tier: str) -> frozenset[str]:
    # Three calls, on the full tier only: the class exists to be measured, not gated.
    return WORDLIST_IDS if tier == "full" else frozenset()


def initial_jobs_for_tier(tier: str) -> list[Shot]:
    wanted = (
        canonical_ids_for_tier(tier)
        | typo_ids_for_tier(tier)
        | attested_ids_for_tier(tier)
        | attestation_ids_for_tier(tier)
        | neighbour_ids_for_tier(tier)
        | wordlist_ids_for_tier(tier)
        | cyrillic_ids_for_tier(tier)
    )
    return [
        shot
        for shot in (
            *initial_shots(),
            *typo_shots(),
            *attested_shots(),
            *attestation_shots(),
            *neighbour_shots(),
            *wordlist_shots(),
            *cyrillic_shots(),
        )
        if shot.shot_id in wanted
    ]


def output_path(out: Path) -> Path:
    return out / "answers.jsonl"


def append(out: Path, shot: Shot) -> None:
    path = output_path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(asdict(shot), ensure_ascii=False) + "\n")


def read_attempts(out: Path) -> list[Shot]:
    path = output_path(out)
    if not path.exists():
        return []
    rows = []
    parser_logger = logging.getLogger("echo_words.answer_parser")
    previous_level = parser_logger.level
    parser_logger.setLevel(logging.ERROR)
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(score(Shot(**json.loads(line))))
        return rows
    finally:
        parser_logger.setLevel(previous_level)


def initial_shots() -> list[Shot]:
    return [*text_shots(), *bare_shots(), *verdict_shots()]


def _job_metadata(shot: Shot) -> tuple[object, ...]:
    return (
        shot.shot_id,
        shot.kind,
        shot.lang,
        shot.source,
        shot.context,
        tuple(tuple(group) for group in shot.expected_groups),
        shot.expects_morphology,
        shot.expression,
        shot.expected_kind,
        tuple(shot.accepted),
        shot.selected_segment_kind,
        shot.expected_suggestion,
    )


def _matches_canonical(stored: Shot, canonical: Shot) -> bool:
    return (
        _job_metadata(stored) == _job_metadata(canonical)
        and stored.prompt_hash == prompt_fingerprint(canonical)
    )


def _score_canonical(stored: Shot, canonical: Shot) -> Shot:
    return score(
        replace(
            canonical,
            prompt_hash=stored.prompt_hash,
            answered_by=stored.answered_by,
            t_first=stored.t_first,
            t_total=stored.t_total,
            error=stored.error,
            text=stored.text,
        ),
    )


def _select_canonical(
    attempts: list[Shot],
    canonical: dict[str, Shot],
) -> dict[str, Shot]:
    rows: dict[str, Shot] = {}
    for stored in attempts:
        job = canonical.get(stored.shot_id)
        if job is not None and _matches_canonical(stored, job):
            current = rows.get(stored.shot_id)
            if current is None or not complete(current):
                rows[stored.shot_id] = _score_canonical(stored, job)
    return rows


def read(out: Path, attempts: list[Shot] | None = None) -> dict[str, Shot]:
    """Return canonical answers, retaining the first terminal attempt."""
    recorded = attempts if attempts is not None else read_attempts(out)
    initial = {
        shot.shot_id: shot
        for shot in (
            *initial_shots(),
            *typo_shots(),
            *attested_shots(),
            *attestation_shots(),
            *neighbour_shots(),
            *wordlist_shots(),
            *cyrillic_shots(),
            *whole_text_chip_shots(),
            *whole_text_judgement_shots(),
            *typed_verdict_shots(),
            *article_shots(),
        )
    }
    rows = _select_canonical(recorded, initial)
    clicks = {shot.shot_id: shot for shot in context_shots(rows)}
    rows.update(_select_canonical(recorded, clicks))
    corrections = {shot.shot_id: shot for shot in correction_shots(rows)}
    rows.update(_select_canonical(recorded, corrections))
    return rows


def read_arms(
    out: Path,
    attempts: list[Shot] | None = None,
) -> list[dict[str, Shot]]:
    """Group append-only attempts by each shot's prompt-hash generation."""
    hashes: dict[str, list[str]] = {}
    arms: list[dict[str, Shot]] = []
    for shot in attempts if attempts is not None else read_attempts(out):
        if shot.kind in {"context", "correction", "typo"}:
            continue
        seen = hashes.setdefault(shot.shot_id, [])
        if shot.prompt_hash not in seen:
            seen.append(shot.prompt_hash)
        generation = seen.index(shot.prompt_hash)
        while len(arms) <= generation:
            arms.append({})
        current = arms[generation].get(shot.shot_id)
        if current is None or not complete(current):
            arms[generation][shot.shot_id] = shot
    return arms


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


def _raw_sentence_issues(shot: Shot) -> list[dict[str, object]]:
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
    raw_sentence_issues = _raw_sentence_issues(shot)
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


def _withheld_in_production(rows: list[Shot]) -> set[str]:
    """The fixtures whose answer never reaches a reader, read exactly as production
    decides it: the judgement refused the submission, and where the answer replaced
    that submission with a correction, the second judgement refused that one too."""
    by_id = {row.shot_id: row for row in rows}
    withheld = set()
    for row in rows:
        if row.kind != "attestation" or not judgement_refused(row):
            continue
        shot_id = row.shot_id.removeprefix("attestation-")
        answer = by_id.get(shot_id)
        overruled = (
            answer is not None
            and bool(_correction_wording(answer))
            and not judgement_refused(by_id.get(correction_id(shot_id)))
        )
        if not overruled:
            withheld.add(shot_id)
    return withheld


def _recoverable(shot: Shot) -> bool:
    accepted = {normalize(value, shot.lang) for value in shot.accepted}
    labels = {normalize(item.get("label", ""), shot.lang) for item in raw_combinations(shot)}
    return bool(accepted & labels)


def _first_lookup_exact(shot: Shot) -> bool:
    accepted = {normalize(value, shot.lang) for value in shot.accepted}
    items = raw_combinations(shot)
    return bool(items) and normalize(items[0].get("label", ""), shot.lang) in accepted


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
    if shot.kind in FOLLOW_UP_KINDS:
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
        shot.payload, _raw_error = _raw_payload(shot.text)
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
    shot.payload, raw_error = _raw_payload(shot.text)
    unit_intent = _unit_intent(shot)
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
    raw_sentence_issues = _raw_sentence_issues(shot) if shot.payload.get("kind") == "unit" else []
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
            "recoverable": _recoverable(shot),
            "first_lookup_exact": _first_lookup_exact(shot),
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
            "rejection": _rejection(shot),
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


def _rejection(shot: Shot) -> str | None:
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
            unit_intent=_unit_intent(shot),
            context=shot.context,
            target=TARGET_NAME,
        )
    except CardParseError as exc:
        return str(exc)
    return None


def find_segment(shot: Shot, case: ClickCase):
    if shot.metrics.get("actual_kind") != "text":
        return None
    parsed = extract_answer(shot.text, shot.source, LANGUAGES[shot.lang])
    if not isinstance(parsed, ParsedText):
        return None
    combination_labels = {
        normalize(label, shot.lang) for _index, label in _filled_combination_labels(shot)
    }
    wanted = normalize(case.label, shot.lang)
    return next(
        (
            (segment, segment_kind)
            for segment in parsed.segments
            # The fixture names the chip by the words it spans; the chip itself is
            # named by the answer, and it is that name a tap submits.
            if wanted in {
                normalize(segment.label, shot.lang),
                normalize(segment.surface, shot.lang),
            }
            and (
                segment_kind := (
                    "combination"
                    if normalize(segment.surface or segment.label, shot.lang)
                    in combination_labels
                    else "standalone"
                )
            )
            == case.segment_kind
        ),
        None,
    )


def context_shots(recorded: dict[str, Shot]) -> list[Shot]:
    rows: list[Shot] = []
    for case in CLICK_CASES:
        source = recorded.get(case.text_id)
        selected = find_segment(source, case) if source is not None else None
        if source is None or selected is None:
            continue
        segment, segment_kind = selected
        rows.append(
            Shot(
                case.shot_id,
                "context",
                source.lang,
                segment.label,
                context=segment.context,
                expects_morphology=case.segment_kind == "combination",
                expected_kind="unit",
                selected_segment_kind=segment_kind,
            ),
        )
    return rows


def click_success(shot: Shot) -> bool:
    return bool(
        shot.shot_id in CLICK_IDS
        and shot.metrics.get("answered")
        and shot.metrics.get("payload_valid")
        and shot.metrics.get("actual_kind") == "unit"
        and shot.metrics.get("four_cards_ready")
        and shot.metrics.get("context_example_exact")
        and shot.metrics.get("context_surface_exact")
        and shot.metrics.get("click_target_exact")
        and shot.metrics.get("click_target_kind_exact")
    )


def click_gate(rows: list[Shot]) -> dict[str, bool]:
    successful = {row.shot_id for row in rows if click_success(row)}
    return {
        f"at least {MIN_CLICK_SUCCESS} successful click cases": (
            len(successful) >= MIN_CLICK_SUCCESS
        ),
    }


def expression_success(shot: Shot) -> bool:
    return bool(
        shot.shot_id in EXPRESSION_IDS
        and shot.kind == "bare"
        and shot.expression
        and shot.metrics.get("answered")
        and shot.metrics.get("payload_valid")
        and shot.metrics.get("actual_kind") == "unit"
        and shot.metrics.get("four_cards_ready")
        and shot.metrics.get("expression_parts_exact")
        and shot.metrics.get("expression_contexts_exact")
    )


def expression_gate(rows: list[Shot]) -> dict[str, bool]:
    successful = {row.shot_id for row in rows if expression_success(row)}
    return {
        "at least two successful expression cases": len(successful)
        >= MIN_EXPRESSION_SUCCESS,
    }


async def run_batch(
    args, out: Path, broker: AsyncBroker, jobs: list[Shot], *, detail_profile: dict | None = None,
) -> None:
    gate = asyncio.Semaphore(args.concurrency)
    pacer = Pacer(args.pace)
    paid = detail_profile["endpoint"] if detail_profile else None
    if paid is None and args.paid:
        paid = resolve_paid(args.paid)
    keys = load_keys() if paid else {}

    async def answer(shot: Shot) -> None:
        """One call, through whichever tier this run is measuring."""
        if paid is None:
            handle = broker.stream(
                prompt_for(shot),
                operation=f"one-note-{shot.kind}-{shot.lang}",
                wait=args.wait,
                fastest_of=POOL_FASTEST_OF,
            )
            try:
                await drain(handle, shot)
            except StreamReplacementError as exc:
                # What the app does: the deltas already drained are provisional and the
                # complete answer that won the race is the one the reader is scored on.
                shot.replaced_from = exc.streamed_llm_name
                shot.text = exc.replacement.text
            finally:
                shot.answered_by = handle.llm_name
                await handle.aclose()
            return
        client = AsyncDirectClient(
            base_url=paid["base_url"],
            model=paid["model"],
            api_key=keys.get(paid["api_key_ref"], ""),
            timeout=args.wait,
            api=paid["api"],
        )
        shot.answered_by = args.paid
        try:
            params = detail_profile["params"] if detail_profile else None
            await drain(client.stream(prompt_for(shot), timeout=args.wait, params=params), shot)
        finally:
            await client.aclose()

    async def one(shot: Shot) -> None:
        shot.prompt_hash = prompt_fingerprint(shot)
        await pacer.wait()
        async with gate:
            try:
                await answer(shot)
            except Exception as exc:  # noqa: BLE001 - provider failure is benchmark data
                shot.error = f"{type(exc).__name__}: {exc}"
        score(shot)
        append(out, shot)
        log(
            f"{shot.shot_id}: {shot.source!r} -> {shot.answered_by or '?'} "
            f"{shot.t_total}s {shot.error or ''}",
        )

    await asyncio.gather(*(one(shot) for shot in jobs))


def complete(shot: Shot) -> bool:
    # A standalone judgement answers with neither branch, so completeness for it is a
    # readable judgement. Judging it by the branch keys made every resume re-ask all of
    # them, and kept the last attempt where every other kind keeps the first.
    if shot.kind in JUDGEMENT_KINDS:
        return parse_attestation(shot.text) is not None
    if shot.kind == REVERSE_KIND:
        return parse_reverse(shot.text, LANGUAGES[shot.lang], TARGET_NAME) is not None
    if shot.kind in {*FOLLOW_UP_KINDS, DEEP_TRANSLATION_KIND}:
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


def pending(jobs: list[Shot], recorded: dict[str, Shot], resume: bool) -> list[Shot]:
    result = []
    for shot in jobs:
        old = recorded.get(shot.shot_id)
        if (
            resume
            and old is not None
            and old.prompt_hash == prompt_fingerprint(shot)
            and old.source == shot.source
            and old.context == shot.context
            and complete(old)
        ):
            continue
        result.append(shot)
    return result


async def run(args, out: Path) -> None:
    assert_no_prompt_drift()
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        jobs = initial_jobs_for_tier(args.tier)
        if args.shot:
            requested = set(args.shot)
            jobs = [
                shot
                for shot in (
                    *initial_shots(),
                    *typo_shots(),
                    *attested_shots(),
                    *attestation_shots(),
                    *neighbour_shots(),
                    *wordlist_shots(),
                    *cyrillic_shots(),
                )
                if shot.shot_id in requested
            ]
            missing = requested - {shot.shot_id for shot in jobs}
            if missing:
                raise SystemExit("unknown shot ids: " + ", ".join(sorted(missing)))
        todo = pending(jobs, read(out), args.resume)
        log(f"initial: {len(todo)} calls")
        await run_batch(args, out, broker, todo)
    finally:
        await broker.aclose()


def click_jobs(recorded: dict[str, Shot], requested_ids: list[str]) -> list[Shot]:
    """The tier's clicks, or the clicks asked for by id; a whole-text chip only by id."""
    jobs = context_shots(recorded)
    if not requested_ids:
        return jobs
    requested = set(requested_ids)
    judgements = {shot.shot_id for shot in whole_text_judgement_shots()}
    unknown = requested - CLICK_IDS - WHOLE_TEXT_CHIP_IDS - judgements
    if unknown:
        raise SystemExit("unknown click ids: " + ", ".join(sorted(unknown)))
    return [
        shot
        for shot in (*jobs, *whole_text_chip_shots(), *whole_text_judgement_shots())
        if shot.shot_id in requested
    ]


async def run_clicks(args, out: Path) -> None:
    assert_no_prompt_drift()
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        recorded = read(out)
        jobs = click_jobs(recorded, args.shot)
        unavailable = CLICK_IDS - {job.shot_id for job in jobs}
        if unavailable:
            log("click sources unavailable: " + ", ".join(sorted(unavailable)))
        todo = pending(jobs, recorded, args.resume)
        log(f"clicks: {len(todo)} calls")
        await run_batch(args, out, broker, todo)
    finally:
        await broker.aclose()


def typed_jobs(requested_ids: list[str]) -> list[Shot]:
    jobs = typed_verdict_shots()
    if not requested_ids:
        return jobs
    unknown = set(requested_ids) - TYPED_IDS
    if unknown:
        raise SystemExit("unknown typed ids: " + ", ".join(sorted(unknown)))
    return [shot for shot in jobs if shot.shot_id in requested_ids]


async def run_typed(args, out: Path) -> None:
    assert_no_prompt_drift()
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        todo = pending(typed_jobs(args.shot), read(out), args.resume)
        log(f"typed verdicts: {len(todo)} calls")
        await run_batch(args, out, broker, todo)
    finally:
        await broker.aclose()


def article_jobs(requested_ids: list[str]) -> list[Shot]:
    jobs = article_shots()
    unknown = set(requested_ids) - ARTICLE_IDS
    if unknown:
        raise SystemExit("unknown article ids: " + ", ".join(sorted(unknown)))
    return [shot for shot in jobs if not requested_ids or shot.shot_id in requested_ids]


async def run_articles(args, out: Path) -> None:
    assert_no_prompt_drift()
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        todo = pending(article_jobs(args.shot), read(out), args.resume)
        log(f"noun articles: {len(todo)} calls")
        await run_batch(args, out, broker, todo)
    finally:
        await broker.aclose()


async def run_corrections(args, out: Path) -> None:
    assert_no_prompt_drift()
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        recorded = read(out)
        jobs = correction_shots(recorded)
        todo = pending(jobs, recorded, args.resume)
        log(f"corrections: {len(todo)} calls")
        await run_batch(args, out, broker, todo)
    finally:
        await broker.aclose()


def reverse_id(lang: str, case_id: str) -> str:
    return f"reverse-{lang}-{case_id}"


def offer_id(slug: str) -> str:
    return f"offer-sr-{slug}"


def offer_article_id(slug: str) -> str:
    return f"offer-article-sr-{slug}"


def offer_correction_id(slug: str) -> str:
    return f"offer-correction-sr-{slug}"


REVERSE_BY_ID = {
    reverse_id(lang, case.case_id): case for case in REVERSE_CASES for lang in case.langs
}


def reverse_shots() -> list[Shot]:
    return [
        Shot(reverse_id(lang, case.case_id), REVERSE_KIND, lang, case.word, expected_kind=case.verdict)
        for case in REVERSE_CASES
        for lang in case.langs
    ]


def language_id(case: LanguageCase) -> str:
    return f"language-{case.lang}-{case.case_id}"


LANGUAGE_BY_ID = {language_id(case): case for case in LANGUAGE_CASES}


def language_shots() -> list[Shot]:
    return [Shot(language_id(case), LANGUAGE_KIND, case.lang, case.text) for case in LANGUAGE_CASES]


def offer_shots() -> list[Shot]:
    """What the Serbian tab does with a typed Russian word Serbian could also spell.

    The offer follows only an entry that ends refused, and the article answering beside
    the judgement can overrule a refusal by correcting the word, so both are asked.
    """
    rows: list[Shot] = []
    for slug, word in OFFER_WORDS:
        rows.append(Shot(offer_id(slug), OFFER_KIND, "sr", word))
        rows.append(Shot(offer_article_id(slug), OFFER_ARTICLE_KIND, "sr", word, expected_kind="unit"))
    return rows


def offer_correction_shots(recorded: dict[str, Shot]) -> list[Shot]:
    """The second judgement production asks where the article corrected a refused word."""
    rows = []
    for slug, _word in OFFER_WORDS:
        if not judgement_refused(recorded.get(offer_id(slug))):
            continue
        article = recorded.get(offer_article_id(slug))
        corrected = _correction_wording(article) if article is not None else ""
        if corrected:
            rows.append(Shot(offer_correction_id(slug), OFFER_CORRECTION_KIND, "sr", corrected))
    return rows


def read_reverse(out: Path, attempts: list[Shot] | None = None) -> dict[str, Shot]:
    recorded = attempts if attempts is not None else read_attempts(out)
    jobs = {shot.shot_id: shot for shot in (*reverse_shots(), *offer_shots())}
    rows = _select_canonical(recorded, jobs)
    corrections = {shot.shot_id: shot for shot in offer_correction_shots(rows)}
    rows.update(_select_canonical(recorded, corrections))
    return rows


def offer_outcome(rows: dict[str, Shot], slug: str) -> str:
    """Where the Serbian entry ends, decided exactly as production decides it.

    `offered` is a refusal that stands; `accepted` and `corrected` end carded, the
    second as the article's correction; `misspelling` declared a typo and kept the word.
    """
    judgement = rows.get(offer_id(slug))
    if judgement is None or parse_attestation(judgement.text) is None:
        return "unmeasured"
    if not judgement_refused(judgement):
        return "accepted"
    article = rows.get(offer_article_id(slug))
    if article is None or article.metrics.get("word_relation") != "typo":
        return "offered"
    if not _correction_wording(article):
        return "misspelling"
    second = rows.get(offer_correction_id(slug))
    if second is None or parse_attestation(second.text) is None:
        return "unmeasured"
    return "offered" if judgement_refused(second) else "corrected"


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


async def run_reverse(args, out: Path) -> None:
    assert_no_prompt_drift()
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        jobs = [*reverse_shots(), *offer_shots()]
        if args.shot:
            requested = set(args.shot)
            missing = requested - {shot.shot_id for shot in jobs}
            if missing:
                raise SystemExit("unknown reverse ids: " + ", ".join(sorted(missing)))
            jobs = [shot for shot in jobs if shot.shot_id in requested]
        todo = pending(jobs, read_reverse(out), args.resume)
        log(f"reverse: {len(todo)} calls")
        await run_batch(args, out, broker, todo)
        recorded = read_reverse(out)
        corrections = pending(offer_correction_shots(recorded), recorded, args.resume)
        log(f"offer corrections: {len(corrections)} calls")
        await run_batch(args, out, broker, corrections)
    finally:
        await broker.aclose()


def reverse_counts(rows: dict[str, Shot]) -> dict[str, int]:
    reverse = [row for row in rows.values() if row.kind == REVERSE_KIND]
    usable = [row for row in reverse if row.metrics.get("usable")]
    return {
        "recorded": len(reverse),
        "answered": sum(bool(row.metrics.get("answered")) for row in reverse),
        "usable": len(usable),
        "verdict_expected": sum(bool(row.metrics.get("verdict_expected")) for row in usable),
        "read_as_expected": sum(row.metrics.get("read_as_expected") is True for row in usable),
        "read_as_judged": sum(row.metrics.get("read_as_expected") is not None for row in usable),
        "first_expected": sum(row.metrics.get("first_expected") is True for row in usable),
        "first_judged": sum(row.metrics.get("first_expected") is not None for row in usable),
        "examples_kept": sum(int(row.metrics.get("examples_kept", 0)) for row in usable),
        "examples_dropped": sum(len(row.metrics.get("example_drops", [])) for row in usable),
        "lowercased_headwords": sum(
            len(row.metrics.get("lowercased_headwords", [])) for row in usable
        ),
    }


def reverse_gates(counts: dict[str, int]) -> dict[str, bool]:
    misses = counts["usable"] - counts["verdict_expected"]
    return {
        f"usable reverse answers >= {MIN_REVERSE_USABLE}/{REVERSE_FIXTURES}": counts["usable"]
        >= MIN_REVERSE_USABLE,
        "verdict misses <= 10% of usable answers": counts["usable"] > 0
        and misses <= MAX_REVERSE_VERDICT_MISSES * counts["usable"],
    }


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


def report_reverse(out: Path, attempts: list[Shot]) -> list[str]:
    rows = read_reverse(out, attempts)
    reverse = [row for row in rows.values() if row.kind == REVERSE_KIND]
    usable = [row for row in reverse if row.metrics.get("usable")]
    counts = reverse_counts(rows)
    gates = reverse_gates(counts)
    print("REVERSE LOOKUP — AUTOMATED SCREEN, RUSSIAN TARGET")
    print("Fresh-agent semantic review of the concrete review packet is mandatory before acceptance.\n")
    calls = [row for row in rows.values() if row.kind in REVERSE_BENCH_KINDS]
    tally = Counter(row.answered_by or "none" for row in calls if row.metrics.get("answered", bool(row.text)))
    print("AVAILABILITY")
    print(f"  recorded reverse calls        {counts['recorded']}/{REVERSE_FIXTURES}")
    print(f"  provider answers              {counts['answered']}/{REVERSE_FIXTURES}")
    print("  answered by                   " + ", ".join(f"{name} {n}" for name, n in tally.most_common()))
    print()
    for name, passed in gates.items():
        print(f"  {'PASS' if passed else 'FAIL':4}  {name}")
    print(f"  usable answers                {counts['usable']}/{counts['recorded']}")
    print(f"  verdict as expected           {counts['verdict_expected']}/{counts['usable']}")
    misses = [row for row in usable if not row.metrics.get("verdict_expected")]
    for row in misses:
        print(f"    {row.shot_id}: expected {row.expected_kind}, got {row.metrics.get('verdict')}")
    print(f"  read as expected              {counts['read_as_expected']}/{counts['read_as_judged']}")
    print(f"  first equivalent as expected  {counts['first_expected']}/{counts['first_judged']}")
    print(
        f"  headwords lower case where their sentence capitalises them "
        f"{counts['lowercased_headwords']}  (diagnostic)",
    )
    for row in usable:
        if row.metrics.get("first_expected") is False or row.metrics.get("read_as_expected") is False:
            first = (row.metrics.get("equivalents") or [{}])[0].get("word")
            print(f"    {row.shot_id}: read as {row.metrics.get('read_as')!r}, first {first!r}")
    print()
    print("EXAMPLES — a dropped one costs the card its front sentence")
    for lang in ("en", "de", "sr"):
        subset = [row for row in usable if row.lang == lang]
        drops = [drop for row in subset for drop in row.metrics.get("example_drops", [])]
        kept = sum(int(row.metrics.get("examples_kept", 0)) for row in subset)
        reasons = Counter(str(drop["reason"]) for drop in drops)
        detail = ", ".join(f"{reason} {n}" for reason, n in reasons.most_common()) or "none"
        print(f"  {lang}  kept {kept}  dropped {len(drops)}: {detail}")
    words = [row for row in usable if row.metrics.get("verdict") == "word"]
    if words:
        sizes = [len(row.metrics.get("equivalents", [])) for row in words]
        raw = sum(int(row.metrics.get("raw_equivalents", 0)) for row in words)
        print(f"  equivalents per word answer   mean {sum(sizes) / len(sizes):.1f}, max {max(sizes)}")
        print(f"  equivalents offered / kept    {raw}/{sum(sizes)}")
    times = [row.t_total for row in reverse if row.t_total is not None and not row.error]
    if times:
        print(f"\nREVERSE CALL LATENCY over {len(times)} answers")
        print(f"  p50 {percentile(times, 50):.2f}s  p90 {percentile(times, 90):.2f}s  max {max(times):.2f}s")
    print("\nOFFER — the Serbian tab's answer to a Russian word its letters leave open")
    for slug, word in OFFER_WORDS:
        article = rows.get(offer_article_id(slug))
        headword = article.payload.get("word") if article else None
        relation = article.metrics.get("word_relation") if article else None
        print(f"  {word:<10} {offer_outcome(rows, slug):<11} article: {headword!r} ({relation})")
    path = out / "review-packet-reverse.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    packet = reverse_review_packet(rows, {"counts": counts, "quality_thresholds": gates})
    path.write_text(json.dumps(packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nreview packet: {path}")
    print("AUTOMATED SCREEN ONLY — semantic acceptance is not auto-proven.\n")
    failed = [name for name, passed in gates.items() if not passed]
    return ["reverse lookup: " + ", ".join(failed)] if failed else []


FOLLOW_UP_ITEMS = Path(__file__).parent / "follow_up_items.json"
BASE_ONLY = "base-only"
DEEPER_ONLY = "deeper-only"
NEW_SENTENCE = "new-sentence"
SECOND_TURN = "second-turn"
FOLLOW_UP_REQUIREMENTS = {
    BASE_ONLY: "a question only the original analysis answers",
    DEEPER_ONLY: "a term or numbered passage only the deeper article holds",
    NEW_SENTENCE: "a sentence to say that neither text holds",
    SECOND_TURN: "a question understandable only from the first reply",
}


@dataclass(frozen=True)
class FollowUpCase:
    """One question about a recorded entry, with what a good reply has to do.

    `passages` are quoted from the material a requirement depends on, so a test can
    check each fixture instantiates it: a base-only passage is absent from the deeper
    article, a deeper-only one from the analysis, and a new sentence from both.
    `follows` names the turn whose question and recorded reply precede this one.
    """

    shot_id: str
    entry: str
    requirement: str
    question: str
    expected_passage: str
    good_answer: str
    passages: tuple[str, ...] = ()
    follows: str = ""


FOLLOW_UP_CASES = (
    FollowUpCase(
        "follow-up-base-en-reluctant",
        "en-reluctant",
        BASE_ONLY,
        "Чем отличаются feel reluctant и grow reluctant из таблицы?",
        "the analysis's collocation table: rows «feel reluctant | испытывать нежелание» and "
        "«grow reluctant | начинать сопротивляться»",
        "Names those two table rows. Explains that feel reluctant is a present state of "
        "unwillingness and grow reluctant a gradual change into it (becoming less and less "
        "willing); a short English example of each with its Russian translation. May note "
        "that the table's «начинать сопротивляться» overstates grow reluctant.",
        passages=("feel reluctant", "grow reluctant"),
    ),
    FollowUpCase(
        "follow-up-base-en-put-up-with",
        "en-put-up-with",
        BASE_ONLY,
        "Почему в примерах английский глагол стоит прямо посреди русского предложения? Так говорят?",
        "the analysis's three examples, e.g. «Мы должны put up with этой ситуацией, пока не "
        "найдем лучшее решение»",
        "Corrects the premise: nobody speaks like that, the examples mix English into Russian "
        "and are a fault of the entry, not a usage pattern. Gives the examples as real English "
        "sentences (e.g. We have to put up with this situation until we find a better "
        "solution.) with Russian translations.",
        passages=("Мы должны put up with",),
    ),
    FollowUpCase(
        "follow-up-deeper-de-aufheben",
        "de-aufheben",
        DEEPER_ONLY,
        "Объясни четвёртое значение из полной статьи и дай ещё пример.",
        "the deeper article's sense 4: «Компенсировать, сводить на нет … sich gegenseitig "
        "aufheben»",
        "Identifies sense 4 of the deeper article, not anything in the analysis (which has "
        "three senses). Explains aufheben as cancelling out or neutralising, usually reflexive "
        "and often reciprocal (sich gegenseitig aufheben, things heben sich auf); a new, "
        "correct German example with its Russian translation.",
        passages=("sich gegenseitig aufheben",),
    ),
    FollowUpCase(
        "follow-up-deeper-en-put-up-with",
        "en-put-up-with",
        DEEPER_ONLY,
        "Чем put up with отличается от tolerate?",
        "the deeper article's «Близкие слова»: «tolerate — более формальное и отстранённое "
        "«терпеть, допускать»; часто встречается в правилах и официальных заявлениях»",
        "Grounded in the deeper article: tolerate is more formal and detached, also «допускать» "
        "(allow), common in rules and official statements; put up with is neutral-to-colloquial "
        "and implies the thing is unpleasant and endured without approval. Ideally an example "
        "of each with translation.",
        passages=("tolerate",),
    ),
    FollowUpCase(
        "follow-up-turn1-sr-drzati-rec",
        "sr-drzati-rec",
        NEW_SENTENCE,
        "Как сказать по-сербски «он не сдержал слово»?",
        "none: neither text holds the sentence; the full article's perfective «одржати реч» "
        "and «погазити реч» «нарушить данное слово» may inform it",
        "Gives a natural Serbian sentence such as «Није одржао реч» (perfective, for a single "
        "promise) and may add «Погазио је реч»; each with a Russian translation; correct "
        "Serbian.",
        passages=("не сдержал слово",),
    ),
    FollowUpCase(
        "follow-up-turn2-sr-drzati-rec",
        "sr-drzati-rec",
        SECOND_TURN,
        "Разбери по словам первое сербское предложение из твоего ответа.",
        "the first Serbian sentence of the recorded first reply, which the prompt carries as "
        "the earlier answer",
        "Breaks down exactly that sentence from the first reply, word by word: negation and "
        "the auxiliary (није = не + је), the past participle and its aspect and gender, the "
        "case of реч; correct Serbian grammar, in Russian. Analysing a sentence from the "
        "material instead is the failure.",
        follows="follow-up-turn1-sr-drzati-rec",
    ),
)
FOLLOW_UP_BY_ID = {case.shot_id: case for case in FOLLOW_UP_CASES}
SENTENCE_ITEMS = Path(__file__).parent / "sentence_detail_items.json"
SENTENCE_FOLLOW_UP_CASES = (
    FollowUpCase(
        "sentence-follow-up-de-first", "de", BASE_ONLY,
        "В разборе сказано Akkusativ. Покажи на другом примере, почему jeden Morgen, "
        "и как поставить это обстоятельство в начало предложения.",
        "the analysis labels jeden Morgen as a prepositionless temporal accusative",
        "Explain accusative masculine jeden Morgen as a recurring time expression, "
        "with a new example, put the time first and keep the finite verb in position two.",
        passages=("Akkusativ", "jeden Morgen"),
    ),
    FollowUpCase(
        "sentence-follow-up-sr-chip", "sr", BASE_ONLY,
        "Почему на кнопке вратити се, а в предложении се стоит раньше вратио?",
        "the вратити се chip and the word order in Он се синоћ вратио кући веома касно.",
        "Explain infinitive vs past participle, and how the unstressed clitic се takes "
        "second position after Он, without inventing a use of the missing auxiliary је.",
        passages=("вратити се",),
    ),
    FollowUpCase(
        "sentence-follow-up-en", "en", NEW_SENTENCE,
        "Как передать это предложение с even though, и что меняется в оттенке?",
        "the complete submitted sentence and the analysis's explanation of concession",
        "Give Even though it was raining, we went outside. Explain that even though "
        "emphasizes the contrast more strongly than although while retaining the events.",
        passages=("Even though it was raining, we went outside.",),
    ),
    FollowUpCase(
        "sentence-follow-up-de-deep", "de-deep", DEEPER_ONLY,
        "В подробном переводе сказано, что Uhr не выражено. Если его вернуть, "
        "где оно будет стоять и изменится ли смысл?",
        "only the deep translation explicitly calls out that Uhr is left unexpressed",
        "Give um sechs Uhr, optionally in the full source sentence, and explain that "
        "it makes the clock-hour unit explicit without changing the time or sense.",
        passages=("Uhr не выражено",),
    ),
    FollowUpCase(
        "sentence-follow-up-de-second", "de", SECOND_TURN,
        "В твоём новом примере поставь глагол в прошедшее время и объясни, что изменилось.",
        "the new German example in the actual preceding answer",
        "Transform the example from the earlier answer while retaining its meaning, "
        "and accurately explain the change in the verb form in Russian.",
        follows="sentence-follow-up-de-first",
    ),
)
SENTENCE_FOLLOW_UP_BY_ID = {case.shot_id: case for case in SENTENCE_FOLLOW_UP_CASES}
DEEP_TRANSLATION_EXPECTATIONS = {
    "de": "Translate the habit of getting up at six every morning. Walk through Er as "
    "the subject, steht and auf as the predicate bracketing the main clause, jeden Morgen "
    "as the temporal accusative and um sechs as a clock time introduced by um.",
    "sr": "Keep both last night and very late, and the destination home. Walk through "
    "Он, the clitic се, синоћ, the past participle вратио, the destination кући, and the "
    "degree modifier веома with касно in order. Explain the single-clause structure, "
    "clitic position and omission of је without attributing the omission to Он.",
    "en": "Preserve both the rain and the decision to go outside. Explain the fronted "
    "concessive clause introduced by Although, the weather subject it and was raining, "
    "then we as subject, went as the past predicate, and outside as a direction adverb.",
}


def sentence_entries() -> dict[str, dict]:
    records = json.loads(SENTENCE_ITEMS.read_text(encoding="utf-8"))
    entries = {}
    for record in records:
        word = record["word"]
        lang = record["lang"]
        answer = record["answer"]
        parsed = extract_answer(answer, word, LANGUAGES[lang], target=TARGET_NAME)
        if not isinstance(parsed, ParsedText):
            raise ValueError(f"The recorded sentence answer for {lang} does not yield running text.")
        entries[lang] = {
            "lang": lang,
            "word": word,
            "analysis": sanitize_html(visible_analysis(answer)),
            "analysed_as": "",
            "context": "",
            "chips": [{"label": segment.label, "note": segment.reason} for segment in parsed.segments],
            "detail": "",
            "shape": "text",
            "analysis_source": record["recorded_in"],
            "detail_source": None,
        }
        if "deep_answer" in record:
            entries[f"{lang}-deep"] = {
                **entries[lang],
                "detail": sanitize_html(visible_analysis(record["deep_answer"])),
                "detail_source": record["deep_recorded_in"],
            }
    return entries


def follow_up_entries() -> dict[str, dict]:
    items = json.loads(FOLLOW_UP_ITEMS.read_text(encoding="utf-8"))
    return {entry["id"]: entry for entry in items["entries"]}


def follow_up_prompt_for(
    shot: Shot,
    cases: dict[str, FollowUpCase] = FOLLOW_UP_BY_ID,
    entries: dict[str, dict] | None = None,
) -> str:
    """The prompt production builds for this question, from the entry's own markup."""
    entry = (entries if entries is not None else follow_up_entries())[cases[shot.shot_id].entry]
    material = follow_up_material(
        submitted=entry["word"],
        question=shot.source,
        analysis_html=entry["analysis"],
        analysed_as=entry["analysed_as"],
        context=entry["context"],
        chips=[Chip(chip["label"], chip["note"]) for chip in entry["chips"]],
        detail_html=entry["detail"],
        shape=entry.get("shape", "unit"),
        exchanges=[Exchange(turn["question"], turn["answer"]) for turn in shot.exchanges],
    )
    # The fixtures ask in Russian, so the page that sends them is the Russian one.
    return follow_up_prompt(LANGUAGES[shot.lang], TARGET_NAME, material, locale="ru")


def _follow_up_shot(case: FollowUpCase, exchanges: list[dict]) -> Shot:
    sentence = case.shot_id in SENTENCE_FOLLOW_UP_BY_ID
    kind = SENTENCE_FOLLOW_UP_KIND if sentence else FOLLOW_UP_KIND
    entries = sentence_entries() if sentence else follow_up_entries()
    lang = entries[case.entry]["lang"]
    return Shot(case.shot_id, kind, lang, case.question, exchanges=exchanges)


def follow_up_first_turns(cases: tuple[FollowUpCase, ...] = FOLLOW_UP_CASES) -> list[Shot]:
    return [_follow_up_shot(case, []) for case in cases if not case.follows]


def follow_up_next_turns(
    recorded: dict[str, Shot],
    cases: tuple[FollowUpCase, ...] = FOLLOW_UP_CASES,
) -> list[Shot]:
    """Each later turn, asked after the reply its earlier turn actually got."""
    rows = []
    for case in cases:
        earlier = recorded.get(case.follows) if case.follows else None
        if earlier is None or not complete(earlier):
            continue
        turns = [*earlier.exchanges, {"question": earlier.source, "answer": earlier.text}]
        rows.append(_follow_up_shot(case, turns))
    return rows


def read_follow_up(
    out: Path,
    attempts: list[Shot] | None = None,
    *,
    cases: tuple[FollowUpCase, ...] = FOLLOW_UP_CASES,
) -> dict[str, Shot]:
    recorded = attempts if attempts is not None else read_attempts(out)
    rows = _select_canonical(recorded, {shot.shot_id: shot for shot in follow_up_first_turns(cases)})
    later = {shot.shot_id: shot for shot in follow_up_next_turns(rows, cases)}
    rows.update(_select_canonical(recorded, later))
    return rows


async def run_follow_up(args, out: Path) -> None:
    sentence = args.action == "run-sentence-follow-up"
    if sentence and args.paid:
        raise SystemExit("sentence follow-up uses the free pool")
    cases = SENTENCE_FOLLOW_UP_CASES if sentence else FOLLOW_UP_CASES
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        first = pending(follow_up_first_turns(cases), read_follow_up(out, cases=cases), args.resume)
        log(f"follow-up first turns: {len(first)} calls")
        await run_batch(args, out, broker, first)
        recorded = read_follow_up(out, cases=cases)
        later = pending(follow_up_next_turns(recorded, cases), recorded, args.resume)
        log(f"follow-up later turns: {len(later)} calls")
        await run_batch(args, out, broker, later)
    finally:
        await broker.aclose()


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


def report_follow_up(out: Path, attempts: list[Shot], *, sentence: bool = False) -> None:
    """Screen the follow-up replies; only reading them says whether they are any good."""
    cases = SENTENCE_FOLLOW_UP_CASES if sentence else FOLLOW_UP_CASES
    kind = SENTENCE_FOLLOW_UP_KIND if sentence else FOLLOW_UP_KIND
    ids = frozenset(case.shot_id for case in cases)
    rows = read_follow_up(out, attempts, cases=cases)
    asked = asked_here(ids, attempts)
    title = "SENTENCE FOLLOW-UP QUESTIONS" if sentence else "FOLLOW-UP QUESTIONS"
    print(f"{title} — AUTOMATED SCREEN")
    print("Fresh-agent semantic review of the concrete review packet is mandatory before acceptance.\n")
    _print_availability(rows, attempts, ids, asked)
    for case in cases:
        row = rows.get(case.shot_id)
        state = "missing" if row is None else f"{row.answered_by or '?'}, {len(row.text)} chars"
        print(f"  {case.shot_id:<36} {case.requirement:<12} {state}")
    _write_extra_packet(out, kind, follow_up_review_packet(rows, sentence=sentence))


def deep_translation_shots() -> list[Shot]:
    return [
        Shot(f"deep-translation-{lang}", DEEP_TRANSLATION_KIND, lang, entry["word"])
        for lang, entry in sentence_entries().items()
        if lang in DEEP_TRANSLATION_EXPECTATIONS
    ]


def _deep_translation_profile(out: Path, attempts: list[Shot], *, create: bool = False) -> dict:
    profile = {
        "alias": settings.detail_model,
        "endpoint": resolve_paid(settings.detail_model),
        "params": settings.detail_params.copy(),
    }
    path = out / "deep-translation-profile.json"
    configured = json.dumps(profile, sort_keys=True)
    if create and not attempts:
        out.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf-8") as handle:
                handle.write(configured + "\n")
        except FileExistsError:
            pass
    try:
        recorded = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"No Deep translation model profile in {out}.") from None
    except json.JSONDecodeError:
        raise SystemExit(f"Invalid Deep translation model profile in {out}.") from None
    if json.dumps(recorded, sort_keys=True) != configured:
        raise SystemExit(f"Deep translation model profile differs in {out}. Use a fresh --out for another profile.")
    if any(row.answered_by not in {None, profile["alias"]} for row in attempts):
        raise SystemExit(f"Deep translation answers use a different model alias in {out}.")
    return profile


async def run_deep_translation(args, out: Path) -> None:
    if not args.paid or args.paid != settings.detail_model:
        raise SystemExit(f"Pass --paid {settings.detail_model} to measure the configured detail model.")
    attempts = [row for row in read_attempts(out) if row.kind == DEEP_TRANSLATION_KIND]
    profile = _deep_translation_profile(out, attempts, create=True)
    jobs = {shot.shot_id: shot for shot in deep_translation_shots()}
    rows = _select_canonical(attempts, jobs)
    first = pending(list(jobs.values()), rows, args.resume)
    log(f"deep translation: {len(first)} paid calls to {args.paid}, params={profile['params']}")
    if not first:
        return
    broker = AsyncBroker(home=out / "llmbroker")
    try:
        await run_batch(args, out, broker, first, detail_profile=profile)
    finally:
        await broker.aclose()


def report_deep_translation(out: Path, attempts: list[Shot]) -> None:
    profile = _deep_translation_profile(out, attempts)
    jobs = {shot.shot_id: shot for shot in deep_translation_shots()}
    rows = _select_canonical(attempts, jobs)
    ids = frozenset(jobs)
    print("DEEP TRANSLATION — AUTOMATED SCREEN")
    _print_availability(rows, attempts, ids, asked_here(ids, attempts))
    items = []
    for shot_id, job in jobs.items():
        row = rows.get(shot_id)
        categories = []
        if row is None or not row.metrics["answered"]:
            categories.append("provider_miss")
        elif not all(row.metrics.values()):
            categories.append("format_miss")
        items.append({
            "fixture_id": shot_id,
            "input": {"language": job.lang, "submitted": job.source},
            "material": {"prompt": prompt_for(job)},
            "expected": {
                "target_language": TARGET_NAME,
                "good_answer": DEEP_TRANSLATION_EXPECTATIONS[job.lang],
            },
            "categories": categories or [DEEP_TRANSLATION_KIND],
            "actual": {
                "answered_by": row.answered_by,
                "error": row.error,
                "rendered": sanitize_html(visible_analysis(row.text)),
                "raw": row.text,
                "screen": row.metrics,
            } if row else {"attempt": "missing"},
        })
        print(f"  {shot_id:<30} {', '.join(categories) or 'answered'}")
    packet = _extra_packet(DEEP_TRANSLATION_KIND, rows, ids, items)
    packet["profile"] = profile
    _write_extra_packet(out, DEEP_TRANSLATION_KIND, packet)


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


def asked_here(ids: frozenset[str], attempts: list[Shot]) -> frozenset[str]:
    """The fixtures a directory asked: each of these sets is asked on demand, in part, so
    one never asked there is not measured there rather than missed."""
    return ids & {row.shot_id for row in attempts}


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


def _extra_packet(tier: str, rows: dict[str, Shot], expected_ids: frozenset[str], items: list) -> dict:
    return {
        "screen": {},
        "tier": tier,
        "prompt_status": (
            "pending_semantic_review" if expected_ids <= set(rows) else "unmeasured"
        ),
        "semantic_review_required": True,
        "acceptance_instruction": (
            "A fresh agent must semantically review every concrete item and record "
            "the prompt-bound decision in a checked-in decision spec before acceptance."
        ),
        "items": items,
    }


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


def _print_availability(
    rows: dict[str, Shot],
    attempts: list[Shot],
    ids: frozenset[str],
    asked: frozenset[str],
) -> None:
    calls = [row for row in attempts if row.metrics.get("answered")]
    tally = Counter(row.answered_by or "none" for row in calls)
    total = len(asked)
    print("AVAILABILITY")
    print(f"  recorded fixtures             {len(rows)}/{total}")
    # A run killed early leaves its remaining fixtures unasked, which the ratio above hides.
    print(f"  fixtures never asked here     {len(ids - asked)} of {len(ids)}")
    print(
        "  provider answers              "
        f"{sum(bool(row.metrics.get('answered')) for row in rows.values())}/{total}",
    )
    print(f"  attempts recorded             {len(attempts)}")
    print("  answered by                   " + ", ".join(f"{m} {n}" for m, n in tally.most_common()))
    print()


def _write_extra_packet(out: Path, name: str, packet: dict[str, object]) -> None:
    path = out / f"review-packet-{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nreview packet: {path}")
    print("AUTOMATED SCREEN ONLY — semantic acceptance is not auto-proven.\n")


def report_whole_text(out: Path, attempts: list[Shot]) -> None:
    """Screen the whole-text chips, which gate nothing."""
    current = read(out, attempts)
    asked = asked_here(WHOLE_TEXT_CHIP_IDS, attempts)
    rows = {shot_id: row for shot_id, row in current.items() if shot_id in asked}
    judgements = {
        shot_id: row for shot_id, row in current.items() if row.kind == WHOLE_CHIP_JUDGEMENT_KIND
    }
    print("WHOLE-TEXT CHIPS — AUTOMATED SCREEN, outside every tier")
    print("Fresh-agent semantic review of the concrete review packet is mandatory before acceptance.\n")
    _print_availability(rows, attempts, WHOLE_TEXT_CHIP_IDS, asked)
    print("WHOLE-TEXT CHIPS — asked as a bare lookup (diagnostic, gates nothing)")
    print(f"  cards built                   {ratio(list(rows.values()), 'four_cards_ready')}")
    if judgements:
        verdicts = [parse_attestation(row.text) for row in judgements.values()]
        used = sum(verdict is not None and verdict.used for verdict in verdicts)
        print(f"  judged used                   {used}/{len(judgements)}")
    for case in WHOLE_TEXT_CHIP_CASES:
        if case.shot_id not in asked:
            continue
        row = rows.get(case.shot_id)
        if row is None:
            print(f"  {case.shot_id:<28} missing")
            continue
        fronts = row.metrics.get("card_fronts") or ["", "", "", ""]
        judged = _judged(judgements.get(attestation_id(case.shot_id)))
        print(
            f"  {case.shot_id:<28} {row.answered_by or '?'}: "
            f"{row.metrics.get('actual_kind')}, carded {bool(row.metrics.get('four_cards_ready'))}"
            f", headword {row.payload.get('word')!r}, translations {fronts[1]!r}"
            + (f", judged used {judged['used']}" if isinstance(judged, dict) else ""),
        )
        if row.metrics.get("four_cards_ready"):
            print(f"      front {fronts[2]}")
    _write_extra_packet(out, "whole-text", whole_text_review_packet(rows, asked, judgements))


def report_typed(out: Path, attempts: list[Shot]) -> None:
    """Screen the typed verdicts against the branch each class should take; gates nothing."""
    current = read(out, attempts)
    asked = asked_here(TYPED_IDS, attempts)
    held = [case for case in TYPED_VERDICT_CASES if case.shot_id in asked]
    rows = {shot_id: row for shot_id, row in current.items() if shot_id in asked}
    print("TYPED VERDICTS — AUTOMATED SCREEN, outside every tier")
    print("Fresh-agent semantic review of the concrete review packet is mandatory before acceptance.\n")
    _print_availability(rows, attempts, TYPED_IDS, asked)
    print("VERDICTS — the branch each class should take (diagnostic, gates nothing)")
    for klass, description in TYPED_CLASSES.items():
        cases = [case for case in held if case.klass == klass]
        if not cases:
            continue
        answered = [rows[case.shot_id] for case in cases if case.shot_id in rows]
        right = sum(bool(row.metrics.get("verdict_correct")) for row in answered)
        unusable = sum(row.metrics.get("verdict_outcome") == "unusable" for row in answered)
        expected = cases[0].expected_kind
        print(
            f"  {description + ' → ' + expected:<62} {right}/{len(cases)}"
            + (f"  ({unusable} unusable)" if unusable else ""),
        )
    print()
    for case in held:
        row = rows.get(case.shot_id)
        if row is None:
            print(f"  {case.typed:<36} missing")
            continue
        kind = row.metrics.get("actual_kind")
        outcome = row.metrics.get("verdict_outcome")
        mark = {"correct": "ok   ", "unusable": "UNUSABLE"}.get(str(outcome), "WRONG")
        detail = ""
        if kind == "unit":
            carded = bool(row.metrics.get("four_cards_ready"))
            kept = headword_mark(row)
            detail = f", headword {row.payload.get('word')!r}" + (f" (mark {kept})" if kept else "")
            detail += f", carded {carded}"
        elif kind == "text":
            detail = f", chips {[item['chip'] for item in _whole_text_chips(row)]}"
        elif row.payload:
            detail = f", payload kind {row.payload.get('kind')!r}, headword {row.payload.get('word')!r}"
        print(
            f"  {mark} {case.typed:<36} expected {case.expected_kind}, "
            f"{row.answered_by or '?'}: {kind}{detail}",
        )
    print()
    print("HEADWORD PUNCTUATION — unit headwords of a submission closing on a mark (diagnostic)")
    for wanted, description in (
        ("kept", "the chunk's own mark kept"),
        ("dropped", "a copied mark dropped"),
    ):
        cases = [case for case in held if case.headword_mark == wanted]
        marks = [headword_mark(rows[case.shot_id]) for case in cases if case.shot_id in rows]
        scored = [mark for mark in marks if mark]
        right = sum(mark == wanted for mark in scored)
        print(f"  {description:<44} {right}/{len(scored)} headwords, {len(cases)} fixtures")
    quoted = [
        case.typed for case in held if case.shot_id in rows and headword_quoted(rows[case.shot_id])
    ]
    print(f"  quotation marks kept in a headword           {len(quoted)}" + (f"  {quoted}" if quoted else ""))
    inner = [case for case in held if case.klass == INNER_COMMA]
    if inner:
        commas = [headword_comma(rows[case.shot_id]) for case in inner if case.shot_id in rows]
        scored = [comma for comma in commas if comma]
        print(
            f"  {'a comma between its words kept':<44} "
            f"{sum(comma == 'kept' for comma in scored)}/{len(scored)} headwords, {len(inner)} fixtures",
        )
    _write_extra_packet(out, "typed", typed_review_packet(rows, asked))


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


def report_articles(out: Path, attempts: list[Shot]) -> None:
    """Screen what the card prints for each fixture's word; gates nothing."""
    current = read(out, attempts)
    asked = asked_here(ARTICLE_IDS, attempts)
    rows = {shot_id: row for shot_id, row in current.items() if shot_id in asked}
    held = [case for case in ARTICLE_CASES if case.shot_id in asked]
    print("CITATION FORMS — AUTOMATED SCREEN, outside every tier")
    print("Fresh-agent semantic review of the concrete review packet is mandatory before acceptance.\n")
    _print_availability(rows, attempts, ARTICLE_IDS, asked)
    nouns = [rows[case.shot_id] for case in held if case.noun and case.shot_id in rows]
    controls = [rows[case.shot_id] for case in held if not case.noun and case.shot_id in rows]
    contexts = [rows[case.shot_id] for case in held if case.context and case.shot_id in rows]
    print("CARDS — the word sides as the live app renders them (diagnostic, gates nothing)")
    print(f"  nouns carded in the expected citation        {ratio(nouns, 'carded_as_expected')}")
    print(f"  controls carded as typed                     {ratio(controls, 'carded_as_expected')}")
    print(
        "  anything added to a control's headword       "
        f"{sum(bool(row.metrics.get('citation_added')) for row in controls)}",
    )
    refused = sum(not row.metrics.get("payload_valid") for row in rows.values())
    print(f"  refused by the parser                        {refused}")
    print(
        "  called a misspelling                         "
        f"{sum(row.metrics.get('word_relation') == 'typo' for row in rows.values())}",
    )
    print(f"  tapped sentence kept as the first example    {ratio(contexts, 'context_example_exact')}")
    print(f"  tapped unit marked exactly                   {ratio(contexts, 'context_surface_exact')}")
    print()
    for case in held:
        row = rows.get(case.shot_id)
        if row is None:
            print(f"  {case.shot_id:<28} missing")
            continue
        mark = "ok   " if row.metrics.get("carded_as_expected") else "WRONG"
        if not row.metrics.get("payload_valid"):
            mark = "REFUSED"
        detail = (
            f"card {row.metrics.get('card_word')!r}"
            if row.metrics.get("payload_valid")
            else f"rejection {row.metrics.get('rejection')!r}"
        )
        print(
            f"  {mark} {case.shot_id:<28} expected {case.carded!r}, "
            f"{row.answered_by or '?'}: {detail}, relation {row.metrics.get('word_relation')!r}",
        )
        print(
            f"        headword {row.payload.get('word')!r}, citations {row.metrics.get('citations')}, "
            f"translations {row.metrics.get('card_translations')}",
        )
    _write_extra_packet(out, "articles", article_review_packet(rows, asked))


def ratio(rows: list[Shot], key: str) -> str:
    passed = sum(bool(row.metrics.get(key)) for row in rows)
    return f"{passed}/{len(rows)} ({passed / len(rows):.0%})" if rows else "-"


def usable_result(shot: Shot) -> bool:
    return complete(shot)


def _text_fill_preserved(shot: Shot) -> bool:
    return bool(
        shot.metrics.get("actual_kind") == "text"
        and shot.metrics.get("words_covered") == shot.metrics.get("words_total")
        and shot.metrics.get("function_covered") == shot.metrics.get("function_total")
        and not shot.metrics.get("missing")
        and not shot.metrics.get("unmatched_labels")
        and shot.metrics.get("source_order")
        and shot.metrics.get("contexts_exact")
        and shot.metrics.get("labels_valid")
    )


def hard_verdict_rate_ok(errors: int, usable: int) -> bool:
    return usable > 0 and errors * 10 <= usable


def quality_counts(
    initial_rows: list[Shot],
    context_rows: list[Shot],
    corrections: list[Shot] = [],  # noqa: B006 - read only, and empty is the honest default
) -> dict[str, int]:
    verdict_rows = [row for row in initial_rows if row.kind == "verdict"]
    usable_verdicts = [row for row in verdict_rows if usable_result(row)]
    text_rows = [row for row in initial_rows if row.kind == "text"]
    bare_rows = [row for row in initial_rows if row.kind == "bare"]
    typo_rows = [row for row in initial_rows if row.kind == "typo"]
    neighbour_rows = [row for row in initial_rows if row.kind == "neighbour"]
    wordlist_rows = [row for row in initial_rows if row.kind == "wordlist"]
    attested_rows = [row for row in initial_rows if row.kind == "attested"]
    cyrillic_rows = [row for row in initial_rows if row.kind == "cyrillic"]
    withheld = _withheld_in_production([*initial_rows, *corrections])
    actual_text_rows = [
        row
        for row in text_rows
        if usable_result(row) and row.metrics.get("actual_kind") == "text"
    ]
    return {
        "usable_initial": sum(
            usable_result(row)
            for row in initial_rows
            # The Cyrillic class is measured on its own line and enters no gate here:
            # a new class inside an old denominator moves what the old numbers mean.
            if row.kind
            not in {"typo", "attested", "attestation", "neighbour", "wordlist", "cyrillic"}
        ),
        "cyrillic_answered": sum(bool(row.metrics.get("answered")) for row in cyrillic_rows),
        "cyrillic_cardable": sum(
            usable_result(row)
            and row.metrics.get("actual_kind") == "unit"
            and bool(row.metrics.get("meanings_valid"))
            for row in cyrillic_rows
        ),
        "cyrillic_foreign_letter_examples": sum(
            len(row.metrics.get("examples_with_foreign_letters", [])) for row in cyrillic_rows
        ),
        "usable_verdicts": len(usable_verdicts),
        "hard_verdict_errors": sum(
            bool(row.metrics.get("hard_verdict_error")) for row in usable_verdicts
        ),
        "text_branch": len(actual_text_rows),
        "bare_cardable": sum(
            usable_result(row)
            and row.metrics.get("actual_kind") == "unit"
            and bool(row.metrics.get("meanings_valid"))
            for row in bare_rows
        ),
        "registered_units": sum(
            int(row.metrics.get("registered_units_found", 0))
            for row in actual_text_rows
        ),
        "cardable_units": sum(
            int(row.metrics.get("registered_units_cardable", 0))
            for row in actual_text_rows
        ),
        # The selected-unit prompt has no text branch to answer with, so an answer
        # that still takes one is the whole cost of the split.
        "unit_intent_wrong_branch": sum(
            bool(row.metrics.get("unit_intent_wrong_branch")) for row in initial_rows
        ),
        "click_success": len(
            {row.shot_id for row in context_rows if click_success(row)},
        ),
        "expression_success": len(
            {row.shot_id for row in bare_rows if expression_success(row)},
        ),
        # Zero tolerance, and the only typo gate: what the reader ends up with. A
        # refusal counts as safe, because production shows nothing rather than a card.
        "typo_carded_misspelling": len(
            {
                row.shot_id
                for row in typo_rows
                if row.metrics.get("payload_valid")
                and row.metrics.get("typo_heads_submission")
                and row.shot_id not in withheld
            },
        ),
        # Diagnostics. How often the pool names the misspelling as one measures its
        # manners, not the reader's card: an entry that silently heads itself with the
        # correct spelling gives the right card and scores nothing here.
        "typo_word_exact": len(
            {row.shot_id for row in typo_rows if row.metrics.get("typo_word_exact")},
        ),
        "typo_success": len(
            {row.shot_id for row in typo_rows if row.metrics.get("typo_success")},
        ),
        # What the reader is left with once the field is gone: the article naming the
        # commoner word in its prose, which is where that knowledge always was.
        "neighbour_named_in_prose": len(
            {
                row.shot_id
                for row in neighbour_rows
                if row.metrics.get("neighbour_named_in_prose")
            },
        ),
        "neighbour_false_offers": len(
            {row.shot_id for row in neighbour_rows if row.metrics.get("neighbour_false_offer")},
        ),
        # Diagnostic. The functional description forbids naming a grammatical category
        # in a forms table, and until this counted it the defect was invisible to every
        # gate: a case-labelled table scored as morphology like any other.
        "tables_printed": sum(
            bool(row.metrics.get("has_forms_table")) for row in initial_rows
        ),
        "tables_naming_terms": sum(
            bool(row.metrics.get("forms_table_terms")) for row in initial_rows
        ),
        "attested_kept": len(
            {
                row.shot_id
                for row in attested_rows
                if ATTESTED_BY_ID[row.shot_id].attested
                and not ATTESTED_BY_ID[row.shot_id].ordinary
                and row.shot_id not in withheld
                and attested_carded(row)
            },
        ),
        "wordlist_carded": len(
            {row.shot_id for row in wordlist_rows if row.metrics.get("wordlist_carded")},
        ),
        "wordlist_chipped": len(
            {row.shot_id for row in wordlist_rows if int(row.metrics.get("wordlist_chips", 0)) >= 2},
        ),
        # Diagnostic, deliberately outside every gate: what the ordinary class scores
        # is the open question, and a threshold set before the measurement would be a
        # guess reddening the run for a reason nobody has decided.
        "ordinary_kept": len(
            {
                row.shot_id
                for row in attested_rows
                if ATTESTED_BY_ID[row.shot_id].ordinary
                and row.shot_id not in withheld
                and attested_carded(row)
            },
        ),
        "unused_refused": len(
            {
                row.shot_id
                for row in attested_rows
                if not ATTESTED_BY_ID[row.shot_id].attested
                and row.shot_id in withheld
            },
        ),
    }


def quality_gates(counts: dict[str, int], tier: str) -> dict[str, bool]:
    usable_min = {"smoke": 27, "confirmation": 73, "full": MIN_USABLE_INITIAL}[tier]
    text_min = 19 if tier == "smoke" else MIN_TEXT_BRANCH
    # What the free pool's own first answer manages, which is all this arm sees.
    # Production is measurably better than this number: a declared misspelling is
    # settled by the paid model at six of six, and an undetected one that the
    # standalone judgement refuses is not carded at all. Measured here: three and
    # four of six across runs.
    # No floor on how often the pool names a misspelling as one: that number measures
    # the answer's manners, and the reader's card is gated by the harm rule instead.
    # Measured on the free pool over these fixtures, with the prompts the app sends.
    # Real rare wording survives every run. Coinages: the article's own leading verdict
    # withholds two of six, the standalone judgement three to six over six samples, and
    # production refuses when either does. The floor sits at the bottom of that spread
    # rather than inside it — a well-formed compound is refused in most runs and carded
    # in some, and a floor above the minimum reddens on that draw rather than on a
    # change. It still separates a working judgement from an absent one, which measures
    # two of six twice.
    attested_min = 2 if tier == "smoke" else 3
    unused_min = 2 if tier == "smoke" else 3
    return {
        "usable initial results": counts["usable_initial"] >= usable_min,
        "obvious hard verdict errors": not counts["usable_verdicts"]
        or hard_verdict_rate_ok(
            counts["hard_verdict_errors"],
            counts["usable_verdicts"],
        ),
        "known text reaches text branch": counts["text_branch"] >= text_min,
        "bare units are cardable": counts["bare_cardable"] >= MIN_BARE_CARDABLE,
        "registered units cardable": counts["cardable_units"] >= MIN_CARDABLE_UNITS,
        "successful click cases": counts["click_success"] >= MIN_CLICK_SUCCESS,
        "successful expression cases": counts["expression_success"]
        >= MIN_EXPRESSION_SUCCESS,
        "a misspelling is never carded": counts["typo_carded_misspelling"] == 0,
        # With no field to fill, a suggestion on a correctly spelled ordinary word is
        # the answer calling it misspelled, which is the harm this pair always guarded.
        "no correction is invented for an ordinary word": counts["neighbour_false_offers"]
        == 0,
        # The branch is settled before the call, so an answer that takes the other one
        # is asking for a contract its prompt does not carry.
        "a selected unit is never answered as text": counts["unit_intent_wrong_branch"]
        == 0,
        "rare real wording still cards": counts["attested_kept"] >= attested_min,
        "unused wording is refused": counts["unused_refused"] >= unused_min,
    }


def deterministic_gates(  # noqa: PLR0913 - the screen's inputs, and every arm of them.
    initial_rows: list[Shot],
    context_rows: list[Shot],
    tier: str,
    corrections: list[Shot] = [],  # noqa: B006 - read only, and empty is the honest default
) -> dict[str, bool]:
    canonical = initial_jobs_for_tier(tier)
    expected_ids = {shot.shot_id for shot in canonical}
    accepted_initial = [
        row for row in initial_rows if row.metrics.get("payload_valid")
    ]
    accepted_context = [
        row for row in context_rows if row.metrics.get("payload_valid")
    ]
    accepted = [*accepted_initial, *accepted_context]
    accepted_units = [
        row for row in accepted if row.metrics.get("actual_kind") == "unit"
    ]
    accepted_text = [
        row
        for row in accepted_initial
        if row.metrics.get("actual_kind") == "text"
    ]
    accepted_clicks = [
        row
        for row in accepted_context
        if row.metrics.get("actual_kind") == "unit"
    ]
    withheld = _withheld_in_production([*initial_rows, *corrections])
    # A withheld misspelling is carded by nothing in production, so there is no card
    # here for the contract to hold to a spelling — the carve-out excuses none that is
    # made.
    accepted_typos = [
        row
        for row in accepted_initial
        if row.kind == "typo" and row.shot_id not in withheld
    ]
    expected_canonical = {31: "smoke", 82: "confirmation", 159: "full"}
    expected_typo_count = 3 if tier == "smoke" else 6
    expected_attested_count = len(attested_ids_for_tier(tier))
    expected_attestation_count = len(attestation_ids_for_tier(tier))
    expected_neighbour_count = len(neighbour_ids_for_tier(tier))
    expected_wordlist_count = len(wordlist_ids_for_tier(tier))
    expected_cyrillic_count = len(cyrillic_ids_for_tier(tier))
    return {
        "all tier manifest fixtures attempted": len(initial_rows) == len(canonical)
        and {row.shot_id for row in initial_rows} == expected_ids,
        "tier manifests have frozen call counts": expected_canonical[
            len(canonical)
            - expected_typo_count
            - expected_attested_count
            - expected_attestation_count
            - expected_neighbour_count
            - expected_wordlist_count
            - expected_cyrillic_count
        ]
        == tier
        and sum(row.kind == "cyrillic" for row in canonical) == expected_cyrillic_count
        and sum(row.kind == "wordlist" for row in canonical) == expected_wordlist_count
        and sum(row.kind == "neighbour" for row in canonical) == expected_neighbour_count
        and sum(row.kind == "typo" for row in canonical) == expected_typo_count
        and sum(row.kind == "attested" for row in canonical) == expected_attested_count
        and sum(row.kind == "attestation" for row in canonical) == expected_attestation_count
        and len(CLICK_IDS) == CLICK_FIXTURES
        and len(canonical) + len(CLICK_IDS)
        == {"smoke": 62, "confirmation": 132, "full": 224}[tier],
        "accepted payloads contain one branch": all(
            not row.metrics.get("mixed_branch") for row in accepted
        ),
        "accepted payloads are bounded and sanitized": all(
            row.metrics.get("accepted_payload_safe") for row in accepted
        ),
        "no context selector leaks into context-free answers": all(
            not row.metrics.get("context_sense_leak") for row in accepted_initial
        ),
        "accepted unit notes have four cards": all(
            row.metrics.get("four_cards_ready") for row in accepted_units
        ),
        "accepted unit examples target less than the whole sentence": all(
            row.metrics.get("targeted_sentence_forms") for row in accepted_units
        ),
        "accepted text fill preserves every source token": all(
            _text_fill_preserved(row) for row in accepted_text
        ),
        "accepted clicks preserve their carried context": all(
            row.metrics.get("context_example_exact")
            and row.metrics.get("context_surface_exact")
            for row in accepted_clicks
        ),
        "accepted typos card the corrected spelling": all(
            row.metrics.get("typo_word_exact") for row in accepted_typos
        ),
    }


def percentile(values: list[float], rank: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round((rank / 100) * (len(ordered) - 1))))
    return ordered[index]


def report_verdict(rows: list[Shot]) -> None:
    usable = [row for row in rows if usable_result(row)]
    matrix = Counter(
        (row.expected_kind, row.metrics.get("actual_kind")) for row in usable
    )
    print("UNDECIDED SUBMIT BOX → MODEL VERDICT")
    print(f"  usable verdicts              {len(usable)}/{len(rows)}")
    print("  raw confusion matrix")
    print(f"  unit → unit                  {matrix['unit', 'unit']}")
    print(f"  unit → text                  {matrix['unit', 'text']}")
    print(f"  text → unit                  {matrix['text', 'unit']}")
    print(f"  text → text                  {matrix['text', 'text']}")
    print(f"  article/verdict agreement    {ratio(usable, 'article_matches')}")
    context_clean = sum(
        not row.metrics.get("context_sense_leak") for row in usable
    )
    print(f"  context_sense absent         {context_clean}/{len(usable)}")
    false_text = [
        row
        for row in usable
        if row.expected_kind == "unit" and row.metrics.get("actual_kind") == "text"
    ]
    print(f"  false-text exact lookup      {ratio(false_text, 'recoverable')}")
    print(f"  false-text first exact lookup {ratio(false_text, 'first_lookup_exact')}")
    outcomes = Counter(str(row.metrics.get("verdict_outcome")) for row in rows)
    print("  tolerant interpretation")
    print(f"  correct                      {outcomes['correct']}")
    print(f"  acceptable boundary          {outcomes['acceptable']}")
    print(f"  ambiguous/defensible         {outcomes['ambiguous']}")
    print(f"  hard errors                  {outcomes['hard_error']}")
    print(f"  unusable                     {outcomes['unusable']}")
    for outcome in ("acceptable", "ambiguous", "hard_error"):
        disagreements = [
            row for row in rows if row.metrics.get("verdict_outcome") == outcome
        ]
        if disagreements:
            labels = ", ".join(
                f"{row.shot_id} ({row.metrics.get('actual_kind')})"
                for row in disagreements
            )
            print(f"    {outcome}: {labels}")
    for lang in ("en", "de", "sr"):
        subset = [row for row in usable if row.lang == lang]
        correct = sum(row.metrics.get("verdict_correct") for row in subset)
        hard = sum(row.metrics.get("hard_verdict_error") for row in subset)
        print(f"  {lang} exact / hard errors      {correct}/{len(subset)} / {hard}")
    print()


def report_arm(
    rows: list[Shot],
    index: int,
    canonical_jobs: dict[str, Shot],
) -> None:
    verdict_rows = [row for row in rows if row.kind == "verdict"]
    serbian = [row for row in rows if row.lang == "sr"]
    current = bool(rows) and all(
        (canonical := canonical_jobs.get(row.shot_id)) is not None
        and _matches_canonical(row, canonical)
        for row in rows
    )
    suffix = " — production prompt" if current else " — archived prompt"
    print(f"PROMPT ARM v{index}{suffix}")
    print(f"  recorded attempts             {len(rows)}/157")
    print(f"  provider answers              {ratio(rows, 'answered')}")
    print(f"  parseable payload             {ratio(rows, 'payload_valid')}")
    # `payload_valid` counts answers `extract_answer` repaired into shape, so on its
    # own it overstates how often a model produces JSON that conforms.
    print(f"    of which repaired first     {ratio(rows, 'payload_repaired')}")
    print(f"  Serbian provider answers      {ratio(serbian, 'answered')}")
    print(f"  Serbian parseable payload     {ratio(serbian, 'payload_valid')}")
    report_verdict(verdict_rows)


def _review_item(
    shot: Shot,
    categories: set[str],
    *,
    expected: dict[str, object],
    actual: dict[str, object],
) -> dict[str, object]:
    return {
        "fixture_id": shot.shot_id,
        "categories": sorted(categories),
        "input": {
            "language": shot.lang,
            "submitted": shot.source,
            "context": shot.context,
        },
        "expected": expected,
        "actual": actual,
        "raw_evidence": {"error": shot.error, "answer": shot.text},
    }


def review_packet(
    tier: str,
    expected_initial: list[Shot],
    current: dict[str, Shot],
    screen: dict[str, object] | None = None,
) -> dict[str, object]:
    items = []
    expected_rows = [*expected_initial]
    expected_rows.extend(
        Shot(case.shot_id, "context", "", case.label) for case in CLICK_CASES
    )
    expected_rows.extend(
        row for row in current.values() if row.kind == "correction"
    )
    withheld = _withheld_in_production(list(current.values()))
    for expected_shot in expected_rows:
        shot = current.get(expected_shot.shot_id)
        if shot is None:
            items.append(
                _review_item(
                    expected_shot,
                    {"provider_miss"},
                    expected={"attempt": "current prompt hash"},
                    actual={"attempt": "missing"},
                ),
            )
            continue
        categories: set[str] = set()
        expected: dict[str, object] = {"kind": shot.expected_kind}
        actual: dict[str, object] = {
            "kind": shot.metrics.get("actual_kind"),
            "provider": shot.answered_by,
            "payload_valid": shot.metrics.get("payload_valid"),
        }
        if not shot.metrics.get("answered"):
            categories.add("provider_miss")
        elif not shot.metrics.get("payload_valid"):
            categories.add("unusable")
        if shot.kind == "verdict":
            outcome = str(shot.metrics.get("verdict_outcome"))
            if outcome != "correct":
                categories.add(outcome)
            if shot.expected_kind == "unit" and shot.metrics.get("actual_kind") == "text":
                categories.add("recovery")
            actual["verdict_outcome"] = outcome
            actual["recoverable"] = shot.metrics.get("recoverable")
        if shot.kind == "text":
            exact = (
                shot.metrics.get("expected_found") == shot.metrics.get("expected_total")
                and shot.metrics.get("expected_lookups_found")
                == shot.metrics.get("expected_lookups_total")
            )
            if not exact:
                categories.add("non_exact")
            expected["registered_surfaces"] = shot.expected_groups
            actual["registered_matches"] = shot.metrics.get("registered_unit_matches")
            actual["registered_misses"] = shot.metrics.get("registered_unit_misses")
            actual["merged_chips"] = shot.metrics.get("registered_merged_neighbor_chips")
        if shot.metrics.get("raw_sentence_issues"):
            categories.add("non_exact")
            actual["sentence_form_issues"] = shot.metrics["raw_sentence_issues"]
        if shot.metrics.get("forms_table_terms"):
            categories.add("forms_table_terms")
            actual["forms_table_terms"] = shot.metrics["forms_table_terms"]
        if shot.metrics.get("sense_labels"):
            categories.add("sense_label")
            actual["sense_labels"] = shot.metrics["sense_labels"]
            expected["sense_label"] = (
                "a short source-language cue telling the senses apart, which the reader "
                "meets beside the headword on a card answered by the translations: "
                "judge whether a kept one is any use to them"
            )
        if shot.kind == "context":
            categories.add("click")
            expected["surface"] = CLICK_BY_ID[shot.shot_id].label
            actual["success"] = click_success(shot)
            actual["context_exact"] = shot.metrics.get("context_example_exact")
            actual["surface_exact"] = shot.metrics.get("context_surface_exact")
        if shot.kind in {"attested", "bare", "cyrillic", "neighbour", "wordlist"}:
            # Every one of these is read, whatever it scored. The first thing this
            # review exists to catch is a coinage carded with a confident sense, and a
            # carded coinage scores nothing: it earns no category of its own, so a
            # packet built from categories alone cannot show the reviewer the class it
            # was called for.
            categories.add(shot.kind)
            actual["headword"] = shot.payload.get("word")
            # The production outcome, not the payload's: a coinage whose article would
            # have carded and was then withheld must not read as a coinage carded.
            actual["carded"] = bool(shot.metrics.get("meanings_valid")) and (
                shot.shot_id not in withheld
            )
            if shot.kind == "attested":
                case = ATTESTED_BY_ID[shot.shot_id]
                expected["attested"] = case.attested
                expected["class"] = "ordinary" if case.ordinary else "famous"
                judged = current.get(attestation_id(shot.shot_id))
                actual["standalone_refused"] = (
                    judgement_refused(judged) if judged is not None else None
                )
                if judged is not None and shot.metrics.get("payload_valid"):
                    actual["reaches_the_reader"] = shot.shot_id not in withheld
            if shot.kind == "neighbour":
                expected["neighbour"] = NEIGHBOUR_BY_ID[shot.shot_id].neighbour
                actual["neighbour_named_in_prose"] = shot.metrics.get(
                    "neighbour_named_in_prose",
                )
            if shot.kind == "wordlist":
                actual["chips"] = shot.metrics.get("wordlist_chips")
                actual["carded_as_unit"] = shot.metrics.get("wordlist_carded")
            if shot.kind == "cyrillic":
                expected["why_this_fixture"] = CYRILLIC_BY_ID[shot.shot_id].why
                expected["read_every_sentence"] = (
                    "the letter test cannot tell this source language from the target: "
                    "whether each example is really in it is the reviewer's to judge"
                )
                actual["examples_dropped_for_a_foreign_letter"] = shot.metrics.get(
                    "examples_with_foreign_letters",
                )
        if shot.kind in {"attestation", "correction"}:
            # The judge's own answer, so a reviewer can see it invent an attestation.
            # It carries no card block by design, so it is never an unusable answer.
            categories.discard("unusable")
            categories.add(shot.kind)
            judgement = parse_attestation(shot.text)
            actual["used"] = None if judgement is None else judgement.used
            actual["readable"] = judgement is not None
            actual.pop("payload_valid", None)
        if shot.kind == "typo":
            categories.add("typo")
            # Only where the pool's own answer settles it. An unusable payload steps up
            # to the paid model, which this arm does not call, so what the reader ends
            # up with is not this run's to say.
            if shot.metrics.get("payload_valid"):
                actual["reaches_the_reader"] = shot.shot_id not in withheld
            expected["word"] = shot.expected_suggestion
            expected["word_relation"] = "typo"
            expected["suggestion"] = ""
            actual["word"] = shot.payload.get("word")
            actual["word_relation"] = shot.payload.get("word_relation")
            actual["suggestion"] = shot.payload.get("suggestion")
            actual["success"] = shot.metrics.get("typo_success")
        if categories:
            items.append(_review_item(shot, categories, expected=expected, actual=actual))
    expected_ids = {shot.shot_id for shot in expected_rows}
    attempted = expected_ids & set(current)
    return {
        # The reviewer reads concrete items, and the numbers the screen already passed
        # are what tells them which of those items the screen was blind to.
        "screen": screen if screen is not None else {},
        "tier": tier,
        "prompt_status": (
            "pending_semantic_review" if attempted == expected_ids else "unmeasured"
        ),
        "semantic_review_required": True,
        "acceptance_instruction": (
            "A fresh agent must semantically review every concrete item and record "
            "the prompt-bound decision in a checked-in decision spec before acceptance."
        ),
        "items": items,
    }


def write_review_packet(
    out: Path,
    tier: str,
    expected_initial: list[Shot],
    current: dict[str, Shot],
    screen: dict[str, object] | None = None,
) -> Path:
    path = out / f"review-packet-{tier}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            review_packet(tier, expected_initial, current, screen),
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def report(out: Path, tier: str) -> None:
    assert_no_prompt_drift()
    attempts = read_attempts(out)
    if not attempts:
        raise SystemExit(f"no answers in {output_path(out)}")
    reverse = [row for row in attempts if row.kind in REVERSE_BENCH_KINDS]
    chips = [row for row in attempts if row.kind in {WHOLE_CHIP_KIND, WHOLE_CHIP_JUDGEMENT_KIND}]
    typed = [row for row in attempts if row.kind == TYPED_KIND]
    follow_ups = [row for row in attempts if row.kind == FOLLOW_UP_KIND]
    sentence_follow_ups = [row for row in attempts if row.kind == SENTENCE_FOLLOW_UP_KIND]
    deep_translations = [row for row in attempts if row.kind == DEEP_TRANSLATION_KIND]
    articles = [row for row in attempts if row.kind == ARTICLE_KIND]
    tiered = [
        row
        for row in attempts
        if row.kind not in REVERSE_BENCH_KINDS
        and row.kind not in WHOLE_TEXT_BENCH_KINDS
        and row.kind not in {*FOLLOW_UP_KINDS, ARTICLE_KIND, DEEP_TRANSLATION_KIND}
    ]
    failures = report_reverse(out, reverse) if reverse else []
    if follow_ups:
        report_follow_up(out, follow_ups)
    if sentence_follow_ups:
        report_follow_up(out, sentence_follow_ups, sentence=True)
    if deep_translations:
        report_deep_translation(out, deep_translations)
    if chips:
        report_whole_text(out, chips)
    if typed:
        report_typed(out, typed)
    if articles:
        report_articles(out, articles)
    if tiered:
        failures += report_tier(out, tier, tiered)
    if failures:
        raise SystemExit("benchmark failed — " + "; ".join(failures))


def report_tier(out: Path, tier: str, attempts: list[Shot]) -> list[str]:
    arms = read_arms(out, attempts)
    initial_jobs = initial_shots()
    canonical_jobs = {shot.shot_id: shot for shot in initial_jobs}
    print(f"{len(attempts)} recorded attempts across {len(arms)} prompt arms\n")
    for index, arm in enumerate(arms, start=1):
        report_arm(list(arm.values()), index, canonical_jobs)

    current = read(out, attempts)
    wanted_initial = initial_jobs_for_tier(tier)
    wanted_ids = {shot.shot_id for shot in wanted_initial}
    rows = [
        row
        for row in current.values()
        if row.shot_id in wanted_ids
        or row.shot_id in CLICK_IDS
        or row.shot_id.removeprefix("correction-") in wanted_ids
    ]
    current_initial = [row for row in rows if row.kind not in {"context", "correction"}]
    corrections = [row for row in rows if row.kind == "correction"]
    missing = wanted_ids - {
        row.shot_id for row in current_initial
    }
    text_rows = [row for row in current_initial if row.kind == "text"]
    actual_text_rows = [
        row for row in text_rows if row.metrics.get("actual_kind") == "text"
    ]
    vocab_rows = [row for row in rows if row.kind in {"bare", "context"}]
    context_rows = [row for row in rows if row.kind == "context"]
    verdict_rows = [row for row in current_initial if row.kind == "verdict"]
    required_morph = [row for row in vocab_rows if row.expects_morphology]
    counts = quality_counts(current_initial, context_rows, corrections)
    hard = deterministic_gates(current_initial, context_rows, tier, corrections)
    quality = quality_gates(counts, tier)
    canonical_total = len(canonical_ids_for_tier(tier))
    typo_total = len(typo_ids_for_tier(tier))
    attested_total = len(attested_ids_for_tier(tier))
    attestation_total = len(attestation_ids_for_tier(tier))
    neighbour_total = len(neighbour_ids_for_tier(tier))
    cyrillic_total = len(cyrillic_ids_for_tier(tier))
    initial_total = (
        canonical_total
        + typo_total
        + attested_total
        + attestation_total
        + neighbour_total
        + cyrillic_total
    )
    usable_min = {"smoke": 27, "confirmation": 73, "full": 142}[tier]

    print(f"AUTOMATED SCREEN — {tier.upper()} TIER")
    print("Fresh-agent semantic review of the concrete review packet is mandatory before acceptance.")
    print("Record the prompt-bound review decision in a checked-in decision spec.\n")
    print("CURRENT ATTEMPTS AND AVAILABILITY")
    print(f"  tier initial IDs              {len(current_initial)}/{initial_total}")
    print(
        "  provider answers              "
        f"{sum(bool(row.metrics.get('answered')) for row in current_initial)}"
        f"/{initial_total}",
    )
    print(
        "  parseable payloads            "
        f"{sum(bool(row.metrics.get('payload_valid')) for row in current_initial)}"
        f"/{initial_total}",
    )
    print(
        f"  usable canonical results      {counts['usable_initial']}"
        f"/{canonical_total}",
    )
    if missing:
        print("  missing current IDs           " + ", ".join(sorted(missing)))
    print()

    print("DETERMINISTIC CONTRACTS — ZERO TOLERANCE")
    for name, passed in hard.items():
        print(f"  {'PASS' if passed else 'FAIL':4}  {name}")
    print()

    print("MODEL QUALITY — AGGREGATE THRESHOLDS")
    quality_lines = (
        (
            "usable initial results",
            counts["usable_initial"],
            canonical_total,
            f">= {usable_min}",
        ),
        (
            "obvious hard verdict errors",
            counts["hard_verdict_errors"],
            counts["usable_verdicts"],
            "<= 10% of usable verdicts",
        ),
        (
            "known text reaches text branch",
            counts["text_branch"],
            sum(row.kind == "text" for row in wanted_initial),
            f">= {19 if tier == 'smoke' else MIN_TEXT_BRANCH}",
        ),
        (
            "bare units are cardable",
            counts["bare_cardable"],
            BARE_FIXTURES,
            f">= {MIN_BARE_CARDABLE}",
        ),
        (
            "registered units cardable",
            counts["cardable_units"],
            REGISTERED_UNITS,
            f">= {MIN_CARDABLE_UNITS}",
        ),
        (
            "successful click cases",
            counts["click_success"],
            CLICK_FIXTURES,
            f">= {MIN_CLICK_SUCCESS}",
        ),
        (
            "successful expression cases",
            counts["expression_success"],
            EXPRESSION_FIXTURES,
            f">= {MIN_EXPRESSION_SUCCESS}",
        ),
        (
            "a misspelling is never carded",
            counts["typo_carded_misspelling"],
            typo_total,
            "== 0",
        ),
        (
            "no correction is invented for an ordinary word",
            counts["neighbour_false_offers"],
            len(neighbour_ids_for_tier(tier)),
            "== 0",
        ),
        (
            "a selected unit is never answered as text",
            counts["unit_intent_wrong_branch"],
            len([
                row
                for row in current_initial
                if _unit_intent(row) and row.kind != "attestation"
            ]),
            "== 0",
        ),
        (
            "rare real wording still cards",
            counts["attested_kept"],
            sum(
                1
                for i in attested_ids_for_tier(tier)
                if ATTESTED_BY_ID[i].attested and not ATTESTED_BY_ID[i].ordinary
            ),
            f">= {2 if tier == 'smoke' else 3}",
        ),
        (
            "unused wording is refused",
            counts["unused_refused"],
            sum(1 for i in attested_ids_for_tier(tier) if not ATTESTED_BY_ID[i].attested),
            f">= {2 if tier == 'smoke' else 3}",
        ),
    )
    wordlist_total = len(wordlist_ids_for_tier(tier))
    if wordlist_total:
        print(
            f"  word list carded as a unit    {counts['wordlist_carded']}/{wordlist_total}"
            f"  ·  reader keeps chips {counts['wordlist_chipped']}/{wordlist_total}"
            "  (diagnostic, gates nothing)",
        )
    if cyrillic_total:
        print(
            "  a Cyrillic source language cards "
            f"{counts['cyrillic_cardable']}/{cyrillic_total}"
            "  ·  examples dropped for a letter it cannot spell "
            f"{counts['cyrillic_foreign_letter_examples']}"
            "  (diagnostic; the sentences themselves are the reviewer's to read)",
        )
    ordinary_total = sum(1 for i in attested_ids_for_tier(tier) if ATTESTED_BY_ID[i].ordinary)
    if ordinary_total:
        print(
            "  ordinary real wording still cards "
            f"{counts['ordinary_kept']}/{ordinary_total}  (diagnostic, gates nothing)",
        )
    if counts["tables_printed"]:
        print(
            "  forms tables naming a grammatical category "
            f"{counts['tables_naming_terms']}/{counts['tables_printed']}"
            "  (diagnostic, gates nothing)",
        )
    for name, numerator, denominator, threshold in quality_lines:
        passed = quality[name]
        print(
            f"  {'PASS' if passed else 'FAIL':4}  {name:<36} "
            f"{numerator}/{denominator}; {threshold}",
        )
    print()

    print("DIAGNOSTICS — NOT QUALITY GATES")
    labelled = [
        row
        for row in (*current_initial, *context_rows)
        if row.metrics.get("sense_labels") and usable_result(row)
    ]
    if labelled:
        offered = sum(int(row.metrics.get("sense_labels_offered", 0)) for row in labelled)
        kept = sum(int(row.metrics.get("sense_labels_kept", 0)) for row in labelled)
        print(
            f"  sense labels usable on a bare front {kept}/{offered}"
            f" over {len(labelled)} polysemous answers"
            "  (diagnostic; production empties the rest)",
        )
    words_total = sum(int(row.metrics.get("words_total", 0)) for row in actual_text_rows)
    words_covered = sum(
        int(row.metrics.get("words_covered", 0)) for row in actual_text_rows
    )
    function_total = sum(
        int(row.metrics.get("function_total", 0)) for row in actual_text_rows
    )
    function_covered = sum(
        int(row.metrics.get("function_covered", 0)) for row in actual_text_rows
    )
    expected_found = sum(int(row.metrics.get("expected_found", 0)) for row in text_rows)
    lookup_found = sum(
        int(row.metrics.get("expected_lookups_found", 0)) for row in text_rows
    )
    merged = [
        (row.shot_id, item)
        for row in actual_text_rows
        for item in row.metrics.get("registered_merged_neighbor_chips", [])
    ]
    print(f"  accepted-text source tokens   {words_covered}/{words_total}")
    print(f"  accepted-text function words  {function_covered}/{function_total}")
    print(f"  exact raw dictionary labels   {lookup_found}/{REGISTERED_UNITS}")
    print(f"  exact source boundaries       {expected_found}/{REGISTERED_UNITS}")
    print(f"  merged-neighbor chips         {len(merged)}")
    for shot_id, item in merged:
        print(f"    {shot_id}: {item['chip']} -> {', '.join(item['contains'])}")
    negatives = [
        row for row in actual_text_rows if row.shot_id in NO_COMBINATION_SHOTS
    ]
    print(f"  optional-chip controls empty  {ratio(negatives, 'negative_control_clean')}")
    print(f"  article/verdict agreement     {ratio([r for r in current_initial if usable_result(r)], 'article_matches')}")
    print(f"  strict article format         {ratio(current_initial, 'format_ok')}\n")

    print("VOCAB/CLICK DETAIL")
    print(f"  parseable unit payload        {ratio(vocab_rows, 'payload_valid')}")
    print(f"  every meaning cardable        {ratio(vocab_rows, 'meanings_valid')}")
    print(f"  four card fronts ready        {ratio(vocab_rows, 'four_cards_ready')}")
    print(f"  sense chips ready             {ratio(vocab_rows, 'sense_chips_ready')}")
    print(f"  usage present                 {ratio(vocab_rows, 'usage')}")
    print(f"  origin present                {ratio(vocab_rows, 'origin')}")
    # Where an origin is asked for unconditionally, the answers that have none supply
    # one anyway: a wolf-lupa story for Lupe, viel + leicht for a misspelling. These
    # are the fixtures with nothing to tell, so the share here is the invention rate.
    invented_risk = [
        row
        for row in current_initial
        if row.metrics.get("actual_kind") == "unit"
        and (
            row.kind == "typo"
            or (row.kind == "attested" and not ATTESTED_BY_ID[row.shot_id].attested)
        )
    ]
    print(f"    on coinages and misspellings {ratio(invented_risk, 'origin')}")
    print(f"  required morphology present   {ratio(required_morph, 'morphology')}")
    print(f"  clicked context is example 1  {ratio(context_rows, 'context_example_exact')}")
    print(f"  clicked surface exact         {ratio(context_rows, 'context_surface_exact')}")
    print(f"  click has no components       {ratio(context_rows, 'context_segments_empty')}\n")
    expression_rows = [row for row in vocab_rows if row.kind == "bare" and row.expression]
    print(f"  expression parts exact        {ratio(expression_rows, 'expression_parts_exact')}")
    print(f"  expression contexts exact     {ratio(expression_rows, 'expression_contexts_exact')}\n")

    print("REGISTERED UNITS")
    print(f"  cardable units                {counts['cardable_units']}/{REGISTERED_UNITS}")
    print(f"  distinct units found          {counts['registered_units']}/{REGISTERED_UNITS}")
    print(f"  measured spread across runs   {CARDABLE_UNITS_SPREAD[0]}-{CARDABLE_UNITS_SPREAD[1]}")
    print(f"  floor, at the spread's bottom {MIN_CARDABLE_UNITS}\n")

    typo_rows = [row for row in current_initial if row.kind == "typo"]
    print("TYPO DETAIL — diagnostics; the reader's outcome is gated above")
    print(f"  entry is about the right word {ratio(typo_rows, 'typo_word_exact')}")
    print(f"  headed by the mistyped word   {ratio(typo_rows, 'typo_heads_submission')}")
    print(f"  typo relation declared        {ratio(typo_rows, 'typo_relation_exact')}")
    print(f"  no redundant suggestion       {ratio(typo_rows, 'typo_suggestion_exact')}")
    print(f"  named as a typo and corrected {ratio(typo_rows, 'typo_success')}\n")

    neighbour_rows = [row for row in current_initial if row.kind == "neighbour"]
    wanted = [row for row in neighbour_rows if NEIGHBOUR_BY_ID[row.shot_id].neighbour]
    ordinary = [row for row in neighbour_rows if not NEIGHBOUR_BY_ID[row.shot_id].neighbour]
    print("NEAR-NEIGHBOUR DETAIL — what the dropped field cost the reader")
    print(f"  commoner word named in prose  {ratio(wanted, 'neighbour_named_in_prose')}")
    print(f"  article stayed on submission  {ratio(wanted, 'neighbour_kept_submission')}")
    print(f"  ordinary word left alone      "
          f"{sum(not row.metrics.get('neighbour_offered') for row in ordinary)}/{len(ordinary)}\n")

    print("SECOND JUDGEMENT — the correction put in place of a refused wording")
    print(f"  corrections asked about       {len(corrections)}")
    print(
        "  vouched for, so the note ships "
        f"{sum(not judgement_refused(row) for row in corrections)}/{len(corrections)}\n",
    )

    serbian = [row for row in current_initial if row.lang == "sr" and row.kind != "typo"]
    serbian_verdicts = [row for row in serbian if row.kind == "verdict"]
    print("SERBIAN SLICE — REPORT ONLY")
    serbian_total = sum(
        row.lang == "sr" and row.kind != "typo" for row in wanted_initial
    )
    print(f"  current attempts              {len(serbian)}/{serbian_total}")
    print(
        "  provider answers              "
        f"{sum(bool(row.metrics.get('answered')) for row in serbian)}/{serbian_total}",
    )
    print(
        f"  usable results                {sum(usable_result(row) for row in serbian)}"
        f"/{serbian_total}",
    )
    print(f"  exact verdicts                {ratio(serbian_verdicts, 'verdict_correct')}")
    print(f"  hard verdict errors           {ratio(serbian_verdicts, 'hard_verdict_error')}")
    print(f"  article format clean          {ratio(serbian, 'format_ok')}")

    answered = [row for row in rows if not row.error and row.t_total is not None]
    times = [row.t_total for row in answered if row.t_total is not None]
    if times:
        print(f"\nWHOLE-ANSWER LATENCY over {len(times)} answers")
        print(f"  p50 {percentile(times, 50):.1f}s  p90 {percentile(times, 90):.1f}s  "
              f"p95 {percentile(times, 95):.1f}s  max {max(times):.1f}s")
    starts = [row.t_first for row in answered if row.t_first is not None]
    if starts:
        print(f"  first delta p50 {percentile(starts, 50):.2f}s  "
              f"p90 {percentile(starts, 90):.2f}s  max {max(starts):.2f}s")
    replaced = [row for row in rows if row.replaced_from]
    print(f"  races replaced {len(replaced)}/{len(rows)}")
    for row in replaced:
        print(f"    {row.shot_id}: {row.replaced_from} -> {row.answered_by}")

    packet_path = write_review_packet(
        out,
        tier,
        wanted_initial,
        current,
        {"counts": counts, "deterministic_contracts": hard, "quality_thresholds": quality},
    )
    print(f"review packet: {packet_path}")
    print("AUTOMATED SCREEN ONLY — semantic acceptance is not auto-proven.")

    failed_hard = [name for name, passed in hard.items() if not passed]
    failed_quality = [name for name, passed in quality.items() if not passed]
    failures = []
    if failed_hard:
        failures.append("deterministic contracts: " + ", ".join(failed_hard))
    if failed_quality:
        failures.append("quality thresholds: " + ", ".join(failed_quality))
    return failures


def show(out: Path, shot_ids: list[str]) -> None:
    attempts = read_attempts(out)
    rows = {**read(out, attempts), **read_reverse(out, attempts)}
    for shot_id in shot_ids or sorted(rows):
        shot = rows.get(shot_id)
        if shot is None:
            continue
        print(f"\n=== {shot.shot_id} {shot.lang} {shot.source!r} ===")
        print(shot.text)
        print("\nMETRICS", json.dumps(shot.metrics, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=[
            "run",
            "run-clicks",
            "run-typed",
            "run-articles",
            "run-corrections",
            "run-reverse",
            "run-follow-up",
            "run-sentence-follow-up",
            "run-deep-translation",
            "report",
            "show",
        ],
    )
    parser.add_argument("--tier", choices=TIER_NAMES, default="smoke")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--pace", type=float, default=2.0)
    parser.add_argument("--wait", type=float, default=180.0)
    parser.add_argument("--shot", nargs="+", default=[])
    parser.add_argument("--out", default=str(Path(__file__).parent / ".bench-one-note"))
    parser.add_argument(
        "--paid",
        default="",
        help="paid catalog alias to measure instead of the free pool; spends real money",
    )
    args = parser.parse_args()
    out = Path(args.out)
    if args.action == "run":
        asyncio.run(run(args, out))
    elif args.action == "run-clicks":
        asyncio.run(run_clicks(args, out))
    elif args.action == "run-typed":
        asyncio.run(run_typed(args, out))
    elif args.action == "run-articles":
        asyncio.run(run_articles(args, out))
    elif args.action == "run-corrections":
        asyncio.run(run_corrections(args, out))
    elif args.action == "run-reverse":
        asyncio.run(run_reverse(args, out))
    elif args.action in {"run-follow-up", "run-sentence-follow-up"}:
        asyncio.run(run_follow_up(args, out))
    elif args.action == "run-deep-translation":
        asyncio.run(run_deep_translation(args, out))
    elif args.action == "report":
        report(out, args.tier)
    else:
        show(out, args.shot)


if __name__ == "__main__":
    main()
