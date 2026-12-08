import glob
import os
import sys

import pandas as pd
import streamlit as st

# Ensure local modules (main.py, face_profiles.py, attendance.py) are importable
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from attendance import load_class_list
from face_profiles import (
    Max_samples_per_student,
    Profiles_dir,
    load_face_models,
    load_student_profiles,
)
from main import process_video

VIDEOS_DIR = "input/videos"
OUTPUT_DIR = "output"


@st.cache_resource
def get_face_models():
    """Load YuNet and SFace ONNX models once and reuse them across Streamlit reruns."""
    return load_face_models()


def _list_videos():
    """Return sorted .mp4 paths inside input/videos/."""
    os.makedirs(VIDEOS_DIR, exist_ok=True)
    return sorted(glob.glob(os.path.join(VIDEOS_DIR, "*.mp4")))


def _list_profile_folders():
    """Return sorted student ID folder names inside output/faces/."""
    os.makedirs(Profiles_dir, exist_ok=True)
    return sorted(
        name
        for name in os.listdir(Profiles_dir)
        if os.path.isdir(os.path.join(Profiles_dir, name))
    )


def _render_scan_summary(summary):
    """Display metrics, attendance table, unmatched sightings, and review thumbnails for a scan."""
    if summary.get("error"):
        st.error(summary["error"])
        return

    status_counts = summary.get("status_counts", {})
    attended_count = sum(
        count for status, count in status_counts.items() if status.startswith("Attended")
    )
    review_count = sum(
        count for status, count in status_counts.items() if status.startswith("Needs review")
    )
    not_detected_count = status_counts.get("Not detected", 0)
    unmatched_events = summary.get("unmatched_events", [])

    # Four headline metric cards
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Attended", attended_count)
    col2.metric("Needs review", review_count)
    col3.metric("Not detected", not_detected_count)
    col4.metric("Unmatched frames", len(unmatched_events))

    st.caption(
        f"Scanned `{summary['video_name']}` ({summary['fps']} FPS) — "
        f"{summary['total_frames']} total frames, {summary['sampled_frames']} sampled, "
        f"{summary['frames_with_faces']} with live faces, {summary['ocr_runs']} OCR run(s)."
    )

    # Attendance table + filter + CSV download
    st.subheader("Attendance Summary")
    results = summary.get("results", [])
    if results:
        df = pd.DataFrame([
            {
                "Student number": r["student_number"],
                "Student name": r["student_name"],
                "Status": r["status"],
                "First card time": r["first_card_time"],
                "First face time": r["first_face_time"],
                "Best face score": r["best_score"],
                "Notes": r.get("notes", ""),
                "Review frame": r.get("review_frame", ""),
            }
            for r in results
        ])
        all_statuses = sorted(df["Status"].unique().tolist())
        selected_statuses = st.multiselect(
            "Filter by status", options=all_statuses, default=all_statuses
        )
        filtered_df = df[df["Status"].isin(selected_statuses)] if selected_statuses else df.iloc[0:0]
        st.dataframe(filtered_df, width="stretch", hide_index=True)

        csv_path = summary.get("attendance_csv", "")
        if csv_path and os.path.exists(csv_path):
            with open(csv_path, "rb") as f:
                st.download_button(
                    "Download Attendance CSV",
                    data=f.read(),
                    file_name=os.path.basename(csv_path),
                    mime="text/csv",
                )
    else:
        st.info("No students found in class_list.xlsx.")

    # Unmatched sightings table + review frame thumbnails
    st.subheader("Unmatched Sightings & Flagged Review Snapshots")
    if unmatched_events:
        unmatched_df = pd.DataFrame([
            {
                "Timestamp": ev["timestamp"],
                "Frame": ev["frame"],
                "Live faces": ev["live_faces"],
                "Unmatched OCR": ev["unmatched_ocr"],
                "Reason": ev["reason"],
                "Review frame": ev.get("review_frame", ""),
            }
            for ev in unmatched_events
        ])
        st.dataframe(unmatched_df, width="stretch", hide_index=True)

        unmatched_csv = summary.get("unmatched_csv", "")
        if unmatched_csv and os.path.exists(unmatched_csv):
            with open(unmatched_csv, "rb") as f:
                st.download_button(
                    "Download Unmatched CSV",
                    data=f.read(),
                    file_name=os.path.basename(unmatched_csv),
                    mime="text/csv",
                )
    else:
        st.success("No unmatched sightings in this video.")

    # Collect unique review snapshot paths from both attendance rows and unmatched events
    review_items = []
    seen_paths = set()
    for r in results:
        p = r.get("review_frame", "")
        if p and os.path.exists(p) and p not in seen_paths:
            seen_paths.add(p)
            review_items.append((p, f"{r['student_number']} — {r['status']}"))
    for ev in unmatched_events:
        p = ev.get("review_frame", "")
        if p and os.path.exists(p) and p not in seen_paths:
            seen_paths.add(p)
            ocr_note = f" (OCR: {ev['unmatched_ocr']})" if ev["unmatched_ocr"] else ""
            review_items.append((p, f"[{ev['timestamp']}] {ev['reason']}{ocr_note}"))

    if review_items:
        cols = st.columns(3)
        for idx, (img_path, caption) in enumerate(review_items):
            cols[idx % 3].image(img_path, caption=caption, width="stretch")


def main():
    """Render the Face_Id Streamlit dashboard."""
    st.set_page_config(page_title="Face_Id — Lecture Attendance", layout="wide")
    st.title("Face_Id — Lecture Attendance")
    st.caption(
        "Local computer vision attendance scanner using YuNet, SFace, and Tesseract OCR. "
        "All student data and face profiles stay on this machine."
    )

    # Load models once and read current class list + video/profile counts
    detector, recognizer = get_face_models()
    students = load_class_list()
    video_paths = _list_videos()
    profile_folders = _list_profile_folders()

    # Sidebar controls and workspace status
    with st.sidebar:
        st.header("Workspace Status")
        st.metric("Students in class list", len(students))
        st.metric("Saved face profiles", len(profile_folders))
        st.metric("Videos in input/videos/", len(video_paths))
        st.divider()
        sample_fps = st.slider(
            "Sample FPS",
            min_value=1,
            max_value=3,
            value=1,
            help="Frames per second sampled from the video (1 FPS is fastest for 30 minute clips).",
        )
        if st.button("Refresh data", width="stretch"):
            st.rerun()

    tab_scan, tab_faces, tab_reports = st.tabs([
        "Scan Video",
        "Face Database (output/faces/)",
        "Past Reports (output/)",
    ])

    # Tab 1: Select or upload a video and run the backend pipeline
    with tab_scan:
        source_mode = st.radio(
            "Video source",
            options=["Select existing video", "Upload new .mp4"],
            horizontal=True,
        )

        selected_video = None
        if source_mode == "Select existing video":
            if video_paths:
                selected_video = st.selectbox(
                    "Choose a video from input/videos/",
                    options=video_paths,
                    format_func=os.path.basename,
                )
            else:
                st.warning("No .mp4 videos found in input/videos/. Switch to 'Upload new .mp4' to add one.")
        else:
            uploaded = st.file_uploader("Upload a lecture entrance video (.mp4)", type=["mp4"])
            if uploaded is not None:
                os.makedirs(VIDEOS_DIR, exist_ok=True)
                dest_path = os.path.join(VIDEOS_DIR, uploaded.name)
                with open(dest_path, "wb") as f:
                    f.write(uploaded.getbuffer())
                selected_video = dest_path
                st.success(f"Saved uploaded video to `{dest_path}`")

        run_disabled = selected_video is None
        if st.button("Run Attendance Scan", type="primary", disabled=run_disabled):
            progress_bar = st.progress(0)
            status_text = st.empty()

            def on_progress(current_frame, total_frames, message):
                if total_frames > 0:
                    pct = min(100, int((current_frame / total_frames) * 100))
                    progress_bar.progress(pct)
                status_text.text(message)

            profiles = load_student_profiles(detector, recognizer)
            summary = process_video(
                selected_video,
                detector=detector,
                recognizer=recognizer,
                profiles=profiles,
                students=students,
                sample_fps=sample_fps,
                on_progress=on_progress,
                output_dir=OUTPUT_DIR,
            )
            progress_bar.progress(100)
            status_text.text("Scan complete.")
            st.session_state["last_summary"] = summary

        if "last_summary" in st.session_state:
            st.divider()
            _render_scan_summary(st.session_state["last_summary"])

    # Tab 2: Inspect enrolled student face folders in output/faces/
    with tab_faces:
        st.subheader("Enrolled Student Face Folders")
        current_folders = _list_profile_folders()
        if not current_folders:
            st.info("No face profiles enrolled yet. Scan a video showing a student face and listed ID card.")
        else:
            for student_id in current_folders:
                student_name = students.get(student_id, "Unlisted")
                folder_path = os.path.join(Profiles_dir, student_id)
                sample_imgs = sorted(glob.glob(os.path.join(folder_path, "*.jpg")))
                st.markdown(
                    f"**{student_id}** — {student_name} "
                    f"({len(sample_imgs)}/{Max_samples_per_student} samples)"
                )
                if sample_imgs:
                    img_cols = st.columns(Max_samples_per_student)
                    for idx, img_path in enumerate(sample_imgs[:Max_samples_per_student]):
                        img_cols[idx].image(
                            img_path,
                            caption=os.path.basename(img_path),
                            width=120,
                        )
                st.divider()

    # Tab 3: Browse past CSV reports saved in output/
    with tab_reports:
        st.subheader("Saved Attendance Reports")
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        attendance_csvs = sorted(
            glob.glob(os.path.join(OUTPUT_DIR, "attendance_*.csv")),
            key=os.path.getmtime,
            reverse=True,
        )
        if not attendance_csvs:
            st.info("No saved CSV reports in output/ yet.")
        else:
            chosen_csv = st.selectbox(
                "Select a report",
                options=attendance_csvs,
                format_func=os.path.basename,
            )
            att_df = pd.read_csv(chosen_csv, dtype=str, keep_default_na=False)
            st.dataframe(att_df, width="stretch", hide_index=True)
            with open(chosen_csv, "rb") as f:
                st.download_button(
                    "Download Selected Attendance CSV",
                    data=f.read(),
                    file_name=os.path.basename(chosen_csv),
                    mime="text/csv",
                    key="dl_past_att",
                )

            # Check if a matching unmatched_*.csv exists for the selected report
            unmatched_name = os.path.basename(chosen_csv).replace("attendance_", "unmatched_", 1)
            matching_unmatched = os.path.join(OUTPUT_DIR, unmatched_name)
            if os.path.exists(matching_unmatched):
                st.markdown("**Matching Unmatched Sightings**")
                unm_df = pd.read_csv(matching_unmatched, dtype=str, keep_default_na=False)
                st.dataframe(unm_df, width="stretch", hide_index=True)
                with open(matching_unmatched, "rb") as f:
                    st.download_button(
                        "Download Matching Unmatched CSV",
                        data=f.read(),
                        file_name=unmatched_name,
                        mime="text/csv",
                        key="dl_past_unm",
                    )


if __name__ == "__main__":
    main()
