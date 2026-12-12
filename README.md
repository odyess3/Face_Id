# Face_Id Hub: Lecture Attendance Automation

Face_Id Hub is a local web app for automating university lecture attendance from doorway `.mp4` video footage. It combines on device face recognition (OpenCV Zoo `YuNet` and `SFace`) with student ID card OCR (`Tesseract`) inside a dark mode FastAPI and SQLite dashboard.

![Face_Id Hub Live Detection Log](docs/hub_preview.png)

## Key Features

* **Multi Class Sidebar:** Create, double click to rename, drag to reorder, or delete separate classes and modules. Each class keeps its own roster, scanned lectures, and stats.
* **Top 5 Face Database:** Enrolls students automatically when their face and ID card appear together, ranks up to 5 face crops per student by sharpness and confidence, protects Slot 1 as the Anchor, and lets you upload photos or drag any photo left to set it as the Anchor.
* **Split Screen Live Detection Log:** Watch lecture footage alongside a synced detection log, filter by student or event type, click any timestamp to jump to that moment, and double click **Status** or **Notes** to edit inline.
* **Review Queue:** Approve or reject flagged mismatches, assign unmatched sightings (with automatic face similarity grouping and a conflicting ID guard), or jump directly to **+ Add Student** if someone is not on the roster yet.
* **In App Roster and Excel/CSV Support:** Add or rename students directly in the UI, or upload and export `.xlsx` and `.csv` class lists and full semester attendance tables.
* **Local First:** Runs locally using SQLite and ONNX models with no external video uploads.

## Project Structure

```text
Face_Id/
├── backend/
│   ├── __init__.py
│   ├── server.py          # FastAPI API routes, media serving, background scan jobs
│   └── database.py        # SQLAlchemy models, SQLite persistence, CSV/Excel exports
├── cv/
│   ├── __init__.py
│   ├── card_ocr.py        # Tesseract OCR and contrast/upscale preprocessing fallback
│   ├── face_profiles.py   # YuNet detection, SFace matching, top 5 quality Face DB
│   ├── video_pipeline.py  # Frame sampling, face first gating, sequential pairing
│   ├── attendance.py      # Class list Excel loader and CSV report writer
│   └── main.py            # Standalone CLI runner
├── web/
│   ├── index.html         # Single page Hub layout
│   ├── styles.css         # Dark mode styling and responsive split screen layout
│   └── app.js             # Interactive UI, live transcript sync, inline editors
├── docs/
│   └── hub_preview.png    # Hub UI preview screenshot
├── requirements.txt       # Pinned Python dependencies
└── .gitignore             # Excludes private student data, videos, models, and DBs
```

Local runtime folders (ignored by Git):
* `models/`: OpenCV Zoo ONNX models (`face_detection_yunet_2026may.onnx`, `face_recognition_sface_2021dec.onnx`)
* `input/videos/`: Recorded `.mp4` lecture clips
* `input/students/`: Class list `.xlsx` files
* `output/`: Saved face crops (`output/faces/`), review snapshots (`output/review_frames/`), and CSVs
* `data/`: Local SQLite database (`data/face_id.db`)

## Quick Start

### 1. Prerequisites
* Python 3.11+
* Tesseract OCR installed on your system:
  * Windows: install to `C:\Program Files\Tesseract-OCR\tesseract.exe`
  * Linux / macOS: `tesseract` available on `PATH` (for example `sudo apt install tesseract-ocr`)
* OpenCV Zoo ONNX models placed in `models/`:
  * `models/face_detection_yunet_2026may.onnx`
  * `models/face_recognition_sface_2021dec.onnx`

### 2. Install Dependencies
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Run the Web Hub
```powershell
.\.venv\Scripts\uvicorn.exe backend.server:app --reload
```
Open `http://localhost:8000` in your browser.

If you want to run the CLI scanner directly without the web UI:
```powershell
.\.venv\Scripts\python.exe cv/main.py
```

## How to Use

1. **Set up your class and students:** Pick or **+ Add** a class in the left sidebar, then open **Students & Face DB** to add students with **+ Add Student** or upload an `.xlsx` or `.csv` class list (`Student number` and `Student name` columns).
2. **Scan a lecture video:** Go to **Scan Lecture**, choose or upload an `.mp4`, pick `1` to `3 FPS` (`1 FPS` is fastest for long clips), and click **Run Attendance Scan**. You can click **Cancel Scan** anytime if you started the wrong clip.
3. **Inspect and verify:** In **Lectures**, play the video alongside the synced **Live Detection Log**, double click any **Status** to override (`Attended`, `Excused`, `Absent`, `Not attended`), or double click **Notes** to open a resizable notepad. Check **Review Queue** for any unmatched sightings or mismatches.
4. **Export:** Download per lecture CSVs or full semester **Semester CSV / Excel** tables from **Overview** or **Lectures**.

## Google Ecosystem and Test Data

* **Google Flow (Synthetic Test Data):** Lecture doorway test clips, synthetic student faces, and readable student ID cards are generated with Google Flow. This allows end to end testing of enrollment, face matching, OCR, and edge cases without using real student biometric data.
* **Google Antigravity (Agent Orchestration):** Used during development to coordinate specialized agents across different parts of the project, including UI design concepts, backend and CV refactoring, edge case debugging, and verification checks.
* **Google Cloud (Planned Deployment Target):** The Hub currently runs locally using SQLite and on device ONNX models. Its stateless FastAPI backend and configurable `DATABASE_URL` are structured to containerize with Docker and connect to Google Cloud (such as Cloud Run, Cloud Storage for video and media assets, and Cloud SQL for PostgreSQL) in the next phase.

## Tech Stack

* **Backend:** Python, FastAPI, Uvicorn, SQLAlchemy, SQLite
* **Computer Vision and OCR:** OpenCV (`YuNet` and `SFace` ONNX), Tesseract OCR (`pytesseract`), NumPy
* **Data and Exports:** Pandas, OpenPyXL
* **Frontend:** Vanilla HTML5, CSS3, JavaScript (no build step required)
