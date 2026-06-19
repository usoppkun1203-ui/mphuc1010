"""Unit tests for the pure (network-free) logic: classification, query
building, URL/Drive helpers. Run with either:

    python -m pytest tests/
    python tests/test_classify.py        # no pytest needed
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from crawler.classify import (                       # noqa: E402
    build_queries, classify, detect_exam_type, detect_level, detect_years,
    is_answer_key, is_english,
)
from crawler.config import AppConfig                 # noqa: E402
from crawler.core import (                           # noqa: E402
    ExamType, SchoolLevel, guess_ext_from_url, normalize_url, safe_slug,
)
from crawler.extract import (                        # noqa: E402
    expand_drive_url, get_extractor, unwrap_viewer_url,
)
from crawler.net import FetchResult                  # noqa: E402


def test_is_english():
    assert is_english("Đề thi Tiếng Anh lớp 9")
    assert is_english("DE THI TIENG ANH")            # no accents
    assert is_english("English test grade 9")
    assert not is_english("Đề thi Toán lớp 9")


def test_detect_level():
    assert detect_level("Đề thi học kì 1 lớp 8 THCS") == SchoolLevel.THCS.value
    assert detect_level("Đề thi THPT lớp 12") == SchoolLevel.THPT.value
    assert detect_level("Đề kiểm tra môn Anh") == SchoolLevel.UNKNOWN.value


def test_detect_exam_type():
    assert detect_exam_type("Đề thi THPT Quốc gia 2024") == ExamType.THPT_QG.value
    assert detect_exam_type("Đề thi tốt nghiệp THPT") == ExamType.TN_THPT.value
    assert detect_exam_type("Đề thi tuyển sinh lớp 10") == ExamType.TUYEN_SINH_10.value
    assert detect_exam_type("Đề thi giữa kì 1") == ExamType.GIUA_KY.value
    assert detect_exam_type("Đề thi cuối học kì 2") == ExamType.CUOI_KY.value


def test_detect_years():
    assert detect_years("Năm học 2023-2024") == [2023, 2024]
    assert 2022 in detect_years("đề thi năm 2022")
    assert detect_years("không có năm") == []


def test_is_answer_key():
    assert is_answer_key("Đáp án chi tiết")
    assert is_answer_key("huong dan cham")
    assert not is_answer_key("Đề thi không kèm gì")


def test_classify_combined():
    c = classify("Đề thi tốt nghiệp THPT môn Tiếng Anh năm 2024 có đáp án")
    assert c.is_english
    assert c.exam_type == ExamType.TN_THPT.value
    assert c.level == SchoolLevel.THPT.value         # inferred from exam type
    assert c.year == 2024
    assert c.is_answer_key
    assert c.confidence >= 0.75


def test_build_queries():
    cfg = AppConfig()
    cfg.crawl.current_year = 2026
    qs = build_queries(cfg)
    assert qs, "should produce queries"
    assert len(qs) <= cfg.crawl.max_queries
    joined = " ".join(qs).lower()
    assert "tiếng anh" in joined
    assert any(q.startswith("site:") for q in qs)


def test_url_helpers():
    assert normalize_url("HTTPS://VnDoc.com/a#frag") == "https://VnDoc.com/a"
    assert normalize_url("../b", "https://x.com/a/c") == "https://x.com/b"
    assert guess_ext_from_url("https://x.com/de-thi.PDF?x=1") == "pdf"
    assert safe_slug("Đề thi Tiếng Anh lớp 9") == "de-thi-tieng-anh-lop-9"


def test_expand_drive_url():
    u, _ = expand_drive_url("https://drive.google.com/file/d/ABC123/view")
    assert "uc?export=download&id=ABC123" in u
    u2, ext2 = expand_drive_url("https://docs.google.com/document/d/XYZ/edit")
    assert ext2 == "docx" and "export?format=docx" in u2
    assert expand_drive_url("https://vndoc.com/abc") == ("", "")


def test_unwrap_viewer_url():
    office = ("https://view.officeapps.live.com/op/embed.aspx?src="
              "https%3A%2F%2Fthuvienhoclieu.com%2Ffiles%2Fde-thi.docx")
    u, ext = unwrap_viewer_url(office)
    assert u == "https://thuvienhoclieu.com/files/de-thi.docx" and ext == "docx"
    gview = ("https://docs.google.com/viewer?embedded=true&url="
             "https%3A%2F%2Fx.com%2Fa.pdf")
    u2, ext2 = unwrap_viewer_url(gview)
    assert u2 == "https://x.com/a.pdf" and ext2 == "pdf"
    assert unwrap_viewer_url("https://vndoc.com/abc") == ("", "")


def _paper_from_html(url, html):
    f = FetchResult(url=url, final_url=url, status=200,
                    content_type="text/html", text=html, ok=True)
    ex = get_extractor(url)
    return ex, ex.extract(f, AppConfig()).papers[0]


def test_thuvienhoclieu_adapter_officeapps_iframe():
    html = (
        '<html><head>'
        '<meta property="og:title" content="Đề thi Tiếng Anh 9 HK1 có đáp án">'
        '<title>trang</title></head><body><h1>Đề thi Tiếng Anh 9</h1>'
        '<iframe src="//view.officeapps.live.com/op/embed.aspx?src='
        'https%3A%2F%2Fthuvienhoclieu.com%2Fwp-content%2Fuploads%2Fde.docx">'
        '</iframe></body></html>'
    )
    ex, p = _paper_from_html("https://thuvienhoclieu.com/de", html)
    assert ex.name == "thuvienhoclieu"
    assert p.title == "Đề thi Tiếng Anh 9 HK1 có đáp án"      # from og:title
    urls = [a.url for a in p.assets]
    assert "https://thuvienhoclieu.com/wp-content/uploads/de.docx" in urls
    assert any(a.ext == "docx" for a in p.assets)


def test_vndoc_adapter_title_strip():
    html = ('<html><head></head><body>'
            '<h1>500+ Đề thi Tiếng Anh lớp 9 năm 2026</h1>'
            '<a href="/de-thi-anh-9-hk1.pdf">Tải về</a></body></html>')
    ex, p = _paper_from_html("https://vndoc.com/de-thi-tieng-anh-lop-9-366920", html)
    assert ex.name == "vndoc"
    assert p.title == "Đề thi Tiếng Anh lớp 9 năm 2026"       # "500+ " stripped


def test_images_skipped_when_doc_present():
    html = ('<html><body><h1>Đề thi Tiếng Anh 9 HK1</h1>'
            '<a href="/files/de-thi-anh-9.docx">Tải đề</a>'
            '<article class="entry-content">'
            '<img src="https://site.vn/uploads/de-thi-anh-scan.jpg"></article>'
            '</body></html>')
    _, p = _paper_from_html("https://site.vn/de-thi-anh-9", html)
    assert [a.ext for a in p.assets] == ["docx"]      # image dropped: doc present


def test_content_image_kept_junk_dropped():
    html = ('<html><body><h1>Đề thi Tiếng Anh 9 (bản scan)</h1>'
            '<header><img src="https://site.vn/images/logo.png"></header>'
            '<article class="entry-content">'
            '<img src="https://site.vn/wp-content/uploads/2024/de-thi-anh-trang-1.jpg">'
            '<img src="https://site.vn/images/banner-quang-cao.png"></article>'
            '</body></html>')
    _, p = _paper_from_html("https://site.vn/de-thi-anh-9-scan", html)
    # logo (outside <article>) + banner (junk) dropped; the scan kept.
    assert [a.url for a in p.assets] == [
        "https://site.vn/wp-content/uploads/2024/de-thi-anh-trang-1.jpg"]


def test_sniff_content():
    from crawler.core import sniff_content
    assert sniff_content(b"%PDF-1.7\n", "pdf")[0]
    assert sniff_content(b"PK\x03\x04\x14\x00", "docx")[0]
    assert sniff_content(b"\xff\xd8\xff\xe0", "jpg")[0]
    # HTML saved under a doc extension is rejected (the bug verify caught)
    ok, note = sniff_content(b"<!DOCTYPE html><html>", "docx")
    assert not ok and note.startswith("looks like HTML")
    ok2, _ = sniff_content(b"\xef\xbb\xbf  \n<html><head>", "doc")   # BOM + whitespace
    assert not ok2
    assert sniff_content(b"", "pdf") == (False, "empty file")
    assert sniff_content(b"\x00\x01\x02\x03", "bin")[0]              # unknown ext passes
    assert not sniff_content(b"%PDF", "docx")[0]                     # type mismatch


def _run_all() -> int:
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL {t.__name__}: {e!r}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return failed


if __name__ == "__main__":
    sys.exit(1 if _run_all() else 0)
