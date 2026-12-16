# bookshelf-mcp

Ask your own books questions from Claude Code. Drop in DRM-free epubs, and Claude can search them and answer with chapter citations. Everything except the model runs locally.

## Setup

```bash
uv sync
claude mcp add --scope user bookshelf -- uv run --directory "$PWD" bookshelf-mcp
cp -r skills/ask-books ~/.claude/skills/    # optional: the /ask-books skill
```

## Add books

```bash
cp book.epub ~/data/books/inbox/ai/      # subfolders become tags
uv run bookshelf ingest
```

## Use

In Claude Code: *"what do my books say about agent evals?"*

From the terminal:

```bash
uv run bookshelf list
uv run bookshelf search "retries for failed tool calls" -t ai
```

## How it works

epub → chapters → ~350-word passages → keyword index + local embeddings, all in one SQLite file in `~/data/books`. Searches combine both. Books never go in git.

## Safety

Epubs are treated as untrusted: no scripts, no XML entities, no hidden text, no DRM files. Text that looks like a prompt injection is flagged and passed to Claude as a quote, never as an instruction.

## Tests

```bash
uv run pytest
uv run python -m evals.run
```

The evals are 30 questions, each listing every book chapter that answers it well. Current results over 27 books: hybrid search finds a correct chapter in the top 5 for 93% of questions and ranks one first for 80%.

## License

MIT
