/* ShortsRank — Vertical Ranking & Facts Shorts Studio (RankReel Edition) */
"use strict";

const $ = (id) => document.getElementById(id);

const FONT_FAMILIES = {
  Archivo: '"Arial Black", Arial, sans-serif',
  Rubik: '"Segoe UI", Arial, sans-serif',
  Anton: '"Impact", "Arial Narrow", sans-serif',
  Bebas: '"Impact", "Arial Narrow", sans-serif',
};

const CAPTION_PRESETS = {
  clean: {
    font: "Archivo",
    size: 74,
    wordsPerLine: 3,
    heightPct: 74,
    outline: 9,
    backing: "none",
    textColor: "#FFFFFF",
    spokenColor: "#FFD21F",
    outlineColor: "#000000",
    backingColor: "#000000",
    uppercase: true,
    dropShadow: true,
  },
  karaoke: {
    font: "Rubik",
    size: 68,
    wordsPerLine: 4,
    heightPct: 74,
    outline: 7,
    backing: "word",
    textColor: "#FFFFFF",
    spokenColor: "#F43F6B",
    outlineColor: "#000000",
    backingColor: "#FFD21F",
    uppercase: true,
    dropShadow: true,
  },
  boxed: {
    font: "Anton",
    size: 66,
    wordsPerLine: 4,
    heightPct: 74,
    outline: 0,
    backing: "bar",
    textColor: "#FFFFFF",
    spokenColor: "#FFD21F",
    outlineColor: "#000000",
    backingColor: "#000000",
    uppercase: true,
    dropShadow: false,
  },
  minimal: {
    font: "Bebas",
    size: 60,
    wordsPerLine: 5,
    heightPct: 74,
    outline: 0,
    backing: "none",
    textColor: "#F2F2F5",
    spokenColor: "#F2F2F5",
    outlineColor: "#000000",
    backingColor: "#000000",
    uppercase: false,
    dropShadow: true,
  },
};

const state = {
  clips: [],
  selectedClipId: null,
  history: [],
  projectMedia: [],
  samples: [],
  voiceover: null, // { filename, audio_url, duration, name, words }
  script:
    "Starting at number five, giant squids have eyes the size of dinner plates to spot prey in pitch black water. Number four, only five percent of our oceans have ever been mapped by sonar. Number three, the Mariana Trench plunges nearly eleven kilometers straight down. Number two, underwater waterfalls cascade beneath the ocean surface. And at number one, ocean plankton produces over half of Earth's oxygen.",
  voice: "en-US-AndrewMultilingualNeural",
  voiceRate: 1.05,
  voMix: 1.0,
  ranking: {
    enabled: true,
    showBadge: true,
    showSegmentLabel: true,
    segmentSize: 44,
    segmentHeightPct: 62,
    showCountdown: true,
    listSize: 44,
    listLineSpace: 6,
    listTextColor: "#FFFFFF",
  },
  captions: {
    enabled: true,
    preset: "clean",
    ...CAPTION_PRESETS.clean,
    cues: [], // { start, end, text }
  },
  canvas: {
    fit: "fill",
    bgColor: "#000000",
  },
  hookTitle: {
    enabled: true,
    text: "Top 5 ocean facts",
    highlightedIndices: [1],
    font: "Archivo",
    size: 82,
    heightPct: 18,
    holdSec: 0,
    outline: 8,
    textColor: "#FFFFFF",
    highlightColor: "#FFD21F",
  },
  timeline: {
    zoom: 1.0,
    currentTime: 0,
    playing: false,
    previewMuted: false,
    rafId: null,
    lastTick: 0,
    activeMediaKey: null,
    dragClipId: null,
  },
  recorder: {
    active: false,
    mediaRecorder: null,
  },
  overlayCache: {
    hookKey: "",
    badgeKey: "",
    cdKey: "",
    segKey: "",
    capKey: "",
  },
  toastTimer: null,
};

function uid(prefix = "clip") {
  return `${prefix}_${Math.random().toString(36).slice(2, 9)}`;
}

const EMOJI_RE = /(\p{Extended_Pictographic}(?:\uFE0F|\u200D\p{Extended_Pictographic})*)/gu;

function formatWithEmoji(text) {
  return String(text || "")
    .split(EMOJI_RE)
    .map((part, idx) => (idx % 2 === 1 ? `<span class="sr-emoji">${escapeHtml(part)}</span>` : escapeHtml(part)))
    .join("");
}

function escapeHtml(text) {
  return String(text || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function showToast(msg) {
  const el = $("srToast");
  if (!el) return;
  el.textContent = msg;
  el.classList.add("is-visible");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => el.classList.remove("is-visible"), 3000);
}

function formatTime(sec, withMs = false) {
  const s = Math.max(0, Number(sec) || 0);
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  if (withMs) {
    return `${mins}:${rem.toFixed(2).padStart(5, "0")}`;
  }
  return `${mins}:${String(Math.floor(rem)).padStart(2, "0")}`;
}

function getTotalDuration() {
  return state.clips.reduce((acc, c) => acc + Math.max(0.4, Number(c.duration) || 3.0), 0);
}

function getClipSegments() {
  let cursor = 0;
  return state.clips.map((clip, idx) => {
    const dur = Math.max(0.4, Number(clip.duration) || 3.0);
    const seg = { clip, idx, start: cursor, end: cursor + dur };
    cursor += dur;
    return seg;
  });
}

function getActiveSegment(t) {
  const segs = getClipSegments();
  if (!segs.length) return null;
  for (const seg of segs) {
    if (t >= seg.start && t < seg.end) return seg;
  }
  return segs[segs.length - 1];
}

function updateTopMeta() {
  const total = getTotalDuration();
  const tlLabel = `${state.clips.length} clip${state.clips.length === 1 ? "" : "s"} · ${formatTime(total)}`;
  $("srTopMeta").textContent = `${tlLabel} · 1080×1920 · fast FFmpeg render`;
  $("srTlMeta").textContent = tlLabel;
  $("srRenderBtn").disabled = state.clips.length === 0;
  const covered = Boolean(state.voiceover && total >= (state.voiceover.duration || 0) - 0.15 && state.clips.length > 0);
  $("srNarrationCoveredBadge").hidden = !covered;
}

/* ---------------- Tabs & Controls ---------------- */
function syncThemeIcons() {
  const isDark = document.documentElement.classList.contains("dark");
  const sun = $("srThemeSunIcon");
  const moon = $("srThemeMoonIcon");
  if (sun) sun.hidden = !isDark;
  if (moon) moon.hidden = isDark;
}

function initTabs() {
  syncThemeIcons();
  const themeBtn = $("srThemeToggleBtn");
  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const nextDark = !document.documentElement.classList.contains("dark");
      document.documentElement.classList.toggle("dark", nextDark);
      localStorage.setItem("shortcraft_theme", nextDark ? "dark" : "light");
      syncThemeIcons();
    });
  }
  document.querySelectorAll("[data-left-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.leftTab;
      document.querySelectorAll("[data-left-tab]").forEach((b) => b.classList.toggle("is-active", b === btn));
      document.querySelectorAll("[data-left-panel]").forEach((p) => p.classList.toggle("is-active", p.dataset.leftPanel === target));
    });
  });

  document.querySelectorAll("[data-media-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.mediaTab;
      document.querySelectorAll("[data-media-tab]").forEach((b) => b.classList.toggle("is-active", b === btn));
      document.querySelectorAll("[data-media-panel]").forEach((p) => p.classList.toggle("is-active", p.dataset.mediaPanel === target));
    });
  });

  document.querySelectorAll("[data-right-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.rightTab;
      document.querySelectorAll("[data-right-tab]").forEach((b) => b.classList.toggle("is-active", b === btn));
      document.querySelectorAll("[data-right-panel]").forEach((p) => p.classList.toggle("is-active", p.dataset.rightPanel === target));
    });
  });
}

function updateScriptStats() {
  const raw = $("srScriptInput").value;
  state.script = raw;
  const text = raw.trim();
  const words = text ? text.split(/\s+/).length : 0;
  const estSec = Math.round((words / 2.6) / (state.voiceRate || 1));
  $("srScriptStats").textContent = `${words} words · ~${formatTime(estSec)} spoken · ${raw.length}/5000`;
}

/* ---------------- Media Library & Timeline Clips ---------------- */
function addMediaAssetToProject(item) {
  if (!state.projectMedia.some((m) => m.filename === item.filename)) {
    state.projectMedia.unshift({ ...item, source: item.source || "upload" });
    renderProjectMedia();
  }
}

function pushHistory() {
  state.history.push({
    clips: state.clips.map((c) => ({ ...c })),
    selectedClipId: state.selectedClipId,
    currentTime: state.timeline.currentTime,
  });
  if (state.history.length > 50) state.history.shift();
  const btn = $("srUndoBtn");
  if (btn) btn.disabled = false;
}

function undoLastClipAction() {
  if (!state.history.length) {
    showToast("Nothing to undo");
    return;
  }
  const snap = state.history.pop();
  state.clips = snap.clips;
  state.selectedClipId = snap.selectedClipId;
  state.timeline.currentTime = Math.max(0, Math.min(getTotalDuration(), snap.currentTime || 0));
  state.timeline.activeMediaKey = null;
  invalidateOverlayCache();
  renderAll();
  const btn = $("srUndoBtn");
  if (btn) btn.disabled = state.history.length === 0;
  showToast("Undid last clip change");
}

function addClipToTimeline(item, opts = {}) {
  pushHistory();
  const clip = {
    id: uid("clip"),
    filename: item.filename,
    name: item.name || item.label || item.filename,
    kind: item.kind || "video",
    url: item.url,
    thumb_url: item.thumb_url || item.url,
    rank: opts.rank ?? (state.clips.length + 1),
    label: opts.label ?? (item.label || item.name || `Clip ${state.clips.length + 1}`),
    duration: Math.max(0.5, Number(opts.duration ?? item.duration) || 3.0),
    trim_start: 0,
    speed: Number(opts.speed) || 1,
    muted: opts.muted ?? true,
  };
  state.clips.push(clip);
  state.selectedClipId = clip.id;
  invalidateOverlayCache();
  renderAll();
  return clip;
}

function renderMediaTiles(container, items, isSample = false) {
  if (!container) return;
  if (!items.length) {
    container.innerHTML = isSample
      ? `<div class="sr-empty-dashed" style="grid-column:1/-1;">Loading starter clips...</div>`
      : `<div class="sr-empty-dashed" style="grid-column:1/-1;">Generated, uploaded and imported media collects here.</div>`;
    return;
  }
  container.innerHTML = items
    .map(
      (item, idx) => `
      <div class="sr-media-tile">
        <div class="sr-media-thumb-wrap">
          <img class="sr-media-thumb" src="${escapeHtml(item.thumb_url || item.url)}" alt="${escapeHtml(item.name || item.label)}" loading="lazy" />
          <span class="sr-media-source-pill">${escapeHtml(item.source || (isSample ? "sample" : "upload"))}</span>
        </div>
        <div class="sr-media-foot">
          <div class="sr-media-meta">
            <div class="sr-media-name" title="${escapeHtml(item.name || item.label)}">${escapeHtml(item.label || item.name)}</div>
            <div class="sr-media-dur">${formatTime(item.duration || 3)}</div>
          </div>
          <button type="button" class="sr-add-pill" data-add-media-idx="${idx}">Add</button>
          ${
            !isSample
              ? `<button type="button" class="sr-trash-btn" data-remove-media-idx="${idx}" title="Remove from project" aria-label="Remove from project">
                   <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>
                 </button>`
              : ""
          }
        </div>
      </div>`
    )
    .join("");

  container.querySelectorAll("[data-add-media-idx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const item = items[Number(btn.dataset.addMediaIdx)];
      if (item) {
        addClipToTimeline(item, { rank: item.rank, label: item.label || item.name, duration: item.duration });
        showToast(`Added "${item.label || item.name}" to timeline`);
      }
    });
  });

  container.querySelectorAll("[data-remove-media-idx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.removeMediaIdx);
      state.projectMedia.splice(idx, 1);
      renderProjectMedia();
    });
  });
}

function renderSamplesGrid() {
  renderMediaTiles($("srSamplesGrid"), state.samples, true);
}

function renderProjectMedia() {
  $("srProjectMediaCount").textContent = `${state.projectMedia.length} item${state.projectMedia.length === 1 ? "" : "s"}`;
  renderMediaTiles($("srProjectMediaGrid"), state.projectMedia, false);
}

async function fetchSamples() {
  try {
    const res = await fetch("/api/shortsrank/samples");
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Could not load sample clips");
    state.samples = (data.samples || []).map((s) => ({ ...s, source: "sample" }));
    renderSamplesGrid();
    return state.samples;
  } catch (err) {
    showToast(err.message);
    return [];
  }
}

async function loadTop5Demo() {
  const btn = $("srLoadDemoBtn");
  btn.disabled = true;
  btn.textContent = "Loading...";
  try {
    const samples = state.samples.length ? state.samples : await fetchSamples();
    if (!samples.length) return;
    state.clips = [];
    samples.forEach((s) => {
      addMediaAssetToProject({ ...s, source: "sample" });
      state.clips.push({
        id: uid("clip"),
        filename: s.filename,
        name: s.name || s.label,
        kind: s.kind || "video",
        url: s.url,
        thumb_url: s.thumb_url || s.url,
        rank: s.rank,
        label: s.label,
        duration: Number(s.duration) || 3.0,
        trim_start: 0,
        muted: true,
      });
    });
    state.ranking.enabled = true;
    $("srRankingEnabled").checked = true;
    state.selectedClipId = state.clips[0]?.id || null;
    state.timeline.currentTime = 0;
    state.timeline.activeMediaKey = null;
    invalidateOverlayCache();
    generateCaptionsFromScript(true);
    renderAll();
    showToast("Loaded Top 5 demo project");
  } finally {
    btn.disabled = false;
    btn.textContent = "Load Top 5 Demo";
  }
}

async function generateAiShot() {
  const prompt = ($("srAiPromptInput").value || "").trim() || "Deep ocean wave";
  const theme = $("srAiThemeSelect").value;
  const btn = $("srAiGenBtn");
  btn.disabled = true;
  btn.textContent = "Generating...";
  try {
    const res = await fetch("/api/shortsrank/generate-ai", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt, theme, duration: 3.0 }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "AI generation failed");
    addMediaAssetToProject({ ...data, source: "ai" });
    addClipToTimeline(data);
    showToast(`Generated "${data.name}"`);
  } catch (err) {
    showToast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Generate AI Shot";
  }
}

async function uploadMediaFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  for (const file of files) {
    const fd = new FormData();
    fd.append("file", file);
    try {
      showToast(`Uploading ${file.name}...`);
      const res = await fetch("/api/shortsrank/upload-media", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Upload failed");
      addMediaAssetToProject({ ...data, source: "upload" });
      addClipToTimeline(data);
      showToast(`Added ${data.name}`);
    } catch (err) {
      showToast(err.message);
    }
  }
}

async function importLinkUrl() {
  const input = $("srImportUrlInput");
  const url = input.value.trim();
  if (!url) {
    showToast("Paste a public media link first.");
    return;
  }
  const btn = $("srImportUrlBtn");
  btn.disabled = true;
  btn.textContent = "Importing...";
  try {
    const res = await fetch("/api/shortsrank/import-link", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const msg = data.title && data.detail ? `${data.title}: ${data.detail}` : (data.detail || "Import failed");
      throw new Error(msg);
    }
    addMediaAssetToProject({ ...data, source: "link" });
    addClipToTimeline(data);
    input.value = "";
    showToast(`Imported "${data.name}"`);
  } catch (err) {
    showToast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Import";
  }
}

/* ---------------- Voiceover (AI Read / Record / Upload) ---------------- */
function setVoiceoverTrack(vo) {
  state.voiceover = vo;
  const emptyArea = $("srVoEmptyArea");
  const loadedCard = $("srVoLoadedCard");
  const audioEl = $("srVoAudioControls");
  if (vo && vo.audio_url) {
    audioEl.src = vo.audio_url;
    $("srVoLoadedName").textContent = vo.name || vo.filename;
    $("srVoLoadedDur").textContent = formatTime(vo.duration);
    emptyArea.hidden = true;
    loadedCard.hidden = false;
    $("srGenCaptionsBtn").textContent = "Regenerate captions";
    $("srCapNotice").hidden = true;
  } else {
    audioEl.pause();
    audioEl.removeAttribute("src");
    emptyArea.hidden = false;
    loadedCard.hidden = true;
    $("srGenCaptionsBtn").textContent = "Generate captions";
    $("srCapNotice").hidden = false;
  }
  renderTimeline();
}

async function generateTtsVoiceover() {
  const text = $("srScriptInput").value.trim();
  if (!text) {
    showToast("Enter a narration script first.");
    return;
  }
  const btn = $("srTtsBtn");
  btn.disabled = true;
  btn.textContent = "Generating...";
  try {
    const res = await fetch("/api/shortsrank/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text,
        voice: $("srVoiceSelect").value,
        rate: Number($("srVoiceRate").value),
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Voiceover failed");
    setVoiceoverTrack({
      filename: data.filename,
      audio_url: data.audio_url,
      duration: data.duration,
      words: data.words || [],
      name: `AI (${$("srVoiceSelect").selectedOptions[0].text.split("·")[0].trim()})`,
    });
    generateCaptionsFromScript(true);
    showToast(`Voiceover ready (${data.duration.toFixed(1)}s)`);
  } catch (err) {
    showToast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Generate voiceover";
  }
}

async function toggleMicRecording() {
  const btn = $("srRecordBtn");
  if (state.recorder.active && state.recorder.mediaRecorder) {
    state.recorder.mediaRecorder.stop();
    state.recorder.active = false;
    btn.querySelector("span").textContent = "Record your read";
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const chunks = [];
    const mr = new MediaRecorder(stream);
    mr.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) chunks.push(ev.data);
    };
    mr.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      const blob = new Blob(chunks, { type: mr.mimeType || "audio/webm" });
      const file = new File([blob], "recorded_voiceover_audio.webm", { type: blob.type });
      await uploadVoiceoverFile(file, "Mic read");
    };
    state.recorder.mediaRecorder = mr;
    state.recorder.active = true;
    mr.start();
    btn.querySelector("span").textContent = "Stop recording";
    showToast("Recording microphone... click Stop recording when finished.");
  } catch (_) {
    showToast("Microphone permission unavailable.");
  }
}

async function uploadVoiceoverFile(file, labelOverride = null) {
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    const res = await fetch("/api/shortsrank/upload-media", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Audio upload failed");
    setVoiceoverTrack({
      filename: data.filename,
      audio_url: data.url,
      duration: data.duration || 5.0,
      words: [],
      name: labelOverride || file.name,
    });
    generateCaptionsFromScript(true);
    showToast(`Voiceover loaded (${(data.duration || 5.0).toFixed(1)}s)`);
  } catch (err) {
    showToast(err.message);
  }
}

/* ---------------- Ranking List & Captions ---------------- */
function renderRankList() {
  const list = $("srRankList");
  $("srRankCountLabel").textContent = `${state.clips.length} item${state.clips.length === 1 ? "" : "s"}`;
  $("srShuffleRanksBtn").disabled = state.clips.length < 2;
  if (!state.clips.length) {
    list.innerHTML = `<div class="sr-empty-dashed">Add clips in Media or click Load Top 5 Demo.</div>`;
    return;
  }
  list.innerHTML = state.clips
    .map(
      (c, idx) => `
      <div class="sr-rank-row ${c.id === state.selectedClipId ? "is-selected" : ""}" data-rank-row="${c.id}">
        <span class="sr-rank-idx">${String(idx + 1).padStart(2, "0")}</span>
        <img class="sr-rank-thumb" src="${escapeHtml(c.thumb_url || c.url)}" alt="" />
        <span class="sr-rank-pill-wrap">#<input class="sr-rank-num-input" type="number" min="1" max="99" value="${c.rank}" data-rank-num="${c.id}" aria-label="Rank number" /></span>
        <input class="sr-rank-label-input" type="text" placeholder="Label, e.g. Close call" value="${escapeHtml(c.label)}" data-rank-label="${c.id}" aria-label="Segment label" />
        <span class="sr-sublabel">${formatTime(c.duration)}</span>
      </div>`
    )
    .join("");

  const selectRankRowInPlace = (clipId) => {
    state.selectedClipId = clipId;
    list.querySelectorAll("[data-rank-row]").forEach((r) => {
      r.classList.toggle("is-selected", r.dataset.rankRow === clipId);
    });
    const seg = getClipSegments().find((s) => s.clip.id === clipId);
    if (seg) {
      state.timeline.currentTime = seg.start + 0.02;
      updatePlayheadUI();
      updateStageOverlays();
    }
    renderTimeline();
    updateClipInspector();
    updateStageMedia();
  };

  list.querySelectorAll("[data-rank-num]").forEach((inp) => {
    let pushed = false;
    inp.addEventListener("click", (e) => e.stopPropagation());
    inp.addEventListener("focus", () => {
      pushed = false;
      selectRankRowInPlace(inp.dataset.rankNum);
    });
    inp.addEventListener("input", () => {
      const clip = state.clips.find((c) => c.id === inp.dataset.rankNum);
      if (clip) {
        if (!pushed) {
          pushHistory();
          pushed = true;
        }
        clip.rank = Math.max(1, parseInt(inp.value, 10) || 1);
        invalidateOverlayCache();
        updateStageOverlays();
        renderTimeline();
      }
    });
  });

  list.querySelectorAll("[data-rank-label]").forEach((inp) => {
    let pushed = false;
    inp.addEventListener("click", (e) => e.stopPropagation());
    inp.addEventListener("focus", () => {
      pushed = false;
      selectRankRowInPlace(inp.dataset.rankLabel);
    });
    inp.addEventListener("input", () => {
      const clip = state.clips.find((c) => c.id === inp.dataset.rankLabel);
      if (clip) {
        if (!pushed) {
          pushHistory();
          pushed = true;
        }
        clip.label = inp.value;
        invalidateOverlayCache();
        updateStageOverlays();
        renderTimeline();
      }
    });
  });

  list.querySelectorAll("[data-rank-row]").forEach((row) => {
    row.addEventListener("click", (e) => {
      if (e.target && e.target.closest("input")) return;
      selectRankRowInPlace(row.dataset.rankRow);
    });
  });
}

function generateCaptionsFromScript(silent = false) {
  const words = ($("srScriptInput").value || "").trim().split(/\s+/).filter(Boolean);
  if (!words.length) {
    state.captions.cues = [];
    renderCueList();
    invalidateOverlayCache();
    updateStageOverlays();
    return;
  }
  const voDur = state.voiceover?.duration || 0;
  const tlDur = getTotalDuration();
  const span = voDur > 0.5 ? voDur : Math.max(tlDur, words.length / 2.6);
  const wpl = Math.max(1, Number(state.captions.wordsPerLine) || 3);
  const chunks = [];
  for (let i = 0; i < words.length; i += wpl) {
    chunks.push(words.slice(i, i + wpl).join(" "));
  }
  const totalChars = chunks.reduce((a, b) => a + b.length, 0) || 1;
  let cursor = 0;
  state.captions.cues = chunks.map((text) => {
    const dur = Math.max(0.45, (text.length / totalChars) * span);
    const cue = { start: Number(cursor.toFixed(2)), end: Number((cursor + dur).toFixed(2)), text };
    cursor += dur;
    return cue;
  });
  renderCueList();
  invalidateOverlayCache();
  updateStageOverlays();
  if (!silent) showToast(`Generated ${state.captions.cues.length} caption lines`);
}

function renderCueList() {
  const box = $("srCueList");
  const totalWords = state.captions.cues.reduce((sum, c) => sum + (c.text.trim() ? c.text.trim().split(/\s+/).length : 0), 0);
  $("srCapSummaryText").textContent = `${state.captions.cues.length} line${state.captions.cues.length === 1 ? "" : "s"} · ${totalWords} words`;
  if (!state.captions.cues.length) {
    box.innerHTML = `<div class="sr-empty-dashed">Click "Generate captions" to slice your script into timed lines.</div>`;
    return;
  }
  box.innerHTML = state.captions.cues
    .map(
      (cue, idx) => `
      <div class="sr-caption-cue" data-cue-seek="${cue.start}">
        <span class="sr-caption-cue-time">${formatTime(cue.start, true)}</span>
        <input type="text" value="${escapeHtml(cue.text)}" data-cue-idx="${idx}" />
      </div>`
    )
    .join("");

  box.querySelectorAll("[data-cue-seek]").forEach((row) => {
    row.addEventListener("click", (e) => {
      if (e.target.tagName === "INPUT") return;
      seekTo(Number(row.dataset.cueSeek) + 0.02);
    });
  });

  box.querySelectorAll("[data-cue-idx]").forEach((inp) => {
    inp.addEventListener("input", () => {
      const idx = Number(inp.dataset.cueIdx);
      if (state.captions.cues[idx]) {
        state.captions.cues[idx].text = inp.value;
        invalidateOverlayCache();
        updateStageOverlays();
      }
    });
  });
}

function downloadSrtFile() {
  if (!state.captions.cues.length) {
    showToast("Generate captions first.");
    return;
  }
  const toSrtTime = (s) => {
    const ms = Math.round(Math.max(0, s) * 1000);
    const h = Math.floor(ms / 3600000);
    const m = Math.floor((ms % 3600000) / 60000);
    const sec = Math.floor((ms % 60000) / 1000);
    const rem = ms % 1000;
    return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")},${String(rem).padStart(3, "0")}`;
  };
  const body = state.captions.cues
    .map((c, idx) => `${idx + 1}\n${toSrtTime(c.start)} --> ${toSrtTime(c.end)}\n${state.captions.uppercase ? c.text.toUpperCase() : c.text}\n`)
    .join("\n");
  const blob = new Blob([body], { type: "text/plain;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "shortsrank_captions.srt";
  a.click();
  URL.revokeObjectURL(a.href);
}

function applyCaptionPreset(name) {
  const p = CAPTION_PRESETS[name];
  if (!p) return;
  state.captions.preset = name;
  Object.assign(state.captions, p);
  syncCaptionStyleControls();
  generateCaptionsFromScript(true);
  invalidateOverlayCache();
  updateStageOverlays();
}

function syncCaptionStyleControls() {
  const c = state.captions;
  document.querySelectorAll("[data-cap-preset]").forEach((b) => b.classList.toggle("is-active", b.dataset.capPreset === c.preset));
  document.querySelectorAll("#srCapFontSeg [data-cap-font]").forEach((b) => b.classList.toggle("is-active", b.dataset.capFont === c.font));
  document.querySelectorAll("#srCapBackingSeg [data-cap-backing]").forEach((b) => b.classList.toggle("is-active", b.dataset.capBacking === c.backing));

  $("srCapSize").value = c.size;
  $("srCapSizeVal").textContent = String(c.size);
  $("srCapWordsPerLine").value = c.wordsPerLine;
  $("srCapWordsVal").textContent = String(c.wordsPerLine);
  $("srCapHeight").value = c.heightPct;
  $("srCapHeightVal").textContent = `${c.heightPct}%`;
  $("srCapOutline").value = c.outline;
  $("srCapOutlineVal").textContent = String(c.outline);

  $("srCapTextColor").value = c.textColor;
  $("srCapTextHex").textContent = c.textColor.toUpperCase();
  $("srCapSpokenColor").value = c.spokenColor;
  $("srCapSpokenHex").textContent = c.spokenColor.toUpperCase();
  $("srCapOutlineColor").value = c.outlineColor;
  $("srCapOutlineHex").textContent = c.outlineColor.toUpperCase();
  $("srCapBackingColor").value = c.backingColor;
  $("srCapBackingHex").textContent = c.backingColor.toUpperCase();

  $("srCapOutlineRow").hidden = c.outline <= 0;
  $("srCapBackingRow").hidden = c.backing === "none";
  $("srCapUppercase").checked = c.uppercase;
  $("srCapDropShadow").checked = c.dropShadow;
}

/* ---------------- Hook Title Word Highlight Pills ---------------- */
function renderWordChips() {
  const box = $("srWordChips");
  const words = (state.hookTitle.text || "").trim().split(/\s+/).filter(Boolean);
  const hlSet = new Set(state.hookTitle.highlightedIndices);
  if (!words.length) {
    box.innerHTML = `<span class="sr-help-sm">Type a hook title above to highlight words.</span>`;
    return;
  }
  box.innerHTML = words
    .map((w, idx) => {
      const active = hlSet.has(idx);
      return `<button type="button" class="sr-word-chip ${active ? "is-highlighted" : ""}" data-hl-idx="${idx}">${escapeHtml(w)}</button>`;
    })
    .join("");

  box.querySelectorAll("[data-hl-idx]").forEach((chip) => {
    chip.addEventListener("click", () => {
      const idx = Number(chip.dataset.hlIdx);
      const pos = state.hookTitle.highlightedIndices.indexOf(idx);
      if (pos >= 0) {
        state.hookTitle.highlightedIndices.splice(pos, 1);
      } else {
        state.hookTitle.highlightedIndices.push(idx);
      }
      renderWordChips();
      invalidateOverlayCache();
      updateStageOverlays();
    });
  });
}

/* ---------------- Center 9:16 Stage Preview (with DOM diff caching) ---------------- */
function invalidateOverlayCache() {
  state.overlayCache.hookKey = "";
  state.overlayCache.badgeKey = "";
  state.overlayCache.cdKey = "";
  state.overlayCache.segKey = "";
  state.overlayCache.capKey = "";
}

function updateStageMedia() {
  const video = $("srStageVideo");
  const img = $("srStageImg");
  const empty = $("srStageEmpty");
  const layer = $("srStageMediaLayer");
  layer.style.background = state.canvas.bgColor;

  const seg = getActiveSegment(state.timeline.currentTime);
  if (!seg) {
    video.hidden = true;
    img.hidden = true;
    empty.hidden = false;
    return;
  }

  empty.hidden = true;
  const { clip, start } = seg;
  const spd = Number(clip.speed) || 1;
  const localT = Math.max(0, state.timeline.currentTime - start) * spd + (clip.trim_start || 0);
  const fitClass = state.canvas.fit === "fit" ? "is-fit" : "is-fill";
  video.className = `sr-stage-video ${fitClass}`;
  img.className = `sr-stage-img ${fitClass}`;

  const key = `${clip.id}:${clip.url}`;
  if (clip.kind === "image") {
    video.pause();
    video.hidden = true;
    img.hidden = false;
    if (img.getAttribute("src") !== clip.url) img.src = clip.url;
    state.timeline.activeMediaKey = key;
  } else {
    img.hidden = true;
    video.hidden = false;
    if (state.timeline.activeMediaKey !== key) {
      video.src = clip.url;
      state.timeline.activeMediaKey = key;
    }
    video.muted = state.timeline.previewMuted || clip.muted;
    video.playbackRate = spd;
    if (Math.abs((video.currentTime || 0) - localT) > 0.26) {
      try {
        video.currentTime = localT;
      } catch (_) {}
    }
    if (state.timeline.playing && video.paused) {
      video.play().catch(() => {});
    } else if (!state.timeline.playing && !video.paused) {
      video.pause();
    }
  }
}

function updateStageOverlays() {
  const frame = $("srPhoneFrame");
  const scaleFactor = (frame?.clientWidth || 276) / 1080;
  const t = state.timeline.currentTime;
  const seg = getActiveSegment(t);

  // 1. Hook Title
  const hookEl = $("srOverlayHook");
  const ht = state.hookTitle;
  const holdActive = state.ranking.enabled || ht.holdSec <= 0 || t <= ht.holdSec;
  const hookVisible = ht.enabled && state.clips.length > 0 && holdActive && Boolean(ht.text.trim());
  const hookKey = hookVisible
    ? `${ht.text}|${ht.highlightedIndices.join(",")}|${ht.font}|${ht.size}|${ht.heightPct}|${ht.outline}|${ht.textColor}|${ht.highlightColor}|${scaleFactor.toFixed(3)}`
    : "off";
  if (state.overlayCache.hookKey !== hookKey) {
    state.overlayCache.hookKey = hookKey;
    hookEl.hidden = !hookVisible;
    if (hookVisible) {
      hookEl.style.fontFamily = FONT_FAMILIES[ht.font] || FONT_FAMILIES.Archivo;
      hookEl.style.fontWeight = ht.font === "Rubik" ? "700" : "400";
      hookEl.style.fontSize = `${(ht.size * scaleFactor).toFixed(2)}px`;
      hookEl.style.top = `${ht.heightPct}%`;
      const px = Math.max(0, (ht.outline * scaleFactor * 1.15).toFixed(1));
      hookEl.style.webkitTextStroke = px > 0 ? `${px}px #000` : "0";
      hookEl.style.textShadow = "0 3px 12px rgba(0,0,0,0.85)";
      const hlSet = new Set(ht.highlightedIndices);
      hookEl.innerHTML = ht.text
        .trim()
        .split(/\s+/)
        .filter(Boolean)
        .map((w, idx) => `<span style="color:${hlSet.has(idx) ? ht.highlightColor : ht.textColor};">${formatWithEmoji(w)}</span>`)
        .join(" ");
    }
  }

  // 2. Ranking overlays
  const rk = state.ranking;
  const showRank = rk.enabled && Boolean(seg);

  const badgeKey = showRank && rk.showBadge ? String(seg.clip.rank) : "off";
  if (state.overlayCache.badgeKey !== badgeKey) {
    state.overlayCache.badgeKey = badgeKey;
    const badgeEl = $("srOverlayBadge");
    badgeEl.hidden = badgeKey === "off";
    if (badgeKey !== "off") badgeEl.textContent = `#${badgeKey}`;
  }

  const cdEl = $("srOverlayCountdown");
  const cdKey =
    showRank && rk.showCountdown
      ? `${seg.idx}|${rk.listSize}|${rk.listLineSpace}|${rk.listTextColor}|${ht.highlightColor}|${state.clips.map((c) => `${c.rank}:${c.label}`).join("|")}|${scaleFactor.toFixed(3)}`
      : "off";
  if (state.overlayCache.cdKey !== cdKey) {
    state.overlayCache.cdKey = cdKey;
    cdEl.hidden = cdKey === "off";
    if (cdKey !== "off") {
      cdEl.style.fontFamily = '"Segoe UI", Arial, sans-serif';
      cdEl.style.fontSize = `${(rk.listSize * scaleFactor).toFixed(2)}px`;
      cdEl.style.gap = `${(rk.listLineSpace * scaleFactor).toFixed(2)}px`;
      cdEl.innerHTML = state.clips
        .map((c, j) => {
          const revealed = j <= seg.idx;
          const active = j === seg.idx;
          const cls = active ? "is-active" : revealed ? "" : "is-pending";
          const colStyle = active ? `style="color:${ht.highlightColor};"` : revealed ? `style="color:${rk.listTextColor};"` : "";
          const txt = revealed ? formatWithEmoji(c.label || `Clip ${c.rank}`) : "";
          return `<div class="sr-cd-item ${cls}" ${colStyle}><span>${c.rank}.</span><span>${txt}</span></div>`;
        })
        .join("");
    }
  }

  const segEl = $("srOverlaySegment");
  const segKey = showRank && rk.showSegmentLabel ? `${seg.clip.id}|${seg.clip.rank}|${seg.clip.label}|${rk.segmentSize}|${rk.segmentHeightPct}|${scaleFactor.toFixed(3)}` : "off";
  if (state.overlayCache.segKey !== segKey) {
    state.overlayCache.segKey = segKey;
    segEl.hidden = segKey === "off";
    if (segKey !== "off") {
      segEl.style.fontFamily = FONT_FAMILIES[ht.font] || FONT_FAMILIES.Archivo;
      segEl.style.fontWeight = ht.font === "Rubik" ? "700" : "400";
      segEl.style.fontSize = `${(rk.segmentSize * scaleFactor).toFixed(2)}px`;
      segEl.style.top = `${rk.segmentHeightPct}%`;
      segEl.style.color = ht.textColor;
      segEl.innerHTML = formatWithEmoji(seg.clip.label ? `${seg.clip.rank}. ${seg.clip.label}` : `#${seg.clip.rank}`);
    }
  }

  // 3. Captions (with spoken-word highlighting!)
  const capEl = $("srOverlayCaption");
  const cp = state.captions;
  const activeCue = cp.enabled && state.clips.length > 0 ? cp.cues.find((c) => t >= c.start && t <= c.end) : null;
  let activeWordIdx = -1;
  if (activeCue) {
    const words = activeCue.text.trim().split(/\s+/).filter(Boolean);
    const frac = Math.max(0, Math.min(0.999, (t - activeCue.start) / Math.max(0.15, activeCue.end - activeCue.start)));
    activeWordIdx = Math.floor(frac * words.length);
  }
  const capKey = activeCue
    ? `${activeCue.start}|${activeCue.text}|w${activeWordIdx}|${cp.font}|${cp.size}|${cp.heightPct}|${cp.outline}|${cp.backing}|${cp.textColor}|${cp.spokenColor}|${cp.outlineColor}|${cp.backingColor}|${cp.uppercase}|${cp.dropShadow}|${scaleFactor.toFixed(3)}`
    : "off";
  if (state.overlayCache.capKey !== capKey) {
    state.overlayCache.capKey = capKey;
    capEl.hidden = capKey === "off";
    if (capKey !== "off") {
      const txt = cp.uppercase ? activeCue.text.toUpperCase() : activeCue.text;
      const words = txt.trim().split(/\s+/).filter(Boolean);
      capEl.style.fontFamily = FONT_FAMILIES[cp.font] || FONT_FAMILIES.Archivo;
      capEl.style.fontWeight = cp.font === "Rubik" ? "700" : "400";
      capEl.style.fontSize = `${(cp.size * scaleFactor).toFixed(2)}px`;
      capEl.style.top = `${cp.heightPct}%`;
      const strokePx = cp.outline > 0 ? Math.max(0.5, (cp.outline * scaleFactor * 0.9).toFixed(1)) : 0;
      capEl.style.webkitTextStroke = strokePx ? `${strokePx}px ${cp.outlineColor}` : "0";
      capEl.style.textShadow = cp.dropShadow ? "0 3px 10px rgba(0,0,0,0.9)" : "none";

      const renderedWords = words
        .map((w, idx) => {
          const isSpoken = idx === activeWordIdx;
          if (cp.backing === "word" && isSpoken) {
            return `<span class="sr-cap-word-pill" style="background:${cp.backingColor};color:${cp.spokenColor};-webkit-text-stroke:0;">${formatWithEmoji(w)}</span>`;
          }
          const col = isSpoken ? cp.spokenColor : cp.textColor;
          return `<span style="color:${col};">${formatWithEmoji(w)}</span>`;
        })
        .join(" ");

      if (cp.backing === "bar") {
        capEl.innerHTML = `<span class="sr-cap-bar" style="background:${cp.backingColor};">${renderedWords}</span>`;
      } else {
        capEl.innerHTML = renderedWords;
      }
    }
  }
}

/* ---------------- Timeline Dock & Clip Inspector ---------------- */
function getPxPerSec() {
  return 46 * state.timeline.zoom;
}

function updatePlayheadUI() {
  const total = getTotalDuration();
  const t = Math.max(0, Math.min(total || 0, state.timeline.currentTime));
  state.timeline.currentTime = t;
  $("srScrubber").max = Math.max(0.5, total).toFixed(2);
  $("srScrubber").value = t.toFixed(2);
  const pct = total > 0 ? Math.min(100, (t / total) * 100) : 0;
  $("srScrubberFill").style.width = `${pct.toFixed(2)}%`;
  $("srTimeNow").textContent = formatTime(t, true);
  $("srTimeTotal").textContent = formatTime(total, true);
  $("srPlayhead").style.left = `${12 + t * getPxPerSec()}px`;
}

function updateClipInspector() {
  const seg = getClipSegments().find((s) => s.clip.id === state.selectedClipId);
  const box = $("srClipInspector");
  if (!seg) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  const { clip, start, end } = seg;
  $("srInspClipTitle").textContent = `#${clip.rank} · ${clip.label || clip.name}`;
  $("srInspClipRange").textContent = `${formatTime(start, true)} → ${formatTime(end, true)} · ${formatTime(clip.duration)}`;
  const durMax = Math.max(180, Math.ceil(Number(clip.duration) || 3));
  $("srInspDurSlider").max = String(durMax);
  $("srInspDurSlider").value = clip.duration;
  $("srInspDurVal").textContent = `${clip.duration.toFixed(1)}s`;
  $("srInspTrimWrap").hidden = clip.kind === "image";
  $("srInspTrimSlider").max = String(durMax);
  $("srInspTrimSlider").value = clip.trim_start || 0;
  $("srInspTrimVal").textContent = `${(clip.trim_start || 0).toFixed(1)}s`;
  const spd = Number(clip.speed) || 1;
  $("srInspSpeedWrap").hidden = clip.kind === "image";
  $("srInspSpeedVal").textContent = `${spd}×`;
  document.querySelectorAll("#srInspSpeedSeg [data-clip-speed]").forEach((btn) => {
    btn.classList.toggle("is-active", Number(btn.dataset.clipSpeed) === spd);
  });
  $("srToggleClipMuteBtn").textContent = clip.muted ? "Unmute clip" : "Mute clip";
}

function renderTimeline() {
  const pps = getPxPerSec();
  const total = Math.max(getTotalDuration(), state.voiceover?.duration || 0, 8);
  const canvasWidth = Math.max($("srTlScroll").clientWidth || 720, Math.ceil(total * pps + 48));
  $("srTlCanvas").style.width = `${canvasWidth}px`;

  const step = state.timeline.zoom < 0.75 ? 2 : 1;
  let rulerHtml = "";
  for (let sec = 0; sec <= Math.ceil(total); sec += step) {
    rulerHtml += `<div class="sr-tl-tick" style="left:${sec * pps}px;">${sec}s</div>`;
  }
  $("srTlRuler").innerHTML = rulerHtml;

  const clipsTrack = $("srClipsTrack");
  if (!state.clips.length) {
    clipsTrack.innerHTML = `<div class="sr-tl-empty-box">Empty. Generate an AI shot, upload a file, or import a link, then send it here.</div>`;
  } else {
    clipsTrack.innerHTML = state.clips
      .map((clip) => {
        const w = Math.max(58, Math.round(clip.duration * pps - 3));
        const selected = clip.id === state.selectedClipId;
        return `
          <div class="sr-tl-clip ${selected ? "is-selected" : ""}" style="width:${w}px;" draggable="true" data-tl-clip="${clip.id}">
            <img class="sr-tl-clip-bg" src="${escapeHtml(clip.thumb_url || clip.url)}" alt="" />
            <div class="sr-tl-clip-top">
              <span class="sr-tl-clip-label">${escapeHtml(clip.label || clip.name)}</span>
              <span class="sr-tl-clip-rank">#${clip.rank}</span>
            </div>
            <span class="sr-tl-clip-dur">${formatTime(clip.duration)}${(Number(clip.speed) || 1) !== 1 ? ` · ${clip.speed}×` : ""}${clip.muted ? "" : " 🔊"}</span>
          </div>`;
      })
      .join("");

    clipsTrack.querySelectorAll("[data-tl-clip]").forEach((el) => {
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
        state.selectedClipId = el.dataset.tlClip;
        const seg = getClipSegments().find((s) => s.clip.id === state.selectedClipId);
        if (seg) seekTo(seg.start + 0.02);
        renderRankList();
        renderTimeline();
      });
      el.addEventListener("dragstart", () => {
        state.timeline.dragClipId = el.dataset.tlClip;
      });
      el.addEventListener("dragover", (ev) => ev.preventDefault());
      el.addEventListener("drop", (ev) => {
        ev.preventDefault();
        const fromId = state.timeline.dragClipId;
        const toId = el.dataset.tlClip;
        if (!fromId || !toId || fromId === toId) return;
        const fromIdx = state.clips.findIndex((c) => c.id === fromId);
        const toIdx = state.clips.findIndex((c) => c.id === toId);
        if (fromIdx < 0 || toIdx < 0) return;
        pushHistory();
        const [moved] = state.clips.splice(fromIdx, 1);
        state.clips.splice(toIdx, 0, moved);
        invalidateOverlayCache();
        renderAll();
      });
    });
  }

  const voTrack = $("srVoTrack");
  if (state.voiceover) {
    const w = Math.max(100, Math.round(state.voiceover.duration * pps));
    voTrack.innerHTML = `<div class="sr-tl-vo-bar" style="width:${w}px;">
      <span>${escapeHtml(state.voiceover.name)}</span>
      <span>${formatTime(state.voiceover.duration)}</span>
    </div>`;
  } else {
    voTrack.innerHTML = `<div class="sr-tl-empty-box sr-tl-empty-vo">NO VOICEOVER: generate one and the visuals get something to cut against</div>`;
  }

  updateClipInspector();
  updatePlayheadUI();
  updateTopMeta();
}

function seekTo(sec) {
  const total = getTotalDuration();
  state.timeline.currentTime = Math.max(0, Math.min(total, sec));
  const voAudio = $("srVoAudioControls");
  if (state.voiceover && voAudio.src) {
    try {
      voAudio.currentTime = Math.min(state.voiceover.duration || total, state.timeline.currentTime);
    } catch (_) {}
  }
  updatePlayheadUI();
  updateStageMedia();
  updateStageOverlays();
}

function setPlayIcon(playing) {
  $("srPlayIcon").innerHTML = playing
    ? `<rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/>`
    : `<polygon points="6 4 20 12 6 20 6 4"/>`;
  $("srPlayBtn").setAttribute("aria-label", playing ? "Pause" : "Play");
}

function stopPlayback() {
  state.timeline.playing = false;
  cancelAnimationFrame(state.timeline.rafId);
  setPlayIcon(false);
  $("srStageVideo").pause();
  $("srVoAudioControls").pause();
}

function togglePlayback() {
  if (!state.clips.length) {
    showToast("Add clips or load Demo first.");
    return;
  }
  if (state.timeline.playing) {
    stopPlayback();
    return;
  }
  const total = getTotalDuration();
  if (state.timeline.currentTime >= total - 0.05) {
    seekTo(0);
  }
  state.timeline.playing = true;
  state.timeline.lastTick = performance.now();
  setPlayIcon(true);

  const voAudio = $("srVoAudioControls");
  if (state.voiceover && voAudio.src && !state.timeline.previewMuted) {
    voAudio.volume = Math.max(0, Math.min(1, state.voMix));
    try {
      voAudio.currentTime = state.timeline.currentTime;
      voAudio.play().catch(() => {});
    } catch (_) {}
  }

  const tick = (now) => {
    if (!state.timeline.playing) return;
    const dt = Math.min(0.1, (now - state.timeline.lastTick) / 1000);
    state.timeline.lastTick = now;
    const next = state.timeline.currentTime + dt;
    if (next >= getTotalDuration()) {
      seekTo(getTotalDuration());
      stopPlayback();
      return;
    }
    state.timeline.currentTime = next;
    updatePlayheadUI();
    updateStageMedia();
    updateStageOverlays();
    state.timeline.rafId = requestAnimationFrame(tick);
  };
  state.timeline.rafId = requestAnimationFrame(tick);
}

/* ---------------- Timeline Actions ---------------- */
function splitSelectedClip() {
  const seg = getActiveSegment(state.timeline.currentTime);
  if (!seg) return;
  const { clip, idx, start } = seg;
  const offset = state.timeline.currentTime - start;
  if (offset < 0.45 || clip.duration - offset < 0.45) {
    showToast("Move playhead inside a clip (at least 0.5s from edges) to split.");
    return;
  }
  const firstDur = Number(offset.toFixed(2));
  const secondDur = Number((clip.duration - firstDur).toFixed(2));
  pushHistory();
  clip.duration = firstDur;
  const secondClip = {
    ...clip,
    id: uid("clip"),
    duration: secondDur,
    trim_start: Number(((clip.trim_start || 0) + firstDur).toFixed(2)),
  };
  state.clips.splice(idx + 1, 0, secondClip);
  state.selectedClipId = secondClip.id;
  invalidateOverlayCache();
  renderAll();
  showToast("Split clip at playhead");
}

function deleteSelectedClip() {
  if (!state.selectedClipId) return;
  const idx = state.clips.findIndex((c) => c.id === state.selectedClipId);
  if (idx < 0) return;
  pushHistory();
  state.clips.splice(idx, 1);
  state.selectedClipId = state.clips[Math.min(idx, state.clips.length - 1)]?.id || null;
  state.timeline.activeMediaKey = null;
  invalidateOverlayCache();
  renderAll();
  showToast("Deleted clip");
}

function fitClipsToVoiceover() {
  if (!state.clips.length || !state.voiceover?.duration) {
    showToast("Generate or upload a voiceover first.");
    return;
  }
  const perClip = Math.max(0.6, Number((state.voiceover.duration / state.clips.length).toFixed(2)));
  pushHistory();
  state.clips.forEach((c) => {
    c.duration = perClip;
  });
  invalidateOverlayCache();
  renderAll();
  showToast(`Spread clips to match voiceover (${perClip}s each)`);
}

function shuffleRankOrder() {
  if (state.clips.length < 2) return;
  pushHistory();
  for (let i = state.clips.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [state.clips[i], state.clips[j]] = [state.clips[j], state.clips[i]];
  }
  invalidateOverlayCache();
  renderAll();
  showToast("Shuffled clip order (ranks stayed with clips)");
}

/* ---------------- Export Modal & FFmpeg MP4 Render ---------------- */
async function renderMp4Project() {
  if (!state.clips.length) return;
  stopPlayback();

  const modal = $("srRenderModal");
  const progState = $("srRenderProgressState");
  const doneState = $("srRenderDoneState");
  const pctEl = $("srRenderPct");
  const barEl = $("srRenderProgressBar");
  const phaseEl = $("srRenderPhase");
  modal.classList.add("is-open");
  progState.hidden = false;
  doneState.hidden = true;

  let pct = 12;
  pctEl.textContent = "12%";
  barEl.style.width = "12%";
  phaseEl.textContent = "preparing timeline & ASS overlays";
  const progTimer = setInterval(() => {
    pct = Math.min(92, pct + 8);
    pctEl.textContent = `${pct}%`;
    barEl.style.width = `${pct}%`;
    if (pct > 45) phaseEl.textContent = "encoding 1080×1920 H.264 + AAC";
  }, 450);

  const payload = {
    clips: state.clips.map((c) => ({
      filename: c.filename,
      kind: c.kind,
      duration: Number(c.duration) || 3.0,
      trim_start: Number(c.trim_start) || 0,
      speed: Number(c.speed) || 1.0,
      rank: Number(c.rank) || 1,
      label: c.label || "",
      muted: Boolean(c.muted),
    })),
    voiceover_filename: state.voiceover?.filename || null,
    voiceover_volume: Number(state.voMix),
    clip_fit: state.canvas.fit,
    canvas_bg: state.canvas.bgColor,
    hook_title: {
      enabled: state.hookTitle.enabled,
      text: state.hookTitle.text,
      highlighted_words: state.hookTitle.highlightedIndices,
      font: state.hookTitle.font,
      size: Number(state.hookTitle.size),
      height_pct: Number(state.hookTitle.heightPct),
      hold_sec: Number(state.hookTitle.holdSec),
      outline: Number(state.hookTitle.outline),
      text_color: state.hookTitle.textColor,
      highlight_color: state.hookTitle.highlightColor,
    },
    ranking: {
      enabled: state.ranking.enabled,
      show_badge: state.ranking.showBadge,
      show_segment_label: state.ranking.showSegmentLabel,
      segment_size: Number(state.ranking.segmentSize),
      segment_height_pct: Number(state.ranking.segmentHeightPct),
      show_countdown_list: state.ranking.showCountdown,
      list_size: Number(state.ranking.listSize),
      list_line_spacing: Number(state.ranking.listLineSpace),
      list_text_color: state.ranking.listTextColor,
    },
    captions: {
      enabled: state.captions.enabled,
      preset: state.captions.preset,
      font: state.captions.font,
      size: Number(state.captions.size),
      words_per_line: Number(state.captions.wordsPerLine),
      height_pct: Number(state.captions.heightPct),
      outline: Number(state.captions.outline),
      backing: state.captions.backing,
      text_color: state.captions.textColor,
      spoken_color: state.captions.spokenColor,
      outline_color: state.captions.outlineColor,
      backing_color: state.captions.backingColor,
      uppercase: Boolean(state.captions.uppercase),
      drop_shadow: Boolean(state.captions.dropShadow),
      items: state.captions.cues,
    },
  };

  $("srRenderBtn").disabled = true;
  try {
    const res = await fetch("/api/shortsrank/render", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Render failed");

    clearInterval(progTimer);
    pctEl.textContent = "100%";
    barEl.style.width = "100%";
    const mb = data.size_bytes ? `${(data.size_bytes / (1024 * 1024)).toFixed(1)}MB · ` : "";
    $("srRenderDoneMeta").textContent = `${mb}MP4, H.264 + AAC · ${data.duration}s · 1080×1920`;
    $("srRenderedVideo").src = data.preview_url;
    $("srDownloadRenderLink").href = data.download_url;
    $("srDownloadRenderLink").setAttribute("download", data.filename);
    $("srCopyRenderUrlBtn").onclick = async () => {
      await navigator.clipboard.writeText(`${location.origin}${data.preview_url}`);
      showToast("Copied MP4 link");
    };
    progState.hidden = true;
    doneState.hidden = false;
  } catch (err) {
    clearInterval(progTimer);
    phaseEl.textContent = `Error: ${err.message}`;
    showToast(err.message);
  } finally {
    $("srRenderBtn").disabled = state.clips.length === 0;
  }
}

function renderAll() {
  renderRankList();
  renderTimeline();
  updateStageMedia();
  updateStageOverlays();
}

/* ---------------- Event Binding & Shortcuts ---------------- */
function bindEvents() {
  initTabs();

  $("srScriptInput").value = state.script;
  updateScriptStats();
  $("srScriptInput").addEventListener("input", updateScriptStats);

  $("srVoiceRate").addEventListener("input", (e) => {
    state.voiceRate = Number(e.target.value);
    $("srVoiceRateVal").textContent = `${state.voiceRate.toFixed(2)}×`;
    updateScriptStats();
  });

  $("srVoMix").addEventListener("input", (e) => {
    state.voMix = Number(e.target.value);
    $("srVoMixVal").textContent = state.voMix.toFixed(2);
    $("srVoAudioControls").volume = state.voMix;
  });

  $("srTtsBtn").addEventListener("click", generateTtsVoiceover);
  $("srRecordBtn").addEventListener("click", toggleMicRecording);
  $("srAudioUploadInput").addEventListener("change", (e) => uploadVoiceoverFile(e.target.files[0]));
  $("srRemoveVoBtn").addEventListener("click", () => {
    setVoiceoverTrack(null);
    showToast("Removed voiceover");
  });

  // Media controls
  $("srAiGenBtn").addEventListener("click", generateAiShot);
  const dz = $("srDropzone");
  const fileInp = $("srMediaFileInput");
  dz.addEventListener("click", () => fileInp.click());
  fileInp.addEventListener("change", (e) => uploadMediaFiles(e.target.files));
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("is-dragover");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("is-dragover"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("is-dragover");
    uploadMediaFiles(e.dataTransfer.files);
  });
  $("srImportUrlBtn").addEventListener("click", importLinkUrl);
  $("srRefreshSamplesBtn").addEventListener("click", fetchSamples);
  $("srLoadDemoBtn").addEventListener("click", loadTop5Demo);
  $("srRenderBtn").addEventListener("click", renderMp4Project);
  $("srCloseRenderModalBtn").addEventListener("click", () => $("srRenderModal").classList.remove("is-open"));
  $("srBackToStudioBtn").addEventListener("click", () => $("srRenderModal").classList.remove("is-open"));

  // Ranking controls
  $("srRankingEnabled").addEventListener("change", (e) => {
    state.ranking.enabled = e.target.checked;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srShowBadge").addEventListener("change", (e) => {
    state.ranking.showBadge = e.target.checked;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srShowSegmentLabel").addEventListener("change", (e) => {
    state.ranking.showSegmentLabel = e.target.checked;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srShowCountdown").addEventListener("change", (e) => {
    state.ranking.showCountdown = e.target.checked;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srShuffleRanksBtn").addEventListener("click", shuffleRankOrder);
  $("srSegSize").addEventListener("input", (e) => {
    state.ranking.segmentSize = Number(e.target.value);
    $("srSegSizeVal").textContent = `${state.ranking.segmentSize} px`;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srSegHeight").addEventListener("input", (e) => {
    state.ranking.segmentHeightPct = Number(e.target.value);
    $("srSegHeightVal").textContent = `${state.ranking.segmentHeightPct}%`;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srCdSize").addEventListener("input", (e) => {
    state.ranking.listSize = Number(e.target.value);
    $("srCdSizeVal").textContent = `${state.ranking.listSize} px`;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srCdLineSpace").addEventListener("input", (e) => {
    state.ranking.listLineSpace = Number(e.target.value);
    $("srCdLineSpaceVal").textContent = `${state.ranking.listLineSpace} px`;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srCdTextColor").addEventListener("input", (e) => {
    state.ranking.listTextColor = e.target.value;
    $("srCdTextHex").textContent = e.target.value.toUpperCase();
    invalidateOverlayCache();
    updateStageOverlays();
  });

  // Captions & Presets
  $("srCaptionsEnabled").addEventListener("change", (e) => {
    state.captions.enabled = e.target.checked;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srGenCaptionsBtn").addEventListener("click", () => generateCaptionsFromScript(false));
  $("srDownloadSrtBtn").addEventListener("click", downloadSrtFile);
  document.querySelectorAll("[data-cap-preset]").forEach((btn) => {
    btn.addEventListener("click", () => applyCaptionPreset(btn.dataset.capPreset));
  });
  document.querySelectorAll("#srCapFontSeg [data-cap-font]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.captions.font = btn.dataset.capFont;
      syncCaptionStyleControls();
      invalidateOverlayCache();
      updateStageOverlays();
    });
  });
  document.querySelectorAll("#srCapBackingSeg [data-cap-backing]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.captions.backing = btn.dataset.capBacking;
      syncCaptionStyleControls();
      invalidateOverlayCache();
      updateStageOverlays();
    });
  });
  $("srCapSize").addEventListener("input", (e) => {
    state.captions.size = Number(e.target.value);
    $("srCapSizeVal").textContent = String(state.captions.size);
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srCapWordsPerLine").addEventListener("input", (e) => {
    state.captions.wordsPerLine = Number(e.target.value);
    $("srCapWordsVal").textContent = String(state.captions.wordsPerLine);
    generateCaptionsFromScript(true);
  });
  $("srCapHeight").addEventListener("input", (e) => {
    state.captions.heightPct = Number(e.target.value);
    $("srCapHeightVal").textContent = `${state.captions.heightPct}%`;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srCapOutline").addEventListener("input", (e) => {
    state.captions.outline = Number(e.target.value);
    $("srCapOutlineVal").textContent = String(state.captions.outline);
    $("srCapOutlineRow").hidden = state.captions.outline <= 0;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srCapTextColor").addEventListener("input", (e) => {
    state.captions.textColor = e.target.value;
    $("srCapTextHex").textContent = e.target.value.toUpperCase();
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srCapSpokenColor").addEventListener("input", (e) => {
    state.captions.spokenColor = e.target.value;
    $("srCapSpokenHex").textContent = e.target.value.toUpperCase();
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srCapOutlineColor").addEventListener("input", (e) => {
    state.captions.outlineColor = e.target.value;
    $("srCapOutlineHex").textContent = e.target.value.toUpperCase();
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srCapBackingColor").addEventListener("input", (e) => {
    state.captions.backingColor = e.target.value;
    $("srCapBackingHex").textContent = e.target.value.toUpperCase();
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srCapUppercase").addEventListener("change", (e) => {
    state.captions.uppercase = e.target.checked;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srCapDropShadow").addEventListener("change", (e) => {
    state.captions.dropShadow = e.target.checked;
    invalidateOverlayCache();
    updateStageOverlays();
  });

  // Canvas & Hook Title
  $("srFitFillBtn").addEventListener("click", () => {
    state.canvas.fit = "fill";
    $("srFitFillBtn").classList.add("is-active");
    $("srFitContainBtn").classList.remove("is-active");
    updateStageMedia();
  });
  $("srFitContainBtn").addEventListener("click", () => {
    state.canvas.fit = "fit";
    $("srFitContainBtn").classList.add("is-active");
    $("srFitFillBtn").classList.remove("is-active");
    updateStageMedia();
  });
  $("srBgColor").addEventListener("input", (e) => {
    state.canvas.bgColor = e.target.value;
    $("srBgHex").textContent = e.target.value.toUpperCase();
    updateStageMedia();
  });
  $("srHookEnabled").addEventListener("change", (e) => {
    state.hookTitle.enabled = e.target.checked;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srHookText").value = state.hookTitle.text;
  $("srHookText").addEventListener("input", (e) => {
    state.hookTitle.text = e.target.value;
    renderWordChips();
    invalidateOverlayCache();
    updateStageOverlays();
  });
  document.querySelectorAll("#srHookFontSeg [data-hook-font]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.hookTitle.font = btn.dataset.hookFont;
      document.querySelectorAll("#srHookFontSeg [data-hook-font]").forEach((b) => b.classList.toggle("is-active", b === btn));
      invalidateOverlayCache();
      updateStageOverlays();
    });
  });
  $("srHookSize").addEventListener("input", (e) => {
    state.hookTitle.size = Number(e.target.value);
    $("srHookSizeVal").textContent = String(state.hookTitle.size);
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srHookHeight").addEventListener("input", (e) => {
    state.hookTitle.heightPct = Number(e.target.value);
    $("srHookHeightVal").textContent = `${state.hookTitle.heightPct}%`;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srHookHold").addEventListener("input", (e) => {
    state.hookTitle.holdSec = Number(e.target.value);
    $("srHookHoldVal").textContent = state.hookTitle.holdSec <= 0 ? "Until end" : `${state.hookTitle.holdSec.toFixed(1)}s`;
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srHookOutline").addEventListener("input", (e) => {
    state.hookTitle.outline = Number(e.target.value);
    $("srHookOutlineVal").textContent = String(state.hookTitle.outline);
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srHookColor").addEventListener("input", (e) => {
    state.hookTitle.textColor = e.target.value;
    $("srHookColorHex").textContent = e.target.value.toUpperCase();
    invalidateOverlayCache();
    updateStageOverlays();
  });
  $("srHookHighlightColor").addEventListener("input", (e) => {
    state.hookTitle.highlightColor = e.target.value;
    $("srHookHighlightHex").textContent = e.target.value.toUpperCase();
    invalidateOverlayCache();
    updateStageOverlays();
  });

  // Transport, Timeline & Clip Inspector
  $("srPlayBtn").addEventListener("click", togglePlayback);
  $("srStepBackBtn").addEventListener("click", () => seekTo(state.timeline.currentTime - 1));
  $("srStepFwdBtn").addEventListener("click", () => seekTo(state.timeline.currentTime + 1));
  $("srMutePreviewBtn").addEventListener("click", () => {
    state.timeline.previewMuted = !state.timeline.previewMuted;
    $("srMutePreviewBtn").style.borderColor = state.timeline.previewMuted ? "var(--sr-razz)" : "var(--sr-line)";
    $("srVoAudioControls").muted = state.timeline.previewMuted;
    updateStageMedia();
  });
  $("srScrubber").addEventListener("input", (e) => {
    stopPlayback();
    seekTo(Number(e.target.value));
  });

  $("srUndoBtn").addEventListener("click", undoLastClipAction);
  $("srSplitBtn").addEventListener("click", splitSelectedClip);
  $("srDeleteClipBtn").addEventListener("click", deleteSelectedClip);
  $("srFitVoBtn").addEventListener("click", fitClipsToVoiceover);
  $("srZoomSlider").addEventListener("input", (e) => {
    state.timeline.zoom = Number(e.target.value);
    $("srZoomVal").textContent = `${state.timeline.zoom.toFixed(1)}×`;
    renderTimeline();
  });
  $("srTlRuler").addEventListener("click", (e) => {
    const rect = $("srTlRuler").getBoundingClientRect();
    const x = Math.max(0, e.clientX - rect.left);
    seekTo(x / getPxPerSec());
  });

  $("srInspDurSlider").addEventListener("pointerdown", () => pushHistory());
  $("srInspDurSlider").addEventListener("input", (e) => {
    const clip = state.clips.find((c) => c.id === state.selectedClipId);
    if (!clip) return;
    clip.duration = Number(e.target.value);
    invalidateOverlayCache();
    renderAll();
  });
  $("srInspTrimSlider").addEventListener("pointerdown", () => pushHistory());
  $("srInspTrimSlider").addEventListener("input", (e) => {
    const clip = state.clips.find((c) => c.id === state.selectedClipId);
    if (!clip) return;
    clip.trim_start = Number(e.target.value);
    updateClipInspector();
    updateStageMedia();
  });
  document.querySelectorAll("#srInspSpeedSeg [data-clip-speed]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const clip = state.clips.find((c) => c.id === state.selectedClipId);
      if (!clip) return;
      const nextSpd = Number(btn.dataset.clipSpeed) || 1;
      if ((Number(clip.speed) || 1) === nextSpd) return;
      pushHistory();
      clip.speed = nextSpd;
      updateClipInspector();
      renderTimeline();
      updateStageMedia();
      showToast(`Clip speed set to ${nextSpd}×`);
    });
  });
  $("srToggleClipMuteBtn").addEventListener("click", () => {
    const clip = state.clips.find((c) => c.id === state.selectedClipId);
    if (!clip) return;
    pushHistory();
    clip.muted = !clip.muted;
    renderTimeline();
    updateStageMedia();
  });

  // Keyboard Shortcuts (Ctrl+Z undo, Space play/pause, S split, Arrows seek, Delete remove)
  window.addEventListener("keydown", (e) => {
    const tag = (e.target?.tagName || "").toUpperCase();
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "z") {
      e.preventDefault();
      undoLastClipAction();
      return;
    }
    if (e.code === "Space") {
      e.preventDefault();
      togglePlayback();
    } else if (e.key === "s" || e.key === "S") {
      e.preventDefault();
      splitSelectedClip();
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      seekTo(state.timeline.currentTime - 1);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      seekTo(state.timeline.currentTime + 1);
    } else if (e.key === "Delete") {
      deleteSelectedClip();
    }
  });

  window.addEventListener("resize", () => {
    invalidateOverlayCache();
    updateStageOverlays();
  });
}

document.addEventListener("DOMContentLoaded", () => {
  bindEvents();
  syncCaptionStyleControls();
  renderWordChips();
  renderProjectMedia();
  generateCaptionsFromScript(true);
  renderAll();
  fetchSamples();
});
