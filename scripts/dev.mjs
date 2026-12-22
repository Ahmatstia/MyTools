import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { createServer } from "node:http";
import { delimiter, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(fileURLToPath(new URL("..", import.meta.url)));
const webRoot = resolve(root, "apps", "web");
const apiSrc = resolve(root, "apps", "api", "src");

const pythonCandidates = [
  resolve(root, ".venv", "Scripts", "python.exe"),
  resolve(root, ".venv", "bin", "python"),
  resolve(root, ".venv", "bin", "python3"),
];
const python = pythonCandidates.find((candidate) => existsSync(candidate)) ?? null;

const nextCandidates = [
  resolve(webRoot, "node_modules", "next", "dist", "bin", "next"),
  resolve(root, "node_modules", "next", "dist", "bin", "next"),
];
const next = nextCandidates.find((candidate) => existsSync(candidate)) ?? null;

if (!next) {
  throw new Error("Frontend belum dipasang. Jalankan npm install terlebih dahulu.");
}

const host = process.env.HOST || (process.platform === "win32" ? "127.0.0.1" : "0.0.0.0");
const port = process.env.PORT || "3000";
const apiPort = Number(process.env.MYTOOLS_PORT || "7860");

let backend;
let standbyApi;
let frontend;
let stopping = false;

function stop(code = 0) {
  if (stopping) return;
  stopping = true;
  frontend?.kill();
  backend?.kill();
  standbyApi?.close();
  setTimeout(() => process.exit(code), 500).unref();
}

process.on("SIGINT", () => stop(0));
process.on("SIGTERM", () => stop(0));

async function isApiHealthy(timeoutMs = 800) {
  try {
    const response = await fetch(`http://127.0.0.1:${apiPort}/api/health`, {
      signal: AbortSignal.timeout(timeoutMs),
    });
    return response.ok;
  } catch {
    return false;
  }
}

async function waitForApi(timeoutMs = 120_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (stopping || (backend && backend.exitCode !== null)) return false;
    if (await isApiHealthy(1000)) return true;
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 500));
  }
  return false;
}

function sendJson(res, statusCode, payload, headOnly = false) {
  const body = JSON.stringify(payload);
  res.writeHead(statusCode, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    "Content-Length": Buffer.byteLength(body),
  });
  res.end(headOnly ? undefined : body);
}

function startStandbyApi() {
  return new Promise((resolvePromise) => {
    const server = createServer((req, res) => {
      const method = (req.method || "GET").toUpperCase();
      const headOnly = method === "HEAD";
      const pathname = new URL(req.url || "/", `http://127.0.0.1:${apiPort}`).pathname;

      if (method === "GET" || headOnly) {
        if (pathname === "/api/health") {
          return sendJson(
            res,
            200,
            {
              status: "ok",
              backend: "standby",
              message: "Backend Python lokal belum aktif di lingkungan pratinjau ini.",
            },
            headOnly
          );
        }
        if (pathname === "/api/jobs") {
          return sendJson(res, 200, { jobs: [] }, headOnly);
        }
        if (pathname === "/api/languages") {
          return sendJson(
            res,
            200,
            {
              languages: ["auto", "id", "en", "ms", "ja", "ko", "zh", "ar", "es", "fr", "de"],
            },
            headOnly
          );
        }
        if (pathname === "/api/v1/decision-support/categories") {
          return sendJson(res, 200, { categories: [] }, headOnly);
        }
        if (pathname === "/api/v1/decision-support/products") {
          return sendJson(res, 200, { products: [], total: 0, has_more: false }, headOnly);
        }
        if (pathname === "/api/v1/decision-support/model") {
          return sendJson(
            res,
            200,
            {
              ready: false,
              evaluation: null,
              message: "Backend Python lokal belum aktif di lingkungan pratinjau ini.",
              categories: [],
            },
            headOnly
          );
        }
      }

      return sendJson(
        res,
        503,
        {
          detail:
            "Backend Python lokal belum aktif di lingkungan pratinjau ini. Jalankan setup.ps1 lalu run.bat di komputer lokal untuk memproses file.",
        },
        headOnly
      );
    });

    server.on("error", (error) => {
      console.warn(`Standby API pada 127.0.0.1:${apiPort} tidak dapat dimulai:`, error.message);
      resolvePromise(null);
    });

    server.listen(apiPort, "127.0.0.1", () => {
      console.log(`Standby API lokal aktif pada http://127.0.0.1:${apiPort} (tanpa .venv Python).`);
      resolvePromise(server);
    });
  });
}

if (await isApiHealthy(800)) {
  console.log("Menggunakan API Python yang sudah berjalan.");
} else if (python) {
  const pythonPath = process.env.PYTHONPATH
    ? `${apiSrc}${delimiter}${process.env.PYTHONPATH}`
    : apiSrc;
  backend = spawn(python, ["-m", "removebg.api"], {
    cwd: root,
    env: { ...process.env, PYTHONPATH: pythonPath, MYTOOLS_OPEN_BROWSER: "0" },
    stdio: "inherit",
    windowsHide: true,
  });
  backend.on("error", (error) => {
    console.error("Backend Python gagal dijalankan:", error.message);
  });
  backend.on("exit", (code) => {
    if (!stopping && frontend) {
      console.error(`Backend Python berhenti (kode ${code ?? 0}).`);
    }
  });

  const apiReady = await waitForApi(process.platform === "win32" ? 120_000 : 15_000);
  if (!apiReady) {
    console.warn("API Python belum siap; mengaktifkan standby API untuk pratinjau Next.js.");
    standbyApi = await startStandbyApi();
  }
} else {
  console.log("Backend Python (.venv) tidak ditemukan; menjalankan server frontend Next.js.");
  standbyApi = await startStandbyApi();
}

if (!stopping) {
  frontend = spawn(process.execPath, [next, "dev", "--hostname", host, "--port", port], {
    cwd: webRoot,
    stdio: "inherit",
    windowsHide: true,
  });
  frontend.on("error", (error) => {
    console.error("Next.js gagal dijalankan:", error.message);
    stop(1);
  });
  frontend.on("exit", (code) => {
    if (!stopping) stop(code || 0);
  });
}
