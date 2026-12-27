# Face Recognition Attendance System

[Tiếng Việt](./README.vi.md) | **English**

A real-time attendance system built on **Raspberry Pi 4**, using **OpenCV** and **face_recognition** to detect and identify registered faces, **SQLite** to store attendance history, and a **CustomTkinter** GUI for local operation.

---

## Overview

This project automates attendance tracking using facial recognition that:
- Captures real-time video from a **Logitech C270** USB webcam
- Detects and identifies registered faces using 128-dimensional face encodings
- Requires a face to be continuously visible for a confirmation window before logging an entry
- Automatically alternates between Check-in and Check-out based on the most recent record
- Stores attendance history locally in SQLite, with a CustomTkinter GUI for management and CSV export

**Tech stack:** Raspberry Pi 4 · Logitech C270 · OpenCV · face_recognition · CustomTkinter · SQLite

---

## System Block Diagram

```mermaid
flowchart TB
    CAM["Logitech C270\n(USB UVC Webcam)"] --> PI[("Raspberry Pi 4")]
    PI --> REC["Recognition Engine\nOpenCV + face_recognition"]
    REC --> CONFIRM["Confirmation Logic\n3s continuous + 10s cooldown"]
    CONFIRM --> DB[("SQLite\nattendance.db")]
    PI --> GUI["CustomTkinter GUI\n3 tabs"]
    DB --> GUI
```

**Components:**

| Component | Role |
|---|---|
| Logitech C270 | USB UVC webcam, captures 640×480 MJPG video |
| Raspberry Pi 4 | Central processor — orchestrates camera, recognition, GUI, and database |
| Recognition Engine | OpenCV + face_recognition (HOG detector), generates 128-d face encodings and compares against stored vectors |
| Confirmation Logic | Requires 3 seconds of continuous detection before logging, plus a 10-second cooldown to prevent duplicate entries |
| SQLite Database | Stores attendance history (id, name, timestamp, type) |
| CustomTkinter GUI | 3-tab interface: Attendance, Face Management, History |

---

## Hardware Image

<p align="center">
  <img src="images/hardware_overview.png" alt="Raspberry Pi 4 and Logitech C270 Setup" width="600">
</p>

Raspberry Pi 4 and Logitech C270 webcam setup.

---

## GUI Interface

**Attendance tab** — live camera feed with bounding boxes, system status (FPS, recognition state, cooldown), and the most recent attendance records.

<img src="images/gui_attendance_tab.png" alt="Attendance Tab" width="500">

**Face Management tab** — register new people, capture face photos, retrain encodings, and view/edit/delete registered users.

<img src="images/gui_face_management_tab.png" alt="Face Management Tab" width="500">

**History tab** — filter attendance records by name and date, refresh, export to CSV, and clear history.

<img src="images/gui_history_tab.png" alt="History Tab" width="500">

---

## Data Flow Description

1. **Detection** — A person appears in front of the camera; the Logitech C270 streams MJPG frames.
2. **Capture** — `camera_thread` reads frames from the webcam via V4L2.
3. **Preprocessing** — The frame is downscaled and face detection runs using the HOG model.
4. **Encoding & Matching** — A 128-d face encoding is generated and compared against all stored vectors using `face_distance`; the closest match under the tolerance threshold (0.50) is selected.
5. **Name Mapping** — The matched `raw_name` is mapped to a `display_name` via `people.json`.
6. **Confirmation** — The system tracks how long the person has been continuously visible; only after 3 seconds of continuous detection does it proceed to log attendance.
7. **Cooldown Check** — If the person was logged within the last 10 seconds, the system skips logging to avoid duplicates.
8. **Check-in/Check-out Determination** — The database is queried for the person's most recent record: no record or last record was Check-out → log Check-in; last record was Check-in → log Check-out.
9. **Persistence** — The new record is written to `attendance.db`.
10. **UI Update** — The result is pushed through `frame_queue`; the GUI updates the recent-attendance table and shows a status popup.

```mermaid
sequenceDiagram
    participant Cam as Logitech C270
    participant CT as camera_thread
    participant Rec as Recognition Engine
    participant DB as SQLite
    participant GUI as CustomTkinter GUI

    Cam->>CT: MJPG frame stream
    CT->>Rec: Downscaled frame
    Rec->>Rec: Detect face + generate 128-d encoding
    Rec->>Rec: Compare to known vectors (face_distance < 0.50)
    alt Match found
        Rec->>CT: raw_name → display_name
        CT->>CT: Track confirmed_time (3s continuous)
        alt Confirmed and not in cooldown
            CT->>DB: Query last record, determine Check-in/Check-out
            DB-->>CT: Record saved
            CT->>GUI: frame_queue (attendance_saved=True)
            GUI->>GUI: Update tables + status popup
        end
    else No match
        Rec->>CT: Unknown
    end
```

---

## Recognition & Attendance Logic

| Parameter | Value | Purpose |
|---|---|---|
| FRAME_WIDTH × FRAME_HEIGHT | 640×480 | Capture resolution |
| FOURCC | MJPG | Reduces USB bandwidth compared to YUYV |
| CV_SCALER | 4 | Downscales the frame to 1/4 size before recognition |
| PROCESS_EVERY_N_FRAMES | 8 | Runs recognition every 8th frame; other frames reuse the latest result |
| Detector model | HOG | CPU-friendly, suited for Raspberry Pi (vs. CNN) |
| TOLERANCE | 0.50 | Face distance threshold below which a match is accepted |
| Confirmation window | 3 seconds | Continuous detection required before an attendance record is logged |
| Cooldown | 10 seconds | Prevents the same person from being logged multiple times in quick succession |
| CONFIRM_GRACE_SECONDS | 2 seconds | A short dropout (~1 missed recognition cycle) does not restart the 3-second confirmation |
| LEAVE_RESET_SECONDS | 3 seconds | After a record is logged, the person must leave the frame for 3 seconds before the next one (standing still no longer logs a Check-out) |
| ADMIN_IDLE_TIMEOUT_SECONDS | 300 seconds | Admin mode locks itself after inactivity |

Every person in the frame is confirmed and cooled down independently. If a tracked person is missing for longer than `CONFIRM_GRACE_SECONDS`, their `confirmed_time` entry is cleared — intermittent detection does not accumulate toward the 3-second requirement.

---

## Multi-threaded Architecture

CustomTkinter requires widget operations to run on the main thread. To keep the GUI responsive while the camera loop and training run concurrently, the system uses `threading` combined with `queue.Queue` and `root.after()`.

| Thread | Responsibility | Communication |
|---|---|---|
| Main GUI thread | Renders widgets, handles button events, updates camera feed/status/tables | Reads queues via `after()` |
| camera_thread | Opens the webcam, reads frames, runs recognition, logs attendance | `frame_queue` |
| capture_thread | Opens the webcam for the face-capture window | `capture_queue` |
| train_thread | Scans the dataset and regenerates `encodings.pickle` | `train_queue` |

> Background threads never update widgets directly — they push a dict into a queue, and the main thread reads the queue and updates the UI.

---

## Database Schema

**Table: `attendance`**

| Column | Type / Meaning |
|---|---|
| id | Auto-increment primary key |
| name | Display name (with diacritics) |
| timestamp | Time of the attendance event |
| type | Check-in or Check-out |

Key operations: `init_db()`, `insert_attendance(name)`, `get_recent_attendance(limit)`, `get_attendance_records(name_filter, date_filter)`, `clear_attendance_records()`.

---

## Features

- Real-time face detection and recognition (OpenCV + face_recognition, 128-d encodings)
- Continuous-presence confirmation (3s) with cooldown (10s) to prevent duplicate entries
- Automatic Check-in/Check-out alternation based on the most recent record
- Multi-threaded architecture (camera, capture, training) keeps the GUI responsive
- CustomTkinter GUI with 3 tabs: Attendance, Face Management, History
- Face dataset management: add/edit/delete people, capture photos, retrain encodings
- Attendance history with filtering by name/date and CSV export (UTF-8-SIG for Vietnamese)
- Safe deletion with automatic backup to `deleted_dataset/`
- User/admin roles: by default only the Attendance tab is usable; Face Management and History require the admin password (stored as a PBKDF2 hash in `admin_config.json`), auto-locking after 5 minutes of inactivity

## Two-App Architecture (final): Attendance Screen + Management Portal

| | Attendance screen (`scripts/kiosk.py`) | Web management portal (`webapp/app.py`) |
|---|---|---|
| Tech | CustomTkinter, full screen on the Pi's monitor | FastAPI + HTML/JS, opened in a browser on the LAN |
| Users | Anyone, no login | Employees and admins, with login |
| Features | Recognition video, feedback (“hold your face… / ✓ Name · IN · time”), FPS and recognition time | **Employee:** own history only (filter by month/day, CSV export). **Admin:** today's overview, full history, face management (capture, train), accounts |
| Webcam | The only app that opens the webcam | Never opens the webcam |

- **Attendance:** the attendance screen writes to `attendance.db`; the portal reads it (SQLite WAL, two processes).
- **Commands:** the portal calls the attendance screen's internal API on `127.0.0.1:8001` (localhost only): capture registration photos, preview, reload the model after training or renaming.
- **Recognition decoupled from the camera:** the camera thread only reads frames; recognition runs in a **separate process** on the newest frame; the 3-second rule is checked in real time (10×/s) instead of every 8th frame.
- **Accounts:** `users` table in `attendance.db` (PBKDF2 passwords). Admins create employee accounts linked to a registered person; employees must change the password at first login. The old admin password in `admin_config.json` is migrated to an `admin` account. Admin sessions lock after 5 minutes, employees after 15; 60-second lockout after 5 failed logins.
- **Data:** `attendance` gains a `raw_name` column (back-filled for old rows) so an employee's history survives display-name changes.

```bash
pip install -r webapp/requirements-web.txt
./scripts/run_kiosk.sh          # on the Pi's monitor (Esc to quit, --windowed for a window)
./webapp/run_web.sh             # then open http://<pi-ip>:8000 on a laptop/phone
```

> `scripts/gui_ctk.py` (the old 3-tab GUI) is kept for reference but must not run together with the attendance screen (webcam conflict). The portal uses plain HTTP; use it on the LAN only.

## Hardware Used

- Raspberry Pi 4
- Logitech C270 USB webcam
- Powered Adapter 5V 3A USB-C
- MicroSD card 64GB
- Micro HDMI to HDMI cable + Video Capture: showing Raspberry OS on laptop screnn for better experience

## Project Structure

```
face-recognition-attendance/
├── images/                         # Hardware and GUI screenshots
│   ├── hardware_overview.jpg
│   ├── gui_attendance_tab.jpg
│   ├── gui_face_management_tab.jpg
│   └── gui_history_tab.jpg
├── webapp/                       # Web management portal: FastAPI + HTML/JS (app.py, static/)
├── scripts/
│   ├── admin_auth.py              # Admin password (PBKDF2), set/change from a terminal
│   ├── accounts.py                # Portal accounts (users table, PBKDF2, roles)
│   ├── attendance_logic.py        # 3 s confirm / 10 s cooldown / leave-frame rule
│   ├── kiosk.py                   # Attendance screen (CustomTkinter, full screen) + internal API
│   ├── kiosk_engine.py            # Camera thread + recognition process
│   ├── capture_images.py          # Face photo capture window
│   ├── database.py                 # SQLite init, insert/query attendance records
│   ├── gui_ctk.py                  # 3-tab GUI from before the two-app split (kept for reference)
│   ├── gui.py                      # Earlier GUI version (legacy, not in use)
│   ├── model_trainer.py            # Wraps the encoding generation process
│   ├── people_manager.py           # Manages people.json and dataset (add/edit/delete)
│   ├── recognize.py                # Recognition logic
│   ├── test_camera_simple.py       # Standalone camera test script
│   └── train_model.py              # Standalone train/encode script
├── .gitignore
├── README.md                       # System overview (English)
├── README.vi.md                    # System overview (Vietnamese)
└── people.example.json             # Template for people.json (no real data)
```

> Runtime/generated files such as `dataset/`, `deleted_dataset/`, `encodings.pickle`, `attendance.db`, and `venv/` are excluded via `.gitignore` and will not appear on GitHub — see Security & Privacy below.

---

## Security & Privacy

- The face photo dataset is biometric data — **never push it to a public repository**.
- `attendance.db` contains personal attendance history — restrict sharing.
- The public repository should only contain source code, README, requirements, and a config template with no real data (`people.example.json` instead of `people.json`).
