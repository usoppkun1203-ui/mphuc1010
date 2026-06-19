"""Vietnamese-aware classification + search-query generation.

Pure text logic (no network) so it stays fully unit-testable. Matching is
done on accent-folded text, so it works whether or not the source uses
diacritics ("đề thi tiếng Anh" == "de thi tieng anh").
"""
from __future__ import annotations

import re

from .config import AppConfig
from .core import Classification, ExamType, SchoolLevel, fold

# --- keyword tables (folded ascii) ----------------------------------------- #
_ENGLISH = ["tieng anh", "mon anh", "anh van", "english", "mon tieng anh"]

_THCS = ["thcs", "trung hoc co so", "cap 2", "cap hai",
         "lop 6", "lop 7", "lop 8", "lop 9",
         "khoi 6", "khoi 7", "khoi 8", "khoi 9"]
_THPT = ["thpt", "trung hoc pho thong", "cap 3", "cap ba",
         "lop 10", "lop 11", "lop 12", "khoi 10", "khoi 11", "khoi 12"]

_ANSWER = ["dap an", "loi giai", "huong dan cham", "dap an chi tiet",
           "giai chi tiet", "answer key", "bieu diem", "thang diem"]

# exam types — order matters (most specific first)
_EXAM_PATTERNS = [
    (ExamType.THPT_QG, ["thpt quoc gia", "thi quoc gia", "ky thi quoc gia",
                        "de thi quoc gia", "thptqg"]),
    (ExamType.TN_THPT, ["tot nghiep thpt", "tot nghiep trung hoc pho thong",
                        "ky thi tot nghiep thpt"]),
    (ExamType.TUYEN_SINH_10, ["tuyen sinh 10", "tuyen sinh lop 10", "vao lop 10",
                              "vao 10", "thi vao 10", "tuyen sinh vao lop 10",
                              "tot nghiep thcs"]),
    (ExamType.GIUA_KY, ["giua ky", "giua hoc ky", "giua hk", "giua ki",
                        "giua hoc ki"]),
    (ExamType.CUOI_KY, ["cuoi ky", "cuoi hoc ky", "cuoi hk", "cuoi ki",
                        "cuoi hoc ki", "hoc ky 1", "hoc ky 2", "hoc ky i",
                        "hoc ky ii", "hoc ki 1", "hoc ki 2", "cuoi nam"]),
    (ExamType.KHAO_SAT, ["khao sat", "thi thu", "kiem tra", "danh gia nang luc"]),
]

_YEAR_RE = re.compile(r"\b(20[1-3][0-9])\b")
_SCHOOL_YEAR_RE = re.compile(r"\b(20[1-3][0-9])\s*[-–/]\s*(20[1-3][0-9])\b")


def _any(text: str, needles: list[str]) -> bool:
    return any(n in text for n in needles)


def is_english(text: str) -> bool:
    return _any(fold(text), _ENGLISH)


def detect_level(text: str) -> str:
    t = fold(text)
    thpt, thcs = _any(t, _THPT), _any(t, _THCS)
    if thpt and not thcs:
        return SchoolLevel.THPT.value
    if thcs and not thpt:
        return SchoolLevel.THCS.value
    return SchoolLevel.UNKNOWN.value  # ambiguous or none


def detect_exam_type(text: str) -> str:
    t = fold(text)
    for etype, needles in _EXAM_PATTERNS:
        if _any(t, needles):
            return etype.value
    return ExamType.UNKNOWN.value


def detect_years(text: str) -> list[int]:
    t = fold(text)
    years: list[int] = []
    for m in _SCHOOL_YEAR_RE.finditer(t):
        years.extend([int(m.group(1)), int(m.group(2))])
    for m in _YEAR_RE.finditer(t):
        years.append(int(m.group(1)))
    return sorted({y for y in years if 2000 <= y <= 2099})


def is_answer_key(text: str) -> bool:
    return _any(fold(text), _ANSWER)


def _infer_level_from_exam(etype: str) -> str:
    if etype in (ExamType.TN_THPT.value, ExamType.THPT_QG.value):
        return SchoolLevel.THPT.value
    if etype == ExamType.TUYEN_SINH_10.value:
        return SchoolLevel.THCS.value
    return SchoolLevel.UNKNOWN.value


def classify(title: str, body: str = "", url: str = "") -> Classification:
    blob = " ".join([title or "", body or "", url or ""])
    c = Classification()
    c.is_english = is_english(blob)
    c.is_answer_key = is_answer_key(blob)
    c.exam_type = detect_exam_type(blob)
    c.level = detect_level(blob)
    if c.level == SchoolLevel.UNKNOWN.value:
        c.level = _infer_level_from_exam(c.exam_type)
    years = detect_years(blob)
    c.year = years[-1] if years else None        # latest plausible year wins
    signals = sum([
        c.is_english,
        c.exam_type != ExamType.UNKNOWN.value,
        c.level != SchoolLevel.UNKNOWN.value,
        c.year is not None,
    ])
    c.confidence = signals / 4.0
    return c


# --------------------------------------------------------------------------- #
# Search-query generation
# --------------------------------------------------------------------------- #
_LEVEL_TERMS = {
    "THCS": ["THCS", "lớp 9", "lớp 8", "lớp 7", "lớp 6"],
    "THPT": ["THPT", "lớp 12", "lớp 11", "lớp 10"],
}
_EXAM_TERMS = {
    "giua_ky": ["giữa kỳ", "giữa học kì"],
    "cuoi_ky": ["cuối kỳ", "học kì 1", "học kì 2"],
    "tuyen_sinh_10": ["tuyển sinh lớp 10", "thi vào 10"],
    "tn_thpt": ["tốt nghiệp THPT"],
    "thpt_qg": ["THPT Quốc gia"],
    "khao_sat": ["khảo sát", "thi thử"],
}


def build_queries(cfg: AppConfig) -> list[str]:
    years = cfg.resolve_years()
    year_terms: list[str] = []
    if years:
        year_terms.append(str(years[-1]))
        if len(years) >= 2:
            year_terms.append(f"{years[-1] - 1}-{years[-1]}")

    # Site-restricted queries for the big repositories + social surfaces come
    # FIRST so they always survive the max_queries cap (they are high-yield).
    site_seed = "đề thi tiếng Anh đáp án"
    site_queries = [f"site:{dom} {site_seed}"
                    for dom in cfg.crawl.site_search_domains]

    combo: list[str] = []
    base_subject = "đề thi tiếng Anh"
    for level in cfg.crawl.levels:
        lterms = _LEVEL_TERMS.get(level, [level])
        for etype in cfg.crawl.exam_types:
            eterms = _EXAM_TERMS.get(etype, [])
            for lt in lterms[:2]:          # cap level variants
                for et in eterms[:2]:      # cap exam variants
                    q = f"{base_subject} {et} {lt}"
                    combo.append(q)
                    if year_terms:
                        combo.append(f"{q} {year_terms[0]}")
                    if cfg.crawl.include_answer_keys:
                        combo.append(f"{q} đáp án")

    queries = site_queries + combo + list(cfg.crawl.extra_queries or [])

    seen: set[str] = set()
    out: list[str] = []
    for q in queries:
        q = q.strip()
        if q and q.lower() not in seen:
            seen.add(q.lower())
            out.append(q)
    return out[: cfg.crawl.max_queries]
