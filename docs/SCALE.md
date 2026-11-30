# Scale: indexing tiers and behaviour at 8,613 repositories

The owner's library has 8,613 stars. Indexing every one at the documentation level costs several GitHub
requests per repository and produces more passages than a CPU can embed in a useful time. The tier
policy (see [ARCHITECTURE.md](ARCHITECTURE.md), "Tiers and caps") is what makes the library fit.

## What was measured, and how

`python eval/scale_bench.py --repos 8613` builds a synthetic library of that size on the fake GitHub API,
runs sync and tiered indexing, and times searches. It uses the deterministic hashing embedding, so it
measures the pipeline and the retrieval structure — **not** the speed of a real embedding model, and not
the real library. Run on the 4-core build VM on 2026-11-30 while other work was using the machine, so latencies are
upper-ish figures rather than best case.

| Measure | Value |
|---|---|
| GitHub API requests per repository (README tier) | 1.00 |
| Documents | 9,807 |
| Passages | 71,933 (8.4 per repository) |
| Database | 749 MB |
| Vector index (repository vectors) | 36 MB |
| Sync, indexing and (hashing) embedding, wall time | 529 s |
| Failed jobs | 0 |
| Keyword search, median / max | 201 / 243 ms |
| Semantic search, median / max | 136 / 159 ms |
| Hybrid search, median / max | 305 / 349 ms |
| Hybrid with a language filter, median / max | 378 / 415 ms |
| Hybrid, passage scope, median / max | 258 / 358 ms |

At one request per repository, 8,613 repositories take two hours of an authenticated rate limit
(5,000 requests per hour).

## Effect of the README tier on search quality

Evaluation corpus (242 real repositories, 52 judged queries), every repository at README level
(`python eval/run_eval.py --tiering`) against the documentation level:

| Configuration | Passages | nDCG@10 | Recall@10 | MRR |
|---|---|---|---|---|
| hybrid + rerank, documentation level | 5,151 | 0.818 | 0.774 | 0.962 |
| hybrid + rerank, README level | 2,625 | 0.814 | 0.752 | 0.952 |
| hybrid, documentation level | 5,151 | 0.754 | — | — |
| hybrid, README level | 2,625 | 0.738 | — | — |

Half the passages for a small loss in repository-level search. Questions that need documentation
beyond the README are not covered by this evaluation; promoting a repository restores them.

## Not measured

- The real 8,613-repository library (run sync or *Apply tiers* on the target machine).
- Embedding throughput with a real model on a GPU. On the build VM's CPU the default model managed
  about 6 passages per second, which would be over three hours for 72,000 passages; the Sync page
  shows the measured rate and an estimate.
