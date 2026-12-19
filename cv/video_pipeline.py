import cv2
import os

# Import 8 digit OCR reader from cv/card_ocr.py
from cv.card_ocr import optical_character_recognition

# Import YuNet live face detection and SFace profile matching/saving from cv/face_profiles.py
from cv.face_profiles import (
    detect_live_faces,
    match_face_to_profile,
    save_face_to_profile,
)


def _format_time(total_seconds):
    """Convert an integer number of seconds into a 'MM:SS' timestamp string (or None)."""
    if total_seconds is None:
        return None
    mins, secs = divmod(int(total_seconds), 60)
    return f"{mins:02d}:{secs:02d}"


def _save_review_frame(frame, video_stem, frame_idx, saved_review_frames, review_dir="output/review_frames"):
    """
    Save a resized JPEG snapshot of a flagged frame so a frontend or lecturer can inspect
    mismatches, unreadable cards, or unmatched OCR readings without scrubbing the whole video.
    """
    # Reuse the saved path if this frame was already written during the current video scan
    if frame_idx in saved_review_frames:
        return saved_review_frames[frame_idx]

    os.makedirs(review_dir, exist_ok=True)
    save_path = os.path.join(review_dir, f"{video_stem}_frame_{frame_idx:06d}.jpg")

    # Shrink oversized frames to at most 960 px wide to keep review thumbnails lightweight
    height, width = frame.shape[:2]
    snapshot = frame
    if width > 960:
        scale = 960.0 / width
        snapshot = cv2.resize(frame, (960, int(round(height * scale))), interpolation=cv2.INTER_AREA)

    if cv2.imwrite(save_path, snapshot):
        saved_review_frames[frame_idx] = save_path
        return save_path
    return ""


def _classify_student(ev, match_window_seconds):
    """
    Decide a student's session attendance status from their recorded card and face timestamps.

    Returns one of:
    - 'Attended (New profile)'
    - 'Attended (Face + Card)'
    - 'Attended (Face matched)'
    - 'Needs review (Face mismatch)'
    - 'Needs review (Card only)'
    - 'Not detected'
    """
    # Newly enrolled student on an unambiguous single face + single card pair
    if ev["enrolled"]:
        return "Attended (New profile)"

    # Check if any card sighting and matching face sighting happened within match_window_seconds
    in_window = any(
        abs(ct - ft) <= match_window_seconds
        for ct in ev["card_times"]
        for ft in ev["face_times"]
    )
    if in_window:
        return "Attended (Face + Card)"

    # Returning student whose known face matched the database (even if card was not readable)
    if ev["face_times"]:
        return "Attended (Face matched)"

    # Card appeared alongside a non matching live face
    if ev["mismatch_times"]:
        return "Needs review (Face mismatch)"

    # Card was read, but no matching face was seen
    if ev["card_times"]:
        return "Needs review (Card only)"

    return "Not detected"


def _build_notes(status, ev, match_window_seconds):
    """Build a short plain-English explanation note for the attendance CSV."""
    if status == "Attended (New profile)":
        return "New face folder saved in output/faces/"
    if status == "Attended (Face + Card)":
        return f"Card and face matched within {match_window_seconds}s"
    if status == "Attended (Face matched)":
        t = _format_time(ev["face_times"][0])
        return f"Known face matched around {t}"
    if status == "Needs review (Face mismatch)":
        t = _format_time(ev["mismatch_times"][0])
        return f"Check around {t}: card shown with non-matching face"
    if status == "Needs review (Card only)":
        t = _format_time(ev["card_times"][0])
        return f"Check around {t}: card readable, no matching face"
    return ""


def _handle_single_student_pair(
    student_number,
    live_face,
    frame,
    video_stem,
    total_seconds,
    timestamp,
    frame_idx,
    profiles,
    recognizer,
    session_events,
    saved_this_session,
    saved_review_frames,
    review_dir,
    timeline_events,
    student_name="",
    source_label="1 live face + listed card",
):
    """
    Enroll a new student face folder in output/faces/<student_number>/ or verify a returning
    student's face against their saved profile when paired with one listed card number.
    """
    ev = session_events[student_number]
    ev["card_times"].append(total_seconds)

    if student_number not in profiles:
        # First time seeing this student: save their aligned 112x112 face crop as a new profile folder
        saved = save_face_to_profile(student_number, live_face, profiles)
        if saved:
            saved_this_session.add(student_number)
            ev["enrolled"] = True
            ev["face_times"].append(total_seconds)
            ev["best_score"] = 1.0
            timeline_events.append({
                "student_number": student_number,
                "student_name": student_name,
                "seconds": total_seconds,
                "timestamp": timestamp,
                "event_type": "Enrolled",
                "score": "1.0",
            })
            print(f"[{timestamp}] Frame {frame_idx}: {source_label} -> New profile enrolled")
        else:
            print(f"[{timestamp}] Frame {frame_idx}: {source_label} -> Enrollment skipped")
    else:
        # Returning student: compare live face embedding against their saved profile embeddings
        is_match, score = match_face_to_profile(
            live_face["embedding"], profiles[student_number], recognizer
        )
        ev["best_score"] = score if ev["best_score"] is None else max(ev["best_score"], score)

        if is_match:
            ev["face_times"].append(total_seconds)
            # Optionally add 1 more clear sample per session (up to Max_samples_per_student)
            if student_number not in saved_this_session:
                if save_face_to_profile(
                    student_number,
                    live_face,
                    profiles,
                    recognizer=recognizer,
                    match_score=score,
                ):
                    saved_this_session.add(student_number)
            timeline_events.append({
                "student_number": student_number,
                "student_name": student_name,
                "seconds": total_seconds,
                "timestamp": timestamp,
                "event_type": "Face + Card",
                "score": f"{score:.3f}",
            })
            print(f"[{timestamp}] Frame {frame_idx}: {source_label} -> Face match (score={score:.3f})")
        else:
            ev["mismatch_times"].append(total_seconds)
            if not ev["review_frame"]:
                ev["review_frame"] = _save_review_frame(
                    frame, video_stem, frame_idx, saved_review_frames, review_dir
                )
            timeline_events.append({
                "student_number": student_number,
                "student_name": student_name,
                "seconds": total_seconds,
                "timestamp": timestamp,
                "event_type": "Face mismatch",
                "score": f"{score:.3f}",
            })
            print(f"[{timestamp}] Frame {frame_idx}: {source_label} -> Face MISMATCH (score={score:.3f})")


def run_video_pipeline(
    video_path,
    detector,
    recognizer,
    profiles,
    students,
    sample_fps=1,
    match_window_seconds=5,
    recent_face_window_seconds=2,
    on_progress=None,
    review_dir="output/review_frames",
    cancel_event=None,
):
    """
    Scan a recorded .mp4 lecture video at `sample_fps` (default 1 FPS), using:
    - Step 3B: YuNet face-first gating (skipping Tesseract OCR on empty doorway frames).
    - Step 3C: Progressive face profile enrollment on unambiguous single-student frames
      (or within recent_face_window_seconds after a single face), returning-student face
      verification, review snapshot saving, and progress callbacks for a frontend UI.

    Returns:
    - Summary dictionary containing counts, results, unmatched_events, and review_frames.
    """
    video_name = os.path.basename(video_path)
    video_stem = os.path.splitext(video_name)[0]

    def _empty_summary(error_msg=""):
        return {
            "video_name": video_name,
            "fps": 0.0,
            "total_frames": 0,
            "sampled_frames": 0,
            "frames_with_faces": 0,
            "ocr_runs": 0,
            "status_counts": {},
            "results": [],
            "unmatched_events": [],
            "review_frames": [],
            "timeline_events": [],
            "error": error_msg,
            "cancelled": False,
            "auto_discovered_students": {},
        }

    # Check that the video file actually exists on disk before trying to open it
    if not os.path.exists(video_path):
        print(f"Error: Video not found: {video_path}")
        return _empty_summary(f"Video not found: {video_path}")

    # Open the video file as a sequential stream of frames
    cap = cv2.VideoCapture(video_path)
    # Confirm OpenCV could decode the file header (fails on corrupt or unsupported files)
    if not cap.isOpened():
        print(f"Error: Could not open video: {video_path}")
        return _empty_summary(f"Could not open video: {video_path}")

    # Ask OpenCV how many frames per second (FPS) and total frames the video has
    fps = cap.get(cv2.CAP_PROP_FPS)
    if fps <= 0:
        fps = 30.0  # Safe fallback if the video metadata does not report a valid FPS
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))

    # Calculate how many frames to skip between checks (e.g. at 15 FPS and sample_fps=1, check every 15th frame)
    frame_step = max(1, int(round(fps / sample_fps)))
    print(f"Scanning {video_name} (FPS: {fps:.1f}, checking 1 in every {frame_step} frames)")

    frame_idx = 0          # Counts every frame read from the start of the video (0, 1, 2, ...)
    sampled_count = 0      # Counts only the frames we actually stop to inspect
    frames_with_faces = 0  # Counts sampled frames where YuNet found at least one live-sized face
    ocr_runs = 0           # Counts how many times Tesseract OCR was actually executed
    saved_this_session = set()    # Caps new profile saves at 1 crop per student per video
    unmatched_events = []         # Logs frames where a face or OCR number could not be linked
    saved_review_frames = {}      # Maps frame_idx -> saved review JPEG path
    timeline_events = []          # Per-frame student detection timeline for video playback
    last_single_face = None       # Remembers the most recent clear single face for face-then-card pairing
    last_single_face_time = None  # Timestamp (in seconds) of last_single_face

    students = dict(students)
    auto_discovered = {}  # Tracks unlisted 8 digit IDs discovered automatically during this scan
    # Track card timestamps, face timestamps, mismatches, best SFace score, enrollment, and review snapshot
    session_events = {
        num: {
            "card_times": [],
            "face_times": [],
            "mismatch_times": [],
            "best_score": None,
            "enrolled": False,
            "review_frame": "",
        }
        for num in students
    }

    # Read frames one by one until the video ends
    while True:
        if cancel_event is not None and cancel_event.is_set():
            cap.release()
            print(f"Scan cancelled for {video_name} at frame {frame_idx}.")
            summary = _empty_summary()
            summary["cancelled"] = True
            return summary

        ret, frame = cap.read()
        if not ret:
            break  # Stop the loop cleanly once there are no more frames

        # The modulo operator (%) gives the remainder: 0 means frame_idx lands exactly on our step
        if frame_idx % frame_step == 0:
            sampled_count += 1
            total_seconds = int(frame_idx / fps)
            timestamp = _format_time(total_seconds)

            # Step 3B: Run YuNet live face detection first
            faces = detect_live_faces(frame, detector, recognizer)

            # Tighter last_single_face guard:
            # - Group frames (2+ faces) clear any remembered single face so classmates never cross-pair
            # - Single face frames remember the face for recent_face_window_seconds (default 2s)
            if len(faces) > 1:
                last_single_face = None
                last_single_face_time = None
            elif len(faces) == 1:
                last_single_face = faces[0]
                last_single_face_time = total_seconds

            # Check whether we recently saw a single live face within recent_face_window_seconds
            recent_face = (
                last_single_face is not None
                and (total_seconds - last_single_face_time) <= recent_face_window_seconds
            )

            # Skip OCR only when there is no current face AND no recent single face waiting for a card
            if not faces and not recent_face:
                print(f"[{timestamp}] Frame {frame_idx}: no live face (skipping OCR)")
                if on_progress is not None:
                    on_progress(frame_idx, total_frames, f"[{timestamp}] Empty doorway (skipped OCR)")
                frame_idx += 1
                continue

            # Run Tesseract OCR on this frame (either a live face is visible or a recent face just passed)
            if faces:
                frames_with_faces += 1
            ocr_runs += 1
            raw_numbers = optical_character_recognition(frame)

            # Separate 8 digit OCR readings into listed class-list IDs vs. unrecognized numbers
            valid_numbers = sorted(set(n for n in raw_numbers if n in students))
            unmatched_numbers = sorted(set(n for n in raw_numbers if n not in students))

            # Auto-discover an unlisted student by their unique 8 digit ID when 1 clear face + 1 card appear
            if (
                len(valid_numbers) == 0
                and len(unmatched_numbers) == 1
                and (len(faces) == 1 or (not faces and recent_face))
            ):
                candidate_num = unmatched_numbers[0]
                candidate_face = faces[0] if len(faces) == 1 else last_single_face
                already_enrolled = any(
                    match_face_to_profile(candidate_face["embedding"], saved_embs, recognizer)[0]
                    for saved_embs in profiles.values()
                )
                if not already_enrolled:
                    students[candidate_num] = "Unknown Student"
                    auto_discovered[candidate_num] = "Unknown Student"
                    session_events[candidate_num] = {
                        "card_times": [],
                        "face_times": [],
                        "mismatch_times": [],
                        "best_score": None,
                        "enrolled": False,
                        "review_frame": "",
                    }
                    valid_numbers = [candidate_num]
                    unmatched_numbers = []
                    print(f"[{timestamp}] Frame {frame_idx}: auto-discovered new ID {candidate_num} as Unknown Student")

            # Log any 8 digit OCR number that is not in class_list.xlsx and save a review snapshot
            if unmatched_numbers:
                review_path = _save_review_frame(
                    frame, video_stem, frame_idx, saved_review_frames, review_dir
                )
                unmatched_events.append({
                    "timestamp": timestamp,
                    "frame": frame_idx,
                    "live_faces": len(faces),
                    "unmatched_ocr": "; ".join(unmatched_numbers),
                    "reason": "OCR number not in class list",
                    "review_frame": review_path,
                })

            # Step 3C (Path A1): Same-frame unambiguous single student (1 live face + 1 listed card number)
            if len(faces) == 1 and len(valid_numbers) == 1:
                _handle_single_student_pair(
                    valid_numbers[0],
                    faces[0],
                    frame,
                    video_stem,
                    total_seconds,
                    timestamp,
                    frame_idx,
                    profiles,
                    recognizer,
                    session_events,
                    saved_this_session,
                    saved_review_frames,
                    review_dir,
                    timeline_events,
                    student_name=students.get(valid_numbers[0], ""),
                    source_label="1 live face + listed card",
                )

            # Step 3C (Path A2): Sequential face-then-card (face seen recently, card held up now)
            elif not faces and recent_face and len(valid_numbers) == 1:
                face_t = _format_time(last_single_face_time)
                _handle_single_student_pair(
                    valid_numbers[0],
                    last_single_face,
                    frame,
                    video_stem,
                    total_seconds,
                    timestamp,
                    frame_idx,
                    profiles,
                    recognizer,
                    session_events,
                    saved_this_session,
                    saved_review_frames,
                    review_dir,
                    timeline_events,
                    student_name=students.get(valid_numbers[0], ""),
                    source_label=f"Recent face ({face_t}) + listed card",
                )
                # Clear after consuming so one face cannot be paired with a second student's card
                last_single_face = None
                last_single_face_time = None

            # Step 3C (Path B): Group frame, multi-card frame, or face without a readable listed card
            else:
                # Match each detected live face against all existing saved profiles
                matched_profiles = 0
                for live_face in faces:
                    best_num = None
                    best_score = -1.0
                    for prof_num, saved_embs in profiles.items():
                        is_match, score = match_face_to_profile(
                            live_face["embedding"], saved_embs, recognizer
                        )
                        if is_match and score > best_score:
                            best_score = score
                            best_num = prof_num

                    if best_num is not None:
                        matched_profiles += 1
                        if best_num in session_events:
                            ev = session_events[best_num]
                            ev["face_times"].append(total_seconds)
                            ev["best_score"] = best_score if ev["best_score"] is None else max(ev["best_score"], best_score)
                        timeline_events.append({
                            "student_number": best_num,
                            "student_name": students.get(best_num, "Unlisted"),
                            "seconds": total_seconds,
                            "timestamp": timestamp,
                            "event_type": "Face matched",
                            "score": f"{best_score:.3f}",
                        })

                # If a single face already matched a known profile without a card, clear last_single_face
                # so it cannot accidentally pair with the next person's card a second later
                if len(faces) == 1 and matched_profiles == 1:
                    last_single_face = None
                    last_single_face_time = None

                # Record any readable listed card timestamps without auto-enrolling (prevents group mix-ups)
                for student_number in valid_numbers:
                    ev = session_events[student_number]
                    ev["card_times"].append(total_seconds)
                    if not ev["review_frame"]:
                        ev["review_frame"] = _save_review_frame(
                            frame, video_stem, frame_idx, saved_review_frames, review_dir
                        )
                    timeline_events.append({
                        "student_number": student_number,
                        "student_name": students.get(student_number, ""),
                        "seconds": total_seconds,
                        "timestamp": timestamp,
                        "event_type": "Card only",
                        "score": "",
                    })

                # If at least one face could not be matched to a saved profile and no valid card was read,
                # save a review snapshot and record it so a reviewer can inspect it later
                if matched_profiles < len(faces) and len(valid_numbers) == 0 and not unmatched_numbers:
                    review_path = _save_review_frame(
                        frame, video_stem, frame_idx, saved_review_frames, review_dir
                    )
                    unmatched_events.append({
                        "timestamp": timestamp,
                        "frame": frame_idx,
                        "live_faces": len(faces),
                        "unmatched_ocr": "",
                        "reason": "Live face with unreadable card",
                        "review_frame": review_path,
                    })

                print(
                    f"[{timestamp}] Frame {frame_idx}: {len(faces)} live face(s) | "
                    f"listed IDs: {len(valid_numbers)} | matched profiles: {matched_profiles} | "
                    f"unmatched OCR: {len(unmatched_numbers)}"
                )

            if on_progress is not None:
                on_progress(frame_idx, total_frames, f"[{timestamp}] Processed {len(faces)} face(s)")

        # Move counter forward for the next video frame
        frame_idx += 1

    # Always release the video file handle when finished so Windows does not keep the file locked
    cap.release()

    # Classify every student in the class list using the collected session timestamps
    results = []
    status_counts = {}
    for student_number, student_name in students.items():
        ev = session_events[student_number]
        status = _classify_student(ev, match_window_seconds)
        status_counts[status] = status_counts.get(status, 0) + 1

        results.append({
            "student_number": student_number,
            "student_name": student_name,
            "status": status,
            "first_card_time": _format_time(ev["card_times"][0]) if ev["card_times"] else "",
            "first_face_time": _format_time(ev["face_times"][0]) if ev["face_times"] else "",
            "best_score": round(ev["best_score"], 3) if ev["best_score"] is not None else "",
            "notes": _build_notes(status, ev, match_window_seconds),
            "review_frame": ev["review_frame"] if status.startswith("Needs review") else "",
        })

    print(
        f"Done. Read {frame_idx} total frames, sampled {sampled_count}, "
        f"faces in {frames_with_faces}, OCR ran {ocr_runs} time(s)."
    )
    print(f"Attendance summary counts: {status_counts}")
    return {
        "video_name": video_name,
        "fps": round(fps, 2),
        "total_frames": frame_idx,
        "sampled_frames": sampled_count,
        "frames_with_faces": frames_with_faces,
        "ocr_runs": ocr_runs,
        "status_counts": status_counts,
        "results": results,
        "unmatched_events": unmatched_events,
        "review_frames": list(saved_review_frames.values()),
        "timeline_events": timeline_events,
        "cancelled": False,
        "auto_discovered_students": auto_discovered,
    }
