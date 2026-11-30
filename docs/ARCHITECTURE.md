# Architecture

StarIndex is one Python process (FastAPI + a background worker) with a React single-page
application, a SQLite database and an embedded Qdrant vector index. Everything is local.

```
 Browser (React SPA)  ──HTTP/SSE──►  FastAPI  ─┬─►  library / search / agent services
                                               │
                                               ├─►  JobQueue (SQLite) ◄── Worker threads + scheduler
                                               │         │
                              GitHub REST API ◄┴── github.sync, indexing.pipeline
                                               │
                 SQLite (WAL): repos, documents, chunks, FTS5, embeddings, jobs, annotations, reports
                 Qdrant (embedded or server): chunk vectors, repository vectors  (derived, rebuildable)
                 Model providers (optional): Ollama, OpenAI-compatible, Anthropic, Gemini, Azure, ChatGPT plan
```

## Modules

| Package | Responsibility | Depends on |
|---|---|---|
| `starindex.config`, `context`, `settings_store`, `secrets`, `logsetup` | process configuration, service wiring (`AppContext`), typed user settings, secret storage, structured logs | — |
| `starindex.db` | thread-local SQLite connections (WAL), forward-only numbered migrations | — |
| `starindex.github` | `client` (auth, ETags, rate limits, retries, host allow-list), `sync` (star discovery), `auth` (status) | db, settings |
| `starindex.indexing` | `selection` (what to index, safe archive reading), `chunking`, `manifests`, `classify`, `pipeline` (per-repository indexing, embedding of pending work) | github, search |
| `starindex.search` | `query` (operators → filters + FTS expression), `lexical` (FTS5, typo correction, snippets), `embeddings` (backends + cache), `vector` (Qdrant), `exact` (filtered exact search), `rerank`, `service` (hybrid fusion) | db, library.repos |
| `starindex.providers` | `base` (contracts), adapters, `registry`, `router` (task routing, privacy enforcement, usage), `chatgpt_plan` (OAuth + Responses), `hardware`, `pricing` | settings, secrets |
| `starindex.agent` | `evidence` (citable items, citation checks), `safety`, `tools` (typed read-only tools), `ask`, `research`, `compare` | search, providers, library |
| `starindex.library` | `repos` (GitHub upserts, filter → SQL, read models), `annotations` (notes, tags, collections, categories), `insights` (related, duplicates), `reports` | db |
| `starindex.jobs` | `queue` (leases, dedupe, retries), `worker` (threads, scheduler), `handlers`, `handle` | everything above |
| `starindex.api` | `schemas` (the HTTP contract), `routes/*`, `app` (security middleware, static UI) | everything above |
| `starindex.storage` | backup, restore, export, sizes | db |
| `starindex.testing` | fake GitHub API, scripted fake LLM, corpus loader, test harness | — |
| `frontend/` | React + TypeScript + Vite application; types generated from `schemas.py` | HTTP API |

Each concern has one implementation: GitHub data enters only through `library.repos.upsert_from_github`;
filters become SQL only in `library.repos.compile_filters`; every search (UI, Ask, research tools, smart
collections) goes through `SearchService.search`; every model call goes through `ModelRouter.resolve`.

## Data model (SQLite)

- `repos` — keyed by GitHub's immutable numeric repository id. Name, owner and everything else are
  attributes; renames add a row to `repo_name_history`. Sync state (`star_state`, `access_state`,
  `last_seen_run`) and index state (`index_level`, `indexed_level`, `index_status`, `indexed_commit_sha`) live here.
- `documents` → `chunks` — indexed files and their passages with path, 1-based line range, commit SHA and
  index time. `chunk_fts` (external-content FTS5) mirrors chunks through triggers.
- `repo_fts`, `repo_name_trgm`, `search_terms` — repository-level lexical document, trigram name index,
  vocabulary for typo correction.
- `embeddings` — vectors keyed by `(content_hash, model_key)`. **Source of truth for vectors.**
- `repo_annotations`, `tags`, `repo_tags`, `collections`, `collection_repos`, `repo_categories` — personal
  knowledge. No synchronisation code writes these tables.
- `jobs`, `schedules`, `sync_runs`, `http_cache`, `worker_heartbeats` — background work.
- `reports`, `repo_summaries`, `search_history`, `saved_searches`, `usage_log`, `providers`, `chatgpt_accounts`, `settings`.

Schema changes are new files in `backend/starindex/db/migrations/` applied in order at start-up and
recorded in `schema_migrations`.

## Synchronisation

Discovery of stars is separate from content indexing.

*Full sync* walks `GET /user/starred` (100 per page, `application/vnd.github.star+json` for star
timestamps) following `Link` headers until there is no next page. Each page and the resume checkpoint
(the next page URL) are written in one transaction, so an interrupted run continues from the
following page without duplicates or gaps. Only after a completed walk are repositories that were not
returned examined, one by one: `GET /repositories/{id}` distinguishes deleted/blocked (kept, marked
`not_found`/`blocked`) from still-existing ones, and `GET /user/starred/{owner}/{repo}` confirms whether
it is really unstarred or was merely missed because the list shifted during paging. A guard refuses to
mark more than half of the library as unstarred in one run.

*Incremental sync* requests the newest page with `If-None-Match`; a 304 costs nothing. Otherwise it
reads pages until one contains only known repositories. Because unstarring an old repository does not
change the newest page, the total count (from the pagination of a one-item page) is compared with the
local count and a full reconciliation is queued on mismatch.

Primary rate limits (`x-ratelimit-remaining: 0`) defer the job until the reset time without consuming a
retry; secondary limits honour `Retry-After`; network and 5xx errors back off exponentially.

Unstarring applies the retention setting: `keep` (default; the repository is hidden from the default
view but everything is retained), `keep_annotated`, or `delete`.

## Indexing

| Level | What is fetched | How |
|---|---|---|
| metadata | nothing beyond the starred list | — |
| readme (long tail) | the README and the root manifest for the repository's language | one API request for the branch head; file names are probed on the raw-content host, which costs no API quota |
| docs (repositories you care about) | README, Markdown docs, example READMEs, manifests, selected configuration and API description files | git tree listing + individual files by commit SHA |
| deep | the above plus source code | one archive download, read member-by-member in memory |

Per repository: conditional request for the branch head (304 → nothing to do), tree listing, selection by
rules with per-level file limits, skip of files whose git blob SHA is unchanged, decode (binary files and
Git LFS pointers are dropped), chunk, parse manifests, store in one transaction. Vendored and generated
directories, lock files, minified assets, translations, files over the size limit, symlinks and unsafe
paths are excluded. Archives are never extracted to disk and nothing is executed.

Chunkers: Markdown by heading hierarchy (tiny sections are merged with their neighbour), code by
top-level definitions with a size cap, structured files by top-level keys, plain text by paragraphs.
A chunk's id is a UUIDv5 of (repository id, path, content hash, duplicate ordinal): unchanged text keeps
its identity and its embedding when lines move.

Embedding runs as a separate, single job in bounded batches: repository-level vectors first (semantic
search becomes usable quickly), then passages ordered README → docs → code. Vectors are cached in
SQLite, then upserted into Qdrant.

### Tiers and caps

A library of thousands of stars cannot be indexed in full at a useful speed on a desktop, and most
starred repositories are never opened again. Unless a level was set by hand, the level of a repository
is chosen by policy (`indexing/tiers.py`): repositories the user has shown interest in — favorite,
priority, note, tag, member of a collection, or opened in the app — are indexed at the documentation
level; the rest at the README level. Showing interest later re-indexes the repository at interactive
priority. Each level has a passage cap per repository (12 / 150 / 2,000 by default), filled from the
most important files first. "Apply tiers" brings an existing library to the policy; shrinking
repositories that are above their tier happens only when asked for explicitly.

Interest is also inferred from use (`repo_signals`): a repository that ranked in the top three of
three distinct searches of yours, was cited in a generated answer, was read by an agent over MCP, or had
its documentation loaded by a research run is treated like one you marked. Each occasion is one row, so
repeating the same search does not count twice. *Settings → Indexing → Promote on use* turns this off.
The repository page shows why the policy chose the level.

Measured effect and scale numbers: [SCALE.md](SCALE.md).

## Search

1. Parse operators into filters; remaining words become terms (stop words removed), phrases and exclusions.
2. Typo correction: a term absent from the vocabulary *and* from the full-text indexes is replaced
   (OR-ed) with the closest vocabulary term (Damerau–Levenshtein ≤ 1–2).
3. Lexical retrieval (BM25): repository documents (weighted columns: name, topics, description, …) and passages.
   Short queries are conjunctive, longer natural-language queries disjunctive.
4. Dense retrieval: repository vectors and passage vectors.
5. Weighted reciprocal rank fusion (k = 60) of the four lists at repository level.
6. Optional cross-encoder reranking of the top 20 on each repository's own summary, blended 1:1 with the fused rank.
7. Bounded priors: at most +3 % for popularity and +3 % for maintenance, ×0.9 for forks. Exact
   repository-name matches lead.
8. One result per repository, with up to three matching passages (path, lines, commit, permalink).

Dense passage retrieval in the default embedded mode does not use the vector engine at all: Qdrant holds
the repository vectors, and passages are scored exactly, as one matrix product, over an in-memory matrix
of every passage vector (`search/exact.py`). The matrix is updated incrementally — only passages embedded
or removed since the last query are read from SQLite — so it stays cheap while indexing runs. It costs
about 1.5 KB per passage at 384 dimensions: 110 MB for the 72,000 passages of a tiered 8,613-repository
library. Beyond `search.exact_passage_limit` (200,000 passages, about 300 MB) retrieval is staged: the
nearest repositories are found first and only their passages, plus those of the repositories the keyword
side found, are scored. Staging loses recall — measured in [SCALE.md](SCALE.md) — so it is the fallback
for very large deep indexes, not the normal path; `starindex stage-recall` measures the loss on the
installed index. With a Qdrant server both levels live in the engine.

Filters are applied inside retrieval: in SQL for the lexical side; on the dense side by exact search over
the SQLite-stored vectors of the allowed repositories (embedded Qdrant) or by indexed payload filters
(Qdrant server). When the embedding model or the vector index is unavailable, the request runs as keyword
search and says so. Weights and the reranker configuration were chosen on the evaluation set
([EVALUATION.md](EVALUATION.md)).

## Models and agent workflows

`providers.base` defines `ChatProvider` (model discovery, streaming, structured generation) and
`ProviderCapabilities`; adapters declare what they support instead of assuming OpenAI semantics.
`ModelRouter.resolve(task, override, confirm_cloud)` picks the provider and model for a task type
(classify, summarize, expand_query, answer, reasoning, compare), enforces the privacy settings and
never substitutes another provider after an error — failures are returned with the list of providers
the user may explicitly choose.

*Ask*: deterministic retrieval → evidence items `[E1..En]` → streamed answer → citation check.

*Research*: deterministic seed retrieval → model proposes tool calls as JSON (validated against Pydantic
argument models) → code executes them, records a trace step and adds evidence → model decides whether
more is needed → streamed synthesis → citation check, license observations and aging-repository list
computed by code. Limits on tool calls, wall-clock time, tokens, evidence size and planning rounds are
enforced by code. A single agent is used deliberately: retrieval is local and fast, so parallel
sub-agents would add cost without adding evidence.

*Documentation on demand*: with the tier policy most repositories are indexed at README level, so a
research run would otherwise reason about READMEs only. Right after the seed search, code loads the
documentation of up to two of the strongest README-only candidates, and the model may ask for more
through `load_repository_documentation`, up to `research.max_deepen_repos` per run (default 3). Each load
is an ordinary indexing run for one starred repository, counts against the tool-call limit, appears in
the Research Trace, is refused in offline mode and for repositories whose level the user pinned, and
leaves the repository in the documentation tier. Passages matching the research question are added to the
evidence immediately (keyword retrieval works at once; embeddings follow in the background).

*Fact check* (`agent/factcheck.py`): a citation that resolves proves that a source exists, not that the
sentence agrees with it. After generation, code checks every figure against the evidence, every
"A exceeds B" / "more stars than" / "the most" against the numbers written and the repository metadata,
licenses and archive/maintenance claims against the database, and ISO dates against the evidence.
Disagreements are stored as `fact_issues` and shown with the correct values; nothing is silently
rewritten. Prompts carry an authoritative facts block (table plus orderings) that the model is told to
copy from, and the interface renders that table from the database instead of from model text.

*Claim support* (`agent/support.py`): the fact check cannot tell whether a prose statement follows from
its excerpt. A small local entailment model (ONNX, 83 MB) judges each cited sentence against windows of
the passages it cites: *unsupported* when no window entails it, *contradicted* when one contradicts it
with high confidence. The halves of a conjunction are judged separately. This is a model judging a
model, with a measured error rate ([CHECKS.md](CHECKS.md)), so its findings are stored separately
(`support_issues`), never fail `starindex verify` on their own, and never rewrite text.

*Corrected regeneration* (`agent/revise.py`): when either check finds problems the user can request one
regeneration. The model gets the same evidence, the facts block, its previous text and the list of
problems with the correct values, and is told to change only those statements. The result is a new
report linked to the original (`revision_of` / `revised_by`), goes through the same checks, and both stay
readable. A report is revised at most once and a revision is never revised again.

*Evidence classes*: `observed` (GitHub metadata, dependency manifests, source code), `documented` (what a
project says about itself in README/docs), `inferred` (the model's conclusions, labelled as such),
`unverified` (citations or repositories that do not resolve; reported in `report.unsupported`).

## Background jobs

`jobs` rows are claimed with a 120-second lease renewed by the worker. A crashed worker's lease expires
and the job is claimed again; handlers keep checkpoints in `jobs.state` and are idempotent. A worker that
lost its lease abandons the job without touching it; on shutdown running jobs return to the queue without
losing an attempt. `dedupe_key` guarantees one live job per unit of work (one sync, one index job per
repository, one embedding job). The scheduler is a table of intervals evaluated by the worker.

The worker runs inside the API process by default because the embedded vector index can be opened by one
process only. With `STARINDEX_QDRANT_URL` set, `starindex serve --no-worker` plus `starindex worker`
run them separately.

## Design decisions

| Decision | Reason |
|---|---|
| `fastembed` (ONNX Runtime) as the default embedding and reranking runtime instead of Sentence Transformers | no multi-gigabyte PyTorch install on Windows, CPU works out of the box, CUDA optional. Sentence Transformers, Ollama and OpenAI-compatible embedding servers remain selectable. |
| Embedded Qdrant by default | zero setup on Windows. Its payload filtering is a Python scan, so filtered dense search uses exact search over SQLite-stored vectors instead; Qdrant server mode uses native filters. |
| Vectors stored in SQLite as well | the vector index is derived data: rebuild, model switch, backup and restore never re-embed. |
| Synchronous Python (`httpx.Client`, generators for streams) | simple, testable; FastAPI runs handlers in its thread pool; ONNX releases the GIL. |
| One provider-neutral structured-output path (`generate_json`) instead of native tool calling | works with small local models and every provider; tool execution stays in deterministic code. |
| No automatic provider fallback | cost and privacy must never change without the user choosing it. |
| SQL migrations as plain files | no ORM; FTS5 virtual tables and triggers are first-class. |
