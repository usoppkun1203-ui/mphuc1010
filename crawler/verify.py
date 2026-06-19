"""Output verification / QC audit.

Lets an agent decide whether a crawl result is acceptable BEFORE finishing:

    python run.py --verify            # crawl, then audit
    python run.py --verify-only       # audit existing output, no crawl
    python -m crawler.verify --out output --min-docs 5

Exit code: 0 = PASS, 1 = WARN, 2 = FAIL. A machine-readable report is written
to <output>/verify_report.json and a human summary is printed, so Antigravity
can either parse the JSON or just branch on the exit code.

Checks performed:
  * every manifest "downloaded" row still exists on disk and is non-empty
  * magic-byte sniff: file content matches its extension (catches an HTML
    error page saved as .pdf, truncated/0-byte files, wrong type)
  * junk-image ratio (reuses the extractor's heuristic)
  * coverage by level/exam_type bucket + classification gaps (unknown/no-year)
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from .config import AppConfig, load_config
from .core import get_logger, sniff_content

log = get_logger("crawler.verify")

IMG_EXTS = {"png", "jpg", "jpeg", "gif", "webp", "bmp", "tiff"}

_EXIT = {"PASS": 0, "WARN": 1, "FAIL": 2}


def _sniff(path: Path, ext: str) -> tuple[bool, str]:
    """Read the file head and validate it against `ext` (see core.sniff_content)."""
    try:
        with path.open("rb") as f:
            head = f.read(64)
    except Exception as e:
        return False, f"unreadable: {e}"
    return sniff_content(head, ext)


def verify_output(cfg: AppConfig, min_docs: int = 1,
                  max_junk_image_ratio: float = 0.4) -> dict:
    out = Path(cfg.download.output_dir)
    mf = out / "manifest.jsonl"
    report: dict = {"output_dir": str(out), "status": "PASS",
                    "errors": [], "warnings": [], "stats": {}}
    if not mf.exists():
        report["status"] = "FAIL"
        report["errors"].append(f"không tìm thấy manifest: {mf}")
        return report

    rows = [json.loads(l) for l in mf.read_text(encoding="utf-8").splitlines()
            if l.strip()]
    dl = [r for r in rows if r.get("status") == "downloaded"]
    docs = [r for r in dl if (r.get("ext") or "").lower() not in IMG_EXTS]
    imgs = [r for r in dl if (r.get("ext") or "").lower() in IMG_EXTS]

    missing, corrupt = [], []
    for r in dl:
        lp = r.get("local_path") or ""
        p = Path(lp)
        if not lp or not p.exists():
            missing.append(lp or r.get("file_url", ""))
            continue
        ok, note = _sniff(p, r.get("ext") or "")
        if not ok:
            corrupt.append({"path": lp, "note": note, "url": r.get("file_url", "")})

    from .extract import _looks_junk_image  # local import avoids cycle at import time
    junk_imgs = [r for r in imgs if _looks_junk_image(r.get("file_url", ""))]
    junk_ratio = (len(junk_imgs) / len(imgs)) if imgs else 0.0

    buckets = Counter(f"{r.get('level')}/{r.get('exam_type')}" for r in dl)
    unknown_level = sum(1 for r in dl if r.get("level") in (None, "UNKNOWN"))
    unknown_exam = sum(1 for r in dl if r.get("exam_type") in (None, "unknown"))
    no_year = sum(1 for r in dl if not r.get("year"))

    report["stats"] = {
        "downloaded": len(dl), "docs": len(docs), "images": len(imgs),
        "answer_keys": sum(1 for r in dl if r.get("is_answer_key")),
        "failed": sum(1 for r in rows if r.get("status") == "failed"),
        "missing_files": len(missing), "corrupt_files": len(corrupt),
        "junk_images": len(junk_imgs), "junk_image_ratio": round(junk_ratio, 2),
        "unknown_level": unknown_level, "unknown_exam_type": unknown_exam,
        "no_year": no_year, "buckets": dict(buckets),
    }
    report["corrupt_sample"] = corrupt[:10]
    report["missing_sample"] = missing[:10]

    if len(docs) < min_docs:
        report["errors"].append(f"chỉ {len(docs)} tài liệu (yêu cầu >= {min_docs})")
    if missing:
        report["errors"].append(
            f"{len(missing)} file có trong manifest nhưng không thấy trên đĩa")
    if corrupt:
        report["errors"].append(
            f"{len(corrupt)} file sai định dạng/hỏng (vd HTML lưu thành .pdf, file rỗng)")
    if imgs and junk_ratio > max_junk_image_ratio:
        report["warnings"].append(
            f"tỉ lệ ảnh nghi rác cao: {junk_ratio:.0%} ({len(junk_imgs)}/{len(imgs)})")
    if unknown_level or unknown_exam or no_year:
        report["warnings"].append(
            f"phân loại thiếu: cấp={unknown_level}, kỳ thi={unknown_exam}, "
            f"không năm={no_year}")

    if report["errors"]:
        report["status"] = "FAIL"
    elif report["warnings"]:
        report["status"] = "WARN"
    return report


def _print_summary(report: dict) -> None:
    s = report.get("stats", {})
    log.info(f"[VERIFY] status={report['status']} | docs={s.get('docs')} "
             f"images={s.get('images')} answer_keys={s.get('answer_keys')} "
             f"corrupt={s.get('corrupt_files')} missing={s.get('missing_files')} "
             f"junk_img_ratio={s.get('junk_image_ratio')}")
    for e in report.get("errors", []):
        log.error("  FAIL: " + e)
    for w in report.get("warnings", []):
        log.warning("  WARN: " + w)
    for c in report.get("corrupt_sample", [])[:5]:
        log.warning(f"    corrupt: {c.get('path')}  ({c.get('note')})")


def run_verify(cfg: AppConfig, min_docs: int = 1,
               max_junk_image_ratio: float = 0.4, write: bool = True) -> int:
    """Audit the output dir, write the report, return an exit code."""
    report = verify_output(cfg, min_docs, max_junk_image_ratio)
    if write:
        try:
            (Path(cfg.download.output_dir) / "verify_report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as e:
            log.warning(f"không ghi được verify_report.json: {e}")
    _print_summary(report)
    return _EXIT.get(report["status"], 2)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="crawler.verify",
        description="Kiểm tra (QC) output crawl: file hỏng, ảnh rác, độ phủ.")
    p.add_argument("--config", help="config.yaml")
    p.add_argument("--out", help="Thư mục output (mặc định: theo config / 'output')")
    p.add_argument("--min-docs", type=int, default=1,
                   help="Số tài liệu tối thiểu để PASS (mặc định 1)")
    p.add_argument("--max-junk-image-ratio", type=float, default=0.4,
                   help="Ngưỡng tỉ lệ ảnh rác để cảnh báo (mặc định 0.4)")
    args = p.parse_args(argv)
    cfg = load_config(args.config)
    if args.out:
        cfg.download.output_dir = args.out
    return run_verify(cfg, args.min_docs, args.max_junk_image_ratio)


if __name__ == "__main__":
    sys.exit(main())
