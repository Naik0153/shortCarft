const state = {
  analysis: null,
  activeClip: null,
  previewCache: new Map(),
  previewAbortController: null,
  previewRequestId: 0,
  activePreviewUrl: null,
  renderPollTimer: null,
  batchPollTimer: null,
  rafId: null,
  mediaRecorder: null,
  recordedChunks: [],
  commentaryAudioId: null,
  commentaryPreviewUrl: null,
  commentaryAudioEl: new Audio(),
  style: {
    resolution: "4k",
    remove_watermark: false,
    layout: "crop_9_16",
    crop_x_offset: 0.5,
    crop_y_offset: 0.5,
    frame_zoom: 1.0,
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
    hook_banner_position: "top",
    hook_banner_scale: 1.0,
    hook_banner_style: "solid_card",
    hook_banner_bg: "#FFFFFF",
    hook_banner_color: "#111111",
    watermark_text: "",
    watermark_position: "bottom_center",
    watermark_scale: 1.0,
    watermark_style: "clean",
    watermark_color: "#FFFFFF",
    perm_watermark_position: "top_right",
    perm_watermark_scale: 1.0,
    perm_watermark_style: "pill",
    credit_text: "",
    retention_bar: "top",
    hook_zoom: false,
    loudnorm: true,
    color_polish: true,
    enhance_look: "vivid_creator",
    hd_sharpen: true,
    motion_pulse: false,
    studio_audio: true,
    mirror_video: false,
    pacing_speed: 1.0,
    voice_clarity: false,
    original_audio_duck: 0.3,
  },
};

const QUICK_DISPOSABLE_CHECK = new Set([
  "mailinator.com", "tempmail.com", "temp-mail.org", "temp-mail.io", "10minutemail.com",
  "guerrillamail.com", "yopmail.com", "throwawaymail.com", "getnada.com", "sharklasers.com",
  "trashmail.com", "dispostable.com", "maildrop.cc", "fakeinbox.com", "mohmal.com",
  "discard.email", "mailsac.com", "burnermail.io", "mytemp.email", "emailondeck.com",
]);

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

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatApiError(data, fallback) {
  if (data && data.title && data.detail) return `${data.title}: ${data.detail}`;
  return (data && data.detail) || fallback;
}

async function apiFetch(url, options = {}) {
  return fetch(url, options);
}

function buildClipDownloadUrl(url) {
  if (!url) return "#";
  if (url.startsWith("/api/media/renders/") && !url.includes("?")) {
    return `${url}?download=1`;
  }
  return url;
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

  const frag = document.createDocumentFragment();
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
    frag.appendChild(card);
  });
  container.appendChild(frag);
}

function miniBar(label, val) {
  return `
    <div class="mini-bar-item">
      <div>${label} <strong>${val}</strong></div>
      <div class="mini-bar-track"><div class="mini-bar-fill" style="width:${val}%"></div></div>
    </div>
  `;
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

  if (state.previewAbortController) {
    state.previewAbortController.abort();
    state.previewAbortController = null;
  }
  const reqId = ++state.previewRequestId;

  mainVid.pause();
  bgVid.pause();
  state.commentaryAudioEl.pause();
  state.activePreviewUrl = null;
  placeholder.classList.add("hidden");
  previewErr.classList.add("hidden");
  previewErr.textContent = "";

  const cacheKey = `${state.analysis.video_id}_${clip.start.toFixed(1)}_${clip.end.toFixed(1)}`;
  if (state.previewCache.has(cacheKey)) {
    loading.classList.remove("hidden");
    attachPreviewSources(state.previewCache.get(cacheKey), reqId, cacheKey);
    return;
  }

  const controller = new AbortController();
  state.previewAbortController = controller;
  loading.classList.remove("hidden");
  try {
    const resp = await apiFetch("/api/preview-clip", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
      body: JSON.stringify({
        video_id: state.analysis.video_id,
        youtube_url: state.analysis.youtube_url,
        start: clip.start,
        end: clip.end,
      }),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(formatApiError(err, "Preview failed"));
    }
    const data = await resp.json();
    if (reqId !== state.previewRequestId || state.activeClip?.id !== clip.id) {
      return;
    }
    state.previewCache.set(cacheKey, data.preview_url);
    attachPreviewSources(data.preview_url, reqId, cacheKey);
  } catch (err) {
    if (err.name === "AbortError" || reqId !== state.previewRequestId) return;
    loading.classList.add("hidden");
    previewErr.textContent = err.message || "Could not load video preview. Click below to retry.";
    previewErr.classList.remove("hidden");
    placeholder.classList.remove("hidden");
  } finally {
    if (state.previewAbortController === controller) {
      state.previewAbortController = null;
    }
  }
}

function needsBlurBackground() {
  return state.style.layout !== "original" && (state.style.layout === "blur_fit" || state.style.frame_zoom < 0.99);
}

function attachPreviewSources(url, reqId, cacheKey) {
  const mainVid = el("mainPreviewVideo");
  const bgVid = el("blurBgVideo");
  const loading = el("videoLoadingOverlay");
  const placeholder = el("videoPlaceholder");
  const previewErr = el("previewErrorText");

  state.activePreviewUrl = url;
  const needsBg = needsBlurBackground();

  mainVid.onloadeddata = null;
  mainVid.oncanplay = null;
  mainVid.onerror = null;

  let settled = false;
  const onReady = () => {
    if (settled || reqId !== state.previewRequestId) return;
    settled = true;
    loading.classList.add("hidden");
    placeholder.classList.add("hidden");
    previewErr.classList.add("hidden");
    mainVid.playbackRate = state.style.pacing_speed;
    if (needsBg) bgVid.playbackRate = state.style.pacing_speed;
    updatePlayerIcons(false);

    mainVid.play().then(() => {
      if (needsBg) bgVid.play().catch(() => {});
      if (state.commentaryPreviewUrl) {
        state.commentaryAudioEl.currentTime = 0;
        state.commentaryAudioEl.play().catch(() => {});
      }
      updatePlayerIcons(true);
    }).catch((playErr) => {
      // Browsers often block unmuted autoplay after async fetch; retry muted so preview still plays
      if (playErr?.name === "NotAllowedError" && !mainVid.muted) {
        mainVid.muted = true;
        el("muteBtn").style.opacity = "0.5";
        mainVid.play().then(() => {
          if (needsBg) bgVid.play().catch(() => {});
          updatePlayerIcons(true);
        }).catch(() => {});
      }
    });
  };

  const onError = () => {
    if (settled || reqId !== state.previewRequestId) return;
    settled = true;
    if (cacheKey) state.previewCache.delete(cacheKey);
    state.activePreviewUrl = null;
    loading.classList.add("hidden");
    previewErr.textContent = "Preview video could not be decoded or found. Click Load Preview to retry.";
    previewErr.classList.remove("hidden");
    placeholder.classList.remove("hidden");
    updatePlayerIcons(false);
  };

  mainVid.onloadeddata = onReady;
  mainVid.oncanplay = onReady;
  mainVid.onerror = onError;

  mainVid.preload = "auto";
  mainVid.src = url;
  mainVid.currentTime = 0;
  mainVid.load();

  if (needsBg) {
    bgVid.preload = "auto";
    bgVid.src = url;
    bgVid.currentTime = 0;
    bgVid.load();
  } else {
    bgVid.pause();
    bgVid.removeAttribute("src");
    bgVid.load();
  }

  if (mainVid.readyState >= 2) {
    onReady();
  }
}

function renderTranscriptEditor() {
  const container = el("transcriptEditor");
  container.innerHTML = "";
  const segs = state.activeClip?.transcript || [];
  if (!segs.length) {
    container.innerHTML = `<p style="font-size:0.82rem;color:var(--muted);margin:6px 0;">No captions on this clip yet. Click <strong>+ Add Line</strong> to write your own.</p>`;
    return;
  }

  const frag = document.createDocumentFragment();
  segs.forEach((seg) => {
    const row = document.createElement("div");
    row.className = "tx-row";
    const relTime = Math.max(0, seg.start - state.activeClip.start);

    const timeBtn = document.createElement("button");
    timeBtn.type = "button";
    timeBtn.className = "tx-time";
    timeBtn.textContent = fmtTime(seg.start);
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
    frag.appendChild(row);
  });
  container.appendChild(frag);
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

  const xPct = Math.round(state.style.crop_x_offset * 100);
  const yPct = Math.round(state.style.crop_y_offset * 100);

  const isBlurFit = state.style.layout === "blur_fit";
  const isOriginal = state.style.layout === "original";
  const needsBg = needsBlurBackground();
  frame.classList.toggle("layout-blur", isBlurFit);
  frame.classList.toggle("layout-original", isOriginal);
  bgVid.classList.toggle("hidden", !needsBg);
  blurDarken.classList.toggle("hidden", !needsBg);
  mainVid.style.objectPosition = `${xPct}% ${yPct}%`;
  if (needsBg && state.activePreviewUrl && bgVid.getAttribute("src") !== state.activePreviewUrl) {
    bgVid.src = state.activePreviewUrl;
    bgVid.currentTime = mainVid.currentTime || 0;
    if (!mainVid.paused) bgVid.play().catch(() => {});
  }

  const transforms = [];
  mainVid.style.transformOrigin = `${xPct}% ${yPct}%`;
  if (Math.abs(state.style.frame_zoom - 1.0) > 0.01) {
    transforms.push(`scale(${state.style.frame_zoom.toFixed(2)})`);
  }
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
    banner.className = `hook-banner-overlay pos-${state.style.hook_banner_position} style-${state.style.hook_banner_style}`;
    banner.style.backgroundColor = state.style.hook_banner_bg;
    banner.style.color = state.style.hook_banner_color;
    const hbScale = Number(state.style.hook_banner_scale || 1.0).toFixed(2);
    banner.style.transform =
      state.style.hook_banner_position === "center"
        ? `translateY(-50%) scale(${hbScale})`
        : `scale(${hbScale})`;
  } else {
    banner.classList.add("hidden");
  }

  const wm = el("watermarkOverlay");
  if ((state.style.watermark_text || "").trim()) {
    wm.textContent = state.style.watermark_text.trim();
    wm.className = `watermark-overlay pos-${state.style.watermark_position} style-${state.style.watermark_style}`;
    wm.style.color = state.style.watermark_color;
    const wmScale = Number(state.style.watermark_scale || 1.0).toFixed(2);
    if (state.style.watermark_position === "center") {
      wm.style.transform = `translate(-50%, -50%) scale(${wmScale})`;
    } else if (state.style.watermark_position.endsWith("_center")) {
      wm.style.transform = `translateX(-50%) scale(${wmScale})`;
    } else {
      wm.style.transform = `scale(${wmScale})`;
    }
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

  const permWm = el("permanentWatermarkOverlay");
  if (permWm) {
    permWm.className = `permanent-watermark-overlay pos-${state.style.perm_watermark_position} style-${state.style.perm_watermark_style}`;
    const pwScale = Number(state.style.perm_watermark_scale || 1.0).toFixed(2);
    permWm.style.transform = state.style.perm_watermark_position.endsWith("_center")
      ? `translateX(-50%) scale(${pwScale})`
      : `scale(${pwScale})`;
    permWm.classList.toggle("hidden", !!state.style.remove_watermark);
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

    const needsBg = needsBlurBackground();
    if (needsBg && Math.abs(bgVid.currentTime - cur) > 0.18) {
      bgVid.currentTime = cur;
    }

    if (!mainVid.paused && !mainVid.ended) {
      state.rafId = requestAnimationFrame(syncFrame);
    }
  };

  mainVid.addEventListener("play", () => {
    updatePlayerIcons(true);
    const needsBg = needsBlurBackground();
    if (needsBg) bgVid.play().catch(() => {});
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
    const resp = await apiFetch("/api/translate-captions", {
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
    const resp = await apiFetch("/api/upload-audio", { method: "POST", body: fd });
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
  document.querySelectorAll(".inspector-panel .tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".inspector-panel .tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".inspector-panel .tab-pane").forEach((p) => p.classList.remove("active"));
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

  el("exportResolutionSelect").addEventListener("change", (e) => {
    state.style.resolution = e.target.value;
    el("exportClipBtn").textContent =
      state.style.resolution === "4k" ? "Save 4K Vertical Short (1 Credit)" : "Save 1080p Vertical Short (1 Credit)";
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

  let overlayRaf = 0;
  const scheduleOverlayRefresh = () => {
    if (overlayRaf) return;
    overlayRaf = requestAnimationFrame(() => {
      overlayRaf = 0;
      updateOverlayStyling();
    });
  };

  const setZoom = (val) => {
    const z = Math.max(0.6, Math.min(2.2, Number(val)));
    state.style.frame_zoom = Number(z.toFixed(2));
    el("frameZoomSlider").value = String(state.style.frame_zoom);
    el("zoomResetBtn").textContent = `${state.style.frame_zoom.toFixed(2)}×`;
    scheduleOverlayRefresh();
  };

  el("frameZoomSlider").addEventListener("input", (e) => setZoom(e.target.value));
  el("zoomOutBtn").addEventListener("click", () => setZoom(state.style.frame_zoom - 0.1));
  el("zoomInBtn").addEventListener("click", () => setZoom(state.style.frame_zoom + 0.1));
  el("zoomResetBtn").addEventListener("click", () => setZoom(1.0));

  const setXOffset = (val) => {
    const v = Math.max(0, Math.min(1, Number(val)));
    state.style.crop_x_offset = v;
    el("cropOffsetSlider").value = String(v);
    el("cropOffsetVal").textContent = `${Math.round(v * 100)}%`;
    scheduleOverlayRefresh();
  };

  el("cropOffsetSlider").addEventListener("input", (e) => setXOffset(e.target.value));
  document.querySelectorAll(".pan-x-btn").forEach((btn) => {
    btn.addEventListener("click", () => setXOffset(btn.dataset.x));
  });

  const setYOffset = (val) => {
    const v = Math.max(0, Math.min(1, Number(val)));
    state.style.crop_y_offset = v;
    el("cropYOffsetSlider").value = String(v);
    el("cropYOffsetVal").textContent = `${Math.round(v * 100)}%`;
    scheduleOverlayRefresh();
  };

  el("cropYOffsetSlider").addEventListener("input", (e) => setYOffset(e.target.value));
  document.querySelectorAll(".pan-y-btn").forEach((btn) => {
    btn.addEventListener("click", () => setYOffset(btn.dataset.y));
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
    scheduleOverlayRefresh();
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

  el("removeWatermarkToggle").addEventListener("change", (e) => {
    state.style.remove_watermark = e.target.checked;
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
    el("hookBannerOptions").classList.toggle("hidden", !e.target.checked);
    updateOverlayStyling();
  });

  el("hookBannerInput").addEventListener("input", (e) => {
    e.target.dataset.auto = "0";
    state.style.hook_banner_text = e.target.value;
    updateOverlayStyling();
  });

  el("hookBannerPosition").addEventListener("change", (e) => {
    state.style.hook_banner_position = e.target.value;
    updateOverlayStyling();
  });

  el("hookBannerStyle").addEventListener("change", (e) => {
    state.style.hook_banner_style = e.target.value;
    updateOverlayStyling();
  });

  el("hookBannerScaleSlider").addEventListener("input", (e) => {
    state.style.hook_banner_scale = Number(e.target.value);
    el("hookBannerScaleVal").textContent = `${state.style.hook_banner_scale.toFixed(2)}×`;
    scheduleOverlayRefresh();
  });

  el("hookBannerBgPicker").addEventListener("input", (e) => {
    state.style.hook_banner_bg = e.target.value;
    scheduleOverlayRefresh();
  });

  el("hookBannerColorPicker").addEventListener("input", (e) => {
    state.style.hook_banner_color = e.target.value;
    scheduleOverlayRefresh();
  });

  el("watermarkPosition").addEventListener("change", (e) => {
    state.style.watermark_position = e.target.value;
    updateOverlayStyling();
  });

  el("watermarkStyle").addEventListener("change", (e) => {
    state.style.watermark_style = e.target.value;
    updateOverlayStyling();
  });

  el("watermarkScaleSlider").addEventListener("input", (e) => {
    state.style.watermark_scale = Number(e.target.value);
    el("watermarkScaleVal").textContent = `${state.style.watermark_scale.toFixed(2)}×`;
    scheduleOverlayRefresh();
  });

  el("watermarkColorPicker").addEventListener("input", (e) => {
    state.style.watermark_color = e.target.value;
    scheduleOverlayRefresh();
  });

  el("permWatermarkPosition").addEventListener("change", (e) => {
    state.style.perm_watermark_position = e.target.value;
    updateOverlayStyling();
  });

  el("permWatermarkStyle").addEventListener("change", (e) => {
    state.style.perm_watermark_style = e.target.value;
    updateOverlayStyling();
  });

  el("permWatermarkScaleSlider").addEventListener("input", (e) => {
    state.style.perm_watermark_scale = Number(e.target.value);
    el("permWatermarkScaleVal").textContent = `${state.style.perm_watermark_scale.toFixed(2)}×`;
    scheduleOverlayRefresh();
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
    resolution: state.style.resolution,
    remove_watermark: state.style.remove_watermark,
    virality_score: clip.virality_score,
    layout: state.style.layout,
    crop_x_offset: state.style.crop_x_offset,
    crop_y_offset: state.style.crop_y_offset,
    frame_zoom: state.style.frame_zoom,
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
      hook_banner_position: state.style.hook_banner_position,
      hook_banner_scale: state.style.hook_banner_scale,
      hook_banner_style: state.style.hook_banner_style,
      hook_banner_bg: state.style.hook_banner_bg,
      hook_banner_color: state.style.hook_banner_color,
      watermark_text: state.style.watermark_text || null,
      watermark_position: state.style.watermark_position,
      watermark_scale: state.style.watermark_scale,
      watermark_style: state.style.watermark_style,
      watermark_color: state.style.watermark_color,
      perm_watermark_position: state.style.perm_watermark_position,
      perm_watermark_scale: state.style.perm_watermark_scale,
      perm_watermark_style: state.style.perm_watermark_style,
      credit_text: state.style.credit_text || null,
    },
    transcript: clip.transcript,
  };
}

async function applyAnalysisData(data) {
  state.analysis = data;
  state.previewCache.clear();
  state.style.language = data.source_language || "en";
  el("captionLanguageSelect").value = state.style.language;

  if (data.is_short) {
    state.style.layout = "original";
    state.style.frame_zoom = 1.0;
    state.style.crop_x_offset = 0.5;
    state.style.crop_y_offset = 0.5;
    state.style.hook_zoom = false;
    state.style.motion_pulse = false;
    document.querySelectorAll("#layoutControl .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.layout === "original");
    });
    if (el("frameZoomSlider")) el("frameZoomSlider").value = "1.0";
    if (el("cropOffsetSlider")) el("cropOffsetSlider").value = "0.5";
    if (el("cropOffsetVal")) el("cropOffsetVal").textContent = "50%";
    if (el("cropYOffsetSlider")) el("cropYOffsetSlider").value = "0.5";
    if (el("cropYOffsetVal")) el("cropYOffsetVal").textContent = "50%";
    if (el("hookZoomToggle")) el("hookZoomToggle").checked = false;
    if (el("motionPulseToggle")) el("motionPulseToggle").checked = false;
  }

  const handleClean = (data.channel || "Creator").replace(/\s+/g, "");
  const defaultCredit = data.youtube_url && data.youtube_url.startsWith("local://")
    ? "Made with ShortCraft"
    : `Source: @${handleClean}`;
  el("creditInput").value = defaultCredit;
  state.style.credit_text = defaultCredit;

  el("sourceThumb").src = data.thumbnail || "";
  el("sourceTitle").textContent = data.title;
  el("sourceChannel").textContent = data.channel;
  el("sourceDurationBadge").textContent = fmtTime(data.duration);
  const modeMap = {
    "heuristic+heatmap": "Smart Hook Finder",
    "sequential-split": "Sequential Parts",
    "full-short": "Full Short",
    "upload-smart-split": "Uploaded Video Clips",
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
    licBadge.textContent = data.youtube_url?.startsWith("local://") ? "Uploaded Video" : "Creative Commons (Attribution)";
    licBadge.className = "badge badge-emerald";
    el("licenseAdviceText").textContent = data.youtube_url?.startsWith("local://")
      ? "Uploaded video ready for 4K vertical framing, captions, hook banners, and export."
      : "This video uses a Creative Commons license. Keep the source credit enabled to attribute the original creator.";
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
}

async function handleStudioVideoUpload(file) {
  if (!file) return;
  const errBanner = el("analyzeError");
  const progBanner = el("analyzeProgress");
  const btn = el("analyzeBtn");
  const upBtn = el("uploadVideoBtn");

  errBanner.classList.add("hidden");
  progBanner.classList.remove("hidden");
  btn.disabled = true;
  if (upBtn) upBtn.disabled = true;

  try {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("clip_length_pref", el("lengthPref").value);
    fd.append("max_clips", el("maxClips").value);
    fd.append("clip_order", el("clipOrderSelect").value);
    const topic = el("topicFilter").value.trim();
    if (topic) fd.append("topic_filter", topic);

    const resp = await apiFetch("/api/upload-video", { method: "POST", body: fd });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(formatApiError(data, "Video upload failed"));
    await applyAnalysisData(data);
  } catch (err) {
    errBanner.textContent = err.message || "Could not process that uploaded video.";
    errBanner.classList.remove("hidden");
  } finally {
    progBanner.classList.add("hidden");
    btn.disabled = false;
    if (upBtn) upBtn.disabled = false;
  }
}

function initAnalyzeForm() {
  const uploadInput = el("studioVideoUploadInput");
  const uploadBtn = el("uploadVideoBtn");
  if (uploadBtn && uploadInput) {
    uploadBtn.addEventListener("click", () => uploadInput.click());
    uploadInput.addEventListener("change", async () => {
      const f = uploadInput.files?.[0];
      if (f) await handleStudioVideoUpload(f);
      uploadInput.value = "";
    });
  }

  document.querySelectorAll('[data-preset-action="upload"]').forEach((pill) => {
    pill.addEventListener("click", () => uploadInput?.click());
  });

  el("analyzeForm").addEventListener("submit", async (e) => {
    e.preventDefault();

    const url = el("youtubeUrlInput").value.trim();
    if (!url) {
      const errBanner = el("analyzeError");
      errBanner.textContent = "Paste a YouTube link or click Upload Video to load your own video file.";
      errBanner.classList.remove("hidden");
      return;
    }

    const errBanner = el("analyzeError");
    const progBanner = el("analyzeProgress");
    const btn = el("analyzeBtn");

    errBanner.classList.add("hidden");
    progBanner.classList.remove("hidden");
    btn.disabled = true;

    const ai = getAiSettings();
    try {
      const resp = await apiFetch("/api/analyze", {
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
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(formatApiError(data, "Analysis failed"));
      await applyAnalysisData(data);
    } catch (err) {
      errBanner.innerHTML = "";
      const msgSpan = document.createElement("span");
      msgSpan.textContent = err.message || "Could not read that YouTube link.";
      errBanner.appendChild(msgSpan);
      const fallbackBtn = document.createElement("button");
      fallbackBtn.type = "button";
      fallbackBtn.className = "btn btn-secondary btn-sm error-upload-btn";
      fallbackBtn.textContent = "Upload Video Instead";
      fallbackBtn.addEventListener("click", () => el("studioVideoUploadInput")?.click());
      errBanner.appendChild(fallbackBtn);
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
    const rv = el("finalRenderedVideo");
    if (rv) {
      rv.pause();
      rv.removeAttribute("src");
      rv.load();
    }
    modal.classList.add("hidden");
  });

  el("exportClipBtn").addEventListener("click", async () => {
    if (!state.activeClip || !state.analysis) return;

    clearInterval(state.renderPollTimer);
    el("exportModalTitle").textContent = `Saving Your ${state.style.resolution.toUpperCase()} Short...`;
    el("exportProgressView").classList.remove("hidden");
    el("exportDoneView").classList.add("hidden");
    el("renderErrorBanner").classList.add("hidden");
    el("renderProgressBar").style.width = "8%";
    el("renderStatusText").textContent = "Preparing your video...";
    modal.classList.remove("hidden");

    try {
      const resp = await apiFetch("/api/render", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(buildRenderPayload(state.activeClip)),
      });
      const job = await resp.json();
      if (!resp.ok) throw new Error(job.detail || "Failed to queue render");

      state.renderPollTimer = setInterval(async () => {
        try {
          const jr = await apiFetch(`/api/jobs/${job.job_id}`);
          const status = await jr.json().catch(() => ({}));
          if (!jr.ok) {
            throw new Error(status.detail || "Render status check failed.");
          }
          el("renderProgressBar").style.width = `${status.progress ?? 0}%`;
          el("renderStatusText").textContent = status.message || "Processing...";

          if (status.status === "completed") {
            clearInterval(state.renderPollTimer);
            const resLabel = (status.resolution || state.style.resolution || "4k").toUpperCase();
            el("exportModalTitle").textContent = `Your ${resLabel} Short is Ready!`;
            el("exportProgressView").classList.add("hidden");
            el("exportDoneView").classList.remove("hidden");
            el("finalRenderedVideo").src = status.output_url;
            const dlLink = el("downloadMp4Link");
            dlLink.href = buildClipDownloadUrl(status.output_url);
            dlLink.setAttribute("download", status.filename || "shortcraft_clip.mp4");
            dlLink.textContent = `Download ${resLabel} MP4`;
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
      const resp = await apiFetch("/api/render/batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clips: clips.map(buildRenderPayload) }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || "Batch export failed");
      const jobs = data.jobs || [];

      const renderBatchRows = (statuses) => {
        listEl.innerHTML = statuses
          .map((st, idx) => {
            const dlUrl = buildClipDownloadUrl(st.output_url);
            const dlBtn =
              st.status === "completed" && st.output_url
                ? `<a class="btn btn-primary btn-xs" href="${escapeHtml(dlUrl)}" download="${escapeHtml(st.filename || "shortcraft_clip.mp4")}">Download MP4</a>`
                : `<span class="badge badge-dark">${st.progress ?? 0}%</span>`;
            return `
              <div class="batch-job-item">
                <div class="batch-job-top">
                  <span>#${idx + 1} ${escapeHtml(st.title || "Clip")}</span>
                  ${dlBtn}
                </div>
                <div class="progress-track"><div class="progress-fill" style="width:${st.progress ?? 0}%"></div></div>
                <div class="batch-job-status">${escapeHtml(st.error || st.message || "Processing...")}</div>
              </div>
            `;
          })
          .join("");
      };

      renderBatchRows(jobs);

      state.batchPollTimer = setInterval(async () => {
        try {
          const updated = await Promise.all(
            jobs.map(async (j) => {
              const r = await apiFetch(`/api/jobs/${j.job_id}`);
              const body = await r.json().catch(() => ({}));
              if (!r.ok) throw new Error(body.detail || "Batch status check failed.");
              return body;
            })
          );
          renderBatchRows(updated);
          if (updated.every((u) => u.status === "completed" || u.status === "failed")) {
            clearInterval(state.batchPollTimer);
          }
        } catch (err) {
          clearInterval(state.batchPollTimer);
          listEl.insertAdjacentHTML("beforeend", `<div class="error-banner">${escapeHtml(err.message)}</div>`);
        }
      }, 900);
    } catch (err) {
      listEl.innerHTML = `<div class="error-banner">${escapeHtml(err.message)}</div>`;
    }
  });
}

function initThemeToggle() {
  const syncThemeIcons = () => {
    const isDark = document.documentElement.classList.contains("dark");
    el("themeSunIcon")?.classList.toggle("hidden", !isDark);
    el("themeMoonIcon")?.classList.toggle("hidden", isDark);
  };
  syncThemeIcons();
  el("themeToggleBtn")?.addEventListener("click", () => {
    const nextDark = !document.documentElement.classList.contains("dark");
    document.documentElement.classList.toggle("dark", nextDark);
    localStorage.setItem("shortcraft_theme", nextDark ? "dark" : "light");
    syncThemeIcons();
    if (state.analysis) drawHeatmap();
  });
}

function initRedVidEnhancements() {
  // Inline Paste button in Hero URL bar (like RedVid.io)
  el("pasteUrlBtn")?.addEventListener("click", async () => {
    const urlInput = el("youtubeUrlInput");
    const btn = el("pasteUrlBtn");
    try {
      if (navigator.clipboard?.readText) {
        const text = (await navigator.clipboard.readText()).trim();
        if (text) {
          urlInput.value = text;
          btn.textContent = "Pasted!";
          setTimeout(() => (btn.textContent = "Paste"), 1200);
          urlInput.focus();
          return;
        }
      }
    } catch {
      // Clipboard permission denied — focus input for manual Ctrl+V
    }
    urlInput.focus();
    urlInput.select();
  });

  // Quick platform & preset pills beneath hero form
  const resSelect = el("exportResolutionSelect");
  const exportBtn = el("exportClipBtn");
  document.querySelectorAll("#quickPillsBar .platform-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      document.querySelectorAll("#quickPillsBar .platform-pill").forEach((p) => p.classList.remove("active"));
      pill.classList.add("active");
      const act = pill.dataset.presetAction;
      if (act === "res-4k") {
        resSelect.value = "4k";
        state.style.resolution = "4k";
        exportBtn.lastChild.textContent = " Save 4K Vertical Short";
      } else if (act === "res-1080p") {
        resSelect.value = "1080p";
        state.style.resolution = "1080p";
        exportBtn.lastChild.textContent = " Save 1080p Vertical Short";
      } else if (act === "sample") {
        el("youtubeUrlInput").value = "https://www.youtube.com/watch?v=jNQXAC9IVRw";
        el("youtubeUrlInput").focus();
      } else {
        el("youtubeUrlInput").focus();
      }
    });
  });

  // Footer Language Selector Modal synced with Studio Caption Language
  const langModal = el("langModal");
  const syncFooterLangLabel = (code, label) => {
    const lbl = el("footerLangLabel");
    if (lbl) lbl.textContent = `Caption: ${label || code}`;
    document.querySelectorAll("#langModalGrid .lang-choice-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.lang === code);
    });
  };
  el("footerLangBtn")?.addEventListener("click", () => {
    syncFooterLangLabel(state.style.language, el("captionLanguageSelect")?.selectedOptions?.[0]?.textContent?.split(" ")[0]);
    langModal?.classList.remove("hidden");
  });
  el("closeLangModalBtn")?.addEventListener("click", () => langModal?.classList.add("hidden"));
  langModal?.addEventListener("click", (e) => {
    if (e.target === langModal) langModal.classList.add("hidden");
  });
  document.querySelectorAll("#langModalGrid .lang-choice-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const code = btn.dataset.lang;
      const sel = el("captionLanguageSelect");
      if (sel) sel.value = code;
      state.style.language = code;
      syncFooterLangLabel(code, btn.textContent.trim().split(" ")[0]);
      langModal?.classList.add("hidden");
    });
  });
}

document.addEventListener("DOMContentLoaded", () => {
  initThemeToggle();
  initRedVidEnhancements();
  initSettingsModal();
  initPlayerControls();
  initInspectorControls();
  initAnalyzeForm();
  initExportFlow();
  updateOverlayStyling();
});
