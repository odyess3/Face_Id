from datetime import datetime, timezone
import glob
import io
import os

import pandas as pd
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, create_engine, text
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

from cv.face_profiles import get_student_profile_metadata

# ---------------------------------------------------------------------------
# 1. Database Connection & ORM Models
# ---------------------------------------------------------------------------
# Default to a single local SQLite file; can be switched to PostgreSQL in Docker via DATABASE_URL
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///data/face_id.db")

_connect_args = {}
if DATABASE_URL.startswith("sqlite"):
    os.makedirs("data", exist_ok=True)
    # Allow FastAPI worker threads to share the SQLite connection safely
    _connect_args = {"check_same_thread": False}

engine = create_engine(DATABASE_URL, connect_args=_connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class Course(Base):
    """Represents a module or class (e.g. CS301) with its own roster and lectures."""

    __tablename__ = "courses"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    sort_order = Column(Integer, default=0)
    class_list_file = Column(String, default="input/students/class_list.xlsx")

    # Deleting a course automatically deletes its lectures (and their child rows)
    lectures = relationship("Lecture", back_populates="course", cascade="all, delete-orphan")


class Lecture(Base):
    """Represents one scanned lecture video session."""

    __tablename__ = "lectures"

    id = Column(Integer, primary_key=True, index=True)
    course_id = Column(Integer, ForeignKey("courses.id"), nullable=True, index=True)
    title = Column(String, nullable=False)
    video_name = Column(String, nullable=False)
    scanned_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    fps = Column(Float, default=0.0)
    total_frames = Column(Integer, default=0)
    sampled_frames = Column(Integer, default=0)
    frames_with_faces = Column(Integer, default=0)
    ocr_runs = Column(Integer, default=0)
    attended_count = Column(Integer, default=0)
    review_count = Column(Integer, default=0)
    not_detected_count = Column(Integer, default=0)
    attendance_csv = Column(String, default="")
    unmatched_csv = Column(String, default="")

    course = relationship("Course", back_populates="lectures")
    records = relationship("AttendanceRecord", back_populates="lecture", cascade="all, delete-orphan")
    unmatched_sightings = relationship(
        "UnmatchedSighting", back_populates="lecture", cascade="all, delete-orphan"
    )
    detection_events = relationship(
        "DetectionEvent", back_populates="lecture", cascade="all, delete-orphan"
    )


class DetectionEvent(Base):
    """One timestamped student detection inside a scanned lecture video."""

    __tablename__ = "detection_events"

    id = Column(Integer, primary_key=True, index=True)
    lecture_id = Column(Integer, ForeignKey("lectures.id"), nullable=False, index=True)
    student_number = Column(String, nullable=False, index=True)
    student_name = Column(String, default="")
    seconds = Column(Integer, default=0)
    timestamp = Column(String, default="00:00")
    event_type = Column(String, default="")
    score = Column(String, default="")

    lecture = relationship("Lecture", back_populates="detection_events")


class AttendanceRecord(Base):
    """One student's attendance outcome for a single scanned lecture."""

    __tablename__ = "attendance_records"

    id = Column(Integer, primary_key=True, index=True)
    lecture_id = Column(Integer, ForeignKey("lectures.id"), nullable=False, index=True)
    student_number = Column(String, nullable=False, index=True)
    student_name = Column(String, nullable=False)
    status = Column(String, nullable=False)
    first_card_time = Column(String, default="")
    first_face_time = Column(String, default="")
    best_score = Column(String, default="")
    notes = Column(String, default="")
    review_frame = Column(String, default="")
    reviewed = Column(Boolean, default=False)
    review_decision = Column(String, default="")

    lecture = relationship("Lecture", back_populates="records")


class UnmatchedSighting(Base):
    """A flagged frame where a live face or unlisted OCR number could not be linked."""

    __tablename__ = "unmatched_sightings"

    id = Column(Integer, primary_key=True, index=True)
    lecture_id = Column(Integer, ForeignKey("lectures.id"), nullable=False, index=True)
    timestamp = Column(String, default="")
    frame = Column(Integer, default=0)
    live_faces = Column(Integer, default=0)
    unmatched_ocr = Column(String, default="")
    reason = Column(String, default="")
    review_frame = Column(String, default="")
    resolved = Column(Boolean, default=False)

    lecture = relationship("Lecture", back_populates="unmatched_sightings")


# ---------------------------------------------------------------------------
# 2. Initialization & Course CRUD
# ---------------------------------------------------------------------------
def init_db():
    """Create database tables, run safe SQLite migrations, and ensure a default Course exists."""
    Base.metadata.create_all(bind=engine)
    if DATABASE_URL.startswith("sqlite"):
        # Safely add course_id to existing SQLite databases created before multi-class support
        with engine.begin() as conn:
            cols = [row[1] for row in conn.execute(text("PRAGMA table_info(lectures)")).fetchall()]
            if "course_id" not in cols:
                conn.execute(text("ALTER TABLE lectures ADD COLUMN course_id INTEGER"))

    db = SessionLocal()
    try:
        default_course = db.query(Course).order_by(Course.sort_order.asc(), Course.id.asc()).first()
        if not default_course:
            default_course = Course(
                name="Maynooth FYP • Local CV",
                sort_order=0,
                class_list_file="input/students/class_list.xlsx",
            )
            db.add(default_course)
            db.flush()

        # Attach any legacy lectures without a course_id to the default course
        db.query(Lecture).filter(Lecture.course_id.is_(None)).update(
            {Lecture.course_id: default_course.id},
            synchronize_session=False,
        )
        db.commit()
    finally:
        db.close()


def _course_to_dict(course):
    """Serialize a Course row to a JSON-friendly dictionary."""
    return {
        "id": course.id,
        "name": course.name,
        "sort_order": course.sort_order,
        "class_list_file": course.class_list_file,
    }


def list_courses():
    """Return all courses ordered by sort_order ASC, id ASC."""
    db = SessionLocal()
    try:
        rows = db.query(Course).order_by(Course.sort_order.asc(), Course.id.asc()).all()
        return [_course_to_dict(c) for c in rows]
    finally:
        db.close()


def get_course(course_id):
    """Return one Course dict by id, or the first default course if course_id is None."""
    db = SessionLocal()
    try:
        if course_id is None:
            c = db.query(Course).order_by(Course.sort_order.asc(), Course.id.asc()).first()
        else:
            c = db.query(Course).filter(Course.id == course_id).first()
        return _course_to_dict(c) if c else None
    finally:
        db.close()


def get_default_course_id():
    """Return the id of the first course."""
    c = get_course(None)
    return c["id"] if c else None


def create_course(name):
    """Create a new course/class with its own class_list Excel path."""
    cleaned = str(name or "").strip()
    if not cleaned:
        return None
    db = SessionLocal()
    try:
        max_order = db.query(Course).count()
        course = Course(name=cleaned, sort_order=max_order, class_list_file="")
        db.add(course)
        db.flush()
        course.class_list_file = f"input/students/class_list_course_{course.id}.xlsx"
        db.commit()
        db.refresh(course)
        return _course_to_dict(course)
    finally:
        db.close()


def rename_course(course_id, new_name):
    """Rename an existing course/class and return its updated dict."""
    cleaned = str(new_name or "").strip()
    if not cleaned:
        return None
    db = SessionLocal()
    try:
        course = db.query(Course).filter(Course.id == course_id).first()
        if not course:
            return None
        course.name = cleaned
        db.commit()
        db.refresh(course)
        return _course_to_dict(course)
    finally:
        db.close()


def delete_course(course_id):
    """Delete a course and its lectures, refusing to delete the last remaining course."""
    db = SessionLocal()
    try:
        if db.query(Course).count() <= 1:
            return False, "Cannot delete the last remaining class."
        course = db.query(Course).filter(Course.id == course_id).first()
        if not course:
            return False, "Class not found."
        db.delete(course)
        db.commit()
        return True, ""
    finally:
        db.close()


def reorder_courses(ordered_ids):
    """Update sort_order for courses based on the supplied list of course IDs."""
    db = SessionLocal()
    try:
        courses = {c.id: c for c in db.query(Course).all()}
        idx = 0
        for cid in ordered_ids:
            if cid in courses:
                courses[cid].sort_order = idx
                idx += 1
        for cid, c in courses.items():
            if cid not in ordered_ids:
                c.sort_order = idx
                idx += 1
        db.commit()
        return [_course_to_dict(c) for c in db.query(Course).order_by(Course.sort_order.asc(), Course.id.asc()).all()]
    finally:
        db.close()


def _review_media_url(path_value):
    """Convert a local output/review_frames/... path into a /media/review/... URL."""
    if not path_value:
        return ""
    return f"/media/review/{os.path.basename(path_value)}"


def _count_statuses(records):
    """Compute (attended, needs_review, not_detected) counts from AttendanceRecord rows."""
    attended = sum(1 for r in records if r.status.startswith("Attended"))
    review = sum(1 for r in records if r.status.startswith("Needs review"))
    not_detected = len(records) - attended - review
    return attended, review, not_detected


def _recompute_lecture_counts(db, lecture_id):
    """Refresh stored summary counts on a Lecture row after a manual review override."""
    lecture = db.query(Lecture).filter(Lecture.id == lecture_id).first()
    if not lecture:
        return
    attended, review, not_detected = _count_statuses(lecture.records)
    lecture.attended_count = attended
    lecture.review_count = review
    lecture.not_detected_count = not_detected


def _parse_mmss_to_seconds(ts):
    """Convert 'MM:SS' string into integer seconds (returns 0 on blank/invalid)."""
    if not ts or ":" not in str(ts):
        return 0
    parts = str(ts).strip().split(":")
    try:
        return int(parts[0]) * 60 + int(parts[1])
    except ValueError:
        return 0


def _detection_to_dict(ev):
    """Serialize a DetectionEvent row to a JSON-friendly dictionary."""
    return {
        "id": ev.id,
        "lecture_id": ev.lecture_id,
        "student_number": ev.student_number,
        "student_name": ev.student_name,
        "seconds": ev.seconds,
        "timestamp": ev.timestamp,
        "event_type": ev.event_type,
        "score": ev.score,
    }


def _fallback_events_from_record(rec):
    """Synthesize timeline events from first_face_time / first_card_time for legacy CSV imports."""
    out = []
    if rec.first_face_time:
        out.append({
            "student_number": rec.student_number,
            "student_name": rec.student_name,
            "seconds": _parse_mmss_to_seconds(rec.first_face_time),
            "timestamp": rec.first_face_time,
            "event_type": rec.status,
            "score": rec.best_score or "",
        })
    if rec.first_card_time and rec.first_card_time != rec.first_face_time:
        out.append({
            "student_number": rec.student_number,
            "student_name": rec.student_name,
            "seconds": _parse_mmss_to_seconds(rec.first_card_time),
            "timestamp": rec.first_card_time,
            "event_type": "Card seen",
            "score": "",
        })
    return out


def _lecture_to_dict(lecture):
    """Serialize a Lecture row to a JSON-friendly dictionary."""
    total_students = lecture.attended_count + lecture.review_count + lecture.not_detected_count
    rate = round((lecture.attended_count / total_students) * 100, 1) if total_students else 0.0
    return {
        "id": lecture.id,
        "course_id": lecture.course_id,
        "title": lecture.title,
        "video_name": lecture.video_name,
        "scanned_at": lecture.scanned_at.isoformat() if lecture.scanned_at else "",
        "fps": lecture.fps,
        "total_frames": lecture.total_frames,
        "sampled_frames": lecture.sampled_frames,
        "frames_with_faces": lecture.frames_with_faces,
        "ocr_runs": lecture.ocr_runs,
        "attended_count": lecture.attended_count,
        "review_count": lecture.review_count,
        "not_detected_count": lecture.not_detected_count,
        "total_students": total_students,
        "attendance_rate": rate,
        "attendance_csv": lecture.attendance_csv,
        "unmatched_csv": lecture.unmatched_csv,
    }


def _record_to_dict(rec):
    """Serialize an AttendanceRecord row to a JSON-friendly dictionary."""
    return {
        "id": rec.id,
        "lecture_id": rec.lecture_id,
        "student_number": rec.student_number,
        "student_name": rec.student_name,
        "status": rec.status,
        "first_card_time": rec.first_card_time,
        "first_face_time": rec.first_face_time,
        "best_score": rec.best_score,
        "notes": rec.notes,
        "review_frame": rec.review_frame,
        "review_url": _review_media_url(rec.review_frame),
        "reviewed": rec.reviewed,
        "review_decision": rec.review_decision,
    }


def _sighting_to_dict(s):
    """Serialize an UnmatchedSighting row to a JSON-friendly dictionary."""
    return {
        "id": s.id,
        "lecture_id": s.lecture_id,
        "timestamp": s.timestamp,
        "frame": s.frame,
        "live_faces": s.live_faces,
        "unmatched_ocr": s.unmatched_ocr,
        "reason": s.reason,
        "review_frame": s.review_frame,
        "review_url": _review_media_url(s.review_frame),
        "resolved": s.resolved,
    }


# ---------------------------------------------------------------------------
# 3. Scan Persistence & Legacy CSV Seeding
# ---------------------------------------------------------------------------
def save_scan_to_db(summary, title="", course_id=None):
    """Persist a completed process_video() summary dictionary into SQLite and return lecture_id."""
    video_name = summary.get("video_name", "session.mp4")
    clean_title = title.strip() if title else os.path.splitext(video_name)[0].replace("_", " ")
    status_counts = summary.get("status_counts", {})
    attended = sum(c for st, c in status_counts.items() if st.startswith("Attended"))
    review = sum(c for st, c in status_counts.items() if st.startswith("Needs review"))
    not_detected = status_counts.get("Not detected", 0)
    resolved_course_id = course_id if course_id is not None else get_default_course_id()

    db = SessionLocal()
    try:
        lecture = Lecture(
            course_id=resolved_course_id,
            title=clean_title,
            video_name=video_name,
            fps=float(summary.get("fps", 0.0) or 0.0),
            total_frames=int(summary.get("total_frames", 0) or 0),
            sampled_frames=int(summary.get("sampled_frames", 0) or 0),
            frames_with_faces=int(summary.get("frames_with_faces", 0) or 0),
            ocr_runs=int(summary.get("ocr_runs", 0) or 0),
            attended_count=attended,
            review_count=review,
            not_detected_count=not_detected,
            attendance_csv=summary.get("attendance_csv", ""),
            unmatched_csv=summary.get("unmatched_csv", ""),
        )
        db.add(lecture)
        db.flush()

        for row in summary.get("results", []):
            db.add(
                AttendanceRecord(
                    lecture_id=lecture.id,
                    student_number=str(row.get("student_number", "")),
                    student_name=str(row.get("student_name", "")),
                    status=str(row.get("status", "")),
                    first_card_time=str(row.get("first_card_time", "")),
                    first_face_time=str(row.get("first_face_time", "")),
                    best_score=str(row.get("best_score", "")),
                    notes=str(row.get("notes", "")),
                    review_frame=str(row.get("review_frame", "")),
                )
            )

        for ev in summary.get("unmatched_events", []):
            db.add(
                UnmatchedSighting(
                    lecture_id=lecture.id,
                    timestamp=str(ev.get("timestamp", "")),
                    frame=int(ev.get("frame", 0) or 0),
                    live_faces=int(ev.get("live_faces", 0) or 0),
                    unmatched_ocr=str(ev.get("unmatched_ocr", "")),
                    reason=str(ev.get("reason", "")),
                    review_frame=str(ev.get("review_frame", "")),
                )
            )

        for dev in summary.get("timeline_events", []):
            db.add(
                DetectionEvent(
                    lecture_id=lecture.id,
                    student_number=str(dev.get("student_number", "")),
                    student_name=str(dev.get("student_name", "")),
                    seconds=int(dev.get("seconds", 0) or 0),
                    timestamp=str(dev.get("timestamp", "00:00")),
                    event_type=str(dev.get("event_type", "")),
                    score=str(dev.get("score", "")),
                )
            )

        db.commit()
        return lecture.id
    finally:
        db.close()


def import_existing_csvs_if_empty(output_dir="output"):
    """
    Seed the SQLite database once from existing output/attendance_*.csv files if the
    lectures table is currently empty, so earlier scans appear immediately in the Hub.
    """
    db = SessionLocal()
    try:
        if db.query(Lecture).count() > 0:
            return 0

        att_files = sorted(glob.glob(os.path.join(output_dir, "attendance_*.csv")))
        imported = 0
        for att_path in att_files:
            df = pd.read_csv(att_path, dtype=str, keep_default_na=False)
            if df.empty:
                continue

            base_name = os.path.basename(att_path)
            stem = base_name.replace("attendance_", "", 1)
            unm_path = os.path.join(output_dir, f"unmatched_{stem}")
            video_name = df["Video file"].iloc[0] if "Video file" in df.columns and df["Video file"].iloc[0] else stem.replace(".csv", ".mp4")
            title = os.path.splitext(video_name)[0].replace("_", " ")

            statuses = df["Status"].tolist() if "Status" in df.columns else []
            attended = sum(1 for st in statuses if st.startswith("Attended"))
            review = sum(1 for st in statuses if st.startswith("Needs review"))
            not_detected = sum(1 for st in statuses if st.startswith("Not detected"))

            mtime = datetime.fromtimestamp(os.path.getmtime(att_path), tz=timezone.utc)
            lecture = Lecture(
                title=title,
                video_name=video_name,
                scanned_at=mtime,
                attended_count=attended,
                review_count=review,
                not_detected_count=not_detected,
                attendance_csv=att_path,
                unmatched_csv=unm_path if os.path.exists(unm_path) else "",
            )
            db.add(lecture)
            db.flush()

            for _, row in df.iterrows():
                db.add(
                    AttendanceRecord(
                        lecture_id=lecture.id,
                        student_number=row.get("Student number", ""),
                        student_name=row.get("Student name", ""),
                        status=row.get("Status", ""),
                        first_card_time=row.get("First card time", ""),
                        first_face_time=row.get("First face time", ""),
                        best_score=row.get("Best face score", ""),
                        notes=row.get("Notes", ""),
                        review_frame=row.get("Review frame", ""),
                    )
                )

            if os.path.exists(unm_path):
                unm_df = pd.read_csv(unm_path, dtype=str, keep_default_na=False)
                for _, ev in unm_df.iterrows():
                    db.add(
                        UnmatchedSighting(
                            lecture_id=lecture.id,
                            timestamp=ev.get("Timestamp", ""),
                            frame=int(ev.get("Frame", 0) or 0),
                            live_faces=int(ev.get("Live faces", 0) or 0),
                            unmatched_ocr=ev.get("Unmatched OCR", ""),
                            reason=ev.get("Reason", ""),
                            review_frame=ev.get("Review frame", ""),
                        )
                    )

            imported += 1

        db.commit()
        return imported
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 4. Lecture Queries & Video Timeline Events
# ---------------------------------------------------------------------------
def list_lectures(course_id=None):
    """Return all scanned lectures (optionally filtered by course_id) ordered newest first."""
    db = SessionLocal()
    try:
        q = db.query(Lecture)
        if course_id is not None:
            q = q.filter(Lecture.course_id == course_id)
        lectures = q.order_by(Lecture.scanned_at.desc(), Lecture.id.desc()).all()
        return [_lecture_to_dict(l) for l in lectures]
    finally:
        db.close()


def get_lecture_detail(lecture_id):
    """Return full details, video URL, timeline events, attendance rows, and unmatched sightings."""
    db = SessionLocal()
    try:
        lecture = db.query(Lecture).filter(Lecture.id == lecture_id).first()
        if not lecture:
            return None
        samples_map = _load_face_samples_map()

        def avatar_for(sid):
            info = samples_map.get(sid)
            if info and info.get("samples"):
                return info["samples"][0]["url"]
            return ""

        data = _lecture_to_dict(lecture)
        data["video_url"] = f"/media/videos/{lecture.video_name}"
        data["records"] = [_record_to_dict(r) for r in lecture.records]
        data["unmatched_sightings"] = [_sighting_to_dict(s) for s in lecture.unmatched_sightings]
        events = sorted(lecture.detection_events, key=lambda e: (e.seconds, e.id))
        if events:
            timeline = [_detection_to_dict(e) for e in events]
        else:
            timeline = []
            for r in lecture.records:
                timeline.extend(_fallback_events_from_record(r))
            timeline.sort(key=lambda e: e["seconds"])
        # Backfill avatar thumbnails and any "Unlisted" event names from the lecture's attendance records
        record_names = {
            r["student_number"]: r["student_name"]
            for r in data["records"]
            if r.get("student_name") and r["student_name"] != "Unlisted"
        }
        for ev in timeline:
            ev["avatar_url"] = avatar_for(ev.get("student_number", ""))
            if not ev.get("student_name") or ev["student_name"] == "Unlisted":
                ev["student_name"] = record_names.get(ev.get("student_number", ""), ev.get("student_name", ""))
        data["timeline_events"] = timeline
        return data
    finally:
        db.close()


def get_student_appearances(student_number, course_id=None):
    """Return every lecture video and timestamp where a student was detected."""
    db = SessionLocal()
    try:
        q_lec = db.query(Lecture)
        if course_id is not None:
            q_lec = q_lec.filter(Lecture.course_id == course_id)
        lectures = q_lec.order_by(Lecture.scanned_at.desc(), Lecture.id.desc()).all()

        appearances = []
        for lec in lectures:
            rec = next((r for r in lec.records if r.student_number == student_number), None)
            evs = sorted(
                [e for e in lec.detection_events if e.student_number == student_number],
                key=lambda e: (e.seconds, e.id),
            )
            ev_list = [_detection_to_dict(e) for e in evs]
            if not ev_list and rec is not None:
                ev_list = _fallback_events_from_record(rec)

            if ev_list or (rec is not None and rec.status.startswith("Attended")):
                appearances.append({
                    "lecture_id": lec.id,
                    "lecture_title": lec.title,
                    "video_name": lec.video_name,
                    "video_url": f"/media/videos/{lec.video_name}",
                    "status": rec.status if rec else "Detected",
                    "events": ev_list,
                })
        return {"student_number": student_number, "appearances": appearances}
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 5. Review Queue & Face DB Analytics
# ---------------------------------------------------------------------------
def list_pending_reviews(course_id=None):
    """Return all pending Needs review student records and unresolved unmatched sightings."""
    db = SessionLocal()
    try:
        q_rec = (
            db.query(AttendanceRecord, Lecture)
            .join(Lecture, AttendanceRecord.lecture_id == Lecture.id)
            .filter(AttendanceRecord.status.like("Needs review%"), AttendanceRecord.reviewed.is_(False))
        )
        q_unm = (
            db.query(UnmatchedSighting, Lecture)
            .join(Lecture, UnmatchedSighting.lecture_id == Lecture.id)
            .filter(UnmatchedSighting.resolved.is_(False))
        )
        if course_id is not None:
            q_rec = q_rec.filter(Lecture.course_id == course_id)
            q_unm = q_unm.filter(Lecture.course_id == course_id)

        pending_records = q_rec.order_by(Lecture.id.desc(), AttendanceRecord.id.asc()).all()
        pending_unmatched = q_unm.order_by(Lecture.id.desc(), UnmatchedSighting.frame.asc()).all()

        record_items = []
        for rec, lec in pending_records:
            item = _record_to_dict(rec)
            item["lecture_title"] = lec.title
            item["video_name"] = lec.video_name
            record_items.append(item)

        unmatched_items = []
        for s, lec in pending_unmatched:
            item = _sighting_to_dict(s)
            item["lecture_title"] = lec.title
            item["video_name"] = lec.video_name
            unmatched_items.append(item)

        return {
            "attendance_reviews": record_items,
            "unmatched_sightings": unmatched_items,
            "total_pending": len(record_items) + len(unmatched_items),
        }
    finally:
        db.close()


def decide_attendance_review(record_id, decision):
    """Approve or Reject a flagged AttendanceRecord and update parent Lecture counts."""
    db = SessionLocal()
    try:
        rec = db.query(AttendanceRecord).filter(AttendanceRecord.id == record_id).first()
        if not rec:
            return None

        if decision == "Approved":
            rec.status = "Attended (Approved)"
            rec.notes = f"Manually approved by lecturer ({rec.notes})" if rec.notes else "Manually approved by lecturer"
        elif decision == "Rejected":
            rec.status = "Not detected (Rejected)"
            rec.notes = f"Manually rejected by lecturer ({rec.notes})" if rec.notes else "Manually rejected by lecturer"
        else:
            return None

        rec.reviewed = True
        rec.review_decision = decision
        db.flush()
        _recompute_lecture_counts(db, rec.lecture_id)
        db.commit()
        db.refresh(rec)
        return _record_to_dict(rec)
    finally:
        db.close()


def resolve_unmatched_sighting(sighting_id):
    """Mark an UnmatchedSighting as resolved/dismissed."""
    db = SessionLocal()
    try:
        s = db.query(UnmatchedSighting).filter(UnmatchedSighting.id == sighting_id).first()
        if not s:
            return None
        s.resolved = True
        db.commit()
        db.refresh(s)
        return _sighting_to_dict(s)
    finally:
        db.close()


def _load_face_samples_map(profiles_dir="output/faces"):
    """Map student_number -> dict with anchor_locked and per-sample metadata + URLs."""
    os.makedirs(profiles_dir, exist_ok=True)
    samples_map = {}
    for student_id in sorted(os.listdir(profiles_dir)):
        folder = os.path.join(profiles_dir, student_id)
        if not os.path.isdir(folder):
            continue
        imgs = sorted(glob.glob(os.path.join(folder, "*.jpg")))
        if not imgs:
            continue
        meta = get_student_profile_metadata(student_id, profiles_dir=profiles_dir)
        sample_items = []
        for p in imgs:
            fname = os.path.basename(p)
            info = meta["samples"].get(fname, {})
            sample_items.append({
                "filename": fname,
                "url": f"/media/faces/{student_id}/{fname}",
                "quality": info.get("quality", 0.0),
                "source": info.get("source", "auto"),
                "is_anchor": fname == "sample_1.jpg",
            })
        samples_map[student_id] = {
            "anchor_locked": meta.get("anchor_locked", False),
            "samples": sample_items,
        }
    return samples_map


def get_student_analytics(students_dict, profiles_dir="output/faces", max_samples=5, course_id=None):
    """Aggregate semester attendance stats (optionally scoped to course_id) and saved face thumbnails."""
    samples_map = _load_face_samples_map(profiles_dir)
    db = SessionLocal()
    try:
        q = db.query(AttendanceRecord).join(Lecture, AttendanceRecord.lecture_id == Lecture.id)
        if course_id is not None:
            q = q.filter(Lecture.course_id == course_id)
        records = q.all()
        stats = {
            num: {"attended": 0, "total": 0}
            for num in students_dict
        }
        for rec in records:
            entry = stats.setdefault(rec.student_number, {"attended": 0, "total": 0})
            entry["total"] += 1
            if rec.status.startswith("Attended"):
                entry["attended"] += 1

        # Scope strictly to students in this course's class list or scanned records
        all_ids = sorted(set(students_dict.keys()) | set(stats.keys()))
        students_out = []
        for sid in all_ids:
            st_stat = stats.get(sid, {"attended": 0, "total": 0})
            rate = round((st_stat["attended"] / st_stat["total"]) * 100, 1) if st_stat["total"] else 0.0
            prof_info = samples_map.get(sid, {"anchor_locked": False, "samples": []})
            samples = prof_info["samples"]
            students_out.append({
                "student_number": sid,
                "student_name": students_dict.get(sid, "Unlisted"),
                "attended_lectures": st_stat["attended"],
                "total_lectures": st_stat["total"],
                "attendance_rate": rate,
                "sample_count": len(samples),
                "max_samples": max_samples,
                "anchor_locked": prof_info["anchor_locked"],
                "face_urls": [s["url"] for s in samples],
                "samples": samples,
            })
        return students_out
    finally:
        db.close()


def delete_student_from_db(student_number):
    """Delete all AttendanceRecord rows for student_number and refresh Lecture counts."""
    db = SessionLocal()
    try:
        rows = db.query(AttendanceRecord).filter(AttendanceRecord.student_number == student_number).all()
        affected_lectures = {r.lecture_id for r in rows}
        deleted_count = len(rows)
        for r in rows:
            db.delete(r)
        db.flush()
        for lid in affected_lectures:
            _recompute_lecture_counts(db, lid)
        db.commit()
        return deleted_count
    finally:
        db.close()


def update_student_name_in_db(student_number, new_name, course_id=None):
    """Update student_name across AttendanceRecord and DetectionEvent rows (scoped to course_id if given)."""
    db = SessionLocal()
    try:
        q_rec = db.query(AttendanceRecord).filter(AttendanceRecord.student_number == student_number)
        q_ev = db.query(DetectionEvent).filter(DetectionEvent.student_number == student_number)
        if course_id is not None:
            lec_ids = [l.id for l in db.query(Lecture.id).filter(Lecture.course_id == course_id).all()]
            if not lec_ids:
                return 0
            q_rec = q_rec.filter(AttendanceRecord.lecture_id.in_(lec_ids))
            q_ev = q_ev.filter(DetectionEvent.lecture_id.in_(lec_ids))

        updated = 0
        for rec in q_rec.all():
            rec.student_name = new_name
            updated += 1
        for ev in q_ev.all():
            ev.student_name = new_name
            updated += 1
        db.commit()
        return updated
    finally:
        db.close()


def get_overview_data(students_dict, profiles_dir="output/faces", course_id=None):
    """Build KPIs, weekly trend chart points, face DB preview, and recent lectures."""
    lectures_desc = list_lectures(course_id=course_id)
    lectures_asc = list(reversed(lectures_desc))
    samples_map = _load_face_samples_map(profiles_dir)
    pending = list_pending_reviews(course_id=course_id)
    students_analytics = get_student_analytics(students_dict, profiles_dir=profiles_dir, course_id=course_id)

    avg_rate = (
        round(sum(l["attendance_rate"] for l in lectures_asc) / len(lectures_asc), 1)
        if lectures_asc
        else 0.0
    )

    return {
        "kpis": {
            "semester_avg_attendance": avg_rate,
            "lectures_scanned": len(lectures_asc),
            "enrolled_profiles": sum(1 for s in students_analytics if s["sample_count"] > 0),
            "total_students": len(students_dict),
            "pending_reviews": pending["total_pending"],
        },
        "trend": [
            {
                "id": l["id"],
                "label": l["title"][:18] + ("…" if len(l["title"]) > 18 else ""),
                "full_title": l["title"],
                "attendance_rate": l["attendance_rate"],
                "attended_count": l["attended_count"],
                "total_students": l["total_students"],
            }
            for l in lectures_asc
        ],
        "students_preview": students_analytics[:6],
        "recent_lectures": lectures_desc[:6],
    }


# ---------------------------------------------------------------------------
# 6. Manual Overrides, Notes & Semester Matrix Export
# ---------------------------------------------------------------------------
def export_lecture_csv_bytes(lecture_id):
    """Export current SQLite AttendanceRecord rows for a lecture as UTF-8 BOM CSV bytes."""
    detail = get_lecture_detail(lecture_id)
    if not detail:
        return None, ""
    rows = [
        {
            "Student number": r["student_number"],
            "Student name": r["student_name"],
            "Status": r["status"],
            "First card time": r["first_card_time"],
            "First face time": r["first_face_time"],
            "Best face score": r["best_score"],
            "Notes": r["notes"],
            "Review frame": r["review_frame"],
            "Video file": detail["video_name"],
        }
        for r in detail["records"]
    ]
    df = pd.DataFrame(rows)
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    safe_title = "".join(c if (c.isalnum() or c in ("-", "_")) else "_" for c in detail["title"]).strip("_")
    stem = safe_title or os.path.splitext(detail["video_name"])[0]
    filename = f"attendance_{stem}.csv"
    return buf.getvalue().encode("utf-8-sig"), filename


def rename_lecture(lecture_id, new_title):
    """Rename a scanned lecture title in SQLite and return the updated lecture dict."""
    cleaned = str(new_title or "").strip()
    if not cleaned:
        return None
    db = SessionLocal()
    try:
        lecture = db.query(Lecture).filter(Lecture.id == lecture_id).first()
        if not lecture:
            return None
        lecture.title = cleaned
        db.commit()
        db.refresh(lecture)
        return _lecture_to_dict(lecture)
    finally:
        db.close()


def delete_lecture(lecture_id):
    """Delete a scanned lecture (and its attendance/unmatched rows) from SQLite."""
    db = SessionLocal()
    try:
        lecture = db.query(Lecture).filter(Lecture.id == lecture_id).first()
        if not lecture:
            return False
        db.delete(lecture)
        db.commit()
        return True
    finally:
        db.close()


def set_record_manual_status(record_id, new_status):
    """Manually override an AttendanceRecord to Attended (Manual), Excused, Absent (Manual), or Not detected."""
    allowed = ("Attended (Manual)", "Excused", "Absent (Manual)", "Not detected")
    if new_status not in allowed:
        return None
    db = SessionLocal()
    try:
        rec = db.query(AttendanceRecord).filter(AttendanceRecord.id == record_id).first()
        if not rec:
            return None
        rec.status = new_status
        if new_status == "Not detected":
            rec.reviewed = False
            rec.review_decision = ""
        else:
            rec.reviewed = True
            rec.review_decision = new_status
            if not (rec.notes or "").strip():
                rec.notes = f"Manual override: {new_status}"
        db.flush()
        _recompute_lecture_counts(db, rec.lecture_id)
        db.commit()
        db.refresh(rec)
        return _record_to_dict(rec)
    finally:
        db.close()


def set_record_notes(record_id, notes):
    """Update the free-text notes field on an AttendanceRecord."""
    db = SessionLocal()
    try:
        rec = db.query(AttendanceRecord).filter(AttendanceRecord.id == record_id).first()
        if not rec:
            return None
        rec.notes = str(notes or "").strip()
        db.commit()
        db.refresh(rec)
        return _record_to_dict(rec)
    finally:
        db.close()


def assign_unmatched_sighting(sighting_id, student_number, student_name):
    """Assign an UnmatchedSighting to a listed student and mark them Attended (Manual)."""
    db = SessionLocal()
    try:
        sighting = db.query(UnmatchedSighting).filter(UnmatchedSighting.id == sighting_id).first()
        if not sighting:
            return None

        rec = (
            db.query(AttendanceRecord)
            .filter(
                AttendanceRecord.lecture_id == sighting.lecture_id,
                AttendanceRecord.student_number == student_number,
            )
            .first()
        )
        note = f"Assigned from unmatched sighting at {sighting.timestamp}"
        if rec is None:
            rec = AttendanceRecord(
                lecture_id=sighting.lecture_id,
                student_number=student_number,
                student_name=student_name,
                status="Attended (Manual)",
                first_face_time=sighting.timestamp,
                notes=note,
                review_frame=sighting.review_frame,
                reviewed=True,
                review_decision="Assigned",
            )
            db.add(rec)
        else:
            rec.status = "Attended (Manual)"
            if not rec.first_face_time:
                rec.first_face_time = sighting.timestamp
            rec.notes = note
            rec.reviewed = True
            rec.review_decision = "Assigned"

        sighting.resolved = True

        sec = _parse_mmss_to_seconds(sighting.timestamp)
        existing_ev = (
            db.query(DetectionEvent)
            .filter(
                DetectionEvent.lecture_id == sighting.lecture_id,
                DetectionEvent.student_number == student_number,
                DetectionEvent.seconds == sec,
            )
            .first()
        )
        if existing_ev is None:
            db.add(
                DetectionEvent(
                    lecture_id=sighting.lecture_id,
                    student_number=student_number,
                    student_name=student_name,
                    seconds=sec,
                    timestamp=sighting.timestamp or "00:00",
                    event_type="Face matched",
                    score="",
                )
            )

        db.flush()
        _recompute_lecture_counts(db, sighting.lecture_id)
        db.commit()
        db.refresh(sighting)
        db.refresh(rec)
        return {"sighting": _sighting_to_dict(sighting), "record": _record_to_dict(rec)}
    finally:
        db.close()


def get_unmatched_grouping_context(sighting_id):
    """Return the target UnmatchedSighting, its course_id, and other unresolved sightings in the same course."""
    db = SessionLocal()
    try:
        row = (
            db.query(UnmatchedSighting, Lecture)
            .join(Lecture, UnmatchedSighting.lecture_id == Lecture.id)
            .filter(UnmatchedSighting.id == sighting_id)
            .first()
        )
        if not row:
            return None
        sighting, lecture = row
        q_others = (
            db.query(UnmatchedSighting)
            .join(Lecture, UnmatchedSighting.lecture_id == Lecture.id)
            .filter(
                UnmatchedSighting.resolved.is_(False),
                UnmatchedSighting.id != sighting_id,
            )
        )
        if lecture.course_id is not None:
            q_others = q_others.filter(Lecture.course_id == lecture.course_id)
        others = q_others.order_by(UnmatchedSighting.id.asc()).all()
        return {
            "sighting": _sighting_to_dict(sighting),
            "course_id": lecture.course_id,
            "other_unresolved": [_sighting_to_dict(o) for o in others],
        }
    finally:
        db.close()


def export_semester_matrix_bytes(students_dict, fmt="csv", course_id=None):
    """
    Export a full-semester matrix (students as rows, each scanned lecture as a column,
    plus Attended, Total Lectures, and Attendance %) in CSV or Excel (.xlsx) format.
    """
    db = SessionLocal()
    try:
        q_lec = db.query(Lecture)
        q_rec = db.query(AttendanceRecord).join(Lecture, AttendanceRecord.lecture_id == Lecture.id)
        if course_id is not None:
            q_lec = q_lec.filter(Lecture.course_id == course_id)
            q_rec = q_rec.filter(Lecture.course_id == course_id)
        lectures = q_lec.order_by(Lecture.scanned_at.asc(), Lecture.id.asc()).all()
        records = q_rec.all()

        # Map (student_number, lecture_id) -> status
        cell_map = {}
        seen_names = dict(students_dict)
        for r in records:
            cell_map[(r.student_number, r.lecture_id)] = r.status
            if r.student_number not in seen_names and r.student_name:
                seen_names[r.student_number] = r.student_name

        lecture_cols = [(lec.id, f"{idx}. {lec.title}") for idx, lec in enumerate(lectures, start=1)]
        all_ids = sorted(seen_names.keys())

        matrix_rows = []
        for sid in all_ids:
            row = {
                "Student number": sid,
                "Student name": seen_names.get(sid, "Unlisted"),
            }
            attended = 0
            for lid, col_label in lecture_cols:
                st = cell_map.get((sid, lid), "Not detected")
                row[col_label] = st
                if st.startswith("Attended"):
                    attended += 1
            total_lec = len(lectures)
            row["Attended"] = attended
            row["Total Lectures"] = total_lec
            row["Attendance %"] = round((attended / total_lec) * 100, 1) if total_lec else 0.0
            matrix_rows.append(row)

        columns = (
            ["Student number", "Student name"]
            + [col for _, col in lecture_cols]
            + ["Attended", "Total Lectures", "Attendance %"]
        )
        df = pd.DataFrame(matrix_rows, columns=columns)

        if fmt == "xlsx":
            buf = io.BytesIO()
            with pd.ExcelWriter(buf, engine="openpyxl") as writer:
                df.to_excel(writer, index=False, sheet_name="Semester Attendance")
                ws = writer.sheets["Semester Attendance"]
                for row_idx in range(2, len(df) + 2):
                    ws.cell(row=row_idx, column=1).number_format = "@"
            return (
                buf.getvalue(),
                "semester_attendance_matrix.xlsx",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )

        buf = io.StringIO()
        df.to_csv(buf, index=False)
        return (
            buf.getvalue().encode("utf-8-sig"),
            "semester_attendance_matrix.csv",
            "text/csv; charset=utf-8",
        )
    finally:
        db.close()
