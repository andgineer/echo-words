# Spelling suggestions for every language

**Open · both steps implemented and measured. Step 2 awaits review, and its time and memory on the server are unmeasured.** The operator approved Hunspell on
2 January 2027 and rejected a fixed list of languages.

After a refusal the app offers Wiktionary headwords and Wikipedia
spellings. A hard-coded table of English, German and Serbian switches all of
it off for every other tab. Title and text search also miss easy typos.

## Evidence, 2 January 2027

- With eight languages added to the table and nothing else changed
  (fr es it pl nl bg fi tr), the reader recognised 39 of 40 everyday words.
  `parce` was the miss. `felis` led to `feliz`, `gelukig` to `gelukkig`,
  `щаслив` to `щастлив`.
- Native Hunspell through the `chunspell` package, with the npm
  `dictionary-*` files, put the right word in its first three suggestions for
  30 of 33 typos in en, de and sr. These include `wierd`, `zelezo` and `сутрда`,
  which the searches miss. It missed `kucha` and both scripts of `zvizdovki`.
  One dictionary peaked at 19–32 MiB, loaded in at most 0.05 s and took at
  most 60 ms a word.
- Hunspell invents too: `Rotmus` for `Rytmus`, `corruptible` for `blorptium`.
  It accepts `Löffelangst` and the Serbian `мозда`.
- LanguageTool's public service forbids automated requests and lacks Serbian.
  Exa returns pages, not corrections.

## Step 1. Remove the language table

- Derive the Wiktionary section and template code from the language
  directory for every language in it. Special cases are data, only where
  Wiktionary differs: Serbian, Croatian and Bosnian share Serbo-Croatian, and
  Norwegian is split into Bokmål and Nynorsk. Verify each directory language
  against real pages.
- For Serbo-Croatian the regional labels that exclude a sense depend on which of
  the three languages is being learned.
- A language with no usable section, or configured by hand outside the
  directory, still gets Wikipedia matches and the web search link.
- Explicit form links stay German only, where the format was verified.
- Measure every directory language on a few everyday words plus typos,
  and negatives in a sample. Pin real pages for several added languages.

## Step 2. Add Hunspell

- Merge its suggestions with the fuzzy titles before the existing headword
  check, so only confirmed words can become cards. Unconfirmed ones are not
  shown. Keep the shared budget, ranking, labels and the first three.
- A suggestion may be a phrase or hyphenated split: drop those.
- No list of supported languages in the code beyond what the dictionary source
  itself offers. A language without a dictionary works as in step 1.
- Dictionaries are data with their own licences (several GPL): fetch pinned
  files as the Piper voices are, never ship them in the package. A missing or
  broken dictionary never breaks a lookup.
- Load on demand and keep few in memory: the server has 1 GB. Never block the
  event loop.
- Measure the 33 typos, held-out typos in at least six languages, and memory.

## Done

Both steps reviewed, gates green, decisions moved to the specs, this file
deleted. No prompt or answer parsing changes, so no model bench is due.
