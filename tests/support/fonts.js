// Serves the app's web font (Josefin Sans, SIL OFL, files in ./fonts) from disk
// in place of Google Fonts, so runs need no network and render the real font
// on every machine, including CI runners that do not have it installed.
const fs = require("node:fs");
const path = require("node:path");

const WEIGHTS = [300, 400, 500, 600, 700];
const FONT_HOST = "https://fonts.gstatic.com/local";

const css = WEIGHTS.map(
  (w) =>
    `@font-face{font-family:"Josefin Sans";font-style:normal;font-weight:${w};` +
    `font-display:block;src:url(${FONT_HOST}/JosefinSans-${w}.ttf) format("truetype");}`,
).join("\n");

async function routeFonts(context) {
  await context.route(/fonts\.googleapis\.com/, (route) =>
    route.fulfill({ status: 200, contentType: "text/css", body: css }),
  );
  await context.route(/fonts\.gstatic\.com\/local\//, (route) => {
    const file = path.join(__dirname, "fonts", path.basename(new URL(route.request().url()).pathname));
    if (!file.endsWith(".ttf") || !fs.existsSync(file)) return route.abort();
    return route.fulfill({
      status: 200,
      contentType: "font/ttf",
      headers: { "access-control-allow-origin": "*" },
      body: fs.readFileSync(file),
    });
  });
  await context.route(/fonts\.gstatic\.com\/(?!local\/)/, (route) => route.abort());
}

// True when the page's body font is the real web font, not a fallback.
async function bodyFontLoaded(page) {
  return page.evaluate(async () => {
    await document.fonts.ready;
    return document.fonts.check('400 16px "Josefin Sans"') &&
      [...document.fonts].some((f) => f.family.replace(/"/g, "") === "Josefin Sans" && f.status === "loaded");
  });
}

module.exports = { routeFonts, bodyFontLoaded };
