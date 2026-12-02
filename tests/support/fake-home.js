// Builds a throwaway world for the tests: a fake home, a fake mounted volume
// with made-up photos, and an empty import-output folder. Nothing here is
// real: names and paths are all invented.
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

// A short path, since paths show in the UI. Fixed so every run looks the same.
const ROOT = "/tmp/cinefetch-demo";
const HOME = path.join(ROOT, "home");
const VOLUMES_DIR = path.join(ROOT, "volumes");
const VOLUME_NAME = "SDCARD";
const VOLUME_PATH = path.join(VOLUMES_DIR, VOLUME_NAME);
const OUTPUT_DIR = path.join(ROOT, "import-output");
const LOG_DIR = path.join(ROOT, "log");
const CACHE_DIR = path.join(ROOT, "cache");
const IMAGE_COUNT = 8;

function createFakeWorld() {
  fs.rmSync(ROOT, { recursive: true, force: true });
  for (const dir of [HOME, VOLUME_PATH, OUTPUT_DIR, LOG_DIR, CACHE_DIR]) {
    fs.mkdirSync(dir, { recursive: true });
  }
  // Images come from a small Python script: the app ships Pillow, so the
  // fixtures are real JPEG/PNG files the thumbnail pipeline can decode.
  const script = path.join(__dirname, "make_images.py");
  const result = spawnSync(process.env.CINEFETCH_PYTHON || "python3", [script, VOLUME_PATH], {
    encoding: "utf-8",
  });
  if (result.status !== 0) {
    throw new Error(`make_images.py failed:\n${result.stdout}${result.stderr}`);
  }
  return ROOT;
}

module.exports = {
  ROOT,
  HOME,
  VOLUMES_DIR,
  VOLUME_NAME,
  VOLUME_PATH,
  OUTPUT_DIR,
  LOG_DIR,
  CACHE_DIR,
  IMAGE_COUNT,
  createFakeWorld,
};
