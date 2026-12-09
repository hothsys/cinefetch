// --- Lightbox ---

let lightboxIndex = -1;

function openLightbox(file) {
  const filtered = getFilteredFiles();
  lightboxIndex = filtered.findIndex((f) => f.path === file.path);
  renderLightbox(file);
  $("#lightbox").classList.remove("hidden");
  document.body.style.overflow = "hidden";
}

function closeLightbox() {
  $("#lightbox").classList.add("hidden");
  document.body.style.overflow = "";
  releaseLightboxMedia();
}

// Release the lightbox video before clearing it. Dropping a <video> from the
// DOM does not reliably abort its network fetch; the browser can keep the
// stream (and its phone connection) alive for a detached element (#94).
function releaseLightboxMedia() {
  const content = $(".lightbox-content");
  const video = content.querySelector("video");
  if (video) {
    video.pause();
    video.removeAttribute("src");
    video.load();
  }
  content.innerHTML = "";
}

function renderLightbox(file) {
  const content = $(".lightbox-content");
  releaseLightboxMedia();
  const encodedPath = encodeURIComponent(file.path);

  if (file.file_type === "video") {
    content.innerHTML = '<div class="lightbox-loading">Loading…</div>';
    const video = document.createElement("video");
    video.src = `/api/file?path=${encodedPath}&v=${CACHE_BUST}`;
    video.controls = true;
    video.autoplay = true;
    video.onloadeddata = () => content.querySelector(".lightbox-loading")?.remove();
    content.appendChild(video);
  } else {
    // Show cached thumbnail instantly while full-res loads
    const preview = document.createElement("img");
    preview.className = "lightbox-preview-img";
    preview.src = `/api/thumbnail?path=${encodedPath}&size=${gridThumbSize()}&year=${fileYear(file)}&v=${CACHE_BUST}`;
    preview.onerror = () => preview.remove(); // no preview yet; the full image follows
    content.appendChild(preview);

    const isRaw = file.file_type === "raw";
    const previewSrc = `/api/thumbnail?path=${encodedPath}&size=${isRaw ? 1600 : 2560}&year=${fileYear(file)}&v=${CACHE_BUST}`;
    const native = BROWSER_IMAGE_EXTS.has(file.extension.toLowerCase());
    const full = document.createElement("img");
    full.src = native ? `/api/file?path=${encodedPath}&v=${CACHE_BUST}` : previewSrc;
    full.onload = () => {
      preview.remove();
      // A RAW demosaic for the lightbox also cached the grid thumbnail
      // server-side, so repaint the grid cell to replace its placeholder.
      if (isRaw) repaintGridThumb(file.path);
    };
    // If the browser cannot decode the original, fall back to the converted preview.
    full.onerror = () => {
      full.onerror = null;
      if (full.src !== new URL(previewSrc, location.href).href) full.src = previewSrc;
    };
    content.appendChild(full);
  }

  $("#lightbox-filename").textContent = file.filename;
  $("#lightbox-filesize").textContent = formatBytes(file.size_bytes);
}

function lightboxNav(delta) {
  const filtered = getFilteredFiles();
  if (filtered.length === 0) return;
  lightboxIndex = (lightboxIndex + delta + filtered.length) % filtered.length;
  renderLightbox(filtered[lightboxIndex]);
}

// --- Context Menu (Get Info / Show in Finder) ---

let _contextMenuFile = null;

// Grey out "Stream in QuickTime" when the server says QuickTime Player is not
// installed (or the server is not on macOS). null = not answered yet, leave enabled.
let _quicktimeAvailable = null;

async function fetchQuickTimeAvailable() {
  try {
    const res = await fetch("/api/stream-quicktime/available");
    _quicktimeAvailable = (await res.json()).available === true;
  } catch {
    // Leave the option enabled if the check itself fails.
  }
}
fetchQuickTimeAvailable();

function openContextMenu(e, file) {
  _contextMenuFile = file;
  const menu = $("#context-menu");
  const revealItem = menu.querySelector('[data-action="reveal"]');
  const isDeviceFile = file.path.startsWith("afc://");
  revealItem.classList.toggle("disabled", isDeviceFile);
  revealItem.title = isDeviceFile ? "Not available for files on iPhone" : "";
  const quicktimeItem = menu.querySelector('[data-action="quicktime"]');
  quicktimeItem.classList.toggle("hidden", file.file_type !== "video");
  const quicktimeOff = _quicktimeAvailable === false;
  quicktimeItem.classList.toggle("disabled", quicktimeOff);
  quicktimeItem.title = quicktimeOff ? "QuickTime Player is not installed on this Mac" : "";

  menu.classList.remove("hidden");
  menu.style.left = "0px";
  menu.style.top = "0px";
  const rect = menu.getBoundingClientRect();
  const x = Math.max(8, Math.min(e.clientX, window.innerWidth - rect.width - 8));
  const y = Math.max(8, Math.min(e.clientY, window.innerHeight - rect.height - 8));
  menu.style.left = `${x}px`;
  menu.style.top = `${y}px`;
}

function closeContextMenu() {
  $("#context-menu").classList.add("hidden");
  _contextMenuFile = null;
}

$("#context-menu").addEventListener("click", (e) => {
  const item = e.target.closest(".context-menu-item");
  const file = _contextMenuFile;
  closeContextMenu();
  if (!item || item.classList.contains("disabled") || !file) return;
  if (item.dataset.action === "info") openInfoModal(file);
  else if (item.dataset.action === "reveal") revealInFinder(file);
  else if (item.dataset.action === "quicktime") streamInQuickTime(file);
});

document.addEventListener("click", (e) => {
  if (!$("#context-menu").classList.contains("hidden") && !e.target.closest("#context-menu")) {
    closeContextMenu();
  }
});
document.addEventListener("contextmenu", (e) => {
  if (!e.target.closest(".cell")) closeContextMenu();
});
$("#grid-container").addEventListener("scroll", closeContextMenu);
window.addEventListener("resize", closeContextMenu);

async function streamInQuickTime(file) {
  try {
    const res = await fetch(`/api/stream-quicktime?path=${encodeURIComponent(file.path)}`, {
      method: "POST",
    });
    if (!res.ok) alert(`Could not open QuickTime Player: ${await res.text()}`);
  } catch {
    alert("Could not reach the server to open QuickTime Player.");
  }
}

async function revealInFinder(file) {
  try {
    await fetch(`/api/reveal?path=${encodeURIComponent(file.path)}`, { method: "POST" });
  } catch {
    // best-effort
  }
}

// --- Info Modal (Get Info) ---

const SUBTYPE_LABELS = { live: "Live Photo", slowmo: "Slow-motion", timelapse: "Timelapse" };

async function openInfoModal(file) {
  $("#info-modal-filename").textContent = file.filename;
  $("#info-modal-fields").innerHTML = '<div class="info-modal-loading">Loading…</div>';
  $("#info-modal").classList.remove("hidden");

  const subtype = state.subtypes.get(pathStem(file.path)) || "";
  try {
    const resp = await fetch(
      `/api/metadata?path=${encodeURIComponent(file.path)}&subtype=${encodeURIComponent(subtype)}`,
    );
    const data = await resp.json();
    renderInfoModal(file, data);
  } catch {
    $("#info-modal-fields").innerHTML =
      '<div class="info-modal-loading">Could not load metadata.</div>';
  }
}

function renderInfoModal(file, data) {
  const rows = [
    ["Location", data.location || "Not available"],
    ["Size", formatBytes(data.size_bytes ?? file.size_bytes)],
  ];
  if (data.subtype) rows.push(["Type", SUBTYPE_LABELS[data.subtype] || data.subtype]);
  for (const [label, value] of data.fields || []) rows.push([label, value]);

  $("#info-modal-fields").innerHTML = rows
    .map(
      ([label, value]) =>
        `<span class="field-label">${escapeHtml(label)}</span><span class="field-value">${escapeHtml(String(value))}</span>`,
    )
    .join("");
}

function closeInfoModal() {
  $("#info-modal").classList.add("hidden");
}

$(".info-modal-backdrop").addEventListener("click", closeInfoModal);
$(".info-modal-close").addEventListener("click", closeInfoModal);

document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  closeContextMenu();
  closeInfoModal();
});
