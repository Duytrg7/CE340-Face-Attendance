# Face Recognition Attendance System on Raspberry Pi 4

[Tiếng Việt](./README.vi.md) | **English**

Course project for CE340 – Artificial Intelligence for Embedded Systems, University of Information Technology, VNU-HCM.
Supervisor: Phạm Minh Quân, MSc.

| Student | ID |
|---|---|
| Trương Sĩ Duy | 23520396 |
| Nguyễn Đào Duy | 23520373 |
| Trịnh Minh Duy | 23520393 |

## Overview

The system recognises faces and records check-ins and check-outs directly on a Raspberry Pi 4. No images are sent to the cloud. It consists of two applications sharing one database:

| | Attendance screen | Web management portal |
|---|---|---|
| Source | `scripts/kiosk.py` | `webapp/app.py` |
| Technology | CustomTkinter, on the monitor connected to the Pi | FastAPI + HTML/JS, opened in a browser on the LAN |
| Users | Anyone, no login | Employees and admins, with login |
| Features | Recognition video, 3-second countdown, check-in/out message | **Employee:** view and export own history. **Admin:** overview, full history, face and account management |

## Block diagram

```mermaid
flowchart LR
    CAM["Image acquisition"] -->|USB| REC["Recognition"]
    REC -->|IPC| ATT["Attendance processing"]
    ATT -->|HDMI| DISP["Display"]
    ATT -->|SQL| DB[("Storage")]
    FACE[("Face data")] -->|file read| REC
    WEB["Management"] <-->|SQL| DB
    WEB -->|file write| FACE
    WEB -.->|internal HTTP| ATT
    USER["Users"] <-->|HTTP| WEB
```

## Recognition flow

1. The camera thread reads 640×480 MJPG frames and sends the newest one to the recognition process whenever that process is free.
2. Faces are detected with HOG + SVM on a half-size image.
3. Each face is aligned using 5 landmarks, and dlib's ResNet produces a 128-dimensional vector from the full-size image.
4. The vector is compared with the registered data by Euclidean distance. The closest person is accepted if the distance is below 0.40; otherwise the face is labelled as a stranger.
5. Once the face has been held for 3 seconds, a check-in or check-out is recorded, based on that person's latest record.

The ResNet is a pretrained model used as is. The **Train** button in the portal only computes feature vectors for the registration photos; it does not update the network's weights.

| Parameter | Value |
|---|---|
| Image scale for detection | 1/2 |
| Distance threshold | 0.40 |
| Hold time | 3 seconds |
| Cooldown after a record | 10 seconds |
| Time out of frame before the next record | 3 seconds |
| Registration photos | 10–20 per person |

## Hardware

<img src="images/hardware_overview.png" alt="Raspberry Pi 4, C270 webcam, power supply and memory card" width="500">

- Raspberry Pi 4, 4 GB RAM, Raspberry Pi OS 64-bit
- Logitech C270 USB webcam
- 5V/3A USB-C power supply, microSD card, HDMI monitor

## Installation

```bash
sudo apt update
sudo apt install -y git cmake build-essential python3-dev python3-venv python3-tk
git clone https://github.com/Duytrg7/CE340-Face-Attendance.git
cd CE340-Face-Attendance
python3 -m venv venv
./venv/bin/pip install "setuptools<81" numpy opencv-python pillow customtkinter face_recognition
./venv/bin/pip install -r webapp/requirements-web.txt
```

`face_recognition` compiles dlib, so installation on the Pi can take a long time.

## Running

```bash
./scripts/run_kiosk.sh      # attendance screen, press Esc to quit
./webapp/run_web.sh         # web portal, open http://<pi-ip>:8000
```

On the first run:

1. Open the portal and create the admin account.
2. Go to **Khuôn mặt** (Faces), add a person and take 10–20 photos. The attendance screen must be running.
3. Press **Train** to generate the registration data.
4. Create an employee account and link it to the registered person.

Forgotten admin password: run `./venv/bin/python scripts/reset_password.py` on the Pi.

## Measurement and evaluation

```bash
# FPS, recognition time, latency, RAM, temperature (while both applications are running)
./venv/bin/python scripts/measure.py 120

# Take test photos (close the attendance screen first)
./venv/bin/python scripts/evaluate.py --capture person_name --gui

# Confusion matrix, precision, recall, FAR and FRR at each threshold
./venv/bin/python scripts/evaluate.py --test-dir test_images
```

Performance measured on a Raspberry Pi 4:

| Metric | Result |
|---|---|
| Camera rate | about 15 FPS, both idle and while recognising |
| Time per recognition | about 443 ms on average |
| Attendance latency | median 3.75 s over 6 records, including the 3-second hold |
| System RAM | up to 2.24 GB |
| CPU temperature | up to 76 °C |

Recognition evaluated on 42 separate test photos of 2 people, plus 48 simulated stranger trials (each person removed from the registered data in turn):

| Threshold | Precision | Recall | FAR | FRR |
|---|---|---|---|---|
| 0.35 | 100% | 85.7% | 0% | 14.3% |
| **0.40** | **100%** | **90.5%** | **0%** | **9.5%** |
| 0.45 | 100% | 90.5% | 0% | 9.5% |
| 0.50 | 59.4% | 90.5% | 54.2% | 9.5% |

These figures apply only to this small test set and do not represent accuracy in real deployment. The 0.40 threshold was chosen on the same set, so it still needs to be verified on new data.

## Project structure

```
CE340-Face-Attendance/
├── scripts/
│   ├── kiosk.py               # Attendance screen and internal API
│   ├── kiosk_engine.py        # Camera thread, recognition process, matching
│   ├── attendance_logic.py    # 3-second rule, cooldown, leave-frame rule
│   ├── model_trainer.py       # Feature vectors from registration photos
│   ├── people_manager.py      # People list and photo folders
│   ├── database.py            # Attendance data
│   ├── accounts.py            # Accounts and roles
│   ├── measure.py             # Performance measurement
│   ├── evaluate.py            # Recognition evaluation
│   └── reset_password.py      # Password reset
├── webapp/                    # Web management portal (app.py, static/)
├── images/
└── people.example.json        # Template for people.json, no real data
```

`gui.py`, `gui_ctk.py`, `recognize.py`, `capture_images.py` and `train_model.py` belong to the previous version and are kept for reference. Do not run them together with the attendance screen, because only one program can use the webcam at a time.

## Limitations

- The system cannot yet tell a real person from a photo.
- The 0.40 threshold was chosen from data of 2 people and must be rechecked as more people are registered.
- The portal uses HTTP and is only suitable for a trusted local network.

## Privacy

Face photos, feature vectors, attendance history and test photos are personal data. They are excluded from Git through `.gitignore` and should not be published. Consent is required before collecting anyone's photos.
