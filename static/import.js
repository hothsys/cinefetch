// --- Import ---

function updateImportButton() {
  const btn = $("#import-btn");
  const hasSelection = state.selectedFiles.size > 0;
  const hasOutput = state.outputDir.trim().length > 0;
  btn.disabled = !hasSelection || !hasOutput || state.importing;
  btn.textContent = hasSelection
    ? `Import ${state.selectedFiles.size.toLocaleString()} Selected`
    : "Import Selected";
}

async function startImport() {
  if (state.importing) return;
  state.importing = true;
  _warmToken++; // stop background cache warming so the copy gets full bandwidth

  const renamePattern = getActiveRenamePattern();
  const body = {
    files: [...state.selectedFiles],
    output_dir: state.outputDir.trim(),
    rename_pattern: renamePattern,
    prefix: $("#rename-prefix").value || null,
    counter_start: 1,
    counter_padding: 4,
  };

  $("#import-btn").disabled = true;
  $("#cancel-import-btn").classList.remove("hidden");
  $("#progress-container").classList.remove("hidden");
  $("#progress-text").textContent = "Starting...";
  $("#progress-fill").style.width = "0%";
  $("#progress-errors").replaceChildren();
  $("#progress-errors").classList.add("hidden");
  $("#progress-dismiss").classList.add("hidden");

  try {
    const resp = await fetch("/api/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const { job_id } = await resp.json();
    state.importJobId = job_id;

    const es = new EventSource(`/api/import/${job_id}/progress`);
    es.onmessage = (e) => {
      const p = JSON.parse(e.data);
      const pct = p.total > 0 ? ((p.completed / p.total) * 100).toFixed(1) : 0;
      $("#progress-fill").style.width = pct + "%";
      $("#progress-text").textContent =
        `${p.completed.toLocaleString()} / ${p.total.toLocaleString()}: ${p.current_file}`;
      if (
        p.status === "completed" ||
        p.status === "completed_with_errors" ||
        p.status === "completed_with_warnings" ||
        p.status === "cancelled"
      ) {
        es.close();
        finishImport(p);
      }
    };
    es.addEventListener("done", (e) => {
      es.close();
      finishImport(JSON.parse(e.data));
    });
    es.onerror = () => {
      es.close();
      finishImport({
        status: "error",
        completed: 0,
        total: 0,
        errors: [{ error: "Connection lost" }],
      });
    };
  } catch (err) {
    finishImport({ status: "error", completed: 0, total: 0, errors: [{ error: err.message }] });
  }
}

function finishImport(progress) {
  state.importing = false;
  state.importJobId = null;
  $("#cancel-import-btn").classList.add("hidden");
  updateImportButton();

  const entries = progress.errors || [];
  const failed = entries.filter((e) => e.kind === "media");
  const warnings = entries.filter((e) => e.kind === "companion");
  const imported = progress.succeeded ?? Math.max(0, progress.completed - failed.length);
  const parts = [`${imported.toLocaleString()} file${imported === 1 ? "" : "s"} imported`];
  if (failed.length) parts.push(`${failed.length} failed`);
  if (warnings.length) parts.push(`${warnings.length} companion warnings`);

  if (progress.status === "completed") {
    $("#progress-text").textContent = `Done! ${parts.join(", ")}.`;
    $("#progress-fill").style.width = "100%";
  } else if (
    progress.status === "completed_with_errors" ||
    progress.status === "completed_with_warnings"
  ) {
    $("#progress-text").textContent = `${parts.join(", ")}.`;
    $("#progress-fill").style.width = "100%";
  } else if (progress.status === "cancelled") {
    $("#progress-text").textContent = `Cancelled. ${parts.join(", ")}.`;
  } else {
    $("#progress-text").textContent = "Import failed.";
  }

  const list = $("#progress-errors");
  list.replaceChildren(
    ...entries.map((e) => {
      const li = document.createElement("li");
      const label =
        e.kind === "companion" ? "Warning" : e.kind === "import" ? "Import" : "Failed";
      li.textContent = e.file
        ? `${label}: ${e.file}: ${e.error || "unknown error"}`
        : `${label}: ${e.error || "unknown error"}`;
      return li;
    }),
  );
  list.classList.toggle("hidden", entries.length === 0);
  // The result stays until dismissed or a new import replaces it.
  $("#progress-dismiss").classList.remove("hidden");
  startCacheWarm(); // resume background warming now that the copy is done
  validateOutputDir(); // the output folder may have just been created
}

async function cancelImport() {
  if (!state.importJobId) return;
  await fetch(`/api/import/${state.importJobId}/cancel`, { method: "POST" });
}

// --- Rename ---

const TAG_LABELS = {
  original: "Filename",
  date: "Date",
  datetime: "DateTime",
  counter: "Counter",
  prefix: "Prefix",
};
const TAG_EXAMPLES = {
  original: "DSC00123",
  date: "20240315",
  datetime: "20240315_143022",
  counter: "0001",
  prefix: "Vacation",
};

const builderParts = [];
const builderSep = "_";

function getActiveRenamePattern() {
  const val = $("#rename-select").value;
  if (val === "custom") return builderToPattern();
  return val || null;
}

function builderToPattern() {
  if (builderParts.length === 0) return null;
  return builderParts.map((t) => `{${t}}`).join(builderSep);
}

function renderBuilder() {
  const area = $("#builder-area");
  area.innerHTML = "";
  builderParts.forEach((tag, i) => {
    if (i > 0) {
      const sep = document.createElement("span");
      sep.className = "builder-sep";
      sep.textContent = builderSep;
      area.appendChild(sep);
    }
    const chip = document.createElement("span");
    chip.className = "builder-chip";
    chip.innerHTML = `${TAG_LABELS[tag]}<span class="chip-remove" data-index="${i}">&times;</span>`;
    area.appendChild(chip);
  });

  const example = $("#builder-example");
  if (builderParts.length === 0) {
    example.textContent = "";
  } else {
    const prefix = $("#rename-prefix").value || "Vacation";
    const parts = builderParts.map((t) => (t === "prefix" ? prefix : TAG_EXAMPLES[t]));
    example.textContent = parts.join(builderSep) + ".ARW";
  }
  updateRenamePreview();
}

function updateRenamePreview() {
  const pattern = getActiveRenamePattern();
  if (pattern && state.selectedFiles.size > 0) {
    const first = [...state.selectedFiles][0];
    const file = state.files.find((f) => f.path === first);
    if (file) {
      $("#rename-preview").textContent = "→ " + simulateRename(file.filename, pattern);
      return;
    }
  }
  $("#rename-preview").textContent = "";
}

function handleRenameChange() {
  const val = $("#rename-select").value;
  const isCustom = val === "custom";
  const needsPrefix = val === "{prefix}_{counter}" || (isCustom && builderParts.includes("prefix"));
  $("#rename-prefix").classList.toggle("hidden", !needsPrefix);
  $("#template-builder").classList.toggle("hidden", !isCustom);
  if (isCustom) renderBuilder();
  updateRenamePreview();
}

function simulateRename(filename, pattern) {
  const base = filename.replace(/\.[^.]+$/, "");
  const ext = filename.match(/\.[^.]+$/)?.[0] || "";
  const prefix = $("#rename-prefix").value || "IMG";
  return (
    pattern
      .replace("{original}", base)
      .replace("{date}", "20240315")
      .replace("{datetime}", "20240315_143022")
      .replace("{counter}", "0001")
      .replace("{prefix}", prefix) + ext
  );
}

// --- Output Directory ---

const pathValidationTimer = null;

async function validateOutputDir() {
  const path = state.outputDir.trim();
  if (!path) {
    $("#path-status").textContent = "";
    $("#open-output-btn").disabled = true;
    return;
  }
  try {
    const resp = await fetch(`/api/validate-path?path=${encodeURIComponent(path)}`);
    const data = await resp.json();
    if (data.exists && data.writable) {
      $("#path-status").textContent = "✓";
      $("#path-status").className = "path-ok";
    } else if (data.can_create) {
      $("#path-status").textContent = "✓ will create";
      $("#path-status").className = "path-ok";
    } else {
      $("#path-status").textContent = "✗ invalid path";
      $("#path-status").className = "path-err";
    }
    $("#open-output-btn").disabled = !data.exists;
  } catch {
    $("#path-status").textContent = "";
    $("#open-output-btn").disabled = true;
  }
}

function setOutputDir(path) {
  if (!path) return;
  state.outputDir = path;
  $("#output-dir").value = path;
  localStorage.setItem("cinefetch-output-dir", path);
  updateImportButton();
  validateOutputDir();
}

$("#progress-dismiss").addEventListener("click", () => {
  $("#progress-container").classList.add("hidden");
});
