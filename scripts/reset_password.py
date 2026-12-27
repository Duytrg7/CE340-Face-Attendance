"""Đặt lại mật khẩu cho một tài khoản cổng quản lý (chạy trực tiếp trên Pi).

    ./venv/bin/python scripts/reset_password.py            # tài khoản admin
    ./venv/bin/python scripts/reset_password.py nv_an      # tài khoản khác
"""
import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import accounts  # noqa: E402


def main():
    username = sys.argv[1] if len(sys.argv) > 1 else "admin"
    accounts.setup_accounts()
    pw = getpass.getpass(f"Mật khẩu mới cho '{username}': ")
    if len(pw) < accounts.MIN_PASSWORD_LENGTH:
        sys.exit(f"Mật khẩu phải có ít nhất {accounts.MIN_PASSWORD_LENGTH} ký tự")
    if pw != getpass.getpass("Nhập lại: "):
        sys.exit("Hai lần nhập không khớp")
    if accounts.get_user(username):
        accounts.set_password(username, pw, must_change=False)
    elif username == "admin":
        accounts.create_user("admin", pw, "admin", must_change=False)
    else:
        sys.exit(f"Không có tài khoản '{username}'")
    print(f"Đã đặt lại mật khẩu cho '{username}'")


if __name__ == "__main__":
    main()
