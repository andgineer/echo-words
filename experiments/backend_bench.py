"""M0 backend spike — which LLM backend each source language needs.

Measures the two backend kinds echo-words ships (spec/decision-llm-backend.md):
the free llmbroker pool and the paid direct client, over a fixed item set per
source language, with the production prompt.

Outside the package and outside CI: it deliberately calls real models, and the
paid phase spends real money.

Phases:
    pool   route through ``AsyncBroker.stream`` — the shipped llmbroker path;
           records which pooled model actually answered
    free   each free-tier model on its own, to get per-model numbers the pool
           hides behind its routing
    paid   each paid alias through ``broker.direct(alias)`` — the shipped api path
    judge  LLM-judge pre-filter over recorded runs (never the final word)
    report aggregate everything recorded so far
    review emit a markdown file for the human pass

Keys are read from ``.deploy/.env`` (falling back to the real environment), and
llmbroker keeps its state under the output directory, not in the user's cache.

Run:
    uv run --no-project --python 3.12 --with "llmbroker>=1.5.2" \\
        python experiments/backend_bench.py pool --lang en de sr
    uv run --no-project --python 3.12 --with "llmbroker>=1.5.2" \\
        python experiments/backend_bench.py free --lang sr --limit 20
    uv run --no-project --python 3.12 --with "llmbroker>=1.5.2" \\
        python experiments/backend_bench.py paid --alias sonnet flash --lang sr
    uv run --no-project --python 3.12 --with "llmbroker>=1.5.2" \\
        python experiments/backend_bench.py judge --judge gpt
    uv run --no-project --python 3.12 --with "llmbroker>=1.5.2" \\
        python experiments/backend_bench.py report
"""

import argparse
import asyncio
import functools
import json
import os
import re
import statistics
import sys
import time
import tomllib
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import llmbroker  # noqa: E402
from bench_items import COLLOCATIONS, ITEMS, SENTENCES  # noqa: E402
from llmbroker import AsyncBroker  # noqa: E402
from llmbroker.direct import AsyncDirectClient  # noqa: E402
from llmbroker.standalone.registry import config_from_entry  # noqa: E402
from llmbroker.standalone.secrets import parse_env_file  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
PROMPT_SOURCE = REPO / "src" / "echo_words" / "prompt.py"
ENV_FILE = REPO / ".deploy" / ".env"
PRESETS = Path(llmbroker.__file__).parent / "presets"

CARD_DELIM = "===CARD==="
MAX_ANALYSIS = 3500
MAX_MEANINGS = 3
MAX_SEGMENTS = 5
ALLOWED_TAGS = {"b", "i"}
# Shapes whose items are running text and take the sentence prompt, not the card one.
SENTENCE_SHAPES = {"sentence"}
# languages.py, ported: a segment label is LLM output that one tap turns into a
# canonical word, so it is held to the same rule as typed input or it is dropped.
SCRIPTS = {"en": {"latin"}, "de": {"latin"}, "sr": {"latin", "cyrillic"}}
EXTRA_WORD_CHARS = frozenset(" -\u2019'")
MAX_WORD_LENGTH = 50
# Target language: the code, the display name filling the prompt slot, and the
# function words that decide whether an answer actually came back in it.
TARGETS = {
    "ru": ("Russian", {"и", "в", "не", "на", "с", "что", "как", "или", "для", "это"}),
    "de": ("German", {"der", "die", "das", "und", "nicht", "ein", "eine", "mit", "wird"}),
    "en": ("English", {"the", "and", "of", "to", "is", "a", "in", "for", "with", "not"}),
}
TARGET = "ru"
PROMPT_FILE = ""
SENTENCE_PROMPT_FILE = str(Path(__file__).parent / "prompts" / "sentence-v1.txt")
AS_SENTENCE = False
# The functional description's whole-answer budget; past it the answer is late, not lost.
SLOW_ANSWER = 30.0

# Display names and prompt hints exactly as the shipped languages.toml carries them
# (languages.example.toml).
LANGS = {
    "en": ("English", ""),
    "de": ("Deutsch", ""),
    "sr": ("Српски", "for nouns give gender and plural, for verbs give aspect"),
}


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


@functools.cache
def load_template(kind: str = "vocab") -> str:
    """The production prompt, read out of the shipped module as text — the spike
    runs with --no-project and cannot import the package. ``--prompt-file``
    overrides it, which is how one prompt is measured against another.

    Templates are format strings, exactly as the shipped module uses them, so a
    literal brace in a hand-written one is doubled like everywhere else.
    """
    if kind == "sentence":
        return Path(SENTENCE_PROMPT_FILE).read_text(encoding="utf-8")
    if PROMPT_FILE:
        return Path(PROMPT_FILE).read_text(encoding="utf-8")
    source = PROMPT_SOURCE.read_text(encoding="utf-8")
    block = re.search(r'^_PROMPT = """(.*?)"""$', source, re.DOTALL | re.MULTILINE)
    if block is None:
        raise RuntimeError(f"prompt template not found in {PROMPT_SOURCE}")
    return block.group(1)


def build_prompt(word: str, lang: str, shape: str = "") -> str:
    """Render exactly what production renders — ``.format``, not ``.replace``:
    the template's JSON schema doubles its braces, and a plain replace ships
    those doubled braces to the model instead of the schema they stand for."""
    source_lang, hints = LANGS[lang]
    kind = "sentence" if AS_SENTENCE or shape in SENTENCE_SHAPES else "vocab"
    return load_template(kind).format(
        source_lang=source_lang,
        target_lang=TARGETS[TARGET][0],
        source_hints=hints,
        context_note="",
        word=word,
    )


def load_keys() -> dict[str, str]:
    values = dict(os.environ)
    if ENV_FILE.exists():
        for key, value in parse_env_file(ENV_FILE.read_text(encoding="utf-8")).items():
            if value.strip() and not values.get(key, "").strip():
                values[key] = value
    return values


def free_models() -> list[dict]:
    preset = tomllib.loads((PRESETS / "freetier.toml").read_text(encoding="utf-8"))
    # A pool row names its API only when it is not the default; llmbroker fills the rest in.
    return [{**entry, "api": config_from_entry(entry).api} for entry in preset["llms"]]


def _spec(provider: llmbroker.CuratedProvider, model: str) -> dict:
    return {
        "model": model,
        "base_url": provider.base_url,
        "api_key_ref": provider.api_key_ref,
        "api": provider.api,
    }


def paid_models() -> dict[str, dict]:
    # The catalog generation this llmbroker release reads, which is what the app asks.
    return {row.alias: _spec(row.provider, row.model) for row in llmbroker.curated_paid()}


def resolve_paid(name: str) -> dict:
    """A catalog alias, or ``provider:model-id`` for a model the catalog does not
    carry — the catalog is curated, and a survey is exactly where an uncurated
    model has to be reachable."""
    catalog = paid_models()
    if name in catalog:
        return catalog[name]
    provider_id, _, model_id = name.partition(":")
    providers = llmbroker.curated_providers()
    for provider in providers:
        if provider.id == provider_id and model_id:
            return _spec(provider, model_id)
    known = sorted(catalog) + [provider.id + ":<model-id>" for provider in providers]
    raise SystemExit(f"unknown paid model {name!r} — expected one of {known}")


# ----------------------------------------------------------------------------
# Scoring: everything that can be checked without an opinion
# ----------------------------------------------------------------------------


def split_answer(text: str) -> tuple[str, str]:
    analysis, _, payload = text.partition(CARD_DELIM)
    return analysis.strip(), payload.strip()


def parse_json_object(payload: str) -> tuple[dict | None, str]:
    if not payload:
        return None, "no ===CARD=== payload"
    body = re.sub(r"^```(?:json)?|```$", "", payload.strip(), flags=re.MULTILINE).strip()
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end <= start:
        return None, "no JSON object after the delimiter"
    try:
        card = json.loads(body[start : end + 1])
    except json.JSONDecodeError as exc:
        return None, f"invalid JSON: {exc.msg}"
    return (card, "") if isinstance(card, dict) else (None, "JSON is not an object")


def validate_meaning(index: int, meaning: object) -> list[str]:
    if not isinstance(meaning, dict):
        return [f"meaning {index} is not an object"]
    problems = []
    translations = meaning.get("translations")
    if not isinstance(translations, list) or not translations:
        problems.append(f"meaning {index}: translations missing or empty")
    examples = meaning.get("examples")
    if not isinstance(examples, list) or not examples:
        return [*problems, f"meaning {index}: examples missing or empty"]
    for j, example in enumerate(examples):
        if not isinstance(example, dict) or not example.get("text"):
            problems.append(f"meaning {index} example {j}: no text")
        elif not example.get("translation"):
            problems.append(f"meaning {index} example {j}: no translation")
    return problems


def validate_card(card: dict) -> list[str]:
    """The M2 card.py contract, applied here so the spike measures what will ship."""
    meanings = card.get("meanings")
    if not isinstance(meanings, list) or not meanings:
        return ["meanings missing or empty"]
    problems = []
    if len(meanings) > MAX_MEANINGS:
        problems.append(f"{len(meanings)} meanings (max {MAX_MEANINGS})")
    for i, meaning in enumerate(meanings):
        problems += validate_meaning(i, meaning)
    if not isinstance(card.get("word"), str) or not card["word"].strip():
        problems.append("word missing")
    if "suggestion" in card and not isinstance(card["suggestion"], str):
        problems.append("suggestion is not a string")
    return problems


def html_violations(analysis: str) -> list[str]:
    problems = []
    tags = {t.lower() for t in re.findall(r"</?([A-Za-z][A-Za-z0-9]*)", analysis)}
    if tags - ALLOWED_TAGS:
        problems.append(f"tags {sorted(tags - ALLOWED_TAGS)}")
    if re.search(r"\*\*|^#{1,6} |^\s*\|.*\|", analysis, re.MULTILINE):
        problems.append("markdown")
    return problems


def json_has_tags(card: dict) -> bool:
    return "<" in json.dumps(card, ensure_ascii=False)


def answer_language(text: str) -> str:
    """Which target language the analysis is actually written in. The italicised
    example sentences are in the *source* language by contract, so they are dropped
    first — leaving them in makes an English source look like an English answer.
    Script settles Cyrillic; a stopword vote settles the Latin targets, which no
    script can tell apart."""
    prose = re.sub(r"<i>.*?</i>", " ", text, flags=re.DOTALL)
    letters = [c for c in prose if c.isalpha()]
    if not letters:
        return "?"
    if sum(1 for c in letters if "Ѐ" <= c <= "ӿ") / len(letters) > 0.5:  # noqa: PLR2004
        return "ru"
    words = re.findall(r"[^\W\d_]+", prose.lower(), re.UNICODE)
    counts = {code: sum(1 for w in words if w in stops) for code, (_, stops) in TARGETS.items()}
    best = max(counts, key=lambda c: counts[c])
    return best if counts[best] else "?"


def normalize_unit(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", str(text)).casefold().split()).strip(" .,;:!?\u2026")


def same_unit(label: str, variant: str) -> bool:
    """A chip is right when it names the unit; a dictionary form that carries an extra
    reflexive or a governed preposition still names it, so containment counts — but only
    when the shorter side is long enough for containment to mean anything."""
    a, b = normalize_unit(label), normalize_unit(variant)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= 4 and short in long_  # noqa: PLR2004


def letter_script(char: str) -> str | None:
    name = unicodedata.name(char, "")
    if name.startswith("LATIN "):
        return "latin"
    if name.startswith("CYRILLIC "):
        return "cyrillic"
    return None


def word_hint(word: str, lang: str) -> str | None:
    """languages.validate_word, ported — returns why the input is unusable, or None."""
    word = unicodedata.normalize("NFC", word).strip()
    if not word:
        return "empty"
    if len(word) > MAX_WORD_LENGTH:
        return "too long"
    allowed, seen = SCRIPTS[lang], set()
    for char in word:
        script = letter_script(char)
        if script is None:
            if char in EXTRA_WORD_CHARS:
                continue
            return "script" if char.isalpha() else "non-letter"
        if script not in allowed:
            return "script"
        seen.add(script)
    if not seen:
        return "empty"
    return "mixed scripts" if len(seen) > 1 else None


def score_segments(word: str, lang: str, text: str, expected: list) -> dict:
    """The sentence-mode contract: the chip row the frontend would be able to draw."""
    analysis, payload = split_answer(text)
    obj, error = parse_json_object(payload)
    problems: list[str] = []
    labels: list[str] = []
    surfaces: list[str] = []
    if obj is None:
        problems.append(error)
    else:
        raw = obj.get("segments")
        if not isinstance(raw, list):
            problems.append("segments missing or not a list")
            raw = []
        if len(raw) > MAX_SEGMENTS:
            problems.append(f"{len(raw)} segments (max {MAX_SEGMENTS})")
        for index, segment in enumerate(raw):
            if not isinstance(segment, dict):
                problems.append(f"segment {index} is not an object")
                continue
            label = segment.get("label")
            if not isinstance(label, str) or not label.strip():
                problems.append(f"segment {index}: no label")
                continue
            labels.append(label.strip())
            surfaces.append(str(segment.get("surface", "")))
    bad = [(lbl, word_hint(lbl, lang)) for lbl in labels]
    dropped = [lbl for lbl, hint in bad if hint is not None]
    hits = [
        next((lbl for lbl in labels if any(same_unit(lbl, v) for v in group)), None)
        for group in expected
    ]
    return {
        "delimiter": CARD_DELIM in text,
        "analysis_chars": len(analysis),
        "over_length": len(analysis) > MAX_ANALYSIS,
        "format_problems": html_violations(analysis),
        "answer_lang": answer_language(analysis),
        "segments_ok": not problems,
        "segment_problems": problems,
        "n_segments": len(labels),
        "labels": labels,
        "surfaces": surfaces,
        "split_marked": sum(1 for s in surfaces if "\u2026" in s or "..." in s),
        "expected_total": len(expected),
        "expected_found": sum(1 for hit in hits if hit),
        "first_is_expected": bool(hits) and bool(hits[0]) and labels[:1] == [hits[0]],
        "labels_valid": len(labels) - len(dropped),
        "labels_dropped": dropped,
    }


def score_run(word: str, text: str) -> dict:
    analysis, payload = split_answer(text)
    card, error = parse_json_object(payload)
    problems = validate_card(card) if card else [error]
    return {
        "chars": len(text),
        "analysis_chars": len(analysis),
        "delimiter": CARD_DELIM in text,
        "card_ok": bool(card) and not problems,
        "card_problems": problems,
        "meanings": len(card.get("meanings", [])) if card else 0,
        "over_length": len(analysis) > MAX_ANALYSIS,
        "format_problems": html_violations(analysis),
        "tags_in_json": bool(card) and json_has_tags(card),
        "word_echoed": bool(card) and str(card.get("word", "")).strip() == word,
        "suggestion": (card or {}).get("suggestion", ""),
        "answer_lang": answer_language(analysis),
    }


# ----------------------------------------------------------------------------
# Running
# ----------------------------------------------------------------------------


class Pacer:
    """Space out call starts. Without it the harness sends a burst no real user
    produces, trips every free-tier rate limit, and measures the failover tail
    instead of the primary model."""

    def __init__(self, gap: float) -> None:
        self._gap = gap
        self._lock = asyncio.Lock()
        self._next = 0.0

    async def wait(self) -> None:
        if not self._gap:
            return
        async with self._lock:
            now = time.monotonic()
            delay = max(0.0, self._next - now)
            self._next = max(now, self._next) + self._gap
        await asyncio.sleep(delay)


@dataclass
class Run:
    phase: str
    lang: str
    word: str
    shape: str
    model: str
    answered_by: str | None = None
    t_first: float | None = None
    t_total: float | None = None
    error: str | None = None
    text: str = ""
    metrics: dict = field(default_factory=dict)
    judge: dict = field(default_factory=dict)
    expected: list = field(default_factory=list)
    sentence_mode: bool = False
    kind: str = ""


async def drain(stream, run: Run) -> None:
    run.t_first = run.t_total = None
    run.error = None
    run.text = ""
    started = time.monotonic()
    chunks: list[str] = []
    try:
        async for delta in stream:
            if run.t_first is None:
                run.t_first = round(time.monotonic() - started, 3)
            chunks.append(delta)
    finally:
        # A stream that died past the first delta still says something about the model.
        run.t_total = round(time.monotonic() - started, 3)
        run.text = "".join(chunks)


def finish(run: Run) -> Run:
    if not run.text:
        return run
    if run.sentence_mode:
        run.metrics = score_segments(run.word, run.lang, run.text, run.expected)
    else:
        run.metrics = score_run(run.word, run.text)
    return run


SENTENCE_EXPECTED = {
    (lang, text): [list(group) for group in expected]
    for lang, rows in SENTENCES.items()
    for text, expected, _kind in rows
}


def out_path(out: Path, phase: str) -> Path:
    return out / f"{phase}.jsonl"


def append(path: Path, run: Run) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(asdict(run), ensure_ascii=False) + "\n")


def read_runs(out: Path, phases: list[str]) -> list[Run]:
    runs = []
    for phase in phases:
        path = out_path(out, phase)
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            run = Run(**json.loads(line))
            # Re-score on read: the metrics move as the harness learns, the text does not.
            # The expectation is part of what moves — a fixture that named a unit by a
            # form no dictionary uses is a bug in the fixture, not an answer to re-buy.
            expected = SENTENCE_EXPECTED.get((run.lang, run.word))
            if expected is not None:
                run.expected = expected
            runs.append(finish(run))
    return runs


def stratified(items: list[tuple[str, str]], limit: int) -> list[tuple[str, str]]:
    """A subset that keeps every shape represented — the item list is grouped by shape,
    so a plain head slice would benchmark only common and rare words."""
    if not limit or limit >= len(items):
        return items
    by_shape: dict[str, list[tuple[str, str]]] = {}
    for item in items:
        by_shape.setdefault(item[1], []).append(item)
    picked: list[tuple[str, str]] = []
    while len(picked) < limit:
        for bucket in by_shape.values():
            if bucket and len(picked) < limit:
                picked.append(bucket.pop(0))
    return [item for item in items if item in picked]


Job = tuple[str, str, str, list, bool, str]


def selected(args) -> list[Job]:
    """(lang, text, shape, expected, sentence_mode) for everything the filters admit.

    ``expected`` is the unit list a sentence answer must surface; for an item run
    through the sentence prompt on purpose (--as-sentence) the expectation is the
    item itself, which is how the recovery path for a misrouted fixed expression
    is measured.
    """
    wanted = set(args.shapes)
    jobs: list[Job] = []
    for lang in args.lang:
        for word, shape in stratified(ITEMS[lang], args.limit):
            if shape in wanted:
                jobs.append((lang, word, shape, [[word]] if AS_SENTENCE else [], AS_SENTENCE, ""))
        for word, shape in COLLOCATIONS.get(lang, []):
            if shape in wanted:
                jobs.append((lang, word, shape, [[word]] if AS_SENTENCE else [], AS_SENTENCE, ""))
        if "sentence" in wanted:
            for text, expected, kind in SENTENCES.get(lang, []):
                jobs.append((lang, text, "sentence", [list(g) for g in expected], True, kind))
    return jobs


async def run_pool(args, out: Path) -> None:
    os.environ.update(load_keys())
    broker = AsyncBroker(home=out / "llmbroker")
    phase = args.tag or "pool"
    path = out_path(out, phase)
    gate = asyncio.Semaphore(args.concurrency)
    pacer = Pacer(args.pace)

    async def one(  # noqa: PLR0913
        lang: str, word: str, shape: str, expected: list, sentence: bool, kind: str,
    ) -> None:
        run = Run(
            phase=phase, lang=lang, word=word, shape=shape, model="pool",
            expected=expected, sentence_mode=sentence, kind=kind,
        )
        await pacer.wait()
        async with gate:
            handle = broker.stream(
                build_prompt(word, lang, shape),
                operation=f"{'sentence' if sentence else 'vocab'}-{lang}",
                wait=args.wait,
            )
            try:
                await drain(handle, run)
                run.answered_by = handle.llm_name
            except Exception as exc:  # noqa: BLE001 - a dead model is a result, not a crash
                run.error = f"{type(exc).__name__}: {exc}"
                run.answered_by = handle.llm_name
            finally:
                await handle.aclose()
        append(path, finish(run))
        log(f"pool {lang} {word!r} -> {run.answered_by} {run.t_total}s {run.error or ''}")

    try:
        await asyncio.gather(*(one(*job) for job in selected(args)))
    finally:
        await broker.aclose()


async def stream_direct(client: AsyncDirectClient, run: Run, timeout: float) -> None:
    try:
        prompt = build_prompt(run.word, run.lang, run.shape)
        await drain(client.stream(prompt, timeout=timeout), run)
    except Exception as exc:  # noqa: BLE001 - a dead model is a result, not a crash
        run.error = f"{type(exc).__name__}: {exc}"


async def run_direct(args, out: Path, phase: str, targets: list[tuple[str, dict]]) -> None:
    """One client per model, every selected item through it — used by `free` and `paid`."""
    keys = load_keys()
    phase = args.tag or phase
    path = out_path(out, phase)
    gate = asyncio.Semaphore(args.concurrency)
    pacer = Pacer(args.pace)

    async def one(  # noqa: PLR0913
        name: str, spec: dict, lang: str, word: str, shape: str,
        expected: list, sentence: bool, kind: str,
    ) -> None:
        run = Run(
            phase=phase, lang=lang, word=word, shape=shape, model=name, answered_by=name,
            expected=expected, sentence_mode=sentence, kind=kind,
        )
        await pacer.wait()
        client = AsyncDirectClient(
            base_url=spec["base_url"],
            model=spec["model"],
            api_key=keys.get(spec["api_key_ref"], ""),
            timeout=args.wait,
            api=spec["api"],
        )
        async with gate:
            for attempt in range(args.retries + 1):
                await stream_direct(client, run, args.wait)
                if not run.error or "RateLimit" not in run.error:
                    break
                await asyncio.sleep(args.backoff * (attempt + 1))
        await client.aclose()
        append(path, finish(run))
        log(f"{phase} {name} {lang} {word!r} {run.t_total}s {run.error or ''}")

    jobs = [(name, spec, *job) for name, spec in targets for job in selected(args)]
    await asyncio.gather(*(one(*job) for job in jobs))


async def run_free(args, out: Path) -> None:
    keys = load_keys()
    targets = [
        (m["name"], m)
        for m in free_models()
        if keys.get(m["api_key_ref"], "").strip()
        and (not args.model or m["name"] in args.model)
    ]
    log(f"free models: {[name for name, _ in targets]}")
    await run_direct(args, out, "free", targets)


async def run_paid(args, out: Path) -> None:
    keys = load_keys()
    specs = {name: resolve_paid(name) for name in args.alias}
    targets = [(n, s) for n, s in specs.items() if keys.get(s["api_key_ref"], "").strip()]
    if len(targets) < len(specs):
        log(f"skipped (no key): {[n for n, _ in specs.items() if (n, specs[n]) not in targets]}")
    log(f"paid models: {[name for name, _ in targets]}")
    await run_direct(args, out, "paid", targets)


# ----------------------------------------------------------------------------
# LLM judge — a pre-filter for the human pass, never the verdict
# ----------------------------------------------------------------------------

JUDGE_PROMPT = """Ты строгий эксперт-лексикограф, носитель русского языка и языка
{source_lang}. Оцени разбор слова «{word}» ({source_lang}), сделанный для
изучающего язык. Вот разбор:

<РАЗБОР>
{answer}
</РАЗБОР>

Оцени по шкале 1-5 (5 — безупречно, 1 — негодно). Транскрипцию IPA не оценивай
и не упоминай — произношение даёт озвучка, а не она:
- translation: правильность переводов и их порядок по частотности, верность помет
  (разг., книжн., сленг, груб.) и части речи
- etymology: фактическая верность происхождения (заимствование, язык-источник)
- examples: естественность примеров и верность их перевода; употреблено ли слово
  в нужной форме
- morphology: верность грамматических сведений (род, число, вид, управление,
  неправильные формы) для этого языка

Ответь ОДНОЙ строкой JSON без пояснений:
{{"translation": N, "etymology": N, "examples": N, "morphology": N,
 "errors": ["краткое описание каждой фактической ошибки"]}}"""


async def run_judge(args, out: Path) -> None:
    os.environ.update(load_keys())
    runs = [r for r in read_runs(out, args.phases) if r.text and not r.judge]
    runs = [r for r in runs if r.shape in args.shapes]
    if args.sample:
        # Cap per model x language, not overall: a group is what the report compares.
        picked: dict[tuple[str, str, str], list[Run]] = {}
        for run in runs:
            bucket = picked.setdefault((run.phase, run.model, run.lang), [])
            if len(bucket) < args.sample:
                bucket.append(run)
        runs = [r for bucket in picked.values() for r in bucket]
    broker = AsyncBroker(home=out / "llmbroker", direct=[args.judge])
    client = await broker.direct(args.judge)
    gate = asyncio.Semaphore(args.concurrency)
    judged: dict[tuple, dict] = {}

    async def one(run: Run) -> None:
        prompt = JUDGE_PROMPT.format(
            source_lang=LANGS[run.lang][0],
            word=run.word,
            answer=split_answer(run.text)[0],
        )
        async with gate:
            try:
                reply = await client.ask(prompt, timeout=args.wait)
                scores, error = parse_json_object(reply.text)
                verdict = scores or {"error": error}
            except Exception as exc:  # noqa: BLE001 - a judge failure is not a run failure
                verdict = {"error": f"{type(exc).__name__}: {exc}"}
        verdict["judge"] = args.judge
        judged[(run.phase, run.model, run.lang, run.word)] = verdict
        log(f"judge {run.model} {run.lang} {run.word!r} -> {verdict}")

    try:
        await asyncio.gather(*(one(r) for r in runs))
    finally:
        await broker.aclose()

    for phase in args.phases:
        path = out_path(out, phase)
        if not path.exists():
            continue
        rows = read_runs(out, [phase])
        for row in rows:
            row.judge = judged.get((row.phase, row.model, row.lang, row.word), row.judge)
        path.write_text(
            "".join(json.dumps(asdict(r), ensure_ascii=False) + "\n" for r in rows),
            encoding="utf-8",
        )


# ----------------------------------------------------------------------------
# Reporting
# ----------------------------------------------------------------------------

# IPA is deliberately absent: pronunciation is delivered as audio, so the
# transcription is not a quality axis this project decides anything on.
JUDGE_KEYS = ("translation", "etymology", "examples", "morphology")


def pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:5.1f}%" if whole else "    - "


def quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def suggested(run: Run) -> bool:
    """The typo contract: a misspelled input must come back with a correction offer."""
    hint = str(run.metrics.get("suggestion", "")).strip()
    return bool(hint) and hint.casefold() != run.word.casefold()


def summarize(runs: list[Run]) -> dict:
    answered = [r for r in runs if not r.error]
    # An empty completion is not an error and not an answer either — llmbroker
    # returns it as a well-shaped reply, so it needs its own column or it silently
    # scores as a failure on every quality metric at once.
    ok = [r for r in answered if r.text]
    totals = [r.t_total for r in ok if r.t_total]
    firsts = [r.t_first for r in ok if r.t_first]
    judged = [r.judge for r in runs if r.judge and "translation" in r.judge]
    typos = [r for r in ok if r.shape == "typo"]
    summary = {
        "empty": len(answered) - len(ok),
        "typos": len(typos),
        "typos_caught": sum(1 for r in typos if suggested(r)),
        "slow": sum(1 for t in totals if t > SLOW_ANSWER),
        "n": len(runs),
        "failed": len(runs) - len(answered),
        "card_ok": sum(1 for r in ok if r.metrics.get("card_ok")),
        "format_bad": sum(1 for r in ok if r.metrics.get("format_problems")),
        "over_length": sum(1 for r in ok if r.metrics.get("over_length")),
        "tags_in_json": sum(1 for r in ok if r.metrics.get("tags_in_json")),
        "word_kept": sum(1 for r in ok if r.metrics.get("word_echoed")),
        "on_target": sum(1 for r in ok if r.metrics.get("answer_lang") == TARGET),
        "first_p50": round(statistics.median(firsts), 2) if firsts else 0,
        "total_p50": round(statistics.median(totals), 2) if totals else 0,
        "total_p90": round(quantile(totals, 0.9), 2),
        "judged": len(judged),
    }
    for key in JUDGE_KEYS:
        scores = [j[key] for j in judged if isinstance(j.get(key), (int, float))]
        summary[f"judge_{key}"] = round(statistics.mean(scores), 2) if scores else 0
    return summary


def group(runs: list[Run], by_answerer: bool = False) -> dict[tuple[str, str, str], list[Run]]:
    grouped: dict[tuple[str, str, str], list[Run]] = {}
    for run in runs:
        model = (run.answered_by or "-") if by_answerer else run.model
        grouped.setdefault((run.phase, model, run.lang), []).append(run)
    return grouped


def summarize_segments(runs: list[Run]) -> dict:
    ok = [r for r in runs if not r.error and r.text]
    totals = [r.t_total for r in ok if r.t_total]
    wanted = [r for r in ok if r.metrics.get("expected_total")]
    plain = [r for r in ok if r.kind == "plain"]
    labels = sum(r.metrics.get("n_segments", 0) for r in ok)
    return {
        "n": len(runs),
        "failed": len(runs) - len([r for r in runs if not r.error]),
        "json_ok": sum(1 for r in ok if r.metrics.get("segments_ok")),
        "answered": len(ok),
        "format_ok": sum(1 for r in ok if not r.metrics.get("format_problems")),
        "on_target": sum(1 for r in ok if r.metrics.get("answer_lang") == TARGET),
        "labels": labels,
        "labels_valid": sum(r.metrics.get("labels_valid", 0) for r in ok),
        "split_marked": sum(r.metrics.get("split_marked", 0) for r in ok),
        "want": sum(r.metrics["expected_total"] for r in wanted),
        "found": sum(r.metrics["expected_found"] for r in wanted),
        "first": sum(1 for r in wanted if r.metrics.get("first_is_expected")),
        "first_of": len(wanted),
        "noise": sum(r.metrics.get("n_segments", 0) for r in plain),
        "noise_of": len(plain),
        "total_p50": round(statistics.median(totals), 2) if totals else 0,
        "total_p90": round(quantile(totals, 0.9), 2),
    }


def report_segments(runs: list[Run]) -> None:
    """The sentence-mode table: the chip row, not the card."""
    rows = [r for r in runs if r.sentence_mode]
    if not rows:
        return
    grouped: dict[tuple[str, str, str, str], list[Run]] = {}
    for run in rows:
        grouped.setdefault((run.phase, run.model, run.lang, run.kind or "-"), []).append(run)
    header = (
        f"\n{'phase':22} {'model':16} {'lg':3} {'kind':7} {'n':>3} {'fail':>5} {'json':>6} "
        f"{'fmt':>6} {'lang':>6} {'valid':>6} {'found':>6} {'first':>6} "
        f"{'chips':>6} {'split':>6} {'p50':>6} {'p90':>6}"
    )
    print(header)
    print("-" * (len(header) - 1))
    for (phase, model, lang, kind), group_rows in sorted(grouped.items()):
        s = summarize_segments(group_rows)
        chips = f"{s['labels'] / s['answered']:6.1f}" if s["answered"] else "     -"
        print(
            f"{phase:22} {model:16} {lang:3} {kind:7} {s['n']:3} {s['failed']:5} "
            f"{pct(s['json_ok'], s['answered'])} {pct(s['format_ok'], s['answered'])} "
            f"{pct(s['on_target'], s['answered'])} {pct(s['labels_valid'], s['labels'])} "
            f"{pct(s['found'], s['want'])} {pct(s['first'], s['first_of'])} "
            f"{chips} {s['split_marked']:6} {s['total_p50']:6.2f} {s['total_p90']:6.2f}",
        )
    print("\njson = valid segments payload, valid = labels passing validate_word,")
    print("found = expected units surfaced, first = expected unit came back as chip #1,")
    print("chips = mean segments per answer, split = surfaces marked as torn apart.")
    noise = [r for r in rows if r.kind == "plain" and not r.error and r.text]
    if noise:
        mean = sum(r.metrics.get("n_segments", 0) for r in noise) / len(noise)
        print(f"negative control: {mean:.1f} chips per trap-free sentence ({len(noise)} runs)")


def report(out: Path, phases: list[str], by_answerer: bool = False) -> None:
    runs = read_runs(out, phases)
    if not runs:
        raise SystemExit(f"nothing recorded under {out}")
    report_segments(runs)
    runs = [r for r in runs if not r.sentence_mode]
    if not runs:
        return
    header = (
        f"{'phase':6} {'model':30} {'lg':3} {'n':>4} {'fail':>5} {'nil':>4} {'card':>6} {'fmt':>6} "
        f"{'word':>6} {'lang':>6} {'typo':>6} {'slow':>6} "
        f"{'1st':>6} {'p50':>6} {'p90':>6} " + " ".join(f"{k[:4]:>5}" for k in JUDGE_KEYS)
    )
    print(header)
    print("-" * len(header))
    for (phase, model, lang), rows in sorted(group(runs, by_answerer).items()):
        s = summarize(rows)
        ok = s["n"] - s["failed"] - s["empty"]
        print(
            f"{phase:6} {model:30} {lang:3} {s['n']:4} {s['failed']:5} {s['empty']:4} "
            f"{pct(s['card_ok'], ok)} {pct(ok - s['format_bad'], ok)} "
            f"{pct(s['word_kept'], ok)} {pct(s['on_target'], ok)} "
            f"{pct(s['typos_caught'], s['typos'])} {pct(s['slow'], ok)} "
            f"{s['first_p50']:6.2f} {s['total_p50']:6.2f} {s['total_p90']:6.2f} "
            + " ".join(f"{s['judge_' + k]:5.2f}" for k in JUDGE_KEYS),
        )
    print("\nfail = no answer at all, nil = answered with an empty completion,")
    print("card = valid ===CARD=== payload, fmt = clean HTML/no markdown,")
    print("word = payload echoed the input, lang = answer in the target language,")
    print("typo = misspelling came back with a correction offer (typo items only),")
    print(f"slow = answers over {SLOW_ANSWER:.0f}s, 1st/p50/p90 = seconds to first delta /")
    print("median / p90 whole answer. Judge columns are a 1-5 pre-filter, not the verdict.")


def review(out: Path, phases: list[str], lang: str, count: int) -> Path:
    """Emit the answers for the human pass — the rubric's final word."""
    runs = [r for r in read_runs(out, phases) if r.lang == lang and r.text]
    by_word: dict[str, list[Run]] = {}
    for run in runs:
        by_word.setdefault(run.word, []).append(run)
    lines = [f"# Human review — {lang}\n"]
    for word, rows in list(by_word.items())[:count]:
        lines.append(f"\n## {word} ({rows[0].shape})\n")
        for run in rows:
            analysis = split_answer(run.text)[0]
            problems = run.metrics.get("card_problems") or []
            answered = f" ({run.answered_by})" if run.answered_by != run.model else ""
            card = problems or "ok"
            lines.append(f"\n### {run.model}{answered} — {run.t_total}s, card: {card}\n")
            if run.judge:
                scores = {k: run.judge.get(k) for k in JUDGE_KEYS}
                lines.append(f"\njudge {scores}\n")
                for problem in run.judge.get("errors", []):
                    lines.append(f"\n- judge: {problem}\n")
            lines.append(f"\n{analysis}\n")
    path = out / f"review-{lang}.md"
    path.write_text("".join(lines), encoding="utf-8")
    return path


# ----------------------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["pool", "free", "paid", "judge", "report", "review"])
    parser.add_argument("--lang", nargs="+", default=["en", "de", "sr"], choices=list(LANGS))
    parser.add_argument("--limit", type=int, default=0, help="first N items per language")
    parser.add_argument("--model", nargs="+", default=[], help="free: pool model names")
    parser.add_argument(
        "--alias",
        nargs="+",
        default=["sonnet"],
        help="paid: catalog aliases, or provider:model-id for an uncurated model",
    )
    parser.add_argument("--judge", default="gpt", help="judge: paid alias doing the scoring")
    parser.add_argument("--phases", nargs="+", default=["pool", "free", "paid"])
    parser.add_argument("--sample", type=int, default=0, help="judge: cap the judged runs")
    parser.add_argument(
        "--shapes",
        nargs="+",
        default=sorted({s for _, s in ITEMS["en"]} | {"collocation"}),
        help="item shapes to run; 'sentence' pulls in the SENTENCES fixtures",
    )
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument(
        "--pace",
        type=float,
        default=0.0,
        help="minimum seconds between call starts — model one person, not a burst",
    )
    parser.add_argument("--tag", default="", help="record under this phase name instead")
    parser.add_argument("--prompt-file", default="", help="use this template instead of the plan's")
    parser.add_argument(
        "--sentence-prompt-file",
        default=SENTENCE_PROMPT_FILE,
        help="sentence-mode template; swap it with --tag to measure one revision against another",
    )
    parser.add_argument(
        "--as-sentence",
        action="store_true",
        help="force the sentence template on ordinary items — measures whether a fixed "
        "expression misrouted into sentence mode comes back as its own first chip",
    )
    parser.add_argument(
        "--target",
        default="ru",
        choices=list(TARGETS),
        help="target language the answer must be written in",
    )
    parser.add_argument("--wait", type=float, default=45.0, help="whole-call budget, seconds")
    parser.add_argument("--retries", type=int, default=2, help="retries on a rate limit")
    parser.add_argument("--backoff", type=float, default=20.0)
    parser.add_argument("--count", type=int, default=8, help="review: words to include")
    parser.add_argument(
        "--by-answerer",
        action="store_true",
        help="report: group pool runs by the model that answered, not by the backend",
    )
    parser.add_argument("--out", default=str(Path(__file__).parent / ".bench"))
    return parser.parse_args()


def main() -> None:
    global TARGET, PROMPT_FILE, SENTENCE_PROMPT_FILE, AS_SENTENCE  # noqa: PLW0603
    args = parse_args()
    TARGET, PROMPT_FILE = args.target, args.prompt_file
    SENTENCE_PROMPT_FILE, AS_SENTENCE = args.sentence_prompt_file, args.as_sentence
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.phase == "report":
        report(out, args.phases, args.by_answerer)
    elif args.phase == "review":
        log(f"wrote {review(out, args.phases, args.lang[0], args.count)}")
    else:
        runner = {"pool": run_pool, "free": run_free, "paid": run_paid, "judge": run_judge}
        started = time.monotonic()
        asyncio.run(runner[args.phase](args, out))
        spent = time.monotonic() - started
        log(f"{args.phase} done in {spent:.0f}s -> {out_path(out, args.tag or args.phase)}")


if __name__ == "__main__":
    main()
