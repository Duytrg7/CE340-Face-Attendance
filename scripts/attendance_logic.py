"""Logic chấm công của màn hình điểm danh (giống handle_attendance trong gui_ctk.py).

- Mỗi người trong khung hình được xác nhận và tính cooldown độc lập.
- Sau khi ghi, phải rời khung hình >= LEAVE_RESET_SECONDS mới được chấm lần tiếp.
- Mất mặt ngắn (<= CONFIRM_GRACE_SECONDS) không làm đếm lại thời gian xác nhận.
"""
import time

CONFIRM_SECONDS = 3
COOLDOWN_SECONDS = 10
CONFIRM_GRACE_SECONDS = 2.0
LEAVE_RESET_SECONDS = 3.0


class AttendanceTracker:
    def __init__(self, insert_fn, display_name_fn):
        # insert_fn(display_name, raw_name) -> (type, timestamp)
        self.insert = insert_fn
        self.display = display_name_fn
        self.reset()

    def reset(self):
        self.confirmed_time = {}
        self.cooldown_time = {}
        self.last_seen = {}
        self.needs_leave = set()

    def progress(self, now=None):
        """Tiến độ giữ khuôn mặt (0..1) của người đang được xác nhận lâu nhất; 0 nếu không ai."""
        now = time.time() if now is None else now
        if not self.confirmed_time:
            return 0.0
        elapsed = max(now - t for t in self.confirmed_time.values())
        return max(0.0, min(1.0, elapsed / CONFIRM_SECONDS))

    def update(self, detected_raw_names, now=None):
        """Trả (status, level, saved) với saved = [(display_name, type, timestamp, raw_name), ...]."""
        now = time.time() if now is None else now
        detected = {n for n in detected_raw_names if n != "Unknown"}

        for name in detected:
            self.last_seen[name] = now

        for name in list(self.last_seen):
            if name in detected:
                continue
            absent = now - self.last_seen[name]
            if absent > CONFIRM_GRACE_SECONDS:
                self.confirmed_time.pop(name, None)
            if absent >= LEAVE_RESET_SECONDS:
                self.needs_leave.discard(name)
                self.last_seen.pop(name, None)

        if not detected:
            if detected_raw_names:
                return "Không nhận ra khuôn mặt", "info", []
            return None, "info", []

        saved, saved_msgs, other = [], [], []
        waiting = False
        for raw in sorted(detected):
            disp = self.display(raw)
            if raw in self.needs_leave:
                other.append(f"{disp} đã chấm công, rời khỏi camera để chấm lần tiếp")
                continue
            last_cd = self.cooldown_time.get(raw, 0)
            if now - last_cd < COOLDOWN_SECONDS:
                other.append(f"{disp} đang cooldown, còn {int(COOLDOWN_SECONDS - (now - last_cd))}s")
                waiting = True
                continue
            if raw not in self.confirmed_time:
                self.confirmed_time[raw] = now
                other.append(f"Đang xác nhận {disp}...")
                waiting = True
                continue
            elapsed = now - self.confirmed_time[raw]
            if elapsed >= CONFIRM_SECONDS:
                att_type, ts = self.insert(disp, raw)
                self.cooldown_time[raw] = now
                self.confirmed_time.pop(raw, None)
                self.needs_leave.add(raw)
                saved.append((disp, att_type, ts, raw))
                saved_msgs.append(f"{disp} - {att_type} - {ts}")
                continue
            other.append(f"Giữ khuôn mặt {disp} thêm {CONFIRM_SECONDS - elapsed:.1f}s")
            waiting = True

        level = "success" if saved else ("warning" if waiting else "info")
        return " | ".join(saved_msgs + other), level, saved
