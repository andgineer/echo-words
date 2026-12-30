"""When an otherwise refused article has an independently documented inflection."""

from dataclasses import dataclass

from echo_words.card import ParsedAnswer, ParsedUnit
from echo_words.definitions import Evidence
from echo_words.dictionary import Dictionary
from echo_words.jobs import Job


@dataclass(frozen=True)
class MorphologyCheck:
    lemma: str
    evidence: Evidence

    @property
    def confirmed(self) -> bool:
        return self.evidence.links_to(self.lemma)


async def check_refused_morphology(
    job: Job, parsed: ParsedAnswer | None, dictionary: Dictionary
) -> MorphologyCheck | None:
    # Only German has explicit form definitions the dictionary reader can interpret.
    if not (
        job.kind == "submit"
        and job.typed
        and job.intent == "unit"
        and job.reverse is None
        and job.language.code == "de"
        and job.asked.isalpha()
        and isinstance(parsed, ParsedUnit)
        and parsed.word_relation == "morphology"
    ):
        return None
    reading = await dictionary.lookup(job.asked, job.language)
    return MorphologyCheck(parsed.note.word, reading.submitted)
