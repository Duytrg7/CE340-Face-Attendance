"""Lõi của màn hình điểm danh: camera, nhận diện và chấm công.

Tách nhận diện khỏi luồng camera (việc 3 – tốc độ và độ trễ):
- Luồng camera chỉ đọc frame, nên FPS hiển thị không còn bị kéo xuống khi đang nhận diện.
- Nhận diện (HOG + encoding 128D) chạy ở TIẾN TRÌNH riêng (multiprocessing). dlib có thể giữ GIL
  của Python, nên chạy thread riêng vẫn có thể làm khựng camera; tiến trình riêng thì không
  (Pi 4 có 4 nhân). Mỗi lần xong một frame, tiến trình nhận diện lấy ngay frame MỚI NHẤT,
  không chờ "mỗi 8 frame" nữa.
- Mốc 3 giây được kiểm tra theo thời gian thực ở luồng camera (khoảng 10 lần/giây) dựa trên
  kết quả nhận diện gần nhất, thay vì chỉ kiểm tra khi có kết quả mới.

Thông số nhận diện: 640x480 MJPG, PHÁT HIỆN mặt (HOG) trên ảnh thu nhỏ 1/CV_SCALER cho nhanh,
nhưng TẠO ENCODING trên ảnh gốc 640x480 để mặt ở xa (nhỏ) vẫn nhận ra đúng; landmark 5 điểm,
ngưỡng 0.40. Có thể đổi khi chạy: AI_SCALE=3 ./scripts/run_kiosk.sh  (2 = xa nhất, chậm nhất).
"""
import multiprocessing as mp
import os
import pickle
import threading
import time

import cv2
import numpy as np

from attendance_logic import AttendanceTracker
from database import insert_attendance
from people_manager import get_next_image_path, get_person_image_count, load_people

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ENCODINGS_PATH = os.path.join(BASE_DIR, "encodings.pickle")

CAMERA_PATH = os.environ.get("AI_CAMERA", "/dev/video0")
FRAME_WIDTH, FRAME_HEIGHT = 640, 480
CV_SCALER = int(os.environ.get("AI_SCALE", "2"))   # 2: mặc định (xa hơn); 4: nhanh hơn, mặt phải gần
TOLERANCE = 0.40   # chọn theo kết quả scripts/evaluate.py
RESULT_FRESH_SECONDS = 1.0   # kết quả nhận diện còn "mới" trong khoảng này thì dùng để đếm 3 giây
TRACKER_TICK_SECONDS = 0.1   # kiểm tra mốc 3 giây 10 lần/giây


# ====================================================================== tiến trình nhận diện
def _load_known(path):
    if not os.path.exists(path):
        return [], []
    with open(path, "rb") as f:
        data = pickle.loads(f.read())
    return list(data.get("encodings", [])), list(data.get("names", []))


def recognition_worker(conn, encodings_path):
    """Chạy trong tiến trình riêng. Nhận lệnh qua Pipe, trả kết quả qua Pipe."""
    import face_recognition  # import trong tiến trình con

    known_enc, known_names = _load_known(encodings_path)
    conn.send(("ready", len(known_enc)))

    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            break
        kind = msg[0]

        if kind == "stop":
            break

        if kind == "reload":
            known_enc, known_names = _load_known(encodings_path)
            conn.send(("reloaded", len(known_enc)))

        elif kind == "frame":
            _, frame_id, rgb = msg
            t0 = time.perf_counter()
            # Phát hiện trên ảnh nhỏ (nhanh) ...
            small = cv2.resize(rgb, (0, 0), fx=1 / CV_SCALER, fy=1 / CV_SCALER)
            locs = face_recognition.face_locations(small, number_of_times_to_upsample=0, model="hog")
            # ... nhưng tạo encoding trên ảnh gốc: mặt ở xa chỉ còn vài chục pixel trên ảnh nhỏ,
            # encoding từ đó bị nhòe nên hay ra "Người lạ".
            full_locs = [tuple(v * CV_SCALER for v in l) for l in locs]
            encs = face_recognition.face_encodings(rgb, full_locs, num_jitters=1, model="small")
            raws = []
            for enc in encs:
                raw = "Unknown"
                if known_enc:
                    d = face_recognition.face_distance(known_enc, enc)
                    i = int(np.argmin(d))
                    if d[i] < TOLERANCE:
                        raw = known_names[i]
                raws.append(raw)
            ms = (time.perf_counter() - t0) * 1000
            conn.send(("result", frame_id, [tuple(int(v) for v in l) for l in locs], raws, ms))

        elif kind == "count_faces":
            _, req_id, rgb = msg
            n = len(face_recognition.face_locations(rgb, number_of_times_to_upsample=0, model="hog"))
            conn.send(("faces", req_id, n))


# ====================================================================== lõi trong tiến trình chính
class KioskEngine:
    def __init__(self, on_saved=None):
        self.on_saved = on_saved
        self.lock = threading.Lock()
        self.alive = True

        self.mode = "starting"          # starting | attendance | capture | error
        self.capture_raw = None
        self.status, self.level = "Đang khởi động camera...", "info"
        self.error = ""

        self.frame = None               # frame mới nhất (BGR, 640x480)
        self.frame_id = 0
        self.fps = 0.0
        self.recog_ms = 0.0
        self.recog_per_s = 0.0

        self.locs, self.raws, self.result_time = [], [], 0.0
        self.people = load_people()
        self.known_count = 0
        self.tracker = AttendanceTracker(insert_attendance, lambda r: self.people.get(r, r))
        self.toasts = []                # [(time, display, type, ts)] để GUI hiện thông báo
        # Đo độ trễ chấm công: từ khung hình đầu tiên thấy mặt người quen -> lúc ghi SQLite
        self.inflight_time = 0.0        # thời điểm gửi khung đang nhận diện
        self.present_since = None
        self.last_known_time = 0.0
        self.latencies = []

        ctx = mp.get_context("spawn")
        self.conn, child = ctx.Pipe()
        self.proc = ctx.Process(target=recognition_worker, args=(child, ENCODINGS_PATH),
                                daemon=True, name="recognition")
        self.worker_busy = True          # chờ tiến trình nhận diện báo "ready"
        self._n_recog = 0
        self.reply_waiters = {}         # req_id -> [Event, value]
        self.req_id = 0
        self.send_lock = threading.Lock()

    # ------------------------------------------------------------------ khởi động / dừng
    def start(self):
        self.proc.start()
        threading.Thread(target=self._receiver, daemon=True, name="recog-receiver").start()
        threading.Thread(target=self._camera_loop, daemon=True, name="camera").start()

    def stop(self):
        self.alive = False
        try:
            with self.send_lock:
                self.conn.send(("stop",))
        except (OSError, BrokenPipeError):
            pass
        self.proc.join(timeout=2)
        if self.proc.is_alive():
            self.proc.terminate()

    def _send(self, msg):
        with self.send_lock:
            self.conn.send(msg)

    # ------------------------------------------------------------------ nhận kết quả
    def _receiver(self):
        while self.alive:
            try:
                msg = self.conn.recv()
            except (EOFError, OSError):
                break
            kind = msg[0]
            if kind in ("ready", "reloaded"):
                self.known_count = msg[1]
                self.worker_busy = False
            elif kind == "result":
                _, _fid, locs, raws, ms = msg
                with self.lock:
                    now = time.time()
                    if any(r != "Unknown" for r in raws):
                        if self.present_since is None:
                            self.present_since = self.inflight_time or now
                        self.last_known_time = now
                    elif self.present_since is not None and now - self.last_known_time > 2.0:
                        self.present_since = None
                    self.locs, self.raws, self.result_time = locs, raws, time.time()
                    self.recog_ms = ms if self.recog_ms == 0 else self.recog_ms * 0.8 + ms * 0.2
                    self._update_tracker(raws)
                self.worker_busy = False
                self._n_recog += 1
            elif kind == "faces":
                waiter = self.reply_waiters.get(msg[1])
                if waiter:
                    waiter[1] = msg[2]
                    waiter[0].set()

    def _update_tracker(self, raws):
        """Gọi khi đang giữ self.lock."""
        if self.mode != "attendance":
            return
        status, level, saved = self.tracker.update(raws)
        if status:
            self.status, self.level = status, level
        elif not raws:
            self.status, self.level = "Mời nhìn vào camera để chấm công", "info"
        for disp, typ, ts, raw in saved:
            self.toasts.append((time.time(), disp, typ, ts))
            if self.present_since is not None:
                lat = time.time() - self.present_since
                self.latencies = (self.latencies + [round(lat, 2)])[-200:]
                print(f"[DO] Độ trễ chấm công {disp} ({typ}): {lat:.2f} s", flush=True)
        if saved:
            self.present_since = None
        if saved and self.on_saved:
            threading.Thread(target=self.on_saved, args=(saved, self.fps), daemon=True).start()

    # ------------------------------------------------------------------ camera
    def _open(self):
        src = int(CAMERA_PATH) if CAMERA_PATH.isdigit() else CAMERA_PATH
        cap = cv2.VideoCapture(src, cv2.CAP_V4L2) if str(src).startswith("/dev/") else cv2.VideoCapture(src)
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, FRAME_WIDTH)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, FRAME_HEIGHT)
        cap.set(cv2.CAP_PROP_FPS, 30)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if not cap.isOpened():
            raise RuntimeError(f"Không mở được webcam tại {CAMERA_PATH}")
        return cap

    def _camera_loop(self):
        is_file = not str(CAMERA_PATH).startswith("/dev/") and not str(CAMERA_PATH).isdigit()
        try:
            cap = self._open()
        except Exception as e:  # noqa: BLE001
            self._fail(str(e))
            return

        with self.lock:
            self.mode = "attendance"
            self.status, self.level = "Mời nhìn vào camera để chấm công", "info"

        n_frames, t_fps, last_tick = 0, time.time(), 0.0
        recog_count_at, t_recog = 0, time.time()
        while self.alive:
            ok, frame = cap.read()
            if not ok:
                if is_file:                      # video thử nghiệm: quay lại đầu
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    continue
                self._fail("Không đọc được frame từ webcam")
                break
            if is_file:
                time.sleep(1 / 15)

            with self.lock:
                self.frame = frame
                self.frame_id += 1
                fid = self.frame_id
                mode = self.mode

            # Gửi frame mới nhất cho tiến trình nhận diện khi nó rảnh
            if mode == "attendance" and not self.worker_busy:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                self.worker_busy = True
                self.inflight_time = time.time()
                try:
                    self._send(("frame", fid, rgb))
                except (OSError, BrokenPipeError):
                    self._fail("Tiến trình nhận diện đã dừng")
                    break

            # Kiểm tra mốc 3 giây theo thời gian thực bằng kết quả gần nhất
            now = time.time()
            if mode == "attendance" and now - last_tick >= TRACKER_TICK_SECONDS:
                last_tick = now
                with self.lock:
                    if self.raws and now - self.result_time <= RESULT_FRESH_SECONDS:
                        self._update_tracker(self.raws)
                    elif self.locs and now - self.result_time > RESULT_FRESH_SECONDS:
                        self.locs, self.raws = [], []

            n_frames += 1
            if now - t_fps >= 1.0:
                self.fps = n_frames / (now - t_fps)
                self.recog_per_s = (self._n_recog - recog_count_at) / (now - t_recog)
                n_frames, t_fps = 0, now
                recog_count_at, t_recog = self._n_recog, now

        cap.release()

    def _fail(self, msg):
        with self.lock:
            self.mode, self.error = "error", msg
            self.status, self.level = f"Lỗi - {msg}", "error"

    # ------------------------------------------------------------------ cho GUI
    def view(self):
        with self.lock:
            frame = None if self.frame is None else self.frame.copy()
            fresh = time.time() - self.result_time <= RESULT_FRESH_SECONDS
            locs = list(self.locs) if fresh else []
            names = [self.people.get(r, r) for r in self.raws] if fresh else []
            toasts, self.toasts = self.toasts, []
            return {
                "frame": frame, "locs": locs, "names": names, "mode": self.mode,
                "status": self.status, "level": self.level, "capture_raw": self.capture_raw,
                "toasts": toasts,
                "progress": self.tracker.progress() if self.mode == "attendance" and fresh else 0.0,
                "fps": self.fps, "recog_ms": self.recog_ms, "people": len(self.people),
            }

    def stats(self):
        return {
            "mode": self.mode, "status": self.status, "level": self.level, "error": self.error,
            "fps": round(self.fps, 1), "recog_ms": round(self.recog_ms), "recog_per_s": round(self.recog_per_s, 2),
            "people": len(self.people), "encodings": self.known_count, "faces": len(self.locs),
            "latencies": list(self.latencies),
            "capture_raw": self.capture_raw,
            "capture_count": get_person_image_count(self.capture_raw) if self.capture_raw else 0,
        }

    # ------------------------------------------------------------------ lệnh từ cổng quản lý
    def reload(self):
        """Nạp lại people.json và encodings.pickle (sau khi admin sửa người hoặc train)."""
        with self.lock:
            self.people = load_people()
            self.tracker.reset()
            self.locs, self.raws = [], []
        self._send(("reload",))

    def start_capture(self, raw_name):
        with self.lock:
            if self.mode == "error":
                raise RuntimeError(self.error or "Camera đang lỗi")
            self.mode, self.capture_raw = "capture", raw_name
            self.locs, self.raws = [], []
            disp = self.people.get(raw_name, raw_name)
            self.status, self.level = f"Chế độ chụp ảnh cho {disp}: nhìn thẳng vào khung", "warning"

    def stop_capture(self):
        with self.lock:
            if self.mode == "capture":
                self.mode, self.capture_raw = "attendance", None
                self.tracker.reset()
                self.status, self.level = "Mời nhìn vào camera để chấm công", "info"

    def snap(self):
        with self.lock:
            if self.mode != "capture" or self.frame is None or not self.capture_raw:
                raise RuntimeError("Màn hình điểm danh chưa ở chế độ chụp ảnh")
            frame, raw_name = self.frame.copy(), self.capture_raw

        small = cv2.resize(frame, (0, 0), fx=0.5, fy=0.5)
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        self.req_id += 1
        req_id, waiter = self.req_id, [threading.Event(), None]
        self.reply_waiters[req_id] = waiter
        self._send(("count_faces", req_id, rgb))
        if not waiter[0].wait(10):
            self.reply_waiters.pop(req_id, None)
            raise RuntimeError("Tiến trình nhận diện không phản hồi")
        self.reply_waiters.pop(req_id, None)
        n = waiter[1]
        if n == 0:
            raise ValueError("Không thấy khuôn mặt trong khung hình, chưa lưu ảnh")
        if n > 1:
            raise ValueError("Có nhiều hơn 1 khuôn mặt trong khung hình, chưa lưu ảnh")

        path = get_next_image_path(raw_name)
        if not cv2.imwrite(path, frame):
            raise RuntimeError("Không thể lưu ảnh")
        return os.path.basename(path), get_person_image_count(raw_name)

    def preview_jpeg(self, quality=70):
        with self.lock:
            frame = None if self.frame is None else self.frame.copy()
        if frame is None:
            return None
        frame = cv2.resize(frame, (480, 360))
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
        return buf.tobytes() if ok else None
