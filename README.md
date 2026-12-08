# mex-report: Martian Explainer as a standalone HTML report

A portable agent skill that applies [Martian Explainer](https://github.com/evilmartians/martian-explainer)'s
approach and prompts (explain a change by *aspects*: high level, bugfix root cause, data, UI,
architecture, blast radius, compromises, simpler alternatives) and saves the result as **one
self-contained, clickable HTML file**: the same Review → aspect details → Code pages mex opens in the
browser, with no server, so you can open it later, attach it to a PR or send it to someone.

Needs only `python3` (3.8+) and `git`. Works with any agent that loads `SKILL.md` skills.

## Install

```sh
# Claude Code (all projects)
ln -s "$PWD/skills/mex-report" ~/.claude/skills/mex-report
# Codex
ln -s "$PWD/skills/mex-report" ~/.codex/skills/mex-report
```

## Use

`/mex-report` (or "make an explainer report of …") with what to review: `uncommitted changes`,
`this branch`, `PR 12`, `last 3 commits`, `commit abc123`, optionally `diff-only`.
The report lands in `.mex-report/<target>/report.html` and opens in the browser.

Customize the prompt per project by putting your own `.mex/aspects.md` in it (the same file
`/mex:customize` creates for mex, so the two share overrides).

## What is in the skill

| file | what |
|---|---|
| `SKILL.md` | the agent instructions (mex's `SKILL.md`, steps 1–2, with "build the report" instead of the live UI) |
| `aspects.md` | mex's prompt, verbatim apart from the CLI name |
| `report.py` | `start` (collect the diff), `aspect` (validate + save, as `mex aspect`), `build`, `selftest` |
| `template.html` | the report page; `marked.min.js` is inlined into it at build time |

## Differences from mex

The report is static, so what needs the live server is left out: comment threads, agent answers,
"Finish review", viewed marks, the Decisions page (breadcrumbs) and incremental follow-up rounds
(`aspects-followup.md` relies on the threads of the previous round). Starting the same target again
replaces the review. Mermaid diagrams load from a CDN when online and stay readable as source offline.
Changed binary images are not shown before/after.

Prompts © Evil Martians, MIT (see `skills/mex-report/LICENSE-martian-explainer`).
