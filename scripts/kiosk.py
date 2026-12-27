"""Màn hình điểm danh (kiosk) – chạy toàn màn hình trên màn hình nối với Raspberry Pi.

Chỉ hiển thị video nhận diện, phản hồi cho người đang đứng trước camera và vài thông số.
Danh sách chấm công, lịch sử, quản lý khuôn mặt và tài khoản nằm ở cổng quản lý web (webapp/).

Chạy:   python scripts/kiosk.py              (toàn màn hình; Esc để thoát, F11 bật/tắt toàn màn hình)
        python scripts/kiosk.py --windowed   (chạy trong cửa sổ, tiện khi phát triển)

API nội bộ cho cổng quản lý (chỉ nghe trên 127.0.0.1, cổng KIOSK_API_PORT, mặc định 8001):
  GET  /status        thông số + trạng thái
  GET  /preview.jpg   1 khung hình (xem trước khi chụp ảnh đăng ký)
  POST /reload        nạp lại people.json + encodings.pickle
  POST /capture/start {"raw_name": "..."}  ·  POST /capture/snap  ·  POST /capture/stop
"""
import json
import os
import re
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import customtkinter as ctk
import cv2
from PIL import Image, ImageDraw, ImageFont, ImageTk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database import init_db  # noqa: E402
from kiosk_engine import CV_SCALER, KioskEngine  # noqa: E402

API_HOST = "127.0.0.1"
API_PORT = int(os.environ.get("KIOSK_API_PORT", "8001"))
TOAST_SECONDS = 3.5
UI_INTERVAL_MS = 50          # vẽ lại màn hình ~20 lần/giây

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
]


def _load_label_font(size=18):
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return None


# ====================================================================== API nội bộ
def make_api(engine):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _json(self, code, data):
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            try:
                return json.loads(self.rfile.read(n).decode("utf-8"))
            except ValueError:
                return {}

        def do_GET(self):
            if self.path == "/status":
                return self._json(200, engine.stats())
            if self.path.startswith("/preview.jpg"):
                jpg = engine.preview_jpeg()
                if jpg is None:
                    return self._json(503, {"detail": "Chưa có khung hình"})
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(jpg)))
                self.end_headers()
                self.wfile.write(jpg)
                return None
            return self._json(404, {"detail": "Không có"})

        def do_POST(self):
            try:
                if self.path == "/reload":
                    engine.reload()
                    return self._json(200, {"ok": True})
                if self.path == "/capture/start":
                    raw = str(self._body().get("raw_name", "")).strip()
                    if not raw:
                        return self._json(400, {"detail": "Thiếu raw_name"})
                    engine.start_capture(raw)
                    return self._json(200, {"ok": True})
                if self.path == "/capture/snap":
                    filename, count = engine.snap()
                    return self._json(200, {"ok": True, "file": filename, "count": count})
                if self.path == "/capture/stop":
                    engine.stop_capture()
                    return self._json(200, {"ok": True})
            except ValueError as e:
                return self._json(422, {"detail": str(e)})
            except RuntimeError as e:
                return self._json(409, {"detail": str(e)})
            return self._json(404, {"detail": "Không có"})

    server = ThreadingHTTPServer((API_HOST, API_PORT), Handler)
    server.daemon_threads = True
    return server


# ====================================================================== giao diện
FONT = "DejaVu Sans"
C = {
    "bg": "#0b1120", "card": "#111a2e", "card2": "#16213a", "line": "#1f2b45",
    "text": "#f1f5f9", "muted": "#8a9bb8", "accent": "#14b8a6",
    "info": "#38bdf8", "warning": "#f59e0b", "success": "#22c55e", "error": "#ef4444",
    "in": "#22c55e", "out": "#f97316",
}
LEVEL_ICON = {"info": "•", "warning": "⏳", "success": "✓", "error": "!"}
WEEKDAYS = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]
BOX_KNOWN, BOX_UNKNOWN, BOX_HOLD = (20, 184, 166), (239, 68, 68), (245, 158, 11)


def _hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _soft(hex_color, alpha=0.16, base=C["card"]):
    """Màu nền nhạt: trộn màu nhấn với nền thẻ (Tk không có độ trong suốt)."""
    a, b = _hex_rgb(hex_color), _hex_rgb(base)
    return "#%02x%02x%02x" % tuple(int(b[i] + (a[i] - b[i]) * alpha) for i in range(3))


class KioskApp:
    def __init__(self, root, engine, fullscreen=True):
        self.root, self.engine = root, engine
        self.label_font = _load_label_font(18)
        self.toast_fonts = (_load_label_font(30), _load_label_font(19), _load_label_font(32))
        self.toast = None          # (tên, loại, giờ) đang hiển thị
        self.toast_until = 0.0
        self.closing = False
        self._photo = None
        self._mask_cache = {}

        ctk.set_appearance_mode("dark")
        root.title("Màn hình điểm danh")
        root.configure(fg_color=C["bg"])
        root.minsize(960, 600)
        if fullscreen:
            root.geometry(f"{root.winfo_screenwidth()}x{root.winfo_screenheight()}+0+0")
        else:
            root.geometry("1280x800")
        if fullscreen:
            root.attributes("-fullscreen", True)
        root.bind("<Escape>", lambda e: self.close())
        root.bind("<F11>", lambda e: root.attributes("-fullscreen", not root.attributes("-fullscreen")))
        root.protocol("WM_DELETE_WINDOW", self.close)

        root.grid_columnconfigure(0, weight=1)
        root.grid_columnconfigure(1, weight=0, minsize=380)
        root.grid_rowconfigure(1, weight=1)

        self._build_header()
        self._build_video()
        self._build_side()
        self.tick()

    # ------------------------------------------------------------------ dựng giao diện
    def _build_header(self):
        bar = ctk.CTkFrame(self.root, fg_color="transparent")
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=28, pady=(22, 14))

        logo = ctk.CTkLabel(bar, text="◉", width=48, height=48, corner_radius=14, fg_color=C["accent"],
                            text_color="white", font=(FONT, 24, "bold"))
        logo.pack(side="left")
        titles = ctk.CTkFrame(bar, fg_color="transparent")
        titles.pack(side="left", padx=14)
        ctk.CTkLabel(titles, text="Chấm công khuôn mặt", font=(FONT, 22, "bold"),
                     text_color=C["text"]).pack(anchor="w")
        ctk.CTkLabel(titles, text="Raspberry Pi 4  ·  Nhận diện offline", font=(FONT, 13),
                     text_color=C["muted"]).pack(anchor="w")

        self.live_chip = ctk.CTkLabel(bar, text="●  ĐANG HOẠT ĐỘNG", font=(FONT, 12, "bold"), height=32,
                                      corner_radius=16, fg_color=_soft(C["success"]), text_color=C["success"],
                                      padx=14)
        self.live_chip.pack(side="right")

    def _build_video(self):
        card = ctk.CTkFrame(self.root, fg_color=C["card"], corner_radius=22, border_width=1,
                            border_color=C["line"])
        card.grid(row=1, column=0, sticky="nsew", padx=(28, 14), pady=(0, 28))
        self.video_holder = tk.Frame(card, bg=C["card"])
        self.video_holder.pack(fill="both", expand=True, padx=14, pady=14)
        self.video_holder.pack_propagate(False)
        self.video = tk.Label(self.video_holder, bg=C["card"], bd=0, highlightthickness=0)
        self.video.place(relx=0.5, rely=0.5, anchor="center")


    def _build_side(self):
        side = ctk.CTkFrame(self.root, fg_color="transparent", width=380)
        side.grid(row=1, column=1, sticky="nsew", padx=(14, 28), pady=(0, 28))
        side.grid_columnconfigure(0, weight=1)
        side.grid_rowconfigure(1, weight=1)

        # Đồng hồ
        clock = ctk.CTkFrame(side, fg_color=C["card"], corner_radius=22, border_width=1, border_color=C["line"])
        clock.grid(row=0, column=0, sticky="ew")
        self.time_label = ctk.CTkLabel(clock, text="", font=(FONT, 58, "bold"), text_color=C["text"])
        self.time_label.pack(anchor="w", padx=24, pady=(18, 0))
        self.date_label = ctk.CTkLabel(clock, text="", font=(FONT, 15), text_color=C["muted"])
        self.date_label.pack(anchor="w", padx=26, pady=(0, 18))

        # Trạng thái (thẻ chính, giãn theo chiều cao màn hình)
        self.status_card = ctk.CTkFrame(side, fg_color=C["card"], corner_radius=22, border_width=2,
                                        border_color=C["line"])
        self.status_card.grid(row=1, column=0, sticky="nsew", pady=16)
        inner = ctk.CTkFrame(self.status_card, fg_color="transparent")
        inner.place(relx=0.5, rely=0.5, anchor="center", relwidth=0.86)
        top = ctk.CTkFrame(inner, fg_color="transparent")
        top.pack(fill="x")
        self.status_icon = ctk.CTkLabel(top, text="•", width=60, height=60, corner_radius=30,
                                        font=(FONT, 26, "bold"), fg_color=_soft(C["info"], .22),
                                        text_color=C["info"])
        self.status_icon.pack(side="left")
        self.countdown = ctk.CTkLabel(top, text="", font=(FONT, 40, "bold"), text_color=C["warning"])
        self.countdown.pack(side="right")
        self.status_title = ctk.CTkLabel(inner, text="", font=(FONT, 13, "bold"), text_color=C["info"],
                                         anchor="w")
        self.status_title.pack(fill="x", pady=(16, 2))
        self.status_head = ctk.CTkLabel(inner, text="", font=(FONT, 26, "bold"), text_color=C["text"],
                                        anchor="w", justify="left", wraplength=300)
        self.status_head.pack(fill="x")
        self.status_text = ctk.CTkLabel(inner, text="", font=(FONT, 15), text_color=C["muted"],
                                        anchor="w", justify="left", wraplength=300)
        self.status_text.pack(fill="x", pady=(4, 0))
        self.progress = ctk.CTkProgressBar(inner, height=10, corner_radius=5,
                                           fg_color=C["line"], progress_color=C["warning"])
        self.progress.set(0)
        self.progress.pack(fill="x", pady=(18, 0))
        inner.bind("<Configure>", lambda e: [w.configure(wraplength=max(e.width - 8, 120))
                                             for w in (self.status_head, self.status_text)])

        # Hướng dẫn 3 bước
        guide = ctk.CTkFrame(side, fg_color=C["card"], corner_radius=22, border_width=1, border_color=C["line"])
        guide.grid(row=2, column=0, sticky="ew")
        ctk.CTkLabel(guide, text="CÁCH CHẤM CÔNG", font=(FONT, 12, "bold"),
                     text_color=C["muted"]).pack(anchor="w", padx=22, pady=(16, 6))
        for n, txt in enumerate(["Nhìn thẳng vào camera", "Giữ yên khoảng 3 giây", "Chờ thông báo ✓ rồi rời đi"], 1):
            row = ctk.CTkFrame(guide, fg_color="transparent")
            row.pack(fill="x", padx=20, pady=3)
            ctk.CTkLabel(row, text=str(n), width=28, height=28, corner_radius=14, fg_color=C["card2"],
                         text_color=C["accent"], font=(FONT, 13, "bold")).pack(side="left")
            ctk.CTkLabel(row, text=txt, font=(FONT, 15), text_color=C["text"]).pack(side="left", padx=12)
        ctk.CTkFrame(guide, fg_color="transparent", height=8).pack()

        # Thông số hệ thống (gọn, một dòng)
        stats = ctk.CTkFrame(side, fg_color="transparent")
        stats.grid(row=3, column=0, sticky="ew", pady=(16, 0))
        stats.grid_columnconfigure((0, 1), weight=1, uniform="s")
        self.stat_vals = {}
        for col, (key, label) in enumerate([("fps", "FPS camera"), ("ms", "Thời gian nhận diện")]):
            tile = ctk.CTkFrame(stats, fg_color=C["card"], corner_radius=16, border_width=1, border_color=C["line"])
            tile.grid(row=0, column=col, sticky="ew", padx=(0, 6) if col == 0 else (6, 0))
            val = ctk.CTkLabel(tile, text="--", font=(FONT, 20, "bold"), text_color=C["text"])
            val.pack(pady=(10, 0))
            ctk.CTkLabel(tile, text=label, font=(FONT, 11), text_color=C["muted"]).pack(pady=(0, 10))
            self.stat_vals[key] = val

    # ------------------------------------------------------------------ vẽ video
    def _rounded_mask(self, size, radius=18):
        mask = self._mask_cache.get(size)
        if mask is None:
            mask = Image.new("L", size, 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius=radius, fill=255)
            self._mask_cache = {size: mask}
        return mask

    def _draw_faces(self, img, locs, names, scale, progress=0.0):
        draw = ImageDraw.Draw(img)
        holding = 0 < progress < 1 and len([n for n in names if n != "Unknown"]) == 1
        for (top, right, bottom, left), name in zip(locs, names):
            t, r, b, l = (int(v * CV_SCALER * scale) for v in (top, right, bottom, left))
            color = BOX_UNKNOWN if name == "Unknown" else (BOX_HOLD if holding else BOX_KNOWN)
            label = "Người lạ" if name == "Unknown" else name
            k = max(14, (r - l) // 4)          # góc khung kiểu "quét"
            for (x, y, dx, dy) in ((l, t, 1, 1), (r, t, -1, 1), (l, b, 1, -1), (r, b, -1, -1)):
                draw.line([(x, y), (x + dx * k, y)], fill=color, width=4)
                draw.line([(x, y), (x, y + dy * k)], fill=color, width=4)
            if self.label_font:
                tb = draw.textbbox((0, 0), label, font=self.label_font)
                tw, th = tb[2] - tb[0], tb[3] - tb[1]
                y0 = max(t - th - 22, 4)
                draw.rounded_rectangle([l, y0, l + tw + 24, y0 + th + 14], radius=(th + 14) // 2, fill=color)
                draw.text((l + 12, y0 + 5), label, font=self.label_font, fill="white")
            if holding and name != "Unknown":       # thanh tiến độ ngay dưới khuôn mặt
                y = min(b + 14, img.height - 12)
                draw.rounded_rectangle([l, y, r, y + 8], radius=4, fill=(31, 43, 69))
                draw.rounded_rectangle([l, y, l + max(8, int((r - l) * progress)), y + 8], radius=4, fill=color)

    def _draw_toast(self, img):
        """Thẻ thông báo chấm công, vẽ thẳng lên video (bo góc sạch, không lộ nền)."""
        big, small, icon_f = self.toast_fonts
        if not big:
            return
        disp, typ, ts = self.toast
        color = _hex_rgb(C["in"] if typ == "Vào" else C["out"])
        sub = f"{typ.upper()}  ·  {ts[11:]}"
        d = ImageDraw.Draw(img, "RGBA")
        nb, sb = d.textbbox((0, 0), disp, font=big), d.textbbox((0, 0), sub, font=small)
        text_w = max(nb[2] - nb[0], sb[2] - sb[0])
        icon = 64
        w, h = 24 + icon + 18 + text_w + 32, 104
        x0 = (img.width - w) // 2
        y0 = img.height - h - max(24, img.height // 18)
        d.rounded_rectangle([x0 + 4, y0 + 6, x0 + w + 4, y0 + h + 6], radius=22, fill=(0, 0, 0, 90))
        d.rounded_rectangle([x0, y0, x0 + w, y0 + h], radius=22, fill=_hex_rgb(C["card"]) + (245,),
                            outline=color, width=3)
        cx, cy = x0 + 24, y0 + (h - icon) // 2
        d.ellipse([cx, cy, cx + icon, cy + icon], fill=color)
        ib = d.textbbox((0, 0), "✓", font=icon_f)
        d.text((cx + (icon - (ib[2] - ib[0])) / 2 - ib[0], cy + (icon - (ib[3] - ib[1])) / 2 - ib[1]), "✓",
               font=icon_f, fill="white")
        tx = cx + icon + 18
        d.text((tx, y0 + 16), disp, font=big, fill=_hex_rgb(C["text"]))
        d.text((tx, y0 + 62), sub, font=small, fill=color)

    @staticmethod
    def _draw_guide(img):
        w, h = img.size
        d = ImageDraw.Draw(img)
        d.ellipse([w * .33, h * .16, w * .67, h * .84], outline=(255, 255, 255), width=3)

    def _show_frame(self, view):
        frame = view["frame"]
        box_w = max(self.video_holder.winfo_width(), 1)
        box_h = max(self.video_holder.winfo_height(), 1)
        if frame is None or box_w < 50:
            return
        scale = min(box_w / frame.shape[1], box_h / frame.shape[0])
        size = (max(int(frame.shape[1] * scale), 1), max(int(frame.shape[0] * scale), 1))
        rgb = cv2.cvtColor(cv2.resize(frame, size, interpolation=cv2.INTER_LINEAR), cv2.COLOR_BGR2RGB)
        img = Image.fromarray(rgb)
        if view["mode"] == "capture":
            self._draw_guide(img)
        else:
            self._draw_faces(img, view["locs"], view["names"], scale, view["progress"])
            if self.toast:
                self._draw_toast(img)
        base = Image.new("RGB", size, C["card"])
        base.paste(img, (0, 0), self._rounded_mask(size))
        self._photo = ImageTk.PhotoImage(base)
        self.video.configure(image=self._photo)

    # ------------------------------------------------------------------ cập nhật
    @staticmethod
    def _describe(view):
        """Đổi chuỗi trạng thái của engine thành (mức, tiêu đề, dòng chính, dòng phụ, đếm ngược)."""
        level = view["level"] if view["level"] in LEVEL_ICON else "info"
        mode, text = view["mode"], (view["status"] or "")
        if mode == "capture":
            m = re.match(r"Chế độ chụp ảnh cho (.+?):", text)
            return "warning", "Chụp ảnh đăng ký", m.group(1) if m else "", "Nhìn thẳng vào khung trên màn hình", ""
        if mode == "starting":
            return "info", "Đang khởi động", "Đang mở camera…", "Vui lòng chờ trong giây lát", ""
        if mode == "error" or level == "error":
            return "error", "Có lỗi", "Camera gặp sự cố", text.replace("Lỗi - ", ""), ""
        parts = [p for p in text.split(" | ") if p]
        more = f"  ·  +{len(parts) - 1} người khác" if len(parts) > 1 else ""
        first = parts[0] if parts else ""
        m = re.match(r"(.+?) - (Vào|Ra) - \S+ (\S+)", first)
        if m:
            return "success", f"Chấm công {m.group(2).upper()} thành công", m.group(1), f"Lúc {m.group(3)}" + more, ""
        m = re.match(r"Giữ khuôn mặt (.+) thêm ([\d.]+)s", first)
        if m:
            return "warning", "Đang xác nhận", m.group(1), "Giữ yên khuôn mặt" + more, f"{float(m.group(2)):.1f}s"
        m = re.match(r"Đang xác nhận (.+?)\.\.\.", first)
        if m:
            return "warning", "Đang xác nhận", m.group(1), "Giữ yên khuôn mặt" + more, "3.0s"
        m = re.match(r"(.+) đã chấm công, rời", first)
        if m:
            return "success", "Đã chấm công", m.group(1), "Rời khỏi camera để chấm lượt tiếp theo" + more, ""
        m = re.match(r"(.+) đang cooldown, còn (\d+)s", first)
        if m:
            return "info", "Vừa chấm công", m.group(1), f"Chấm lại được sau {m.group(2)} giây" + more, ""
        if first.startswith("Không nhận ra"):
            return "error", "Không nhận ra", "Khuôn mặt chưa đăng ký", "Liên hệ quản trị viên để đăng ký", ""
        return "info", "Sẵn sàng", "Mời nhìn vào camera", "Hệ thống sẽ tự chấm công sau 3 giây", ""

    def _set_status(self, view):
        level, title, head, detail, count = self._describe(view)
        color = C[level]
        self.status_icon.configure(text=LEVEL_ICON[level], fg_color=_soft(color, .22), text_color=color)
        self.status_title.configure(text=title.upper(), text_color=color)
        self.status_head.configure(text=head)
        self.status_text.configure(text=detail)
        self.countdown.configure(text=count)
        self.status_card.configure(border_color=color if level != "info" else C["line"],
                                   fg_color=_soft(color, .07) if level != "info" else C["card"])
        p = view["progress"] if view["mode"] == "attendance" else 0
        self.progress.configure(progress_color=C["line"] if p <= 0 else (C["success"] if p >= 1 else C["warning"]))
        self.progress.set(p)

        live = {"attendance": ("●  ĐANG HOẠT ĐỘNG", C["success"]), "capture": ("●  ĐANG CHỤP ẢNH", C["warning"]),
                "starting": ("●  ĐANG KHỞI ĐỘNG", C["info"]), "error": ("●  LỖI CAMERA", C["error"])}
        txt, col = live.get(view["mode"], live["starting"])
        self.live_chip.configure(text=txt, text_color=col, fg_color=_soft(col))

    def tick(self):
        if self.closing:
            return
        view = self.engine.view()
        for _t, disp, typ, ts in view["toasts"]:
            self.toast = (disp, typ, ts)
            self.toast_until = time.time() + TOAST_SECONDS
        if self.toast and (time.time() > self.toast_until or view["mode"] == "capture"):
            self.toast = None
        self._show_frame(view)
        self._set_status(view)

        self.stat_vals["fps"].configure(text=f"{view['fps']:.1f}")
        self.stat_vals["ms"].configure(text=f"{int(view['recog_ms'])} ms" if view["recog_ms"] >= 1 else "--")
        now = datetime.now()
        self.time_label.configure(text=now.strftime("%H:%M:%S"))
        self.date_label.configure(text=f"{WEEKDAYS[now.weekday()]}, {now:%d/%m/%Y}")
        self.root.after(UI_INTERVAL_MS, self.tick)

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.engine.stop()
        self.root.destroy()


def main():
    init_db()
    engine = KioskEngine()
    engine.start()

    api = make_api(engine)
    threading.Thread(target=api.serve_forever, daemon=True, name="kiosk-api").start()
    print(f"[KIOSK] API nội bộ: http://{API_HOST}:{API_PORT}", flush=True)

    root = ctk.CTk()
    KioskApp(root, engine, fullscreen="--windowed" not in sys.argv)
    try:
        root.mainloop()
    finally:
        api.shutdown()


if __name__ == "__main__":
    main()
