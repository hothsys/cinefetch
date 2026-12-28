// End-to-end checks against the fake volume. Nothing here touches real
// photos: the server runs on the fixture world from support/fake-home.js.
const fs = require("node:fs");
const { test, expect } = require("../support/fixtures");
const fake = require("../support/fake-home");
const { bodyFontLoaded } = require("../support/fonts");

async function scan(page) {
  await page.goto("/");
  const select = page.locator("#volume-select");
  await expect(select.locator("option", { hasText: fake.VOLUME_NAME })).toHaveCount(1);
  await select.selectOption(fake.VOLUME_PATH);
  await page.locator("#scan-btn").click();
  // The grid is virtualized, so the scan summary is the full-coverage signal:
  // 8 images, and notes.txt in the fixture folder must not be counted.
  await expect(page.locator("#scan-status")).toHaveText(`${fake.IMAGE_COUNT} files found`);
  await expect(page.locator(".cell").first()).toBeVisible();
}

test("health endpoint answers", async ({ request }) => {
  const res = await request.get("/api/health");
  expect(res.ok()).toBeTruthy();
  expect((await res.json()).status).toBe("ok");
});

test("renders with the app's web font", async ({ page }) => {
  await page.goto("/");
  expect(await bodyFontLoaded(page)).toBe(true);
  const family = await page.evaluate(() => getComputedStyle(document.body).fontFamily);
  expect(family).toContain("Josefin Sans");
});

test("lists the fake volume", async ({ page }) => {
  await page.goto("/");
  const option = page.locator("#volume-select option", { hasText: fake.VOLUME_NAME });
  await expect(option).toHaveCount(1);
  await expect(option).toHaveAttribute("value", fake.VOLUME_PATH);
});

test("scan builds the grid and the year sidebar", async ({ page }) => {
  await scan(page);
  await expect(page.locator(".cell .name").first()).toContainText("IMG_");
  const sidebar = page.locator("#year-sidebar");
  await expect(sidebar).toContainText("2024");
  await expect(sidebar).toContainText("2025");
  await expect(sidebar).toContainText("2026");
});

test("lightbox opens from the preview button", async ({ page }) => {
  await scan(page);
  await page.locator(".cell .preview-btn").first().click();
  await expect(page.locator("#lightbox")).toBeVisible();
  await expect(page.locator("#lightbox-filename")).toContainText("IMG_");
});

test("lightbox nav arrows keep their own hover styles", async ({ page }) => {
  await scan(page);
  await page.locator(".cell .preview-btn").first().click();
  await expect(page.locator("#lightbox")).toBeVisible();
  for (const sel of [".lightbox-prev", ".lightbox-next"]) {
    const nav = page.locator(sel);
    await nav.hover();
    await page.waitForTimeout(300); // let the 0.2s transition settle
    const styles = await nav.evaluate((el) => {
      const cs = getComputedStyle(el);
      return { transform: cs.transform, background: cs.backgroundColor };
    });
    // The arrow stays vertically centered: translateY(-50%) of its 48px height.
    expect(styles.transform).toBe("matrix(1, 0, 0, 1, 0, -24)");
    // The translucent hover background wins over the app-wide button hover.
    expect(styles.background).toBe("rgba(255, 255, 255, 0.15)");
  }
});

test("select all and import copies the files", async ({ page }) => {
  await scan(page);
  // The year sidebar defaults to the newest year and Select All works within
  // the active year, so walk every year to select all 8 files.
  for (const year of [2026, 2025, 2024]) {
    await page.locator(`#year-sidebar .year-item[data-year="${year}"]`).click();
    await page.locator("#select-all-btn").click();
  }
  await page.locator("#output-dir").fill(fake.OUTPUT_DIR);
  const importBtn = page.locator("#import-btn");
  await expect(importBtn).toHaveText(`Import ${fake.IMAGE_COUNT} Selected`);
  await expect(importBtn).toBeEnabled();
  await importBtn.click();
  await expect(page.locator("#progress-text")).toContainText(
    `Done! ${fake.IMAGE_COUNT} files imported.`,
  );
  const copied = fs.readdirSync(fake.OUTPUT_DIR).sort();
  expect(copied).toEqual([
    "IMG_2401.jpg",
    "IMG_2402.jpg",
    "IMG_2403.jpg",
    "IMG_2501.jpg",
    "IMG_2502.jpg",
    "IMG_2503.png",
    "IMG_2601.jpg",
    "IMG_2602.jpg",
  ]);
});

test("debug pool endpoint answers", async ({ request }) => {
  const res = await request.get("/api/debug/pool");
  expect(res.ok()).toBeTruthy();
  const body = await res.json();
  expect(body).toHaveProperty("pools");
  expect(body).toHaveProperty("semaphores");
  expect(body).toHaveProperty("tasks");
});

test("import result summary stays until dismissed", async ({ page }) => {
  await page.goto("/");
  await page.evaluate(() => {
    document.querySelector("#progress-container").classList.remove("hidden");
    finishImport({
      status: "completed_with_errors",
      total: 2,
      completed: 2,
      succeeded: 1,
      errors: [
        { file: "missing.jpg", error: "not found", kind: "media" },
        { file: "IMG_1.AAE", error: "denied", kind: "companion" },
      ],
    });
  });
  await expect(page.locator("#progress-text")).toHaveText(
    "1 file imported, 1 failed, 1 companion warnings.",
  );
  await expect(page.locator("#progress-errors li")).toHaveText([
    "Failed: missing.jpg: not found",
    "Warning: IMG_1.AAE: denied",
  ]);
  await page.waitForTimeout(5500); // past the old five-second auto-hide
  await expect(page.locator("#progress-container")).toBeVisible();
  await page.locator("#progress-dismiss").click();
  await expect(page.locator("#progress-container")).toBeHidden();
});

test("a failed deleted-photo check warns and prunes nothing", async ({ page }) => {
  await page.route("**/api/trashed**", (route) => route.fulfill({ status: 502, json: {} }));
  await page.goto("/");
  const select = page.locator("#volume-select");
  await expect(select.locator("option", { hasText: fake.VOLUME_NAME })).toHaveCount(1);
  await select.selectOption(fake.VOLUME_PATH);
  await page.locator("#scan-btn").click();
  const status = page.locator("#scan-status");
  await expect(status).toContainText("could not check for deleted photos");
  await expect(status).toContainText(`${fake.IMAGE_COUNT} files found`);
  await expect(status).toHaveClass(/scan-warning/);
  await expect(page.locator(".cell").first()).toBeVisible();
});
