# bookshelf-mcp

Local hybrid search (SQLite FTS5 BM25 + fastembed `bge-small` vectors, fused with RRF) over epubs, served to Claude Code as the `bookshelf` MCP server. The `ask-books` skill in `~/.claude/skills/ask-books` sits on top of it.

## Commands

- `uv run pytest`: tests, keep them passing
- `uv run python -m evals.run`: retrieval recall@k and MRR; rerun after any chunking or search change
- `uv run bookshelf ingest | list | search | tag | chapters | flagged | remove`: CLI
- `uv run bookshelf-mcp`: the server (stdio)

## Layout

- `bookshelf/epub.py`: safe epub parsing (zip limits, no XML entities, hidden text and DRM checks)
- `bookshelf/markdown.py`: Markdown reader producing the same `Book`/`Block` structure; inline HTML sanitized outside code spans, comments dropped
- `bookshelf/chunk.py`: blocks → ~350-word passages by section; skips front and back matter
- `bookshelf/store.py`: SQLite schema, embeddings, hybrid search, tags
- `bookshelf/ingest.py`: inbox → index; picks a reader by extension (`READERS`); subfolders become tags. A new format = a reader returning `Book`, registered in `READERS`, with tests
- `bookshelf/server.py`: MCP tools; their docstrings are what the model sees
- `bookshelf/render.py`: wraps passages in `<book_passage>` as untrusted data
- `skills/ask-books/SKILL.md`: public, generic copy of the skill; keep it free of personal details
- `evals/questions.jsonl`: one question per line with `accept`, a list of `[book slug, chapter substring]` pairs; accept every chapter that genuinely answers it, and never add a pair just to turn a miss into a hit

## Rules

- Book data lives in `~/data/books` (`BOOKSHELF_HOME`), never in the repo: no epubs, no `.db`, no book text in tests or evals.
- Epubs are untrusted input. Never extract them to disk, resolve XML entities or render scripts, and never weaken a check in `epub.py` without a test.
- Stay source-agnostic: take titles from metadata, never from file names, and keep no store- or person-specific code.
- Changing chunking or the embedding model means re-ingesting: `bookshelf remove` each book, move `library/*.epub` back to `inbox/`, `bookshelf ingest`.
- mcp SDK is 2.x (`MCPServer`, not `FastMCP`).
- Minimal comments, no docstrings except on MCP tools.
