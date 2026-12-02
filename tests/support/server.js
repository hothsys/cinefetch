// Starts CineFetch for tests, against the fake world, and stops it afterwards.
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const fake = require("./fake-home");

const REPO = path.resolve(__dirname, "..", "..");

// The app listens on APP_PORT from app.conf; read it there so a local override
// (a dev machine with something else on 8080) needs no harness change.
function appPort() {
  try {
    const conf = fs.readFileSync(path.join(REPO, "app.conf"), "utf-8");
    const match = conf.match(/^APP_PORT="?(\d+)"?/m);
    if (match) return Number(match[1]);
  } catch {
    // fall through to the default
  }
  return 8080;
}
const PORT = appPort();

function portInUse() {
  return new Promise((resolve) => {
    const socket = net.connect({ port: PORT, host: "127.0.0.1" });
    socket.once("connect", () => {
      socket.destroy();
      resolve(true);
    });
    socket.once("error", () => resolve(false));
  });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function startServer() {
  if (await portInUse()) {
    throw new Error(
      `Port ${PORT} is already in use (a real CineFetch?). Quit it and run again. Aborting so the tests never run against the wrong server.`,
    );
  }
  fake.createFakeWorld();
  const startedAfter = Date.now() / 1000;
  const child = spawn(process.env.CINEFETCH_PYTHON || "python3", ["run.py", "--server"], {
    cwd: REPO,
    env: {
      ...process.env,
      HOME: fake.HOME,
      TZ: "UTC",
      LANG: "en_US.UTF-8",
      CINEFETCH_VOLUMES_DIR: fake.VOLUMES_DIR,
      CINEFETCH_LOG_DIR: fake.LOG_DIR,
      CINEFETCH_CACHE_DIR: fake.CACHE_DIR,
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let output = "";
  let exited = null;
  child.stdout.on("data", (d) => (output += d));
  child.stderr.on("data", (d) => (output += d));
  child.on("exit", (code) => (exited = code));

  for (let i = 0; i < 100; i++) {
    if (exited !== null) {
      throw new Error(`CineFetch exited with code ${exited} before it was ready. Output:\n${output}`);
    }
    try {
      const res = await fetch(`http://localhost:${PORT}/api/health`);
      const health = await res.json();
      // Only trust a server that started after we did, so it is ours.
      if (health.status === "ok" && health.started_at >= startedAfter) {
        return { child };
      }
      if (health.status === "ok") {
        throw new Error("A different CineFetch answered on the port. Aborting.");
      }
    } catch (e) {
      if (String(e.message).startsWith("A different")) {
        child.kill("SIGTERM");
        throw e;
      }
    }
    await sleep(100);
  }
  child.kill("SIGTERM");
  throw new Error(`CineFetch did not become ready in 10 s. Output:\n${output}`);
}

function stopServer(server) {
  if (server?.child && server.child.exitCode === null) server.child.kill("SIGTERM");
}

module.exports = { startServer, stopServer, PORT };
