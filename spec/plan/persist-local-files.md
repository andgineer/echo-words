# Save local deployment settings and experiment results

Status: waiting for confirmation. Nothing below has been done. This file is itself uncommitted.

## Problem
Git ignores these, so a fresh clone does not have them:

- **`.deploy/.env`**: API keys, the AnkiWeb login, the deploy host and the data folder. Deployment needs it.
- **`experiments/.bench*`**: 121 result folders, 68 MB. They are the raw output of paid or rate-limited model runs. The specs keep the conclusions and do not refer to these folders by name.
- Curated results already have a place in Git: `experiments/results/`.

`_static/` and `allure-results/` are generated and are not worth keeping.

## Options
- **Bitwarden for settings, one archive for results:** the raw answers stay available for later comparisons.
- **Settings only:** conclusions remain in the specs, raw answers are lost.
- **Commit the results:** everything is in Git, but this public repository grows by 68 MB.

| Situation | Settings and archive | Settings only | Commit everything |
|---|---|---|---|
| Deploying from the new laptop | Works | Works | Works, settings still separate |
| Comparing a new model with old answers | Possible | Repeat the old runs | Possible |
| Cost | One archive | None | 68 MB in history, needs a content review |

## Recommendation
**Bitwarden and one OneDrive archive.** The archive is small, while repeating the runs costs money and may give different answers.

## Steps after confirmation
1. You save `.deploy/.env` as a Bitwarden secure note.
2. Create `echo-words-bench-<date>.tar.zst` from `experiments/.bench*` in the OneDrive backup folder.
3. Verify: the archive lists 121 folders and its file count matches.
4. Delete this plan once that is done, as the project rules require.

## Confirm
Save the settings in Bitwarden and archive the 121 result folders to OneDrive?
