# Kiến trúc hệ thống (System Architecture)

Dự án **ggmap_to_gpx** được thiết kế theo kiến trúc **chia sẻ lõi (Shared Core Architecture)**, tách biệt phần xử lý dữ liệu bản đồ/GPX khỏi các lớp giao diện người dùng (Desktop GUI, Web UI, và CLI). Toàn bộ hệ thống chỉ sử dụng **Thư viện chuẩn Python (Python Standard Library)**, không phụ thuộc gói bên thứ ba.

## 1. Sơ đồ tổng quan

```mermaid
flowchart TD
    subgraph UI["Lớp giao diện (Presentation Layer)"]
        D["Desktop App\n(desktop_app.py - Tkinter)"]
        W["Web App\n(web_app.py - HTTP Server + SPA)"]
        C["CLI\n(mymaps_gpx.py --url / --list / --match)"]
    end

    subgraph Core["Lớp nghiệp vụ & Xử lý (Core Engine - mymaps_gpx.py)"]
        URL["extract_mid_and_key()\nGiải mã link & redirect"]
        FETCH["fetch_map_layers()\nKML + Viewer _pageData Fallback"]
        MODEL["Data Models\nParsedMap / MapLayer / Track / Waypoint"]
        PREV["compute_layer_preview()\nChiếu & rút gọn tọa độ 2D"]
        GPX["build_gpx()\nXuất XML chuẩn GPX 1.1"]
    end

    subgraph External["Nguồn dữ liệu ngoài"]
        GM_KML["Google My Maps /kml"]
        GM_VIEW["Google My Maps /viewer"]
    end

    D --> URL
    W --> URL
    C --> URL
    D --> PREV
    W --> PREV
    D --> GPX
    W --> GPX
    C --> GPX

    URL --> FETCH
    FETCH --> GM_KML
    FETCH --> GM_VIEW
    FETCH --> MODEL
    MODEL --> PREV
    MODEL --> GPX
```

## 2. Cấu trúc các thành phần

| Tệp | Vai trò | Công nghệ chính |
| :--- | :--- | :--- |
| `mymaps_gpx.py` | Lõi xử lý (Core Engine) + giao diện dòng lệnh (CLI) | `urllib.request`, `xml.etree.ElementTree`, `json`, `re`, `argparse`, `dataclasses` |
| `desktop_app.py` | Ứng dụng Desktop chạy trực tiếp trên cửa sổ OS | `tkinter`, `ttk`, `tk.Canvas`, `threading`, `filedialog` |
| `web_app.py` | Máy chủ Web cục bộ + giao diện trình duyệt một trang | `http.server.ThreadingHTTPServer`, `zipfile`, HTML/CSS/JS thuần |
| `run_desktop.bat` | Trình khởi chạy nhanh bản Desktop trên Windows | Batch script |
| `run.bat` | Trình khởi chạy nhanh bản Web trên Windows | Batch script |

## 3. Mô hình dữ liệu (Data Models)

Trong `mymaps_gpx.py`, dữ liệu sau khi trích xuất từ Google My Maps được chuẩn hóa về 4 `dataclass` bất biến về cấu trúc:

```mermaid
classDiagram
    class ParsedMap {
        +str mid
        +str title
        +str source
        +list~MapLayer~ layers
    }
    class MapLayer {
        +int index
        +str layer_id
        +str name
        +list~Waypoint~ waypoints
        +list~Track~ tracks
        +total_distance_km() float
        +total_track_points() int
    }
    class Track {
        +str name
        +list segments
        +str desc
        +point_count() int
        +distance_km() float
    }
    class Waypoint {
        +str name
        +float lat
        +float lon
        +Optional~float~ ele
        +str desc
    }

    ParsedMap "1" --> "*" MapLayer
    MapLayer "1" --> "*" Track
    MapLayer "1" --> "*" Waypoint
```

## 4. Chiến lược trích xuất kép (Dual-Source Strategy)

1. **Ưu tiên 1 — Endpoint `/kml` (`_parse_kml_bytes`):**
   Khi chủ sở hữu bản đồ bật quyền tải KML/KMZ công khai, Google trả về XML KML đầy đủ (có thể bao gồm cả cao độ `<ele>`).
2. **Dự phòng tự động — Endpoint `/viewer` (`_parse_viewer_html`):**
   Nhiều bản đồ công khai tắt nút tải KML (server trả về HTTP `403 Forbidden`). Khi đó hệ thống tự động tải HTML của trang `/viewer` và trích xuất biến JSON nhúng `var _pageData = "..."` để lấy toàn bộ layer, tọa độ đường chạy và các điểm mốc (waypoints).

## 5. Thiết kế giao diện & Tách biệt xử lý bất đồng bộ

- **Desktop App (`MyMapsDesktopApp`):**
  - Tác vụ mạng (`fetch_map_layers`) chạy trên `threading.Thread(..., daemon=True)` để không làm treo vòng lặp sự kiện UI của Tkinter; kết quả được đẩy về luồng chính qua `root.after(0, ...)`.
  - Dùng chung `compute_layer_preview()` từ lõi để vẽ trực tiếp đường chạy và điểm CP lên `tk.Canvas` tự co giãn theo kích thước cửa sổ.
- **Web App (`AppHandler`):**
  - Sử dụng `ThreadingHTTPServer` gắn trên `127.0.0.1` (mặc định cổng `8765`, tự tìm cổng trống nếu bị chiếm).
  - Giữ bộ nhớ đệm `_MAP_CACHE` có khóa `_CACHE_LOCK` theo `mid` để khi người dùng bấm xuất file không phải tải lại dữ liệu từ Google.
  - Hỗ trợ nén nhiều file `.gpx` thành `.zip` trong bộ nhớ (`io.BytesIO` + `zipfile.ZipFile`) khi chọn chế độ tách file.
