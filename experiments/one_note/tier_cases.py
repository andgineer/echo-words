"""The fixtures of the three tiers, and what a right answer to each holds."""

from dataclasses import dataclass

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
TIER_NAMES = ("smoke", "confirmation", "full")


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
IMPERATIVE_CASES = {
    "imperative-de-waehl-capital": ("Wähl", "wählen"),
    "imperative-de-waehl": ("wähl", "wählen"),
    "imperative-de-waehle": ("Wähle", "wählen"),
    # https://www.duden.de/konjugation/holen lists both hol and hole.
    "imperative-de-hol": ("Hol", "holen"),
}
IMPERATIVE_CLICK = ClickCase(
    "click-de-auswaehlen", "text-de-auswaehlen", "Wähl aus", "combination",
)
CLICK_BY_ID = {case.shot_id: case for case in (*CLICK_CASES, IMPERATIVE_CLICK)}
CLICK_IDS = {case.shot_id for case in CLICK_CASES}


def clicks_for_tier(tier: str) -> list[ClickCase]:
    return [*CLICK_CASES, IMPERATIVE_CLICK] if tier == "full" else CLICK_CASES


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
    IMPERATIVE_CLICK.text_id: (("Wähl", "aus"),),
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
    IMPERATIVE_CLICK.text_id: ("auswählen",),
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
