# ggmap_to_gpx — Google My Maps → GPX Exporter

Công cụ trích xuất các tuyến đường (routes / layers) từ link **Google My Maps** (`/maps/d/...`), cho phép tick chọn từng cự ly hoặc gộp nhiều route và xuất ra file **GPX 1.1** chuẩn để dùng cho **Garmin, Coros, Suunto, Strava, AllTrails...**

> Không cần cài đặt thư viện ngoài — chỉ sử dụng **Python 3.9+** với thư viện chuẩn có sẵn.

---

## Tính năng chính

- **Tự động nhận diện mọi layer/route** trong link Google My Maps (ví dụ các cự ly `15KM`, `25KM`, `45KM`, `60KM`).
- **Hỗ trợ cả khi bản đồ tắt nút tải KML:** Tự động thử tải KML trước và fallback sang giải mã dữ liệu `viewer` (`_pageData`) nếu gặp `HTTP 403`.
- **Tick chọn linh hoạt:** Chọn 1 route, chọn nhiều route để gộp vào 1 file `.gpx`, hoặc xuất tách từng file riêng.
- **Xem trước đường chạy (Preview):** Hiển thị hình dáng tuyến đường và vị trí các điểm CP/Waypoint trực tiếp trước khi xuất.
- **Lọc Waypoint thông minh:** Tùy chọn giữ/bỏ các điểm mốc CP và tự động loại bỏ marker `Start of ...` / `End of ...` bị trùng với `START-FINISH`.
- **3 giao diện sử dụng:** Desktop App (Tkinter), Web UI cục bộ, và CLI.

---

## Yêu cầu hệ thống

- **Python 3.9+** (trên Windows mặc định đã đi kèm `tkinter`).
- Kết nối Internet để tải dữ liệu từ link Google My Maps.

---

## Hướng dẫn sử dụng

### 1. Phiên bản Desktop App (Tkinter)
Nhấp đúp vào [run_desktop.bat](run_desktop.bat) (trên Windows) hoặc chạy lệnh:
```bash
python desktop_app.py
```
Các bước trên giao diện Desktop:
1. Dán link Google My Maps vào ô nhập liệu và bấm **Tải danh sách Route** (hoặc nhấn `Enter`).
2. Bấm vào từng route để xem hình dáng đường chạy ở khung bên phải, tick chọn các route cần xuất.
3. Chọn tùy chọn Waypoints và chế độ **Gộp 1 file GPX** hoặc **Xuất riêng từng file**.
4. Bấm **Xuất file GPX** và chọn nơi lưu trên máy.

### 2. Phiên bản Web App (Chạy trên trình duyệt)
Nhấp đúp vào [run.bat](run.bat) (trên Windows) hoặc chạy lệnh:
```bash
python web_app.py
```
Trình duyệt sẽ tự động mở tại `http://127.0.0.1:8765`:
1. Dán link Google My Maps → bấm **Tải danh sách Route**.
2. Tick chọn các route muốn xuất (kèm ảnh SVG thu nhỏ của từng route).
3. Bấm **Xuất file GPX** để tải về file `.gpx` (hoặc `.zip` nếu chọn xuất tách nhiều file).

### 3. Phiên bản dòng lệnh (CLI)
Liệt kê toàn bộ route có trong link:
```bash
python mymaps_gpx.py --url "<LINK_GOOGLE_MY_MAPS>" --list
```

Xuất route khớp theo tên (ví dụ chỉ xuất cự ly `25KM`):
```bash
python mymaps_gpx.py --url "<LINK_GOOGLE_MY_MAPS>" --match "25KM" --out HMT_25KM.gpx
```

Xuất theo số thứ tự layer và tách thành nhiều file riêng:
```bash
python mymaps_gpx.py --url "<LINK_GOOGLE_MY_MAPS>" --layers "0,1" --split --out ./out
```

Các cờ CLI hỗ trợ thêm:
- `--no-waypoints`: Không xuất các điểm mốc `<wpt>`, chỉ giữ đường `<trk>`.
- `--keep-auto-markers`: Giữ lại các điểm `Start of ...` / `End of ...` tự sinh.

---

## Cấu trúc dự án & Tài liệu kỹ thuật

```text
ggmap_to_gpx/
├── mymaps_gpx.py      # Lõi trích xuất Google My Maps -> GPX 1.1 & CLI
├── desktop_app.py     # Ứng dụng Desktop (Tkinter GUI)
├── web_app.py         # Ứng dụng Web cục bộ (HTTP Server + SPA)
├── run_desktop.bat    # Launcher nhanh cho Desktop App (Windows)
├── run.bat            # Launcher nhanh cho Web App (Windows)
├── ARCHITECTURE.md    # Tài liệu kiến trúc hệ thống
├── HOW_IT_WORKS.md    # Tài liệu chi tiết cách thức hoạt động
└── README.md          # Hướng dẫn sử dụng
```

Xem thêm chi tiết kỹ thuật tại:
- [Kiến trúc hệ thống (ARCHITECTURE.md)](ARCHITECTURE.md)
- [Cách thức hoạt động (HOW_IT_WORKS.md)](HOW_IT_WORKS.md)
