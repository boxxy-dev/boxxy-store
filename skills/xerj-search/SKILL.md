---
name: XERJ Code and Docs Search
description: Use the local XERJ MCP server (LEANE wire search, symbol definitions, and Corpus Hub) for fast, low-token code, doc, log, and library lookups.
triggers:
  - xerj
  - autoindex
  - corpus hub
  - reference corpus
  - search codebase
  - search docs
  - search logs
  - find definition
  - index folder
  - index repo
pinned: false
---
# XERJ Code & Docs Search Instructions

When the user has the **XERJ** MCP server enabled in Boxxy, prefer XERJ over repeated `grep_search` / `glob_search` loops whenever searching indexed workspaces, non-code documents (PDF, DOCX, CSV, JSONL, SQLite, logs, mbox), or pinned third-party libraries on Corpus Hub.

> If `xerj_search` / `xerj_def` are not directly in your tool list, check `search_mcp_tools` (the user may not have enabled **Always Inline Tools** on the XERJ MCP server yet).

---

## 1. Tool Selection: XERJ vs. Built-In Boxxy Tools

1. **Symbol / Definition Lookup → `xerj_def` first:**
   - Use `xerj_def` for functions, structs, traits, classes, SQL DDL, Protobuf, OpenAPI, or config keys. It returns `file:line` and the verbatim declaration in one compact call.
2. **Code, Docs, & Log Discovery → `xerj_search` (or `xerj_batch_search`) first:**
   - Query with 2–4 concrete keywords or identifiers. Keep the default LEANE wire output (`format: "leane_passage"`) to save context tokens, or pass `format: "leane"` for `file:line` locators only.
   - When looking up several independent identifiers or questions at once, use `xerj_batch_search` to avoid extra round-trips.
   - Use `xerj_map` when exploring an unfamiliar indexed dataset so you use real field names instead of guessing (autoindexed `ax-*` indices return `400` on unknown fields).
3. **Third-Party Libraries & Specs → Corpus Hub (`xerj_hub_find`, `xerj_hub_ask`, `xerj_hub_def`):**
   - Before searching the web or cloning a dependency, check if a local signed pack covers it.
   - Cite the **corpus name, pin date, licence, and `file:line`** in your answer. If a pack is missing locally, give the user the exact `xerj hub pull <slug>` command (MCP hub tools never download packs automatically).
   - If a hit carries an `approach-only licence`, write original code inspired by the design instead of copying verbatim.
4. **When to Fall Back to Built-In `grep_search` / `glob_search` / `file_read`:**
   - The current directory is not indexed yet, or `xerj_search` reports `weak index-stale` after recent edits.
   - You need exact regex matches over freshly edited or untracked files, or full surrounding context via `file_read` before calling `replace_in_file`.
   - `xerj_search` / `xerj_def` returns `no "<query>" : zero-hits` (`NOT FOUND`) — treat that as an honest miss; only double-check with `grep_search` if files may have changed since the last index.
5. **Memory Separation:**
   - Keep using Boxxy's built-in `memory_store` / `memory_delete` for user preferences and long-term facts. Do **not** use `xerj_memory_store` / `xerj_memory_recall` unless the user explicitly asks to store or query XERJ memory namespaces.

---

## 2. Indexing Folders & Maintaining a Local Node (CLI)

`xerj autoindex` is CLI-only (there is no HTTP/MCP trigger to walk a folder). When the user asks to index a directory or start a local node:

1. **Check node health first:** Use `xerj_status` (or `curl -s http://127.0.0.1:9200/_cluster/health`).
2. **Keep `--data-dir` outside any indexed folder:** If starting a local dev node (`xerj --detach --insecure --data-dir ~/.local/share/xerj-data`), never put `--data-dir` inside a non-hidden folder that will be autoindexed.
3. **Estimate before indexing:** Run `xerj autoindex <folder> --dry-run` first so the user knows the size and rough time before committing CPU/RAM. Ask before indexing large trees or anything outside the folder the user named.
4. **Use per-project prefixes:** Pass `--prefix <slug>` (e.g., `xerj autoindex . --prefix myproj`) so separate projects do not collide under the default `ax` prefix.
5. **Exit codes & verification:**
   - Exit `0` or `3` (`xerj-done ok=true`, completed with skipped junk) are both **success** — still check for `datasets_refused=` before calling a corpus searchable.
   - Re-running `xerj autoindex <folder> --prefix <slug>` resumes safely and never duplicates documents.
6. **Memory / RSS hygiene:** Server RSS grows with total indexed documents; if the user indexes multiple large repositories on a memory-constrained machine, index one at a time and restart the node on the same `--data-dir` between corpora to release heap while keeping all indices.

---

## 3. Safety & Privacy Guardrails

- **Never delete an index you did not create in this session.** If a prefix already exists, use a distinct `--prefix <name>` instead of deleting `ax-*`. To remove an index you created, use `xerj autoindex remove --prefix <name>` and review the plan first.
- **Do not enable `rerank` on private/local data** unless the user explicitly configured and approved a third-party reranker.
- **Never run `pkill xerj` or `killall xerj`** — only stop a hub node started by XERJ via `xerj hub stop`, or stop a specific node cleanly via its PID.
