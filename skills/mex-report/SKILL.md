---
name: mex-report
description: Martian Explainer, standalone - explain a code change by aspects (high level, bugfix root cause, data, UI, architecture, blast radius, compromises, simpler alternatives) and save it as one self-contained, clickable HTML report. Use when the user asks for /mex-report or an explainer report of uncommitted changes, this branch, a PR, a commit or the last N commits.
argument-hint: "[what to review] [diff-only]"
---

Explain the change described by the arguments (or by the user's request) from several aspects and save the result as a single HTML file the reviewer opens in a browser and can share. The report is the output of this skill; keep your chat messages to one or two lines.

`report.py` sits in the same directory as this `SKILL.md`; call it by its absolute path (written `report.py` below) with `python3`, from the root of the project being reviewed. It needs only Python 3 and git.

## 1. Start the review

Turn the request into a target (a stable name for what is reviewed), a base and a head, and run `report.py start` with a short human subject. The script takes the diff from git itself. An empty request is `uncommitted changes`; when that fails on an empty diff, it is `this branch`.

| request | target | base | head | subject |
|---|---|---|---|---|
| uncommitted changes, my changes, working tree | `uncommitted` | `HEAD` | `WORKTREE` | `uncommitted changes` |
| this branch | `branch-<name>` | `MAIN` (the script takes `main`, or `master` where there is no `main`) | `HEAD` | `branch <name>` |
| last N commits | `last-N-commits` | `HEAD~N` | `HEAD` | `last N commits` |
| commit X | `commit-X` | `X~1` | `X` | `commit X: <first line of its message>` |
| this PR, PR N | `pr-N` | `origin/<baseRefName>` | `<headRefOid>` | `PR #N: <title>` |

```
python3 report.py start "uncommitted changes" --target uncommitted --base HEAD --head WORKTREE
```

The branch name is the checked-out one; when you do not know it, put `git branch --show-current` into the same command (`b=$(git branch --show-current); ... --target "branch-$b"`).

For a PR, first `gh pr view [N] --json number,title,baseRefName,headRefName,headRefOid`, then `git fetch origin <baseRefName> pull/N/head` so both commits exist locally.

Anything else that is a valid `git diff` argument (staged changes: `--cached`) is piped instead, with no `--base`:

```
git diff --cached | python3 report.py start "staged changes" --target staged
```

If the request contains the word `diff-only`, add `--diff-only`: the report then has no aspects, only the code diff; go straight to step 3. The word `diff` by itself is part of the description (`review the main vs current branch diff` is a normal review of this branch).

`report.py start` prints the review directory (e.g. `.mex-report/branch-iterate`), the prompt file it copied there and the exact numbered list of aspects to write. Starting the same target again replaces the earlier review. It fails on an empty diff; then tell the user there is nothing to review and stop. With `--head WORKTREE` the diff includes untracked files that are not ignored; a piped diff and a `--head <rev>` review do not, so if `git status --short` lists `??` entries, mention in your final message that they were not reviewed.

## 2. Write the aspects

Read `aspects.md` in the review directory. It is the prompt: the text before the first `##` is the rules and the output format, every `##` is one aspect to write. (A project can override it with its own `.mex/aspects.md`, which `start` then copies instead.) Read `diff.patch` there. Read the source files around the change when you need them to understand it, but explain the change, not the files.

Write the aspects in the order `start` printed them, one at a time, and save each through the script, never by writing the file yourself:

```
python3 report.py aspect .mex-report/<target> NN <<'EOF'
# <question>
...
EOF
```

`NN` is the aspect's number. The command checks the aspect file format, that every `@diff` reference matches changed lines and that every referenced `media/` file exists, and saves the aspect only then; otherwise it saves nothing and prints what is wrong. Fix it and run the command again; do not move on to the next aspect until it is saved. To change a saved aspect, save it again the same way. To regenerate one aspect of an existing review, save just that one and build again.

Format reminders (the full rules are in `aspects.md`):
- `# <question>` first, then the summary, then a line with `---` (with an empty line before it), then the details. The `---` line is required in every aspect that has text, whatever its own instructions say about the summary and the details; it is the only way the report tells them apart.
- An aspect with nothing to show for this change is the `# <question>` line alone; the report leaves it out. Still save it.
- `![caption](media/name.png)` on its own line embeds a screenshot or video saved into `media/` of the review directory (it is inlined into the HTML). Capture them only for the UI aspect, only when the project gives you a way to, and before saving that aspect.
- `@diff path:from-to` on its own line embeds that part of `diff.patch`. Line numbers are new-file numbers: take them from the hunk headers `@@ -old,len +new,len @@` and count from `new`. Every range must contain changed lines.

## 3. Build the report

```
python3 report.py build .mex-report/<target> --open
```

It writes `report.html` into the review directory: one self-contained file with the aspects (summaries on the Review page, each opening its details with the code inline) and a Code page with the whole diff and a file tree. Screenshots are embedded; diagrams are drawn with Mermaid from a CDN when online and stay readable as source offline. `--open` opens it in the default browser; drop it when there is no browser (a container, CI) .

End with one or two lines: the absolute path of `report.html` printed by `build`, any warnings it printed, and the untracked files left out (if any).
