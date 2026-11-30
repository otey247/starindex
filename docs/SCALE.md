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
| Sync, indexing and (hashing) embedding, wall time | 544 s |
| Failed jobs | 0 |
| Keyword search, median / max | 179 / 205 ms |
| Semantic search, median / max | 81 / 1,916 ms (the maximum is the first query, which loads the passage matrix) |
| Hybrid search, median / max | 227 / 316 ms |
| Hybrid with a language filter, median / max | 190 / 241 ms |
| Hybrid, passage scope, median / max | 165 / 202 ms |

Latencies are with every passage scored exactly from the in-memory matrix (see below); the same run
with staged retrieval measured 305 ms for hybrid search.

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

## Passage retrieval: whole index against staged

`python eval/stage_recall.py` compares staged passage retrieval with an exhaustive scan on the
evaluation corpus (242 repositories, 5,151 passages, 52 queries): how many of the true ten nearest
passages survive when only the passages of the N nearest repositories are scored.

| Repositories whose passages are scored | Top-10 passages kept, with keyword seeds | without | Best passage kept, with seeds |
|---|---|---|---|
| 3 of 242 (1.2 %) | 83.5 % | 53.3 % | 84.6 % |
| 8 (3.3 %) | 86.9 % | 65.2 % | 88.5 % |
| 17 (7.0 %) | 91.7 % | 76.7 % | 98.1 % |
| 34 (14 %) | 95.2 % | 84.2 % | 100 % |
| 68 (28 %) | 97.7 % | 91.7 % | 100 % |
| 121 (50 %) | 98.5 % | 95.6 % | 100 % |

A repository's summary vector is a weak predictor of where the best passages are: the previous default
(passages of 120 of 8,613 repositories, 1.4 %) sits at the top row. That is why the default changed.
Every passage vector is now held in memory and scored exactly up to 200,000 passages, which covers a
tiered library of this size several times over; staging remains only as the fallback beyond that, with
larger stages (600 nearest repositories, passages of 300). Fractions of a 242-repository corpus are not
the same thing as fractions of 8,613, so on a large deep index run `starindex stage-recall`, which
makes the same comparison on the installed index with your own recent searches.

## Not measured

- The real 8,613-repository library (run sync or *Apply tiers* on the target machine).
- Embedding throughput with a real model on a GPU. On the build VM's CPU the default model managed
  about 6 passages per second, which would be over three hours for 72,000 passages; the Sync page
  shows the measured rate and an estimate.
