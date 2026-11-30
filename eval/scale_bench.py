"""Scale check: a synthetic library of N repositories through sync, tiered indexing and search.

Measures what the tier policy is meant to control: GitHub API requests per repository, passages
stored, database size and query latency at library scale. Uses the fake GitHub API and the
deterministic hashing embedding, so it measures the pipeline and retrieval structure, not the
speed of a real embedding model.

    python eval/scale_bench.py --repos 8613
"""

from __future__ import annotations

import argparse
import random
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

WORDS = (
    "agent vector search database react component renderer pipeline workflow server client model inference embedding "
    "dashboard animation engine physics parser compiler gateway proxy auth token scheduler queue cache storage index "
    "markdown pdf audio video image graph chart map shader mesh plugin framework toolkit library runtime protocol"
).split()
LANGS = ["Python", "TypeScript", "Rust", "Go", "JavaScript", "C++", "Java"]


def make_library(n: int):
    from starindex.testing.fake_github import FakeGitHub, make_repo

    rng = random.Random(7)
    fake = FakeGitHub()
    for i in range(n):
        topic = rng.sample(WORDS, 3)
        sections = "\n\n".join(
            f"## {rng.choice(WORDS).title()} {j}\n\n" + " ".join(rng.choice(WORDS) for _ in range(140)) for j in range(rng.randint(3, 14))
        )
        readme = f"# project-{i}\n\nA {topic[0]} {topic[1]} for {topic[2]} workloads.\n\n{sections}\n"
        lang = rng.choice(LANGS)
        files = {"README.md": readme, "docs/guide.md": "# Guide\n\n" + " ".join(rng.choice(WORDS) for _ in range(900))}
        if lang == "Python":
            files["pyproject.toml"] = '[project]\nname="p"\ndependencies=["httpx","pydantic"]\n'
        repo = make_repo(10_000 + i, f"owner{i % 900}/project-{i}", description=f"A {topic[0]} {topic[1]} for {topic[2]}", topics=topic, language=lang, stars=rng.randint(1, 60_000))
        fake.add(repo, files=files, starred_at=f"20{20 + i % 6}-{1 + i % 12:02d}-{1 + i % 28:02d}T00:00:00Z")
    return fake


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repos", type=int, default=8613)
    parser.add_argument("--no-tiering", action="store_true")
    args = parser.parse_args()

    from starindex.api.schemas import RepoFilters, SearchRequest
    from starindex.jobs.worker import Worker
    from starindex.testing.harness import make_context

    fake = make_library(args.repos)
    fake.rate_limit = fake.rate_remaining = 10**9      # measure request counts, not waiting for quota resets
    data = Path(tempfile.mkdtemp(prefix="starindex-scale-"))
    ctx = make_context(data, fake, embedding="hashing", settings={"indexing": {"tiering_enabled": not args.no_tiering}})
    t0 = time.time()
    ctx.jobs.enqueue("sync_full", dedupe_key="sync")
    Worker(ctx, mode="embedded").drain(include_deferred=True)
    elapsed = time.time() - t0
    failed = ctx.db.scalar("SELECT count(*) FROM jobs WHERE status='failed'", default=0)
    api = [p for _, p in fake.requests if not p.startswith("/raw/")]
    per_repo_api = sum(1 for p in api if p.startswith("/repos/")) / args.repos
    chunks = ctx.db.scalar("SELECT count(*) FROM chunks", default=0)
    print(f"repositories {args.repos}, tiering {'off' if args.no_tiering else 'on'}, failed jobs {failed}")
    print(f"sync + index + embed (hashing) wall time: {elapsed:.0f}s")
    print(f"GitHub API requests: {len(api)} total, {per_repo_api:.2f} per repository for indexing")
    print(f"documents {ctx.db.scalar('SELECT count(*) FROM documents')}, passages {chunks} ({chunks / args.repos:.1f} per repository)")
    print(f"database {sum(f.stat().st_size for f in data.glob('starindex.db*')) / 1e6:.0f} MB, vector index {sum(f.stat().st_size for f in (data / 'qdrant').rglob('*') if f.is_file()) / 1e6:.0f} MB")

    queries = ["vector search database", "react dashboard component", "pdf parser pipeline", "agent workflow framework", "physics engine shader"]
    for label, kw in (
        ("keyword", {"mode": "keyword"}), ("semantic", {"mode": "semantic"}), ("hybrid", {"mode": "hybrid"}),
        ("hybrid + language filter", {"mode": "hybrid", "filters": RepoFilters(languages=["Rust"])}),
        ("hybrid, passages scope", {"mode": "hybrid", "scope": "docs"}),
    ):
        times = []
        for q in queries * 2:
            t = time.perf_counter()
            res = ctx.search.search(SearchRequest(query=q, record=False, **kw))
            times.append((time.perf_counter() - t) * 1000)
            assert res.results and res.mode == kw["mode"], (label, res.notices)
        print(f"{label:28} median {statistics.median(times):.0f} ms, max {max(times):.0f} ms")
    ctx.close()
    shutil.rmtree(data, ignore_errors=True)


if __name__ == "__main__":
    main()
