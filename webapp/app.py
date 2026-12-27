"""Cổng quản lý web của hệ thống chấm công (chạy trên Raspberry Pi, mở bằng trình duyệt trong mạng LAN).

Chạy:  python webapp/app.py            (mặc định 0.0.0.0:8000, đổi bằng biến môi trường PORT)

Phân quyền:
- Nhân viên (employee): chỉ xem lịch sử chấm công của chính mình.
- Admin: tổng quan hôm nay, toàn bộ lịch sử (lọc, xuất CSV, xóa), quản lý khuôn mặt
  (thêm/sửa/xóa, chụp ảnh qua màn hình điểm danh, train) và quản lý tài khoản.

Cổng quản lý KHÔNG mở webcam. Webcam thuộc về màn hình điểm danh (scripts/kiosk.py);
chụp ảnh đăng ký và nạp lại model được gửi qua API nội bộ của kiosk (127.0.0.1:8001).
Dữ liệu dùng chung: attendance.db (chấm công + tài khoản), people.json, dataset/, encodings.pickle.
"""
import csv
import io
import json
import os
import pickle
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

from fastapi import Depends, FastAPI, HTTPException, Request, Response  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402

import accounts  # noqa: E402
from database import clear_attendance_records, get_attendance_records  # noqa: E402
from people_manager import (add_or_update_person, delete_person, get_people_list, load_people,  # noqa: E402
                            normalize_raw_name)

BASE_DIR = os.path.abspath(os.path.join(HERE, ".."))
ENCODINGS_PATH = os.path.join(BASE_DIR, "encodings.pickle")
KIOSK_API = os.environ.get("KIOSK_API", "http://127.0.0.1:8001")

COOKIE = "ai_session"
IDLE_TIMEOUT = {"admin": 300, "employee": 900}   # admin tự khóa sau 5 phút, nhân viên 15 phút
MAX_FAILS, LOCK_S = 5, 60

accounts.setup_accounts()
app = FastAPI(title="Cổng quản lý chấm công", docs_url=None, redoc_url=None)


# ====================================================================== phiên đăng nhập
sessions = {}          # token -> {"username", "last"}
fails = {}             # ip -> (số lần sai, khóa đến)


def _current(request: Request):
    """Trả (token, user) nếu phiên còn hạn, ngược lại (None, None)."""
    tok = request.cookies.get(COOKIE)
    sess = sessions.get(tok) if tok else None
    if sess is None:
        return None, None
    user = accounts.get_user(sess["username"])
    if user is None or time.time() - sess["last"] >= IDLE_TIMEOUT[user["role"]]:
        sessions.pop(tok, None)
        return None, None
    return tok, user


def _touch(tok):
    if tok in sessions:
        sessions[tok]["last"] = time.time()


def require_user(request: Request):
    tok, user = _current(request)
    if not user:
        raise HTTPException(401, "Phiên đăng nhập đã hết, hãy đăng nhập lại.")
    if user["must_change"]:
        raise HTTPException(403, "Hãy đổi mật khẩu trước khi tiếp tục.")
    _touch(tok)
    return user


def require_admin(user=Depends(require_user)):
    if user["role"] != "admin":
        raise HTTPException(403, "Chức năng này chỉ dành cho admin.")
    return user


def _start_session(response: Response, username):
    tok = secrets.token_urlsafe(32)
    sessions[tok] = {"username": username, "last": time.time()}
    response.set_cookie(COOKIE, tok, httponly=True, samesite="strict")


def _display_name(user):
    if user["role"] == "admin":
        return "Admin"
    return load_people().get(user["raw_name"], user["raw_name"])


def _user_out(user, tok=None):
    left = 0
    if tok in sessions:
        left = int(IDLE_TIMEOUT[user["role"]] - (time.time() - sessions[tok]["last"]))
    return {"username": user["username"], "role": user["role"], "raw_name": user["raw_name"],
            "display_name": _display_name(user), "must_change": user["must_change"], "idle_left": left,
            "idle_timeout": IDLE_TIMEOUT[user["role"]]}


class LoginIn(BaseModel):
    username: str = ""
    password: str


class ChangePasswordIn(BaseModel):
    old_password: str
    new_password: str


@app.get("/api/auth/state")
def auth_state(request: Request):
    tok, user = _current(request)
    return {"has_admin": accounts.has_admin(), "min_length": accounts.MIN_PASSWORD_LENGTH,
            "user": _user_out(user, tok) if user else None}


@app.post("/api/auth/setup")
def auth_setup(body: LoginIn, response: Response):
    """Lần đầu chạy: tạo tài khoản admin."""
    if accounts.has_admin():
        raise HTTPException(409, "Hệ thống đã có tài khoản admin.")
    username = body.username.strip() or "admin"
    try:
        accounts.create_user(username, body.password, "admin", must_change=False)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _start_session(response, accounts.normalize_username(username))
    return {"ok": True}


@app.post("/api/auth/login")
def auth_login(body: LoginIn, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    n, until = fails.get(ip, (0, 0))
    if time.time() < until:
        raise HTTPException(429, f"Sai quá nhiều lần, thử lại sau {int(until - time.time())} giây.")
    user = accounts.verify_login(body.username, body.password)
    if user is None:
        time.sleep(1)
        n += 1
        fails[ip] = (0, time.time() + LOCK_S) if n >= MAX_FAILS else (n, 0)
        raise HTTPException(401, "Sai tên đăng nhập hoặc mật khẩu.")
    fails.pop(ip, None)
    _start_session(response, user["username"])
    return {"ok": True, "must_change": user["must_change"]}


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response):
    sessions.pop(request.cookies.get(COOKIE), None)
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.post("/api/auth/change-password")
def auth_change_password(body: ChangePasswordIn, request: Request):
    tok, user = _current(request)
    if not user:
        raise HTTPException(401, "Phiên đăng nhập đã hết, hãy đăng nhập lại.")
    if accounts.verify_login(user["username"], body.old_password) is None:
        raise HTTPException(400, "Mật khẩu hiện tại không đúng.")
    if body.new_password == body.old_password:
        raise HTTPException(400, "Mật khẩu mới phải khác mật khẩu hiện tại.")
    try:
        accounts.set_password(user["username"], body.new_password, must_change=False)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _touch(tok)
    return {"ok": True}


@app.post("/api/auth/ping")
def auth_ping(_=Depends(require_user)):
    return {"ok": True}


# ====================================================================== tiện ích
def _rows(rows):
    return [{"id": r[0], "name": r[1], "timestamp": r[2], "type": r[3]} for r in rows]


def _csv_response(rows, prefix):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ID", "Tên", "Thời gian", "Loại"])
    w.writerows(rows)
    fn = f"{prefix}_{datetime.now():%Y%m%d_%H%M%S}.csv"
    return Response(("\ufeff" + buf.getvalue()).encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{fn}"'})


def kiosk_call(path, payload=None, timeout=5):
    """Gọi API nội bộ của màn hình điểm danh. Trả (status_code, json)."""
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    method = "GET" if payload is None and not path.startswith(("/reload", "/capture")) else "POST"
    req = urllib.request.Request(KIOSK_API + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except ValueError:
            return e.code, {"detail": str(e)}
    except (urllib.error.URLError, OSError):
        return 503, {"detail": "Màn hình điểm danh chưa chạy (scripts/kiosk.py)."}


def kiosk_or_raise(path, payload=None):
    code, data = kiosk_call(path, payload)
    if code >= 400:
        raise HTTPException(code, data.get("detail", "Lỗi màn hình điểm danh"))
    return data


_model_cache = {"mtime": None, "info": None}


def model_info():
    if not os.path.exists(ENCODINGS_PATH):
        return {"exists": False}
    m = os.path.getmtime(ENCODINGS_PATH)
    if _model_cache["mtime"] != m:
        try:
            with open(ENCODINGS_PATH, "rb") as f:
                d = pickle.loads(f.read())
            info = {"exists": True, "encodings": len(d.get("encodings", [])),
                    "people": len(set(d.get("names", []))),
                    "updated_at": datetime.fromtimestamp(m).strftime("%Y-%m-%d %H:%M:%S")}
        except Exception as e:  # noqa: BLE001
            info = {"exists": True, "error": str(e)}
        _model_cache.update(mtime=m, info=info)
    return _model_cache["info"]


# ====================================================================== nhân viên
@app.get("/api/me/history")
def my_history(date: str = "", month: str = "", user=Depends(require_user)):
    if user["role"] != "employee":
        raise HTTPException(400, "Tài khoản admin không gắn với nhân viên nào.")
    rows = get_attendance_records(date_filter=(date or month).strip(), raw_name=user["raw_name"])
    return {"rows": _rows(rows), "total": len(rows)}


@app.get("/api/me/history.csv")
def my_history_csv(date: str = "", month: str = "", user=Depends(require_user)):
    if user["role"] != "employee":
        raise HTTPException(400, "Tài khoản admin không gắn với nhân viên nào.")
    rows = get_attendance_records(date_filter=(date or month).strip(), raw_name=user["raw_name"])
    return _csv_response(rows, f"cham_cong_{user['raw_name']}")


# ====================================================================== admin: tổng quan
@app.get("/api/overview")
def overview(_=Depends(require_admin)):
    today = get_attendance_records(date_filter=datetime.now().strftime("%Y-%m-%d"))
    code, kiosk = kiosk_call("/status", timeout=2)
    return {
        "today": {"total": len(today), "in": sum(r[3] == "Vào" for r in today),
                  "out": sum(r[3] == "Ra" for r in today), "people": len(get_people_list()),
                  "present": len({r[1] for r in today})},
        "recent": _rows(get_attendance_records(limit=12)),
        "kiosk": kiosk if code == 200 else {"mode": "offline", "status": kiosk.get("detail", "")},
        "model": model_info(), "train": train,
    }


# ====================================================================== admin: lịch sử
@app.get("/api/history")
def history(name: str = "", date: str = "", _=Depends(require_admin)):
    return _rows(get_attendance_records(name_filter=name.strip(), date_filter=date.strip()))


@app.get("/api/history.csv")
def history_csv(name: str = "", date: str = "", _=Depends(require_admin)):
    return _csv_response(get_attendance_records(name_filter=name.strip(), date_filter=date.strip()),
                         "lich_su_cham_cong")


@app.delete("/api/history")
def history_clear(_=Depends(require_admin)):
    clear_attendance_records()
    return {"ok": True}


# ====================================================================== admin: khuôn mặt
class PersonIn(BaseModel):
    raw_name: str
    display_name: str = ""


@app.get("/api/people")
def people(_=Depends(require_admin)):
    users = {u["raw_name"]: u["username"] for u in accounts.list_users() if u["role"] == "employee"}
    out = get_people_list()
    for p in out:
        p["account"] = users.get(p["raw_name"])
    return out


@app.post("/api/people")
def people_save(body: PersonIn, _=Depends(require_admin)):
    try:
        raw, disp = add_or_update_person(body.raw_name, body.display_name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    kiosk_call("/reload", {})           # cập nhật tên hiển thị trên màn hình điểm danh
    return {"raw_name": raw, "display_name": disp}


@app.delete("/api/people/{raw_name}")
def people_delete(raw_name: str, _=Depends(require_admin)):
    raw = normalize_raw_name(raw_name)
    code, st = kiosk_call("/status", timeout=2)
    if code == 200 and st.get("mode") == "capture" and st.get("capture_raw") == raw:
        raise HTTPException(409, "Đang chụp ảnh cho người này.")
    try:
        result = delete_person(raw, backup=True)
    except ValueError as e:
        raise HTTPException(404, str(e))
    accounts.delete_users_of_person(raw)
    kiosk_call("/reload", {})
    return result


class CaptureIn(BaseModel):
    raw_name: str


@app.post("/api/capture/start")
def capture_start(body: CaptureIn, _=Depends(require_admin)):
    if train["running"]:
        raise HTTPException(409, "Đang train model, chờ train xong.")
    raw = normalize_raw_name(body.raw_name)
    if not any(p["raw_name"] == raw for p in get_people_list()):
        raise HTTPException(404, "Chưa có người này, hãy Lưu thông tin trước.")
    kiosk_or_raise("/capture/start", {"raw_name": raw})
    return {"ok": True, "raw_name": raw}


@app.post("/api/capture/snap")
def capture_snap(_=Depends(require_admin)):
    return kiosk_or_raise("/capture/snap", {})


@app.post("/api/capture/stop")
def capture_stop(_=Depends(require_admin)):
    kiosk_call("/capture/stop", {})
    return {"ok": True}


@app.get("/api/capture/preview.jpg")
def capture_preview(_=Depends(require_admin)):
    try:
        with urllib.request.urlopen(KIOSK_API + "/preview.jpg", timeout=3) as resp:
            return Response(resp.read(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    except (urllib.error.URLError, OSError):
        raise HTTPException(503, "Không lấy được hình từ màn hình điểm danh.")


train = {"running": False, "message": "", "ok": None}


@app.post("/api/train")
def train_start(_=Depends(require_admin)):
    from model_trainer import train_model
    if train["running"]:
        raise HTTPException(409, "Model đang được train.")
    train.update(running=True, message="Đang chuẩn bị train...", ok=None)

    def worker():
        try:
            r = train_model(progress_callback=lambda m: train.update(message=m))
            msg = (f"Train xong: {r['total_encodings']} encoding từ {r['total_images']} ảnh"
                   f" (bỏ qua {r['skipped_images']}).")
            code, _resp = kiosk_call("/reload", {})
            if code != 200:
                msg += " Màn hình điểm danh chưa chạy: model mới sẽ được dùng khi khởi động lại."
            train.update(ok=True, message=msg)
        except Exception as e:  # noqa: BLE001
            train.update(ok=False, message=f"Lỗi train: {e}")
        finally:
            train["running"] = False
    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True}


# ====================================================================== admin: tài khoản
class UserIn(BaseModel):
    username: str
    password: str
    role: str = "employee"
    raw_name: str = ""


class ResetIn(BaseModel):
    password: str


@app.get("/api/users")
def users(_=Depends(require_admin)):
    people_map = load_people()
    out = accounts.list_users()
    for u in out:
        u["display_name"] = "Admin" if u["role"] == "admin" else people_map.get(u["raw_name"], u["raw_name"])
    return out


@app.post("/api/users")
def users_create(body: UserIn, _=Depends(require_admin)):
    raw = normalize_raw_name(body.raw_name) if body.raw_name else None
    if body.role == "employee" and raw not in load_people():
        raise HTTPException(400, "Hãy chọn một người đã đăng ký khuôn mặt.")
    try:
        user = accounts.create_user(body.username, body.password, body.role, raw, must_change=True)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return user


@app.post("/api/users/{username}/reset")
def users_reset(username: str, body: ResetIn, admin=Depends(require_admin)):
    try:
        accounts.set_password(username, body.password, must_change=username != admin["username"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.delete("/api/users/{username}")
def users_delete(username: str, admin=Depends(require_admin)):
    if accounts.normalize_username(username) == admin["username"]:
        raise HTTPException(400, "Không thể tự xóa tài khoản đang đăng nhập.")
    try:
        accounts.delete_user(username)
    except ValueError as e:
        raise HTTPException(400, str(e))
    for tok, s in list(sessions.items()):
        if s["username"] == accounts.normalize_username(username):
            sessions.pop(tok, None)
    return {"ok": True}


# ====================================================================== giao diện
app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")


@app.get("/")
def index():
    return FileResponse(os.path.join(HERE, "static", "index.html"), headers={"Cache-Control": "no-cache"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8000")),
                log_level="warning")
