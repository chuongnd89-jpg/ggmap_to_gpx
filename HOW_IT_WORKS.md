# Cách thức hoạt động (How It Works)

Tài liệu này mô tả chi tiết luồng xử lý bên trong hệ thống từ lúc người dùng dán đường link Google My Maps đến khi nhận được file `.gpx`.

## 1. Luồng xử lý tổng quát

```mermaid
sequenceDiagram
    actor User as Người dùng
    participant UI as Desktop / Web / CLI
    participant Core as mymaps_gpx.py
    participant Google as Google My Maps

    User->>UI: Nhập link Google My Maps
    UI->>Core: fetch_map_layers(url)
    Core->>Core: extract_mid_and_key(url)
    opt Link rút gọn chưa có mid
        Core->>Google: HTTP GET theo dõi redirect
        Google-->>Core: URL đích chứa mid
    end
    Core->>Google: GET /maps/d/u/0/kml?mid=...&forcekml=1
    alt Trả về KML hợp lệ (HTTP 200)
        Google-->>Core: XML KML
        Core->>Core: _parse_kml_bytes()
    else Bị chặn (HTTP 403 / lỗi)
        Core->>Google: GET /maps/d/u/0/viewer?mid=...
        Google-->>Core: HTML chứa var _pageData
        Core->>Core: _parse_viewer_html()
    end
    Core-->>UI: ParsedMap (danh sách MapLayer)
    UI-->>User: Hiển thị checkbox từng route + Preview 2D

    User->>UI: Tick chọn route + cấu hình xuất
    UI->>Core: build_gpx(title, selected_layers, ...)
    Core-->>UI: Chuỗi XML chuẩn GPX 1.1
    UI-->>User: Lưu file .gpx (hoặc .zip)
```

## 2. Chi tiết từng bước xử lý

### Bước 1: Trích xuất `mid` và `resourcekey` (`extract_mid_and_key`)
- Mọi bản đồ Google My Maps đều được định danh bằng tham số `mid` (ví dụ `1AL6J5ZcBXhodeoNC37gRLjOiq8kA820`).
- Nếu link người dùng dán vào đã có `mid` (dạng `/viewer?mid=...`, `/edit?mid=...`, `/embed?mid=...`), hệ thống lấy trực tiếp từ query string.
- Nếu là link rút gọn (ví dụ `maps.app.goo.gl/...` hoặc link chuyển tiếp), hàm `_http_get` sẽ gửi request theo dõi redirect để lấy URL cuối cùng rồi mới tách `mid` và `resourcekey` (nếu có).

### Bước 2: Tải dữ liệu theo cơ chế Fallback
1. **Thử tải KML trước:**
   Hệ thống gọi `https://www.google.com/maps/d/u/0/kml?mid=<mid>&forcekml=1`. Nếu nhận được dữ liệu chứa thẻ `<kml`, hàm `_parse_kml_bytes` sẽ đọc các thẻ `<Folder>` (tương ứng từng layer) và `<Placemark>` (`<Point>` → `Waypoint`, `<LineString>` → `Track`).
2. **Fallback sang trang Viewer nếu KML trả về 403:**
   Khi chủ bản đồ tắt tính năng tải KML, endpoint `/kml` trả về `HTTP 403 Forbidden`. Lúc này `fetch_map_layers` chuyển sang tải HTML của `https://www.google.com/maps/d/u/0/viewer?mid=<mid>`, tìm chuỗi JSON trong `var _pageData = "...";` bằng biểu thức chính quy, giải mã escape 2 lớp (`json.loads('"' + ... + '"')` rồi `json.loads(...)`) để thu được cây dữ liệu đầy đủ.

### Bước 3: Giải mã cấu trúc `_pageData`
Trong JSON `_pageData` của Google My Maps:
- `data[1][2]`: Tên của bản đồ.
- `data[1][6]`: Mảng các layer (tương ứng các option tick chọn trên giao diện Google My Maps).
- Trong mỗi layer:
  - `layer[1]`, `layer[2]`: ID và tên hiển thị của layer (ví dụ `HMT_25KM_V260416`).
  - `layer[12][0][13][0]`: Danh sách các đối tượng hình học (features):
    - `f[5]`: Chứa thuộc tính `name` và `description`.
    - `f[1]`: Tọa độ điểm (`Point`) dạng `[[[lat, lon]]]` → chuyển thành `Waypoint`.
    - `f[2]`: Danh sách các đoạn đường (`LineString`) dạng `[[[[[lat, lon]], ...]]]` → chuyển thành `Track` với một hoặc nhiều `segments`.

### Bước 4: Tính quãng đường & Dựng hình xem trước (`haversine_m`, `compute_layer_preview`)
- **Tính quãng đường 2D:** Với từng cặp điểm liên tiếp trong mỗi `Track`, hàm `haversine_m()` tính khoảng cách cung lớn trên bề mặt Trái Đất (bán kính `R = 6,371,000 m`), cộng dồn ra `km`.
- **Dựng hình xem trước (Preview):**
  - Để bản đồ không bị méo theo vĩ độ, hệ thống nhân kinh độ với hệ số hiệu chỉnh `cos(mid_lat)` (`lon_scale = max(0.1, cos(radians(mid_lat)))`).
  - Co giãn đều toàn bộ điểm vào khung hình vuông có lề `pad`, đồng thời giảm mật độ điểm (`step = max(1, len(seg) // max_points)`) để trình duyệt (SVG) và Tkinter (`Canvas.create_line`) vẽ mượt mà ngay cả với track hàng chục nghìn điểm.

### Bước 5: Tạo XML chuẩn GPX 1.1 (`build_gpx`)
- Sinh thẻ gốc `<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">`.
- **Xử lý Waypoints (`<wpt>`):**
  - Nếu người dùng bật tùy chọn bỏ mốc tự sinh (`skip_auto_start_end=True`), các điểm có tên bắt đầu bằng `Start of ` hoặc `End of ` sẽ bị loại bỏ nếu nằm trong bán kính `< 25 m` so với một waypoint chính thức khác (ví dụ `START-FINISH`), tránh trùng lặp trên đồng hồ GPS.
  - Khử trùng lặp nếu nhiều layer được gộp chung và chia sẻ cùng một điểm CP (như `START-FINISH` hoặc `CP01 PIT STOP`).
- **Xử lý Tracks (`<trk>` / `<trkseg>` / `<trkpt>`):**
  - Xuất toàn bộ các điểm tọa độ theo đúng thứ tự (`lat`, `lon` làm tròn 6 chữ số thập phân ~ 0.11 m; kèm `<ele>` nếu nguồn KML có cao độ).
  - Escape toàn bộ ký tự đặc biệt XML (`&`, `<`, `>`, `"`) bằng `xml.sax.saxutils.escape`.

## 3. Lưu ý về dữ liệu độ cao (Elevation)
- Khi dữ liệu lấy từ trang `/viewer` (`_pageData`), Google My Maps chỉ truyền tọa độ 2D (`lat`, `lon`) cho đường vẽ trên trình duyệt, không kèm độ cao `<ele>` theo từng điểm.
- Thay vì chèn độ cao giả (`0`), file GPX sẽ bỏ qua thẻ `<ele>` ở các điểm không có cao độ. Khi bạn nhập file này vào **Garmin Connect**, **Coros**, **Strava** hoặc **Suunto**, các nền tảng đó sẽ tự động đối chiếu bản đồ địa hình số (DEM) để tính lại biểu đồ độ cao và tổng leo (elevation gain) chính xác.
