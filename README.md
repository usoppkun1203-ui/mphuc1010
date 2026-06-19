# Crawler đề thi tiếng Anh THCS / THPT (Việt Nam)

Tool crawl **đề thi môn Tiếng Anh** ở Việt Nam trong **N năm gần đây** (mặc định 5)
cho **cấp 2 (THCS)** và **cấp 3 (THPT)**, theo các kỳ thi:

- Giữa kỳ (`giua_ky`)
- Cuối kỳ / học kỳ (`cuoi_ky`)
- Tuyển sinh lớp 10 / "tốt nghiệp THCS" (`tuyen_sinh_10`)
- Tốt nghiệp THPT (`tn_thpt`)
- THPT Quốc gia (`thpt_qg`)
- (tuỳ chọn) Khảo sát / thi thử (`khao_sat`)

Tự động **tải kèm đáp án** khi có, và lưu file **PDF, DOC/DOCX, PPT/PPTX,
XLS/XLSX, RTF, ODT, và ảnh** (PNG/JPG/...). Hỗ trợ cả link **Google Drive /
Google Docs** (tự chuyển sang link tải trực tiếp / export).

> Thiết kế để **Antigravity CLI / Antigravity agent** gọi chạy: một entry point
> `run.py` duy nhất, cấu hình qua cờ dòng lệnh hoặc `config.yaml`, kết quả gom về
> thư mục `output/` kèm manifest CSV/JSONL.

---

## 1. Cách hoạt động

```
queries (sinh tự động từ cấp × kỳ thi × năm)
        │
        ▼
  Search engine  ──►  danh sách URL ứng viên (toàn web, kể cả site: mạng xã hội)
 (DuckDuckGo mặc định; Bing/Google CSE nếu có API key)
        │
        ▼
  Fetch (HTTP trước → fallback Playwright nếu bị chặn / trang JS)
        │
        ▼
  Extract: tìm link pdf/docx/ảnh + Google Drive/Docs + nút "Tải về";
           phân loại cấp / kỳ thi / năm / đáp án từ tiêu đề + nội dung
        │
        ▼
  Download + khử trùng lặp (theo URL và theo nội dung SHA-256)
        │
        ▼
  output/<cấp>/<kỳ thi>/<năm>/<de|dap_an>/<tên>__<hash>.<ext>
  + manifest.jsonl + manifest.csv
```

Cách tiếp cận **hybrid**: ưu tiên HTTP request cho nhanh; chỉ bật trình duyệt
headless (Playwright) khi server trả 403/429/503 hoặc trang rỗng/JS-only.

## 2. Cài đặt

Yêu cầu **Python 3.10+**.

```powershell
# (khuyến nghị) tạo môi trường ảo
python -m venv .venv
.\.venv\Scripts\Activate.ps1        # PowerShell trên Windows

pip install -r requirements.txt

# Tải Chromium cho Playwright (chỉ cần 1 lần, để bật fallback trình duyệt)
python -m playwright install chromium
```

> Nếu bỏ qua bước `playwright install`, tool vẫn chạy được — chỉ là tắt khả năng
> fallback trình duyệt (dùng cờ `--no-browser` để tắt hẳn cảnh báo).

## 3. Chạy nhanh

```powershell
# Crawl mặc định: 5 năm gần đây, THCS+THPT, tất cả kỳ thi, kèm đáp án
python run.py

# Giới hạn nhẹ để thử
python run.py --max-pages 60 --max-queries 30

# Chỉ THPT Quốc gia + tốt nghiệp THPT, 3 năm gần đây
python run.py --levels THPT --exam-types thpt_qg,tn_thpt --years-back 3

# Chỉ in danh sách truy vấn (không tải gì) để kiểm tra
python run.py --queries-only

# Crawl trực tiếp vài trang cụ thể
python run.py --seeds "https://vndoc.com/de-thi-hoc-ki-1-mon-tieng-anh-lop-9"
```

### Các cờ thường dùng

| Cờ | Ý nghĩa |
|----|---------|
| `--out DIR` | Thư mục lưu (mặc định `output`) |
| `--years-back N` | N năm gần đây (mặc định 5) |
| `--years 2022,2023,2024` | Cố định danh sách năm |
| `--levels THCS,THPT` | Lọc cấp học |
| `--exam-types ...` | `giua_ky,cuoi_ky,tuyen_sinh_10,tn_thpt,thpt_qg,khao_sat` |
| `--max-pages N` | Trần số trang tải (mặc định 400) |
| `--max-depth N` | Độ sâu lần theo link (mặc định 2) |
| `--concurrency N` | Số luồng song song (mặc định 6) |
| `--providers duckduckgo,bing,google` | Chọn search engine |
| `--no-browser` | Tắt fallback Playwright |
| `--no-robots` | Bỏ qua robots.txt (dùng thận trọng) |
| `--storage-state file.json` | Cookies Playwright cho trang social |
| `--queries-only` | Chỉ in truy vấn rồi thoát |

## 4. Cấu trúc kết quả

```
output/
├── manifest.jsonl                  # mỗi dòng = 1 file đã xử lý (append-only)
├── manifest.csv                    # bản tóm tắt mở bằng Excel (UTF-8 BOM)
├── THPT/
│   ├── thpt_qg/
│   │   └── 2024/
│   │       ├── de/      de-thi-tieng-anh-thpt-qg-2024__a1b2c3d4.pdf
│   │       └── dap_an/  dap-an-tieng-anh-thpt-qg-2024__e5f6a7b8.pdf
│   └── cuoi_ky/2023/de/...
└── THCS/
    └── cuoi_ky/2023/de/...
```

Mỗi file kèm `*.meta.json` (nguồn, tiêu đề, cấp, kỳ thi, năm, hash, thời gian).

### Cột trong `manifest.csv`

`id, page_url, file_url, local_path, sha256, size, content_type, ext, title,
level, exam_type, year, subject, is_answer_key, source_site, discovered_via,
downloaded_at, status`

`status` ∈ `downloaded | skipped | duplicate | failed`. Thời gian dạng ISO-8601 UTC.

## 5. Cấu hình bằng file

Sửa `config.yaml` rồi chạy `python run.py --config config.yaml`. Cờ dòng lệnh
luôn ghi đè giá trị trong file. Xem `config.yaml` để biết toàn bộ tham số.

Danh sách nguồn ưu tiên (site-restricted search) nằm sẵn trong
`crawler/config.py` → `DEFAULT_SITE_SEARCH_DOMAINS` (VnDoc, download.vn,
thuvienhoclieu, tuyensinh247, hoc247, vietjack, loigiaihay, hoatieu, tailieu,
123docz, thi247, moon.vn, violet, doctailieu, tech12h, hocmai, **moet.gov.vn**,
**facebook.com**, **t.me**, scribd...). Việc khám phá **không** giới hạn ở các
domain này — search engine vẫn quét toàn web.

## 6. Mạng xã hội (Facebook / Telegram / ...)

- Bài **công khai** thường xuất hiện qua search engine (`site:facebook.com ...`,
  `site:t.me ...`) và được xử lý như trang web thường.
- Nội dung **sau đăng nhập** (nhóm kín, file đính kèm yêu cầu login) cần phiên
  đăng nhập: tạo `storage_state.json` bằng Playwright rồi truyền
  `--storage-state storage_state.json`. Bạn tự chịu trách nhiệm tuân thủ điều
  khoản dịch vụ của từng nền tảng.
- CDN ảnh/video của mạng xã hội hay đổi URL và chặn hotlink ⇒ tỉ lệ tải về thấp
  hơn các kho tài liệu giáo dục. Đây là giới hạn thực tế, không phải lỗi tool.

## 7. Lưu ý sử dụng có trách nhiệm

- Mặc định **tôn trọng `robots.txt`** và **giãn nhịp 1.5s/đỉnh-domain**. Hãy giữ
  như vậy trừ khi bạn có quyền crawl mạnh hơn.
- Chỉ dùng cho mục đích học tập / lưu trữ cá nhân. Tôn trọng bản quyền và điều
  khoản của nguồn. Không bỏ `--no-robots` trên site không cho phép.
- File quá lớn (mặc định > 80MB) bị bỏ qua; ảnh < 20KB (logo/icon) bị lọc.

## 8. Kiểm thử

```powershell
python tests/test_classify.py          # không cần pytest
# hoặc
python -m pytest tests/ -q
```

## 9. Cấu trúc mã nguồn

| File | Vai trò |
|------|---------|
| `crawler/core.py` | Model (`ExamPaper`, `FileAsset`), hằng số, helper text/URL, logging |
| `crawler/config.py` | Dataclass cấu hình + nạp `config.yaml` + danh sách nguồn mặc định |
| `crawler/net.py` | HTTP client (httpx) + fallback Playwright + rate limit + robots |
| `crawler/classify.py` | Nhận diện cấp/kỳ thi/năm/đáp án + sinh truy vấn (tiếng Việt) |
| `crawler/search.py` | Provider tìm kiếm: DuckDuckGo (mặc định), Bing, Google CSE |
| `crawler/extract.py` | Bóc link file/Drive/Docs + nút tải; đề xuất link để lần theo |
| `crawler/store.py` | Tải file, khử trùng lặp, ghi manifest + sidecar |
| `crawler/pipeline.py` | Điều phối BFS đa luồng: discover → fetch → extract → download |
| `crawler/cli.py` / `run.py` | Giao diện dòng lệnh / entry point |

### Mở rộng cho 1 website cụ thể

`GenericExtractor` đã xử lý tốt hầu hết kho đề. Nếu cần tinh chỉnh cho 1 site,
kế thừa nó trong `crawler/extract.py`:

```python
class VnDocExtractor(GenericExtractor):
    name = "vndoc"
    domains = ("vndoc.com",)
    # override _title / _scan_links nếu cần
_SITE_EXTRACTORS.append(VnDocExtractor())
```

## 10. Antigravity agent chạy như thế nào

```bash
pip install -r requirements.txt
python -m playwright install chromium        # tuỳ chọn nhưng nên có
python run.py --out output --years-back 5 --max-pages 400
```

Agent có thể đọc `output/manifest.jsonl` (mỗi dòng 1 JSON) để biết đã tải được
gì, lọc theo `level` / `exam_type` / `year` / `is_answer_key`, và chạy lại an
toàn — các file đã có trong manifest sẽ được bỏ qua (idempotent).
