from contextlib import asynccontextmanager
import glob
import io
import os
import sys
import threading
from typing import List, Optional
import uuid

import cv2
import numpy as np
import pandas as pd
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# Ensure the project root is on sys.path so `backend.*` and `cv.*` imports work from any launch method
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cv.attendance import class_list_path, load_class_list
from backend.database import (
    assign_unmatched_sighting,
    create_course,
    decide_attendance_review,
    delete_course,
    delete_lecture,
    delete_student_from_db,
    export_lecture_csv_bytes,
    export_semester_matrix_bytes,
    get_course,
    get_lecture_detail,
    get_overview_data,
    get_student_analytics,
    get_student_appearances,
    get_unmatched_grouping_context,
    import_existing_csvs_if_empty,
    init_db,
    list_courses,
    list_lectures,
    list_pending_reviews,
    rename_course,
    rename_lecture,
    reorder_courses,
    resolve_unmatched_sighting,
    save_scan_to_db,
    set_record_manual_status,
    set_record_notes,
    update_student_name_in_db,
)
from cv.face_profiles import (
    Profiles_dir,
    delete_face_sample,
    delete_student_profile_folder,
    detect_live_faces,
    load_face_models,
    load_student_profiles,
    match_face_to_profile,
    save_face_to_profile,
    save_manual_anchor,
    save_manual_sample,
    set_anchor_sample,
)
from cv.main import process_video

VIDEOS_DIR = "input/videos"
OUTPUT_DIR = "output"
REVIEW_DIR = os.path.join(OUTPUT_DIR, "review_frames")
WEB_DIR = "web"

# ---------------------------------------------------------------------------
# 1. Model Caching & Background Job State
# ---------------------------------------------------------------------------
# Thread-safe model cache and background scan job + cancellation tracker
_model_lock = threading.Lock()
_cached_models = None
_jobs_lock = threading.Lock()
_scan_jobs = {}
_scan_cancel_events = {}


def get_models():
    """Load YuNet and SFace models once lazily and reuse them across requests."""
    global _cached_models
    if _cached_models is None:
        with _model_lock:
            if _cached_models is None:
                _cached_models = load_face_models()
    return _cached_models


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize SQLite tables, folders, and seed existing CSV reports on startup."""
    os.makedirs(VIDEOS_DIR, exist_ok=True)
    os.makedirs(Profiles_dir, exist_ok=True)
    os.makedirs(REVIEW_DIR, exist_ok=True)
    init_db()
    import_existing_csvs_if_empty(OUTPUT_DIR)
    yield


app = FastAPI(title="Face_Id Multi-Lecture Attendance Hub", lifespan=lifespan)

# Serve custom web assets and local face/review images
os.makedirs(WEB_DIR, exist_ok=True)
os.makedirs(Profiles_dir, exist_ok=True)
os.makedirs(REVIEW_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
app.mount("/media/faces", StaticFiles(directory=Profiles_dir), name="media_faces")
app.mount("/media/review", StaticFiles(directory=REVIEW_DIR), name="media_review")
app.mount("/media/videos", StaticFiles(directory=VIDEOS_DIR), name="media_videos")


# ---------------------------------------------------------------------------
# 2. Request Body Schemas
# ---------------------------------------------------------------------------
class ScanRequest(BaseModel):
    video_name: str
    sample_fps: int = 1
    title: str = ""
    course_id: Optional[int] = None


class CreateCourseRequest(BaseModel):
    name: str


class ReorderCoursesRequest(BaseModel):
    course_ids: List[int]


class ReviewDecisionRequest(BaseModel):
    decision: str


class AnchorSelectRequest(BaseModel):
    filename: str


class RenameLectureRequest(BaseModel):
    title: str


class ManualStatusRequest(BaseModel):
    status: str


class UpdateRecordNotesRequest(BaseModel):
    notes: str


class AssignSightingRequest(BaseModel):
    student_number: str


class CreateStudentRequest(BaseModel):
    student_number: str
    student_name: str


class UpdateStudentRequest(BaseModel):
    student_name: str


# ---------------------------------------------------------------------------
# 3. Per-Course Roster Helpers
# ---------------------------------------------------------------------------
def _load_students_for_course(course_id: Optional[int] = None):
    """Resolve the course's class_list Excel path and load its student dictionary."""
    course = get_course(course_id)
    target_path = course["class_list_file"] if course and course.get("class_list_file") else class_list_path
    if not os.path.exists(target_path):
        return {}, target_path
    return load_class_list(target_path), target_path


def _save_students_for_course(students_dict, target_path):
    """Write a {student_number: student_name} dict to target_path as a text-formatted Excel sheet."""
    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    rows = [
        {"Student number": str(sid), "Student name": str(name)}
        for sid, name in sorted(students_dict.items())
    ]
    df = pd.DataFrame(rows, columns=["Student number", "Student name"])
    with pd.ExcelWriter(target_path, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Class list")
        ws = writer.sheets["Class list"]
        for row_idx in range(2, len(df) + 2):
            ws.cell(row=row_idx, column=1).number_format = "@"


# ---------------------------------------------------------------------------
# 4. Dashboard & Course Routes
# ---------------------------------------------------------------------------
@app.get("/")
def serve_index():
    """Serve the Concept 5 Multi-Lecture Attendance Hub single-page UI."""
    return FileResponse(os.path.join(WEB_DIR, "index.html"))


@app.get("/api/courses")
def api_list_courses():
    """List all modules/classes in their custom sidebar order."""
    return {"courses": list_courses()}


@app.post("/api/courses")
def api_create_course(req: CreateCourseRequest):
    """Add a new module/class to the sidebar."""
    created = create_course(req.name)
    if not created:
        raise HTTPException(status_code=400, detail="Class name cannot be empty.")
    return created


@app.patch("/api/courses/{course_id}")
def api_rename_course(course_id: int, req: CreateCourseRequest):
    """Rename an existing module/class in the sidebar."""
    updated = rename_course(course_id, req.name)
    if not updated:
        raise HTTPException(status_code=404, detail="Class not found or invalid name.")
    return updated


@app.delete("/api/courses/{course_id}")
def api_delete_course(course_id: int):
    """Delete a module/class and its scanned lectures."""
    ok, msg = delete_course(course_id)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"deleted": True, "course_id": course_id}


@app.post("/api/courses/reorder")
def api_reorder_courses(req: ReorderCoursesRequest):
    """Save the dragged sidebar order of modules/classes."""
    return {"courses": reorder_courses(req.course_ids)}


@app.get("/api/overview")
def api_overview(course_id: Optional[int] = None):
    """Return KPIs, weekly trend data, student face preview, and recent lectures."""
    students, _ = _load_students_for_course(course_id)
    return get_overview_data(students, profiles_dir=Profiles_dir, course_id=course_id)


@app.get("/api/videos")
def api_videos():
    """List available .mp4 video files in input/videos/."""
    os.makedirs(VIDEOS_DIR, exist_ok=True)
    paths = sorted(glob.glob(os.path.join(VIDEOS_DIR, "*.mp4")))
    videos = [
        {
            "name": os.path.basename(p),
            "size_mb": round(os.path.getsize(p) / (1024 * 1024), 2),
        }
        for p in paths
    ]
    return {"videos": videos}


@app.post("/api/videos/upload")
async def api_upload_video(file: UploadFile = File(...)):
    """Save an uploaded .mp4 lecture video into input/videos/."""
    safe_name = os.path.basename(file.filename or "")
    if not safe_name.lower().endswith(".mp4"):
        raise HTTPException(status_code=400, detail="Only .mp4 video files are supported.")

    os.makedirs(VIDEOS_DIR, exist_ok=True)
    dest_path = os.path.join(VIDEOS_DIR, safe_name)
    content = await file.read()
    with open(dest_path, "wb") as out:
        out.write(content)

    return {
        "name": safe_name,
        "size_mb": round(len(content) / (1024 * 1024), 2),
    }


# ---------------------------------------------------------------------------
# 5. Background Video Scan & Cancellation
# ---------------------------------------------------------------------------
def _run_scan_job(job_id, video_path, sample_fps, title, course_id, cancel_event):
    """Background worker that runs process_video(), updates progress, and saves to SQLite."""
    def on_progress(current_frame, total_frames, message):
        if cancel_event.is_set():
            return
        pct = min(99, int((current_frame / total_frames) * 100)) if total_frames > 0 else 0
        with _jobs_lock:
            _scan_jobs[job_id]["progress"] = pct
            _scan_jobs[job_id]["message"] = message

    try:
        detector, recognizer = get_models()
        profiles = load_student_profiles(detector, recognizer, profiles_dir=Profiles_dir)
        students, _ = _load_students_for_course(course_id)
        # Keep face matching strictly scoped to students enrolled in the active class (even when roster is empty)
        profiles = {sid: embs for sid, embs in profiles.items() if sid in students}
        summary = process_video(
            video_path,
            detector=detector,
            recognizer=recognizer,
            profiles=profiles,
            students=students,
            sample_fps=sample_fps,
            on_progress=on_progress,
            output_dir=OUTPUT_DIR,
            cancel_event=cancel_event,
        )
        if cancel_event.is_set() or summary.get("cancelled"):
            with _jobs_lock:
                _scan_jobs[job_id]["status"] = "cancelled"
                _scan_jobs[job_id]["message"] = "Scan cancelled by user."
            return
        if summary.get("error"):
            with _jobs_lock:
                _scan_jobs[job_id]["status"] = "failed"
                _scan_jobs[job_id]["message"] = summary["error"]
            return

        if summary.get("auto_discovered_students"):
            current_students, target_path = _load_students_for_course(course_id)
            changed = False
            for sid, sname in summary["auto_discovered_students"].items():
                if sid not in current_students:
                    current_students[sid] = sname
                    changed = True
            if changed:
                _save_students_for_course(current_students, target_path)

        lecture_id = save_scan_to_db(summary, title=title, course_id=course_id)
        with _jobs_lock:
            _scan_jobs[job_id]["status"] = "completed"
            _scan_jobs[job_id]["progress"] = 100
            _scan_jobs[job_id]["message"] = "Scan complete."
            _scan_jobs[job_id]["lecture_id"] = lecture_id
    except Exception as exc:
        with _jobs_lock:
            _scan_jobs[job_id]["status"] = "failed"
            _scan_jobs[job_id]["message"] = str(exc)
    finally:
        with _jobs_lock:
            _scan_cancel_events.pop(job_id, None)


@app.post("/api/scan")
def api_start_scan(req: ScanRequest):
    """Start a background video attendance scan and return a job_id for progress polling."""
    safe_name = os.path.basename(req.video_name)
    video_path = os.path.join(VIDEOS_DIR, safe_name)
    if not os.path.exists(video_path):
        raise HTTPException(status_code=404, detail=f"Video not found: {safe_name}")

    sample_fps = max(1, min(3, int(req.sample_fps)))
    job_id = str(uuid.uuid4())
    cancel_event = threading.Event()
    with _jobs_lock:
        _scan_jobs[job_id] = {
            "job_id": job_id,
            "status": "running",
            "progress": 0,
            "message": f"Starting scan of {safe_name}...",
            "lecture_id": None,
        }
        _scan_cancel_events[job_id] = cancel_event

    worker = threading.Thread(
        target=_run_scan_job,
        args=(job_id, video_path, sample_fps, req.title, req.course_id, cancel_event),
        daemon=True,
    )
    worker.start()
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def api_job_status(job_id: str):
    """Return live progress and completion status for a background scan job."""
    with _jobs_lock:
        job = _scan_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Scan job not found.")
    return job


@app.post("/api/jobs/{job_id}/cancel")
def api_cancel_job(job_id: str):
    """Request cancellation of an in-progress background scan job."""
    with _jobs_lock:
        job = _scan_jobs.get(job_id)
        ev = _scan_cancel_events.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Scan job not found.")
        if ev is not None:
            ev.set()
        if job["status"] == "running":
            job["message"] = "Cancelling scan..."
    return {"cancelling": True, "job_id": job_id}


# ---------------------------------------------------------------------------
# 6. Lecture & Export Routes
# ---------------------------------------------------------------------------
@app.get("/api/lectures")
def api_lectures(course_id: Optional[int] = None):
    """List all scanned lectures from SQLite (optionally filtered by course_id)."""
    return {"lectures": list_lectures(course_id=course_id)}


@app.get("/api/lectures/{lecture_id}")
def api_lecture_detail(lecture_id: int):
    """Return attendance rows and unmatched sightings for one lecture."""
    detail = get_lecture_detail(lecture_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Lecture not found.")
    return detail


@app.get("/api/lectures/{lecture_id}/export")
def api_export_lecture(lecture_id: int):
    """Download an updated attendance CSV reflecting any manual review approvals."""
    csv_bytes, filename = export_lecture_csv_bytes(lecture_id)
    if csv_bytes is None:
        raise HTTPException(status_code=404, detail="Lecture not found.")
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.patch("/api/lectures/{lecture_id}")
def api_rename_lecture(lecture_id: int, req: RenameLectureRequest):
    """Rename a scanned lecture title."""
    updated = rename_lecture(lecture_id, req.title)
    if not updated:
        raise HTTPException(status_code=404, detail="Lecture not found or invalid title.")
    return updated


@app.delete("/api/lectures/{lecture_id}")
def api_delete_lecture(lecture_id: int):
    """Delete a scanned lecture and its attendance records."""
    if not delete_lecture(lecture_id):
        raise HTTPException(status_code=404, detail="Lecture not found.")
    return {"deleted": True, "lecture_id": lecture_id}


@app.post("/api/lectures/{lecture_id}/records/{record_id}/status")
def api_override_record_status(lecture_id: int, record_id: int, req: ManualStatusRequest):
    """Manually set a student's status for a lecture to Attended (Manual), Excused, Absent (Manual), or Not detected."""
    updated = set_record_manual_status(record_id, req.status)
    if not updated or updated["lecture_id"] != lecture_id:
        raise HTTPException(status_code=400, detail="Invalid record or status.")
    return updated


@app.patch("/api/lectures/{lecture_id}/records/{record_id}/notes")
def api_update_record_notes(lecture_id: int, record_id: int, req: UpdateRecordNotesRequest):
    """Update the free-text notes on a lecture AttendanceRecord."""
    updated = set_record_notes(record_id, req.notes)
    if not updated or updated["lecture_id"] != lecture_id:
        raise HTTPException(status_code=404, detail="Attendance record not found.")
    return updated


@app.get("/api/export/semester")
def api_export_semester(fmt: str = "csv", course_id: Optional[int] = None):
    """Export the full-semester attendance matrix across all scanned lectures."""
    if fmt not in ("csv", "xlsx"):
        raise HTTPException(status_code=400, detail="Format must be 'csv' or 'xlsx'.")
    students, _ = _load_students_for_course(course_id)
    content, filename, media_type = export_semester_matrix_bytes(students, fmt=fmt, course_id=course_id)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/class-list/upload")
async def api_upload_class_list(file: UploadFile = File(...), course_id: Optional[int] = None):
    """Upload a new .xlsx or .csv class list and save it for the selected course."""
    safe_name = os.path.basename(file.filename or "").lower()
    if not safe_name.endswith((".xlsx", ".csv")):
        raise HTTPException(status_code=400, detail="Please upload an .xlsx or .csv file.")

    raw_bytes = await file.read()
    try:
        if safe_name.endswith(".csv"):
            df = pd.read_csv(io.BytesIO(raw_bytes), dtype=str, keep_default_na=False)
        else:
            df = pd.read_excel(io.BytesIO(raw_bytes), engine="openpyxl", dtype=str, keep_default_na=False)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not read file: {exc}")

    col_map = {str(c).strip().lower(): c for c in df.columns}
    if "student number" not in col_map or "student name" not in col_map:
        raise HTTPException(
            status_code=400,
            detail="File must contain 'Student number' and 'Student name' columns.",
        )

    num_col = col_map["student number"]
    name_col = col_map["student name"]
    clean_rows = []
    for _, row in df.iterrows():
        s_num = str(row[num_col]).strip()
        s_name = str(row[name_col]).strip()
        if s_num:
            clean_rows.append({"Student number": s_num, "Student name": s_name})

    if not clean_rows:
        raise HTTPException(status_code=400, detail="No valid student rows found in uploaded file.")

    _, target_path = _load_students_for_course(course_id)
    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    clean_df = pd.DataFrame(clean_rows, columns=["Student number", "Student name"])
    with pd.ExcelWriter(target_path, engine="openpyxl") as writer:
        clean_df.to_excel(writer, index=False, sheet_name="Class list")
        ws = writer.sheets["Class list"]
        for row_idx in range(2, len(clean_df) + 2):
            ws.cell(row=row_idx, column=1).number_format = "@"

    return {"saved": True, "student_count": len(clean_df)}


@app.get("/api/class-list/template")
def api_class_list_template():
    """Download a sample .xlsx class list template showing the expected columns."""
    sample_df = pd.DataFrame([
        {"Student number": "10203040", "Student name": "Maya Chen"},
        {"Student number": "20304050", "Student name": "Liam O'Connor"},
    ])
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        sample_df.to_excel(writer, index=False, sheet_name="Class list")
        ws = writer.sheets["Class list"]
        for row_idx in range(2, len(sample_df) + 2):
            ws.cell(row=row_idx, column=1).number_format = "@"
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="class_list_template.xlsx"'},
    )


# ---------------------------------------------------------------------------
# 7. Student CRUD & Class List Upload Routes
# ---------------------------------------------------------------------------
@app.get("/api/students")
def api_students(course_id: Optional[int] = None):
    """Return per-student semester attendance rates and saved face thumbnails."""
    students, _ = _load_students_for_course(course_id)
    return {"students": get_student_analytics(students, profiles_dir=Profiles_dir, course_id=course_id)}


@app.post("/api/students")
def api_create_student(req: CreateStudentRequest, course_id: Optional[int] = None):
    """Add a new student directly to the active class roster Excel file."""
    student_number = str(req.student_number or "").strip()
    student_name = str(req.student_name or "").strip()
    if not student_number or any(sep in student_number for sep in ("/", "\\", "..")):
        raise HTTPException(status_code=400, detail="Enter a valid student number.")
    if not student_name:
        raise HTTPException(status_code=400, detail="Enter a student name.")

    students, target_path = _load_students_for_course(course_id)
    if student_number in students:
        raise HTTPException(status_code=409, detail=f"Student {student_number} is already in this class.")

    students[student_number] = student_name
    _save_students_for_course(students, target_path)
    update_student_name_in_db(student_number, student_name, course_id=course_id)
    return {
        "saved": True,
        "student_number": student_number,
        "student_name": student_name,
        "student_count": len(students),
    }


@app.patch("/api/students/{student_number}")
def api_update_student(student_number: str, req: UpdateStudentRequest, course_id: Optional[int] = None):
    """Rename a student in the active class roster Excel file and SQLite records."""
    clean_num = str(student_number or "").strip()
    clean_name = str(req.student_name or "").strip()
    if not clean_num or any(sep in clean_num for sep in ("/", "\\", "..")):
        raise HTTPException(status_code=400, detail="Invalid student number.")
    if not clean_name:
        raise HTTPException(status_code=400, detail="Enter a student name.")

    students, target_path = _load_students_for_course(course_id)
    students[clean_num] = clean_name
    _save_students_for_course(students, target_path)
    updated_rows = update_student_name_in_db(clean_num, clean_name, course_id=course_id)
    return {
        "updated": True,
        "student_number": clean_num,
        "student_name": clean_name,
        "updated_db_rows": updated_rows,
    }


@app.get("/api/students/{student_number}/appearances")
def api_student_appearances(student_number: str, course_id: Optional[int] = None):
    """Return every scanned video and timestamp where student_number was detected."""
    return get_student_appearances(student_number, course_id=course_id)


# ---------------------------------------------------------------------------
# 8. Review Queue & Face-Similarity Auto-Grouping
# ---------------------------------------------------------------------------
@app.get("/api/reviews")
def api_reviews(course_id: Optional[int] = None):
    """Return all pending attendance reviews and unresolved unmatched sightings."""
    return list_pending_reviews(course_id=course_id)


@app.post("/api/reviews/attendance/{record_id}")
def api_decide_review(record_id: int, req: ReviewDecisionRequest):
    """Approve or Reject a flagged AttendanceRecord."""
    if req.decision not in ("Approved", "Rejected"):
        raise HTTPException(status_code=400, detail="Decision must be 'Approved' or 'Rejected'.")
    updated = decide_attendance_review(record_id, req.decision)
    if not updated:
        raise HTTPException(status_code=404, detail="Attendance record not found.")
    return updated


@app.post("/api/reviews/unmatched/{sighting_id}")
def api_resolve_unmatched(sighting_id: int):
    """Dismiss an unmatched sighting from the pending review queue."""
    updated = resolve_unmatched_sighting(sighting_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Sighting not found.")
    return updated


# Stricter threshold for Review Queue bulk-assigning so similar-looking strangers are not merged
REVIEW_GROUP_MIN_SCORE = 0.55


def _has_conflicting_ocr(target_student_number, other_ocr):
    """Return True when two sightings have distinct student IDs (allowing 1-digit OCR typos)."""
    target = str(target_student_number or "").strip()
    other = str(other_ocr or "").strip()
    if not target or not other:
        return False
    if len(target) == len(other):
        diffs = sum(1 for a, b in zip(target, other) if a != b)
        return diffs > 1
    return other != target


def _extract_largest_face(image_path, detector, recognizer):
    """Detect faces in a saved review snapshot and return the largest face dict, or None."""
    if not image_path or not os.path.exists(image_path):
        return None
    img = cv2.imread(image_path)
    if img is None:
        return None
    faces = detect_live_faces(img, detector, recognizer, min_size=30)
    if not faces:
        return None
    return max(faces, key=lambda f: f["bbox"][2] * f["bbox"][3])


@app.post("/api/reviews/unmatched/{sighting_id}/assign")
def api_assign_unmatched(sighting_id: int, req: AssignSightingRequest, course_id: Optional[int] = None):
    """Assign an unmatched sighting (and any similar unresolved faces) to a student and update their top-5 Face DB."""
    ctx = get_unmatched_grouping_context(sighting_id)
    if not ctx:
        raise HTTPException(status_code=404, detail="Sighting not found.")

    effective_course_id = course_id if course_id is not None else ctx["course_id"]
    students, _ = _load_students_for_course(effective_course_id)
    student_name = students.get(req.student_number, "Unlisted")

    primary_res = assign_unmatched_sighting(sighting_id, req.student_number, student_name)
    if not primary_res:
        raise HTTPException(status_code=404, detail="Sighting not found.")

    detector, recognizer = get_models()
    profiles = load_student_profiles(detector, recognizer, profiles_dir=Profiles_dir)
    ref_face = _extract_largest_face(ctx["sighting"].get("review_frame", ""), detector, recognizer)

    auto_assigned_count = 0
    samples_saved = 0
    if ref_face is not None:
        if save_face_to_profile(
            req.student_number,
            ref_face,
            profiles,
            profiles_dir=Profiles_dir,
            recognizer=recognizer,
        ):
            samples_saved += 1

        ref_embeddings = [ref_face["embedding"]] + list(profiles.get(req.student_number, []))
        for other in ctx["other_unresolved"]:
            if _has_conflicting_ocr(req.student_number, other.get("unmatched_ocr", "")):
                continue
            other_face = _extract_largest_face(other.get("review_frame", ""), detector, recognizer)
            if other_face is None:
                continue
            _, score = match_face_to_profile(other_face["embedding"], ref_embeddings, recognizer)
            if score < REVIEW_GROUP_MIN_SCORE:
                continue
            assign_unmatched_sighting(other["id"], req.student_number, student_name)
            auto_assigned_count += 1
            if save_face_to_profile(
                req.student_number,
                other_face,
                profiles,
                profiles_dir=Profiles_dir,
                recognizer=recognizer,
                match_score=score,
            ):
                samples_saved += 1

    return {
        **primary_res,
        "student_name": student_name,
        "auto_assigned_count": auto_assigned_count,
        "total_assigned": 1 + auto_assigned_count,
        "samples_saved": samples_saved,
    }


# ---------------------------------------------------------------------------
# 9. Face DB Sample & Anchor Upload Routes
# ---------------------------------------------------------------------------
def _decode_uploaded_image(raw_bytes, filename):
    """Validate extension and decode an uploaded .jpg/.jpeg/.png image into BGR."""
    safe_name = os.path.basename(filename or "").lower()
    if not safe_name.endswith((".jpg", ".jpeg", ".png")):
        raise HTTPException(status_code=400, detail="Only .jpg, .jpeg, or .png images are supported.")
    arr = np.frombuffer(raw_bytes, dtype=np.uint8)
    image_bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if image_bgr is None:
        raise HTTPException(status_code=400, detail="Could not decode uploaded image.")
    return image_bgr


@app.post("/api/students/{student_number}/anchor")
async def api_upload_student_anchor(student_number: str, file: UploadFile = File(...)):
    """Upload a high-quality student photo to set and lock Slot 1 (sample_1.jpg)."""
    image_bgr = _decode_uploaded_image(await file.read(), file.filename)
    detector, recognizer = get_models()
    try:
        return save_manual_anchor(
            student_number, image_bgr, detector, recognizer, profiles_dir=Profiles_dir
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/students/{student_number}/samples/upload")
async def api_upload_student_sample(student_number: str, file: UploadFile = File(...)):
    """Upload a student photo into the next available slot (without overwriting Anchor)."""
    image_bgr = _decode_uploaded_image(await file.read(), file.filename)
    detector, recognizer = get_models()
    try:
        return save_manual_sample(
            student_number, image_bgr, detector, recognizer, profiles_dir=Profiles_dir
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/students/{student_number}/anchor/select")
def api_select_student_anchor(student_number: str, req: AnchorSelectRequest):
    """Promote an existing sample to Slot 1 and lock it as the lecturer-chosen Anchor."""
    try:
        return set_anchor_sample(student_number, req.filename, profiles_dir=Profiles_dir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.delete("/api/students/{student_number}/samples/{filename}")
def api_delete_student_sample(student_number: str, filename: str):
    """Delete one saved face sample image from a student's face folder."""
    try:
        removed = delete_face_sample(student_number, filename, profiles_dir=Profiles_dir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not removed:
        raise HTTPException(status_code=404, detail="Face sample not found.")
    return {"deleted": True, "student_number": student_number, "filename": filename}


@app.delete("/api/students/{student_number}")
def api_delete_student(student_number: str, course_id: Optional[int] = None):
    """Delete a student's face folder, attendance records, and active class roster entry."""
    try:
        folder_deleted = delete_student_profile_folder(student_number, profiles_dir=Profiles_dir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    records_deleted = delete_student_from_db(student_number)
    students, target_path = _load_students_for_course(course_id)
    roster_removed = False
    if student_number in students:
        del students[student_number]
        _save_students_for_course(students, target_path)
        roster_removed = True
    return {
        "deleted": True,
        "student_number": student_number,
        "folder_deleted": folder_deleted,
        "records_deleted": records_deleted,
        "roster_removed": roster_removed,
    }
