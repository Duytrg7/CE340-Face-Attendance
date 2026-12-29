# Hệ thống chấm công bằng nhận diện khuôn mặt trên Raspberry Pi 4

**Tiếng Việt** | [English](./README.md)

Đồ án môn CE340 – Trí tuệ nhân tạo cho hệ thống nhúng, Trường Đại học Công nghệ Thông tin, ĐHQG-HCM.
Giảng viên hướng dẫn: ThS. Phạm Minh Quân.

| Sinh viên | MSSV |
|---|---|
| Trương Sĩ Duy | 23520396 |
| Nguyễn Đào Duy | 23520373 |
| Trịnh Minh Duy | 23520393 |

## Tổng quan

Hệ thống nhận diện khuôn mặt và ghi lượt Vào/Ra ngay trên Raspberry Pi 4, không gửi hình ảnh lên đám mây. Phần mềm gồm hai ứng dụng dùng chung một cơ sở dữ liệu:

| | Màn hình điểm danh | Cổng quản lý web |
|---|---|---|
| Mã nguồn | `scripts/kiosk.py` | `webapp/app.py` |
| Công nghệ | CustomTkinter, chạy trên màn hình nối với Pi | FastAPI + HTML/JS, mở bằng trình duyệt trong mạng LAN |
| Người dùng | Mọi người, không cần đăng nhập | Nhân viên và admin, có đăng nhập |
| Chức năng | Video nhận diện, đếm ngược 3 giây, thông báo Vào/Ra | **Nhân viên:** xem, xuất lịch sử của chính mình. **Admin:** tổng quan, lịch sử toàn bộ, quản lý khuôn mặt và tài khoản |

## Sơ đồ khối

```mermaid
flowchart LR
    CAM["Khối thu nhận ảnh"] -->|USB| REC["Khối nhận diện"]
    REC -->|IPC| ATT["Khối xử lý chấm công"]
    ATT -->|HDMI| DISP["Khối hiển thị"]
    ATT -->|SQL| DB[("Khối lưu trữ")]
    FACE[("Dữ liệu khuôn mặt")] -->|đọc file| REC
    WEB["Khối quản lý"] <-->|SQL| DB
    WEB -->|ghi file| FACE
    WEB -.->|HTTP nội bộ| ATT
    USER["Người dùng"] <-->|HTTP| WEB
```

## Luồng nhận dạng

1. Luồng camera đọc khung hình 640×480 MJPG và gửi khung mới nhất cho tiến trình nhận diện khi tiến trình này rảnh.
2. Khuôn mặt được phát hiện bằng HOG + SVM trên ảnh thu nhỏ 1/2.
3. Khuôn mặt được căn chỉnh theo 5 điểm mốc. Mạng ResNet của dlib tạo vector 128 chiều từ ảnh gốc.
4. Vector được so với dữ liệu đã đăng ký bằng khoảng cách Euclid. Khoảng cách nhỏ nhất dưới 0,40 thì nhận là người đó, ngược lại là Người lạ.
5. Khuôn mặt được giữ đủ 3 giây thì ghi Vào hoặc Ra, dựa trên bản ghi gần nhất của người đó.

Mạng ResNet là mô hình đã huấn luyện sẵn và được dùng nguyên trạng. Nút **Train** trên cổng web chỉ tạo vector đặc trưng cho ảnh đăng ký, không cập nhật trọng số của mạng.

| Tham số | Giá trị |
|---|---|
| Tỉ lệ ảnh khi phát hiện | 1/2 |
| Ngưỡng khoảng cách | 0,40 |
| Thời gian giữ mặt | 3 giây |
| Thời gian chờ sau khi ghi | 10 giây |
| Thời gian phải rời khung hình trước lượt tiếp theo | 3 giây |
| Số ảnh đăng ký | 10–20 ảnh/người |

## Phần cứng

<img src="images/hardware_overview.png" alt="Raspberry Pi 4, webcam C270, nguồn và thẻ nhớ" width="500">

- Raspberry Pi 4, 4 GB RAM, Raspberry Pi OS 64-bit
- Webcam USB Logitech C270
- Nguồn 5V/3A USB-C, thẻ microSD, màn hình HDMI

## Cài đặt

```bash
sudo apt update
sudo apt install -y git cmake build-essential python3-dev python3-venv python3-tk
git clone https://github.com/Duytrg7/CE340-Face-Attendance.git
cd CE340-Face-Attendance
python3 -m venv venv
./venv/bin/pip install "setuptools<81" numpy opencv-python pillow customtkinter face_recognition
./venv/bin/pip install -r webapp/requirements-web.txt
```

`face_recognition` cần biên dịch dlib nên bước cài đặt trên Pi có thể mất nhiều thời gian.

## Chạy chương trình

```bash
./scripts/run_kiosk.sh      # màn hình điểm danh, nhấn Esc để thoát
./webapp/run_web.sh         # cổng web, mở http://<ip-của-pi>:8000
```

Lần chạy đầu tiên:

1. Mở cổng web và tạo tài khoản admin.
2. Vào **Khuôn mặt**, thêm người và chụp 10–20 ảnh. Màn hình điểm danh phải đang chạy.
3. Nhấn **Train** để tạo dữ liệu đăng ký.
4. Tạo tài khoản nhân viên và liên kết với người vừa đăng ký.

Quên mật khẩu admin: chạy `./venv/bin/python scripts/reset_password.py` trên Pi.

## Đo đạc và đánh giá

```bash
# FPS, thời gian nhận diện, độ trễ, RAM, nhiệt độ (khi hai ứng dụng đang chạy)
./venv/bin/python scripts/measure.py 120

# Chụp ảnh kiểm tra (tắt màn hình điểm danh trước)
./venv/bin/python scripts/evaluate.py --capture ten_nguoi --gui

# Ma trận nhầm lẫn, precision, recall, FAR, FRR theo từng ngưỡng
./venv/bin/python scripts/evaluate.py --test-dir test_images
```

Hiệu năng đo trên Raspberry Pi 4:

| Chỉ số | Kết quả |
|---|---|
| Tốc độ camera | khoảng 15 FPS, cả khi chờ và khi nhận diện |
| Thời gian một lần nhận diện | trung bình khoảng 443 ms |
| Độ trễ chấm công | trung vị 3,75 giây trên 6 lượt, gồm 3 giây giữ mặt |
| RAM toàn hệ thống | tối đa 2,24 GB |
| Nhiệt độ CPU | tối đa 76 °C |

Đánh giá nhận diện trên 42 ảnh kiểm tra tách riêng của 2 người, và 48 lượt giả lập người lạ (bỏ từng người khỏi dữ liệu đăng ký):

| Ngưỡng | Precision | Recall | FAR | FRR |
|---|---|---|---|---|
| 0,35 | 100% | 85,7% | 0% | 14,3% |
| **0,40** | **100%** | **90,5%** | **0%** | **9,5%** |
| 0,45 | 100% | 90,5% | 0% | 9,5% |
| 0,50 | 59,4% | 90,5% | 54,2% | 9,5% |

Các số này chỉ đúng cho tập kiểm tra nhỏ nói trên, chưa đại diện cho độ chính xác khi triển khai thực tế. Ngưỡng 0,40 được chọn trên chính tập này nên cần kiểm chứng lại bằng dữ liệu mới.

## Cấu trúc thư mục

```
CE340-Face-Attendance/
├── scripts/
│   ├── kiosk.py               # Màn hình điểm danh và API nội bộ
│   ├── kiosk_engine.py        # Luồng camera, tiến trình nhận diện, so khớp
│   ├── attendance_logic.py    # Quy tắc 3 giây, thời gian chờ, rời khung hình
│   ├── model_trainer.py       # Tạo vector đặc trưng từ ảnh đăng ký
│   ├── people_manager.py      # Danh sách người và thư mục ảnh
│   ├── database.py            # Dữ liệu chấm công
│   ├── accounts.py            # Tài khoản và vai trò
│   ├── measure.py             # Đo hiệu năng
│   ├── evaluate.py            # Đánh giá nhận diện
│   └── reset_password.py      # Đặt lại mật khẩu
├── webapp/                    # Cổng quản lý web (app.py, static/)
├── images/
└── people.example.json        # Mẫu của people.json, không chứa dữ liệu thật
```

Các file `gui.py`, `gui_ctk.py`, `recognize.py`, `capture_images.py` và `train_model.py` thuộc phiên bản trước, được giữ để tham khảo. Không chạy chúng cùng lúc với màn hình điểm danh vì webcam chỉ phục vụ một chương trình.

## Hạn chế

- Chưa phân biệt được người thật với ảnh chụp.
- Ngưỡng 0,40 được chọn từ dữ liệu của 2 người, cần kiểm tra lại khi có nhiều người đăng ký hơn.
- Cổng web dùng HTTP, chỉ phù hợp trong mạng nội bộ tin cậy.

## Quyền riêng tư

Ảnh khuôn mặt, vector đặc trưng, lịch sử chấm công và ảnh kiểm tra là dữ liệu cá nhân. Các file này đã được loại khỏi Git bằng `.gitignore` và không nên đưa lên kho mã nguồn. Cần có sự đồng ý của người được chụp trước khi thu thập ảnh.
