// ---------------------------------------------------------------------------
// 1. Global Hub State
// ---------------------------------------------------------------------------
const state = {
  activeView: "overview",
  selectedLectureId: null,
  statusFilter: "ALL",
  studentsCache: [],
  studentSearch: "",
  studentSort: "name_asc",
  courses: [],
  activeCourseId: null,
  confirmDeleteCourseId: null,
  confirmDeleteLectureId: null,
  transcriptStudentFilter: "ALL",
  transcriptSearch: "",
  transcriptTypeFilter: "ALL",
  transcriptFilterOpen: false,
};

function courseParam(prefix = "?") {
  return state.activeCourseId ? `${prefix}course_id=${state.activeCourseId}` : "";
}

function updateSemesterExportLinks() {
  const q = state.activeCourseId ? `&course_id=${state.activeCourseId}` : "";
  const ids = [
    ["overview-export-csv", "csv"],
    ["overview-export-xlsx", "xlsx"],
    ["lectures-export-csv", "csv"],
    ["lectures-export-xlsx", "xlsx"],
  ];
  ids.forEach(([elId, fmt]) => {
    const el = document.getElementById(elId);
    if (el) el.href = `/api/export/semester?fmt=${fmt}${q}`;
  });
}

let _dragCourseId = null;
let _courseClickTimer = null;

// ---------------------------------------------------------------------------
// 2. Sidebar Modules / Classes Management (Click, Double-Click Rename, Drag)
// ---------------------------------------------------------------------------
async function loadCourses() {
  const data = await apiGet("/api/courses");
  state.courses = data.courses || [];
  if (!state.activeCourseId && state.courses.length) {
    state.activeCourseId = state.courses[0].id;
  } else if (state.activeCourseId && !state.courses.some((c) => c.id === state.activeCourseId)) {
    state.activeCourseId = state.courses.length ? state.courses[0].id : null;
  }
  updateSemesterExportLinks();
  renderCourseList();
}

function renderCourseList() {
  const container = document.getElementById("course-list");
  if (!container) return;
  container.innerHTML = state.courses
    .map((c) => {
      let actionHtml = "";
      if (state.courses.length > 1) {
        if (state.confirmDeleteCourseId === c.id) {
          actionHtml = `
            <div class="course-confirm-group">
              <button class="course-confirm-btn" onclick="confirmDeleteCourse(event, ${c.id})">Confirm</button>
              <button class="course-cancel-btn" onclick="cancelDeleteCourse(event)">Cancel</button>
            </div>
          `;
        } else {
          actionHtml = `<button class="course-del-btn" title="Delete class" onclick="requestDeleteCourse(event, ${c.id})">×</button>`;
        }
      }
      return `
      <div class="course-item ${c.id === state.activeCourseId ? "active" : ""}"
           draggable="true"
           ondragstart="onCourseDragStart(event, ${c.id})"
           ondragend="onCourseDragEnd(event)"
           ondragover="onCourseDragOver(event)"
           ondragleave="onCourseDragLeave(event)"
           ondrop="onCourseDrop(event, ${c.id})"
           onclick="handleCourseClick(event, ${c.id})"
           ondblclick="startRenameCourse(event, ${c.id})">
        <div class="course-left">
          <span class="drag-grip" title="Drag to reorder">⋮⋮</span>
          <span class="course-title-text" title="Double-click to rename">${esc(c.name)}</span>
        </div>
        ${actionHtml}
      </div>
    `;
    })
    .join("");
}

window.handleCourseClick = function (event, courseId) {
  if (event.target.closest("input, button")) return;
  if (courseId === state.activeCourseId) return;
  clearTimeout(_courseClickTimer);
  _courseClickTimer = setTimeout(() => {
    _courseClickTimer = null;
    selectCourse(courseId);
  }, 220);
};

window.selectCourse = function (courseId) {
  state.activeCourseId = courseId;
  state.selectedLectureId = null;
  state.confirmDeleteCourseId = null;
  state.transcriptStudentFilter = "ALL";
  state.transcriptSearch = "";
  state.transcriptTypeFilter = "ALL";
  state.transcriptFilterOpen = false;
  updateSemesterExportLinks();
  renderCourseList();
  switchView(state.activeView);
};

window.startRenameCourse = function (event, courseId) {
  if (event.target.closest("input, button")) return;
  clearTimeout(_courseClickTimer);
  _courseClickTimer = null;
  event.stopPropagation();

  const row = event.currentTarget;
  const span = row.querySelector(".course-title-text");
  const course = state.courses.find((c) => c.id === courseId);
  if (!span || !course) return;

  row.draggable = false;
  const input = document.createElement("input");
  input.type = "text";
  input.className = "course-rename-input";
  input.value = course.name;
  span.replaceWith(input);
  input.focus();
  input.select();

  let finished = false;
  const finish = async (save) => {
    if (finished) return;
    finished = true;
    const nextName = input.value.trim();
    if (save && nextName && nextName !== course.name) {
      await apiPatch(`/api/courses/${courseId}`, { name: nextName });
      await loadCourses();
    } else {
      renderCourseList();
    }
  };

  input.addEventListener("click", (e) => e.stopPropagation());
  input.addEventListener("dblclick", (e) => e.stopPropagation());
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") finish(true);
    if (e.key === "Escape") finish(false);
  });
  input.addEventListener("blur", () => finish(true));
};

window.requestDeleteCourse = function (event, courseId) {
  event.stopPropagation();
  state.confirmDeleteCourseId = courseId;
  renderCourseList();
};

window.cancelDeleteCourse = function (event) {
  event.stopPropagation();
  state.confirmDeleteCourseId = null;
  renderCourseList();
};

window.confirmDeleteCourse = async function (event, courseId) {
  event.stopPropagation();
  await apiDelete(`/api/courses/${courseId}`);
  state.confirmDeleteCourseId = null;
  await loadCourses();
  switchView(state.activeView);
};

window.onCourseDragStart = function (event, courseId) {
  _dragCourseId = courseId;
  event.currentTarget.classList.add("dragging");
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", String(courseId));
  }
};

window.onCourseDragEnd = function (event) {
  event.currentTarget.classList.remove("dragging");
  document.querySelectorAll(".course-item.drag-over-top").forEach((el) => el.classList.remove("drag-over-top"));
};

window.onCourseDragOver = function (event) {
  if (_dragCourseId === null) return;
  event.preventDefault();
  event.currentTarget.classList.add("drag-over-top");
};

window.onCourseDragLeave = function (event) {
  event.currentTarget.classList.remove("drag-over-top");
};

window.onCourseDrop = async function (event, targetCourseId) {
  event.preventDefault();
  event.currentTarget.classList.remove("drag-over-top");
  if (_dragCourseId === null || _dragCourseId === targetCourseId) return;

  const ids = state.courses.map((c) => c.id);
  const fromIdx = ids.indexOf(_dragCourseId);
  const toIdx = ids.indexOf(targetCourseId);
  _dragCourseId = null;
  if (fromIdx === -1 || toIdx === -1) return;

  const [moved] = ids.splice(fromIdx, 1);
  ids.splice(toIdx, 0, moved);
  const res = await apiPost("/api/courses/reorder", { course_ids: ids });
  state.courses = res.courses || state.courses;
  renderCourseList();
};

// ---------------------------------------------------------------------------
// 3. Formatting & API Fetch Helpers
// ---------------------------------------------------------------------------
function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatClock(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

function parseClockToSec(ts) {
  if (!ts || !ts.includes(":")) return 0;
  const [m, s] = ts.split(":").map(Number);
  return (m || 0) * 60 + (s || 0);
}

function statusPill(status) {
  if (status.startsWith("Attended")) {
    return `<span class="pill pill-green">${esc(status)}</span>`;
  }
  if (status.startsWith("Needs review")) {
    return `<span class="pill pill-amber">${esc(status)}</span>`;
  }
  if (status === "Excused") {
    return `<span class="pill pill-blue">${esc(status)}</span>`;
  }
  return `<span class="pill pill-gray">${esc(status)}</span>`;
}

function isWarnEvent(eventType) {
  const low = String(eventType || "").toLowerCase();
  return low.includes("mismatch") || low.includes("card only");
}

function eventBadgeHtml(eventType, score) {
  const raw = String(eventType || "");
  const low = raw.toLowerCase();
  let cls = "log-pill-gray";
  let label = raw;
  if (low.includes("mismatch")) {
    cls = "log-pill-amber";
    label = "Face Mismatch";
  } else if (low.includes("card only")) {
    cls = "log-pill-amber";
    label = "Card Only";
  } else if (low.includes("enrolled") || low.includes("new profile")) {
    cls = "log-pill-indigo";
    label = "Enrolled";
  } else if (low.includes("face + card")) {
    cls = "log-pill-teal";
    label = "Face + Card";
  } else if (low.includes("face matched") || low.startsWith("attended")) {
    cls = "log-pill-teal";
    label = "Face Matched";
  }
  const titleAttr = score ? ` title="Match score: ${esc(score)}"` : "";
  return `<span class="log-pill ${cls}"${titleAttr}>${esc(label)}</span>`;
}

async function apiGet(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

async function apiPost(url, bodyObj) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(bodyObj),
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

async function apiPatch(url, bodyObj) {
  const res = await fetch(url, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(bodyObj),
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

async function apiDelete(url) {
  const res = await fetch(url, { method: "DELETE" });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

// ---------------------------------------------------------------------------
// 4. View Switching & Overview Dashboard
// ---------------------------------------------------------------------------
function switchView(viewName) {
  state.activeView = viewName;
  document.querySelectorAll(".nav-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === viewName);
  });
  document.querySelectorAll(".view").forEach((v) => {
    v.classList.toggle("active", v.id === `view-${viewName}`);
  });

  if (viewName === "overview") loadOverview();
  if (viewName === "scan") loadVideos();
  if (viewName === "lectures") loadLectures();
  if (viewName === "students") loadStudents();
  if (viewName === "reviews") loadReviews();
}

function renderTrendChart(points) {
  const box = document.getElementById("trend-chart");
  if (!points || points.length === 0) {
    box.innerHTML = '<div class="empty-state">Scan a lecture video to see weekly attendance trends.</div>';
    return;
  }

  const w = 520;
  const h = 195;
  const padL = 34;
  const padB = 34;
  const padT = 16;
  const chartW = w - padL - 16;
  const chartH = h - padT - padB;
  const slotW = chartW / points.length;
  const barW = Math.min(44, slotW * 0.55);

  const gridLines = [0, 50, 100]
    .map((pct) => {
      const y = padT + chartH - (pct / 100) * chartH;
      return `
        <line x1="${padL}" y1="${y}" x2="${w - 10}" y2="${y}" stroke="#273449" stroke-dasharray="3 3" />
        <text x="${padL - 6}" y="${y + 4}" text-anchor="end" font-size="10" fill="#94a3b8">${pct}%</text>
      `;
    })
    .join("");

  const bars = points
    .map((pt, i) => {
      const barH = Math.max(2, (pt.attendance_rate / 100) * chartH);
      const x = padL + i * slotW + (slotW - barW) / 2;
      const y = padT + chartH - barH;
      const cx = x + barW / 2;
      return `
        <rect x="${x}" y="${y}" width="${barW}" height="${barH}" rx="5" fill="#6366f1" opacity="0.92">
          <title>${esc(pt.full_title)}: ${pt.attendance_rate}% (${pt.attended_count}/${pt.total_students})</title>
        </rect>
        <text x="${cx}" y="${y - 4}" text-anchor="middle" font-size="10" font-weight="600" fill="#f1f5f9">${pt.attendance_rate}%</text>
        <text x="${cx}" y="${h - 10}" text-anchor="middle" font-size="10" fill="#94a3b8">${esc(pt.label)}</text>
      `;
    })
    .join("");

  box.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="195">${gridLines}${bars}</svg>`;
}

async function loadOverview() {
  const data = await apiGet(`/api/overview${courseParam("?")}`);
  const k = data.kpis;
  document.getElementById("kpi-avg").textContent = `${k.semester_avg_attendance}%`;
  document.getElementById("kpi-lectures").textContent = k.lectures_scanned;
  document.getElementById("kpi-profiles").textContent = `${k.enrolled_profiles} / ${k.total_students}`;
  document.getElementById("kpi-reviews").textContent = k.pending_reviews;
  document.getElementById("nav-review-badge").textContent = k.pending_reviews;

  renderTrendChart(data.trend);

  const previewGrid = document.getElementById("students-preview-grid");
  if (!data.students_preview.length) {
    previewGrid.innerHTML = '<div class="empty-state">No students in class_list.xlsx yet.</div>';
  } else {
    previewGrid.innerHTML = data.students_preview
      .map((s) => {
        const avatar = s.face_urls.length
          ? `<img class="avatar" src="${esc(s.face_urls[0])}" alt="" />`
          : `<div class="avatar-placeholder">${esc((s.student_name || "?")[0])}</div>`;
        return `
          <div class="mini-student">
            ${avatar}
            <div>
              <div class="mini-name">${esc(s.student_name)}</div>
              <div class="mini-meta">${esc(s.student_number)} • ${s.sample_count}/${s.max_samples} samples • ${s.attendance_rate}%</div>
            </div>
          </div>
        `;
      })
      .join("");
  }

  const tbody = document.getElementById("recent-lectures-body");
  if (!data.recent_lectures.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="empty-state">No scanned lectures yet.</td></tr>';
  } else {
    tbody.innerHTML = data.recent_lectures
      .map(
        (l) => `
        <tr>
          <td><strong>${esc(l.title)}</strong></td>
          <td>${esc(l.video_name)}</td>
          <td><span class="pill pill-green">${l.attended_count}</span></td>
          <td><span class="pill pill-amber">${l.review_count}</span></td>
          <td><span class="pill pill-gray">${l.not_detected_count}</span></td>
          <td>${l.attendance_rate}%</td>
          <td>
            <button class="btn btn-ghost btn-sm" onclick="openLecture(${l.id})">Open</button>
            <a class="btn btn-ghost btn-sm" href="/api/lectures/${l.id}/export">CSV</a>
          </td>
        </tr>
      `
      )
      .join("");
  }
}

async function loadVideos() {
  const data = await apiGet("/api/videos");
  const select = document.getElementById("scan-video-select");
  if (!data.videos.length) {
    select.innerHTML = '<option value="">No .mp4 videos in input/videos/</option>';
    return;
  }
  select.innerHTML = data.videos
    .map((v) => `<option value="${esc(v.name)}">${esc(v.name)} (${v.size_mb} MB)</option>`)
    .join("");
}

// ---------------------------------------------------------------------------
// 5. Lectures View, Split-Screen Transcript & Inline Status/Notes Editing
// ---------------------------------------------------------------------------
async function loadLectures() {
  const data = await apiGet(`/api/lectures${courseParam("?")}`);
  const listEl = document.getElementById("lectures-list");
  if (!data.lectures.length) {
    listEl.innerHTML = '<div class="empty-state">No lectures scanned yet.</div>';
    document.getElementById("lecture-detail-card").innerHTML =
      '<div class="empty-state">Scan a video in "Scan Lecture" to create your first session.</div>';
    return;
  }

  if (!state.selectedLectureId) {
    state.selectedLectureId = data.lectures[0].id;
  }

  listEl.innerHTML = data.lectures
    .map(
      (l) => `
      <div class="session-item ${l.id === state.selectedLectureId ? "active" : ""}" onclick="selectLecture(${l.id})">
        <div class="session-title">${esc(l.title)}</div>
        <div class="session-meta">${l.attended_count}/${l.total_students} attended • ${l.review_count} review</div>
      </div>
    `
    )
    .join("");

  await renderLectureDetail(state.selectedLectureId);
}

window.selectLecture = async function (lectureId) {
  state.selectedLectureId = lectureId;
  state.confirmDeleteLectureId = null;
  state.transcriptStudentFilter = "ALL";
  state.transcriptSearch = "";
  state.transcriptTypeFilter = "ALL";
  state.transcriptFilterOpen = false;
  await loadLectures();
};

window.openLecture = async function (lectureId) {
  state.selectedLectureId = lectureId;
  switchView("lectures");
};

async function renderLectureDetail(lectureId) {
  const detail = await apiGet(`/api/lectures/${lectureId}`);
  const card = document.getElementById("lecture-detail-card");

  function buildAttendanceRowsHtml() {
    const q = state.transcriptSearch.trim().toLowerCase();
    const filtered = detail.records.filter((r) => {
      const statusOk = state.statusFilter === "ALL" || r.status.startsWith(state.statusFilter);
      if (!statusOk) return false;
      if (!q) return true;
      return (
        (r.student_name || "").toLowerCase().includes(q) ||
        (r.student_number || "").toLowerCase().includes(q)
      );
    });
    if (!filtered.length) {
      return '<tr><td colspan="7" class="empty-state">No rows match filter.</td></tr>';
    }
    return filtered
      .map((r) => {
        const cardCell = r.first_card_time
          ? `<button class="time-link" onclick="seekLectureVideo(${parseClockToSec(r.first_card_time)})">${esc(r.first_card_time)}</button>`
          : "—";
        const faceCell = r.first_face_time
          ? `<button class="time-link" onclick="seekLectureVideo(${parseClockToSec(r.first_face_time)})">${esc(r.first_face_time)}</button>`
          : "—";
        const notesDisplay = r.notes
          ? esc(r.notes)
          : '<span class="notes-placeholder">Double-click to add note…</span>';
        return `
      <tr>
        <td>${esc(r.student_number)}</td>
        <td>
          <div style="display:flex;align-items:center;gap:6px;">
            <button class="student-name-link" data-sid="${esc(r.student_number)}" data-sname="${esc(r.student_name)}" onclick="openStudentAppearances(this.dataset.sid, this.dataset.sname)">${esc(r.student_name)}</button>
            <button type="button" class="btn btn-ghost btn-sm" style="padding:1px 6px;font-size:11px;" title="Rename student" data-sid="${esc(r.student_number)}" data-sname="${esc(r.student_name)}" onclick="startRenameStudentInLecture(event, this.dataset.sid, this.dataset.sname)">✎</button>
          </div>
        </td>
        <td class="status-cell-editable" title="Double-click to change status" data-status="${esc(r.status)}" ondblclick="startEditRecordStatus(event, ${detail.id}, ${r.id}, this.dataset.status)">${statusPill(r.status)}</td>
        <td>${cardCell}</td>
        <td>${faceCell}</td>
        <td>${esc(r.best_score || "—")}</td>
        <td>
          <div class="notes-cell-display" title="Double-click to edit notes" data-notes="${esc(r.notes || "")}" ondblclick="startEditRecordNotes(event, ${detail.id}, ${r.id})">${notesDisplay}</div>
        </td>
      </tr>
    `;
      })
      .join("");
  }

  const unmatchedHtml = detail.unmatched_sightings.length
    ? `
      <h3 style="margin:18px 0 8px;font-size:14px;">Unmatched Sightings (${detail.unmatched_sightings.length})</h3>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Time</th><th>Frame</th><th>Faces</th><th>OCR</th><th>Reason</th></tr></thead>
          <tbody>
            ${detail.unmatched_sightings
              .map(
                (s) => `
              <tr>
                <td>${esc(s.timestamp)}</td>
                <td>${s.frame}</td>
                <td>${s.live_faces}</td>
                <td>${esc(s.unmatched_ocr || "—")}</td>
                <td>${esc(s.reason)}</td>
              </tr>
            `
              )
              .join("")}
          </tbody>
        </table>
      </div>
    `
    : "";

  const deleteHtml =
    state.confirmDeleteLectureId === detail.id
      ? `<span class="inline-confirm-text">Are you sure?</span>
         <button class="btn btn-reject btn-sm" onclick="confirmDeleteLecture(${detail.id})">Yes</button>
         <button class="btn btn-ghost btn-sm" onclick="cancelDeleteLecture()">Cancel</button>`
      : `<button class="btn btn-reject btn-sm" onclick="requestDeleteLecture(${detail.id})">Delete</button>`;

  const timelineEvents = detail.timeline_events || [];
  const studentMap = new Map();
  timelineEvents.forEach((ev) => {
    const sid = ev.student_number || "unknown";
    const existing = studentMap.get(sid);
    if (existing) {
      existing.count += 1;
    } else {
      studentMap.set(sid, { name: ev.student_name || sid, count: 1 });
    }
  });
  if (state.transcriptStudentFilter !== "ALL" && !studentMap.has(state.transcriptStudentFilter)) {
    state.transcriptStudentFilter = "ALL";
  }

  const filterOptionsHtml = [
    `<option value="ALL" ${state.transcriptStudentFilter === "ALL" ? "selected" : ""}>All students (${timelineEvents.length})</option>`,
    ...Array.from(studentMap.entries()).map(
      ([sid, info]) =>
        `<option value="${esc(sid)}" ${state.transcriptStudentFilter === sid ? "selected" : ""}>${esc(info.name)} (${info.count})</option>`
    ),
  ].join("");

  const typeFilters = [
    ["ALL", "All"],
    ["face_card", "Face + Card"],
    ["face_matched", "Face Matched"],
    ["enrolled", "Enrolled"],
    ["mismatch", "Face Mismatch"],
  ];

  const filterChipsHtml = typeFilters
    .map(
      ([val, label]) =>
        `<button type="button" class="filter-chip ${state.transcriptTypeFilter === val ? "active" : ""}" data-type="${val}">${esc(label)}</button>`
    )
    .join("");

  const playSvg = '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><polygon points="6 4 20 12 6 20 6 4"/></svg>';
  const pauseSvg = '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg>';
  const volSvg = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>';
  const muteSvg = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg>';
  const fsSvg = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/></svg>';
  const searchSvg = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>';
  const downloadSvg = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>';

  const isFiltered = state.transcriptStudentFilter !== "ALL" || state.transcriptTypeFilter !== "ALL";

  const videoStageHtml = detail.video_url
    ? `
      <div class="transcript-stage">
        <div class="video-pane">
          <div class="video-player-wrap">
            <video id="lecture-video-player" preload="metadata" src="${esc(detail.video_url)}"></video>
            <div class="video-live-overlay is-idle" id="lecture-live-overlay">
              <span class="live-dot"></span>
              <span id="lecture-overlay-text">00:00 • Play video or click a detection row</span>
            </div>
          </div>
          <div class="video-controls-bar">
            <button type="button" class="vc-btn" id="vc-play-btn" title="Play / Pause">${playSvg}</button>
            <span class="vc-time"><span id="lecture-video-clock">00:00</span> / <span id="lecture-video-duration">--:--</span></span>
            <input type="range" class="vc-scrubber" id="vc-scrubber" min="0" max="100" step="0.1" value="0" aria-label="Seek video" />
            <button type="button" class="vc-btn" id="vc-mute-btn" title="Mute / Unmute">${volSvg}</button>
            <button type="button" class="vc-btn" id="vc-fs-btn" title="Fullscreen">${fsSvg}</button>
          </div>
        </div>
        <div class="transcript-pane">
          <div class="transcript-header">
            <div>
              <h3>Live Detection Log</h3>
              <div class="transcript-subtitle" id="transcript-subtitle">${timelineEvents.length} total detection${timelineEvents.length === 1 ? "" : "s"} • Synced with playback</div>
            </div>
            <button type="button" class="transcript-filter-btn ${isFiltered ? "is-filtered" : ""}" id="transcript-filter-toggle">
              ${searchSvg}
              <span>Filter</span>
            </button>
          </div>
          <div class="transcript-filter-drawer ${state.transcriptFilterOpen ? "" : "hidden"}" id="transcript-filter-drawer">
            <div class="transcript-controls">
              <select id="transcript-student-filter" aria-label="Filter transcript by student">
                ${filterOptionsHtml}
              </select>
              <button type="button" class="btn btn-ghost btn-sm ${state.transcriptStudentFilter === "ALL" ? "hidden" : ""}" id="transcript-all-videos-btn">All videos →</button>
            </div>
            <div class="filter-chips-row" id="transcript-type-chips">${filterChipsHtml}</div>
          </div>
          <div class="transcript-list" id="lecture-transcript-list"></div>
        </div>
      </div>
    `
    : "";

  card.innerHTML = `
    <div class="card-header">
      <div>
        <div class="lecture-title-row">
          <h2 id="lecture-detail-title" title="Double-click to rename" ondblclick="startRenameLecture(${detail.id}, '${esc(detail.title)}')">${esc(detail.title)}</h2>
          <span class="live-badge">● LIVE</span>
        </div>
        <span class="card-meta">${esc(detail.video_name)} • ${detail.attended_count} attended • ${detail.review_count} review • ${detail.not_detected_count} absent</span>
      </div>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
        <div class="header-search-wrap">
          <span class="header-search-icon">${searchSvg}</span>
          <input id="lecture-student-search" class="header-search-input" type="text" placeholder="Filter by student..." value="${esc(state.transcriptSearch)}" />
        </div>
        <select id="detail-status-filter" onchange="changeStatusFilter(this.value)">
          <option value="ALL" ${state.statusFilter === "ALL" ? "selected" : ""}>All statuses</option>
          <option value="Attended" ${state.statusFilter === "Attended" ? "selected" : ""}>Attended</option>
          <option value="Needs review" ${state.statusFilter === "Needs review" ? "selected" : ""}>Needs review</option>
          <option value="Excused" ${state.statusFilter === "Excused" ? "selected" : ""}>Excused</option>
          <option value="Not detected" ${state.statusFilter === "Not detected" ? "selected" : ""}>Not detected</option>
        </select>
        <button class="btn btn-ghost btn-sm" onclick="startRenameLecture(${detail.id}, '${esc(detail.title)}')">Rename</button>
        ${deleteHtml}
        <a class="btn btn-primary btn-sm" style="gap:6px;" href="/api/lectures/${detail.id}/export">${downloadSvg} Export CSV</a>
      </div>
    </div>
    ${videoStageHtml}
    <div class="table-wrap">
      <table>
        <thead>
          <tr><th>Student ID</th><th>Name</th><th>Status</th><th>Card</th><th>Face</th><th>Score</th><th>Notes</th></tr>
        </thead>
        <tbody id="lecture-attendance-tbody">${buildAttendanceRowsHtml()}</tbody>
      </table>
    </div>
    ${unmatchedHtml}
  `;

  const listEl = document.getElementById("lecture-transcript-list");
  const filterToggle = document.getElementById("transcript-filter-toggle");
  const filterDrawer = document.getElementById("transcript-filter-drawer");
  const filterSelect = document.getElementById("transcript-student-filter");
  const typeChipsWrap = document.getElementById("transcript-type-chips");
  const allVideosBtn = document.getElementById("transcript-all-videos-btn");
  const subtitleEl = document.getElementById("transcript-subtitle");
  const searchInput = document.getElementById("lecture-student-search");
  const player = document.getElementById("lecture-video-player");
  const playBtn = document.getElementById("vc-play-btn");
  const scrubber = document.getElementById("vc-scrubber");
  const muteBtn = document.getElementById("vc-mute-btn");
  const fsBtn = document.getElementById("vc-fs-btn");
  let lastScrolledIdx = null;

  function matchesTypeFilter(eventType) {
    const t = state.transcriptTypeFilter;
    if (t === "ALL") return true;
    const low = String(eventType || "").toLowerCase();
    if (t === "face_card") return low.includes("face + card");
    if (t === "face_matched") return low.includes("face matched") || low.startsWith("attended");
    if (t === "enrolled") return low.includes("enrolled") || low.includes("new profile");
    if (t === "mismatch") return low.includes("mismatch") || low.includes("card only");
    return true;
  }

  function getFilteredEvents() {
    const q = state.transcriptSearch.trim().toLowerCase();
    return timelineEvents.filter((ev) => {
      if (state.transcriptStudentFilter !== "ALL" && (ev.student_number || "unknown") !== state.transcriptStudentFilter) {
        return false;
      }
      if (!matchesTypeFilter(ev.event_type)) {
        return false;
      }
      if (q) {
        const name = (ev.student_name || "").toLowerCase();
        const sid = (ev.student_number || "").toLowerCase();
        if (!name.includes(q) && !sid.includes(q)) return false;
      }
      return true;
    });
  }

  function updateFilterButtonState() {
    if (!filterToggle) return;
    const active = state.transcriptStudentFilter !== "ALL" || state.transcriptTypeFilter !== "ALL";
    filterToggle.classList.toggle("is-filtered", active);
  }

  function renderTranscriptRows() {
    if (!listEl) return;
    const visible = getFilteredEvents();
    if (subtitleEl) {
      subtitleEl.textContent = `${visible.length} total detection${visible.length === 1 ? "" : "s"} • Synced with playback`;
    }
    if (!visible.length) {
      listEl.innerHTML = '<div class="empty-state" style="padding:18px;">No timestamped detections match this filter.</div>';
      return;
    }
    listEl.innerHTML = visible
      .map((ev, idx) => {
        const displayName = ev.student_name || ev.student_number || "Unknown";
        const avatarHtml = ev.avatar_url
          ? `<img class="transcript-avatar" src="${esc(ev.avatar_url)}" alt="" />`
          : `<div class="transcript-avatar-placeholder">${esc(displayName[0] || "?")}</div>`;
        const warnCls = isWarnEvent(ev.event_type) ? "is-warn" : "";
        return `
          <button type="button" class="transcript-row ${warnCls}" data-seconds="${Number(ev.seconds || 0)}" data-idx="${idx}" onclick="seekLectureVideo(${Number(ev.seconds || 0)})">
            <span class="transcript-time-col">
              <span class="row-live-dot"></span>
              <span class="transcript-time">${esc(ev.timestamp)}</span>
            </span>
            ${avatarHtml}
            <div class="transcript-name">${esc(displayName)}</div>
            <div class="transcript-badge">${eventBadgeHtml(ev.event_type, ev.score)}</div>
          </button>
        `;
      })
      .join("");
  }

  function updateControlsUI() {
    if (!player) return;
    if (playBtn) {
      playBtn.innerHTML = player.paused ? playSvg : pauseSvg;
    }
    if (muteBtn) {
      muteBtn.innerHTML = player.muted ? muteSvg : volSvg;
    }
    if (scrubber) {
      const dur = Number.isFinite(player.duration) && player.duration > 0 ? player.duration : 0;
      const pct = dur ? Math.min(100, Math.max(0, (player.currentTime / dur) * 100)) : 0;
      scrubber.value = pct;
      scrubber.style.setProperty("--pct", `${pct}%`);
    }
  }

  function syncTranscriptToTime(now) {
    const clockEl = document.getElementById("lecture-video-clock");
    const overlayEl = document.getElementById("lecture-live-overlay");
    const overlayText = document.getElementById("lecture-overlay-text");
    const formatted = formatClock(now);
    if (clockEl) clockEl.textContent = formatted;
    updateControlsUI();

    const visible = getFilteredEvents();
    const activeIndices = [];
    const activeEvents = [];
    visible.forEach((ev, idx) => {
      if (Math.abs((ev.seconds || 0) - now) <= 1.5) {
        activeIndices.push(idx);
        activeEvents.push(ev);
      }
    });

    if (overlayEl && overlayText) {
      overlayEl.classList.remove("is-idle", "is-warn");
      if (activeEvents.length) {
        const hasWarn = activeEvents.some((ev) => isWarnEvent(ev.event_type));
        if (hasWarn) overlayEl.classList.add("is-warn");
        const labels = [...new Set(activeEvents.map((ev) => `${ev.student_name || ev.student_number} (${ev.event_type}${ev.score ? ` ${ev.score}` : ""})`))];
        overlayText.textContent = `${formatted} • Detected: ${labels.join(", ")}`;
      } else {
        overlayEl.classList.add("is-idle");
        overlayText.textContent = `${formatted} • No student detected`;
      }
    }

    if (listEl) {
      const rows = listEl.querySelectorAll(".transcript-row");
      rows.forEach((row) => {
        const idx = Number(row.dataset.idx);
        row.classList.toggle("is-active", activeIndices.includes(idx));
      });
      if (activeIndices.length) {
        const firstIdx = activeIndices[0];
        if (firstIdx !== lastScrolledIdx) {
          lastScrolledIdx = firstIdx;
          const targetRow = rows[firstIdx];
          if (targetRow) {
            const top = Math.max(0, targetRow.offsetTop - listEl.offsetTop - listEl.clientHeight / 2 + targetRow.clientHeight / 2);
            listEl.scrollTo({ top, behavior: "smooth" });
          }
        }
      } else {
        lastScrolledIdx = null;
      }
    }
  }

  renderTranscriptRows();

  if (filterToggle && filterDrawer) {
    filterToggle.addEventListener("click", () => {
      state.transcriptFilterOpen = !state.transcriptFilterOpen;
      filterDrawer.classList.toggle("hidden", !state.transcriptFilterOpen);
    });
  }

  if (filterSelect) {
    filterSelect.addEventListener("change", (e) => {
      state.transcriptStudentFilter = e.target.value;
      lastScrolledIdx = null;
      if (allVideosBtn) {
        allVideosBtn.classList.toggle("hidden", state.transcriptStudentFilter === "ALL");
      }
      updateFilterButtonState();
      renderTranscriptRows();
      syncTranscriptToTime(player ? player.currentTime : 0);
    });
  }

  if (typeChipsWrap) {
    typeChipsWrap.querySelectorAll(".filter-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        state.transcriptTypeFilter = chip.dataset.type || "ALL";
        typeChipsWrap.querySelectorAll(".filter-chip").forEach((c) => {
          c.classList.toggle("active", c === chip);
        });
        lastScrolledIdx = null;
        updateFilterButtonState();
        renderTranscriptRows();
        syncTranscriptToTime(player ? player.currentTime : 0);
      });
    });
  }

  if (searchInput) {
    searchInput.addEventListener("input", (e) => {
      state.transcriptSearch = e.target.value;
      lastScrolledIdx = null;
      renderTranscriptRows();
      syncTranscriptToTime(player ? player.currentTime : 0);
      const tbody = document.getElementById("lecture-attendance-tbody");
      if (tbody) tbody.innerHTML = buildAttendanceRowsHtml();
    });
  }

  if (allVideosBtn) {
    allVideosBtn.addEventListener("click", () => {
      const sid = state.transcriptStudentFilter;
      if (sid === "ALL") return;
      const info = studentMap.get(sid);
      openStudentAppearances(sid, info ? info.name : sid);
    });
  }

  if (player) {
    const togglePlay = () => {
      if (player.paused) {
        player.play().catch(() => {});
      } else {
        player.pause();
      }
    };
    player.addEventListener("click", togglePlay);
    if (playBtn) playBtn.addEventListener("click", togglePlay);
    if (muteBtn) {
      muteBtn.addEventListener("click", () => {
        player.muted = !player.muted;
        updateControlsUI();
      });
    }
    if (fsBtn) {
      fsBtn.addEventListener("click", () => {
        if (document.fullscreenElement) {
          document.exitFullscreen().catch(() => {});
        } else if (player.requestFullscreen) {
          player.requestFullscreen().catch(() => {});
        }
      });
    }
    if (scrubber) {
      scrubber.addEventListener("input", () => {
        if (Number.isFinite(player.duration) && player.duration > 0) {
          player.currentTime = (Number(scrubber.value) / 100) * player.duration;
          syncTranscriptToTime(player.currentTime);
        }
      });
    }
    player.addEventListener("loadedmetadata", () => {
      const durEl = document.getElementById("lecture-video-duration");
      if (durEl && Number.isFinite(player.duration)) {
        durEl.textContent = formatClock(player.duration);
      }
      updateControlsUI();
    });
    player.addEventListener("play", updateControlsUI);
    player.addEventListener("pause", updateControlsUI);
    player.addEventListener("timeupdate", () => {
      syncTranscriptToTime(player.currentTime);
    });
  }
}

window.seekLectureVideo = function (seconds) {
  const player = document.getElementById("lecture-video-player");
  if (!player) return;
  player.currentTime = seconds;
  player.play().catch(() => {});
};

window.changeStatusFilter = async function (val) {
  state.statusFilter = val;
  if (state.selectedLectureId) await renderLectureDetail(state.selectedLectureId);
};

window.startRenameStudentInLecture = function (event, studentNumber, currentName) {
  event.stopPropagation();
  const td = event.currentTarget.closest("td");
  if (!td || td.querySelector("input")) return;

  const originalHtml = td.innerHTML;
  const input = document.createElement("input");
  input.type = "text";
  input.className = "student-rename-input";
  input.value = currentName === "Unknown Student" ? "" : currentName;
  input.placeholder = "Enter student name...";
  td.innerHTML = "";
  td.appendChild(input);
  input.focus();
  input.select();

  let finished = false;
  const finish = async (save) => {
    if (finished) return;
    finished = true;
    const nextName = input.value.trim();
    if (save && nextName && nextName !== currentName) {
      await apiPatch(`/api/students/${encodeURIComponent(studentNumber)}${courseParam("?")}`, {
        student_name: nextName,
      });
      await renderLectureDetail(state.selectedLectureId);
    } else {
      td.innerHTML = originalHtml;
    }
  };

  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") finish(true);
    if (e.key === "Escape") finish(false);
  });
  input.addEventListener("blur", () => finish(true));
};

window.startEditRecordStatus = function (event, lectureId, recordId, currentStatus) {
  const td = event.currentTarget;
  if (!td || td.querySelector("select")) return;

  const options = [
    ["Attended (Manual)", "Attended"],
    ["Excused", "Excused"],
    ["Absent (Manual)", "Absent"],
    ["Not detected", "Not attended"],
  ];

  const select = document.createElement("select");
  select.className = "status-inline-select";
  options.forEach(([val, label]) => {
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = label;
    if (
      currentStatus === val ||
      (val === "Attended (Manual)" && currentStatus.startsWith("Attended")) ||
      (val === "Not detected" && currentStatus === "Not detected")
    ) {
      opt.selected = true;
    }
    select.appendChild(opt);
  });

  td.innerHTML = "";
  td.appendChild(select);
  select.focus();

  let done = false;
  const restore = () => {
    if (done) return;
    done = true;
    td.innerHTML = statusPill(currentStatus);
  };

  select.addEventListener("change", async () => {
    if (done) return;
    done = true;
    await apiPost(`/api/lectures/${lectureId}/records/${recordId}/status`, { status: select.value });
    await loadLectures();
  });
  select.addEventListener("keydown", (e) => {
    if (e.key === "Escape") restore();
  });
  select.addEventListener("blur", restore);
};

window.startEditRecordNotes = function (event, lectureId, recordId) {
  const displayEl = event.currentTarget;
  const td = displayEl ? displayEl.closest("td") : null;
  if (!td || td.querySelector(".notes-notepad")) return;

  const currentNotes = displayEl.dataset.notes || "";

  const wrap = document.createElement("div");
  wrap.className = "notes-editor-wrap";

  const textarea = document.createElement("textarea");
  textarea.className = "notes-notepad";
  textarea.value = currentNotes;
  textarea.placeholder = "Write notes here (drag corner to resize)...";

  const actions = document.createElement("div");
  actions.className = "notes-editor-actions";

  const saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "btn btn-primary btn-sm";
  saveBtn.textContent = "Save";

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn btn-ghost btn-sm";
  cancelBtn.textContent = "Cancel";

  actions.appendChild(saveBtn);
  actions.appendChild(cancelBtn);
  wrap.appendChild(textarea);
  wrap.appendChild(actions);

  td.innerHTML = "";
  td.appendChild(wrap);
  textarea.focus();
  textarea.setSelectionRange(textarea.value.length, textarea.value.length);

  const renderDisplay = (text) => {
    const clean = text || "";
    const nextEl = document.createElement("div");
    nextEl.className = "notes-cell-display";
    nextEl.title = "Double-click to edit notes";
    nextEl.dataset.notes = clean;
    nextEl.ondblclick = (ev) => window.startEditRecordNotes(ev, lectureId, recordId);
    if (clean) {
      nextEl.textContent = clean;
    } else {
      nextEl.innerHTML = '<span class="notes-placeholder">Double-click to add note…</span>';
    }
    td.innerHTML = "";
    td.appendChild(nextEl);
  };

  const saveNotes = async () => {
    saveBtn.disabled = true;
    const nextNotes = textarea.value.trim();
    const res = await apiPatch(`/api/lectures/${lectureId}/records/${recordId}/notes`, {
      notes: nextNotes,
    });
    renderDisplay(res.notes || "");
  };

  saveBtn.addEventListener("click", saveNotes);
  cancelBtn.addEventListener("click", () => renderDisplay(currentNotes));
  textarea.addEventListener("keydown", (e) => {
    if (e.key === "Escape") renderDisplay(currentNotes);
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) saveNotes();
  });
};

window.startRenameLecture = function (lectureId, currentTitle) {
  const h2 = document.getElementById("lecture-detail-title");
  if (!h2) return;

  const input = document.createElement("input");
  input.type = "text";
  input.className = "lecture-rename-input";
  input.value = currentTitle;
  h2.replaceWith(input);
  input.focus();
  input.select();

  let finished = false;
  const finish = async (save) => {
    if (finished) return;
    finished = true;
    const nextTitle = input.value.trim();
    if (save && nextTitle && nextTitle !== currentTitle) {
      await apiPatch(`/api/lectures/${lectureId}`, { title: nextTitle });
      await loadLectures();
    } else {
      await renderLectureDetail(lectureId);
    }
  };

  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") finish(true);
    if (e.key === "Escape") finish(false);
  });
  input.addEventListener("blur", () => finish(true));
};

window.requestDeleteLecture = function (lectureId) {
  state.confirmDeleteLectureId = lectureId;
  renderLectureDetail(lectureId);
};

window.cancelDeleteLecture = function () {
  const lid = state.selectedLectureId;
  state.confirmDeleteLectureId = null;
  if (lid) renderLectureDetail(lid);
};

window.confirmDeleteLecture = async function (lectureId) {
  await apiDelete(`/api/lectures/${lectureId}`);
  state.selectedLectureId = null;
  state.confirmDeleteLectureId = null;
  await loadLectures();
};

window.overrideRecordStatus = async function (lectureId, recordId, newStatus) {
  if (!newStatus) return;
  await apiPost(`/api/lectures/${lectureId}/records/${recordId}/status`, { status: newStatus });
  await loadLectures();
};

// ---------------------------------------------------------------------------
// 6. Students & Face DB (Search, Sort, Add/Edit, Drag-to-Anchor)
// ---------------------------------------------------------------------------
async function loadStudents() {
  const data = await apiGet(`/api/students${courseParam("?")}`);
  state.studentsCache = data.students || [];
  renderStudentsGrid();
}

function renderStudentsGrid() {
  const grid = document.getElementById("students-full-grid");
  const query = state.studentSearch.trim().toLowerCase();

  let list = state.studentsCache.filter((s) => {
    if (!query) return true;
    return (
      s.student_name.toLowerCase().includes(query) ||
      s.student_number.toLowerCase().includes(query)
    );
  });

  if (state.studentSort === "name_asc") {
    list.sort((a, b) => a.student_name.localeCompare(b.student_name));
  } else if (state.studentSort === "id_asc") {
    list.sort((a, b) => a.student_number.localeCompare(b.student_number));
  } else if (state.studentSort === "att_desc") {
    list.sort((a, b) => b.attendance_rate - a.attendance_rate || a.student_name.localeCompare(b.student_name));
  } else if (state.studentSort === "att_asc") {
    list.sort((a, b) => a.attendance_rate - b.attendance_rate || a.student_name.localeCompare(b.student_name));
  }

  if (!list.length) {
    grid.innerHTML = '<div class="empty-state">No matching students found.</div>';
    return;
  }

  grid.innerHTML = list
    .map((s) => {
      const samples = s.samples || [];
      const thumbs = samples.length
        ? samples
            .map((sm, idx) => {
              const isLeftAnchorSlot = idx === 0;
              const anchorTag = sm.is_anchor
                ? `<span class="sample-anchor-tag">${sm.source === "manual" ? "Anchor*" : "Anchor"}</span>`
                : "";
              const dropAttrs = isLeftAnchorSlot
                ? `ondragover="onAnchorDragOver(event)" ondragleave="onAnchorDragLeave(event)" ondrop="onAnchorDrop(event, '${esc(s.student_number)}')"`
                : "";
              return `
                <div class="sample-item ${sm.is_anchor ? "is-anchor" : ""}"
                     draggable="true"
                     ondragstart="onSampleDragStart(event, '${esc(s.student_number)}', '${esc(sm.filename)}')"
                     ondragend="onSampleDragEnd(event)"
                     ${dropAttrs}
                     title="${esc(sm.filename)} | Quality: ${sm.quality} | ${esc(sm.source)}">
                  <img class="sample-thumb" src="${esc(sm.url)}?t=${Date.now()}" alt="" />
                  ${anchorTag}
                  <button class="sample-del-btn" title="Delete ${esc(sm.filename)}" onclick="deleteSample('${esc(s.student_number)}', '${esc(sm.filename)}')">×</button>
                </div>
              `;
            })
            .join("")
        : '<span class="mini-meta">No face samples saved yet</span>';
      const lockNote = s.anchor_locked ? " • Slot 1 Locked" : "";
      const dragHint = samples.length > 1
        ? '<div class="drag-hint">Drag any photo to the left slot to set it as the locked Anchor</div>'
        : "";
      return `
        <div class="student-card">
          <div style="display:flex;justify-content:space-between;align-items:start;gap:8px;">
            <div style="min-width:0;flex:1;">
              <div class="student-card-name" style="font-weight:700;font-size:15px;cursor:pointer;" title="Double-click to rename" data-sid="${esc(s.student_number)}" data-sname="${esc(s.student_name)}" ondblclick="startRenameStudent(event, this.dataset.sid, this.dataset.sname)">${esc(s.student_name)}</div>
              <div class="mini-meta">${esc(s.student_number)} • ${s.sample_count}/${s.max_samples} samples${lockNote}</div>
            </div>
            <button type="button" class="btn btn-ghost btn-sm" style="padding:3px 8px;font-size:11px;" data-sid="${esc(s.student_number)}" data-sname="${esc(s.student_name)}" onclick="startRenameStudent(event, this.dataset.sid, this.dataset.sname)">Edit</button>
            <span class="pill ${s.attendance_rate >= 70 ? "pill-green" : "pill-amber"}">${s.attendance_rate}%</span>
          </div>
          <div class="mini-meta">Attended ${s.attended_lectures} of ${s.total_lectures} scanned lectures</div>
          <div class="sample-strip">${thumbs}</div>
          ${dragHint}
          <div class="student-actions">
            <label class="btn btn-ghost btn-sm" style="cursor:pointer;">
              Upload Photo
              <input type="file" accept=".jpg,.jpeg,.png" hidden onchange="uploadSample('${esc(s.student_number)}', this)" />
            </label>
            <button class="btn btn-ghost btn-sm" data-sid="${esc(s.student_number)}" data-sname="${esc(s.student_name)}" onclick="openStudentAppearances(this.dataset.sid, this.dataset.sname)">Video Timeline</button>
            <button class="btn btn-reject btn-sm" data-sid="${esc(s.student_number)}" data-sname="${esc(s.student_name)}" onclick="deleteStudent(this.dataset.sid, this.dataset.sname)">Delete Student</button>
          </div>
        </div>
      `;
    })
    .join("");
}

let _dragPayload = null;

window.onSampleDragStart = function (event, studentNumber, filename) {
  _dragPayload = { studentNumber, filename };
  event.currentTarget.classList.add("dragging");
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", `${studentNumber}:${filename}`);
  }
};

window.onSampleDragEnd = function (event) {
  event.currentTarget.classList.remove("dragging");
  document.querySelectorAll(".sample-item.drag-over").forEach((el) => el.classList.remove("drag-over"));
};

window.onAnchorDragOver = function (event) {
  if (!_dragPayload) return;
  event.preventDefault();
  event.currentTarget.classList.add("drag-over");
};

window.onAnchorDragLeave = function (event) {
  event.currentTarget.classList.remove("drag-over");
};

window.onAnchorDrop = async function (event, targetStudentNumber) {
  event.preventDefault();
  event.currentTarget.classList.remove("drag-over");
  if (!_dragPayload || _dragPayload.studentNumber !== targetStudentNumber) return;
  const { filename } = _dragPayload;
  _dragPayload = null;
  if (filename === "sample_1.jpg") return;
  await apiPost(`/api/students/${encodeURIComponent(targetStudentNumber)}/anchor/select`, { filename });
  await loadStudents();
};

window.uploadSample = async function (studentNumber, inputEl) {
  const file = inputEl.files[0];
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`/api/students/${encodeURIComponent(studentNumber)}/samples/upload`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Upload failed" }));
    alert(err.detail || "Could not save uploaded photo.");
    return;
  }
  await loadStudents();
};

window.deleteSample = async function (studentNumber, filename) {
  if (!confirm(`Delete ${filename} for ${studentNumber}?`)) return;
  const res = await fetch(
    `/api/students/${encodeURIComponent(studentNumber)}/samples/${encodeURIComponent(filename)}`,
    { method: "DELETE" }
  );
  if (!res.ok) {
    alert("Could not delete sample.");
    return;
  }
  await loadStudents();
};

window.startRenameStudent = function (event, studentNumber, currentName) {
  event.stopPropagation();
  const card = event.currentTarget.closest(".student-card");
  const nameEl = card ? card.querySelector(".student-card-name") : null;
  if (!nameEl) return;

  const input = document.createElement("input");
  input.type = "text";
  input.className = "student-rename-input";
  input.value = currentName;
  nameEl.replaceWith(input);
  input.focus();
  input.select();

  let finished = false;
  const finish = async (save) => {
    if (finished) return;
    finished = true;
    const nextName = input.value.trim();
    if (save && nextName && nextName !== currentName) {
      await apiPatch(`/api/students/${encodeURIComponent(studentNumber)}${courseParam("?")}`, {
        student_name: nextName,
      });
      await loadStudents();
    } else {
      renderStudentsGrid();
    }
  };

  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") finish(true);
    if (e.key === "Escape") finish(false);
  });
  input.addEventListener("blur", () => finish(true));
};

window.deleteStudent = async function (studentNumber, studentName) {
  if (!confirm(`Remove ${studentName} (${studentNumber}) face folder and attendance records?`)) return;
  const res = await fetch(`/api/students/${encodeURIComponent(studentNumber)}${courseParam("?")}`, {
    method: "DELETE",
  });
  if (!res.ok) {
    alert("Could not delete student.");
    return;
  }
  await loadStudents();
};

// ---------------------------------------------------------------------------
// 7. Flagged Review Queue (Approve/Reject & Auto-Grouped Assignment)
// ---------------------------------------------------------------------------
async function loadReviews() {
  const [data, studentData] = await Promise.all([
    apiGet(`/api/reviews${courseParam("?")}`),
    apiGet(`/api/students${courseParam("?")}`),
  ]);
  document.getElementById("nav-review-badge").textContent = data.total_pending;
  const studentOptions = (studentData.students || [])
    .map((s) => `<option value="${esc(s.student_number)}">${esc(s.student_number)} — ${esc(s.student_name)}</option>`)
    .join("");

  const attEl = document.getElementById("attendance-reviews-list");
  if (!data.attendance_reviews.length) {
    attEl.innerHTML = '<div class="empty-state">No flagged student records waiting for review.</div>';
  } else {
    attEl.innerHTML = data.attendance_reviews
      .map(
        (r) => `
        <div class="review-card">
          <div class="review-left">
            ${r.review_url ? `<img class="review-thumb" src="${esc(r.review_url)}" alt="" />` : '<div class="review-thumb"></div>'}
            <div>
              <div style="font-weight:700;font-size:14px;">${esc(r.student_name)} (${esc(r.student_number)})</div>
              <div style="margin:4px 0;">${statusPill(r.status)}</div>
              <div class="mini-meta">${esc(r.lecture_title)} • ${esc(r.notes)}</div>
            </div>
          </div>
          <div class="review-actions">
            <button class="btn btn-approve btn-sm" onclick="decideReview(${r.id}, 'Approved')">Approve</button>
            <button class="btn btn-reject btn-sm" onclick="decideReview(${r.id}, 'Rejected')">Reject</button>
          </div>
        </div>
      `
      )
      .join("");
  }

  const unmEl = document.getElementById("unmatched-reviews-list");
  if (!data.unmatched_sightings.length) {
    unmEl.innerHTML = '<div class="empty-state">No unresolved unmatched sightings.</div>';
  } else {
    unmEl.innerHTML = data.unmatched_sightings
      .map(
        (s) => `
        <div class="review-card">
          <div class="review-left">
            ${s.review_url ? `<img class="review-thumb" src="${esc(s.review_url)}" alt="" />` : '<div class="review-thumb"></div>'}
            <div>
              <div style="font-weight:700;font-size:14px;">${esc(s.reason)} ${s.unmatched_ocr ? `(${esc(s.unmatched_ocr)})` : ""}</div>
              <div class="mini-meta">${esc(s.lecture_title)} • [${esc(s.timestamp)}] Frame ${s.frame} • ${s.live_faces} face(s)</div>
            </div>
          </div>
          <div class="review-actions">
            <select id="assign-select-${s.id}" class="btn-sm" data-ocr="${esc(s.unmatched_ocr || "")}" onchange="handleAssignSelectChange(this)">
              <option value="">Select student…</option>
              <option value="__ADD_NEW__">+ Add new student…</option>
              ${studentOptions}
            </select>
            <button class="btn btn-approve btn-sm" onclick="assignUnmatched(${s.id})">Assign Attended</button>
            <button class="btn btn-ghost btn-sm" onclick="dismissUnmatched(${s.id})">Dismiss</button>
          </div>
        </div>
      `
      )
      .join("");
  }
}

window.decideReview = async function (recordId, decision) {
  await apiPost(`/api/reviews/attendance/${recordId}`, { decision });
  await loadReviews();
};

window.handleAssignSelectChange = function (selectEl) {
  if (selectEl.value !== "__ADD_NEW__") return;
  const prefill = selectEl.dataset.ocr || "";
  selectEl.value = "";
  switchView("students");
  openAddStudentForm(prefill);
};

window.assignUnmatched = async function (sightingId) {
  const select = document.getElementById(`assign-select-${sightingId}`);
  const studentNumber = select ? select.value : "";
  if (!studentNumber || studentNumber === "__ADD_NEW__") return alert("Select a student first.");
  const res = await apiPost(`/api/reviews/unmatched/${sightingId}/assign${courseParam("?")}`, {
    student_number: studentNumber,
  });
  const banner = document.getElementById("review-status-banner");
  if (banner) {
    banner.textContent = `Assigned ${res.total_assigned} matching sighting(s) to ${res.student_name} and updated Face DB (${res.samples_saved} new sample(s) saved).`;
    banner.classList.remove("hidden");
  }
  await loadReviews();
};

window.dismissUnmatched = async function (sightingId) {
  await apiPost(`/api/reviews/unmatched/${sightingId}`, {});
  await loadReviews();
};

// Event Listeners
document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchView(btn.dataset.view));
});

document.querySelectorAll("[data-jump]").forEach((btn) => {
  btn.addEventListener("click", () => switchView(btn.dataset.jump));
});

document.getElementById("add-course-btn").addEventListener("click", async () => {
  const created = await apiPost("/api/courses", {
    name: `New Class ${state.courses.length + 1}`,
  });
  await loadCourses();
  selectCourse(created.id);
});

document.getElementById("refresh-all-btn").addEventListener("click", () => {
  switchView(state.activeView);
});

document.getElementById("student-search-input").addEventListener("input", (e) => {
  state.studentSearch = e.target.value;
  renderStudentsGrid();
});

document.getElementById("student-sort-select").addEventListener("change", (e) => {
  state.studentSort = e.target.value;
  renderStudentsGrid();
});

function setAddStudentMsg(text, isError = false) {
  const el = document.getElementById("add-student-msg");
  if (!el) return;
  el.textContent = text || "";
  el.classList.toggle("is-error", Boolean(isError));
}

function openAddStudentForm(prefillNumber = "") {
  const panel = document.getElementById("add-student-panel");
  const numInput = document.getElementById("new-student-number");
  const nameInput = document.getElementById("new-student-name");
  const photoInput = document.getElementById("new-student-photo");
  if (!panel || !numInput || !nameInput) return;
  panel.classList.remove("hidden");
  numInput.value = prefillNumber || "";
  nameInput.value = "";
  if (photoInput) photoInput.value = "";
  setAddStudentMsg("");
  if (prefillNumber) {
    nameInput.focus();
  } else {
    numInput.focus();
  }
}

function closeAddStudentForm() {
  const panel = document.getElementById("add-student-panel");
  if (panel) panel.classList.add("hidden");
  setAddStudentMsg("");
}

async function submitNewStudent() {
  const numInput = document.getElementById("new-student-number");
  const nameInput = document.getElementById("new-student-name");
  const photoInput = document.getElementById("new-student-photo");
  const saveBtn = document.getElementById("save-new-student-btn");
  const studentNumber = (numInput ? numInput.value : "").trim();
  const studentName = (nameInput ? nameInput.value : "").trim();

  if (!studentNumber) {
    setAddStudentMsg("Enter a student number.", true);
    if (numInput) numInput.focus();
    return;
  }
  if (!studentName) {
    setAddStudentMsg("Enter a student name.", true);
    if (nameInput) nameInput.focus();
    return;
  }

  if (saveBtn) saveBtn.disabled = true;
  setAddStudentMsg("Saving student...");
  try {
    const res = await fetch(`/api/students${courseParam("?")}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ student_number: studentNumber, student_name: studentName }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: "Could not add student." }));
      setAddStudentMsg(err.detail || "Could not add student.", true);
      return;
    }

    const photoFile = photoInput && photoInput.files ? photoInput.files[0] : null;
    if (photoFile) {
      const form = new FormData();
      form.append("file", photoFile);
      const photoRes = await fetch(`/api/students/${encodeURIComponent(studentNumber)}/anchor`, {
        method: "POST",
        body: form,
      });
      if (!photoRes.ok) {
        const pErr = await photoRes.json().catch(() => ({ detail: "Student saved, but photo upload failed." }));
        setAddStudentMsg(pErr.detail || "Student saved, but photo upload failed.", true);
        await loadStudents();
        return;
      }
    }

    closeAddStudentForm();
    await loadStudents();
  } finally {
    if (saveBtn) saveBtn.disabled = false;
  }
}

document.getElementById("open-add-student-btn").addEventListener("click", () => openAddStudentForm(""));
document.getElementById("cancel-new-student-btn").addEventListener("click", closeAddStudentForm);
document.getElementById("save-new-student-btn").addEventListener("click", submitNewStudent);
["new-student-number", "new-student-name"].forEach((id) => {
  const el = document.getElementById(id);
  if (el) {
    el.addEventListener("keydown", (e) => {
      if (e.key === "Enter") submitNewStudent();
      if (e.key === "Escape") closeAddStudentForm();
    });
  }
});

document.getElementById("class-list-upload-input").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`/api/class-list/upload${courseParam("?")}`, { method: "POST", body: form });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Upload failed" }));
    alert(err.detail || "Could not upload class list.");
    return;
  }
  const out = await res.json();
  alert(`Loaded ${out.student_count} students from ${file.name}.`);
  await loadStudents();
});

document.getElementById("scan-fps").addEventListener("input", (e) => {
  document.getElementById("scan-fps-val").textContent = e.target.value;
});

document.getElementById("scan-upload-input").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  const label = document.getElementById("upload-label");
  label.textContent = `Uploading ${file.name}...`;
  const form = new FormData();
  form.append("file", file);
  const res = await fetch("/api/videos/upload", { method: "POST", body: form });
  if (!res.ok) {
    label.textContent = "Upload failed — choose a .mp4 file";
    return;
  }
  const uploaded = await res.json();
  await loadVideos();
  document.getElementById("scan-video-select").value = uploaded.name;
  label.textContent = `Uploaded ${uploaded.name} (${uploaded.size_mb} MB)`;
});

let activeScanJobId = null;

document.getElementById("cancel-scan-btn").addEventListener("click", async () => {
  if (!activeScanJobId) return;
  const cancelBtn = document.getElementById("cancel-scan-btn");
  const msgEl = document.getElementById("scan-progress-msg");
  cancelBtn.disabled = true;
  msgEl.textContent = "Cancelling scan...";
  await apiPost(`/api/jobs/${activeScanJobId}/cancel`, {});
});

document.getElementById("start-scan-btn").addEventListener("click", async () => {
  const videoName = document.getElementById("scan-video-select").value;
  if (!videoName) return alert("Select or upload a .mp4 video first.");

  const title = document.getElementById("scan-title").value;
  const sampleFps = parseInt(document.getElementById("scan-fps").value, 10) || 1;
  const btn = document.getElementById("start-scan-btn");
  const cancelBtn = document.getElementById("cancel-scan-btn");
  const panel = document.getElementById("scan-progress-panel");
  const msgEl = document.getElementById("scan-progress-msg");
  const pctEl = document.getElementById("scan-progress-pct");
  const fillEl = document.getElementById("scan-progress-fill");

  btn.disabled = true;
  cancelBtn.disabled = false;
  cancelBtn.classList.remove("hidden");
  panel.classList.remove("hidden");
  fillEl.style.width = "0%";
  pctEl.textContent = "0%";
  msgEl.textContent = "Starting scan...";

  const { job_id } = await apiPost("/api/scan", {
    video_name: videoName,
    sample_fps: sampleFps,
    title,
    course_id: state.activeCourseId,
  });
  activeScanJobId = job_id;

  const timer = setInterval(async () => {
    const job = await apiGet(`/api/jobs/${job_id}`);
    fillEl.style.width = `${job.progress}%`;
    pctEl.textContent = `${job.progress}%`;
    msgEl.textContent = job.message;

    if (job.status === "completed") {
      clearInterval(timer);
      activeScanJobId = null;
      btn.disabled = false;
      cancelBtn.classList.add("hidden");
      state.selectedLectureId = job.lecture_id;
      switchView("lectures");
    } else if (job.status === "cancelled") {
      clearInterval(timer);
      activeScanJobId = null;
      btn.disabled = false;
      cancelBtn.classList.add("hidden");
      fillEl.style.width = "0%";
      msgEl.textContent = "Scan cancelled — no lecture was saved.";
    } else if (job.status === "failed") {
      clearInterval(timer);
      activeScanJobId = null;
      btn.disabled = false;
      cancelBtn.classList.add("hidden");
      alert(`Scan failed: ${job.message}`);
    }
  }, 500);
});

function applySidebarState(collapsed) {
  const shell = document.querySelector(".app-shell");
  const btn = document.getElementById("sidebar-toggle-btn");
  if (!shell || !btn) return;
  shell.classList.toggle("sidebar-collapsed", collapsed);
  btn.textContent = collapsed ? "›" : "‹";
  btn.title = collapsed ? "Expand sidebar" : "Collapse sidebar";
}

document.getElementById("sidebar-toggle-btn").addEventListener("click", () => {
  const shell = document.querySelector(".app-shell");
  const collapsed = !shell.classList.contains("sidebar-collapsed");
  applySidebarState(collapsed);
  localStorage.setItem("face_id_sidebar_collapsed", collapsed ? "1" : "0");
});

window.openStudentAppearances = async function (studentNumber, studentName) {
  const modal = document.getElementById("appearances-modal");
  const listEl = document.getElementById("appearances-list");
  const vid = document.getElementById("student-appearance-video");
  document.getElementById("appearances-title").textContent = `${studentName} (${studentNumber}) — Video Appearances`;
  document.getElementById("appearances-subtitle").textContent = "Click any timestamp below to jump straight to that moment";
  document.getElementById("student-video-clock").textContent = "00:00";
  document.getElementById("student-video-status").textContent = "Loading appearances...";
  vid.removeAttribute("src");
  vid.load();
  modal.classList.remove("hidden");

  const data = await apiGet(`/api/students/${encodeURIComponent(studentNumber)}/appearances${courseParam("?")}`);
  const apps = data.appearances || [];
  if (!apps.length) {
    listEl.innerHTML = '<div class="empty-state">No video appearances recorded for this student yet.</div>';
    document.getElementById("student-video-status").textContent = "No video appearances found";
    return;
  }

  // Load the first appearance video by default
  vid.src = apps[0].video_url;
  document.getElementById("student-video-status").textContent = `Loaded ${apps[0].lecture_title} — select a timestamp`;

  listEl.innerHTML = apps
    .map((ap) => {
      const chips = (ap.events || []).length
        ? ap.events
            .map(
              (ev) =>
                `<button class="time-chip" onclick="playStudentAppearance('${esc(ap.video_url)}', ${ev.seconds}, '${esc(ap.lecture_title)}', '${esc(ev.event_type)}')">${esc(ev.timestamp)} • ${esc(ev.event_type)}${ev.score ? ` (${esc(ev.score)})` : ""}</button>`
            )
            .join("")
        : '<span class="mini-meta">Marked attended (no timestamp recorded)</span>';
      return `
        <div class="appearance-row">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <div>
              <strong>${esc(ap.lecture_title)}</strong>
              <span class="mini-meta"> • ${esc(ap.video_name)}</span>
            </div>
            ${statusPill(ap.status)}
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">${chips}</div>
        </div>
      `;
    })
    .join("");
};

window.playStudentAppearance = function (videoUrl, seconds, lectureTitle, eventType) {
  const vid = document.getElementById("student-appearance-video");
  const statusEl = document.getElementById("student-video-status");
  const seekAndPlay = () => {
    vid.currentTime = seconds;
    vid.play().catch(() => {});
  };
  if (vid.getAttribute("src") !== videoUrl) {
    vid.src = videoUrl;
    vid.addEventListener("loadedmetadata", seekAndPlay, { once: true });
  } else {
    seekAndPlay();
  }
  statusEl.textContent = `${lectureTitle} • ${eventType} at ${formatClock(seconds)}`;
};

document.getElementById("student-appearance-video").addEventListener("timeupdate", (e) => {
  document.getElementById("student-video-clock").textContent = formatClock(e.target.currentTime);
});

document.getElementById("close-appearances-btn").addEventListener("click", () => {
  const vid = document.getElementById("student-appearance-video");
  vid.pause();
  document.getElementById("appearances-modal").classList.add("hidden");
});

document.getElementById("appearances-modal").addEventListener("click", (e) => {
  if (e.target.id === "appearances-modal") {
    document.getElementById("close-appearances-btn").click();
  }
});

// Initial load
(async () => {
  applySidebarState(localStorage.getItem("face_id_sidebar_collapsed") === "1");
  await loadCourses();
  await loadOverview();
})();
