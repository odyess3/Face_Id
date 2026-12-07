import cv2   
import glob  
import os   
import sys   

# - os.path.abspath(__file__) turns it into a full path
# - os.path.dirname(...) gets the folder containing main.py
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Import card cleanup and 8 digit OCR functions from card_ocr.py
from card_ocr import (
    adjust_gamma,
    transform_homography,
    detect_face,
    optical_character_recognition,
)

# Import YuNet + SFace model and student face profile helpers from face_profiles.py
from face_profiles import (
    detect_live_faces,
    load_face_models,
    load_student_profiles,
    match_face_to_profile,
    save_face_to_profile,
)

# Import Excel class list helpers from attendance.py
from attendance import (
    check_class_list,
    load_class_list,
)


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


def run_video_pipeline(video_path, detector, recognizer, profiles, students, sample_fps=1):
    """
    Open a recorded .mp4 lecture video and inspect sampled frames at `sample_fps`
    (for example 1 frame per second) instead of reading all 30+ frames every second.

    Parameters:
    - video_path: Path to the .mp4 video file (e.g. "input/videos/clip.mp4").
    - detector: Loaded YuNet face detector (prepared for Step 3B).
    - recognizer: Loaded SFace face recognizer (prepared for Step 3B).
    - profiles: Dictionary of saved student face embeddings (prepared for Step 3C).
    - students: Dictionary mapping 8 digit student_number -> student_name.
    - sample_fps: How many frames per second to sample and check (default 1).
    """
    # Check that the video file actually exists on disk before trying to open it
    if not os.path.exists(video_path):
        print(f"Error: Video not found: {video_path}")
        return

    # Open the video file as a sequential stream of frames
    cap = cv2.VideoCapture(video_path)
    # Confirm OpenCV could decode the file header (fails on corrupt or unsupported files)
    if not cap.isOpened():
        print(f"Error: Could not open video: {video_path}")
        return

    # Ask OpenCV how many frames per second (FPS) the video was recorded at
    fps = cap.get(cv2.CAP_PROP_FPS)
    if fps <= 0:
        fps = 30.0  # Safe fallback if the video metadata does not report a valid FPS

    # Calculate how many frames to skip between checks (e.g. at 15 FPS and sample_fps=1, check every 15th frame)
    # max(1, ...) ensures frame_step is never 0 even if sample_fps is higher than fps
    frame_step = max(1, int(round(fps / sample_fps)))
    print(f"Scanning {os.path.basename(video_path)} (FPS: {fps:.1f}, checking 1 in every {frame_step} frames)")

    frame_idx = 0       # Counts every frame read from the start of the video (0, 1, 2, ...)
    sampled_count = 0   # Counts only the frames we actually stop to inspect

    # Read frames one by one until the video ends
    while True:
        # cap.read() returns (ret, frame): ret is True if a frame was read, False at end of video
        ret, frame = cap.read()
        if not ret:
            break  # Stop the loop cleanly once there are no more frames

        # The modulo operator (%) gives the remainder: 0 means frame_idx lands exactly on our step
        if frame_idx % frame_step == 0:
            sampled_count += 1

            # Convert the current frame index into whole seconds, then split into minutes and seconds
            total_seconds = int(frame_idx / fps)
            mins, secs = divmod(total_seconds, 60)
            # Format as two digit minutes and seconds (e.g. "01:05")
            timestamp = f"{mins:02d}:{secs:02d}"

            # Note: NumPy stores frame.shape as (height, width, channels), so [1] is width and [0] is height
            print(f"[{timestamp}] Sampled frame {frame_idx} (size: {frame.shape[1]}x{frame.shape[0]})")

        # Move counter forward for the next video frame
        frame_idx += 1

    # Always release the video file handle when finished so Windows does not keep the file locked
    cap.release()
    print(f"Done. Read {frame_idx} total frames, sampled {sampled_count} frames.")


def main():
    """
    Program startup function:
    1. Loads YuNet and SFace models once into memory.
    2. Loads any saved student face profiles from input/students/faces/ (empty on Day 1).
    3. Loads the student number -> name dictionary from input/students/class_list.xlsx.
    4. Runs the video sampling pipeline on the first .mp4 in input/videos/.
    """
    detector, recognizer = load_face_models()
    profiles = load_student_profiles(detector, recognizer)
    students = load_class_list()
    print(f"Startup ready: {len(students)} students in class list, {len(profiles)} saved face profiles.")

    # Still photo pipeline is kept commented out while building and testing the video pipeline
    # run_photo_pipeline("input")

    # Find all .mp4 video files inside input/videos/
    video_files = glob.glob("input/videos/*.mp4")
    if video_files:
        # Run Step 3A video sampling on the first .mp4 found at 1 frame per second
        run_video_pipeline(video_files[0], detector, recognizer, profiles, students, sample_fps=1)
    else:
        print("No .mp4 videos found in input/videos/")


# Standard Python entry guard:
# - When you run `python main.py` directly, Python sets __name__ to "__main__", so main() runs.
#   run automatically on import.
if __name__ == "__main__":
    main()
