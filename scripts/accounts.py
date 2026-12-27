"""Tài khoản cho cổng quản lý web (bảng users trong attendance.db).

- role = "admin": xem toàn bộ lịch sử, quản lý khuôn mặt, train, quản lý tài khoản.
- role = "employee": gắn với 1 người trong people.json (raw_name), chỉ xem lịch sử của mình.
- Mật khẩu lưu dạng salt + hash PBKDF2-HMAC-SHA256 (giống admin_auth.py).
- Tài khoản do admin tạo/đặt lại mật khẩu có must_change = 1: lần đăng nhập đầu phải đổi mật khẩu.
"""

import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime

from database import get_connection, init_db

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
LEGACY_ADMIN_CONFIG = os.path.join(BASE_DIR, "admin_config.json")

PBKDF2_ITERATIONS = 200_000
MIN_PASSWORD_LENGTH = 4
ROLES = ("admin", "employee")


def _hash(password, salt, iterations):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def _new_hash(password):
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Mật khẩu phải có ít nhất {MIN_PASSWORD_LENGTH} ký tự.")
    salt = secrets.token_bytes(16)
    return salt.hex(), _hash(password, salt, PBKDF2_ITERATIONS).hex(), PBKDF2_ITERATIONS


def _row_to_user(row):
    if row is None:
        return None
    return {
        "id": row[0],
        "username": row[1],
        "role": row[2],
        "raw_name": row[3],
        "must_change": bool(row[4]),
        "created_at": row[5],
    }


USER_COLUMNS = "id, username, role, raw_name, must_change, created_at"


def normalize_username(username):
    return str(username or "").strip().lower()


def has_admin():
    conn = get_connection()
    row = conn.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone()
    conn.close()
    return row is not None


def migrate_legacy_admin():
    """Chuyển mật khẩu admin cũ (admin_config.json của GUI) thành tài khoản 'admin'."""
    if has_admin() or not os.path.exists(LEGACY_ADMIN_CONFIG):
        return False
    try:
        with open(LEGACY_ADMIN_CONFIG, "r", encoding="utf-8") as f:
            config = json.load(f)
        salt, pw_hash, iterations = config["salt"], config["hash"], int(config["iterations"])
    except (OSError, ValueError, KeyError, TypeError):
        return False

    conn = get_connection()
    conn.execute(
        "INSERT OR IGNORE INTO users (username, salt, password_hash, iterations, role, raw_name, must_change, created_at)"
        " VALUES ('admin', ?, ?, ?, 'admin', NULL, 0, ?)",
        (salt, pw_hash, iterations, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    conn.commit()
    conn.close()
    return True


def setup_accounts():
    init_db()
    migrate_legacy_admin()


def create_user(username, password, role, raw_name=None, must_change=True):
    username = normalize_username(username)
    if not username or not all(ch.isalnum() or ch in "._-" for ch in username):
        raise ValueError("Tên đăng nhập chỉ gồm chữ không dấu, số và . _ -")
    if role not in ROLES:
        raise ValueError("Vai trò không hợp lệ.")
    if role == "employee" and not raw_name:
        raise ValueError("Tài khoản nhân viên phải gắn với một người đã đăng ký khuôn mặt.")

    salt, pw_hash, iterations = _new_hash(password)
    conn = get_connection()
    try:
        if raw_name and role == "employee":
            taken = conn.execute(
                "SELECT username FROM users WHERE raw_name = ? AND role = 'employee'", (raw_name,)
            ).fetchone()
            if taken:
                raise ValueError(f"Người này đã có tài khoản '{taken[0]}'.")
        conn.execute(
            "INSERT INTO users (username, salt, password_hash, iterations, role, raw_name, must_change, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (username, salt, pw_hash, iterations, role, raw_name if role == "employee" else None,
             1 if must_change else 0, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )
        conn.commit()
    except Exception as e:  # noqa: BLE001
        conn.close()
        if "UNIQUE" in str(e):
            raise ValueError("Tên đăng nhập đã tồn tại.") from e
        raise
    conn.close()
    return get_user(username)


def get_user(username):
    conn = get_connection()
    row = conn.execute(f"SELECT {USER_COLUMNS} FROM users WHERE username = ?",
                       (normalize_username(username),)).fetchone()
    conn.close()
    return _row_to_user(row)


def list_users():
    conn = get_connection()
    rows = conn.execute(f"SELECT {USER_COLUMNS} FROM users ORDER BY role, username").fetchall()
    conn.close()
    return [_row_to_user(r) for r in rows]


def verify_login(username, password):
    """Trả user nếu đúng mật khẩu, ngược lại None. Luôn tốn cùng thời gian băm để tránh dò tên."""
    conn = get_connection()
    row = conn.execute(
        f"SELECT {USER_COLUMNS}, salt, password_hash, iterations FROM users WHERE username = ?",
        (normalize_username(username),),
    ).fetchone()
    conn.close()

    if row is None:
        _hash(password or "", b"0" * 16, PBKDF2_ITERATIONS)
        return None

    salt, expected, iterations = bytes.fromhex(row[6]), bytes.fromhex(row[7]), int(row[8])
    if not hmac.compare_digest(_hash(password or "", salt, iterations), expected):
        return None
    return _row_to_user(row[:6])


def set_password(username, new_password, must_change=False):
    salt, pw_hash, iterations = _new_hash(new_password)
    conn = get_connection()
    cur = conn.execute(
        "UPDATE users SET salt = ?, password_hash = ?, iterations = ?, must_change = ? WHERE username = ?",
        (salt, pw_hash, iterations, 1 if must_change else 0, normalize_username(username)),
    )
    conn.commit()
    conn.close()
    if cur.rowcount == 0:
        raise ValueError("Không tìm thấy tài khoản.")


def delete_user(username):
    username = normalize_username(username)
    user = get_user(username)
    if user is None:
        raise ValueError("Không tìm thấy tài khoản.")
    if user["role"] == "admin":
        conn = get_connection()
        admins = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]
        conn.close()
        if admins <= 1:
            raise ValueError("Không thể xóa tài khoản admin cuối cùng.")
    conn = get_connection()
    conn.execute("DELETE FROM users WHERE username = ?", (username,))
    conn.commit()
    conn.close()


def delete_users_of_person(raw_name):
    """Xóa người khỏi hệ thống thì xóa luôn tài khoản nhân viên gắn với người đó."""
    conn = get_connection()
    conn.execute("DELETE FROM users WHERE role = 'employee' AND raw_name = ?", (raw_name,))
    conn.commit()
    conn.close()
