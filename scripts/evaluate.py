"""Đánh giá khối nhận diện trên dữ liệu KHÔNG dùng để đăng ký (chạy trên Pi hoặc laptop).

    ./venv/bin/python scripts/evaluate.py                        # chia ảnh trong dataset/
    ./venv/bin/python scripts/evaluate.py --capture ten_nguoi --gui  # chụp ảnh kiểm tra (tắt màn hình điểm danh trước)
    ./venv/bin/python scripts/evaluate.py --test-dir test_images # dùng tập ảnh kiểm tra riêng

Cách 1 (mặc định): mỗi người dành ~30% ảnh làm tập kiểm tra, phần còn lại làm dữ liệu đăng ký;
lặp lại nhiều lần với cách chia ngẫu nhiên khác nhau rồi cộng dồn.
Cách 2 (nên dùng): test_images/<tên người>/*.jpg là ảnh chụp vào NGÀY KHÁC, ánh sáng khác.
Ảnh kiểm tra được xử lý giống lúc chạy thật: phát hiện trên ảnh 1/2, tạo vector trên ảnh gốc;
không phát hiện được mặt của người đã đăng ký thì tính là bỏ sót.
Người lạ: thư mục có tên không nằm trong dataset/ (cách 2), hoặc lần lượt bỏ từng người ra khỏi
dữ liệu đăng ký rồi coi người đó là người lạ (cả hai cách).

Các loại lỗi:  nhận nhầm = người đã đăng ký bị nhận thành người khác
               bỏ sót    = người đã đăng ký bị báo Người lạ
               nhận sai  = người lạ được nhận thành một người đã đăng ký
"""
import argparse
import csv
import math
import os
import random
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
THRESHOLDS = [0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65]
USED = 0.40                      # ngưỡng hệ thống đang dùng (TOLERANCE)


def capture_window(cap, out, name, count, every):
    """Cửa sổ xem trước: khung căn mặt, đếm ngược, tự chụp. Ảnh lưu là ảnh gốc, không có khung vẽ."""
    import time
    import tkinter as tk
    import cv2
    from PIL import Image, ImageDraw, ImageTk
    os.environ.setdefault("DISPLAY", ":0")
    try:
        root = tk.Tk()
    except tk.TclError as e:
        sys.exit(f"Không mở được cửa sổ: {e}\nHãy chạy lại không có --gui.")
    root.title(f"Chụp ảnh kiểm tra - {name}")
    root.configure(bg="#0b1220")
    video = tk.Label(root, bg="#0b1220")
    video.pack(padx=12, pady=(12, 6))
    text = tk.Label(root, bg="#0b1220", fg="white", font=("DejaVu Sans", 18, "bold"))
    text.pack()
    tk.Label(root, bg="#0b1220", fg="#94a3b8", font=("DejaVu Sans", 12),
             text="Phím cách: tạm dừng / chụp tiếp     Esc: thoát").pack(pady=(2, 12))
    st = {"saved": 0, "next": time.time() + 6,   # tự bắt đầu, không cần bàn phím trên Pi
           "flash": 0.0, "fails": 0, "error": False}

    def toggle(_=None):
        st["next"] = None if st["next"] else time.time() + every

    def tick():
        ok, frame = cap.read()
        st["fails"] = 0 if ok else st["fails"] + 1
        if st["fails"] > 30:
            st["error"] = True
            root.destroy()
            return
        if ok:
            now = time.time()
            if st["next"] and now >= st["next"]:
                cv2.imwrite(os.path.join(out, f"{time.strftime('%Y%m%d_%H%M%S')}_{st['saved']:02d}.jpg"), frame)
                st["saved"] += 1
                st["flash"], st["next"] = now + 0.25, now + every
                if st["saved"] >= count:
                    root.destroy()
                    return
            view = Image.fromarray(cv2.cvtColor(cv2.flip(frame, 1), cv2.COLOR_BGR2RGB))   # soi gương
            w, h = view.size
            color = "#22c55e" if now < st["flash"] else "#facc15"
            ImageDraw.Draw(view).ellipse([w * .33, h * .14, w * .67, h * .80], outline=color, width=4)
            st["photo"] = ImageTk.PhotoImage(view, master=root)
            video.configure(image=st["photo"])
            if st["next"] is None:
                text.configure(text=f"Đã chụp {st['saved']}/{count}  -  đang tạm dừng")
            else:
                text.configure(text=f"Đã chụp {st['saved']}/{count}  -  ảnh tiếp theo sau {max(0, st['next'] - now):.1f} giây")
        root.after(15, tick)

    root.bind("<space>", toggle)
    root.bind("<Escape>", lambda _: root.destroy())
    root.after(200, root.focus_force)
    tick()
    root.mainloop()
    if st["error"]:
        print("Webcam không trả về hình.")
    return st["saved"]


def capture(name, count, every, folder, gui=False):
    """Chụp ảnh kiểm tra bằng webcam vào <folder>/<name>/ (không cần màn hình, chạy được qua SSH)."""
    import time
    import cv2
    if not name or os.path.basename(name) != name or name.startswith("."):
        sys.exit("Tên người không hợp lệ")
    if not os.path.isdir(os.path.join(BASE_DIR, "dataset", name)):
        print(f"Lưu ý: '{name}' không có trong dataset/ nên sẽ được tính là NGƯỜI LẠ.")
    src = os.environ.get("AI_CAMERA", "/dev/video0")
    cap = cv2.VideoCapture(src, cv2.CAP_V4L2) if src.startswith("/dev/") else cv2.VideoCapture(src)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    if not cap.isOpened():
        sys.exit("Không mở được webcam. Hãy tắt màn hình điểm danh (phím Esc) rồi chạy lại.")
    out = os.path.join(folder, name)
    os.makedirs(out, exist_ok=True)
    if gui:
        saved = capture_window(cap, out, name, count, every)
        cap.release()
        print(f"Đã lưu {saved} ảnh vào {out}")
        return
    print(f"Chụp {count} ảnh, mỗi {every:g} giây một ảnh. Đổi góc mặt và khoảng cách sau mỗi ảnh.")
    saved, t_next, fails = 0, time.time() + 3, 0
    try:
        while saved < count:
            ok, frame = cap.read()      # đọc liên tục để luôn có khung hình mới nhất
            fails = 0 if ok else fails + 1
            if fails > 30:
                sys.exit("\nWebcam không trả về hình.")
            if ok and time.time() >= t_next:
                cv2.imwrite(os.path.join(out, f"{time.strftime('%Y%m%d_%H%M%S')}_{saved:02d}.jpg"), frame)
                saved += 1
                t_next = time.time() + every
                print(f"\r  Đã chụp {saved}/{count}", end="", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        cap.release()
    print(f"\nĐã lưu {saved} ảnh vào {out}")


def load_encodings(folder, live=False):
    """{tên người: [vector 128 số]}. live=False: như model_trainer.py; live=True: như lúc điểm danh,
    ảnh không phát hiện được mặt được ghi là None."""
    import cv2
    import face_recognition
    from model_trainer import list_image_paths
    paths, data, skipped = list_image_paths(folder), {}, 0
    for i, path in enumerate(paths, 1):
        print(f"\r  Đang xử lý {i}/{len(paths)}", end="", flush=True)
        image = cv2.imread(path)
        if image is None:
            skipped += 1
            continue
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        name = os.path.basename(os.path.dirname(path))
        if live:
            small = cv2.resize(rgb, (0, 0), fx=0.5, fy=0.5)
            boxes = [tuple(v * 2 for v in b) for b in
                     face_recognition.face_locations(small, number_of_times_to_upsample=0, model="hog")]
            if not boxes:
                data.setdefault(name, []).append(None)
                continue
        else:
            boxes = face_recognition.face_locations(rgb, number_of_times_to_upsample=0, model="hog")
        if not boxes:
            boxes = face_recognition.face_locations(rgb, number_of_times_to_upsample=1, model="hog")
        if len(boxes) != 1:      # không có mặt, hoặc nhiều mặt nên không rõ nhãn
            skipped += 1
            continue
        enc = face_recognition.face_encodings(rgb, boxes, num_jitters=1, model="small")[0]
        data.setdefault(name, []).append(enc)
    print(f"\r  {folder}: {sum(map(len, data.values()))} ảnh dùng được / {len(data)} người, bỏ qua {skipped} ảnh")
    return data


def nearest(gallery, probe):
    """(tên, khoảng cách) của vector đã đăng ký gần nhất."""
    best = (None, float("inf"))
    if probe is None:            # không phát hiện được khuôn mặt
        return best
    for name, encs in gallery.items():
        if encs:
            d = float(np.min(np.linalg.norm(np.asarray(encs) - probe, axis=1)))
            if d < best[1]:
                best = (name, d)
    return best


def split_trials(data, repeats, ratio, rng):
    """Người đã đăng ký: [(tên thật, tên gần nhất, khoảng cách)] trên các ảnh giữ lại để kiểm tra."""
    out = []
    for _ in range(repeats):
        gallery, probes = {}, []
        for name, encs in data.items():
            idx = list(range(len(encs)))
            rng.shuffle(idx)
            n_test = max(1, round(len(encs) * ratio)) if len(encs) > 1 else 0
            probes += [(name, encs[i]) for i in idx[:n_test]]
            gallery[name] = [encs[i] for i in idx[n_test:]]
        out += [(name, *nearest(gallery, e)) for name, e in probes]
    return out


def stranger_trials(data):
    """Bỏ lần lượt từng người khỏi dữ liệu đăng ký, coi ảnh của họ là người lạ."""
    out = []
    if len(data) < 2:
        return out
    for name, encs in data.items():
        gallery = {k: v for k, v in data.items() if k != name}
        out += [(name, *nearest(gallery, e)) for e in encs]
    return out


def wilson(k, n, z=1.96):
    """Khoảng tin cậy 95% (Wilson) của tỉ lệ k/n."""
    if n == 0:
        return float("nan"), float("nan")
    p, d = k / n, 1 + z * z / n
    mid = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, mid - half), min(1.0, mid + half)


def score(known, strangers, thr):
    tp = sum(d < thr and got == name for name, got, d in known)
    wrong = sum(d < thr and got != name for name, got, d in known)
    miss = len(known) - tp - wrong
    fa = sum(d < thr for _, _, d in strangers)
    tn = len(strangers) - fa
    accepted = tp + wrong + fa
    total = len(known) + len(strangers)
    return {"nguong": thr, "nhan_dung": tp, "nhan_nham": wrong, "bo_sot": miss, "nguoi_la_bi_nhan": fa,
            "nguoi_la_tu_choi": tn,
            "accuracy": (tp + tn) / total if total else float("nan"),
            "precision": tp / accepted if accepted else float("nan"),
            "recall": tp / len(known) if known else float("nan"),
            "FAR": fa / len(strangers) if strangers else float("nan"),
            "FRR": miss / len(known) if known else float("nan")}


def main():
    ap = argparse.ArgumentParser(description="Đánh giá nhận diện trên dữ liệu chưa dùng để đăng ký")
    ap.add_argument("--dataset", default=os.path.join(BASE_DIR, "dataset"))
    ap.add_argument("--test-dir", help="tập ảnh kiểm tra riêng: <thư mục>/<tên người>/*.jpg")
    ap.add_argument("--repeats", type=int, default=20)
    ap.add_argument("--ratio", type=float, default=0.3)
    ap.add_argument("--out", default="evaluate_result.csv")
    ap.add_argument("--capture", metavar="TÊN", help="chụp ảnh kiểm tra cho một người rồi thoát")
    ap.add_argument("--gui", action="store_true", help="hiện cửa sổ xem trước khi dùng --capture")
    ap.add_argument("--count", type=int, default=20, help="số ảnh khi dùng --capture")
    ap.add_argument("--every", type=float, default=2.0, help="số giây giữa hai ảnh khi dùng --capture")
    a = ap.parse_args()
    if a.capture:
        capture(a.capture, a.count, a.every, a.test_dir or os.path.join(BASE_DIR, "test_images"), a.gui)
        return

    data = load_encodings(a.dataset)
    if not data:
        sys.exit(f"Không có ảnh dùng được trong {a.dataset}")
    strangers = stranger_trials(data)
    loo = len(strangers)
    if a.test_dir:
        test = load_encodings(a.test_dir, live=True)
        for n, encs in test.items():
            lost = sum(e is None for e in encs)
            print(f"    {n:<20} {'đã đăng ký' if n in data else 'NGƯỜI LẠ':<11} {len(encs)} ảnh"
                  + (f", {lost} ảnh không phát hiện được mặt" if lost else ""))
        known = [(n, *nearest(data, e)) for n, encs in test.items() if n in data for e in encs]
        strangers += [(n, *nearest(data, e)) for n, encs in test.items() if n not in data for e in encs if e is not None]
        unique = len(known)
    else:
        known = split_trials(data, a.repeats, a.ratio, random.Random(0))
        unique = sum(len(v) for v in data.values() if len(v) > 1)
    if not known:
        sys.exit("Không có ảnh kiểm tra của người đã đăng ký.")

    rows = [score(known, strangers, t) for t in THRESHOLDS]
    with open(a.out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows([{k: round(v, 4) if isinstance(v, float) else v for k, v in r.items()} for r in rows])

    print("\n=========== KẾT QUẢ ===========")
    print("Tập kiểm tra : " + (f"ảnh riêng trong {a.test_dir}" if a.test_dir else
                               f"giữ lại {a.ratio:.0%} ảnh mỗi người, lặp {a.repeats} lần"))
    if a.test_dir:
        print(f"Người lạ gồm {len(strangers) - loo} ảnh người lạ thật và {loo} lượt bỏ từng người khỏi dữ liệu đăng ký")
    print(f"Người đã đăng ký: {len(known)} lượt (từ {unique} ảnh khác nhau) | Người lạ: {len(strangers)} lượt")
    print(f"\n{'Ngưỡng':>7} {'Accuracy':>9} {'Precision':>10} {'Recall':>8} {'FAR':>7} {'FRR':>7} {'Nhầm':>6}")
    for r in rows:
        print(f"{r['nguong']:>7.2f} {r['accuracy']:>9.1%} {r['precision']:>10.1%} {r['recall']:>8.1%} "
              f"{r['FAR']:>7.1%} {r['FRR']:>7.1%} {r['nhan_nham']:>6}" + ("  <- đang dùng" if r["nguong"] == USED else ""))
    u = score(known, strangers, USED)
    print(f"\nMa trận nhầm lẫn ở ngưỡng {USED:.2f}:")
    print(f"  Đã đăng ký : đúng {u['nhan_dung']} | nhầm người {u['nhan_nham']} | báo Người lạ {u['bo_sot']}")
    print(f"  Người lạ   : từ chối {u['nguoi_la_tu_choi']} | bị nhận thành người quen {u['nguoi_la_bi_nhan']}")
    n = unique
    lo, hi = wilson(u["recall"] * n, n)
    print(f"Recall, khoảng tin cậy 95% (tính theo {n} ảnh khác nhau): {lo:.1%} – {hi:.1%}")
    if not a.test_dir:
        print("Lưu ý: ảnh kiểm tra chụp cùng đợt với ảnh đăng ký nên kết quả thường CAO hơn thực tế.\n"
              "       Nên chụp thêm ảnh vào ngày khác và chạy lại với --test-dir.")
    print(f"Đã lưu bảng đầy đủ: {a.out}")


if __name__ == "__main__":
    main()
