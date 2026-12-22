---
name: build-from-books
description: "Turn an idea from the user's book library (bookshelf MCP) into real work on an existing open-source project: pins down the technique from the books, searches GitHub for active repos where it is missing or wanted, vets them (license, AI policy, whether outside PRs get merged), proposes 2-3 concrete builds with a before/after measurement, and on approval forks and sets up the work with a build log in ~/knowledge/build. Use when the user invokes /build-from-books, or asks for a project, contribution or fork to apply something from the books or from a /study-books topic."
---

# Build from the books

Find one worthwhile thing to build on an existing project, where an idea from the books makes a measurable difference. Worthwhile means: the project is alive, people use it, the change is wanted or clearly missing, it fits the user's goals (ask if you don't know them), and it can be shown with numbers.

## 1. Pin down the idea

- Take the concept from the user, from a `/study-books` file in `~/knowledge/study/` (prefer subskills at level 3+), or ask which one.
- `search_books` / `read_around` until you can state: the technique, when it helps and when not, and **how the books say to measure it**. Cite `Title, ch. N`.
- If the books disagree or are thin, say so; it narrows what to build.

## 2. Find candidate repos

Use `gh` (read-only at this stage):
- `gh search issues "<concept terms>" --state open --label "help wanted"` (also `good first issue`, `enhancement`, and no label): an open issue asking for it is the strongest signal.
- `gh search repos "<concept terms>" --sort stars` with `--language` matching the user's stack . Also look at the projects the user already builds on.
- Keep repos pushed to in the last 90 days, roughly 200–30k stars (used, but small enough to accept outside work), with an OSI license.

## 3. Vet the top 3–5

For each, check and note:
- **License** allows forking and derivatives. No license means all rights reserved: drop it.
- **CONTRIBUTING and AI policy.** Many projects ban AI-written PRs or require disclosure. Report it; the user decides, and their no-co-author rule does not override a project's disclosure rule.
- **Outside PRs get merged:** `gh pr list -R owner/repo --state merged --limit 30` and check authors and time to merge. Unanswered PRs from strangers mean low odds.
- **The gap is real:** search the code (`gh search code -R`, or a shallow clone into the scratchpad) to confirm the feature is missing or weak, with `file:line`. During vetting a clone is untrusted: read it, never install or run it.

## 4. Propose

Give 2–3 options, best first, each with:
- **Book principle → gap in the repo (`file:line`) → change → measurement** (the before/after number, e.g. hit@5 on a small labeled set, latency, attack success rate).
- **Mode:** *contribute* (upstream PR, best when an issue exists and maintainers merge outside work) or *fork and extend* (own portfolio project on top, best when upstream is slow or the idea is too big for one PR).
- Size of the first deliverable (aim for 3–10 days), acceptance odds, and why it is worth it for the user's career.

Recommend one. Then stop and let the user choose.

## 5. Set up (only after the user approves)

Ask before each outward action, naming it: forking, commenting on an issue to claim it, pushing, opening a PR. Never contact maintainers on the user's behalf without that approval.
- Fork and clone: `gh repo fork owner/repo --clone` into the user's projects folder (ask where, the first time).
- Branch `feat/<slug>`. Create the repo's `CLAUDE.md` if it has none, but keep it out of upstream PRs (add it to `.git/info/exclude`).
- First commit is the measurement harness (baseline numbers before the change), so the result is provable.
- Follow the repo's and the user's conventions for commits.
- Never put book text in the repo. Citing a book by title in a PR or README is fine; quotes beyond a sentence are not.

## 6. Build log

`~/knowledge/build/<slug>.md`, created at setup and updated after each work session:

```markdown
# <What is being built> on <owner/repo>
Mode: contribute | fork · Status: proposed | active | PR open | merged | dropped · Started: YYYY-MM-DD
Fork: <local path> (branch feat/<slug>) · Upstream issue/PR: <url>

## Idea from the books
<technique, Title ch. N citations, how they say to measure it>

## Why this repo
<license, AI policy, merge odds, the gap at file:line>

## Measurement
| Run | Date | Metric | Value |
|---|---|---|---|

## Decisions
- YYYY-MM-DD: <decision and why>

## Resume here
<exact next step>
```

When the user returns ("continue the build", "what am I building"), read the log first and resume from "Resume here". If a matching `/study-books` topic exists, mention which subskills this build exercises.
