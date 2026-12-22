# bookshelf-mcp

Local hybrid search (SQLite FTS5 BM25 + fastembed `bge-small` vectors, fused with RRF) over epubs, served to Claude Code as the `bookshelf` MCP server. The `ask-books` skill in `~/.claude/skills/ask-books` sits on top of it.

## Commands

- `uv run pytest`: tests, keep them passing
- `uv run python -m evals.run [--split dev|test]`: retrieval hit rate@1/@5 and MRR per mode and question style; rerun after any chunking or search change
- `uv run python -m evals.tune [--rerank]`: compare fusion weights and rerankers on dev
- `uv run bookshelf ingest | reindex | list | search | tag | chapters | flagged | remove`: CLI
- `uv run bookshelf-mcp`: the server (stdio)

## Layout

- `bookshelf/epub.py`: safe epub parsing (zip limits, no XML entities, hidden text and DRM checks)
- `bookshelf/markdown.py`: Markdown reader producing the same `Book`/`Block` structure; inline HTML sanitized outside code spans, comments dropped
- `bookshelf/chunk.py`: blocks → passages by section, sized in embedding-model tokens (`BOOKSHELF_CHUNK_TARGET/MAX/OVERLAP`) so none is truncated; skips front and back matter
- `bookshelf/store.py`: SQLite schema, embeddings, weighted RRF hybrid search, optional reranker, tags; `meta` records the model and chunking the index was built with
- `bookshelf/ingest.py`: inbox → index; picks a reader by extension (`READERS`); subfolders become tags. A new format = a reader returning `Book`, registered in `READERS`, with tests
- `bookshelf/server.py`: MCP tools; their docstrings are what the model sees
- `bookshelf/render.py`: wraps passages in `<book_passage>` as untrusted data
- `skills/*/SKILL.md`: public, generic copies of the skills (ask-books, study-books, study-code, build-from-books); keep them free of personal details
- `evals/questions.jsonl`: one question per line with `accept` (`[book slug, chapter substring]` pairs), `split` (`dev` or `test`) and `style` (`textbook` wording or `problem` wording). Accept every chapter that genuinely answers it, judged from a pool of all three modes' results, and never add a pair just to turn a miss into a hit

## Rules

- Book data lives in `~/data/books` (`BOOKSHELF_HOME`), never in the repo: no epubs, no `.db`, no book text in tests or evals.
- Epubs are untrusted input. Never extract them to disk, resolve XML entities or render scripts, and never weaken a check in `epub.py` without a test.
- Stay source-agnostic: take titles from metadata, never from file names, and keep no store- or person-specific code.
- Changing chunking settings means `bookshelf reindex` (rechunks every book from `library/`); the index refuses a mismatched model or chunking. Try settings on a copy of the index first (`BOOKSHELF_HOME` pointing at a scratch dir).
- Tune only on the `dev` split; look at `test` once per decision, and never move a question between splits.
- mcp SDK is 2.x (`MCPServer`, not `FastMCP`).
- Minimal comments, no docstrings except on MCP tools.
