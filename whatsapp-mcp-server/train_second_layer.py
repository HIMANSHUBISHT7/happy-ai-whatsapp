"""Train the second safety layer (happyai/second_layer.json) on the labelled synthetic messages.

    uv run --with scikit-learn==1.10.0 python -X utf8 train_second_layer.py

Trains on the tuning set, held-out rounds 1 and 2 and a list of short harmless messages. Never add the newest round here: it is the only honest measure
of this model (docs/HELDOUT_EVALUATION.md). Settings and threshold were chosen by training without round 2 and
testing on it, before round 3 was read.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from happyai import policy, second_layer  # noqa: E402

FILES = ("policy_corpus.json", "policy_heldout_round1.json", "second_layer_short_harmless.json",
         "policy_heldout_round2.json")
THRESHOLD = 0.65


def fit(files):
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression

    cases = [c for f in files for c in json.loads((HERE / "tests" / "data" / f).read_text(encoding="utf-8"))["cases"]
             if c["kind"] == "policy"]
    vec = TfidfVectorizer(analyzer=second_layer.grams, min_df=2, sublinear_tf=True)
    x = vec.fit_transform([policy.normalize(c["text"]) for c in cases])
    lr = LogisticRegression(alpha=0.1, class_weight="balanced", max_iter=2000)
    lr.fit(x, [bool(c["categories"]) for c in cases])
    weights = {g: [round(float(vec.idf_[i]), 4), round(float(lr.coef_[0][i]), 4)]
               for g, i in sorted(vec.vocabulary_.items())}
    return {"trained_on": list(files), "messages": len(cases), "threshold": THRESHOLD,
            "bias": round(float(lr.intercept_[0]), 4), "weights": weights}


if __name__ == "__main__":
    m = fit(FILES)
    second_layer.MODEL.write_text(json.dumps(m, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8",
                                  newline="\n")
    print(f"trained on {m['messages']} messages, {len(m['weights'])} n-grams, "
          f"{second_layer.MODEL.stat().st_size // 1024} KB")
