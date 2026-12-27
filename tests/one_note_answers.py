"""Model answers and shots the bench tests share."""

import json
from pathlib import Path

from one_note.fixtures import article_shots, typed_verdict_shots
from one_note.shots import Shot


def verdict_shot(shot_id: str, *, expected_kind: str = "text") -> Shot:
    return Shot(
        shot_id=shot_id,
        kind="verdict",
        lang="en",
        source="I have no idea",
        expected_kind=expected_kind,
    )


def text_answer() -> str:
    return 'translation===CARD==={"kind":"text","combinations":[]}'


def unit_answer(source: str) -> str:
    payload = {
        "kind": "unit",
        "word": source,
        "word_relation": "morphology",
        "suggestion": "",
        "meanings": [
            {
                "label": "",
                "translations": ["перевод"],
                "examples": [
                    {
                        "text": f"Example with {source}.",
                        "translation": "Пример.",
                        "highlighted": f"Example with <b>{source}</b>.",
                        "gapped": "Example with ___.",
                    },
                ],
            },
        ],
        "segments": [],
    }
    return "analysis===CARD===" + json.dumps(payload, ensure_ascii=False)


def neighbour_answer(shot, *, relation, suggestion):
    payload = json.loads(unit_answer(shot.source).split("===CARD===", 1)[1])
    payload["word_relation"] = relation
    payload["suggestion"] = suggestion
    return "analysis===CARD===" + json.dumps(payload)


RECORDED_TYPED = json.loads(
    (Path(__file__).parent / "data" / "typed_verdicts_recorded.json").read_text(encoding="utf-8"),
)


HAPPY_BIRTHDAY = next(
    answer
    for answer in json.loads(
        (Path(__file__).parent / "data" / "headword_punctuation_recorded.json").read_text(
            encoding="utf-8",
        ),
    )["answers"]
    if answer["shot_id"] == "formula-en-happy-birthday"
)


def completed_answer(recorded: dict) -> str:
    return recorded["answer"]


def typed_shot(shot_id: str) -> Shot:
    return next(shot for shot in typed_verdict_shots() if shot.shot_id == shot_id)


RECORDED_INNER_COMMA = json.loads(
    (Path(__file__).parent / "data" / "inner_comma_recorded.json").read_text(encoding="utf-8"),
)


def article_shot(shot_id: str) -> Shot:
    return next(shot for shot in article_shots() if shot.shot_id == shot_id)


def noun_answer(word: str, claims: dict, highlighted: str, **fields) -> str:
    payload = {
        "kind": "unit",
        "word": word,
        "word_relation": "same",
        "suggestion": "",
        "meanings": [
            {
                "label": "",
                "translations": ["перевод"],
                "examples": [{"highlighted": highlighted, "translation": "Перевод."}],
                **claims,
            },
        ],
        "segments": [],
        **fields,
    }
    return f"<b>{word}</b>\n===CARD===\n{json.dumps(payload, ensure_ascii=False)}"
