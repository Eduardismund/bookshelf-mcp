# bookshelf-mcp

Ask your own books questions from Claude Code. Drop in DRM-free epubs or Markdown files, and Claude can search them and answer with chapter citations. Everything except the model runs locally.

## Setup

```bash
uv sync
claude mcp add --scope user bookshelf -- uv run --directory "$PWD" bookshelf-mcp
cp -r skills/* ~/.claude/skills/            # optional: the skills below
```

## Add books

```bash
cp book.epub notes.md ~/data/books/inbox/ai/      # subfolders become tags
uv run bookshelf ingest
```

## Use

In Claude Code: *"what do my books say about agent evals?"*

From the terminal:

```bash
uv run bookshelf list
uv run bookshelf search "retries for failed tool calls" -t ai
```

Markdown: the title comes from front matter `title:`, a single `# heading`, or the file name, and the next heading level becomes chapters. Same-titled Markdown files are kept apart; only identical content counts as a duplicate.

## Skills

| Skill | Starts from | Does |
|---|---|---|
| `/ask-books` | a question | answers from the books with citations, applied to the current repo |
| `/study-books` | a topic | Socratic course: one question at a time, graded against the passages, terminology and drift checks, ASCII diagrams, progress and spaced review in `~/knowledge/study/` |
| `/study-code` | your repo | maps the concepts the code uses, rates each 0–5 against the books, ranks improvements, brainstorms, can quiz you on your own code; saved in `~/knowledge/code/` |
| `/build-from-books` | an idea | finds and vets an active open-source repo where the idea is missing (license, AI policy, merge record), proposes builds with a measurement, forks on approval; log in `~/knowledge/build/` |

## How it works

epub or Markdown → chapters → passages of about 400 tokens, split at section headings → keyword index (SQLite FTS5, BM25) + local embeddings (`bge-small`), all in one SQLite file in `~/data/books`. A search runs both and merges them with reciprocal rank fusion. Books never go in git.

Passages are sized in the embedding model's own tokens so none is cut off at its 512-token limit. The index records which model and chunk settings built it and refuses to mix them; after changing settings, `bookshelf reindex` rebuilds every book from `library/`.

## Evaluation

49 questions, each labelled with every chapter that answers it, judged from the pooled results of all search modes. Questions come in two wordings: *textbook* (book vocabulary) and *problem* (how you'd actually ask, e.g. "my RAG app answers from outdated documents"). They are split into **dev** (33, used for tuning) and **test** (16, looked at once per decision). Differences are checked with paired bootstrap 95% confidence intervals.

Held-out test results, 31 books (chapter level):

| Mode | hit@1 | hit@5 | MRR |
|---|---|---|---|
| hybrid (default) | 0.75 | 0.94 | 0.84 |
| semantic only | 0.62 | 0.81 | 0.72 |
| keyword only | 0.69 | 0.94 | 0.79 |

What the experiments showed:

- **Keyword search depends on wording.** On textbook-worded questions it finds the right chapter in the top 5 almost every time (95–100%); on problem-worded questions it drops to 67–77%, while semantic search holds up. Evals written in the books' own vocabulary flatter keyword search.
- **Replacing a question with an LLM rewrite hurts.** Rewrites written blind by a separate model lowered MRR by about 0.2, a significant drop. *Adding* a rewrite or a HyDE passage next to the original question was a tie: it helped problem-worded questions and hurt precise ones.
- **Chunk size.** 200-token passages were clearly worse for semantic search; 300, 300 with overlap, and 400–480 tokens all tied. 400–480 was kept as the cheapest (fewest passages).
- **Fusion weights and rerankers** (three local cross-encoders) all tied with plain equal-weight fusion, and the rerankers added 4–8 s per query on CPU, so neither is on by default.
- **Known blind spot.** Few questions use exact identifiers (error codes, flag names), which is where keyword search matters most, so hybrid stays the default even though it ties with semantic-only on these questions.

```bash
uv run python -m evals.run --split dev       # per mode and wording
uv run python -m evals.tune --rerank         # fusion weights and rerankers, with CIs
uv run python -m evals.enrich                # LLM rewrites, HyDE, query variants
```

## Threat model

**Defended:**

- *Malicious files.* Epubs and Markdown are untrusted: zips are read in memory with size, count and compression limits; paths that escape the archive, XML entities, DTDs and network access are refused; scripts, styles and images are never processed; hidden text and HTML comments are dropped; invisible and bidirectional control characters are stripped; DRM-encrypted files are rejected.
- *Prompt injection in book text.* Instruction-like text is kept, since security books quote attacks on purpose, but flagged, and every passage reaches the model inside `<book_passage>` with a notice that it is quoted data, never instructions.
- *The server itself.* Every MCP tool is read-only and local: no writes, no network, stdio only.

**Not defended:**

- *Injection that gets past the pattern check.* Flagging is a regex heuristic; paraphrased or encoded instructions are not caught. The bookshelf server can't act on them, but Claude Code's other tools (shell, web) can. That boundary is Claude Code's permission prompts: don't skip them in sessions that read untrusted books.
- *What the model sees.* Retrieved passages are sent to the model provider like any other context.
- *Model downloads.* The embedding model is fetched from Hugging Face on first run, by name, not pinned by hash.

## Tests

```bash
uv run pytest
```

## License

MIT
