# Configuration

echo-words is configured in two places: a TOML table of source languages, and
environment variables for everything else.

## Source languages

`languages.toml` is the source of truth for the languages you look words up in.
It lives in `ECHOWORDS_DATA_DIR` and moves with it;
`ECHOWORDS_LANGUAGES_CONFIG` overrides that path. Adding a language is a
configuration change, not a code change.

```toml
[languages.en]
name       = "English"
deck       = "EchoWords: English"
recordings = "En-us"           # Wikimedia Commons recording prefix, accent included;
                               # omit where Commons has none for the language
tts        = "piper"           # piper | edge
tts_voice  = "en_US-lessac-medium"
script     = "latin"           # latin | cyrillic | latin+cyrillic

[languages.sr]
name           = "Српски"
deck           = "EchoWords: Serbian"
tts            = "edge"
edge_tts_voice = "sr-RS-SophieNeural"
script         = "latin+cyrillic"
prompt_hints   = "for nouns give gender and plural, for verbs give aspect"
```

Each entry names its display name, its own Anki `deck`, the `script` accepted
from the input field, the Wikimedia Commons prefix its human recordings are
filed under where the language has them, and its pronunciation engine and
voice. `languages.example.toml` in the repository
carries complete English, German, and Serbian entries.

!!! note
    Serbian is spoken in Cyrillic on purpose: the `sr-RS` voices mispronounce
    the Latin spelling.

### Editing it from the app

The pencil beside the language row on the words screen opens an editor that
adds a language, removes one, and changes its deck, voice engine, voice and
recordings prefix. It rewrites this file and takes effect
without a restart; a new Piper voice and spelling dictionary download in the background. Removing a
language never touches its Anki deck, and the last remaining language cannot be
removed — the app does not start without one. A save rewrites the whole file, so
comments in it do not survive one.

A language is added by searching a built-in directory of the languages the app
can reach and pressing the one wanted — by its own name, its English name, its
Russian name or its code. Reaching one is not vouching for it: each row says
whether its answers were read and vouched for, read and refused, or never
looked at, both in the search row and in the editor afterwards. The directory
gives it its `code`, its `name` and its `script`; the editor cannot set any of
them, and refuses a request that tries.
The code addresses Wikipedia, Wiktionary and the audio cache and cannot be
changed once the language exists, the name is what the prompt calls the source
language, and the script is the alphabet the input field and the card sentences
are tested against. A language written into this file by hand under a code the
directory does not carry keeps the name and the script given here, and stays
editable. Under a code the directory does carry, the name and the script are
the directory's whatever this file says: a disagreement is logged at startup
and the directory's answer is what the input field, the card filter, the editor
and the prompt all use.

A `tts_voice` is picked from the Piper voices this build can install, and the
editor refuses any other: a voice it cannot download would save and then stay
silent. Editing this file by hand is the way to point Piper at a voice installed
into `models/` some other way; the editor leaves such a value alone.

`api_model` and `prompt_hints` stay a file edit and a restart. They are the
two fields whose value reaches machinery the editor can neither show nor
check: `prompt_hints` is interpolated into the prompt, so a bad hint would
degrade every later answer for that language silently, and `api_model` builds
the paid-model map when the process starts. The editor preserves whatever this
file already holds for both, so saving a voice never drops a hint.

### Spelling dictionaries

When the model cannot confirm a word, [Hunspell](https://hunspell.github.io/)
helps find the spelling you meant. Its dictionaries download in the background
to `spelling/` in the data directory, at startup and when you add a language.
This needs outbound HTTPS to `raw.githubusercontent.com`. One language takes
between 40 KB and 18 MB. Until a dictionary arrives, and for Basque,
Kyrgyz and Tatar, suggestions come from Wiktionary and Wikipedia alone.

The dictionaries are third-party work and are not part of echo-words. `af`,
`be`, `bs`, `id`, `sq` and `sw` come from the
[LibreOffice collection](https://github.com/LibreOffice/dictionaries/tree/79195b017e6d70151337856c59e7d13d311d6630),
`az` from
[mozillaz/spellchecker](https://github.com/mozillaz/spellchecker/tree/7f484fc96126919ccdb1f65908558b36a5b43301),
`fi` from
[mhavo/suomen-kieliavut](https://github.com/mhavo/suomen-kieliavut/tree/538f91e2c296f1466dcfd5e24400b38f46f4d76f),
`kk` from
[iDynbek/hunspell-kk](https://github.com/iDynbek/hunspell-kk/tree/24960e71867425cd0d1706db1cfdc5f6f26cc87f),
`ms` from
[fakhrullah/MalayLanguage](https://github.com/fakhrullah/MalayLanguage/tree/3708b38d904b0e36934f92422222c454b1e38756),
`tg` from
[ImloYor/dictionary](https://github.com/ImloYor/dictionary/tree/de2fc27085ada6d8677e1a81cd396edc3e4fdaa2),
`uz` from
[uzbek-net/uz-hunspell](https://github.com/uzbek-net/uz-hunspell/tree/8a1c3b2786da50568913c1481b50b643bfa96ec8),
and the rest from [wooorm/dictionaries](https://github.com/wooorm/dictionaries/tree/8cfea406b505e4d7df52d5a19bce525df98c54ab).
Each keeps its own licence:

| Dictionary | Licence |
|---|---|
| `de` | GPL-2.0 or GPL-3.0 |
| `cs`, `eo`, `ga`, `la`, `nb`, `nn`, `vi` | GPL-2.0 |
| `fi` | GPL-2.0 only |
| `sq` | GPL-2.0 or later |
| `gl`, `it`, `mk`, `uk`, `uz` | GPL-3.0 |
| `kk` | GPL-3.0 or later |
| `ms` | GPL for the rules and GFDL for the words, no version named |
| `bg`, `bs`, `da`, `hu`, `ro`, `sk` | GPL-2.0, LGPL-2.1 or MPL-1.1 |
| `sr`, `sr-Latn` | GPL-2.0, LGPL-2.1, MPL-1.1 or CC BY-SA 3.0 |
| `ca` | GPL-2.0 or LGPL-2.1 |
| `sl` | GPL-3.0 or LGPL-2.1 |
| `es` | GPL-3.0, LGPL-3.0 or MPL-1.1 |
| `pl` | GPL-3.0, LGPL-3.0 or MPL-2.0 |
| `af`, `et`, `lv`, `sw` | LGPL-2.1 |
| `cy`, `id`, `sv` | LGPL-3.0 |
| `pt` | LGPL-3.0 or MPL-2.0 |
| `hr` | LGPL-2.1 or SISSL |
| `be` | LGPL-3.0 or CC BY-SA 4.0 |
| `az`, `fr` | MPL-2.0 |
| `en` | MIT and BSD |
| `tg`, `tr` | MIT |
| `lt`, `ru` | BSD-3-Clause |
| `nl` | BSD-3-Clause or CC BY 3.0 |
| `is` | CC BY-SA 3.0 |
| `mn` | LPPL-1.3c |

## Environment variables

Every variable is prefixed `ECHOWORDS_`. The committed `.deploy.example/.env`
documents them one by one; these are the ones you are likely to change.

| Variable | Meaning | Default |
|---|---|---|
| `ECHOWORDS_DATA_DIR` | Anki collection, voice models, spelling dictionaries, broker state, cached audio — no database of its own | `~/.echo-words` |
| `ECHOWORDS_TARGET_LANG` | the language every explanation and translation is written in | `ru` |
| `ECHOWORDS_LANGUAGES_CONFIG` | path to the languages table | `<data dir>/languages.toml` |
| `ECHOWORDS_LLMBROKER_HOME` | where llmbroker keeps its curated model list and call journal | `<data dir>/llmbroker` |
| `ECHOWORDS_API_MODEL` | paid-catalog alias the cascade steps up to; empty disables paid calls entirely | `gpt-fast` |
| `ECHOWORDS_API_DAILY_CAP` | paid calls per day, `0` for unlimited | `100` |
| `ECHOWORDS_DETAIL_MODEL` | paid model for deeper articles, Deep translation and chat. Empty disables all three | `gpt-mini` |
| `ECHOWORDS_DETAIL_PARAMS` | shared parameters for detail and chat as one provider-specific JSON object | `{"reasoning_effort": "low", "service_tier": "priority"}` |
| `ECHOWORDS_REVERSE_POOL_MODELS` | the free-pool models, comma-separated and spelled as llmbroker names them, whose answer is kept when a word typed in your own language is looked up. When you ask for the lookup (`!`, or letters the language you are learning does not use), any other pool model's answer is set aside and the paid model is asked instead; when the app tries the lookup on its own, such an answer is dropped and the tab's own answer stands. A name llmbroker no longer uses matches no model: every lookup you ask for is then bought from the paid model, inside the daily cap, and the app no longer finds one on its own; empty keeps every pool model's answer | `google-gemini-3.5-flash-lite` |
| `ECHOWORDS_ANKI_SYNC` | sync the collection to AnkiWeb after additions | `true` |
| `ECHOWORDS_ANKIWEB_USER` / `_PASSWORD` | AnkiWeb credentials | required when sync is on |
| `ECHOWORDS_SYNC_ENDPOINT` | self-hosted Anki sync server instead of AnkiWeb | empty |
| `ECHOWORDS_ACCENT` | `us` or `uk` for English audio | `us` |
| `ECHOWORDS_AUDIO_TIMEOUT` | shared post-generation seconds to wait for pronunciation before sending without it | `10` |
| `ECHOWORDS_HOST` / `ECHOWORDS_PORT` | bind address; keep it on loopback and let Tailscale be the front door | `127.0.0.1:8080` |

Pronunciation roles share this one post-generation wait. Values below ten
seconds shorten it; values above ten seconds cannot extend the hard cap. The
wait ends as soon as the audio arrives, so it is only ever paid in full when
there will be no audio at all.

The **interface language** of the PWA is not an environment variable. It is a
per-device choice in the header (EN/RU), remembered in the browser, and it does
not change `ECHOWORDS_TARGET_LANG` — the language your cards are written in.

## LLM keys and the deeper article

Which keys to get, and where to write them, is on [Your keys](keys.md).

Every chat question and retry uses the same paid model and parameters as Deep
translation, even if you have only opened the original analysis. These requests
share the daily cap with other paid calls. When the model is unavailable or the cap
is spent, chat explains why beside Retry and never switches models.

The defaults request priority processing from OpenAI and the lowest reasoning
effort the model accepts.
With the default model that makes the article start within a second and finish
in under ten; a larger model on the same parameters can take longer. Pointing
`ECHOWORDS_DETAIL_MODEL` at another provider means
writing that provider's parameters into `ECHOWORDS_DETAIL_PARAMS`, or `{}` for
its defaults.

## AnkiWeb

Set `ECHOWORDS_ANKIWEB_USER` and `ECHOWORDS_ANKIWEB_PASSWORD` and leave
`ECHOWORDS_ANKI_SYNC=true`. On the first run the headless collection performs a
full download of the existing account collection before any local card is added.
The password is used once to obtain a sync key; the key is then kept under
`ECHOWORDS_DATA_DIR` and reused.

Keep outbound HTTPS unrestricted for `*.ankiweb.net`: AnkiWeb redirects sync to
numbered shards, so allowing only `sync.ankiweb.net` fails intermittently.

A self-hosted Anki sync server can be selected with `ECHOWORDS_SYNC_ENDPOINT`
instead.
