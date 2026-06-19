"""Crawl orchestration: discover -> fetch -> extract -> filter -> download.

Wave-based breadth-first crawl driven by a thread pool. Per-domain politeness
is enforced inside the Fetcher, so workers run in parallel across domains
while staying gentle on any single host. Worker threads only do I/O and return
an _Outcome; all shared state (stats, frontier, seen-set) is mutated on the
main thread to keep the crawl race-free.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from .classify import build_queries
from .config import AppConfig
from .core import ExamPaper, domain_of, get_logger, normalize_url
from .extract import get_extractor
from .net import Fetcher
from .search import search_all
from .store import Downloader, Manifest

log = get_logger("crawler.pipeline")


@dataclass
class CrawlStats:
    pages_fetched: int = 0
    papers_found: int = 0
    files_saved: int = 0
    errors: int = 0


@dataclass
class _Task:
    url: str
    depth: int
    discovered_via: str


@dataclass
class _Outcome:
    new_tasks: list = field(default_factory=list)
    papers: int = 0
    files: int = 0
    error: bool = False


class Crawler:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self.fetcher = Fetcher(cfg)
        self.manifest = Manifest(cfg.download.output_dir)
        self.downloader = Downloader(cfg, self.fetcher, self.manifest)
        self.stats = CrawlStats()
        self.seen_pages: set[str] = set()
        self.years = set(cfg.resolve_years())

    # -- discovery --------------------------------------------------------- #
    def discover(self) -> list[_Task]:
        tasks: list[_Task] = []
        for url in self.cfg.crawl.seed_urls:
            u = normalize_url(url)
            if u and u not in self.seen_pages:
                self.seen_pages.add(u)
                tasks.append(_Task(u, 0, "seed"))

        queries = build_queries(self.cfg)
        log.info(f"Built {len(queries)} search queries.")
        hits = search_all(self.fetcher.http, self.cfg, queries)
        for hit in hits:
            u = normalize_url(hit.url)
            if not u or u in self.seen_pages or not self._domain_ok(u):
                continue
            self.seen_pages.add(u)
            tasks.append(_Task(u, 0, f"search:{hit.source}:{hit.query}"[:200]))
        return tasks

    # -- filtering --------------------------------------------------------- #
    def _domain_ok(self, url: str) -> bool:
        host = domain_of(url)
        if not host:
            return False
        if any(d in host for d in self.cfg.crawl.deny_domains):
            return False
        allow = self.cfg.crawl.allow_domains
        return any(d in host for d in allow) if allow else True

    def _paper_wanted(self, paper: ExamPaper) -> bool:
        c = self.cfg.crawl
        if c.english_only and not paper.meta.get("is_english", False):
            return False
        if c.require_year_match and paper.year and paper.year not in self.years:
            return False
        return True

    # -- processing (worker thread) --------------------------------------- #
    def _process(self, task: _Task) -> _Outcome:
        out = _Outcome()
        fetched = self.fetcher.fetch_html(task.url)
        if not fetched.ok:
            out.error = bool(fetched.error and fetched.error != "robots-disallow")
            return out
        try:
            result = get_extractor(task.url).extract(fetched, self.cfg)
        except Exception as e:
            log.debug(f"extract failed {task.url}: {e}")
            out.error = True
            return out

        for paper in result.papers:
            paper.discovered_via = task.discovered_via
            if not self._paper_wanted(paper):
                continue
            out.papers += 1
            out.files += self.downloader.download_paper_assets(paper)

        if task.depth < self.cfg.crawl.max_depth:
            for link in result.follow_links:
                u = normalize_url(link)
                if u and self._domain_ok(u):
                    out.new_tasks.append(
                        _Task(u, task.depth + 1, task.discovered_via))
        return out

    # -- main loop --------------------------------------------------------- #
    def run(self) -> CrawlStats:
        try:
            frontier = self.discover()
            log.info(f"Discovery seeded {len(frontier)} pages "
                     f"(max_pages={self.cfg.crawl.max_pages}, "
                     f"max_depth={self.cfg.crawl.max_depth}).")
            workers = max(1, self.cfg.crawl.concurrency)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                while frontier and self.stats.pages_fetched < self.cfg.crawl.max_pages:
                    budget = self.cfg.crawl.max_pages - self.stats.pages_fetched
                    batch, frontier = frontier[:budget], frontier[budget:]
                    futures = [pool.submit(self._process, t) for t in batch]
                    next_round: list[_Task] = []
                    for fut in as_completed(futures):
                        self.stats.pages_fetched += 1
                        try:
                            out = fut.result()
                        except Exception as e:
                            log.debug(f"task error: {e}")
                            self.stats.errors += 1
                            continue
                        self.stats.papers_found += out.papers
                        self.stats.files_saved += out.files
                        self.stats.errors += int(out.error)
                        for nt in out.new_tasks:
                            if nt.url not in self.seen_pages:
                                self.seen_pages.add(nt.url)
                                next_round.append(nt)
                        if self.stats.pages_fetched % 20 == 0:
                            log.info(f"...{self.stats.pages_fetched} pages, "
                                     f"{self.stats.files_saved} files saved")
                    frontier.extend(next_round)
        finally:
            self.manifest.write_csv()
            self.fetcher.close()

        log.info(f"Done. pages={self.stats.pages_fetched} "
                 f"papers={self.stats.papers_found} files={self.stats.files_saved} "
                 f"errors={self.stats.errors}")
        log.info(f"Manifest: {self.manifest.jsonl_path}  |  CSV: {self.manifest.csv_path}")
        return self.stats
