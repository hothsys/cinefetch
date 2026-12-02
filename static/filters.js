// --- Selection ---

function handleCellClick(e, file) {
    const filtered = getFilteredFiles();
    const idx = filtered.findIndex(f => f.path === file.path);

    if (e.shiftKey && state.lastClickedIndex !== null) {
        const start = Math.min(state.lastClickedIndex, idx);
        const end = Math.max(state.lastClickedIndex, idx);
        for (let i = start; i <= end; i++) {
            state.selectedFiles.add(filtered[i].path);
        }
    } else {
        if (state.selectedFiles.has(file.path)) {
            state.selectedFiles.delete(file.path);
        } else {
            state.selectedFiles.add(file.path);
        }
    }
    state.lastClickedIndex = idx;
    syncSelectionUI();
    updateToolbar();
}

function syncSelectionUI() {
    for (const cell of $$(".cell")) {
        cell.classList.toggle("selected", state.selectedFiles.has(cell.dataset.path));
    }
}

function selectAll() {
    for (const f of getFilteredFiles()) {
        state.selectedFiles.add(f.path);
    }
    syncSelectionUI();
    updateToolbar();
}

function deselectAll() {
    state.selectedFiles.clear();
    syncSelectionUI();
    updateToolbar();
}

// --- Filtering ---

let _filteredCache = null;
let _filteredCacheKey = null;

function getFilteredFiles() {
    const key = state.filterType + ":" + state.selectedYear + ":" + state.files.length;
    if (_filteredCacheKey === key && _filteredCache) return _filteredCache;
    _filteredCache = state.files.filter(f =>
        (state.filterType === "all" || f.file_type === state.filterType) &&
        (state.selectedYear === null || fileYear(f) === state.selectedYear)
    );
    _filteredCacheKey = key;
    return _filteredCache;
}

function invalidateFilterCache() {
    _filteredCache = null;
    _filteredCacheKey = null;
}

function setFilter(type) {
    state.filterType = type;
    state.lastClickedIndex = null;
    invalidateFilterCache();
    for (const btn of $$(".filter-btn")) {
        btn.classList.toggle("active", btn.dataset.filter === type);
    }
    renderYearSidebar();  // counts are type-filtered, so refresh them too
    renderFullGrid();
    updateToolbar();
}

// --- Year Sidebar ---

function yearCounts() {
    // Count per year within the active type filter so the sidebar totals match
    // the "X of Y selected" denominator (which is also type-filtered).
    const counts = new Map();
    for (const f of state.files) {
        if (state.filterType !== "all" && f.file_type !== state.filterType) continue;
        const y = fileYear(f);
        counts.set(y, (counts.get(y) || 0) + 1);
    }
    return counts;
}

function renderYearSidebar() {
    const sidebar = $("#year-sidebar");
    const counts = yearCounts();
    const years = [...counts.keys()].filter(y => y > 0).sort((a, b) => b - a);
    if (years.length === 0) {
        sidebar.innerHTML = "";
        return;
    }
    // Default to the most recent year once files start arriving
    if (state.selectedYear === null || !counts.has(state.selectedYear)) {
        state.selectedYear = years[0];
        invalidateFilterCache();
    }
    let html = '<div class="sidebar-title">Year</div>';
    for (const y of years) {
        const active = y === state.selectedYear ? " active" : "";
        html += `<div class="year-item${active}" data-year="${y}">
            <span class="year-label">${y}</span>
            <span class="year-count">${counts.get(y).toLocaleString()}</span>
        </div>`;
    }
    sidebar.innerHTML = html;
    for (const el of sidebar.querySelectorAll(".year-item")) {
        el.addEventListener("click", () => setYear(parseInt(el.dataset.year)));
    }
}

function setYear(year) {
    state.selectedYear = year;
    state.lastClickedIndex = null;
    invalidateFilterCache();
    for (const el of $$("#year-sidebar .year-item")) {
        el.classList.toggle("active", parseInt(el.dataset.year) === year);
    }
    renderFullGrid();
    updateToolbar();
    startCacheWarm();
}

// --- Toolbar ---

let _toolbarTimer = null;
function updateToolbar() {
    if (_toolbarTimer) return;
    _toolbarTimer = requestAnimationFrame(() => {
        _toolbarTimer = null;
        const filtered = getFilteredFiles();
        const total = filtered.length;
        const selSize = state.selectedFiles.size;
        let selCount;
        if (selSize === 0) {
            selCount = 0;
        } else if (state.filterType === "all") {
            selCount = selSize;
        } else {
            selCount = 0;
            for (const f of filtered) {
                if (state.selectedFiles.has(f.path)) selCount++;
            }
        }
        $("#selection-count").textContent = total > 0
            ? `${selCount.toLocaleString()} of ${total.toLocaleString()} selected`
            : "";
        $("#select-all-btn").disabled = total === 0;
        $("#deselect-all-btn").disabled = selCount === 0;
        updateImportButton();
    });
}
