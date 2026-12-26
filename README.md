# Repository Coverage

[Full report](https://htmlpreview.github.io/?https://github.com/andgineer/echo-words/blob/python-coverage-comment-action-data/htmlcov/index.html)

| Name                                 |    Stmts |     Miss |   Cover |   Missing |
|------------------------------------- | -------: | -------: | ------: | --------: |
| src/echo\_words/\_\_about\_\_.py     |        2 |        0 |    100% |           |
| src/echo\_words/anki.py              |      573 |       30 |     95% |128, 144, 229, 236, 243, 259, 405, 430, 453, 531, 572, 723, 759-761, 791, 811, 834, 853, 876, 881, 924, 993, 1068-1069, 1076-1077, 1103-1105 |
| src/echo\_words/answer\_reading.py   |       59 |        1 |     98% |       109 |
| src/echo\_words/api.py               |      420 |       18 |     96% |103, 148, 176, 197, 237, 480-481, 491-492, 552-554, 558, 649, 653-654, 672-673 |
| src/echo\_words/api\_backend.py      |       17 |        0 |    100% |           |
| src/echo\_words/attestation.py       |       58 |        3 |     95% |41, 60, 112 |
| src/echo\_words/audio.py             |      262 |       21 |     92% |78, 80-82, 123, 127, 134-137, 147-148, 201-202, 404, 449-453, 459 |
| src/echo\_words/backend.py           |      322 |        3 |     99% |440, 611-614 |
| src/echo\_words/broker.py            |       36 |        0 |    100% |           |
| src/echo\_words/card.py              |      344 |       19 |     94% |156-157, 211-212, 291-301, 306, 349, 354, 405, 417, 427, 549, 642, 662, 718, 739 |
| src/echo\_words/config.py            |       52 |        0 |    100% |           |
| src/echo\_words/events.py            |       34 |        0 |    100% |           |
| src/echo\_words/follow\_up.py        |       84 |        1 |     99% |       170 |
| src/echo\_words/history.py           |      108 |        0 |    100% |           |
| src/echo\_words/i18n.py              |       23 |        0 |    100% |           |
| src/echo\_words/jobs.py              |       59 |        0 |    100% |           |
| src/echo\_words/language\_catalog.py |       22 |        0 |    100% |           |
| src/echo\_words/languages.py         |      274 |        2 |     99% |  110, 460 |
| src/echo\_words/lexicon.py           |      116 |        1 |     99% |       205 |
| src/echo\_words/llm\_backend.py      |       63 |        0 |    100% |           |
| src/echo\_words/logs.py              |       14 |        0 |    100% |           |
| src/echo\_words/main.py              |       34 |        0 |    100% |           |
| src/echo\_words/pipeline.py          |      575 |       26 |     95% |126, 136, 201, 339, 372, 376, 500, 632, 642-643, 700, 729-730, 888-889, 938, 1072, 1089, 1121, 1124, 1142-1145, 1154, 1158 |
| src/echo\_words/prompt.py            |      253 |        1 |     99% |       790 |
| src/echo\_words/recordings.py        |       96 |        8 |     92% |81-84, 125-128 |
| src/echo\_words/reverse\_lookup.py   |       61 |        2 |     97% |    36, 86 |
| src/echo\_words/sanitizer.py         |       89 |        0 |    100% |           |
| src/echo\_words/segments.py          |      108 |        6 |     94% |45, 77, 110, 114, 137, 209 |
| src/echo\_words/voices.py            |        9 |        0 |    100% |           |
| **TOTAL**                            | **4167** |  **142** | **97%** |           |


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