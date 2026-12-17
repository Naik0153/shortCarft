const state = {
  analysis: null,
  activeClip: null,
  previewCache: new Map(),
  renderPollTimer: null,
  batchPollTimer: null,
  rafId: null,
  mediaRecorder: null,
  recordedChunks: [],
  commentaryAudioId: null,
  commentaryPreviewUrl: null,
  commentaryAudioEl: new Audio(),
  style: {
    layout: "crop_9_16",
    crop_x_offset: 0.5,
    preset: "opus_classic",
    language: "en",
    bilingual: false,
    position: "bottom",
    font_size: 62,
    primary_color: "#FFFFFF",
    highlight_color: "#22C55E",
    power_word_color: "#FACC15",
    power_word_highlight: true,
    uppercase: true,
    words_per_line: 3,
    show_hook_banner: false,
    hook_banner_text: "",
    watermark_text: "",
    credit_text: "",
    retention_bar: "top",
    hook_zoom: true,
    loudnorm: true,
    color_polish: true,
    enhance_look: "vivid_creator",
    hd_sharpen: true,
    motion_pulse: true,
    studio_audio: true,
    mirror_video: false,
    pacing_speed: 1.0,
    voice_clarity: false,
    original_audio_duck: 0.3,
  },
};

const POWER_WORDS = new Set([
  "why", "how", "secret", "truth", "never", "always", "stop", "mistake",
  "nobody", "everyone", "actually", "literally", "crazy", "insane",
  "biggest", "worst", "best", "first", "only", "million", "billion",
  "free", "hack", "trick", "rule", "reason", "warning", "exposed",
  "money", "brain", "viral", "ai", "future", "wrong", "fact", "proven",
  "instant", "dangerous", "powerful", "guarantee", "shocked", "zero",
]);

function isPowerWord(word) {
  const cleaned = word.replace(/[^A-Za-z0-9%$]/g, "").toLowerCase();
  if (!cleaned) return false;
  return POWER_WORDS.has(cleaned) || /\d/.test(cleaned) || word.includes("%") || word.includes("$");
}

const PRESET_DEFAULTS = {
  opus_classic: { primary: "#FFFFFF", highlight: "#22C55E", uppercase: true, size: 62 },
  hormozi_pop: { primary: "#FFFFFF", highlight: "#FACC15", uppercase: true, size: 68 },
  mrbeast_impact: { primary: "#FFFFFF", highlight: "#38BDF8", uppercase: true, size: 72 },
  minimal_clean: { primary: "#F8FAFC", highlight: "#FB923C", uppercase: false, size: 54 },
  neon_cyber: { primary: "#E0F2FE", highlight: "#F472B6", uppercase: true, size: 62 },
  none: { primary: "#FFFFFF", highlight: "#22C55E", uppercase: true, size: 62 },
};

const el = (id) => document.getElementById(id);

function fmtTime(sec) {
  sec = Math.max(0, Number(sec) || 0);
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function getAiSettings() {
  return {
    ai_provider: localStorage.getItem("clipforge_ai_provider") || "auto",
    api_key: localStorage.getItem("clipforge_api_key") || "",
  };
}

function initSettingsModal() {
  const modal = el("settingsModal");
  el("openSettingsBtn").addEventListener("click", () => {
    const s = getAiSettings();
    el("aiProviderSelect").value = s.ai_provider;
    el("apiKeyInput").value = s.api_key;
    modal.classList.remove("hidden");
  });
  el("closeSettingsBtn").addEventListener("click", () => modal.classList.add("hidden"));
  el("saveSettingsBtn").addEventListener("click", () => {
    localStorage.setItem("clipforge_ai_provider", el("aiProviderSelect").value);
    localStorage.setItem("clipforge_api_key", el("apiKeyInput").value.trim());
    modal.classList.add("hidden");
  });
  el("clearApiKeyBtn").addEventListener("click", () => {
    localStorage.removeItem("clipforge_api_key");
    el("apiKeyInput").value = "";
  });
}

function drawHeatmap() {
  const canvas = el("heatmapCanvas");
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  if (!state.analysis) return;
  const totalDur = Math.max(1, state.analysis.duration || 1);
  const pts = state.analysis.heatmap || [];

  (state.analysis.clips || []).forEach((clip) => {
    const x1 = (clip.start / totalDur) * w;
    const x2 = (clip.end / totalDur) * w;
    const isActive = state.activeClip && state.activeClip.id === clip.id;
    ctx.fillStyle = isActive ? "rgba(16, 185, 129, 0.28)" : "rgba(249, 115, 22, 0.16)";
    ctx.fillRect(x1, 0, Math.max(3, x2 - x1), h);
    if (isActive) {
      ctx.strokeStyle = "#10b981";
      ctx.lineWidth = 1.5;
      ctx.strokeRect(x1, 0.5, Math.max(3, x2 - x1), h - 1);
    }
  });

  if (!pts.length) {
    ctx.fillStyle = "rgba(255,255,255,0.28)";
    ctx.font = "12px Inter, sans-serif";
    ctx.fillText("Selected clip windows highlighted across timeline", 12, h / 2 + 4);
    return;
  }

  ctx.beginPath();
  ctx.moveTo(0, h);
  pts.forEach((pt) => {
    const x = ((pt.start_time + pt.end_time) / 2 / totalDur) * w;
    const y = h - Math.max(4, pt.value * (h - 10));
    ctx.lineTo(x, y);
  });
  ctx.lineTo(w, h);
  ctx.closePath();

  const grad = ctx.createLinearGradient(0, 0, 0, h);
  grad.addColorStop(0, "rgba(249, 115, 22, 0.55)");
  grad.addColorStop(1, "rgba(249, 115, 22, 0.06)");
  ctx.fillStyle = grad;
  ctx.fill();

  ctx.beginPath();
  pts.forEach((pt, idx) => {
    const x = ((pt.start_time + pt.end_time) / 2 / totalDur) * w;
    const y = h - Math.max(4, pt.value * (h - 10));
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.strokeStyle = "#fb923c";
  ctx.lineWidth = 2;
  ctx.stroke();
}

function renderClipCards() {
  const container = el("clipsList");
  container.innerHTML = "";
  const clips = state.analysis?.clips || [];
  el("clipCountPill").textContent = String(clips.length);

  clips.forEach((clip, idx) => {
    const card = document.createElement("div");
    card.className = `clip-card ${state.activeClip?.id === clip.id ? "active" : ""}`;
    const scoreClass = clip.virality_score >= 85 ? "score-high" : "score-mid";

    card.innerHTML = `
      <div class="clip-card-top">
        <div>
          <span class="clip-rank">Moment #${idx + 1}</span>
          <h4>${escapeHtml(clip.title)}</h4>
          <div class="clip-meta-line">${fmtTime(clip.start)} – ${fmtTime(clip.end)} · ${Math.round(clip.duration)}s</div>
        </div>
        <div class="virality-badge ${scoreClass}">
          ${clip.virality_score}
          <small>SCORE</small>
        </div>
      </div>
      <p class="clip-reason">${escapeHtml(clip.reason)}</p>
      <div class="mini-bars">
        ${miniBar("Hook", clip.breakdown.hook)}
        ${miniBar("Flow", clip.breakdown.flow)}
        ${miniBar("Engage", clip.breakdown.engagement)}
        ${miniBar("Trend", clip.breakdown.trend)}
      </div>
      <div class="clip-tags">
        ${(clip.tags || []).map((t) => `<span class="tag-chip">${escapeHtml(t)}</span>`).join("")}
      </div>
    `;
    card.addEventListener("click", () => selectClip(clip));
    container.appendChild(card);
  });
}

function miniBar(label, val) {
  return `
    <div class="mini-bar-item">
      <div>${label} <strong>${val}</strong></div>
      <div class="mini-bar-track"><div class="mini-bar-fill" style="width:${val}%"></div></div>
    </div>
  `;
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderSocialKit(clip) {
  const kit = clip?.social_kit || {};
  const list = el("seoTitlesList");
  list.innerHTML = "";
  (kit.title_options || [clip.title]).forEach((titleText) => {
    const row = document.createElement("div");
    row.className = "seo-title-row";
    const span = document.createElement("span");
    span.textContent = titleText;
    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "btn-link";
    copyBtn.textContent = "Copy";
    copyBtn.addEventListener("click", () => {
      navigator.clipboard?.writeText(titleText);
      copyBtn.textContent = "Copied!";
      setTimeout(() => (copyBtn.textContent = "Copy"), 1200);
    });
    row.appendChild(span);
    row.appendChild(copyBtn);
    list.appendChild(row);
  });

  el("seoDescBox").value = kit.description || "";
  el("seoHashtagsBox").value = (kit.hashtags || []).join(" ");
  el("seoCommentBox").value = kit.pinned_comment || "";
}

async function selectClip(clip) {
  state.activeClip = clip;
  renderClipCards();
  drawHeatmap();

  el("activeClipTitle").textContent = clip.title;
  el("activeClipRange").textContent = `${fmtTime(clip.start)} – ${fmtTime(clip.end)} (${Math.round(clip.duration)}s)`;
  el("activeClipScore").innerHTML = `<span>${clip.virality_score}</span><small>/100</small>`;

  el("trimStartInput").value = clip.start.toFixed(1);
  el("trimEndInput").value = clip.end.toFixed(1);

  if (!el("hookBannerInput").value || el("hookBannerInput").dataset.auto === "1") {
    el("hookBannerInput").value = clip.hook_line || clip.title;
    el("hookBannerInput").dataset.auto = "1";
    state.style.hook_banner_text = el("hookBannerInput").value;
    updateOverlayStyling();
  }

  renderTranscriptEditor();
  renderSocialKit(clip);
  updateCaptionOverlay(0);

  await loadClipPreviewVideo(clip);
}

async function loadClipPreviewVideo(clip) {
  const mainVid = el("mainPreviewVideo");
  const bgVid = el("blurBgVideo");
  const loading = el("videoLoadingOverlay");
  const placeholder = el("videoPlaceholder");
  const previewErr = el("previewErrorText");

  mainVid.pause();
  bgVid.pause();
  state.commentaryAudioEl.pause();
  placeholder.classList.add("hidden");
  previewErr.classList.add("hidden");
  previewErr.textContent = "";

  const cacheKey = `${state.analysis.video_id}_${clip.start.toFixed(1)}_${clip.end.toFixed(1)}`;
  if (state.previewCache.has(cacheKey)) {
    attachPreviewSources(state.previewCache.get(cacheKey));
    return;
  }

  loading.classList.remove("hidden");
  try {
    const resp = await fetch("/api/preview-clip", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        video_id: state.analysis.video_id,
        youtube_url: state.analysis.youtube_url,
        start: clip.start,
        end: clip.end,
      }),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || "Preview failed");
    }
    const data = await resp.json();
    state.previewCache.set(cacheKey, data.preview_url);
    if (state.activeClip?.id === clip.id) {
      attachPreviewSources(data.preview_url);
    }
  } catch (err) {
    previewErr.textContent = err.message || "Could not load video preview. Click below to retry.";
    previewErr.classList.remove("hidden");
    placeholder.classList.remove("hidden");
    console.error(err);
  } finally {
    loading.classList.add("hidden");
  }
}

function attachPreviewSources(url) {
  const mainVid = el("mainPreviewVideo");
  const bgVid = el("blurBgVideo");
  mainVid.src = url;
  bgVid.src = url;
  mainVid.currentTime = 0;
  bgVid.currentTime = 0;
  mainVid.playbackRate = state.style.pacing_speed;
  bgVid.playbackRate = state.style.pacing_speed;
  updatePlayerIcons(false);
  mainVid.play().then(() => {
    if (state.style.layout === "blur_fit") bgVid.play().catch(() => {});
    if (state.commentaryPreviewUrl) {
      state.commentaryAudioEl.currentTime = 0;
      state.commentaryAudioEl.play().catch(() => {});
    }
    updatePlayerIcons(true);
  }).catch(() => {});
}

function renderTranscriptEditor() {
  const container = el("transcriptEditor");
  container.innerHTML = "";
  const segs = state.activeClip?.transcript || [];
  if (!segs.length) {
    container.innerHTML = `<p style="font-size:0.82rem;color:var(--muted);margin:6px 0;">No captions on this clip yet. Click <strong>+ Add Line</strong> to write your own.</p>`;
    return;
  }

  segs.forEach((seg) => {
    const row = document.createElement("div");
    row.className = "tx-row";
    const relTime = Math.max(0, seg.start - state.activeClip.start);

    const timeBtn = document.createElement("button");
    timeBtn.type = "button";
    timeBtn.className = "tx-time";
    timeBtn.textContent = fmtTime(seg.start);
    timeBtn.title = "Jump preview to this line";
    timeBtn.addEventListener("click", () => {
      const vid = el("mainPreviewVideo");
      vid.currentTime = relTime;
      el("blurBgVideo").currentTime = relTime;
      updateCaptionOverlay(relTime);
    });

    const input = document.createElement("input");
    input.type = "text";
    input.className = "tx-input";
    input.value = seg.text;
    input.addEventListener("input", () => {
      seg.text = input.value;
      const tokens = input.value.trim().split(/\s+/).filter(Boolean);
      const step = Math.max(0.1, (seg.end - seg.start) / Math.max(1, tokens.length));
      seg.words = tokens.map((w, wi) => ({
        word: w,
        start: Number((seg.start + wi * step).toFixed(3)),
        end: Number((seg.start + (wi + 1) * step).toFixed(3)),
      }));
      updateCaptionOverlay(el("mainPreviewVideo").currentTime || 0);
    });

    row.appendChild(timeBtn);
    row.appendChild(input);
    container.appendChild(row);
  });
}

function getWordChunks() {
  if (!state.activeClip) return [];
  const clipStart = state.activeClip.start;
  const clipEnd = state.activeClip.end;
  const words = [];

  for (const seg of state.activeClip.transcript || []) {
    if (seg.words && seg.words.length) {
      for (const w of seg.words) {
        if (w.end < clipStart - 0.1 || w.start > clipEnd + 0.1) continue;
        const txt = state.style.uppercase ? w.word.toUpperCase() : w.word;
        words.push({
          word: txt,
          start: Math.max(0, w.start - clipStart),
          end: Math.max(0.08, Math.min(clipEnd - clipStart, w.end - clipStart)),
        });
      }
    } else if (seg.text) {
      const toks = seg.text.trim().split(/\s+/).filter(Boolean);
      const sRel = Math.max(0, seg.start - clipStart);
      const eRel = Math.max(sRel + 0.2, Math.min(clipEnd - clipStart, seg.end - clipStart));
      const step = (eRel - sRel) / Math.max(1, toks.length);
      toks.forEach((tok, idx) => {
        words.push({
          word: state.style.uppercase ? tok.toUpperCase() : tok,
          start: sRel + idx * step,
          end: sRel + (idx + 1) * step,
        });
      });
    }
  }

  words.sort((a, b) => a.start - b.start);
  const chunks = [];
  let cur = [];
  const limit = state.style.words_per_line;
  for (const w of words) {
    if (cur.length && (cur.length >= limit || w.start - cur[cur.length - 1].end > 0.7)) {
      chunks.push(cur);
      cur = [];
    }
    cur.push(w);
  }
  if (cur.length) chunks.push(cur);
  return chunks;
}

function updateCaptionOverlay(relTime) {
  const overlay = el("captionOverlay");
  const biEl = el("bilingualSubOverlay");

  if (state.style.preset === "none") {
    overlay.innerHTML = "";
    biEl.classList.add("hidden");
    return;
  }

  const chunks = getWordChunks();
  let activeChunk = null;
  for (const ch of chunks) {
    if (relTime >= ch[0].start - 0.05 && relTime <= ch[ch.length - 1].end + 0.12) {
      activeChunk = ch;
      break;
    }
  }

  if (!activeChunk) {
    overlay.innerHTML = "";
  } else {
    const scaledPx = Math.round((state.style.font_size / 1080) * 310);
    overlay.style.fontSize = `${Math.max(14, scaledPx)}px`;

    overlay.innerHTML = activeChunk
      .map((w) => {
        const isActive = relTime >= w.start - 0.02 && relTime <= w.end + 0.04;
        let color = state.style.primary_color;
        if (isActive) color = state.style.highlight_color;
        else if (state.style.power_word_highlight && isPowerWord(w.word)) color = state.style.power_word_color;
        return `<span class="caption-word ${isActive ? "active" : ""}" style="color:${color}">${escapeHtml(w.word)}</span>`;
      })
      .join("");
  }

  if (state.style.bilingual && state.activeClip) {
    const absTime = state.activeClip.start + relTime;
    const seg = (state.activeClip.transcript || []).find(
      (s) => s.secondary_text && absTime >= s.start - 0.1 && absTime <= s.end + 0.15
    );
    if (seg) {
      biEl.textContent = seg.secondary_text;
      biEl.classList.remove("hidden");
    } else {
      biEl.classList.add("hidden");
    }
  } else {
    biEl.classList.add("hidden");
  }
}

function updateRetentionProgress(cur, dur) {
  const fill = el("retentionBarFill");
  if (!fill) return;
  const pct = dur > 0 ? Math.min(100, Math.max(0, (cur / dur) * 100)) : 0;
  fill.style.width = `${pct}%`;
  fill.style.background = state.style.highlight_color;
}

function updateOverlayStyling() {
  const stack = el("captionStack");
  stack.className = `caption-stack pos-${state.style.position}`;

  const overlay = el("captionOverlay");
  overlay.className = `caption-overlay preset-${state.style.preset}`;

  const frame = el("phoneFrame");
  const mainVid = el("mainPreviewVideo");
  const bgVid = el("blurBgVideo");
  const blurDarken = el("blurDarken");

  if (state.style.layout === "blur_fit") {
    frame.classList.add("layout-blur");
    bgVid.classList.remove("hidden");
    blurDarken.classList.remove("hidden");
    el("cropOffsetGroup").classList.add("hidden");
    mainVid.style.objectPosition = "center center";
  } else {
    frame.classList.remove("layout-blur");
    bgVid.classList.add("hidden");
    blurDarken.classList.add("hidden");
    el("cropOffsetGroup").classList.remove("hidden");
    mainVid.style.objectPosition = `${Math.round(state.style.crop_x_offset * 100)}% center`;
  }

  const transforms = [];
  if (state.style.mirror_video) transforms.push("scaleX(-1)");
  mainVid.style.transform = transforms.join(" ");
  const lookFilters = {
    vivid_creator: "contrast(1.07) saturate(1.14) brightness(1.015)",
    warm_cinema: "contrast(1.10) saturate(1.06) sepia(0.10)",
    crisp_clean: "contrast(1.05) saturate(1.05) brightness(1.03)",
    original: "",
  };
  mainVid.style.filter = lookFilters[state.style.enhance_look] || "";
  mainVid.playbackRate = state.style.pacing_speed;
  bgVid.playbackRate = state.style.pacing_speed;

  const banner = el("hookBannerOverlay");
  if (state.style.show_hook_banner && (state.style.hook_banner_text || "").trim()) {
    banner.textContent = state.style.hook_banner_text.trim();
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }

  const wm = el("watermarkOverlay");
  if ((state.style.watermark_text || "").trim()) {
    wm.textContent = state.style.watermark_text.trim();
    wm.classList.remove("hidden");
  } else {
    wm.classList.add("hidden");
  }

  const cr = el("creditOverlay");
  if ((state.style.credit_text || "").trim()) {
    cr.textContent = state.style.credit_text.trim();
    cr.classList.remove("hidden");
  } else {
    cr.classList.add("hidden");
  }

  const retBar = el("retentionBarOverlay");
  if (state.style.retention_bar === "none") {
    retBar.classList.add("hidden");
  } else {
    retBar.classList.remove("hidden", "pos-top", "pos-bottom");
    retBar.classList.add(`pos-${state.style.retention_bar}`);
    updateRetentionProgress(mainVid.currentTime || 0, mainVid.duration || state.activeClip?.duration || 0);
  }

  updateCaptionOverlay(mainVid.currentTime || 0);
}

function updatePlayerIcons(isPlaying) {
  el("playIcon").classList.toggle("hidden", isPlaying);
  el("pauseIcon").classList.toggle("hidden", !isPlaying);
}

function initPlayerControls() {
  const mainVid = el("mainPreviewVideo");
  const bgVid = el("blurBgVideo");
  const scrubber = el("playerScrubber");
  const readout = el("playerTimeReadout");

  const syncFrame = () => {
    const cur = mainVid.currentTime || 0;
    const dur = mainVid.duration || state.activeClip?.duration || 0;
    readout.textContent = `${fmtTime(cur)} / ${fmtTime(dur)}`;
    if (dur > 0) scrubber.value = String((cur / dur) * 100);
    updateCaptionOverlay(cur);
    updateRetentionProgress(cur, dur);

    if (state.style.layout === "blur_fit" && Math.abs(bgVid.currentTime - cur) > 0.18) {
      bgVid.currentTime = cur;
    }

    if (!mainVid.paused && !mainVid.ended) {
      state.rafId = requestAnimationFrame(syncFrame);
    }
  };

  mainVid.addEventListener("play", () => {
    updatePlayerIcons(true);
    if (state.style.layout === "blur_fit") bgVid.play().catch(() => {});
    if (state.commentaryPreviewUrl) {
      state.commentaryAudioEl.currentTime = mainVid.currentTime || 0;
      state.commentaryAudioEl.play().catch(() => {});
      mainVid.volume = state.style.original_audio_duck;
    } else {
      mainVid.volume = 1.0;
    }
    cancelAnimationFrame(state.rafId);
    state.rafId = requestAnimationFrame(syncFrame);
  });

  mainVid.addEventListener("pause", () => {
    updatePlayerIcons(false);
    bgVid.pause();
    state.commentaryAudioEl.pause();
    cancelAnimationFrame(state.rafId);
  });

  mainVid.addEventListener("ended", () => {
    updatePlayerIcons(false);
    bgVid.pause();
    state.commentaryAudioEl.pause();
  });

  mainVid.addEventListener("timeupdate", () => {
    const cur = mainVid.currentTime || 0;
    const dur = mainVid.duration || state.activeClip?.duration || 0;
    readout.textContent = `${fmtTime(cur)} / ${fmtTime(dur)}`;
    if (dur > 0) scrubber.value = String((cur / dur) * 100);
    updateCaptionOverlay(cur);
    updateRetentionProgress(cur, dur);
  });

  el("playPauseBtn").addEventListener("click", () => {
    if (!mainVid.src) return;
    if (mainVid.paused) mainVid.play();
    else mainVid.pause();
  });

  scrubber.addEventListener("input", () => {
    const dur = mainVid.duration || 0;
    if (!dur) return;
    const target = (Number(scrubber.value) / 100) * dur;
    mainVid.currentTime = target;
    bgVid.currentTime = target;
    if (state.commentaryPreviewUrl) state.commentaryAudioEl.currentTime = target;
    updateCaptionOverlay(target);
    updateRetentionProgress(target, dur);
  });

  el("muteBtn").addEventListener("click", () => {
    mainVid.muted = !mainVid.muted;
    el("muteBtn").style.opacity = mainVid.muted ? "0.5" : "1";
  });

  el("loadPreviewBtn").addEventListener("click", () => {
    if (state.activeClip) loadClipPreviewVideo(state.activeClip);
  });
}

async function translateActiveClipCaptions() {
  if (!state.activeClip || !state.activeClip.transcript?.length) return;
  const targetLang = el("captionLanguageSelect").value;
  state.style.language = targetLang;
  const indicator = el("translatingIndicator");
  indicator.classList.remove("hidden");

  const ai = getAiSettings();
  try {
    const resp = await fetch("/api/translate-captions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        target_lang: targetLang,
        bilingual: state.style.bilingual,
        segments: state.activeClip.transcript,
        ai_provider: ai.ai_provider,
        api_key: ai.api_key || null,
      }),
    });
    if (!resp.ok) throw new Error("Translation failed");
    const data = await resp.json();
    state.activeClip.transcript = data.segments;
    renderTranscriptEditor();
    updateCaptionOverlay(el("mainPreviewVideo").currentTime || 0);
  } catch (err) {
    console.error(err);
  } finally {
    indicator.classList.add("hidden");
  }
}

function initVoiceoverControls() {
  const recBtn = el("recordVoiceBtn");
  const uploadInput = el("uploadAudioInput");
  const clearBtn = el("clearVoiceBtn");
  const statusEl = el("voiceoverStatus");

  const uploadBlob = async (blob, filename) => {
    statusEl.textContent = "Uploading...";
    const fd = new FormData();
    fd.append("file", blob, filename);
    const resp = await fetch("/api/upload-audio", { method: "POST", body: fd });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || "Upload failed");
    state.commentaryAudioId = data.audio_id;
    if (state.commentaryPreviewUrl) URL.revokeObjectURL(state.commentaryPreviewUrl);
    state.commentaryPreviewUrl = URL.createObjectURL(blob);
    state.commentaryAudioEl.src = state.commentaryPreviewUrl;
    statusEl.textContent = "Voice ready";
    clearBtn.classList.remove("hidden");
  };

  recBtn.addEventListener("click", async () => {
    if (state.mediaRecorder && state.mediaRecorder.state === "recording") {
      state.mediaRecorder.stop();
      recBtn.textContent = "Record Mic";
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      state.recordedChunks = [];
      const mr = new MediaRecorder(stream);
      state.mediaRecorder = mr;
      mr.ondataavailable = (ev) => {
        if (ev.data.size > 0) state.recordedChunks.push(ev.data);
      };
      mr.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(state.recordedChunks, { type: "audio/webm" });
        await uploadBlob(blob, "commentary.webm");
      };
      mr.start();
      recBtn.textContent = "Stop Recording";
      statusEl.textContent = "Recording...";
    } catch (err) {
      statusEl.textContent = "Mic denied";
    }
  });

  uploadInput.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      await uploadBlob(file, file.name);
    } catch (err) {
      statusEl.textContent = "Upload error";
    }
  });

  clearBtn.addEventListener("click", () => {
    state.commentaryAudioId = null;
    if (state.commentaryPreviewUrl) URL.revokeObjectURL(state.commentaryPreviewUrl);
    state.commentaryPreviewUrl = null;
    state.commentaryAudioEl.pause();
    state.commentaryAudioEl.src = "";
    statusEl.textContent = "None";
    clearBtn.classList.add("hidden");
    el("mainPreviewVideo").volume = 1.0;
  });

  el("duckSlider").addEventListener("input", (e) => {
    state.style.original_audio_duck = Number(e.target.value);
    el("duckVal").textContent = `${Math.round(state.style.original_audio_duck * 100)}%`;
    if (state.commentaryPreviewUrl) {
      el("mainPreviewVideo").volume = state.style.original_audio_duck;
    }
  });
}

function initInspectorControls() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      el(btn.dataset.tab).classList.add("active");
    });
  });

  document.querySelectorAll(".copy-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = el(btn.dataset.copyTarget);
      if (!target) return;
      navigator.clipboard?.writeText(target.value);
      const old = btn.textContent;
      btn.textContent = "Copied!";
      setTimeout(() => (btn.textContent = old), 1200);
    });
  });

  el("translateCaptionsBtn").addEventListener("click", translateActiveClipCaptions);
  el("bilingualToggle").addEventListener("change", (e) => {
    state.style.bilingual = e.target.checked;
    updateCaptionOverlay(el("mainPreviewVideo").currentTime || 0);
  });

  document.querySelectorAll("#layoutControl .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#layoutControl .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.style.layout = btn.dataset.layout;
      updateOverlayStyling();
    });
  });

  el("cropOffsetSlider").addEventListener("input", (e) => {
    const v = Number(e.target.value);
    state.style.crop_x_offset = v;
    const pct = Math.round(v * 100);
    el("cropOffsetVal").textContent = pct === 50 ? "Center (50%)" : `${pct}%`;
    updateOverlayStyling();
  });

  document.querySelectorAll("#presetGrid .preset-card").forEach((card) => {
    card.addEventListener("click", () => {
      document.querySelectorAll("#presetGrid .preset-card").forEach((c) => c.classList.remove("active"));
      card.classList.add("active");
      const preset = card.dataset.preset;
      state.style.preset = preset;
      const def = PRESET_DEFAULTS[preset];
      if (def) {
        state.style.primary_color = def.primary;
        state.style.highlight_color = def.highlight;
        state.style.uppercase = def.uppercase;
        state.style.font_size = def.size;
        el("primaryColorPicker").value = def.primary;
        el("highlightColorPicker").value = def.highlight;
        el("uppercaseToggle").checked = def.uppercase;
        el("fontSizeSlider").value = String(def.size);
        el("fontSizeVal").textContent = `${def.size}px`;
      }
      updateOverlayStyling();
    });
  });

  el("captionPosition").addEventListener("change", (e) => {
    state.style.position = e.target.value;
    updateOverlayStyling();
  });

  el("wordsPerLine").addEventListener("change", (e) => {
    state.style.words_per_line = Number(e.target.value);
    updateOverlayStyling();
  });

  el("fontSizeSlider").addEventListener("input", (e) => {
    state.style.font_size = Number(e.target.value);
    el("fontSizeVal").textContent = `${state.style.font_size}px`;
    updateOverlayStyling();
  });

  el("primaryColorPicker").addEventListener("input", (e) => {
    state.style.primary_color = e.target.value;
    updateOverlayStyling();
  });

  el("highlightColorPicker").addEventListener("input", (e) => {
    state.style.highlight_color = e.target.value;
    updateOverlayStyling();
  });

  el("uppercaseToggle").addEventListener("change", (e) => {
    state.style.uppercase = e.target.checked;
    updateOverlayStyling();
  });

  el("powerWordToggle").addEventListener("change", (e) => {
    state.style.power_word_highlight = e.target.checked;
    updateOverlayStyling();
  });

  el("retentionBarSelect").addEventListener("change", (e) => {
    state.style.retention_bar = e.target.value;
    updateOverlayStyling();
  });

  el("pacingSpeedSelect").addEventListener("change", (e) => {
    state.style.pacing_speed = Number(e.target.value);
    updateOverlayStyling();
  });

  el("enhanceLookSelect").addEventListener("change", (e) => {
    state.style.enhance_look = e.target.value;
    state.style.color_polish = e.target.value !== "original";
    updateOverlayStyling();
  });

  el("hdSharpenToggle").addEventListener("change", (e) => {
    state.style.hd_sharpen = e.target.checked;
  });

  el("motionPulseToggle").addEventListener("change", (e) => {
    state.style.motion_pulse = e.target.checked;
  });

  el("studioAudioToggle").addEventListener("change", (e) => {
    state.style.studio_audio = e.target.checked;
  });

  el("mirrorVideoToggle").addEventListener("change", (e) => {
    state.style.mirror_video = e.target.checked;
    updateOverlayStyling();
  });

  el("watermarkInput").addEventListener("input", (e) => {
    state.style.watermark_text = e.target.value;
    updateOverlayStyling();
  });

  el("creditInput").addEventListener("input", (e) => {
    state.style.credit_text = e.target.value;
    updateOverlayStyling();
  });

  el("hookZoomToggle").addEventListener("change", (e) => {
    state.style.hook_zoom = e.target.checked;
  });

  el("loudnormToggle").addEventListener("change", (e) => {
    state.style.loudnorm = e.target.checked;
  });

  el("hookBannerToggle").addEventListener("change", (e) => {
    state.style.show_hook_banner = e.target.checked;
    el("hookBannerInput").classList.toggle("hidden", !e.target.checked);
    updateOverlayStyling();
  });

  el("hookBannerInput").addEventListener("input", (e) => {
    e.target.dataset.auto = "0";
    state.style.hook_banner_text = e.target.value;
    updateOverlayStyling();
  });

  el("applyTrimBtn").addEventListener("click", async () => {
    if (!state.activeClip) return;
    const ns = Math.max(0, Number(el("trimStartInput").value));
    const ne = Math.min(state.analysis.duration || 99999, Number(el("trimEndInput").value));
    if (ne <= ns + 1.5) return;
    state.activeClip.start = ns;
    state.activeClip.end = ne;
    state.activeClip.duration = Number((ne - ns).toFixed(2));
    el("activeClipRange").textContent = `${fmtTime(ns)} – ${fmtTime(ne)} (${Math.round(state.activeClip.duration)}s)`;
    drawHeatmap();
    await loadClipPreviewVideo(state.activeClip);
  });

  el("addCustomCaptionBtn").addEventListener("click", () => {
    if (!state.activeClip) return;
    const curRel = el("mainPreviewVideo").currentTime || 0;
    const absS = Number((state.activeClip.start + curRel).toFixed(2));
    const absE = Number(Math.min(state.activeClip.end, absS + 2.5).toFixed(2));
    const words = ["Custom", "caption", "line"];
    const step = (absE - absS) / words.length;
    state.activeClip.transcript.push({
      start: absS,
      end: absE,
      text: words.join(" "),
      words: words.map((w, i) => ({
        word: w,
        start: Number((absS + i * step).toFixed(3)),
        end: Number((absS + (i + 1) * step).toFixed(3)),
      })),
    });
    renderTranscriptEditor();
    updateCaptionOverlay(curRel);
  });

  initVoiceoverControls();

  el("clipSortToggle").addEventListener("change", (e) => {
    if (!state.analysis?.clips?.length) return;
    const mode = e.target.value;
    const clips = state.analysis.clips;
    if (mode === "timeline") clips.sort((a, b) => a.start - b.start);
    else if (mode === "heatmap") clips.sort((a, b) => (b.heatmap_peak || 0) - (a.heatmap_peak || 0) || b.virality_score - a.virality_score);
    else if (mode === "duration") clips.sort((a, b) => b.duration - a.duration);
    else clips.sort((a, b) => b.virality_score - a.virality_score);
    renderClipCards();
    drawHeatmap();
  });
}

function buildRenderPayload(clip) {
  return {
    video_id: state.analysis.video_id,
    youtube_url: state.analysis.youtube_url,
    clip_id: clip.id,
    title: clip.title,
    start: clip.start,
    end: clip.end,
    layout: state.style.layout,
    crop_x_offset: state.style.crop_x_offset,
    retention_bar: state.style.retention_bar,
    hook_zoom: state.style.hook_zoom,
    loudnorm: state.style.loudnorm,
    color_polish: state.style.color_polish,
    enhance_look: state.style.enhance_look,
    hd_sharpen: state.style.hd_sharpen,
    motion_pulse: state.style.motion_pulse,
    studio_audio: state.style.studio_audio,
    mirror_video: state.style.mirror_video,
    pacing_speed: state.style.pacing_speed,
    voice_clarity: state.style.voice_clarity,
    commentary_audio_id: state.commentaryAudioId || null,
    original_audio_duck: state.style.original_audio_duck,
    caption_style: {
      preset: state.style.preset,
      language: state.style.language,
      bilingual: state.style.bilingual,
      position: state.style.position,
      font_size: state.style.font_size,
      primary_color: state.style.primary_color,
      highlight_color: state.style.highlight_color,
      power_word_color: state.style.power_word_color,
      power_word_highlight: state.style.power_word_highlight,
      uppercase: state.style.uppercase,
      words_per_line: state.style.words_per_line,
      show_hook_banner: state.style.show_hook_banner,
      hook_banner_text: state.style.show_hook_banner
        ? state.style.hook_banner_text || clip.hook_line
        : null,
      watermark_text: state.style.watermark_text || null,
      credit_text: state.style.credit_text || null,
    },
    transcript: clip.transcript,
  };
}

function initAnalyzeForm() {
  el("analyzeForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const url = el("youtubeUrlInput").value.trim();
    if (!url) return;

    const errBanner = el("analyzeError");
    const progBanner = el("analyzeProgress");
    const btn = el("analyzeBtn");

    errBanner.classList.add("hidden");
    progBanner.classList.remove("hidden");
    btn.disabled = true;

    const ai = getAiSettings();
    try {
      const resp = await fetch("/api/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url,
          clip_length_pref: el("lengthPref").value,
          max_clips: Number(el("maxClips").value),
          clip_order: el("clipOrderSelect").value,
          topic_filter: el("topicFilter").value.trim() || null,
          ai_provider: ai.ai_provider,
          api_key: ai.api_key || null,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || "Analysis failed");

      state.analysis = data;
      state.previewCache.clear();
      state.style.language = data.source_language || "en";
      el("captionLanguageSelect").value = state.style.language;

      // Auto-populate source attribution credit
      const handleClean = (data.channel || "Creator").replace(/\s+/g, "");
      const defaultCredit = `Source: @${handleClean}`;
      el("creditInput").value = defaultCredit;
      state.style.credit_text = defaultCredit;

      el("sourceThumb").src = data.thumbnail;
      el("sourceTitle").textContent = data.title;
      el("sourceChannel").textContent = data.channel;
      el("sourceDurationBadge").textContent = fmtTime(data.duration);
      const modeMap = {
        "heuristic+heatmap": "Smart Hook Finder",
        "sequential-split": "Sequential Parts",
      };
      el("analysisModeBadge").textContent = modeMap[data.analysis_mode] || data.analysis_mode;

      const orderChoice = el("clipOrderSelect").value;
      el("clipSortToggle").value =
        orderChoice === "chronological" || orderChoice === "sequential"
          ? "timeline"
          : orderChoice === "heatmap"
          ? "heatmap"
          : "score";
      el("heatmapBadge").classList.toggle("hidden", !data.has_heatmap);
      el("noticeText").textContent = data.notice || "";

      const licBadge = el("licenseBadge");
      if (data.is_creative_commons) {
        licBadge.textContent = "Creative Commons (Attribution)";
        licBadge.className = "badge badge-emerald";
        el("licenseAdviceText").textContent =
          "This video uses a Creative Commons license. Keep the source credit enabled to attribute the original creator.";
      } else {
        licBadge.textContent = "Standard License — Add Commentary & Credit";
        licBadge.className = "badge badge-amber";
        el("licenseAdviceText").textContent =
          "This video carries a Standard YouTube License. To stay safe from copyright claims, only use clips you have permission for or add your own commentary/review and visible credit.";
      }

      el("studioWorkspace").classList.remove("hidden");
      updateOverlayStyling();

      if (data.clips && data.clips.length) {
        await selectClip(data.clips[0]);
      } else {
        renderClipCards();
        drawHeatmap();
      }
    } catch (err) {
      errBanner.textContent = err.message || "Could not read that YouTube link.";
      errBanner.classList.remove("hidden");
    } finally {
      progBanner.classList.add("hidden");
      btn.disabled = false;
    }
  });
}

function initExportFlow() {
  const modal = el("exportModal");
  el("closeExportBtn").addEventListener("click", () => {
    clearInterval(state.renderPollTimer);
    modal.classList.add("hidden");
  });

  el("exportClipBtn").addEventListener("click", async () => {
    if (!state.activeClip || !state.analysis) return;

    clearInterval(state.renderPollTimer);
    el("exportModalTitle").textContent = "Saving Your Short...";
    el("exportProgressView").classList.remove("hidden");
    el("exportDoneView").classList.add("hidden");
    el("renderErrorBanner").classList.add("hidden");
    el("renderProgressBar").style.width = "8%";
    el("renderStatusText").textContent = "Preparing your video...";
    modal.classList.remove("hidden");

    try {
      const resp = await fetch("/api/render", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(buildRenderPayload(state.activeClip)),
      });
      const job = await resp.json();
      if (!resp.ok) throw new Error(job.detail || "Failed to queue render");

      state.renderPollTimer = setInterval(async () => {
        try {
          const jr = await fetch(`/api/jobs/${job.job_id}`);
          const status = await jr.json();
          el("renderProgressBar").style.width = `${status.progress}%`;
          el("renderStatusText").textContent = status.message;

          if (status.status === "completed") {
            clearInterval(state.renderPollTimer);
            el("exportModalTitle").textContent = "Your Short is Ready!";
            el("exportProgressView").classList.add("hidden");
            el("exportDoneView").classList.remove("hidden");
            el("finalRenderedVideo").src = status.output_url;
            el("downloadMp4Link").href = `${status.output_url}?download=1`;
          } else if (status.status === "failed") {
            clearInterval(state.renderPollTimer);
            el("renderErrorBanner").textContent = status.error || "Render failed.";
            el("renderErrorBanner").classList.remove("hidden");
          }
        } catch (pollErr) {
          clearInterval(state.renderPollTimer);
          el("renderErrorBanner").textContent = pollErr.message;
          el("renderErrorBanner").classList.remove("hidden");
        }
      }, 800);
    } catch (err) {
      el("renderErrorBanner").textContent = err.message;
      el("renderErrorBanner").classList.remove("hidden");
    }
  });

  const batchModal = el("batchModal");
  el("closeBatchBtn").addEventListener("click", () => {
    clearInterval(state.batchPollTimer);
    batchModal.classList.add("hidden");
  });

  el("batchExportBtn").addEventListener("click", async () => {
    const clips = (state.analysis?.clips || []).slice(0, 3);
    if (!clips.length) return;

    clearInterval(state.batchPollTimer);
    batchModal.classList.remove("hidden");
    const listEl = el("batchJobsList");
    listEl.innerHTML = "<p class='render-status-text'>Queueing your top 3 clips...</p>";

    try {
      const resp = await fetch("/api/render/batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clips: clips.map(buildRenderPayload) }),
      });
      const jobs = await resp.json();
      if (!resp.ok) throw new Error(jobs.detail || "Batch export failed");

      const renderBatchRows = (statuses) => {
        listEl.innerHTML = statuses
          .map((st, idx) => {
            const dlBtn =
              st.status === "completed" && st.output_url
                ? `<a class="btn btn-primary btn-xs" href="${st.output_url}?download=1" download>Download MP4</a>`
                : `<span class="badge badge-dark">${st.progress}%</span>`;
            return `
              <div class="batch-job-item">
                <div class="batch-job-top">
                  <span>#${idx + 1} ${escapeHtml(st.title || "Clip")}</span>
                  ${dlBtn}
                </div>
                <div class="progress-track"><div class="progress-fill" style="width:${st.progress}%"></div></div>
                <div class="batch-job-status">${escapeHtml(st.error || st.message)}</div>
              </div>
            `;
          })
          .join("");
      };

      renderBatchRows(jobs);

      state.batchPollTimer = setInterval(async () => {
        const updated = await Promise.all(
          jobs.map((j) => fetch(`/api/jobs/${j.job_id}`).then((r) => r.json()))
        );
        renderBatchRows(updated);
        if (updated.every((u) => u.status === "completed" || u.status === "failed")) {
          clearInterval(state.batchPollTimer);
        }
      }, 900);
    } catch (err) {
      listEl.innerHTML = `<div class="error-banner">${escapeHtml(err.message)}</div>`;
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  initSettingsModal();
  initPlayerControls();
  initInspectorControls();
  initAnalyzeForm();
  initExportFlow();
  updateOverlayStyling();
});
