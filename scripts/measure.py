"""Đo số liệu cho báo cáo khi kiosk đang chạy (chạy ở một cửa sổ SSH khác).

    ./venv/bin/python scripts/measure.py 60            # đo 60 giây
    ./venv/bin/python scripts/measure.py 10800 30      # chạy dài 3 giờ, lấy mẫu mỗi 30 giây

Mỗi lần lấy mẫu đọc: FPS camera, số mặt trong khung, thời gian nhận diện (API kiosk),
RAM hệ thống, RAM các tiến trình Python của dự án, nhiệt độ CPU, cờ thiếu áp.
Kết quả lưu vào measure_<giờ>.csv và in bảng tóm tắt khi xong (Ctrl+C để dừng sớm).
"""
import csv
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.request
from datetime import datetime

API = "http://127.0.0.1:8001/status"


def kiosk_status():
    try:
        with urllib.request.urlopen(API, timeout=2) as r:
            return json.loads(r.read().decode("utf-8"))
    except OSError:
        return None


def mem_used_mb():
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":")
            info[k] = int(v.split()[0])
    return (info["MemTotal"] - info["MemAvailable"]) / 1024, info["MemTotal"] / 1024


def project_rss_mb():
    """RAM (RSS) của kiosk (gồm tiến trình nhận diện) và cổng web."""
    kiosk = web = 0.0
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cmd = f.read().replace(b"\0", b" ").decode(errors="ignore")
            if "python" not in cmd:
                continue
            with open(f"/proc/{pid}/status") as f:
                rss = next(int(l.split()[1]) for l in f if l.startswith("VmRSS")) / 1024
        except (OSError, StopIteration):
            continue
        if "kiosk.py" in cmd or "multiprocessing" in cmd:
            kiosk += rss
        elif "app.py" in cmd or "uvicorn" in cmd:
            web += rss
    return kiosk, web


def cpu_temp():
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return int(f.read()) / 1000
    except OSError:
        return float("nan")


def throttled():
    try:
        return subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True,
                              timeout=3).stdout.strip().split("=")[-1]
    except (OSError, subprocess.SubprocessError):
        return "?"


def summary(vals):
    vals = [v for v in vals if v == v]
    if not vals:
        return "không có mẫu"
    return f"TB {statistics.mean(vals):.1f}  (min {min(vals):.1f} – max {max(vals):.1f}, n={len(vals)})"


def main():
    duration = float(sys.argv[1]) if len(sys.argv) > 1 else 60
    step = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
    if kiosk_status() is None:
        sys.exit("Không kết nối được kiosk (127.0.0.1:8001). Hãy chạy ./scripts/run_kiosk.sh trước.")

    out = f"measure_{datetime.now():%Y%m%d_%H%M%S}.csv"
    rows, flags = [], set()
    t_end = time.time() + duration
    print(f"Đang đo {duration:.0f} s, mỗi {step:g} s một mẫu -> {out}  (Ctrl+C để dừng sớm)")
    try:
        while time.time() < t_end:
            st = kiosk_status() or {}
            used, total = mem_used_mb()
            k_rss, w_rss = project_rss_mb()
            thr = throttled()
            flags.add(thr)
            row = {
                "time": datetime.now().strftime("%H:%M:%S"), "fps": st.get("fps", float("nan")),
                "faces": st.get("faces", 0), "recog_ms": st.get("recog_ms", float("nan")),
                "ram_used_mb": round(used), "kiosk_rss_mb": round(k_rss), "web_rss_mb": round(w_rss),
                "temp_c": cpu_temp(), "throttled": thr,
            }
            rows.append(row)
            print(f"\r{row['time']}  FPS {row['fps']:>5}  mặt {row['faces']}  nhận diện {row['recog_ms']} ms  "
                  f"RAM {row['ram_used_mb']} MB  {row['temp_c']:.1f}°C  ", end="", flush=True)
            time.sleep(step)
    except KeyboardInterrupt:
        pass
    print()
    if not rows:
        return
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    lat = (kiosk_status() or {}).get("latencies", [])
    print("\n=========== TÓM TẮT ===========")
    print(f"Thời gian đo        : {rows[0]['time']} -> {rows[-1]['time']} ({len(rows)} mẫu)")
    print(f"FPS khi chờ (0 mặt) : {summary([r['fps'] for r in rows if r['faces'] == 0])}")
    print(f"FPS khi có mặt      : {summary([r['fps'] for r in rows if r['faces'] > 0])}")
    print(f"Nhận diện (ms)      : {summary([r['recog_ms'] for r in rows if r['faces'] > 0])}")
    if lat:
        print(f"Độ trễ chấm công    : trung vị {statistics.median(lat):.2f} s "
              f"(min {min(lat):.2f} – max {max(lat):.2f}, {len(lat)} lượt)")
    else:
        print("Độ trễ chấm công    : chưa có lượt chấm nào")
    print(f"RAM hệ thống        : max {max(r['ram_used_mb'] for r in rows)} / {total:.0f} MB")
    print(f"RAM kiosk / web     : max {max(r['kiosk_rss_mb'] for r in rows)} MB / "
          f"{max(r['web_rss_mb'] for r in rows)} MB")
    print(f"Nhiệt độ CPU        : max {max(r['temp_c'] for r in rows):.1f} °C")
    print(f"Cờ thiếu áp         : {', '.join(sorted(flags))}  (0x0 = không thiếu áp)")


if __name__ == "__main__":
    main()
