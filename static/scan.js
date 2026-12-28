// --- Volume Detection ---

function connectVolumeStream() {
  const es = new EventSource("/api/volumes/stream");
  es.onmessage = (e) => {
    state.volumes = JSON.parse(e.data);
    renderVolumes();
  };
  es.onerror = () => {
    setTimeout(() => connectVolumeStream(), 5000);
    es.close();
  };
}

function renderVolumes() {
  const sel = $("#volume-select");
  const prev = sel.value;
  sel.innerHTML = "";
  if (state.volumes.length === 0) {
    sel.innerHTML = '<option value="">No external volumes detected</option>';
    sel.disabled = true;
    $("#scan-btn").disabled = true;
    return;
  }
  sel.innerHTML = '<option value="">Select a volume...</option>';
  for (const v of state.volumes) {
    const sizeStr = v.size_bytes ? ` (${formatBytes(v.size_bytes)})` : "";
    const opt = document.createElement("option");
    opt.value = v.path;
    opt.textContent = v.name + sizeStr;
    sel.appendChild(opt);
  }
  sel.disabled = false;
  if (prev && state.volumes.some((v) => v.path === prev)) sel.value = prev;
  $("#scan-btn").disabled = !sel.value;
}

// --- File Scanning ---

// A scan that could not read everything must not look complete
function showScanTotal(data) {
  const count = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
  const unread = [
    [data.skipped_folders, "folder"],
    [data.skipped_files, "file"],
  ]
    .filter(([n]) => n)
    .map(([n, word]) => count(n, word));
  const warnings = [
    unread.length ? `${unread.join(" and ")} could not be read` : "",
    data.linked_folders ? `${count(data.linked_folders, "linked folder")} not scanned` : "",
  ].filter(Boolean);
  const found = `${data.total.toLocaleString()} files found`;
  $("#scan-status").classList.toggle("scan-warning", warnings.length > 0);
  $("#scan-status").textContent = warnings.length
    ? `${found}. Warning: ${warnings.join("; ")}`
    : found;
}

async function scanVolume() {
  const volume = $("#volume-select").value;
  if (!volume) return;

  state.files = [];
  state.selectedFiles.clear();
  state.subtypes = new Map();
  state.scanning = true;
  state.lastClickedIndex = null;
  state.selectedYear = null;
  invalidateFilterCache();
  $("#year-sidebar").innerHTML = "";
  updateToolbar();
  $("#scan-btn").disabled = true;
  $("#scan-status").classList.remove("scan-warning");
  $("#scan-status").textContent = "Scanning...";

  initGrid();

  try {
    const resp = await fetch(`/api/scan?volume=${encodeURIComponent(volume)}`);
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop();

      for (const line of lines) {
        if (line.startsWith("data: ")) {
          const data = JSON.parse(line.slice(6));
          if (data.files) {
            state.files.push(...data.files);
            invalidateFilterCache();
            renderYearSidebar();
            updateGridHeight();
            renderVisible();
            $("#scan-status").textContent =
              `Scanning… ${data.scanned_so_far.toLocaleString()} files found`;
          }
          if (data.total !== undefined && !data.files) {
            showScanTotal(data);
          }
        }
      }
    }
  } catch (err) {
    if (err.name !== "AbortError") {
      $("#scan-status").textContent = "Scan failed: " + err.message;
    }
  }

  state.scanning = false;
  $("#scan-btn").disabled = false;
  updateToolbar();
  startCacheWarm();
  pruneTrashed(volume);
  fetchSubtypes(volume);
}

// Fetch the authoritative deleted-photos set and remove any from the view.
// Runs after the scan so the grid isn't blocked while the phone's photo DB is
// checked (only re-downloaded when it actually changed).
async function pruneTrashed(volume) {
  try {
    const resp = await fetch(`/api/trashed?volume=${encodeURIComponent(volume)}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const { trashed } = await resp.json();
    if (!trashed || !trashed.length) return;
    const trashedSet = new Set(trashed);
    const before = state.files.length;
    state.files = state.files.filter((f) => !trashedSet.has(pathStem(f.path)));
    if (state.files.length === before) return; // nothing to remove
    for (const p of [...state.selectedFiles]) {
      if (trashedSet.has(pathStem(p))) state.selectedFiles.delete(p);
    }
    invalidateFilterCache();
    renderYearSidebar();
    renderFullGrid();
    updateToolbar();
  } catch {
    // Nothing is pruned: the deleted set is unknown, so say so. A newer scan
    // owns the status line.
    if (state.scanning || $("#volume-select").value !== volume) return;
    $("#scan-status").classList.add("scan-warning");
    $("#scan-status").textContent +=
      ". Warning: could not check for deleted photos, so some shown may be deleted";
  }
}

// Fetch Live Photo / Slow-motion / Timelapse labels for iOS assets and repaint
// the grid so each cell can show its badge. No-op for non-iOS volumes.
async function fetchSubtypes(volume) {
  try {
    const resp = await fetch(`/api/subtypes?volume=${encodeURIComponent(volume)}`);
    const { subtypes } = await resp.json();
    if (!subtypes || !Object.keys(subtypes).length) return;
    state.subtypes = new Map(Object.entries(subtypes));
    renderFullGrid();
  } catch {
    // best-effort; grid simply shows no subtype badges on failure
  }
}
