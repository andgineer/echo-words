"""Follow-up questions and deeper translations, with the recorded entries they are asked about."""

import json
from dataclasses import dataclass
from pathlib import Path

from echo_words.answer_parser import extract_answer
from echo_words.answer_reading import visible_analysis
from echo_words.card import ParsedText
from echo_words.sanitizer import sanitize_html

from one_note.languages import LANGUAGES, TARGET_NAME

FOLLOW_UP_ITEMS = Path(__file__).parent.parent / "follow_up_items.json"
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
SENTENCE_ITEMS = Path(__file__).parent.parent / "sentence_detail_items.json"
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
