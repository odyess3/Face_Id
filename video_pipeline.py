import cv2
import os

# Import 8 digit OCR reader from card_ocr.py
from card_ocr import optical_character_recognition

# Import YuNet live face detection and SFace profile matching/saving from face_profiles.py
from face_profiles import (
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


def _classify_student(ev, match_window_seconds):
    """
    Decide a student's session attendance status from their recorded card and face timestamps.

    Returns one of:
    - 'Verified (New profile)'
    - 'Verified'
    - 'Needs review (Face mismatch)'
    - 'Needs review (Card only)'
    - 'Needs review (Face only)'
    - 'Needs review (Card and face outside window)'
    - 'Not detected'
    """
    # Newly enrolled student on an unambiguous single face + single card frame
    if ev["enrolled"]:
        return "Verified (New profile)"

    # Check if any card sighting and matching face sighting happened within match_window_seconds
    in_window = any(
        abs(ct - ft) <= match_window_seconds
        for ct in ev["card_times"]
        for ft in ev["face_times"]
    )
    if in_window:
        return "Verified"

    # Card appeared alongside a non matching live face
    if ev["mismatch_times"]:
        return "Needs review (Face mismatch)"

    # Only one of the two signals appeared during the video
    if ev["card_times"] and not ev["face_times"]:
        return "Needs review (Card only)"
    if ev["face_times"] and not ev["card_times"]:
        return "Needs review (Face only)"

    # Both signals appeared, but too far apart in time to confirm they happened together
    if ev["card_times"] and ev["face_times"]:
        return "Needs review (Card and face outside window)"

    return "Not detected"


def run_video_pipeline(
    video_path,
    detector,
    recognizer,
    profiles,
    students,
    sample_fps=1,
    match_window_seconds=5,
):
    """
    Scan a recorded .mp4 lecture video at `sample_fps` (default 1 FPS), using:
    - Step 3B: YuNet face-first gating (skipping Tesseract OCR on empty doorway frames).
    - Step 3C: Progressive face profile enrollment on unambiguous single-student frames,
      returning-student face verification, and 5 second window attendance classification.

    Parameters:
    - video_path: Path to the .mp4 video file (e.g. "input/videos/clip.mp4").
    - detector: Loaded YuNet face detector.
    - recognizer: Loaded SFace face recognizer.
    - profiles: Dictionary mapping student_number -> list of saved 128D face embeddings.
    - students: Dictionary mapping 8 digit student_number -> student_name.
    - sample_fps: How many frames per second to sample and check (default 1).
    - match_window_seconds: Max seconds allowed between card OCR and face match (default 5).

    Returns:
    - List of per-student result dictionaries ready for Step 4 CSV export.
    """
    # Check that the video file actually exists on disk before trying to open it
    if not os.path.exists(video_path):
        print(f"Error: Video not found: {video_path}")
        return []

    # Open the video file as a sequential stream of frames
    cap = cv2.VideoCapture(video_path)
    # Confirm OpenCV could decode the file header (fails on corrupt or unsupported files)
    if not cap.isOpened():
        print(f"Error: Could not open video: {video_path}")
        return []

    # Ask OpenCV how many frames per second (FPS) the video was recorded at
    fps = cap.get(cv2.CAP_PROP_FPS)
    if fps <= 0:
        fps = 30.0  # Safe fallback if the video metadata does not report a valid FPS

    # Calculate how many frames to skip between checks (e.g. at 15 FPS and sample_fps=1, check every 15th frame)
    # max(1, ...) ensures frame_step is never 0 even if sample_fps is higher than fps
    frame_step = max(1, int(round(fps / sample_fps)))
    print(f"Scanning {os.path.basename(video_path)} (FPS: {fps:.1f}, checking 1 in every {frame_step} frames)")

    frame_idx = 0          # Counts every frame read from the start of the video (0, 1, 2, ...)
    sampled_count = 0      # Counts only the frames we actually stop to inspect
    frames_with_faces = 0  # Counts sampled frames where YuNet found at least one live-sized face
    ocr_runs = 0           # Counts how many times Tesseract OCR was actually executed
    saved_this_session = set()  # Caps new profile saves at 1 crop per student per video

    # Track card timestamps, face timestamps, mismatches, best SFace score, and enrollment per listed student
    session_events = {
        num: {
            "card_times": [],
            "face_times": [],
            "mismatch_times": [],
            "best_score": None,
            "enrolled": False,
        }
        for num in students
    }

    # Read frames one by one until the video ends
    while True:
        # cap.read() returns (ret, frame): ret is True if a frame was read, False at end of video
        ret, frame = cap.read()
        if not ret:
            break  # Stop the loop cleanly once there are no more frames

        # The modulo operator (%) gives the remainder: 0 means frame_idx lands exactly on our step
        if frame_idx % frame_step == 0:
            sampled_count += 1
            total_seconds = int(frame_idx / fps)
            timestamp = _format_time(total_seconds)

            # Step 3B: Run YuNet live face detection first so empty doorway frames skip slower OCR
            faces = detect_live_faces(frame, detector, recognizer)
            if not faces:
                print(f"[{timestamp}] Frame {frame_idx}: no live face (skipping OCR)")
                frame_idx += 1
                continue

            # At least one real-sized face is present, so run Tesseract OCR on this frame
            frames_with_faces += 1
            ocr_runs += 1
            raw_numbers = optical_character_recognition(frame)

            # Separate 8 digit OCR readings into listed class-list IDs vs. unrecognized numbers
            valid_numbers = sorted(set(n for n in raw_numbers if n in students))
            unmatched_numbers = sorted(set(n for n in raw_numbers if n not in students))

            # Step 3C (Path A): Unambiguous single-student frame (1 live face + 1 listed card number)
            if len(faces) == 1 and len(valid_numbers) == 1:
                student_number = valid_numbers[0]
                live_face = faces[0]
                ev = session_events[student_number]
                ev["card_times"].append(total_seconds)

                if student_number not in profiles:
                    # First time seeing this student: save their aligned 112x112 face crop as a new profile
                    saved = save_face_to_profile(student_number, live_face, profiles)
                    if saved:
                        saved_this_session.add(student_number)
                        ev["enrolled"] = True
                        ev["face_times"].append(total_seconds)
                        ev["best_score"] = 1.0
                        print(f"[{timestamp}] Frame {frame_idx}: 1 live face + listed card -> New profile enrolled")
                    else:
                        print(f"[{timestamp}] Frame {frame_idx}: 1 live face + listed card -> Enrollment skipped")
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
                            if save_face_to_profile(student_number, live_face, profiles):
                                saved_this_session.add(student_number)
                        print(f"[{timestamp}] Frame {frame_idx}: 1 live face + listed card -> Face match (score={score:.3f})")
                    else:
                        ev["mismatch_times"].append(total_seconds)
                        print(f"[{timestamp}] Frame {frame_idx}: 1 live face + listed card -> Face MISMATCH (score={score:.3f})")

            # Step 3C (Path B): Group frame, multi-card frame, or face without a readable listed card
            else:
                # Record any readable listed card timestamps without auto-enrolling (prevents group mix-ups)
                for student_number in valid_numbers:
                    session_events[student_number]["card_times"].append(total_seconds)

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
                        ev = session_events[best_num]
                        ev["face_times"].append(total_seconds)
                        ev["best_score"] = best_score if ev["best_score"] is None else max(ev["best_score"], best_score)

                print(
                    f"[{timestamp}] Frame {frame_idx}: {len(faces)} live face(s) | "
                    f"listed IDs: {len(valid_numbers)} | matched profiles: {matched_profiles} | "
                    f"unmatched OCR: {len(unmatched_numbers)}"
                )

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
        })

    print(
        f"Done. Read {frame_idx} total frames, sampled {sampled_count}, "
        f"faces in {frames_with_faces}, OCR ran {ocr_runs} time(s)."
    )
    print(f"Attendance summary counts: {status_counts}")
    return results
