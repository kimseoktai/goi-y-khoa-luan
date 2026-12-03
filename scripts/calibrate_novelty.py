"""Hiệu chỉnh ngưỡng Duplicate/Similar từ mẫu đã chấm tay.
  python scripts\\calibrate_novelty.py --labeled data\\processed\\novelty\\novelty_calibration_sample.csv
Cột label nhận: Duplicate / Similar / Different (không phân biệt hoa thường; ô trống bị bỏ qua).
Ngưỡng được khớp trên điểm hybrid = (1-alpha)*cosine + alpha*trùng_từ_nội_dung (xem ml/novelty/novelty.py).
  --tune-alpha : chọn alpha bằng 5-fold CV (balanced accuracy) trước khi khớp ngưỡng."""
import argparse, json, sys
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ml import config as C            # noqa: E402
from ml.novelty import novelty as N   # noqa: E402

OUT = C.ROOT / "data/processed/novelty"


def read(p):
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return pd.read_csv(p, encoding=enc)
        except UnicodeDecodeError:
            continue


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--labeled", nargs="+", default=[str(OUT / "novelty_calibration_sample.csv"), str(OUT / "novelty_calibration_extra_sample.csv")])
    ap.add_argument("--key", nargs="+", default=[str(OUT / "novelty_calibration_key.csv"), str(OUT / "novelty_calibration_extra_key.csv")])
    ap.add_argument("--out", default=str(OUT / "thresholds.json"))
    ap.add_argument("--alpha", type=float, default=N.HYBRID_ALPHA)
    ap.add_argument("--tune-alpha", action="store_true")
    a = ap.parse_args()
    lab = pd.concat([read(p) for p in a.labeled if Path(p).exists()], ignore_index=True)
    key = pd.concat([read(p) for p in a.key if Path(p).exists()], ignore_index=True)
    lab["label"] = lab.label.astype(str).str.strip().str.capitalize().replace({"Nan": "", "Khác": "Different", "Giống": "Similar", "Trùng": "Duplicate"})
    d = lab.merge(key, on="pair_id"); d = d[d.label.isin(["Duplicate", "Similar", "Different"])]
    print("số cặp đã chấm:", len(d), d.label.value_counts().to_dict())
    lex = np.array([N.lexical_overlap(N.content_tokens(x), N.content_tokens(y), x, y) for x, y in zip(d.title_a, d.title_b)])
    alpha = tune_alpha(d.similarity.values, lex, d.label.values) if a.tune_alpha else a.alpha
    th = N.fit_thresholds(N.hybrid(d.similarity, lex, alpha), d.label)
    th.update(score="hybrid", alpha=alpha, rerank_pool=N.RERANK_POOL)
    if alpha != N.HYBRID_ALPHA:
        print(f"LƯU Ý: alpha={alpha} khác HYBRID_ALPHA={N.HYBRID_ALPHA} trong ml/novelty/novelty.py; backend dùng alpha trong thresholds.json")
    if th.get("warning"): print("CẢNH BÁO:", th["warning"])
    th["dataset_note"] = "ngưỡng khớp trên chính mẫu này (in-sample); mẫu nhỏ nên dùng như hướng dẫn, kiểm tra lại khi có thêm nhãn"
    json.dump(th, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(th, ensure_ascii=False, indent=1))


def cv_balanced_accuracy(h, y, folds=5, reps=2, seed=0):
    rng, out = np.random.default_rng(seed), []
    for _ in range(reps):
        f, pred = rng.permutation(len(h)) % folds, np.empty(len(h), dtype=object)
        for k in range(folds):
            t = N.fit_thresholds(h[f != k], y[f != k])
            td = np.inf if t["duplicate"] is None else t["duplicate"]
            pred[f == k] = np.where(h[f == k] >= td, "Duplicate", np.where(h[f == k] >= t["similar"], "Similar", "Different"))
        out.append(np.mean([(pred[y == c] == c).mean() for c in np.unique(y)]))
    return float(np.mean(out))


def tune_alpha(cos, lex, y, grid=(0.0, 0.05, 0.1, 0.15, 0.2, 0.3)):
    res = {al: cv_balanced_accuracy(N.hybrid(cos, lex, al), y) for al in grid}
    for al, v in res.items():
        print(f"  alpha={al:<5} CV balanced accuracy={v:.3f}")
    return max(res, key=res.get)


if __name__ == "__main__":
    main()
