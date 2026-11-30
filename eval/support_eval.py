"""Measure the claim-support check on the hand-labelled set (eval/support_set.json).

    python eval/support_eval.py [--models-dir DIR] [--file onnx/model.onnx]

Reports, for the thresholds in agent/support.py: how many unsupported or contradicted
sentences are flagged (recall), how many supported sentences are wrongly flagged (false
alarms), and whether contradicted sentences get the stronger verdict.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models-dir", default=None)
    parser.add_argument("--file", default=None, help="Model file inside the repository, e.g. onnx/model_quint8_avx2.onnx")
    parser.add_argument("--out", default=str(Path(__file__).parent / "results" / "support.json"))
    args = parser.parse_args()

    from starindex.agent import support
    from starindex.testing.harness import make_context

    data = json.loads((Path(__file__).parent / "support_set.json").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        checks = {"support_check": True, **({"support_model_file": args.file} if args.file else {})}
        if args.models_dir:
            os.environ["STARINDEX_MODELS_DIR"] = args.models_dir
        ctx = make_context(Path(tmp), settings={"checks": checks})
        items = [(hyp, support.windows(data["passages"][key])) for key, hyp, _ in data["items"]]
        started = time.monotonic()
        scores = support.judge_sentences(ctx.support, items)
        took = time.monotonic() - started
        if scores is None:
            sys.exit(f"model unavailable: {ctx.support.status()[1]}")
        rows = []
        for (key, hyp, label), (entail, contra) in zip(data["items"], scores, strict=True):
            rows.append({"passage": key, "sentence": hyp, "label": label, "verdict": support.verdict(entail, contra), "entailment": round(entail, 3), "contradiction": round(contra, 3)})
        model = f"{ctx.settings.checks.support_model}:{ctx.settings.checks.support_model_file}"
        ctx.close()

    def count(label: str, verdicts: set[str]) -> tuple[int, int]:
        sel = [r for r in rows if r["label"] == label]
        return sum(1 for r in sel if r["verdict"] in verdicts), len(sel)

    ok_s, n_s = count("supported", {"supported"})
    fl_u, n_u = count("unsupported", {"unsupported", "contradicted"})
    fl_c, n_c = count("contradicted", {"unsupported", "contradicted"})
    ex_c, _ = count("contradicted", {"contradicted"})
    flagged = [r for r in rows if r["verdict"] != "supported"]
    precision = sum(1 for r in flagged if r["label"] != "supported") / max(1, len(flagged))
    summary = {
        "model": model,
        "thresholds": {"entail_min": support.ENTAIL_MIN, "contra_min": support.CONTRA_MIN},
        "pairs": len(rows), "seconds": round(took, 2),
        "supported_accepted": [ok_s, n_s], "unsupported_flagged": [fl_u, n_u], "contradicted_flagged": [fl_c, n_c],
        "contradicted_labelled_contradicted": [ex_c, n_c], "flag_precision": round(precision, 3),
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps({"summary": summary, "rows": rows}, indent=1))
    print(json.dumps(summary, indent=1))
    for r in rows:
        wrong = (r["label"] == "supported") != (r["verdict"] == "supported")
        if wrong:
            print(f"  MISS {r['label']:>12} -> {r['verdict']:<12} e={r['entailment']:.2f} c={r['contradiction']:.2f}  {r['sentence']}")


if __name__ == "__main__":
    main()
