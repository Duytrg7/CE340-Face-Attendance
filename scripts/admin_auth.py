"""Mật khẩu admin cho GUI chấm công.

Mật khẩu không lưu dạng rõ: chỉ lưu salt + hash PBKDF2-HMAC-SHA256 trong
admin_config.json ở thư mục gốc project (đã có trong .gitignore).
"""

import hashlib
import hmac
import json
import os
import secrets

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ADMIN_CONFIG_PATH = os.path.join(BASE_DIR, "admin_config.json")

PBKDF2_ITERATIONS = 200_000
MIN_PASSWORD_LENGTH = 4


def _hash_password(password, salt, iterations):
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations
    )


def _load_config():
    if not os.path.exists(ADMIN_CONFIG_PATH):
        return None

    try:
        with open(ADMIN_CONFIG_PATH, "r", encoding="utf-8") as f:
            config = json.load(f)
    except (OSError, ValueError):
        return None

    if not all(key in config for key in ("salt", "hash", "iterations")):
        return None

    return config


def has_admin_password():
    return _load_config() is not None


def set_admin_password(password):
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Mật khẩu phải có ít nhất {MIN_PASSWORD_LENGTH} ký tự.")

    salt = secrets.token_bytes(16)
    config = {
        "salt": salt.hex(),
        "hash": _hash_password(password, salt, PBKDF2_ITERATIONS).hex(),
        "iterations": PBKDF2_ITERATIONS,
    }

    with open(ADMIN_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=4)


def verify_admin_password(password):
    config = _load_config()

    if config is None:
        return False

    try:
        salt = bytes.fromhex(config["salt"])
        expected = bytes.fromhex(config["hash"])
        iterations = int(config["iterations"])
    except (ValueError, TypeError):
        return False

    actual = _hash_password(password, salt, iterations)
    return hmac.compare_digest(actual, expected)


if __name__ == "__main__":
    # Đặt / đổi mật khẩu admin từ terminal: python scripts/admin_auth.py
    import getpass

    first = getpass.getpass("Mật khẩu admin mới: ")
    second = getpass.getpass("Nhập lại: ")

    if first != second:
        print("[ERROR] Hai lần nhập không khớp.")
    else:
        try:
            set_admin_password(first)
            print(f"[INFO] Đã lưu mật khẩu admin vào {ADMIN_CONFIG_PATH}")
        except ValueError as e:
            print(f"[ERROR] {e}")
