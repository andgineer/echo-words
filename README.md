# Repository Coverage

[Full report](https://htmlpreview.github.io/?https://github.com/andgineer/echo-words/blob/python-coverage-comment-action-data/htmlcov/index.html)

| Name                                 |    Stmts |     Miss |   Cover |   Missing |
|------------------------------------- | -------: | -------: | ------: | --------: |
| src/echo\_words/\_\_about\_\_.py     |        2 |        0 |    100% |           |
| src/echo\_words/anki\_maintenance.py |      171 |        5 |     97% |66, 82, 220, 245, 268 |
| src/echo\_words/anki\_notes.py       |       94 |        4 |     96% |95, 184-186 |
| src/echo\_words/anki\_store.py       |      261 |       15 |     94% |128, 279, 315-317, 347, 367, 390, 409, 432, 437, 461-462, 469-470 |
| src/echo\_words/anki\_sync.py        |       78 |        6 |     92% |71, 78, 85, 101, 132, 177 |
| src/echo\_words/answer\_reading.py   |       59 |        1 |     98% |       109 |
| src/echo\_words/answering.py         |      289 |        9 |     97% |167-168, 183, 191, 221, 272, 521, 543, 546 |
| src/echo\_words/api.py               |       64 |        1 |     98% |        68 |
| src/echo\_words/api\_backend.py      |       17 |        0 |    100% |           |
| src/echo\_words/api\_languages.py    |       83 |        1 |     99% |       134 |
| src/echo\_words/api\_status.py       |       64 |        5 |     92% |50, 54-55, 73-74 |
| src/echo\_words/api\_words.py        |      185 |        6 |     97% |238-240, 244, 297, 318 |
| src/echo\_words/attestation.py       |       63 |        3 |     95% |41, 60, 122 |
| src/echo\_words/audio.py             |      262 |       21 |     92% |78, 80-82, 123, 127, 134-137, 147-148, 201-202, 404, 449-453, 459 |
| src/echo\_words/backend.py           |      325 |        3 |     99% |446, 633-636 |
| src/echo\_words/broker.py            |       36 |        0 |    100% |           |
| src/echo\_words/card.py              |      344 |       19 |     94% |156-157, 211-212, 291-301, 306, 349, 354, 405, 417, 427, 549, 642, 662, 718, 739 |
| src/echo\_words/card\_controls.py    |       63 |        0 |    100% |           |
| src/echo\_words/config.py            |       52 |        0 |    100% |           |
| src/echo\_words/detail.py            |      111 |        3 |     97% |76, 80, 176 |
| src/echo\_words/events.py            |       34 |        0 |    100% |           |
| src/echo\_words/follow\_up.py        |       84 |        1 |     99% |       170 |
| src/echo\_words/history.py           |      117 |        0 |    100% |           |
| src/echo\_words/i18n.py              |       23 |        0 |    100% |           |
| src/echo\_words/jobs.py              |       66 |        0 |    100% |           |
| src/echo\_words/language\_catalog.py |       22 |        0 |    100% |           |
| src/echo\_words/language\_route.py   |       83 |        0 |    100% |           |
| src/echo\_words/languages.py         |      274 |        2 |     99% |  110, 460 |
| src/echo\_words/lexicon.py           |      116 |        1 |     99% |       205 |
| src/echo\_words/llm\_backend.py      |       63 |        0 |    100% |           |
| src/echo\_words/logs.py              |       14 |        0 |    100% |           |
| src/echo\_words/main.py              |       35 |        0 |    100% |           |
| src/echo\_words/pipeline.py          |      122 |        4 |     97% |36, 46, 125, 263 |
| src/echo\_words/prompt.py            |      253 |        1 |     99% |       790 |
| src/echo\_words/recordings.py        |       98 |        8 |     92% |91-94, 135-138 |
| src/echo\_words/reverse\_lookup.py   |       61 |        2 |     97% |    36, 86 |
| src/echo\_words/sanitizer.py         |       89 |        0 |    100% |           |
| src/echo\_words/segments.py          |      108 |        6 |     94% |45, 77, 110, 114, 137, 209 |
| src/echo\_words/submissions.py       |       87 |        1 |     99% |       139 |
| src/echo\_words/voices.py            |        9 |        0 |    100% |           |
| **TOTAL**                            | **4381** |  **128** | **97%** |           |


## Setup coverage badge

Below are examples of the badges you can use in your main branch `README` file.

### Direct image

[![Coverage badge](https://raw.githubusercontent.com/andgineer/echo-words/python-coverage-comment-action-data/badge.svg)](https://htmlpreview.github.io/?https://github.com/andgineer/echo-words/blob/python-coverage-comment-action-data/htmlcov/index.html)

This is the one to use if your repository is private or if you don't want to customize anything.

### [Shields.io](https://shields.io) Json Endpoint

[![Coverage badge](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/andgineer/echo-words/python-coverage-comment-action-data/endpoint.json)](https://htmlpreview.github.io/?https://github.com/andgineer/echo-words/blob/python-coverage-comment-action-data/htmlcov/index.html)

Using this one will allow you to [customize](https://shields.io/endpoint) the look of your badge.
It won't work with private repositories. It won't be refreshed more than once per five minutes.

### [Shields.io](https://shields.io) Dynamic Badge

[![Coverage badge](https://img.shields.io/badge/dynamic/json?color=brightgreen&label=coverage&query=%24.message&url=https%3A%2F%2Fraw.githubusercontent.com%2Fandgineer%2Fecho-words%2Fpython-coverage-comment-action-data%2Fendpoint.json)](https://htmlpreview.github.io/?https://github.com/andgineer/echo-words/blob/python-coverage-comment-action-data/htmlcov/index.html)

This one will always be the same color. It won't work for private repos. I'm not even sure why we included it.

## What is that?

This branch is part of the
[python-coverage-comment-action](https://github.com/marketplace/actions/python-coverage-comment)
GitHub Action. All the files in this branch are automatically generated and may be
overwritten at any moment.