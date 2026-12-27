"""Nouns to card in the form a learners' dictionary cites, and the controls beside them."""

import re
from dataclasses import dataclass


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
