const { app, BrowserWindow, ipcMain, screen, shell, session } = require("electron");
const { spawn } = require("child_process");
const fs = require("fs");
const http = require("http");
const path = require("path");

const ROOT = path.resolve(__dirname, "..");
const POS_FILE = path.join(ROOT, "tools", ".pet_pos.json");
const PORT = 8765;
const BASE_URL = `http://127.0.0.1:${PORT}`;

// Parse CLI flags: --char <id> --lite
const argv = process.argv.slice(1);
let charId = "";
let liteMode = true;
for (let i = 0; i < argv.length; i++) {
  if (argv[i] === "--char" && argv[i + 1]) charId = argv[++i];
  else if (argv[i] === "--full") liteMode = false;
  else if (argv[i] === "--lite") liteMode = true;
}

let srvProc = null;
let win = null;

function httpGetOk(url) {
  return new Promise((resolve) => {
    const req = http.get(url, { timeout: 1500 }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on("error", () => resolve(false));
    req.on("timeout", () => { req.destroy(); resolve(false); });
  });
}

function httpPostShutdown() {
  return new Promise((resolve) => {
    const req = http.request(`${BASE_URL}/api/shutdown`, { method: "POST", timeout: 2000 }, (res) => {
      res.resume();
      resolve();
    });
    req.on("error", () => resolve());
    req.on("timeout", () => { req.destroy(); resolve(); });
    req.end();
  });
}

async function ensureBackend() {
  if (await httpGetOk(`${BASE_URL}/api/state`)) return;
  const env = { ...process.env };
  if (charId) env.LIVECHAT_CHAR = charId;
  if (liteMode) env.LIVECHAT_CONFIG = "config_pet_lite.json";
  console.log(`==== Electron 투명 홀로 펫 백엔드 기동 중... (char=${charId || "default"}, lite=${liteMode}) ====`);
  // 설치 스크립트가 만든 .venv 의 파이썬을 먼저 쓰고, 없으면 시스템 python
  const venvPy = path.join(ROOT, ".venv", "Scripts", "python.exe");
  const pyExe = fs.existsSync(venvPy) ? venvPy : "python";
  srvProc = spawn(pyExe, ["-X", "utf8", "-m", "livechat.web", "--port", String(PORT), "--no-browser"], {
    cwd: ROOT,
    env,
    stdio: "inherit",
    windowsHide: false,
  });
  for (let i = 0; i < 240; i++) {
    if (await httpGetOk(`${BASE_URL}/api/state`)) return;
    if (srvProc.exitCode !== null) break;
    await new Promise((r) => setTimeout(r, 500));
  }
}

function loadSavedPos(workArea, w, h) {
  let x = workArea.x + Math.floor((workArea.width - w) * 0.72);
  let y = workArea.y + workArea.height - h - 8;
  try {
    if (fs.existsSync(POS_FILE)) {
      const p = JSON.parse(fs.readFileSync(POS_FILE, "utf8"));
      if (typeof p.x === "number" && typeof p.y === "number") {
        if (p.x >= workArea.x - 100 && p.x <= workArea.x + workArea.width - 80 &&
            p.y >= workArea.y - 40 && p.y <= workArea.y + workArea.height - 60) {
          x = Math.round(p.x);
          y = Math.round(p.y);
        }
      }
    }
  } catch {}
  return { x, y };
}

function savePos(x, y) {
  try { fs.writeFileSync(POS_FILE, JSON.stringify({ x: Math.round(x), y: Math.round(y) }), "utf8"); } catch {}
}

app.whenReady().then(async () => {
  await ensureBackend();

  // 마이크 권한 자동 허용 (로컬 faster-whisper 음성 입력용)
  session.defaultSession.setPermissionRequestHandler((_wc, perm, cb) => {
    cb(perm === "media" || perm === "audioCapture");
  });

  const wa = screen.getPrimaryDisplay().workArea;
  const W = 380, H = 500;
  const pos = loadSavedPos(wa, W, H);

  win = new BrowserWindow({
    width: W,
    height: H,
    x: pos.x,
    y: pos.y,
    transparent: true,
    frame: false,
    thickFrame: false,
    alwaysOnTop: true,
    resizable: false,
    hasShadow: false,
    backgroundColor: "#00000000",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      autoplayPolicy: "no-user-gesture-required",
    },
  });

  win.setAlwaysOnTop(true, "screen-saver");
  // 기본: 투명 배경 영역 클릭 통과 (캐릭터/하단 바 위에서는 자동으로 클릭 활성화)
  win.setIgnoreMouseEvents(false);
  win.loadURL(`${BASE_URL}/?pet=1&electron=1`);

  win.on("moved", () => {
    if (!win) return;
    const [x, y] = win.getPosition();
    savePos(x, y);
  });
  win.on("closed", () => { win = null; });
});

ipcMain.on("pet-ignore-mouse", (_ev, ignore) => {
  if (win && !win.isDestroyed()) {
    win.setIgnoreMouseEvents(!!ignore, { forward: true });
  }
});

ipcMain.on("pet-move-by", (_ev, dx, dy) => {
  if (win && !win.isDestroyed()) {
    const [x, y] = win.getPosition();
    win.setPosition(Math.round(x + dx), Math.round(y + dy));
  }
});

ipcMain.on("pet-set-pos", (_ev, x, y) => {
  if (win && !win.isDestroyed()) win.setPosition(x, y);
});

ipcMain.handle("pet-get-bounds", () => (win && !win.isDestroyed() ? win.getBounds() : null));
ipcMain.handle("pet-work-area", () => screen.getPrimaryDisplay().workArea);
ipcMain.on("pet-open-ext", (_ev, url) => { if (url) shell.openExternal(url); });

async function cleanQuit() {
  await httpPostShutdown();
  if (srvProc && srvProc.exitCode === null) {
    try { srvProc.kill(); } catch {}
  }
  app.quit();
}

ipcMain.on("pet-quit", () => { cleanQuit(); });
app.on("window-all-closed", () => { cleanQuit(); });
