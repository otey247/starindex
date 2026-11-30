# Search evaluation (2026-11-30 18:33 UTC)

Corpus: 242 repositories, 404 documents, 2625 passages (2625 embedded). Embedding model: `fastembed:BAAI/bge-small-en-v1.5`. Reranker: `Xenova/ms-marco-MiniLM-L-6-v2`. 52 queries with graded judgments.

| Configuration | Recall@10 | Recall@10 (capped) | nDCG@10 | MRR | median latency | p95 latency |
|---|---|---|---|---|---|---|
| keyword | 0.662 | 0.683 | 0.671 | 0.849 | 33 ms | 64 ms |
| semantic | 0.660 | 0.683 | 0.716 | 0.917 | 91 ms | 130 ms |
| hybrid | 0.734 | 0.758 | 0.738 | 0.873 | 102 ms | 139 ms |
| hybrid+rerank | 0.752 | 0.779 | 0.814 | 0.952 | 657 ms | 1549 ms |

## nDCG@10 by query style

| Configuration | keyword (n=32) | name (n=3) | nl (n=14) | typo (n=3) |
|---|---|---|---|---|
| keyword | 0.728 | 0.886 | 0.452 | 0.870 |
| semantic | 0.729 | 0.889 | 0.645 | 0.741 |
| hybrid | 0.774 | 0.904 | 0.579 | 0.938 |
| hybrid+rerank | 0.840 | 0.928 | 0.704 | 0.945 |
