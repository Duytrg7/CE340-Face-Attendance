# Hệ Thống Chấm Công Bằng Nhận Diện Khuôn Mặt

**Tiếng Việt** | [English](./README.md)

Hệ thống chấm công thời gian thực xây dựng trên **Raspberry Pi 4**, sử dụng **OpenCV** và **face_recognition** để phát hiện và nhận diện khuôn mặt đã đăng ký, **SQLite** để lưu lịch sử chấm công, và giao diện **CustomTkinter** để vận hành cục bộ.

---

## Tổng Quan

Dự án này tự động hóa việc chấm công bằng nhận diện khuôn mặt:
- Thu nhận video thời gian thực từ webcam USB **Logitech C270**
- Phát hiện và nhận diện khuôn mặt đã đăng ký dựa trên vector đặc trưng 128 chiều
- Yêu cầu khuôn mặt xuất hiện liên tục đủ thời gian xác nhận trước khi ghi nhận
- Tự động xen kẽ trạng thái Vào/Ra dựa trên bản ghi gần nhất
- Lưu lịch sử chấm công cục bộ bằng SQLite, có giao diện CustomTkinter để quản lý và xuất CSV

**Công nghệ sử dụng:** Raspberry Pi 4 · Logitech C270 · OpenCV · face_recognition · CustomTkinter · SQLite

---

## Sơ Đồ Khối Hệ Thống

```mermaid
flowchart TB
    CAM["Logitech C270\n(Webcam USB UVC)"] --> PI[("Raspberry Pi 4")]
    PI --> REC["Khối nhận diện\nOpenCV + face_recognition"]
    REC --> CONFIRM["Logic xác nhận\nLiên tục 3s + cooldown 10s"]
    CONFIRM --> DB[("SQLite\nattendance.db")]
    PI --> GUI["CustomTkinter GUI\n3 tab"]
    DB --> GUI
```

**Các thành phần:**

| Thành phần | Vai trò |
|---|---|
| Logitech C270 | Webcam USB UVC, thu hình 640×480 MJPG |
| Raspberry Pi 4 | Bộ xử lý trung tâm — điều phối camera, nhận diện, GUI và database |
| Khối nhận diện | OpenCV + face_recognition (HOG detector), tạo encoding 128 chiều và so sánh với vector đã lưu |
| Logic xác nhận | Yêu cầu xuất hiện liên tục 3 giây trước khi ghi, kèm cooldown 10 giây để tránh ghi trùng |
| Cơ sở dữ liệu SQLite | Lưu lịch sử chấm công (id, tên, timestamp, loại) |
| CustomTkinter GUI | Giao diện 3 tab: Điểm danh, Quản lý khuôn mặt, Lịch sử |

---

## Hình Ảnh Phần Cứng

<p align="center">
  <img src="images/hardware_overview.png" alt="Raspberry Pi 4 và Logitech C270" width="600">
</p>

Bố trí Raspberry Pi 4 và webcam Logitech C270.

---

## Giao Diện GUI

**Tab Điểm danh** — hình ảnh camera trực tiếp kèm bounding box, trạng thái hệ thống (FPS, trạng thái nhận diện, cooldown), và bảng điểm danh gần nhất.

<img src="images/gui_attendance_tab.png" alt="Tab Điểm Danh" width="500">

**Tab Quản lý khuôn mặt** — đăng ký người mới, chụp ảnh khuôn mặt, train lại encoding, xem/sửa/xóa người dùng đã đăng ký.

<img src="images/gui_face_management_tab.png" alt="Tab Quản Lý Khuôn Mặt" width="500">

**Tab Lịch sử** — lọc lịch sử chấm công theo tên/ngày, làm mới, xuất CSV và xóa lịch sử.

<img src="images/gui_history_tab.png" alt="Tab Lịch Sử" width="500">

---

## Mô Tả Luồng Dữ Liệu

1. **Phát hiện** — Người xuất hiện trước camera; Logitech C270 truyền frame MJPG.
2. **Thu nhận** — `camera_thread` đọc frame từ webcam qua V4L2.
3. **Tiền xử lý** — Frame được thu nhỏ và phát hiện khuôn mặt bằng mô hình HOG.
4. **Mã hóa & So khớp** — Tạo encoding 128 chiều và so sánh với toàn bộ vector đã lưu bằng `face_distance`; chọn khoảng cách nhỏ nhất dưới ngưỡng tolerance (0.50).
5. **Ánh xạ tên** — `raw_name` khớp được ánh xạ sang `display_name` thông qua `people.json`.
6. **Xác nhận** — Hệ thống theo dõi thời gian người đó xuất hiện liên tục; chỉ sau khi đủ 3 giây liên tục mới tiến hành ghi chấm công.
7. **Kiểm tra cooldown** — Nếu người đó vừa được ghi trong 10 giây gần nhất, hệ thống bỏ qua để tránh ghi trùng.
8. **Xác định Vào/Ra** — Truy vấn bản ghi gần nhất của người đó: chưa có bản ghi hoặc bản ghi cuối là Ra → ghi Vào; bản ghi cuối là Vào → ghi Ra.
9. **Lưu trữ** — Bản ghi mới được ghi vào `attendance.db`.
10. **Cập nhật giao diện** — Kết quả được đẩy qua `frame_queue`; GUI cập nhật bảng điểm danh gần nhất và hiển thị popup trạng thái.

```mermaid
sequenceDiagram
    participant Cam as Logitech C270
    participant CT as camera_thread
    participant Rec as Khối nhận diện
    participant DB as SQLite
    participant GUI as CustomTkinter GUI

    Cam->>CT: Luồng frame MJPG
    CT->>Rec: Frame đã thu nhỏ
    Rec->>Rec: Phát hiện khuôn mặt + tạo encoding 128 chiều
    Rec->>Rec: So sánh với vector đã biết (face_distance < 0.50)
    alt Khớp
        Rec->>CT: raw_name → display_name
        CT->>CT: Theo dõi confirmed_time (liên tục 3s)
        alt Đã xác nhận và không trong cooldown
            CT->>DB: Truy vấn bản ghi cuối, xác định Vào/Ra
            DB-->>CT: Đã lưu bản ghi
            CT->>GUI: frame_queue (attendance_saved=True)
            GUI->>GUI: Cập nhật bảng + popup trạng thái
        end
    else Không khớp
        Rec->>CT: Unknown
    end
```

---

## Logic Nhận Diện & Chấm Công

| Tham số | Giá trị | Mục đích |
|---|---|---|
| FRAME_WIDTH × FRAME_HEIGHT | 640×480 | Độ phân giải thu hình |
| FOURCC | MJPG | Giảm băng thông USB so với YUYV |
| CV_SCALER | 4 | Thu nhỏ frame còn 1/4 trước khi nhận diện |
| PROCESS_EVERY_N_FRAMES | 8 | Chỉ chạy nhận diện mỗi 8 frame, các frame còn lại tái sử dụng kết quả gần nhất |
| Detector | HOG | Nhẹ, phù hợp CPU Raspberry Pi (so với CNN) |
| TOLERANCE | 0.50 | Ngưỡng khoảng cách để chấp nhận là khớp |
| Thời gian xác nhận | 3 giây | Yêu cầu xuất hiện liên tục trước khi ghi chấm công |
| Cooldown | 10 giây | Tránh cùng một người bị ghi nhiều lần liên tiếp |
| CONFIRM_GRACE_SECONDS | 2 giây | Mất mặt ngắn (trượt ~1 chu kỳ nhận diện) không làm đếm lại 3 giây |
| LEAVE_RESET_SECONDS | 3 giây | Sau khi ghi, phải rời khung hình ít nhất 3 giây mới được chấm lần tiếp (đứng yên không bị tự ghi Ra) |
| ADMIN_IDLE_TIMEOUT_SECONDS | 300 giây | Tự khóa chế độ admin khi không thao tác |

Mỗi người trong khung hình được xác nhận và tính cooldown độc lập. Nếu người đang được theo dõi biến mất quá `CONFIRM_GRACE_SECONDS`, entry `confirmed_time` của họ sẽ bị xóa — xuất hiện chập chờn không cộng dồn vào yêu cầu 3 giây.

---

## Kiến Trúc Đa Luồng

CustomTkinter yêu cầu thao tác widget phải chạy trên main thread. Để giữ GUI không bị đơ trong khi vòng lặp camera và train model chạy song song, hệ thống dùng `threading` kết hợp `queue.Queue` và `root.after()`.

| Luồng | Nhiệm vụ | Kênh giao tiếp |
|---|---|---|
| Main GUI thread | Render widget, xử lý sự kiện nút, cập nhật camera/status/bảng | Đọc queue qua `after()` |
| camera_thread | Mở webcam, đọc frame, nhận diện, ghi chấm công | `frame_queue` |
| capture_thread | Mở webcam cho cửa sổ chụp ảnh khuôn mặt | `capture_queue` |
| train_thread | Duyệt dataset và tạo lại `encodings.pickle` | `train_queue` |

> Thread nền không trực tiếp cập nhật widget — nó chỉ đưa dict vào queue, main thread đọc queue và cập nhật giao diện.

---

## Cơ Sở Dữ Liệu

**Bảng `attendance`**

| Cột | Kiểu / Ý nghĩa |
|---|---|
| id | Khóa chính tự tăng |
| name | Tên hiển thị có dấu |
| timestamp | Thời điểm chấm công |
| type | Vào hoặc Ra |

Các thao tác chính: `init_db()`, `insert_attendance(name)`, `get_recent_attendance(limit)`, `get_attendance_records(name_filter, date_filter)`, `clear_attendance_records()`.

---

## Tính Năng

- Phát hiện và nhận diện khuôn mặt thời gian thực (OpenCV + face_recognition, encoding 128 chiều)
- Xác nhận xuất hiện liên tục (3s) kèm cooldown (10s) để tránh ghi trùng
- Tự động xen kẽ Vào/Ra dựa trên bản ghi gần nhất
- Kiến trúc đa luồng (camera, chụp ảnh, training) giữ GUI luôn mượt
- Giao diện CustomTkinter với 3 tab: Điểm danh, Quản lý khuôn mặt, Lịch sử
- Quản lý dataset khuôn mặt: thêm/sửa/xóa người, chụp ảnh, train lại encoding
- Lịch sử chấm công có lọc theo tên/ngày và xuất CSV (UTF-8-SIG cho tiếng Việt)
- Xóa an toàn với backup tự động vào `deleted_dataset/`
- Phân quyền user/admin: mặc định chỉ dùng tab Điểm danh; tab Quản lý khuôn mặt và Lịch sử cần mật khẩu admin (lưu dạng băm PBKDF2 trong `admin_config.json`), tự khóa sau 5 phút không thao tác

## Kiến Trúc 2 App (cuối kỳ): Màn Hình Điểm Danh + Cổng Quản Lý

| | Màn hình điểm danh (`scripts/kiosk.py`) | Cổng quản lý web (`webapp/app.py`) |
|---|---|---|
| Công nghệ | CustomTkinter, toàn màn hình trên màn hình nối Pi | FastAPI + HTML/JS, mở bằng trình duyệt trong mạng LAN |
| Người dùng | Mọi người, không cần đăng nhập | Nhân viên và admin, có đăng nhập |
| Chức năng | Video nhận diện, phản hồi “Giữ khuôn mặt… / ✓ Tên · VÀO · giờ”, FPS và thời gian nhận diện | **Nhân viên:** chỉ xem lịch sử của mình (lọc theo tháng/ngày, xuất CSV). **Admin:** tổng quan hôm nay, toàn bộ lịch sử, quản lý khuôn mặt (chụp ảnh, train), tài khoản |
| Webcam | Chỉ app này mở webcam | Không mở webcam |

- **Chấm công:** màn hình điểm danh ghi vào `attendance.db`; cổng quản lý đọc từ đó (SQLite WAL, 2 tiến trình đọc/ghi cùng lúc).
- **Lệnh điều khiển:** cổng quản lý gọi API nội bộ của màn hình điểm danh tại `127.0.0.1:8001` (chỉ nghe nội bộ): chụp ảnh đăng ký, xem trước, nạp lại model sau khi train hoặc sửa tên.
- **Tách nhận diện khỏi camera:** luồng camera chỉ đọc frame; nhận diện chạy ở **tiến trình riêng** và luôn lấy frame mới nhất; mốc 3 giây được kiểm tra theo thời gian thực (10 lần/giây) thay vì theo chu kỳ 8 frame.
- **Tài khoản:** bảng `users` trong `attendance.db` (mật khẩu PBKDF2). Admin tạo tài khoản nhân viên gắn với một người đã đăng ký khuôn mặt; nhân viên phải đổi mật khẩu ở lần đăng nhập đầu. Mật khẩu admin cũ trong `admin_config.json` được tự chuyển thành tài khoản `admin`. Phiên admin tự khóa sau 5 phút, nhân viên 15 phút; khóa 60 giây sau 5 lần sai.
- **Dữ liệu:** bảng `attendance` có thêm cột `raw_name` (tự điền cho bản ghi cũ) để lịch sử nhân viên không mất khi đổi tên hiển thị.

```bash
pip install -r webapp/requirements-web.txt
./scripts/run_kiosk.sh          # trên màn hình nối với Pi (Esc để thoát, --windowed để chạy trong cửa sổ)
./webapp/run_web.sh             # rồi mở http://<ip-pi>:8000 trên laptop/điện thoại
```

> `scripts/gui_ctk.py` (GUI 3 tab cũ) vẫn giữ để tham khảo nhưng không chạy cùng lúc với màn hình điểm danh (tranh webcam). Cổng web chạy HTTP thường, chỉ dùng trong mạng LAN.

## Phần Cứng Sử Dụng

- Raspberry Pi 4
- Webcam USB Logitech C270
- Power Adapter 5V 3A USB-C
- Thẻ microSD 64GB
- Dây MicroHDMI to HDMI + Video Capture Card: hiện Raspberry OS lên màn hình laptop để có được trải nghiệm mượt mà hơn

## Cấu Trúc Project

```
face-recognition-attendance/
├── images/                         # Hình ảnh phần cứng và screenshot GUI
│   ├── hardware_overview.jpg
│   ├── gui_attendance_tab.jpg
│   ├── gui_face_management_tab.jpg
│   └── gui_history_tab.jpg
├── webapp/                       # Cổng quản lý web: FastAPI + HTML/JS (app.py, static/)
├── scripts/
│   ├── admin_auth.py              # Mật khẩu admin (PBKDF2), đặt/đổi mật khẩu từ terminal
│   ├── accounts.py                # Tài khoản cổng quản lý (bảng users, PBKDF2, vai trò)
│   ├── attendance_logic.py        # Luật xác nhận 3 s / cooldown 10 s / phải rời khung
│   ├── kiosk.py                   # Màn hình điểm danh (CustomTkinter, toàn màn hình) + API nội bộ
│   ├── kiosk_engine.py            # Luồng camera + tiến trình nhận diện
│   ├── capture_images.py          # Cửa sổ chụp ảnh khuôn mặt
│   ├── database.py                 # Khởi tạo SQLite, ghi/đọc lịch sử chấm công
│   ├── gui_ctk.py                  # GUI 3 tab trước khi tách 2 app (giữ để tham khảo)
│   ├── gui.py                      # Bản GUI cũ (legacy, không còn sử dụng)
│   ├── model_trainer.py            # Đóng gói quá trình tạo encoding
│   ├── people_manager.py           # Quản lý people.json và dataset (thêm/sửa/xóa)
│   ├── recognize.py                # Logic nhận diện
│   ├── test_camera_simple.py       # Script test camera độc lập
│   └── train_model.py              # Script train/encode độc lập
├── .gitignore
├── README.md                       # Tổng quan hệ thống (Tiếng Anh)
├── README.vi.md                    # Tổng quan hệ thống (file này, Tiếng Việt)
└── people.example.json             # Template cho people.json (không có dữ liệu thật)
```

> Các file runtime/tự sinh như `dataset/`, `deleted_dataset/`, `encodings.pickle`, `attendance.db`, `venv/` đã được loại trừ bằng `.gitignore` và sẽ không xuất hiện trên GitHub — xem mục Bảo Mật & Quyền Riêng Tư bên dưới.

---

## Bảo Mật & Quyền Riêng Tư

- Dataset ảnh khuôn mặt là dữ liệu sinh trắc học — **tuyệt đối không đưa lên repo public**.
- `attendance.db` chứa lịch sử cá nhân — hạn chế chia sẻ.
- Repo public chỉ nên chứa mã nguồn, README, requirements, và file cấu hình mẫu không có dữ liệu thật (`people.example.json` thay vì `people.json`).
