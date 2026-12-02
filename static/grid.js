// --- Virtual Scroll Grid ---

function computeLayout() {
    const main = $("#grid-container");
    const w = main.clientWidth - 48;
    const minCellW = 138;
    vs.cols = Math.max(1, Math.floor((w + vs.gap) / (minCellW + vs.gap)));
    vs.cellW = Math.floor((w - (vs.cols - 1) * vs.gap) / vs.cols);
    vs.cellH = vs.cellW + vs.infoH;
    vs.rowH = vs.cellH + vs.gap;
}

function initGrid() {
    const container = $("#grid-container");
    container.innerHTML = '<div class="grid" id="grid"></div>';
    vs.firstRow = -1;
    vs.lastRow = -1;
    vs.rendered.clear();
    computeLayout();
    updateGridHeight();
}

function updateGridHeight() {
    const grid = $("#grid");
    if (!grid) return;
    const filtered = getFilteredFiles();
    vs.totalRows = Math.ceil(filtered.length / vs.cols);
    grid.style.height = (vs.totalRows * vs.rowH) + "px";
}

function renderVisible(force) {
    const main = $("#grid-container");
    const grid = $("#grid");
    if (!grid || vs.cols === 0) return;

    const filtered = getFilteredFiles();
    if (filtered.length === 0) {
        if (state.files.length > 0) {
            main.innerHTML = '<div class="empty-state"><p>No files match this filter.</p></div>';
        } else if (!state.scanning) {
            main.innerHTML = '<div class="empty-state"><p>Select a volume and click Scan to discover photos and videos.</p></div>';
        }
        return;
    }

    const scrollTop = main.scrollTop;
    const viewH = main.clientHeight;
    const buffer = vs.rowH * 4;

    const firstRow = Math.max(0, Math.floor((scrollTop - buffer) / vs.rowH));
    const lastRow = Math.min(vs.totalRows - 1, Math.ceil((scrollTop + viewH + buffer) / vs.rowH));

    if (!force && firstRow === vs.firstRow && lastRow === vs.lastRow) return;

    // Remove cells outside range, cancelling their pending thumbnail fetches
    for (const [idx, el] of vs.rendered) {
        const row = Math.floor(idx / vs.cols);
        if (row < firstRow || row > lastRow) {
            cancelThumb(el);
            el.remove();
            vs.rendered.delete(idx);
        }
    }

    // Add cells in range
    const frag = document.createDocumentFragment();
    const newCells = [];
    for (let row = firstRow; row <= lastRow; row++) {
        for (let col = 0; col < vs.cols; col++) {
            const idx = row * vs.cols + col;
            if (idx >= filtered.length) break;
            if (vs.rendered.has(idx)) continue;

            const file = filtered[idx];
            const cell = createCell(file, idx);
            cell.style.position = "absolute";
            cell.style.width = vs.cellW + "px";
            cell.style.left = (col * (vs.cellW + vs.gap)) + "px";
            cell.style.top = (row * vs.rowH) + "px";
            frag.appendChild(cell);
            vs.rendered.set(idx, cell);
            newCells.push(cell);
        }
    }
    grid.appendChild(frag);

    for (const cell of newCells) {
        loadThumb(cell);
    }

    vs.firstRow = firstRow;
    vs.lastRow = lastRow;
}

// Two-tier priority thumbnail loading. Cheap previews (JPEG/HEIC/PNG/TIFF)
// are drained first; expensive ones (RAW/video, which may require demosaicing
// or ffmpeg) trickle in on a limited number of reserved slots so a slow DNG at
// the top of the grid never blocks fast JPEGs elsewhere on screen.
const MAX_CONCURRENT_THUMBS = 8;   // total in-flight
const MAX_EXPENSIVE_THUMBS = 3;    // of those, at most this many RAW/video
const _thumbQueueCheap = [];
const _thumbQueueExpensive = [];
let _thumbsActive = 0;
let _expensiveActive = 0;

function _isExpensive(cell) {
    return cell.dataset.type === "raw" || cell.dataset.type === "video";
}

function loadThumb(cell) {
    if (!cell.querySelector(".thumb-wrapper") || cell.querySelector("img")) return;
    if (cell.dataset.thumbState) return;  // already queued or loading
    cell.dataset.thumbState = "queued";
    (_isExpensive(cell) ? _thumbQueueExpensive : _thumbQueueCheap).push(cell);
    _pumpThumbs();
}

// Re-fetch a rendered cell's grid thumbnail (e.g. after a lightbox demosaic
// cached the real thumbnail server-side, replacing its placeholder).
function repaintGridThumb(path) {
    for (const cell of vs.rendered.values()) {
        if (cell.dataset.path !== path) continue;
        cell.querySelector(".thumb-wrapper img")?.remove();
        cell.dataset.thumbState = "";
        loadThumb(cell);
        return;
    }
}

function cancelThumb(cell) {
    if (cell.dataset.thumbState === "queued") {
        const q = _isExpensive(cell) ? _thumbQueueExpensive : _thumbQueueCheap;
        const i = q.indexOf(cell);
        if (i >= 0) q.splice(i, 1);
        cell.dataset.thumbState = "";
    }
    // In-flight <img> loads are cheap to let finish (result is cached);
    // dropping them from the queue is what prevents the backlog.
}

function _nextThumbCell() {
    // Always prefer cheap; only take an expensive one if we're under its cap.
    while (_thumbQueueCheap.length) {
        const c = _thumbQueueCheap.shift();
        if (c.isConnected && c.querySelector(".thumb-wrapper")) return c;
        c.dataset.thumbState = "";
    }
    if (_expensiveActive < MAX_EXPENSIVE_THUMBS) {
        while (_thumbQueueExpensive.length) {
            const c = _thumbQueueExpensive.shift();
            if (c.isConnected && c.querySelector(".thumb-wrapper")) return c;
            c.dataset.thumbState = "";
        }
    }
    return null;
}

function _pumpThumbs() {
    while (_thumbsActive < MAX_CONCURRENT_THUMBS) {
        const cell = _nextThumbCell();
        if (!cell) break;
        const wrapper = cell.querySelector(".thumb-wrapper");
        const expensive = _isExpensive(cell);

        _thumbsActive++;
        if (expensive) _expensiveActive++;
        cell.dataset.thumbState = "loading";
        const img = document.createElement("img");
        const done = () => {
            _thumbsActive--;
            if (expensive) _expensiveActive--;
            _pumpThumbs();
        };
        img.onload = () => { wrapper.querySelector(".thumb-placeholder")?.remove(); done(); };
        img.onerror = () => { img.style.display = "none"; done(); };
        img.src = `/api/thumbnail?path=${encodeURIComponent(cell.dataset.path)}&size=128&year=${cell.dataset.year}&v=${CACHE_BUST}`;
        wrapper.prepend(img);
    }
}

// --- Idle background cache warming ---
// When nothing on screen is loading, quietly pre-generate the rest of the
// current year's thumbnails so scrolling ahead hits the cache (instant).
// Automatically pauses whenever visible cells need loading, so it never
// competes with what the user is looking at.
const WARM_CONCURRENCY = 3;
let _warmIndex = 0;
let _warmActive = 0;
let _warmToken = 0;

function startCacheWarm() {
    _warmToken++;
    _warmIndex = 0;
    scheduleWarm(_warmToken);
}

function scheduleWarm(token) {
    if (token !== _warmToken) return;  // superseded by a new scan/year
    // Yield entirely to visible-cell loading.
    if (_thumbsActive > 0 || _thumbQueueCheap.length > 0 || _thumbQueueExpensive.length > 0) {
        setTimeout(() => scheduleWarm(token), 400);
        return;
    }
    const filtered = getFilteredFiles();
    while (_warmActive < WARM_CONCURRENCY && _warmIndex < filtered.length) {
        const file = filtered[_warmIndex++];
        _warmActive++;
        const img = new Image();
        const done = () => { _warmActive--; scheduleWarm(token); };
        img.onload = done;
        img.onerror = done;
        // Already-cached thumbnails return instantly from the browser cache;
        // uncached ones (incl. ProRAW that must be demosaiced) generate now.
        img.src = `/api/thumbnail?path=${encodeURIComponent(file.path)}&size=128&year=${fileYear(file)}&v=${CACHE_BUST}`;
    }
    if (_warmActive === 0 && _warmIndex < filtered.length) {
        setTimeout(() => scheduleWarm(token), 400);
    }
}

function renderFullGrid() {
    const filtered = getFilteredFiles();
    if (filtered.length === 0 && !state.scanning) {
        const container = $("#grid-container");
        if (state.files.length > 0) {
            container.innerHTML = '<div class="empty-state"><p>No files match this filter.</p></div>';
        } else {
            container.innerHTML = '<div class="empty-state"><p>Select a volume and click Scan to discover photos and videos.</p></div>';
        }
        return;
    }
    initGrid();
    renderVisible(true);
}

function createCell(file, idx) {
    const div = document.createElement("div");
    div.className = "cell";
    div.dataset.path = file.path;
    div.dataset.type = file.file_type;
    div.dataset.idx = idx;
    div.dataset.year = fileYear(file);
    if (state.selectedFiles.has(file.path)) div.classList.add("selected");

    let badge = "";
    if (file.file_type === "raw") badge = '<span class="file-type-badge badge-raw">RAW</span>';
    else if (file.file_type === "video") badge = '<span class="file-type-badge badge-video">VID</span>';

    let subtypeBadge = "";
    const subtype = state.subtypes.get(pathStem(file.path));
    if (subtype === "live") subtypeBadge = '<span class="subtype-badge subtype-live">Live</span>';
    else if (subtype === "slowmo") subtypeBadge = '<span class="subtype-badge subtype-slowmo">Slo-Mo</span>';
    else if (subtype === "timelapse") subtypeBadge = '<span class="subtype-badge subtype-timelapse">Timelapse</span>';

    div.innerHTML = `
        <div class="thumb-wrapper">
            <div class="thumb-placeholder">${file.extension.toUpperCase()}</div>
        </div>
        <div class="checkbox"></div>
        ${badge}
        ${subtypeBadge}
        <button class="preview-btn" title="Preview">
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/>
                <circle cx="12" cy="12" r="3"/>
            </svg>
        </button>
        <div class="info">
            <div class="name" title="${escapeHtml(file.filename)}">${escapeHtml(file.filename)}</div>
            <div class="size">${formatBytes(file.size_bytes)}</div>
        </div>
    `;

    div.querySelector(".preview-btn").addEventListener("click", (e) => {
        e.stopPropagation();
        openLightbox(file);
    });
    div.addEventListener("click", (e) => handleCellClick(e, file));
    div.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        openContextMenu(e, file);
    });
    return div;
}

// --- Scroll Handler ---

let _scrollRaf = null;
function onGridScroll() {
    if (_scrollRaf) return;
    _scrollRaf = requestAnimationFrame(() => {
        _scrollRaf = null;
        renderVisible();
    });
}
