import cv2
import glob
import json
import os
import shutil

# OpenCV Zoo (YuNet + SFace) settings for progressive student face profiles

Yunet_model = "models/face_detection_yunet_2026may.onnx"     # YuNet neural network file that locates faces + 5 landmarks
Sface_model = "models/face_recognition_sface_2021dec.onnx"   # SFace neural network file that creates 128 number face fingerprints
Profiles_dir = "output/faces"                                # Folder where each student's face samples will be stored by ID number
Cosine_threshold = 0.50          # Minimum SFace cosine similarity score (0.50+) to avoid lookalike/synthetic false matches while matching same-person doorway frames (0.70-0.96)
Profile_save_min_match = 0.55    # Minimum similarity needed to auto-save extra samples for a returning student
Duplicate_similarity_threshold = 0.85  # Skip near-duplicate shots unless significantly sharper
Min_live_face_size = 80          # Minimum width and height in pixels so tiny printed ID card photos are ignored
Max_samples_per_student = 5      # Maximum clear face crops saved per student over time


# OpenCV Zoo face detection (YuNet) and embedding extraction (SFace)

def load_face_models():
    """
    Load the YuNet face detector and SFace face recognizer once at program startup.

    Returns:
    - (detector, recognizer): Ready to use OpenCV FaceDetectorYN and FaceRecognizerSF objects.
    """
    # Create YuNet detector:
    # - (320, 320) is a placeholder input size updated per frame in detect_live_faces()
    # - score_threshold=0.8 keeps only detections with at least 80% face confidence
    # - nms_threshold=0.3 suppresses overlapping duplicate boxes on the same face
    detector = cv2.FaceDetectorYN.create(
        Yunet_model, "", (320, 320), score_threshold=0.8, nms_threshold=0.3
    )

    # Create SFace recognizer that aligns faces to 112x112 and computes 128 number embeddings
    recognizer = cv2.FaceRecognizerSF.create(Sface_model, "")
    return detector, recognizer


def score_face_quality(aligned_face, bbox=None, confidence=1.0):
    """
    Score a 112x112 aligned face crop for sharpness (Laplacian variance), detection
    confidence, and original face size so the best-quality crops are kept.
    """
    gray = cv2.cvtColor(aligned_face, cv2.COLOR_BGR2GRAY)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    conf_factor = max(0.1, min(1.0, float(confidence)))
    size_factor = 1.0
    if bbox is not None and len(bbox) >= 4:
        w, h = bbox[2], bbox[3]
        size_factor = max(0.5, min(1.5, min(w, h) / 100.0))
    return round(sharpness * conf_factor * size_factor, 2)


def detect_live_faces(image, detector, recognizer, min_size=Min_live_face_size):
    """
    Detect real sized faces in an image or video frame, align each face using its
    5 facial landmarks (eyes, nose and mouth corners), and extract its 128 number fingerprint.

    Parameters:
    - image: BGR frame or photo as a NumPy array.
    - detector: Loaded YuNet FaceDetectorYN object.
    - recognizer: Loaded SFace FaceRecognizerSF object.
    - min_size: Minimum face box width/height in pixels (skips tiny printed photos on ID cards).

    Returns:
    - A list of dictionaries, one per real face, containing:
      "bbox": (x, y, w, h) pixel coordinates in the original frame,
      "aligned": 112x112 straightened face image ready to save to a profile folder,
      "embedding": (1, 128) float array representing that person's facial fingerprint.
    """
    # NumPy image.shape gives (height, width, channels), whereas setInputSize expects (width, height)
    height, width, _ = image.shape
    detector.setInputSize((width, height))

    # Run YuNet on the frame faces is None when nobody is in front of the camera
    _, faces = detector.detect(image)

    results = []
    if faces is None:
        return results

    # Each row in faces has 15 numbers: [x, y, w, h, 10 landmark coordinates, confidence_score]
    for face in faces:
        # Convert the bounding box coordinates (first 4 values) to whole pixel integers
        x, y, w, h = map(int, face[:4])

        # Ignore tiny faces (such as the small passport portrait printed on a held up ID card)
        if w < min_size or h < min_size:
            continue

        # Rotate and crop the face into a standard 112x112 square using YuNet's 5 landmarks
        aligned_face = recognizer.alignCrop(image, face)

        # Turn the aligned 112x112 face into its 128 number SFace fingerprint vector
        embedding = recognizer.feature(aligned_face)
        confidence = float(face[-1])
        quality = score_face_quality(aligned_face, (x, y, w, h), confidence)

        results.append({
            "bbox": (x, y, w, h),
            "aligned": aligned_face,
            "embedding": embedding,
            "confidence": confidence,
            "quality": quality,
        })
    return results

def load_student_profiles(detector, recognizer, profiles_dir=Profiles_dir):
    """
    Load any saved student face profiles from output/faces/ at startup.
    On Lecture 1 this returns an empty dictionary {}; on later runs it loads each
    student's saved 112x112 face crops and turns them into 128 number fingerprints.

    Parameters:
    - detector: Loaded YuNet FaceDetectorYN object (used if a full photo is in a folder).
    - recognizer: Loaded SFace FaceRecognizerSF object.
    - profiles_dir: Root folder holding one subfolder per 8 digit student number.

    Returns:
    - Dictionary mapping student_number (str) -> list of (1, 128) embedding arrays.
    """
    profiles = {}
    # Create output/faces/ automatically if it does not exist yet
    os.makedirs(profiles_dir, exist_ok=True)

    # Check each item inside output/faces/ (each subfolder name is a student number)
    for student_number in os.listdir(profiles_dir):
        student_folder = os.path.join(profiles_dir, student_number)
        if not os.path.isdir(student_folder):
            continue

        embeddings = []
        # Read every saved .jpg face sample for this student in sorted order
        for img_path in sorted(glob.glob(os.path.join(student_folder, "*.jpg"))):
            img = cv2.imread(img_path)
            if img is None:
                continue

            # Crops saved by save_face_to_profile() are already aligned to 112x112 pixels
            if img.shape[:2] == (112, 112):
                embeddings.append(recognizer.feature(img))
            else:
                # Fallback if someone manually placed an uncropped photo in the student's folder
                found = detect_live_faces(img, detector, recognizer, min_size=30)
                if found:
                    embeddings.append(found[0]["embedding"])

        if embeddings:
            profiles[student_number] = embeddings

    return profiles


def match_face_to_profile(live_embedding, saved_embeddings, recognizer):
    """
    Compare a live face fingerprint from the video against all saved fingerprints
    for one student, and check whether the highest cosine similarity beats 0.363.

    Parameters:
    - live_embedding: (1, 128) fingerprint of the face seen in the current frame.
    - saved_embeddings: List of (1, 128) fingerprints stored for this student.
    - recognizer: Loaded SFace FaceRecognizerSF object.

    Returns:
    - (is_match, best_score): Boolean match result and highest similarity score found.
    """
    best_score = -1.0

    # Compare against every saved sample for this student (up to Max_samples_per_student)
    for saved_emb in saved_embeddings:
        score = float(
            recognizer.match(saved_emb, live_embedding, cv2.FaceRecognizerSF_FR_COSINE)
        )
        if score > best_score:
            best_score = score

    # OpenCV's SFace benchmark counts cosine scores of 0.363 or above as the same person
    return best_score >= Cosine_threshold, best_score


def _safe_student_id(student_number):
    """Validate that student_number is a safe single path segment (no traversal)."""
    cleaned = os.path.basename(str(student_number).strip())
    if not cleaned or cleaned in (".", "..") or cleaned != str(student_number).strip():
        raise ValueError("Invalid student number.")
    return cleaned


def _load_profile_meta(student_folder):
    """Read metadata.json for a student's face folder, creating defaults if missing."""
    meta_path = os.path.join(student_folder, "metadata.json")
    default_meta = {"anchor_locked": False, "samples": {}}
    if os.path.exists(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return {
                    "anchor_locked": bool(data.get("anchor_locked", False)),
                    "samples": dict(data.get("samples", {})),
                }
        except (OSError, json.JSONDecodeError):
            return default_meta
    return default_meta


def _save_profile_meta(student_folder, meta):
    """Persist metadata.json inside a student's face folder."""
    meta_path = os.path.join(student_folder, "metadata.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)


def get_student_profile_metadata(student_number, profiles_dir=Profiles_dir):
    """Return sample quality/source metadata for one student folder."""
    sid = _safe_student_id(student_number)
    student_folder = os.path.join(profiles_dir, sid)
    if not os.path.isdir(student_folder):
        return {"anchor_locked": False, "samples": {}}

    meta = _load_profile_meta(student_folder)
    changed = False
    for img_path in sorted(glob.glob(os.path.join(student_folder, "*.jpg"))):
        fname = os.path.basename(img_path)
        if fname not in meta["samples"]:
            img = cv2.imread(img_path)
            qual = score_face_quality(img) if img is not None else 0.0
            meta["samples"][fname] = {"quality": qual, "source": "auto"}
            changed = True

    # Drop stale metadata entries if a file was deleted on disk
    stale = [fn for fn in meta["samples"] if not os.path.exists(os.path.join(student_folder, fn))]
    for fn in stale:
        del meta["samples"][fn]
        changed = True

    if changed:
        _save_profile_meta(student_folder, meta)
    return meta


def _sync_embeddings_from_disk(student_folder, recognizer):
    """Reload ordered embeddings from all .jpg samples in student_folder."""
    embeddings = []
    for img_path in sorted(glob.glob(os.path.join(student_folder, "*.jpg"))):
        img = cv2.imread(img_path)
        if img is not None and img.shape[:2] == (112, 112):
            embeddings.append(recognizer.feature(img))
    return embeddings


def save_face_to_profile(
    student_number,
    face_data,
    profiles,
    profiles_dir=Profiles_dir,
    recognizer=None,
    match_score=None,
):
    """
    Save an aligned 112x112 face crop using a smart 5-slot quality strategy:
    - Slot 1 (sample_1.jpg) is the protected high-quality Anchor (never overwritten
      if manually uploaded/locked; otherwise only promoted if >10% sharper).
    - Slots 2..5 capture diverse samples; once full, the lowest-quality slot in 2..5
      is replaced only if the new face crop scores higher.
    """
    sid = _safe_student_id(student_number)
    student_folder = os.path.join(profiles_dir, sid)
    os.makedirs(student_folder, exist_ok=True)

    existing = profiles.setdefault(sid, [])
    meta = get_student_profile_metadata(sid, profiles_dir=profiles_dir)

    new_quality = float(
        face_data.get("quality")
        or score_face_quality(
            face_data["aligned"],
            face_data.get("bbox"),
            face_data.get("confidence", 1.0),
        )
    )

    # For returning students, only auto-save if the match is solid (not borderline)
    if existing and match_score is not None and match_score < Profile_save_min_match:
        return False

    # Avoid filling all 5 slots with near-identical clones unless significantly sharper
    if existing and recognizer is not None:
        _, max_sim = match_face_to_profile(face_data["embedding"], existing, recognizer)
        best_existing_q = max((s.get("quality", 0.0) for s in meta["samples"].values()), default=0.0)
        if max_sim >= Duplicate_similarity_threshold and new_quality <= best_existing_q * 1.15:
            return False

    slot_names = [f"sample_{i}.jpg" for i in range(1, Max_samples_per_student + 1)]
    free_secondary = [fn for fn in slot_names[1:] if not os.path.exists(os.path.join(student_folder, fn))]

    slot1_path = os.path.join(student_folder, "sample_1.jpg")
    target_slot = None

    if not os.path.exists(slot1_path):
        # First sample ever goes into Anchor Slot 1
        target_slot = "sample_1.jpg"
    elif (
        not meta.get("anchor_locked", False)
        and new_quality > meta["samples"].get("sample_1.jpg", {}).get("quality", 0.0) * 1.10
    ):
        # Promote noticeably sharper auto sample to Slot 1, demoting old Slot 1 to a free slot if available
        if free_secondary:
            demote_name = free_secondary[0]
            shutil.copy2(slot1_path, os.path.join(student_folder, demote_name))
            meta["samples"][demote_name] = dict(meta["samples"].get("sample_1.jpg", {"quality": 0.0, "source": "auto"}))
        target_slot = "sample_1.jpg"
    elif free_secondary:
        # Fill the next empty slot in 2..5
        target_slot = free_secondary[0]
    else:
        # Slots 2..5 are all full: replace the weakest slot in 2..5 only if new_quality beats it
        weakest_name = min(
            slot_names[1:],
            key=lambda fn: meta["samples"].get(fn, {}).get("quality", 0.0),
        )
        weakest_q = meta["samples"].get(weakest_name, {}).get("quality", 0.0)
        if new_quality > weakest_q:
            target_slot = weakest_name

    if not target_slot:
        return False

    save_path = os.path.join(student_folder, target_slot)
    if not cv2.imwrite(save_path, face_data["aligned"]):
        return False

    meta["samples"][target_slot] = {"quality": new_quality, "source": "auto"}
    _save_profile_meta(student_folder, meta)

    if recognizer is not None:
        profiles[sid] = _sync_embeddings_from_disk(student_folder, recognizer)
    elif len(existing) < Max_samples_per_student:
        existing.append(face_data["embedding"])
    return True


def save_manual_anchor(student_number, image_bgr, detector, recognizer, profiles_dir=Profiles_dir):
    """
    Detect the clearest face in a student-uploaded photo, align it to 112x112, save it as
    protected Slot 1 (sample_1.jpg), and lock the anchor so auto-scans never overwrite it.
    """
    sid = _safe_student_id(student_number)
    faces = detect_live_faces(image_bgr, detector, recognizer, min_size=40)
    if not faces:
        raise ValueError("No clear face detected in the uploaded image.")

    best_face = max(faces, key=lambda f: f.get("quality", 0.0))
    student_folder = os.path.join(profiles_dir, sid)
    os.makedirs(student_folder, exist_ok=True)

    meta = get_student_profile_metadata(sid, profiles_dir=profiles_dir)
    slot1_path = os.path.join(student_folder, "sample_1.jpg")
    if not cv2.imwrite(slot1_path, best_face["aligned"]):
        raise RuntimeError("Failed to save aligned face image.")

    meta["anchor_locked"] = True
    meta["samples"]["sample_1.jpg"] = {
        "quality": float(best_face.get("quality", 0.0)),
        "source": "manual",
    }
    _save_profile_meta(student_folder, meta)
    return {
        "filename": "sample_1.jpg",
        "quality": meta["samples"]["sample_1.jpg"]["quality"],
        "anchor_locked": True,
    }


def save_manual_sample(student_number, image_bgr, detector, recognizer, profiles_dir=Profiles_dir):
    """
    Detect the clearest face in an uploaded photo, align it to 112x112, and save it
    into the first free slot (or replace the weakest slot in 2..5) without overwriting
    an existing Slot 1 anchor.
    """
    sid = _safe_student_id(student_number)
    faces = detect_live_faces(image_bgr, detector, recognizer, min_size=40)
    if not faces:
        raise ValueError("No clear face detected in the uploaded image.")

    best_face = max(faces, key=lambda f: f.get("quality", 0.0))
    student_folder = os.path.join(profiles_dir, sid)
    os.makedirs(student_folder, exist_ok=True)

    meta = get_student_profile_metadata(sid, profiles_dir=profiles_dir)
    slot_names = [f"sample_{i}.jpg" for i in range(1, Max_samples_per_student + 1)]
    free_slots = [fn for fn in slot_names if not os.path.exists(os.path.join(student_folder, fn))]

    if free_slots:
        target_slot = free_slots[0]
    else:
        # All 5 slots full: replace weakest slot in 2..5 so Slot 1 Anchor stays untouched
        target_slot = min(
            slot_names[1:],
            key=lambda fn: meta["samples"].get(fn, {}).get("quality", 0.0),
        )

    save_path = os.path.join(student_folder, target_slot)
    if not cv2.imwrite(save_path, best_face["aligned"]):
        raise RuntimeError("Failed to save aligned face image.")

    meta["samples"][target_slot] = {
        "quality": float(best_face.get("quality", 0.0)),
        "source": "manual",
    }
    _save_profile_meta(student_folder, meta)
    return {
        "filename": target_slot,
        "quality": meta["samples"][target_slot]["quality"],
        "anchor_locked": meta.get("anchor_locked", False),
    }


def set_anchor_sample(student_number, filename, profiles_dir=Profiles_dir):
    """
    Promote any existing sample (.jpg) in output/faces/<student_number>/ to Slot 1
    (sample_1.jpg), swapping with the current Slot 1 image if present, and lock it
    as the lecturer-chosen Anchor.
    """
    sid = _safe_student_id(student_number)
    safe_file = os.path.basename(str(filename).strip())
    if not safe_file or safe_file in (".", "..") or safe_file != str(filename).strip() or not safe_file.endswith(".jpg"):
        raise ValueError("Invalid sample filename.")

    student_folder = os.path.join(profiles_dir, sid)
    target_path = os.path.join(student_folder, safe_file)
    if not os.path.exists(target_path):
        raise FileNotFoundError(f"Sample not found: {safe_file}")

    meta = get_student_profile_metadata(sid, profiles_dir=profiles_dir)
    slot1_path = os.path.join(student_folder, "sample_1.jpg")

    if safe_file != "sample_1.jpg":
        if os.path.exists(slot1_path):
            tmp_path = os.path.join(student_folder, "__swap_anchor_tmp__.jpg")
            os.replace(slot1_path, tmp_path)
            os.replace(target_path, slot1_path)
            os.replace(tmp_path, target_path)

            old_slot1_meta = meta["samples"].get("sample_1.jpg", {"quality": 0.0, "source": "auto"})
            new_slot1_meta = meta["samples"].get(safe_file, {"quality": 0.0, "source": "auto"})
            meta["samples"]["sample_1.jpg"] = dict(new_slot1_meta)
            meta["samples"][safe_file] = dict(old_slot1_meta)
        else:
            os.replace(target_path, slot1_path)
            new_slot1_meta = meta["samples"].pop(safe_file, {"quality": 0.0, "source": "auto"})
            meta["samples"]["sample_1.jpg"] = dict(new_slot1_meta)

    meta["anchor_locked"] = True
    meta["samples"].setdefault("sample_1.jpg", {"quality": 0.0, "source": "manual"})
    meta["samples"]["sample_1.jpg"]["source"] = "manual"
    _save_profile_meta(student_folder, meta)
    return {
        "filename": "sample_1.jpg",
        "swapped_with": safe_file,
        "anchor_locked": True,
    }


def delete_face_sample(student_number, filename, profiles_dir=Profiles_dir):
    """Delete one saved face crop from output/faces/<student_number>/ and update metadata."""
    sid = _safe_student_id(student_number)
    safe_file = os.path.basename(str(filename).strip())
    if not safe_file or safe_file in (".", "..") or safe_file != str(filename).strip() or not safe_file.endswith(".jpg"):
        raise ValueError("Invalid sample filename.")

    student_folder = os.path.join(profiles_dir, sid)
    target_path = os.path.join(student_folder, safe_file)
    if not os.path.exists(target_path):
        return False

    os.remove(target_path)
    meta = _load_profile_meta(student_folder)
    meta["samples"].pop(safe_file, None)
    if safe_file == "sample_1.jpg":
        meta["anchor_locked"] = False
    _save_profile_meta(student_folder, meta)
    return True


def delete_student_profile_folder(student_number, profiles_dir=Profiles_dir):
    """Remove a student's entire face folder from output/faces/."""
    sid = _safe_student_id(student_number)
    student_folder = os.path.join(profiles_dir, sid)
    if not os.path.isdir(student_folder):
        return False
    shutil.rmtree(student_folder)
    return True