"""Whole-text chips and typed submissions, asked on demand and outside every tier."""

from dataclasses import dataclass

from echo_words.wording import plain_unit, without_word_commas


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
