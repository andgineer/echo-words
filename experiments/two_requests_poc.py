"""Proof of concept: the card and the explanation asked as two short requests at once.

Today one request asks for the whole explanation first and the card JSON last. Here a
card request carries only the unit/text decision and the card rules, an explanation
request only the visible article, and both go to the free pool at the same moment, as
the app would send them. The baseline is not bought again: it is the recorded answers
of `experiments/.bench-citation-form-v2` for the same fixtures, scored by the bench.

Run:
    uv run python experiments/two_requests_poc.py render
    uv run python experiments/two_requests_poc.py check-baseline
    uv run python experiments/two_requests_poc.py run --resume --pace 2 --concurrency 1
    uv run python experiments/two_requests_poc.py report
"""

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import statistics
import sys
from collections import Counter
from dataclasses import asdict, dataclass, replace
from html import unescape
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(Path(__file__).parent))

from one_note.article_cases import ARTICLE_BY_ID  # noqa: E402
from one_note.fixtures import article_shots, initial_jobs_for_tier  # noqa: E402
from one_note.languages import LANGUAGES, TARGET_NAME  # noqa: E402
from one_note.metrics import format_ok, score  # noqa: E402
from one_note.recordings import read  # noqa: E402
from one_note.shots import (  # noqa: E402
    ARTICLE_KIND,
    WHOLE_CHIP_KIND,
    Shot,
    asks_for_unit,
    prompt_fingerprint,
    prompt_for,
)
from one_note.unit_metrics import rejection_reason  # noqa: E402
from backend_bench import Pacer, drain, load_keys, log  # noqa: E402
from echo_words.anki_notes import card_fields  # noqa: E402
from echo_words.card import ParsedText, ParsedUnit  # noqa: E402
from echo_words.llm_backend import POOL_FASTEST_OF  # noqa: E402
from echo_words.answer_parser import (  # noqa: E402
    CARD_DELIMITER,
    extract_answer,
    parse_submission_language,
)
from echo_words.prompt import (  # noqa: E402
    _ARTICLE_RULES,
    _BRANCH,
    _CONTEXT_RULE,
    _FORMAT_RULES,
    _LANGUAGE_FIELD,
    _NO_CONTEXT_RULE,
    _TEXT_ARTICLE,
    _quoted_code,
    build_prompt,
)
from llmbroker import AsyncBroker, StreamReplacementError  # noqa: E402

DEFAULT_OUT = Path(__file__).parent / ".bench-two-requests"
BASELINE = Path(__file__).parent / ".bench-citation-form-v2"
ANSWERS = "answers.jsonl"
PACKET = "review-packet-two-requests.json"
REQUESTS = ("card", "explanation")
WORKHORSE = "google-gemini-3.5-flash-lite"
SMOKE_KINDS = frozenset({"text", "bare", "typo", "neighbour", "cyrillic"})
FIRST_LINES_CHARS = 700

# One sentence, word for word in both prompts, so the heading and the card cite alike.
_CITATION_SENTENCE = (
    "The citation is the unit's dictionary form as a learner memorises it: where"
    " {source_lang} shows a noun's gender with an article word in front of it, a noun or"
    " noun phrase is cited with the singular definite article of its sense, and any other"
    " unit is cited as its dictionary form alone."
)

_CARD_INTRO = """Make one vocabulary card for a learner of {source_lang} whose own language is
{target_lang}.

{request}"""

_CARD_OUTPUT_SELECTED = """Answer with one line of JSON and nothing else, no Markdown or code fence, in
this shape; angle-bracketed values are placeholders:"""

_CARD_OUTPUT_OPEN = """Answer with one line of JSON and nothing else, no Markdown or code fence, in
ONE of these shapes; angle-bracketed values are placeholders:"""

_CARD_UNIT_JSON = (
    '{{{language_field}"kind": "unit", "word": "<word>", "word_relation": "<same, morphology'
    ' or typo>", "suggestion": "<correct spelling, or empty>", "meanings": [{{"citation":'
    ' "<citation>", "label": "<label, or empty>", "translations": ["<translation>"],'
    ' "examples": [{{"highlighted": "<sentence>", "translation": "<its {target_lang} translation>"}}]}}],'
    ' "segments": [{{"label": "<component dictionary form>", "surface": "<component as'
    ' submitted>", "why": "<short {target_lang} reason>"}}]{context_field}}}'
)

_CARD_TEXT_JSON = (
    '{{{language_field}"kind": "text", "combinations": [{{"label": "<dictionary form>",'
    ' "surface": "<the unit as the text spells it>", "why": "<short {target_lang} reason>"}}]}}'
)

_CARD_HEADWORD = (
    """word: the unit's dictionary form on its own, never with an article. An inflected
submission becomes its dictionary form, as Bäumen becomes Baum; a misspelled one its
correct spelling.

citation: """
    + _CITATION_SENTENCE
    + """ A noun used only in the plural
keeps its plural article, as las gafas. An adjective with its noun is a noun phrase and
takes the ending it has after that article: heißer Draht is der heiße Draht. A verb,
adjective, adverb, pronoun, formula or other set expression, even one opening with an
article-like word, is cited exactly as word reads. No plural, genitive or gender
abbreviation.

translations: 2-4 {target_lang} translations of the citation, not of the submitted form,
most frequent first: a singular citation has singular translations even when a plural
was submitted."""
)

_CARD_RELATION = """word_relation: typo when the submission is misspelled, with suggestion the correct
spelling; morphology when word is another form of a correctly spelled submission; same
when word is the submission. suggestion is otherwise empty.{language_rule}"""

_CARD_LANGUAGE = """

submission: what the reader typed. submission_language: the ISO 639-1 code of the language
the submission is written in, not of the card's word: "{source_code}" for any
{source_lang}, however rare, regional or misspelled, even typed without its own letters or
also meaning something elsewhere; {target_code} for {target_lang}; otherwise its own
code."""

_CARD_MEANINGS = """meanings: the senses needing different {target_lang} words, most common first. With
several, each label is a short {source_lang} word the headword keeps company with in that
sense (its object, subject or governed preposition), or else its field; never a synonym,
never {target_lang}, never a word of its own translations. One meaning has an empty
label.

examples: 1-2 per meaning. highlighted is a short everyday sentence entirely in
{source_lang} with <b> tags around all and only the unit, one span per separated piece;
never mark a subject, object or auxiliary, and leave at least one word unmarked.
{context_rule}"""

_CARD_SEGMENTS = """segments: for a multi-word set expression, every word-shaped component,
particles and prepositions included, in the forms submitted; never the whole
expression. Otherwise empty."""

_CARD_COMBINATIONS = """combinations: every clear multi-word lookup target in the text, even one filling
most of it: a separable or reflexive verb, governed combination, collocation or set
expression whose meaning does not follow from its words or whose pieces stand apart. Not
a single ordinary word, a tense, a negation or a current argument. No padding; empty
when nothing qualifies. label is its dictionary form; surface copies its pieces token
for token out of the text, in source order and spelling, with an ellipsis between pieces
that stand apart: label aufstehen, surface steht ... auf. Include every fixed piece
(particle, governed preposition, support verb); leave out negation and the current
subject, object or complement."""

_CARD_CHECK = """Check that the JSON is valid, every string in double quotes."""

_EXPLAIN_INTRO = """You are a language tutor. The request below concerns {source_lang}.

{request}

WRITE YOUR ENTIRE ANSWER IN {target_lang}. Explanations, translations, usage notes,
origin and reasons are in {target_lang}. Only the heading, quoted source text and
source-language examples stay in {source_lang}.
{source_hints}"""

_EXPLAIN_HEADING = (
    """1. Begin with the citation in <b> tags. """
    + _CITATION_SENTENCE
    + """ Head a suspected misspelling with the
   correction, never with the submitted spelling. Keep punctuation in the heading only
   where it is part of the unit itself, as the ! of Happy New Year! is.
2. Give the translations of the heading, not of the submitted form, most frequent in
   everyday speech first. Never name the part of speech. Put a register mark after the
   translation it qualifies.
"""
)
_EXPLAIN_REST = _ARTICLE_RULES[_ARTICLE_RULES.index("3. Forms") :]
_EXPLAIN_SELECTED = (
    "The learner selected this unit, so write a complete compact dictionary\n"
    "article about it, in this order:\n" + _EXPLAIN_HEADING + _EXPLAIN_REST
)
_EXPLAIN_BRANCH = (
    "For a unit, write a complete compact dictionary article in this order:\n"
    + _EXPLAIN_HEADING
    + _EXPLAIN_REST
)
_EXPLAIN_NO_CARD = "Write no JSON, no delimiter and no flashcard."

_CARD_SELECTED_PROMPT = "\n\n".join(
    (
        _CARD_INTRO,
        _CARD_OUTPUT_SELECTED,
        _CARD_UNIT_JSON,
        _CARD_HEADWORD,
        _CARD_RELATION,
        _CARD_MEANINGS,
        _CARD_SEGMENTS,
        _CARD_CHECK,
    ),
)
_CARD_OPEN_PROMPT = "\n\n".join(
    (
        _CARD_INTRO,
        _BRANCH,
        _CARD_OUTPUT_OPEN,
        _CARD_UNIT_JSON,
        "OR",
        _CARD_TEXT_JSON,
        _CARD_HEADWORD,
        _CARD_RELATION,
        _CARD_MEANINGS,
        _CARD_SEGMENTS,
        _CARD_COMBINATIONS,
        _CARD_CHECK,
    ),
)
_EXPLAIN_SELECTED_PROMPT = "\n\n".join(
    (_EXPLAIN_INTRO, _EXPLAIN_SELECTED, _FORMAT_RULES, _EXPLAIN_NO_CARD),
)
_EXPLAIN_OPEN_PROMPT = "\n\n".join(
    (
        _EXPLAIN_INTRO,
        _BRANCH,
        _EXPLAIN_BRANCH,
        _TEXT_ARTICLE,
        _FORMAT_RULES,
        _EXPLAIN_NO_CARD,
    ),
)


def _typed(shot: Shot) -> bool:
    # The same reading of "what the reader typed" as the bench's prompt_for; render
    # asserts both agree by rebuilding the baseline prompt from it.
    return shot.kind not in {"context", WHOLE_CHIP_KIND} and not (
        shot.kind == ARTICLE_KIND and shot.context
    )


def _request(shot: Shot, verb_unit: str, verb_open: str) -> str:
    if asks_for_unit(shot):
        line = f'{verb_unit}: "{shot.source}"'
        return f'{line}\nContext: "{shot.context}"' if shot.context else line
    return f'{verb_open}: "{shot.source}"'


def card_prompt(shot: Shot) -> str:
    language = LANGUAGES[shot.lang]
    typed = _typed(shot)
    template = _CARD_SELECTED_PROMPT if asks_for_unit(shot) else _CARD_OPEN_PROMPT
    return template.format(
        source_lang=language.name,
        target_lang=TARGET_NAME,
        request=_request(
            shot,
            "Make a card for this selected unit",
            "Make a card for this submission",
        ),
        context_field=(
            ', "context_sense": <zero-based index>,'
            ' "context_translation": "<target-language translation of the context>",'
            ' "context_surface": "<the unit\'s words as they stand in the context>"'
            if shot.context
            else ""
        ),
        context_rule=_CONTEXT_RULE if shot.context else _NO_CONTEXT_RULE,
        language_field=_LANGUAGE_FIELD if typed else "",
        language_rule=(
            _CARD_LANGUAGE.format(
                source_lang=language.name,
                source_code=language.code,
                target_lang=TARGET_NAME,
                target_code=_quoted_code(TARGET_NAME),
            )
            if typed
            else ""
        ),
    )


def explanation_prompt(shot: Shot) -> str:
    language = LANGUAGES[shot.lang]
    template = _EXPLAIN_SELECTED_PROMPT if asks_for_unit(shot) else _EXPLAIN_OPEN_PROMPT
    return template.format(
        source_lang=language.name,
        target_lang=TARGET_NAME,
        source_hints=language.prompt_hints or "",
        request=_request(shot, "Explain this selected unit", "Analyse this submitted text"),
    )


PROMPTS = {"card": card_prompt, "explanation": explanation_prompt}


def fingerprint(prompt: str) -> str:
    return hashlib.sha256(prompt.encode()).hexdigest()[:12]


def fixtures() -> list[Shot]:
    smoke = [shot for shot in initial_jobs_for_tier("smoke") if shot.kind in SMOKE_KINDS]
    return [*article_shots(), *smoke]


def assert_baseline_parameters() -> None:
    for shot in fixtures():
        rebuilt = build_prompt(
            LANGUAGES[shot.lang],
            shot.source,
            TARGET_NAME,
            context=shot.context,
            unit_intent=asks_for_unit(shot),
            typed=_typed(shot),
        )
        if rebuilt != prompt_for(shot):
            raise SystemExit(f"{shot.shot_id}: the split reads the request unlike the baseline")


def words(text: str) -> int:
    return len(text.split())


def render(out: Path) -> None:
    assert_baseline_parameters()
    out.mkdir(parents=True, exist_ok=True)
    by_id = {shot.shot_id: shot for shot in fixtures()}
    shown = ("article-de-kindern", "text-de-0")
    lines = []
    for shot_id in shown:
        shot = by_id[shot_id]
        baseline = prompt_for(shot)
        card, explanation = card_prompt(shot), explanation_prompt(shot)
        (out / f"prompt-{shot_id}-card.txt").write_text(card + "\n", encoding="utf-8")
        (out / f"prompt-{shot_id}-explanation.txt").write_text(explanation + "\n", encoding="utf-8")
        (out / f"prompt-{shot_id}-baseline.txt").write_text(baseline + "\n", encoding="utf-8")
        lines.append(
            f"{shot_id} ({shot.source!r}, "
            f"{'selected-unit' if asks_for_unit(shot) else 'open'} prompt): "
            f"baseline {words(baseline)} words, card {words(card)} "
            f"({words(card) / words(baseline):.0%}), explanation {words(explanation)} "
            f"({words(explanation) / words(baseline):.0%})",
        )
    counts = Counter(asks_for_unit(shot) for shot in by_id.values())
    lines.append(
        f"fixtures: {len(by_id)} ({counts[True]} on the selected-unit prompt, "
        f"{counts[False]} on the open prompt)",
    )
    (out / "prompt-word-counts.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def check_baseline(baseline: Path) -> list[str]:
    recorded: dict[str, set[str]] = {}
    for line in (baseline / ANSWERS).read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            recorded.setdefault(row["shot_id"], set()).add(row["prompt_hash"])
    stale = []
    for shot in fixtures():
        current = prompt_fingerprint(shot)
        if current not in recorded.get(shot.shot_id, set()):
            stale.append(f"{shot.shot_id}: now {current}, recorded {sorted(recorded.get(shot.shot_id, ()))}")
    return stale


@dataclass
class Call:
    shot_id: str
    request: str
    prompt_hash: str
    answered_by: str | None = None
    replaced_from: str | None = None
    t_first: float | None = None
    t_total: float | None = None
    error: str | None = None
    text: str = ""


def read_calls(out: Path) -> list[Call]:
    path = out / ANSWERS
    if not path.exists():
        return []
    return [
        Call(**json.loads(line))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def append(out: Path, call: Call) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with (out / ANSWERS).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(asdict(call), ensure_ascii=False) + "\n")


def complete(call: Call, shot: Shot) -> bool:
    if call.error or not call.text.strip():
        return False
    if call.request == "explanation":
        return True
    return parse_card(shot, call.text) is not None


def parse_card(shot: Shot, text: str):
    return extract_answer(
        f"{CARD_DELIMITER}\n{text}",
        shot.source,
        LANGUAGES[shot.lang],
        unit_intent=asks_for_unit(shot),
        context=shot.context,
        target=TARGET_NAME,
    )


def current_calls(out: Path) -> dict[tuple[str, str], Call]:
    """The first complete answer to each request as it is worded now, else the last one."""
    by_id = {shot.shot_id: shot for shot in fixtures()}
    chosen: dict[tuple[str, str], Call] = {}
    for call in read_calls(out):
        shot = by_id.get(call.shot_id)
        if shot is None or call.prompt_hash != fingerprint(PROMPTS[call.request](shot)):
            continue
        key = (call.shot_id, call.request)
        held = chosen.get(key)
        if held is None or not complete(held, shot):
            chosen[key] = call
    return chosen


async def ask(broker: AsyncBroker, args, shot: Shot, request: str) -> Call:
    prompt = PROMPTS[request](shot)
    call = Call(shot.shot_id, request, fingerprint(prompt))
    try:
        handle = broker.stream(
            prompt,
            operation=f"two-requests-{request}-{shot.lang}",
            wait=args.wait,
            fastest_of=POOL_FASTEST_OF,
        )
        try:
            await drain(handle, call)
        except StreamReplacementError as exc:
            # As the app does: the drained deltas were provisional, the winner is read.
            call.replaced_from = exc.streamed_llm_name
            call.text = exc.replacement.text
        finally:
            call.answered_by = handle.llm_name
            await handle.aclose()
    except Exception as exc:  # noqa: BLE001 - provider failure is benchmark data
        call.error = f"{type(exc).__name__}: {exc}"
    return call


async def run(args, out: Path) -> None:
    assert_baseline_parameters()
    os.environ.update(load_keys())
    held = current_calls(out) if args.resume else {}
    shots = fixtures()
    if args.shot:
        shots = [shot for shot in shots if shot.shot_id in set(args.shot)]
    todo = [
        (shot, [r for r in REQUESTS if not (args.resume and _done(held, shot, r))])
        for shot in shots
    ]
    todo = [(shot, requests) for shot, requests in todo if requests]
    log(f"two requests: {len(todo)} fixtures, {sum(len(r) for _, r in todo)} calls")
    broker = AsyncBroker(home=out / "llmbroker")
    gate = asyncio.Semaphore(args.concurrency)
    pacer = Pacer(args.pace)

    async def one(shot: Shot, requests: list[str]) -> None:
        await pacer.wait()
        async with gate:
            calls = await asyncio.gather(*(ask(broker, args, shot, r) for r in requests))
        for call in calls:
            append(out, call)
            log(
                f"{shot.shot_id} {call.request}: {call.answered_by or '?'} "
                f"first {call.t_first}s end {call.t_total}s {call.error or ''}",
            )

    try:
        await asyncio.gather(*(one(shot, requests) for shot, requests in todo))
    finally:
        await broker.aclose()


def _done(held: dict[tuple[str, str], Call], shot: Shot, request: str) -> bool:
    call = held.get((shot.shot_id, request))
    return call is not None and complete(call, shot)


# -- scoring -------------------------------------------------------------------------


def scored(shot: Shot, explanation: str, card_json: str | None) -> Shot:
    """The pair read as the bench reads one answer: the article, then the card block."""
    text = explanation if card_json is None else f"{explanation}\n{CARD_DELIMITER}\n{card_json}"
    return score(replace(shot, text=text))


def _plain(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]*>", "", html)).split())


def heading(explanation: str) -> str | None:
    match = re.match(r"<b>([^<]+)</b>", explanation.strip())
    return _plain(match.group(1)) if match else None


def _fold(value: str) -> str:
    return " ".join(value.casefold().replace("’", "'").split()).strip(" .,;:!?…")


def parsed_of(row: Shot):
    parsed = extract_answer(
        row.text,
        row.source,
        LANGUAGES[row.lang],
        unit_intent=asks_for_unit(row),
        context=row.context,
        target=TARGET_NAME,
    )
    if parsed is None and row.metrics.get("unit_intent_wrong_branch"):
        return extract_answer(row.text, row.source, LANGUAGES[row.lang], context=row.context)
    return parsed


def card_view(row: Shot) -> dict[str, object]:
    parsed = parsed_of(row)
    if isinstance(parsed, ParsedText):
        return {
            "kind": "text",
            "combinations": [
                segment.label for segment in parsed.segments if len(segment.label.split()) > 1
            ],
        }
    if not isinstance(parsed, ParsedUnit):
        return {"kind": None, "rejection": rejection_reason(row)}
    note = parsed.note
    view: dict[str, object] = {
        "kind": "unit",
        "card_word": unescape(card_fields(note)["Word"]),
        "headword": note.word,
        "word_relation": parsed.word_relation,
        "suggestion": parsed.suggestion or "",
        "citations": [meaning.citation or note.word for meaning in note.meanings],
        "translations": [meaning.translations for meaning in note.meanings],
        "labels": [meaning.label for meaning in note.meanings],
        "examples": [
            [example.highlighted for example in meaning.examples] for meaning in note.meanings
        ],
        "segments": [segment.label for segment in parsed.segments],
    }
    if _typed(row):
        view["submission_language"] = parse_submission_language(
            row.text,
            LANGUAGES[row.lang],
            TARGET_NAME,
        )
    return view


def agreement(explanation: str, card: dict[str, object]) -> str:
    """Whether the visible article and the card speak of the same thing."""
    title = heading(explanation)
    shown = "unit" if title is not None else "text"
    if card["kind"] is None:
        return "card unparsed"
    if shown != card["kind"]:
        return f"decision differs: explanation {shown}, card {card['kind']}"
    if shown == "text":
        return "agree"
    if _fold(title) == _fold(str(card["card_word"])) or _fold(title) in {
        _fold(str(c)) for c in card["citations"]
    }:
        return "agree"
    word = _fold(str(card["headword"]))
    folded = _fold(title)
    if folded == word or folded.endswith(" " + word) or folded.endswith("'" + word):
        return f"same word, citation differs: heading {title!r}, card {card['card_word']!r}"
    return f"unit differs: heading {title!r}, card {card['card_word']!r}"


def disagrees(verdict: str) -> bool:
    return verdict.startswith(("decision differs", "unit differs"))


DIFF_FIELDS = (
    "kind",
    "card_word",
    "headword",
    "word_relation",
    "suggestion",
    "submission_language",
    "citations",
    "translations",
    "labels",
    "examples",
    "combinations",
)


def first_lines(explanation: str) -> str:
    text = explanation.strip()
    return text if len(text) <= FIRST_LINES_CHARS else text[:FIRST_LINES_CHARS] + " …"


def _median(values: list[float]) -> str:
    return f"{statistics.median(values):.2f}s" if values else "-"


def _worst(values: list[float]) -> str:
    return f"{max(values):.2f}s" if values else "-"


def report(out: Path, baseline_dir: Path) -> None:  # noqa: C901, PLR0912, PLR0915 - one report.
    logging.getLogger("echo_words.answer_parser").setLevel(logging.ERROR)
    shots = fixtures()
    baseline = read(baseline_dir)
    calls = current_calls(out)
    attempts = read_calls(out)
    lines: list[str] = []
    say = lines.append

    say("TWO SHORT REQUESTS — PROOF OF CONCEPT, automated screen")
    say("A fresh-agent semantic review of the packet is required before any reading of it.")
    say("")
    stale = check_baseline(baseline_dir)
    say(f"BASELINE {baseline_dir.name}: prompt hashes unchanged for "
        f"{len(shots) - len(stale)}/{len(shots)} fixtures")
    lines.extend(f"  stale: {item}" for item in stale)
    say("")

    say("AVAILABILITY")
    for request in REQUESTS:
        mine = [c for c in attempts if c.request == request]
        tally = Counter(c.answered_by or "none" for c in mine if c.text and not c.error)
        errors = Counter((c.error or "")[:60] for c in mine if c.error)
        held = sum(1 for s in shots if (s.shot_id, request) in calls and calls[(s.shot_id, request)].text)
        say(f"  {request:12} answered {held}/{len(shots)}, attempts {len(mine)}; by "
            + ", ".join(f"{m} {n}" for m, n in tally.most_common()))
        lines.extend(f"    error x{n}: {e}" for e, n in errors.most_common())
    base_tally = Counter(baseline[s.shot_id].answered_by or "none" for s in shots if s.shot_id in baseline)
    say("  baseline     by " + ", ".join(f"{m} {n}" for m, n in base_tally.most_common()))
    say("")

    rows = []
    for shot in shots:
        card_call = calls.get((shot.shot_id, "card"))
        expl_call = calls.get((shot.shot_id, "explanation"))
        base = baseline.get(shot.shot_id)
        if card_call is None or expl_call is None or base is None:
            rows.append((shot, None, None, None, None, None))
            continue
        split = scored(shot, expl_call.text, card_call.text)
        base_analysis, _, _ = base.text.partition(CARD_DELIMITER)
        rows.append((shot, base, split, card_call, expl_call, base_analysis.strip()))
    ready = [r for r in rows if r[1] is not None]
    say(f"FIXTURES compared: {len(ready)}/{len(shots)}")
    say("")

    articles = [r for r in ready if r[0].kind == ARTICLE_KIND]
    say("ARTICLES (cards as the live app renders them)")
    for name, pick in (("baseline", 1), ("split", 2)):
        nouns = [r for r in articles if ARTICLE_BY_ID[r[0].shot_id].noun]
        controls = [r for r in articles if not ARTICLE_BY_ID[r[0].shot_id].noun]
        noun_ok = sum(bool(r[pick].metrics.get("carded_as_expected")) for r in nouns)
        ctrl_ok = sum(bool(r[pick].metrics.get("carded_as_expected")) for r in controls)
        added = sum(bool(r[pick].metrics.get("citation_added")) for r in controls)
        refused = sum(r[pick].metrics.get("card_word") is None for r in articles)
        say(f"  {name:9} nouns in expected citation {noun_ok}/{len(nouns)}, controls as typed "
            f"{ctrl_ok}/{len(controls)}, added to a control {added}, refused {refused}")
    for shot, base, split, *_ in articles:
        case = ARTICLE_BY_ID[shot.shot_id]
        b_word, s_word = base.metrics.get("card_word"), split.metrics.get("card_word")
        mark = lambda row: "ok " if row.metrics.get("carded_as_expected") else "BAD"  # noqa: E731
        say(f"  {shot.shot_id:30} expected {case.carded!r:24} base {mark(base)} {b_word!r:26} "
            f"split {mark(split)} {s_word!r}")
        say(f"  {'':30} translations base {base.metrics.get('card_translations')} "
            f"split {split.metrics.get('card_translations')}")
    say("")

    say("UNIT/TEXT DECISION against the fixture's expected kind")
    for name, pick in (("baseline", 1), ("split", 2)):
        judged = [r for r in ready if r[0].expected_kind]
        ok = sum(r[pick].metrics.get("actual_kind") == r[0].expected_kind for r in judged)
        wrong = [r[0].shot_id for r in judged if r[pick].metrics.get("actual_kind") != r[0].expected_kind]
        say(f"  {name:9} {ok}/{len(judged)}" + (f"; off: {', '.join(wrong)}" if wrong else ""))
    say("")

    say("PARSE FAILURES per request")
    card_fail = [r[0].shot_id for r in ready if parse_card(r[0], r[3].text) is None]
    expl_empty = [r[0].shot_id for r in ready if not r[4].text.strip()]
    expl_format = [r[0].shot_id for r in ready if r[4].text.strip() and not format_ok(r[4].text)]
    expl_json = [r[0].shot_id for r in ready if CARD_DELIMITER in r[4].text or '"kind"' in r[4].text]
    base_fail = [r[0].shot_id for r in ready if not r[1].metrics.get("payload_valid")]
    base_format = [r[0].shot_id for r in ready if not r[1].metrics.get("format_ok")]
    say(f"  split card refused by the parser        {len(card_fail)}  {', '.join(card_fail)}")
    for shot, _b, _s, card_call, *_ in ready:
        if shot.shot_id in card_fail:
            say(f"    {shot.shot_id}: {rejection_reason(replace(shot, text=CARD_DELIMITER + chr(10) + card_call.text))}")
    by_id = {shot.shot_id: shot for shot in shots}
    # Resume re-asks a refused card, so the held answer hides a refusal the app would show.
    for call in attempts:
        shot = by_id.get(call.shot_id)
        if call.request == "card" and call.text and shot and parse_card(shot, call.text) is None:
            reason = rejection_reason(replace(shot, text=CARD_DELIMITER + "\n" + call.text))
            say(f"  split card refused on an earlier attempt, re-asked: {call.shot_id}: {reason}")
    say(f"  split explanation empty                 {len(expl_empty)}  {', '.join(expl_empty)}")
    say(f"  split explanation format violations     {len(expl_format)}  {', '.join(expl_format)}")
    say(f"  split explanation carrying JSON/card    {len(expl_json)}  {', '.join(expl_json)}")
    say(f"  baseline card refused by the parser     {len(base_fail)}  {', '.join(base_fail)}")
    say(f"  baseline article format violations      {len(base_format)}  {', '.join(base_format)}")
    say("")

    say("AGREEMENT between the explanation's heading and the card")
    split_verdicts = {r[0].shot_id: agreement(r[4].text, card_view(r[2])) for r in ready}
    base_verdicts = {r[0].shot_id: agreement(r[5], card_view(r[1])) for r in ready}
    for name, verdicts in (("baseline", base_verdicts), ("split", split_verdicts)):
        counted = Counter(v.split(":")[0] for v in verdicts.values())
        say(f"  {name:9} disagreements {sum(disagrees(v) for v in verdicts.values())}; "
            + ", ".join(f"{k} {n}" for k, n in counted.most_common()))
    for shot_id, verdict in split_verdicts.items():
        if verdict != "agree":
            say(f"  split    {shot_id}: {verdict}")
    for shot_id, verdict in base_verdicts.items():
        if verdict != "agree":
            say(f"  baseline {shot_id}: {verdict}")
    say("")

    say("SPEED (seconds; the baseline is one answer, the split two calls started together)")
    b_first = [r[1].t_first for r in ready if r[1].t_first is not None]
    b_end = [r[1].t_total for r in ready if r[1].t_total is not None]
    e_first = [r[4].t_first for r in ready if r[4].t_first is not None]
    e_end = [r[4].t_total for r in ready if r[4].t_total is not None]
    c_end = [r[3].t_total for r in ready if r[3].t_total is not None]
    say(f"  baseline first token                    median {_median(b_first)} worst {_worst(b_first)}")
    say(f"  split explanation first token           median {_median(e_first)} worst {_worst(e_first)}")
    say(f"  baseline end of the whole answer        median {_median(b_end)} worst {_worst(b_end)}")
    say(f"  split card request end                  median {_median(c_end)} worst {_worst(c_end)}")
    say(f"  split explanation end                   median {_median(e_end)} worst {_worst(e_end)}")
    replaced = sum(bool(r[3].replaced_from) + bool(r[4].replaced_from) for r in ready)
    say(f"  split calls whose stream was replaced   {replaced}")
    say(f"  explanation chars median: baseline {statistics.median([len(r[5]) for r in ready]):.0f}, "
        f"split {statistics.median([len(r[4].text) for r in ready]):.0f}")
    say("")

    say("FIELD DIFFS against the baseline card, per fixture")
    changed = Counter()
    packet_items = []
    for shot, base, split, card_call, expl_call, base_analysis in ready:
        b_view, s_view = card_view(base), card_view(split)
        diffs = {
            key: {"baseline": b_view.get(key), "split": s_view.get(key)}
            for key in DIFF_FIELDS
            if b_view.get(key) != s_view.get(key)
        }
        changed.update(list(diffs))
        say(f"  {shot.shot_id} ({shot.source!r}): "
            + ("identical" if not diffs else ", ".join(diffs)))
        for key, pair in diffs.items():
            say(f"      {key}: {json.dumps(pair['baseline'], ensure_ascii=False)}")
            say(f"      {' ' * len(key)}  -> {json.dumps(pair['split'], ensure_ascii=False)}")
        packet_items.append(
            {
                "shot_id": shot.shot_id,
                "kind": shot.kind,
                "language": shot.lang,
                "submitted": shot.source,
                "context": shot.context,
                "prompt": "selected unit" if asks_for_unit(shot) else "open",
                "expected_kind": shot.expected_kind,
                "expected_card": ARTICLE_BY_ID[shot.shot_id].carded
                if shot.kind == ARTICLE_KIND
                else None,
                "requirement": ARTICLE_BY_ID[shot.shot_id].requirement
                if shot.kind == ARTICLE_KIND
                else None,
                "baseline": {
                    "answered_by": base.answered_by,
                    "card": b_view,
                    "explanation_heading": heading(base_analysis),
                    "explanation_first_lines": first_lines(base_analysis),
                    "agreement": base_verdicts[shot.shot_id],
                },
                "split": {
                    "card_answered_by": card_call.answered_by,
                    "explanation_answered_by": expl_call.answered_by,
                    "card": s_view,
                    "explanation_heading": heading(expl_call.text),
                    "explanation_first_lines": first_lines(expl_call.text),
                    "agreement": split_verdicts[shot.shot_id],
                },
                "differences": list(diffs),
            },
        )
    say("")
    say("  fields that differ, fixtures: " + ", ".join(f"{k} {n}" for k, n in changed.most_common()))
    missing = [r[0].shot_id for r in rows if r[1] is None]
    if missing:
        say(f"  not compared (no answer yet or no baseline): {', '.join(missing)}")

    (out / "report.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    packet = {
        "about": "Baseline: one request (recorded in .bench-citation-form-v2). Split: a card "
        "request and an explanation request asked at once. Read every item semantically.",
        "items": packet_items,
    }
    (out / PACKET).write_text(json.dumps(packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["render", "check-baseline", "run", "report"])
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--pace", type=float, default=2.0)
    parser.add_argument("--wait", type=float, default=180.0)
    parser.add_argument("--shot", nargs="+", default=[])
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--baseline", default=str(BASELINE))
    args = parser.parse_args()
    out = Path(args.out)
    if args.action == "render":
        render(out)
    elif args.action == "check-baseline":
        stale = check_baseline(Path(args.baseline))
        print(f"{len(fixtures()) - len(stale)}/{len(fixtures())} fixtures hash as recorded")
        print("\n".join(stale))
    elif args.action == "run":
        asyncio.run(run(args, out))
    else:
        report(out, Path(args.baseline))


if __name__ == "__main__":
    main()
