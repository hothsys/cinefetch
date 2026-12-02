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
  return (bytes / k ** i).toFixed(i > 0 ? 1 : 0) + " " + sizes[i];
}

function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str;
  return div.innerHTML;
}
