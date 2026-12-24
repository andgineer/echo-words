"""User-facing message texts, resolved per request from ``Accept-Language``."""

DEFAULT_LOCALE = "en"

MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "word.empty": "Enter a word.",
        "word.too_long": "Too long: no more than {limit} characters.",
        "text.too_long": "This text is too long: no more than {limit} characters.",
        "text.no_rebuild": "Running text makes no card, so there is nothing to rebuild.",
        "card.no_rebuild": "This entry has no card to rebuild.",
        "card.no_delete": "This entry has no cards in Anki — there is nothing to delete.",
        "entry.no_detail": "This entry has no finished analysis to expand.",
        "word.non_letter": "Letters, spaces, hyphens and apostrophes only.",
        "word.mixed_scripts": "Do not mix Latin and Cyrillic in one word.",
        "word.script": "“{language}” needs {script}.",
        "script.latin": "the Latin script",
        "script.cyrillic": "the Cyrillic script",
        "script.latin+cyrillic": "the Latin or the Cyrillic script",
        "language.unknown": "Unknown language “{code}” — pick one from the list.",
        "language.bad_code": "“{code}” is not a language code: two to eight lowercase letters.",
        "language.not_in_catalog": (
            "“{code}” is not in the language directory — search it for the language you want."
        ),
        "language.missing": "Fill in: {fields}.",
        "language.no_piper": "This app has no Piper voice for “{code}” — use Edge.",
        "language.bad_voice": "Piper needs a voice this app can install: pick one of {allowed}.",
        "language.bad_tts": "Unknown voice engine “{tts}”: pick one of {allowed}.",
        "language.last": "This is the only language left; the app cannot run without one.",
        "entry.analysis": "The analysis",
        "entry.chips": "Buttons under the analysis",
        "entry.detail": "The full entry",
        "entry.deep_translation": "Deep translation",
        "question.empty": "Type a question.",
        "question.too_long": "This question is too long: no more than {limit} characters.",
        "question.too_much": (
            "This entry and its conversation are too long to ask about: {length} characters,"
            " and a question can carry no more than {limit}."
        ),
        "question.cap": "The daily paid-call limit is spent. Retry after midnight UTC.",
        "question.unavailable": "To use chat, configure the paid detail model and its API key.",
        "question.no_reply": "No model answered just now. Ask again in a minute.",
        "question.broken_off": "The reply broke off before it was finished. Ask again.",
    },
    "ru": {
        "word.empty": "Введите слово.",
        "word.too_long": "Слишком длинно: не больше {limit} символов.",
        "text.too_long": "Текст слишком длинный: не больше {limit} символов.",
        "text.no_rebuild": "Текст не создаёт карточку — пересобирать нечего.",
        "card.no_rebuild": "У этой записи нет карточки — пересобирать нечего.",
        "card.no_delete": "У этой записи нет карточек в Anki — удалять нечего.",
        "entry.no_detail": "У этой записи нет готового разбора, который можно дополнить.",
        "word.non_letter": "Только буквы, пробел, дефис и апостроф.",
        "word.mixed_scripts": "Не смешивайте латиницу и кириллицу в одном слове.",
        "word.script": "Для «{language}» нужна {script}.",
        "script.latin": "латиница",
        "script.cyrillic": "кириллица",
        "script.latin+cyrillic": "латиница или кириллица",
        "language.unknown": "Неизвестный язык «{code}» — выберите язык из списка.",
        "language.bad_code": "«{code}» — не код языка: от двух до восьми строчных букв.",
        "language.not_in_catalog": (
            "«{code}» нет в справочнике языков — найдите нужный язык поиском."
        ),
        "language.missing": "Заполните: {fields}.",
        "language.no_piper": "Для «{code}» у приложения нет голоса Piper — возьмите Edge.",
        "language.bad_voice": (
            "Piper нужен голос, который приложение умеет установить: выберите из {allowed}."
        ),
        "language.bad_tts": "Неизвестный движок озвучки «{tts}»: выберите из {allowed}.",
        "language.last": "Это единственный язык — без языка приложение не работает.",
        "entry.analysis": "Разбор",
        "entry.chips": "Кнопки под разбором",
        "entry.detail": "Полная статья",
        "entry.deep_translation": "Подробный перевод",
        "question.empty": "Введите вопрос.",
        "question.too_long": "Вопрос слишком длинный: не больше {limit} символов.",
        "question.too_much": (
            "Запись вместе с разговором слишком длинная для вопроса: {length} символов,"
            " а вопрос может нести не больше {limit}."
        ),
        "question.cap": "Суточный лимит платных запросов исчерпан. Повторите после 00:00 UTC.",
        "question.unavailable": "Для чата настройте платную модель разбора и её API-ключ.",
        "question.no_reply": "Сейчас ни одна модель не ответила. Спросите ещё раз через минуту.",
        "question.broken_off": "Ответ оборвался на полуслове. Спросите ещё раз.",
    },
}


def pick_locale(accept_language: str | None) -> str:
    """Return the best supported locale for an ``Accept-Language`` header value."""
    if not accept_language:
        return DEFAULT_LOCALE
    weighted: list[tuple[float, int, str]] = []
    for position, part in enumerate(accept_language.split(",")):
        tag, _, params = part.strip().partition(";")
        language = tag.strip().partition("-")[0].lower()
        if language not in MESSAGES:
            continue
        quality = 1.0
        if params.strip().startswith("q="):
            try:
                quality = float(params.strip()[2:])
            except ValueError:
                continue
        if quality > 0:
            weighted.append((-quality, position, language))
    return min(weighted)[2] if weighted else DEFAULT_LOCALE


def message(key: str, locale: str = DEFAULT_LOCALE, **params: object) -> str:
    texts = MESSAGES.get(locale, MESSAGES[DEFAULT_LOCALE])
    return texts.get(key, MESSAGES[DEFAULT_LOCALE][key]).format(**params)
