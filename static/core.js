const state = {
  volumes: [],
  selectedVolume: null,
  files: [],
  selectedFiles: new Set(),
  subtypes: new Map(),
  filterType: "all",
  selectedYear: null,
  outputDir: localStorage.getItem("cinefetch-output-dir") || "",
  scanning: false,
  importing: false,
  importJobId: null,
  lastClickedIndex: null,
};

function fileYear(f) {
  return f.modified_time ? new Date(f.modified_time * 1000).getFullYear() : 0;
}

// Trashed and subtype maps are keyed by directory + basename (no extension),
// so a Live Photo's still and its paired .MOV both resolve to the same entry.
function pathStem(p) {
  return p.replace(/\.[^./]+$/, "");
}

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

// Cache-buster: changes each page load so the browser never serves a stale
// thumbnail from a previous session (thumbnails are cheap to regenerate).
const CACHE_BUST = Date.now();

// Stand-ins for files whose preview could not be made. Drawn here as vector images,
// so they stay sharp at any screen density and cost no request per card.
const _svgUri = (body) =>
  `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" fill="#1c1c21"/>${body}</svg>`)}`;
const PLACEHOLDER_SRC = {
  image: _svgUri(
    '<g fill="none" stroke="#787878" stroke-width="3" stroke-linejoin="round"><rect x="22" y="28" width="56" height="44" rx="4"/><path d="M22 64l16-16 12 12 8-8 20 20"/></g><circle cx="62" cy="42" r="5" fill="#787878"/>',
  ),
  video: _svgUri(
    '<circle cx="50" cy="50" r="28" fill="none" stroke="#646464" stroke-width="3"/><path d="M43 36l24 14-24 14z" fill="#c8c8c8"/>',
  ),
};
const placeholderFor = (type) => (type === "video" ? PLACEHOLDER_SRC.video : PLACEHOLDER_SRC.image);

// --- Virtual Scroll State ---

const vs = {
  cols: 0,
  cellW: 0,
  cellH: 0,
  rowH: 0,
  gap: 10,
  infoH: 42,
  totalRows: 0,
  firstRow: -1,
  lastRow: -1,
  rendered: new Map(),
};

// Formats every browser can decode. Anything else (HEIC, TIFF, RAW) is
// converted to JPEG server-side for the lightbox.
const BROWSER_IMAGE_EXTS = new Set([".jpg", ".jpeg", ".png"]);

// --- Utilities ---

function formatBytes(bytes) {
  if (bytes === 0 || bytes == null) return "0 B";
  const k = 1024;
  const sizes = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return `${(bytes / k ** i).toFixed(i > 0 ? 1 : 0)} ${sizes[i]}`;
}

function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str;
  return div.innerHTML;
}
