import cv2   
import glob  
import os   
import sys   

# Ensure the project root is on sys.path even when running `python cv/main.py` directly
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Import card cleanup and 8 digit OCR functions from cv/card_ocr.py
from cv.card_ocr import (
    adjust_gamma,
    transform_homography,
    detect_face,
    optical_character_recognition,
)

# Import YuNet + SFace model and student face profile helpers from cv/face_profiles.py
from cv.face_profiles import (
    load_face_models,
    load_student_profiles,
)

# Import Excel class list and CSV report helpers from cv/attendance.py
from cv.attendance import (
    check_class_list,
    load_class_list,
    save_attendance_reports,
)

# Import the Step 3 video scanning pipeline from cv/video_pipeline.py
from cv.video_pipeline import run_video_pipeline


def run_photo_pipeline(image_folder="input"):
    """
    Process all still .jpg card photos inside image_folder, collect every 8 digit
    student number found by OCR into a set, save warped card/face debug images
    into output/, and check the collected numbers once against class_list.xlsx.
    """
    # Stop early with a clear message if the input folder is missing
    if not os.path.exists(image_folder):
        print(f"Error: The specified folder '{image_folder}' does not exist. Please check the path and try again.")
        return

    # Collect all .jpg file paths directly inside input/
    image_files = glob.glob(f"{image_folder}/*.jpg")

    if not image_files:
        print(f"Error: No .jpg images found in the folder '{image_folder}'. Please ensure the folder contains .jpg files.")
        return

    # Make sure output/ exists so cv2.imwrite() never silently fails to save images
    os.makedirs("output", exist_ok=True)

    # Use a set so if the same student's card appears in multiple photos, their number is stored once
    detected_numbers = set()

    # Loop through every found .jpg photo one at a time
    for imgpath in image_files:
        print(f"Processing of {imgpath} has started.")
        # Pull just the filename without folder or ".jpg" (e.g. "input/IMG_7857.jpg" -> "IMG_7857")
        imgname = os.path.splitext(os.path.basename(imgpath))[0]

        # Load the image from disk as a BGR NumPy array (returns None if unreadable)
        image = cv2.imread(imgpath)
        if image is None:
            print(f"Unable to read image: {imgpath}")
            continue

        # Copy the full resolution image for OCR before resizing shrinks fine text details
        image_text = image.copy()

        # Extract 8 digit student numbers from this photo and add them to the session set
        numbers = optical_character_recognition(image_text)
        detected_numbers.update(numbers)

        # Resize to 800x800 and brighten to prepare for card contour and homography detection
        image = cv2.resize(
            image,
            (800, 800),
            interpolation=cv2.INTER_AREA,
        )
        image = adjust_gamma(image, gamma=1.5)

        try:
            # Find the card border and warp it flat, saving debug images to output/
            transformed = transform_homography(image, imgname)
        except Exception as e:
            # If contour detection fails (e.g. blank image with no contours), skip to the next image
            print(f"Homography error for image {imgname}: {e}")
            continue

        try:
            # Crop the first Haar Cascade face found on the warped card image
            detect_face(transformed, imgname)
        except Exception as e:
            # Caught when detectMultiScale finds zero faces (face[0] raises IndexError)
            print(f"Face detection error for image {imgname}: {e}")

        print(f"Processing of {imgname} has been completed.")

    # Outside the image loop: compare all collected student numbers against class_list.xlsx once
    check_class_list(detected_numbers)


def process_video(
    video_path,
    detector=None,
    recognizer=None,
    profiles=None,
    students=None,
    sample_fps=1,
    on_progress=None,
    output_dir="output",
    cancel_event=None,
):
    """
    Frontend-ready entry point to scan a single video file and export its CSV reports.
    Loads models, saved profiles, and class_list.xlsx automatically if not provided.

    Returns:
    - Summary dictionary with counts, results, unmatched_events, review_frames,
      attendance_csv, and unmatched_csv.
    """
    if detector is None or recognizer is None:
        detector, recognizer = load_face_models()
    if profiles is None:
        profiles = load_student_profiles(detector, recognizer)
    if students is None:
        students = load_class_list()

    summary = run_video_pipeline(
        video_path,
        detector,
        recognizer,
        profiles,
        students,
        sample_fps=sample_fps,
        on_progress=on_progress,
        review_dir=os.path.join(output_dir, "review_frames"),
        cancel_event=cancel_event,
    )

    if summary.get("error") or summary.get("cancelled"):
        summary["attendance_csv"] = ""
        summary["unmatched_csv"] = ""
        return summary

    attendance_csv, unmatched_csv = save_attendance_reports(
        summary["results"],
        summary["unmatched_events"],
        video_name=summary["video_name"],
        output_dir=output_dir,
    )
    summary["attendance_csv"] = attendance_csv
    summary["unmatched_csv"] = unmatched_csv
    return summary


def process_all_videos(videos_folder="input/videos", sample_fps=1, on_progress=None, output_dir="output"):
    """
    Load models, saved face profiles, and class_list.xlsx once, then scan every .mp4
    video in `videos_folder` in sorted order so profiles enrolled in earlier videos
    are reused automatically in later videos.
    """
    detector, recognizer = load_face_models()
    profiles = load_student_profiles(detector, recognizer)
    students = load_class_list()
    print(f"Startup ready: {len(students)} students in class list, {len(profiles)} saved face profiles.")

    video_files = sorted(glob.glob(os.path.join(videos_folder, "*.mp4")))
    if not video_files:
        print(f"No .mp4 videos found in {videos_folder}/")
        return []

    summaries = []
    for video_path in video_files:
        summary = process_video(
            video_path,
            detector=detector,
            recognizer=recognizer,
            profiles=profiles,
            students=students,
            sample_fps=sample_fps,
            on_progress=on_progress,
            output_dir=output_dir,
        )
        summaries.append(summary)

    return summaries


def main():
    """
    Program startup function:
    1. Loads YuNet and SFace models once into memory.
    2. Loads any saved student face profiles from output/faces/ (empty on Day 1).
    3. Loads the student number -> name dictionary from input/students/class_list.xlsx.
    4. Runs the video scanning and CSV reporting pipeline across all .mp4 files in input/videos/.
    """
    # Still photo pipeline is kept commented out while building and testing the video pipeline
    # run_photo_pipeline("input")

    process_all_videos("input/videos", sample_fps=1)


# Standard Python entry guard:
# - When you run `python main.py` directly, Python sets __name__ to "__main__", so main() runs.
#   run automatically on import.
if __name__ == "__main__":
    main()
