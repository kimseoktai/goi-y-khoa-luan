"""Phase 10 - phát hiện mức độ MỚI (novelty) của một Thesis/hướng đề tài so với kho Thesis hiện có.

Hai tín hiệu tách riêng (không trộn thành một số để khỏi che giấu thông tin):
1) Ngữ nghĩa: max_similarity = cosine embedding lớn nhất tới Thesis đã có (loại chính nó khi đánh giá Thesis trong kho).
   novelty_score = tỉ lệ Thesis trong kho mà độ giống với láng giềng gần nhất của CHÍNH chúng cao hơn max_similarity của ứng viên
   (0 = giống hơn mọi Thesis đang có; 1 = xa kho hơn mọi Thesis đang có). Thang này là thực nghiệm, không hard-code.
2) Không gian nhãn: combo_support = số Thesis đã có đủ các Topic (và Domain nếu có) của ứng viên; 0 = tổ hợp chưa ai làm.
Ngưỡng Duplicate/Similar: tạm tính từ phân phối (provisional) rồi thay bằng ngưỡng hiệu chỉnh từ nhãn tay (fit_thresholds).

Điểm độ giống dùng cho Novel/Similar/Duplicate là điểm KẾT HỢP (hybrid):
    hybrid = (1 - alpha) * cosine + alpha * trùng_từ_nội_dung
Lý do: với tiêu đề ngắn, cosine e5 dồn vào khoảng 0.85-0.95 vì các cụm khuôn mẫu ("ứng dụng", "xây dựng hệ thống",
"tối ưu"...), nên hai đề tài khác bài toán vẫn ra ~0.9. Phần trùng từ (Jaccard trên từ đơn + cặp từ liền kề sau khi bỏ
từ khuôn mẫu) kéo điểm xuống khi hai tiêu đề không chung nội dung. Láng giềng lấy RERANK_POOL ứng viên theo cosine rồi
xếp lại theo hybrid. alpha chọn bằng kiểm định chéo trên nhãn tay (scripts/calibrate_novelty.py --tune-alpha).
"""
import re
import unicodedata

import numpy as np

PROVISIONAL_QUANTILES = {"similar": 0.50, "duplicate": 0.95}   # chỉ là điểm khởi đầu, KHÔNG phải kết luận
HYBRID_ALPHA = 0.1     # trọng số phần trùng từ; 5-fold CV trên 100 cặp nhãn tay: balanced accuracy 0.68 (cosine) -> ~0.8
RERANK_POOL = 50       # số ứng viên theo cosine đem xếp lại bằng hybrid
# Hai tiêu đề khác ngôn ngữ (Việt/Anh) không thể trùng từ, nên không phạt: dùng giá trị trung tính này thay cho phần trùng từ.
# Cosine giữa hai ngôn ngữ vốn thấp hơn cùng ngôn ngữ (trung vị láng giềng gần nhất ~0.84 so với ~0.91), nên giá trị
# này cũng bù một phần: bản dịch sát (cosine ~0.92) vẫn qua ngưỡng Trùng, còn hai đề tài khác nhau (~0.84) thì không.
CROSS_LANG_LEX = 0.4
_VI_CHARS = set("ăâđêôơưáàảãạấầẩẫậắằẳẵặéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ")

# Từ khuôn mẫu của tên đề tài: xuất hiện ở mọi lĩnh vực nên không nói lên nội dung
GENERIC_WORDS = set("""
ứng dụng xây dựng nghiên cứu phát triển thiết kế triển khai hệ thống trong cho và của các những với dựa trên bằng sử
về tại một mô hình giải pháp hỗ trợ website web trang phần mềm thông minh tích hợp đề xuất cải tiến nâng cao quản lý
tối ưu hóa hoá việc nhằm theo đến từ qua cách công cụ nền tảng tự động
platform system application app building build developing develop development design designing based using use for of
the and a an in on to with by research study approach towards toward via implementation improving enhancing tool
""".split())


_GENERIC_PLAIN = None   # GENERIC_WORDS đã bỏ dấu, gán sau khi định nghĩa _strip_accents


def _norm(text):
    return unicodedata.normalize("NFC", str(text).lower())


def _strip_accents(w):
    """Bỏ dấu để tiêu đề gõ không dấu vẫn khớp từ với tiêu đề có dấu."""
    w = unicodedata.normalize("NFD", w.replace("đ", "d"))
    return "".join(c for c in w if unicodedata.category(c) != "Mn")


_GENERIC_PLAIN = {_strip_accents(x) for x in GENERIC_WORDS}


def is_vietnamese(text):
    """Có dấu tiếng Việt ở >15% số từ. Tiêu đề tiếng Việt không dấu bị coi là không phải tiếng Việt (xem lexical_overlap)."""
    w = re.findall(r"\w+", _norm(text))
    return bool(w) and sum(any(c in _VI_CHARS for c in x) for x in w) / len(w) > 0.15


def content_tokens(text):
    """Từ đơn + cặp từ liền kề sau khi bỏ từ khuôn mẫu (tiếng Việt ghép từ nhiều âm tiết nên cần cặp từ)."""
    w = [_strip_accents(x) for x in re.findall(r"\w+", _norm(text)) if x not in GENERIC_WORDS and len(x) > 1]
    w = [x for x in w if x not in _GENERIC_PLAIN]
    return frozenset(w) | frozenset(f"{a} {b}" for a, b in zip(w, w[1:]))


def lexical_overlap(a, b, text_a=None, text_b=None):
    """Jaccard giữa hai tập content_tokens. Tiêu đề chỉ gồm từ khuôn mẫu: 1 nếu trùng nguyên văn, ngược lại 0.
    Hai tiêu đề khác ngôn ngữ (theo dấu tiếng Việt) mà ít trùng từ: dùng CROSS_LANG_LEX thay vì phạt."""
    if not a or not b:
        lex = float(text_a is not None and text_b is not None and _norm(text_a).strip() == _norm(text_b).strip())
    else:
        lex = len(a & b) / len(a | b)
    if text_a is not None and text_b is not None and is_vietnamese(text_a) != is_vietnamese(text_b):
        lex = max(lex, CROSS_LANG_LEX)
    return lex


def hybrid(cos, lex, alpha=HYBRID_ALPHA):
    return (1.0 - alpha) * np.asarray(cos, dtype=float) + alpha * np.asarray(lex, dtype=float)


def rerank(sims, q_tokens, corpus_tokens, k=5, alpha=HYBRID_ALPHA, pool=RERANK_POOL, q_text=None, corpus_texts=None, exclude=None):
    """sims: cosine của truy vấn tới cả kho (1 chiều). Lấy `pool` ứng viên theo cosine, xếp lại theo hybrid.
    Trả về (idx, hybrid, cosine, lexical) của k láng giềng tốt nhất."""
    s = np.asarray(sims, dtype=float).copy()
    if exclude is not None:
        s[exclude] = -np.inf
    cand = np.argsort(-s, kind="stable")[:max(k, pool)]
    cand = cand[np.isfinite(s[cand])]
    lex = np.array([lexical_overlap(q_tokens, corpus_tokens[j], q_text, None if corpus_texts is None else corpus_texts[j]) for j in cand])
    h = hybrid(s[cand], lex, alpha)
    o = np.argsort(-h, kind="stable")[:k]
    return cand[o], h[o], s[cand][o], lex[o]


def self_neighbors_hybrid(E, titles, k=5, alpha=HYBRID_ALPHA, pool=RERANK_POOL):
    """Như self_neighbors nhưng xếp theo hybrid. Trả về (idx, hybrid)."""
    toks = [content_tokens(t) for t in titles]
    S = E @ E.T
    k = min(k, E.shape[0] - 1)
    I, H = np.zeros((len(E), k), dtype=int), np.zeros((len(E), k))
    for i in range(len(E)):
        I[i], H[i], _, _ = rerank(S[i], toks[i], toks, k, alpha, pool, titles[i], titles, exclude=i)
    return I, H


def self_neighbors(E, k=5):
    """Láng giềng gần nhất trong cùng kho, loại chính nó theo CHỈ SỐ (không theo độ giống). E đã chuẩn hóa L2."""
    S = E @ E.T
    np.fill_diagonal(S, -np.inf)
    k = min(k, E.shape[0] - 1)
    idx = np.argsort(-S, axis=1, kind="stable")[:, :k]
    return idx, np.take_along_axis(S, idx, axis=1)


def query_neighbors(Q, E, k=5):
    S = Q @ E.T
    idx = np.argsort(-S, axis=1, kind="stable")[:, :k]
    return idx, np.take_along_axis(S, idx, axis=1)


def novelty_score(max_sim, ref):
    """ref: max_similarity của các Thesis trong kho (leave-self-out). Trả về tỉ lệ ref > max_sim."""
    ref = np.sort(np.asarray(ref, dtype=float))
    pos = np.searchsorted(ref, np.asarray(max_sim, dtype=float), side="right")
    return 1.0 - pos / len(ref)


def provisional_thresholds(ref):
    return {"similar": float(np.quantile(ref, PROVISIONAL_QUANTILES["similar"])),
            "duplicate": float(np.quantile(ref, PROVISIONAL_QUANTILES["duplicate"])),
            "source": "provisional_quantiles", "n_labeled": 0}


def status(max_sim, th):
    m = np.asarray(max_sim, dtype=float)
    td = th.get("duplicate")
    base = np.where(m >= th["similar"], "Similar", "Novel")
    return base if td is None else np.where(m >= td, "Duplicate", base)


def combo_support(label_sets, topics, domains=()):
    """label_sets: list[(set_topic, set_domain)] của kho. Đếm Thesis chứa đủ topics và domains yêu cầu."""
    topics, domains = set(topics), set(domains)
    return int(sum(1 for t, d in label_sets if topics <= t and domains <= d))


def fit_thresholds(sims, labels, min_duplicate=5):
    """Chọn (similar, duplicate) tối đa hóa balanced accuracy trên nhãn tay Duplicate/Similar/Different.
    Trả về dict ngưỡng + chỉ số. Ngưỡng nằm giữa hai giá trị liền kề để ổn định hơn."""
    sims = np.asarray(sims, dtype=float); labels = np.asarray(labels)
    cls = ["Different", "Similar", "Duplicate"]
    present = [c for c in cls if (labels == c).any()]
    if len(present) < 2:
        raise ValueError("cần ít nhất 2 loại nhãn để hiệu chỉnh ngưỡng")
    u = np.unique(sims)
    cand = np.concatenate([[u[0] - 1e-6], (u[:-1] + u[1:]) / 2, [u[-1] + 1e-6]])
    best = None
    for i, ts in enumerate(cand):
        for td in cand[i:]:
            pred = np.where(sims >= td, "Duplicate", np.where(sims >= ts, "Similar", "Different"))
            rec = [float((pred[labels == c] == c).mean()) for c in present]
            ba = float(np.mean(rec))
            key = (ba, -(td - ts))                      # hòa thì ưu tiên vùng Similar hẹp hơn
            if best is None or key > best[0]:
                best = (key, ts, td, ba, dict(zip(present, rec)))
    _, ts, td, ba, rec = best
    n_dup = int((labels == "Duplicate").sum())
    if n_dup < min_duplicate:                # quá ít ví dụ Duplicate: ngưỡng Duplicate sẽ chỉ là nhiễu
        return {"similar": float(fit_thresholds(sims[labels != "Duplicate"], np.where(labels[labels != "Duplicate"] == "Different", "Different", "Similar"), min_duplicate)["similar"]) if len(present) > 2 and (labels == "Different").any() else float(ts),
                "duplicate": None, "source": "fitted_from_manual_labels",
                "n_labeled": int(len(sims)), "class_counts": {c: int((labels == c).sum()) for c in present},
                "warning": f"chỉ có {n_dup} cặp Duplicate (<{min_duplicate}) nên chưa đặt ngưỡng Duplicate; chấm thêm cặp giống cao (--extra-sample)"}
    return {"similar": float(ts), "duplicate": float(td), "balanced_accuracy": ba, "recall_by_class": rec,
            "source": "fitted_from_manual_labels", "n_labeled": int(len(sims)),
            "class_counts": {c: int((labels == c).sum()) for c in present}}
