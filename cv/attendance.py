import os
import pandas as pd

# Default path to the Excel class list
# The r prefix ("raw string") keeps Windows backslashes (\s, \c) literal instead of escape codes
class_list_path = r"input\students\class_list.xlsx"


def load_class_list(excel_path=class_list_path):
    """
    Read class_list.xlsx once at startup and return a fast lookup dictionary
    mapping each 8 digit student number to that student's name:
        {"12345678": "Student Name", ...}

    Why a dictionary helps:
    - During a 30 minute video, checking `if number in students:` takes one step
      in memory instead of reopening the Excel file on every frame.
    - Looking up `students[number]` immediately gives the student's full name.

    Parameters:
    - excel_path: File path to the .xlsx class list spreadsheet.

    Returns:
    - Dictionary mapping student_number (str) -> student_name (str).
    """
    # Read the Excel file into a pandas DataFrame:
    # - engine="openpyxl" uses the openpyxl package to read modern .xlsx files
    # - dtype={"Student number": str} keeps numbers as text so leading zeros are preserved
    # - keep_default_na=False keeps empty cells as "" instead of converting them to NaN
    df = pd.read_excel(
        excel_path,
        engine="openpyxl",
        dtype={"Student number": str},
        keep_default_na=False,
    )

    # Start an empty dictionary to store {student_number: student_name}
    students = {}

    # Loop through every row in the spreadsheet:
    # - iterrows() gives back (row_index, row_data)
    # - "_" is the standard Python placeholder when we do not need row_index
    for _, row in df.iterrows():
        # .strip() removes accidental spaces before or after the text in Excel
        student_number = row["Student number"].strip()

        # Only store rows that actually have a student number (skips blank rows)
        if student_number:
            students[student_number] = row["Student name"].strip()

    return students


def check_class_list(detected_numbers):
    """
    Compare all 8 digit student numbers collected across the session against
    the Excel class list once, and print whether each student was detected.
    (In Step 4, we will expand this module to also save output/attendance_summary.csv.)

    Parameters:
    - detected_numbers: A Python set of unique 8 digit student number strings.
    """
    # Load the class list sheet:
    # - dtype={"Student number": str} keeps student numbers as text so leading zeros are never dropped
    # - keep_default_na=False keeps empty cells as "" instead of turning them into NaN
    df = pd.read_excel(
        class_list_path,
        engine="openpyxl",
        dtype={"Student number": str},
        keep_default_na=False,
    )

    # Check each student row in the Excel table one by one
    for index, row in df.iterrows():
        # Remove accidental spaces before or after the student number
        student_number = row["Student number"].strip()

        # Skip any blank row in the spreadsheet
        if not student_number:
            continue

        # Report whether this student's number appeared in any processed image
        if student_number in detected_numbers:
            print(
                f"Student NO: {student_number}, "
                f"Name: {row['Student name']} was detected"
            )
        else:
            print(
                f"Student NO: {student_number}, "
                f"Name: {row['Student name']} was not detected"
            )


def save_attendance_reports(results, unmatched_events, video_name="session", output_dir="output"):
    """
    Save two CSV reports into output_dir after a video scan finishes:
    1. attendance_<video_stem>.csv: one row per student in class_list.xlsx with status,
       timestamps, best face match score, and a plain-English review note.
    2. unmatched_<video_stem>.csv: one row per frame where a live face or unlisted 8 digit
       OCR number could not be linked to a student in class_list.xlsx.

    Parameters:
    - results: List of per-student dictionaries returned by run_video_pipeline().
    - unmatched_events: List of unmatched frame dictionaries returned by run_video_pipeline().
    - video_name: Video filename (e.g. "WIN_20261127_22_41_29_Pro.mp4") used to name outputs.
    - output_dir: Folder where CSV files will be saved (default "output").

    Returns:
    - (attendance_path, unmatched_path): File paths of the two saved CSV reports.
    """
    # Create output/ automatically if it does not exist yet
    os.makedirs(output_dir, exist_ok=True)

    # Strip folder and ".mp4" extension so each video gets its own non-overwriting CSV pair
    video_stem = os.path.splitext(os.path.basename(video_name))[0]
    attendance_path = os.path.join(output_dir, f"attendance_{video_stem}.csv")
    unmatched_path = os.path.join(output_dir, f"unmatched_{video_stem}.csv")

    # Build the main attendance table with fixed column order
    attendance_columns = [
        "Student number",
        "Student name",
        "Status",
        "First card time",
        "First face time",
        "Best face score",
        "Notes",
        "Review frame",
        "Video file",
    ]
    attendance_rows = [
        {
            "Student number": row["student_number"],
            "Student name": row["student_name"],
            "Status": row["status"],
            "First card time": row["first_card_time"],
            "First face time": row["first_face_time"],
            "Best face score": row["best_score"],
            "Notes": row.get("notes", ""),
            "Review frame": row.get("review_frame", ""),
            "Video file": video_name,
        }
        for row in results
    ]
    # Keep Student number as text and use utf-8-sig so Excel opens special characters cleanly
    attendance_df = pd.DataFrame(attendance_rows, columns=attendance_columns)
    attendance_df.to_csv(attendance_path, index=False, encoding="utf-8-sig")

    # Build the unmatched sightings table so unreadable cards or OCR typos are never silently lost
    unmatched_columns = [
        "Timestamp",
        "Frame",
        "Live faces",
        "Unmatched OCR",
        "Reason",
        "Review frame",
        "Video file",
    ]
    unmatched_rows = [
        {
            "Timestamp": ev["timestamp"],
            "Frame": ev["frame"],
            "Live faces": ev["live_faces"],
            "Unmatched OCR": ev["unmatched_ocr"],
            "Reason": ev["reason"],
            "Review frame": ev.get("review_frame", ""),
            "Video file": video_name,
        }
        for ev in unmatched_events
    ]
    unmatched_df = pd.DataFrame(unmatched_rows, columns=unmatched_columns)
    unmatched_df.to_csv(unmatched_path, index=False, encoding="utf-8-sig")

    print(f"Saved attendance CSV ({len(attendance_df)} rows): {attendance_path}")
    print(f"Saved unmatched sightings CSV ({len(unmatched_df)} rows): {unmatched_path}")
    return attendance_path, unmatched_path
