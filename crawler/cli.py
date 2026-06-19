"""Command-line interface for the exam-paper crawler.

Examples:
    python -m crawler.cli --max-pages 200 --years-back 5
    python -m crawler.cli --queries-only            # print queries, fetch nothing
    python -m crawler.cli --seeds https://vndoc.com/...   # crawl specific pages
    python -m crawler.cli --config config.yaml --out output
"""
from __future__ import annotations

import argparse
import logging
import sys

from .classify import build_queries
from .config import AppConfig, load_config
from .core import get_logger
from .pipeline import Crawler

log = get_logger("crawler")


def _split(value: str) -> list[str]:
    return [x.strip() for x in value.split(",") if x.strip()]


def _set_global_level(level: str) -> None:
    level = (level or "INFO").upper()
    for name in list(logging.Logger.manager.loggerDict):
        if name == "crawler" or name.startswith("crawler."):
            logging.getLogger(name).setLevel(level)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="de-thi-crawler",
        description="Crawl đề thi tiếng Anh THCS/THPT (giữa kỳ, cuối kỳ, "
                    "tuyển sinh 10, tốt nghiệp THPT, THPT Quốc gia) + đáp án.")
    p.add_argument("--config", help="Đường dẫn config.yaml")
    p.add_argument("--out", help="Thư mục lưu kết quả (mặc định: output)")
    p.add_argument("--years-back", type=int, help="Số năm gần đây (mặc định 5)")
    p.add_argument("--years", help="Danh sách năm cụ thể, vd: 2022,2023,2024")
    p.add_argument("--levels", help="THCS,THPT")
    p.add_argument("--exam-types",
                   help="giua_ky,cuoi_ky,tuyen_sinh_10,tn_thpt,thpt_qg,khao_sat")
    p.add_argument("--max-pages", type=int)
    p.add_argument("--max-depth", type=int)
    p.add_argument("--concurrency", type=int)
    p.add_argument("--max-queries", type=int)
    p.add_argument("--limit-per-query", type=int)
    p.add_argument("--providers", help="duckduckgo,bing,google")
    p.add_argument("--seeds",
                   help="URL trang để crawl trực tiếp, phân tách bằng dấu phẩy")
    p.add_argument("--no-browser", action="store_true",
                   help="Tắt fallback Playwright")
    p.add_argument("--no-robots", action="store_true",
                   help="Bỏ qua robots.txt (dùng thận trọng)")
    p.add_argument("--no-answers", action="store_true",
                   help="Không thêm truy vấn 'đáp án'")
    p.add_argument("--no-images", action="store_true",
                   help="Chỉ tải tài liệu (pdf/doc/docx...), bỏ qua mọi ảnh")
    p.add_argument("--storage-state",
                   help="Playwright storage_state.json (cookies cho trang social)")
    p.add_argument("--queries-only", action="store_true",
                   help="Chỉ in danh sách truy vấn tìm kiếm rồi thoát")
    p.add_argument("--verify", action="store_true",
                   help="Sau khi crawl, tự kiểm tra output (magic-byte/ảnh rác/độ phủ); "
                        "exit code 0=PASS 1=WARN 2=FAIL")
    p.add_argument("--verify-only", action="store_true",
                   help="Chỉ kiểm tra output có sẵn, không crawl")
    p.add_argument("--min-docs", type=int, default=1,
                   help="Số tài liệu tối thiểu để verify coi là PASS (mặc định 1)")
    p.add_argument("--log-level", default=None, help="DEBUG/INFO/WARNING")
    return p


def apply_overrides(cfg: AppConfig, args: argparse.Namespace) -> AppConfig:
    if args.out:
        cfg.download.output_dir = args.out
    if args.years_back is not None:
        cfg.crawl.years_back = args.years_back
    if args.years:
        cfg.crawl.years = [int(x) for x in _split(args.years)]
    if args.levels:
        cfg.crawl.levels = _split(args.levels)
    if args.exam_types:
        cfg.crawl.exam_types = _split(args.exam_types)
    if args.max_pages is not None:
        cfg.crawl.max_pages = args.max_pages
    if args.max_depth is not None:
        cfg.crawl.max_depth = args.max_depth
    if args.concurrency is not None:
        cfg.crawl.concurrency = args.concurrency
    if args.max_queries is not None:
        cfg.crawl.max_queries = args.max_queries
    if args.limit_per_query is not None:
        cfg.search.max_results_per_query = args.limit_per_query
    if args.providers:
        cfg.search.providers = _split(args.providers)
    if args.seeds:
        cfg.crawl.seed_urls = _split(args.seeds)
    if args.no_browser:
        cfg.browser.enabled = False
    if args.no_robots:
        cfg.http.respect_robots = False
    if args.no_answers:
        cfg.crawl.include_answer_keys = False
    if args.no_images:
        cfg.download.capture_images = False
    if args.storage_state:
        cfg.browser.storage_state = args.storage_state
    if args.log_level:
        cfg.log_level = args.log_level
    return cfg


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    cfg = apply_overrides(load_config(args.config), args)
    _set_global_level(cfg.log_level)

    log.info(f"Năm crawl: {cfg.resolve_years()}")
    log.info(f"Cấp: {cfg.crawl.levels} | Kỳ thi: {cfg.crawl.exam_types}")
    log.info(f"Đáp án: {'có' if cfg.crawl.include_answer_keys else 'không'} | "
             f"Browser fallback: {'bật' if cfg.browser.enabled else 'tắt'} | "
             f"robots.txt: {'tôn trọng' if cfg.http.respect_robots else 'bỏ qua'}")

    if args.queries_only:
        for q in build_queries(cfg):
            print(q)
        return 0

    from .verify import run_verify
    if args.verify_only:
        return run_verify(cfg, args.min_docs)

    try:
        Crawler(cfg).run()
    except KeyboardInterrupt:
        log.warning("Đã dừng theo yêu cầu (Ctrl-C). Manifest đã được lưu.")
        return 130

    if args.verify:
        return run_verify(cfg, args.min_docs)
    return 0


if __name__ == "__main__":
    sys.exit(main())
