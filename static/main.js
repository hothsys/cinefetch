// --- Event Listeners ---

$("#volume-select").addEventListener("change", () => {
    state.selectedVolume = $("#volume-select").value;
    $("#scan-btn").disabled = !state.selectedVolume;
});

$("#scan-btn").addEventListener("click", scanVolume);

$("#clear-cache-btn").addEventListener("click", async () => {
    if (!confirm("Clear the thumbnail cache? Thumbnails will be regenerated from the device as you browse.")) {
        return;
    }
    const btn = $("#clear-cache-btn");
    btn.disabled = true;
    btn.textContent = "Clearing…";
    try {
        await fetch("/api/clear-cache", { method: "POST" });
        // Reload so a fresh cache-buster forces the browser to refetch thumbnails.
        location.reload();
    } catch {
        btn.textContent = "Clear Cache";
        btn.disabled = false;
    }
});
$("#select-all-btn").addEventListener("click", selectAll);
$("#deselect-all-btn").addEventListener("click", deselectAll);

for (const btn of $$(".filter-btn")) {
    btn.addEventListener("click", () => setFilter(btn.dataset.filter));
}

$("#output-dir").value = state.outputDir;
$("#output-dir").addEventListener("input", (e) => {
    state.outputDir = e.target.value;
    localStorage.setItem("image-capture-output-dir", state.outputDir);
    updateImportButton();
    clearTimeout(pathValidationTimer);
    pathValidationTimer = setTimeout(validateOutputDir, 500);
});

$("#browse-btn").addEventListener("click", async () => {
    const btn = $("#browse-btn");
    btn.disabled = true;
    btn.textContent = "Opening…";
    // Yield to browser to paint the button change before the fetch blocks
    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
    try {
        const start = state.outputDir.trim();
        const url = "/api/pick-directory" + (start ? `?start=${encodeURIComponent(start)}` : "");
        const resp = await fetch(url);
        const { path } = await resp.json();
        setOutputDir(path);
    } catch {
    } finally {
        btn.textContent = "Browse…";
        btn.disabled = false;
    }
});

$("#open-output-btn").addEventListener("click", () => {
    fetch(`/api/reveal?path=${encodeURIComponent(state.outputDir.trim())}`, { method: "POST" }).catch(() => {});
});

$("#rename-select").addEventListener("change", handleRenameChange);
$("#rename-prefix").addEventListener("input", () => {
    if ($("#rename-select").value === "custom") renderBuilder();
    else updateRenamePreview();
});

for (const btn of $$(".tag-insert-btn")) {
    btn.addEventListener("click", () => {
        builderParts.push(btn.dataset.tag);
        if (btn.dataset.tag === "prefix") {
            $("#rename-prefix").classList.remove("hidden");
        }
        renderBuilder();
    });
}

$("#builder-area").addEventListener("click", (e) => {
    const remove = e.target.closest(".chip-remove");
    if (!remove) return;
    const idx = parseInt(remove.dataset.index);
    builderParts.splice(idx, 1);
    if (!builderParts.includes("prefix") && $("#rename-select").value === "custom") {
        $("#rename-prefix").classList.add("hidden");
    }
    renderBuilder();
});

for (const btn of $$(".sep-btn")) {
    btn.addEventListener("click", () => {
        builderSep = btn.dataset.sep;
        for (const b of $$(".sep-btn")) b.classList.toggle("active", b === btn);
        renderBuilder();
    });
}

$("#builder-clear").addEventListener("click", () => {
    builderParts = [];
    renderBuilder();
});

$("#import-btn").addEventListener("click", startImport);
$("#cancel-import-btn").addEventListener("click", cancelImport);

$(".lightbox-backdrop").addEventListener("click", closeLightbox);
$(".lightbox-close").addEventListener("click", closeLightbox);
$(".lightbox-prev").addEventListener("click", () => lightboxNav(-1));
$(".lightbox-next").addEventListener("click", () => lightboxNav(1));

document.addEventListener("keydown", (e) => {
    if ($("#lightbox").classList.contains("hidden")) return;
    if (e.key === "Escape") closeLightbox();
    else if (e.key === "ArrowLeft") lightboxNav(-1);
    else if (e.key === "ArrowRight") lightboxNav(1);
});

$("#grid-container").addEventListener("scroll", onGridScroll);

new ResizeObserver(() => {
    const prevCols = vs.cols;
    computeLayout();
    if (vs.cols === prevCols) return;
    updateGridHeight();
    vs.firstRow = -1;
    vs.lastRow = -1;
    vs.rendered.forEach(el => el.remove());
    vs.rendered.clear();
    renderVisible(true);
}).observe($("#grid-container"));

// --- Init ---

renderVolumes();
renderFullGrid();
updateImportButton();
connectVolumeStream();

if (state.outputDir) {
    validateOutputDir();
} else {
    fetch("/api/default-output-dir")
        .then(r => r.json())
        .then(({ path }) => setOutputDir(path))
        .catch(() => {});
}
