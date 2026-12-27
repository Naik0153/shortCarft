const PLATFORM_CONFIG = {
  reddit: {
    title: "ShortCraft Video Downloader",
    subtitle: "Download Videos, Audio, GIFs, Images",
    placeholder: "Paste Reddit post, v.redd.it, i.redd.it, or gallery URL here...",
    path: "/downloader",
  },
  instagram: {
    title: "Instagram Video & Photo Downloader",
    subtitle: "Download Reels, Videos, Photos & Audio",
    placeholder: "Paste public Instagram Reel, Post, or Video link here...",
    path: "/instagram-downloader",
  },
  pinterest: {
    title: "Pinterest Video & Pin Downloader",
    subtitle: "Download Pins, Idea Videos, GIFs & Images",
    placeholder: "Paste Pinterest pin or video URL here...",
    path: "/pinterest-downloader",
  },
  redgifs: {
    title: "RedGifs Video & GIF Downloader",
    subtitle: "Download HD MP4 Loops, Audio & GIFs",
    placeholder: "Paste RedGifs link here...",
    path: "/redgifs-downloader",
  },
  imgur: {
    title: "Imgur Video, GIF & Gallery Downloader",
    subtitle: "Download Imgur Videos, GIFVs, Albums & Images",
    placeholder: "Paste Imgur post, album, or GIFV URL here...",
    path: "/imgur-downloader",
  },
  giphy: {
    title: "Giphy GIF & MP4 Downloader",
    subtitle: "Download Original GIFs & HD MP4 Loops",
    placeholder: "Paste Giphy link here (giphy.com/gifs/...)...",
    path: "/giphy-downloader",
  },
  streamable: {
    title: "Streamable Video Downloader",
    subtitle: "Download Streamable MP4 Videos & MP3 Audio",
    placeholder: "Paste Streamable link here (streamable.com/...)...",
    path: "/streamable-downloader",
  },
  suno: {
    title: "Suno AI Music & MP3 Downloader",
    subtitle: "Download Suno AI Songs (MP3), Videos & Cover Art",
    placeholder: "Paste Suno AI song URL here (suno.com/song/...)...",
    path: "/suno-ai-downloader",
  },
};

const dlEl = (id) => document.getElementById(id);

let activePlatform = "reddit";
let currentMedia = null;

function platformFromPathname() {
  const p = window.location.pathname.toLowerCase();
  if (p.includes("instagram")) return "instagram";
  if (p.includes("pinterest")) return "pinterest";
  if (p.includes("redgifs")) return "redgifs";
  if (p.includes("imgur")) return "imgur";
  if (p.includes("giphy")) return "giphy";
  if (p.includes("streamable")) return "streamable";
  if (p.includes("suno")) return "suno";
  return "reddit";
}

function setActivePlatform(key, pushHistory = false) {
  const cfg = PLATFORM_CONFIG[key] || PLATFORM_CONFIG.reddit;
  activePlatform = PLATFORM_CONFIG[key] ? key : "reddit";
  dlEl("dlHeroTitle").textContent = cfg.title;
  dlEl("dlHeroSubtitle").textContent = cfg.subtitle;
  dlEl("dlUrlInput").placeholder = cfg.placeholder;
  document.querySelectorAll("#dlPlatformPills .platform-pill").forEach((el) => {
    el.classList.toggle("active", el.dataset.platform === activePlatform);
  });
  if (pushHistory && window.location.pathname !== cfg.path) {
    window.history.pushState({ platform: activePlatform }, "", cfg.path);
  }
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmtDuration(sec) {
  sec = Math.max(0, Math.round(Number(sec) || 0));
  if (!sec) return "";
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function triggerAttachmentDownload(url, filename) {
  const a = document.createElement("a");
  a.href = url;
  a.download = filename || "";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

async function prepareAndSaveAsset(formatId, directUrl = null, triggerBtn = null) {
  if (!currentMedia) return;
  const readyBanner = dlEl("dlReadyBanner");
  const errBanner = dlEl("dlErrorBanner");
  errBanner.classList.add("hidden");
  readyBanner.classList.add("hidden");

  const origLabel = triggerBtn ? triggerBtn.innerHTML : "";
  if (triggerBtn) {
    triggerBtn.disabled = true;
    triggerBtn.textContent = "Preparing...";
  }

  try {
    const resp = await fetch("/api/downloader/prepare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: currentMedia.url,
        format_id: formatId,
        title: currentMedia.title || "shortcraft_media",
        direct_url: directUrl,
      }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const msg = data.title && data.detail ? `${data.title}: ${data.detail}` : (data.detail || "Could not prepare download.");
      throw new Error(msg);
    }
    triggerAttachmentDownload(data.download_url, data.filename);
    readyBanner.innerHTML = `Ready! Saving <strong>${escapeHtml(data.filename)}</strong> — <a href="${escapeHtml(data.download_url)}" download="${escapeHtml(data.filename)}">Click here if download didn't start</a>.`;
    readyBanner.classList.remove("hidden");
  } catch (err) {
    errBanner.textContent = err.message;
    errBanner.classList.remove("hidden");
  } finally {
    if (triggerBtn) {
      triggerBtn.disabled = false;
      triggerBtn.innerHTML = origLabel;
    }
  }
}

function renderDownloadResult(data) {
  currentMedia = data;
  const card = dlEl("dlResultCard");
  const thumb = dlEl("dlThumbImg");
  const durBadge = dlEl("dlDurBadge");
  const formatsEl = dlEl("dlFormatsList");
  const imagesEl = dlEl("dlImagesGrid");

  dlEl("dlReadyBanner").classList.add("hidden");

  if (data.thumbnail) {
    thumb.src = data.thumbnail;
    thumb.classList.remove("hidden");
  } else {
    thumb.classList.add("hidden");
  }

  dlEl("dlPlatformBadge").textContent = data.platform_label || "Media";
  dlEl("dlTypeBadge").textContent = (data.media_type || "video").toUpperCase();
  const durText = fmtDuration(data.duration);
  if (durText) {
    durBadge.textContent = durText;
    durBadge.classList.remove("hidden");
  } else {
    durBadge.classList.add("hidden");
  }

  dlEl("dlTitleText").textContent = data.title || "Ready to Download";
  dlEl("dlAuthorText").textContent = data.author || data.url;

  formatsEl.innerHTML = "";
  const fmts = data.formats || [];
  if (fmts.length) {
    formatsEl.classList.remove("hidden");
    const frag = document.createDocumentFragment();
    fmts.forEach((fmt) => {
      const row = document.createElement("div");
      row.className = "dl-format-row";
      row.innerHTML = `
        <div>
          <strong>${escapeHtml(fmt.label)}</strong>
          <span class="badge badge-dark" style="margin-left:8px;">${escapeHtml((fmt.ext || "mp4").toUpperCase())}</span>
        </div>
        <button type="button" class="btn btn-primary btn-sm dl-save-fmt-btn">Download ${escapeHtml((fmt.ext || "MP4").toUpperCase())}</button>
      `;
      const btn = row.querySelector(".dl-save-fmt-btn");
      btn.addEventListener("click", () => prepareAndSaveAsset(fmt.id, fmt.direct_url || null, btn));
      frag.appendChild(row);
    });
    formatsEl.appendChild(frag);
  } else {
    formatsEl.classList.add("hidden");
  }

  imagesEl.innerHTML = "";
  const imgs = data.images || [];
  if (imgs.length) {
    imagesEl.classList.remove("hidden");
    const frag = document.createDocumentFragment();
    imgs.forEach((img) => {
      const item = document.createElement("div");
      item.className = "dl-image-card";
      item.innerHTML = `
        <img src="${escapeHtml(img.url)}" alt="${escapeHtml(img.label)}" loading="lazy" />
        <div class="dl-image-foot">
          <span>${escapeHtml(img.label || `Image #${img.index}`)}</span>
          <button type="button" class="btn btn-secondary btn-xs dl-save-img-btn">Save ${escapeHtml((img.ext || "JPG").toUpperCase())}</button>
        </div>
      `;
      const btn = item.querySelector(".dl-save-img-btn");
      btn.addEventListener("click", () => prepareAndSaveAsset("image", img.url, btn));
      frag.appendChild(item);
    });
    imagesEl.appendChild(frag);
  } else {
    imagesEl.classList.add("hidden");
  }

  card.classList.remove("hidden");
}

document.addEventListener("DOMContentLoaded", () => {
  // Theme toggle synced with main studio
  const syncThemeIcons = () => {
    const isDark = document.documentElement.classList.contains("dark");
    dlEl("dlSunIcon")?.classList.toggle("hidden", !isDark);
    dlEl("dlMoonIcon")?.classList.toggle("hidden", isDark);
  };
  syncThemeIcons();
  dlEl("dlThemeToggleBtn")?.addEventListener("click", () => {
    const nextDark = !document.documentElement.classList.contains("dark");
    document.documentElement.classList.toggle("dark", nextDark);
    localStorage.setItem("shortcraft_theme", nextDark ? "dark" : "light");
    syncThemeIcons();
  });

  setActivePlatform(platformFromPathname(), false);

  document.querySelectorAll("#dlPlatformPills .platform-pill").forEach((pill) => {
    pill.addEventListener("click", (e) => {
      e.preventDefault();
      setActivePlatform(pill.dataset.platform, true);
      dlEl("dlUrlInput").focus();
    });
  });

  document.querySelectorAll("[data-platform-link]").forEach((lnk) => {
    lnk.addEventListener("click", (e) => {
      e.preventDefault();
      setActivePlatform(lnk.dataset.platformLink, true);
      window.scrollTo({ top: 0, behavior: "smooth" });
      dlEl("dlUrlInput").focus();
    });
  });

  window.addEventListener("popstate", () => {
    setActivePlatform(platformFromPathname(), false);
  });

  // Inline Paste button
  dlEl("dlPasteBtn")?.addEventListener("click", async () => {
    const inp = dlEl("dlUrlInput");
    const btn = dlEl("dlPasteBtn");
    try {
      if (navigator.clipboard?.readText) {
        const txt = (await navigator.clipboard.readText()).trim();
        if (txt) {
          inp.value = txt;
          btn.textContent = "Pasted!";
          setTimeout(() => (btn.textContent = "Paste"), 1200);
          inp.focus();
          return;
        }
      }
    } catch {
      // Fallback to focus/select
    }
    inp.focus();
    inp.select();
  });

  // Inspect & Download Form
  dlEl("dlForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const url = dlEl("dlUrlInput").value.trim();
    if (!url) return;

    const btn = dlEl("dlSubmitBtn");
    const loading = dlEl("dlLoadingBar");
    const errBanner = dlEl("dlErrorBanner");
    const resultCard = dlEl("dlResultCard");

    errBanner.classList.add("hidden");
    resultCard.classList.add("hidden");
    loading.classList.remove("hidden");
    btn.disabled = true;

    try {
      const resp = await fetch("/api/downloader/inspect", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url, platform: activePlatform }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        const msg = data.title && data.detail ? `${data.title}: ${data.detail}` : (data.detail || "Could not extract media from that link.");
        throw new Error(msg);
      }
      if (data.platform && PLATFORM_CONFIG[data.platform]) {
        setActivePlatform(data.platform, false);
      }
      renderDownloadResult(data);
    } catch (err) {
      errBanner.textContent = err.message || "Failed to inspect URL.";
      errBanner.classList.remove("hidden");
    } finally {
      loading.classList.add("hidden");
      btn.disabled = false;
    }
  });
});
