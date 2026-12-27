import sqlite3
import os
from datetime import datetime
import unicodedata

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DB_PATH = os.path.join(BASE_DIR, "attendance.db")


def get_connection():
    # Màn hình điểm danh (ghi) và cổng quản lý web (đọc/ghi) dùng chung file này:
    # timeout chờ khóa + WAL để 2 tiến trình đọc/ghi cùng lúc không báo "database is locked".
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn

def init_db():
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            type TEXT NOT NULL,
            raw_name TEXT
        )
    """)

    # CSDL cũ (trước khi tách 2 app) chưa có cột raw_name: thêm cột rồi điền lại
    columns = [row[1] for row in cursor.execute("PRAGMA table_info(attendance)")]
    if "raw_name" not in columns:
        cursor.execute("ALTER TABLE attendance ADD COLUMN raw_name TEXT")

    cursor.execute("CREATE INDEX IF NOT EXISTS idx_attendance_raw ON attendance(raw_name)")

    # Tài khoản cổng quản lý: admin xem/quản lý tất cả, employee chỉ xem lịch sử của mình
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            salt TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            iterations INTEGER NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin', 'employee')),
            raw_name TEXT,
            must_change INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)

    conn.commit()
    conn.close()

    backfill_raw_names()


def backfill_raw_names():
    """Điền raw_name cho bản ghi cũ bằng cách tra tên hiển thị trong people.json."""
    try:
        from people_manager import load_people
    except Exception:
        return 0

    people = load_people()
    display_to_raw = {}
    for raw_name, display_name in people.items():
        display_to_raw.setdefault(normalize_text(display_name), raw_name)
        display_to_raw.setdefault(normalize_text(raw_name), raw_name)

    conn = get_connection()
    cursor = conn.cursor()
    rows = cursor.execute(
        "SELECT DISTINCT name FROM attendance WHERE raw_name IS NULL OR raw_name = ''"
    ).fetchall()

    updated = 0
    for (name,) in rows:
        raw_name = display_to_raw.get(normalize_text(name))
        if raw_name:
            cursor.execute(
                "UPDATE attendance SET raw_name = ? WHERE name = ? AND (raw_name IS NULL OR raw_name = '')",
                (raw_name, name)
            )
            updated += cursor.rowcount

    conn.commit()
    conn.close()
    return updated


def normalize_text(text):
    text = str(text or "").casefold()
    text = unicodedata.normalize("NFD", text)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) != "Mn"
    )
    text = text.replace("đ", "d")
    return text

def get_last_attendance_type(name, raw_name=None):
    conn = get_connection()
    cursor = conn.cursor()

    # Ưu tiên raw_name: đổi tên hiển thị không làm lệch Vào/Ra
    if raw_name:
        cursor.execute("""
            SELECT type FROM attendance
            WHERE raw_name = ?
            ORDER BY id DESC LIMIT 1
        """, (raw_name,))
    else:
        cursor.execute("""
            SELECT type FROM attendance
            WHERE name = ?
            ORDER BY id DESC LIMIT 1
        """, (name,))

    row = cursor.fetchone()
    conn.close()

    if row is None:
        return None

    return row[0]


def get_next_attendance_type(name, raw_name=None):
    last_type = get_last_attendance_type(name, raw_name)

    if last_type == "Vào":
        return "Ra"

    return "Vào"


def insert_attendance(name, raw_name=None):
    attendance_type = get_next_attendance_type(name, raw_name)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        INSERT INTO attendance (name, timestamp, type, raw_name)
        VALUES (?, ?, ?, ?)
    """, (name, timestamp, attendance_type, raw_name))

    conn.commit()
    conn.close()

    return attendance_type, timestamp


def get_all_attendance():
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT id, name, timestamp, type
        FROM attendance
        ORDER BY id DESC
    """)

    rows = cursor.fetchall()
    conn.close()

    return rows

def get_attendance_records(name_filter="", date_filter="", limit=None, raw_name=None):
    conn = get_connection()
    cursor = conn.cursor()

    query = """
        SELECT id, name, timestamp, type
        FROM attendance
        WHERE 1 = 1
    """
    params = []

    if date_filter:
        query += " AND timestamp LIKE ?"
        params.append(f"{date_filter}%")

    # Nhân viên chỉ xem lịch sử của chính mình
    if raw_name is not None:
        query += " AND raw_name = ?"
        params.append(raw_name)

    query += " ORDER BY id DESC"

    cursor.execute(query, params)
    rows = cursor.fetchall()
    conn.close()

    # Lọc tên bằng Python để hỗ trợ tìm kiếm không dấu
    if name_filter:
        normalized_filter = normalize_text(name_filter)

        rows = [
            row for row in rows
            if normalized_filter in normalize_text(row[1])
        ]

    if limit is not None:
        rows = rows[:limit]

    return rows


def get_recent_attendance(limit=10):
    return get_attendance_records(limit=limit)

def clear_attendance_records():
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("DELETE FROM attendance")
    cursor.execute("DELETE FROM sqlite_sequence WHERE name='attendance'")

    conn.commit()
    conn.close()