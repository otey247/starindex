"""Two-stage passage retrieval against an exhaustive scan, on the evaluation corpus.

The evaluation corpus (242 repositories) is far below the size at which staging switches on,
so the stage sizes are scaled down to the same *fractions* of the library that the defaults
(300 and 120 repositories) are of an 8,613-repository library, and to harsher ones.

    python eval/stage_recall.py --data-dir <dir of a finished run_eval.py --keep run>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--models-dir")
    parser.add_argument("--library", type=int, default=8613, help="Library size the default stage sizes are scaled from.")
    parser.add_argument("--out", default=str(Path(__file__).parent / "results" / "stage_recall.json"))
    args = parser.parse_args()
    os.environ["STARINDEX_DATA_DIR"] = args.data_dir
    os.environ["STARINDEX_DISABLE_KEYRING"] = "1"
    if args.models_dir:
        os.environ["STARINDEX_MODELS_DIR"] = args.models_dir
    from starindex.context import AppContext
    from starindex.search.stage_check import stage_recall

    ctx = AppContext()
    import yaml

    queries = [q["q"] for q in yaml.safe_load((Path(__file__).parent / "queries.yaml").read_text(encoding="utf-8"))]
    repos = ctx.db.scalar("SELECT count(*) FROM repos WHERE embedded_model_key IS NOT NULL", default=0)
    defaults = ctx.settings.search
    out = []
    for label, factor in (("default fractions", 1.0), ("half", 0.5), ("quarter", 0.25)):
        sr = max(2, round(defaults.stage_repos / args.library * repos * factor))
        spr = max(1, round(defaults.stage_passage_repos / args.library * repos * factor))
        for seeds in (True, False):
            res = stage_recall(ctx, queries, stage_repos=sr, stage_passage_repos=spr, lexical_seeds=seeds)
            res.pop("worst")
            res["label"] = label
            out.append(res)
            print(f"{label:>18}  repos {sr:>3}/{spr:<3} keyword seeds {'on ' if seeds else 'off'}  top-10 kept {res['recall_at_k']:.3f}  "
                  f"best kept {res['top1_kept']:.3f}  queries with a miss {res['queries_with_a_miss']}/{res['queries']}")
    ctx.close()
    Path(args.out).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
