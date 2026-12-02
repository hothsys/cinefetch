// Captures the README screenshots against the fake volume.
//
//   node capture.js --write [dir]   capture scenes into dir (default ../docs/images)
//   node capture.js --check         re-capture to a temp dir and compare SHA-256
//                                   against the committed images in ../docs/images
//
// --check never writes into docs/images: committed screenshots only change when a
// human copies freshly captured files in, and CI fails the run if they drift.
const { chromium } = require("@playwright/test");
const crypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { startServer, stopServer, PORT } = require("./support/server");
const fake = require("./support/fake-home");
const { routeFonts, bodyFontLoaded } = require("./support/fonts");

const REPO = path.resolve(__dirname, "..");
const IMAGES = path.join(REPO, "docs", "images");

async function scanLibrary(page) {
  await page.goto(`http://localhost:${PORT}/`);
  const select = page.locator("#volume-select");
  await select.locator("option", { hasText: fake.VOLUME_NAME }).waitFor({ state: "attached" });
  await select.selectOption(fake.VOLUME_PATH);
  await page.locator("#scan-btn").click();
  await page.locator("#scan-status", { hasText: `${fake.IMAGE_COUNT} files found` }).waitFor();
  await page.locator(".cell").first().waitFor();
  // Wait for every rendered grid thumbnail to finish decoding so captures do
  // not catch placeholder cells. The grid is virtualized: only the visible
  // window has cells.
  await page.evaluate(() =>
    Promise.all(
      [...document.querySelectorAll(".cell img")].map((img) =>
        img.complete && img.naturalWidth > 0
          ? Promise.resolve()
          : new Promise((resolve) => {
              img.onload = resolve;
              img.onerror = resolve;
            }),
      ),
    ),
  );
  // The app removes a cell's placeholder from the image's onload handler, and
  // in some runs that handler never clears it even though the image is fully
  // decoded. The image and the placeholder then share the flex wrapper and the
  // image is drawn narrow. Clear leftover placeholders behind loaded images so
  // the capture always shows the settled state.
  await page.evaluate(() => {
    for (const cell of document.querySelectorAll(".cell")) {
      const img = cell.querySelector("img");
      if (img && img.complete && img.naturalWidth > 0) {
        cell.querySelector(".thumb-placeholder")?.remove();
      }
    }
  });
}

// One entry per screenshot. Each scene navigates fresh so captures do not
// depend on one another.
const SCENES = [
  {
    name: "library-grid",
    alt: "CineFetch grid of photos after scanning a card, grouped by year",
    async prepare(page) {
      await scanLibrary(page);
    },
  },
  {
    name: "lightbox",
    alt: "CineFetch lightbox previewing one photo from the grid",
    async prepare(page) {
      await scanLibrary(page);
      await page.locator(".cell .preview-btn").first().click();
      await page.locator("#lightbox:not(.hidden)").waitFor();
      await page.evaluate(() => {
        const img = document.querySelector("#lightbox img");
        if (!img || (img.complete && img.naturalWidth > 0)) return Promise.resolve();
        return new Promise((resolve) => {
          img.onload = resolve;
          img.onerror = resolve;
        });
      });
    },
  },
  {
    name: "import-ready",
    alt: "CineFetch with all photos selected and ready to import",
    async prepare(page) {
      await scanLibrary(page);
      await page.locator("#select-all-btn").click();
      await page.locator("#output-dir").fill(fake.OUTPUT_DIR);
      await page.locator("#import-btn:not([disabled])").waitFor();
    },
  },
];

const sha256 = (buf) => crypto.createHash("sha256").update(buf).digest("hex");

// Committed images normally match byte for byte. Native form controls show a
// few antialiased edge pixels that wobble run to run on the same machine, so
// the check allows a small pixel budget after an exact match fails. The
// budget stays far below any real UI change.
const MAX_DIFF_PIXELS = 64;
// Compositor rounding shifts some edge pixels by a few levels per channel on
// the same machine (observed up to 5 of 255). A pixel only counts as different
// when a channel moves more than this, which no real UI change stays under.
const CHANNEL_TOLERANCE = 8;

function decodePng(buf) {
  if (buf.readUInt32BE(0) !== 0x89504e47) throw new Error("not a PNG");
  let pos = 8;
  let width, height, colorType;
  const idat = [];
  while (pos < buf.length) {
    const len = buf.readUInt32BE(pos);
    const type = buf.toString("ascii", pos + 4, pos + 8);
    if (type === "IHDR") {
      width = buf.readUInt32BE(pos + 8);
      height = buf.readUInt32BE(pos + 12);
      colorType = buf[pos + 17];
    } else if (type === "IDAT") {
      idat.push(buf.subarray(pos + 8, pos + 8 + len));
    }
    pos += 12 + len;
  }
  const bpp = colorType === 6 ? 4 : colorType === 2 ? 3 : null;
  if (!bpp) throw new Error(`unsupported PNG color type ${colorType}`);
  const raw = require("node:zlib").inflateSync(Buffer.concat(idat));
  const stride = width * bpp;
  const pixels = Buffer.alloc(height * stride);
  let src = 0;
  for (let y = 0; y < height; y++) {
    const filter = raw[src++];
    const rowOff = y * stride;
    for (let x = 0; x < stride; x++) {
      const v = raw[src++];
      const a = x >= bpp ? pixels[rowOff + x - bpp] : 0;
      const b = y > 0 ? pixels[rowOff + x - stride] : 0;
      const c = x >= bpp && y > 0 ? pixels[rowOff + x - stride - bpp] : 0;
      let out;
      if (filter === 0) out = v;
      else if (filter === 1) out = v + a;
      else if (filter === 2) out = v + b;
      else if (filter === 3) out = v + ((a + b) >> 1);
      else {
        const p = a + b - c;
        const pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
        out = v + (pa <= pb && pa <= pc ? a : pb <= pc ? b : c);
      }
      pixels[rowOff + x] = out & 255;
    }
  }
  return { width, height, bpp, pixels };
}

function diffPixelCount(aBuf, bBuf) {
  const a = decodePng(aBuf);
  const b = decodePng(bBuf);
  if (a.width !== b.width || a.height !== b.height || a.bpp !== b.bpp) return Infinity;
  let diff = 0;
  for (let i = 0; i < a.pixels.length; i += a.bpp) {
    if (
      Math.abs(a.pixels[i] - b.pixels[i]) > CHANNEL_TOLERANCE ||
      Math.abs(a.pixels[i + 1] - b.pixels[i + 1]) > CHANNEL_TOLERANCE ||
      Math.abs(a.pixels[i + 2] - b.pixels[i + 2]) > CHANNEL_TOLERANCE
    ) {
      diff++;
      if (diff > MAX_DIFF_PIXELS) return diff;
    }
  }
  return diff;
}

async function captureAll(outDir) {
  fs.mkdirSync(outDir, { recursive: true });
  const server = await startServer();
  let browser;
  try {
    browser = await chromium.launch();
    const context = await browser.newContext({
      viewport: { width: 1280, height: 800 },
      deviceScaleFactor: 1,
      locale: "en-US",
      timezoneId: "UTC",
      reducedMotion: "reduce",
      serviceWorkers: "block",
    });
    // Same as the tests: the real web font is served from disk, so captures
    // need no network and use the app's actual font on every machine.
    await routeFonts(context);
    // Freeze transitions and animations so captures never catch a mid-flight frame.
    await context.addInitScript(() => {
      const freeze = () => {
        const style = document.createElement("style");
        style.textContent = "*, *::before, *::after { transition: none !important; animation: none !important; }";
        (document.head || document.documentElement).appendChild(style);
      };
      if (document.head) freeze();
      else document.addEventListener("DOMContentLoaded", freeze, { once: true });
    });
    const page = await context.newPage();
    const results = [];
    for (const scene of SCENES) {
      await scene.prepare(page);
      // Let fonts and any post-render paint settle so captures do not wobble.
      if (!(await bodyFontLoaded(page))) throw new Error("Josefin Sans did not load; refusing to capture a fallback font");
      await page.waitForTimeout(300);
      const file = path.join(outDir, `${scene.name}.png`);
      await page.screenshot({ path: file });
      results.push({ name: scene.name, file, hash: sha256(fs.readFileSync(file)) });
    }
    return results;
  } finally {
    if (browser) await browser.close();
    stopServer(server);
  }
}

async function main() {
  const args = process.argv.slice(2);
  const mode = args[0];
  if (mode === "--write") {
    const outDir = args[1] ? path.resolve(args[1]) : IMAGES;
    const results = await captureAll(outDir);
    for (const r of results) console.log(`wrote ${path.relative(REPO, r.file)}  sha256:${r.hash}`);
    return;
  }
  if (mode === "--check") {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cinefetch-shots-"));
    const results = await captureAll(tmp);
    let failed = false;
    for (const r of results) {
      const committed = path.join(IMAGES, `${r.name}.png`);
      if (!fs.existsSync(committed)) {
        console.error(`MISSING  ${r.name}.png is not committed in docs/images/`);
        failed = true;
        continue;
      }
      const committedHash = sha256(fs.readFileSync(committed));
      if (committedHash === r.hash) {
        console.log(`OK       ${r.name}.png  sha256:${r.hash}`);
        continue;
      }
      const diff = diffPixelCount(fs.readFileSync(committed), fs.readFileSync(r.file));
      if (diff <= MAX_DIFF_PIXELS) {
        console.log(`OK       ${r.name}.png  ${diff} edge pixel(s) differ, within the ${MAX_DIFF_PIXELS}px budget`);
      } else {
        console.error(`DRIFT    ${r.name}.png  ${diff} pixels differ (budget ${MAX_DIFF_PIXELS})  committed sha256:${committedHash}  fresh sha256:${r.hash}`);
        console.error("         Re-capture with: npm run screenshots (and review the diff before committing).");
        failed = true;
      }
    }
    if (failed) process.exitCode = 1;
    return;
  }
  console.error("usage: node capture.js --write [dir] | --check");
  process.exitCode = 2;
}

main().catch((err) => {
  console.error(err.message || err);
  process.exitCode = 1;
});
