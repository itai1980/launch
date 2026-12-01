// ID Finder – Windows desktop app.
// Shows the same screens as the HTML version (app/index.html), but in its own window, with
// direct read/write access to the XML file and the ability to restart another program.
const { app, BrowserWindow, ipcMain, dialog, shell, Menu } = require("electron");
const path = require("path");
const fs = require("fs");
const { execFile, spawn } = require("child_process");

if (!app.requestSingleInstanceLock()) { app.quit(); }

let win = null;
function createWindow() {
  win = new BrowserWindow({
    width: 1100, height: 860, minWidth: 420, minHeight: 500,
    title: "ID Finder",
    backgroundColor: "#eef2f9",
    icon: path.join(__dirname, "icon.png"),
    autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, nodeIntegration: false, sandbox: true }
  });
  Menu.setApplicationMenu(null);
  win.loadFile(path.join(__dirname, "app", "index.html"));
  // Links to http(s) open in the normal browser, never inside the app.
  win.webContents.setWindowOpenHandler(({ url }) => { if (/^https?:/i.test(url)) shell.openExternal(url); return { action: "deny" }; });
}

app.on("second-instance", () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });
app.whenReady().then(createWindow);
app.on("window-all-closed", () => app.quit());

/* ---------- Files ---------- */
ipcMain.handle("pick-xml", async () => {
  const r = await dialog.showOpenDialog(win, { title: "Choose the XML file", properties: ["openFile"],
    filters: [{ name: "XML files", extensions: ["xml"] }, { name: "All files", extensions: ["*"] }] });
  if (r.canceled || !r.filePaths.length) return null;
  return { path: r.filePaths[0], name: path.basename(r.filePaths[0]) };
});

ipcMain.handle("read-file", async (_e, filePath) => {
  const buf = await fs.promises.readFile(filePath);
  return new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength);
});

// Writes in place (same file, same path). If another program has it locked, report it so the page can retry.
ipcMain.handle("write-file", async (_e, filePath, text) => {
  try {
    await fs.promises.writeFile(filePath, text, "utf8");
    return { ok: true };
  } catch (err) {
    return { ok: false, code: err.code, message: err.code === "EBUSY" || err.code === "EPERM" || err.code === "EACCES"
      ? "the file is locked or read-only (" + err.code + ")" : err.message };
  }
});

/* ---------- Program restart ---------- */
ipcMain.handle("pick-program", async () => {
  const r = await dialog.showOpenDialog(win, { title: "Choose the program to restart", properties: ["openFile"],
    filters: [{ name: "Programs", extensions: ["exe", "lnk", "bat", "cmd"] }, { name: "All files", extensions: ["*"] }] });
  if (r.canceled || !r.filePaths.length) return null;
  return r.filePaths[0];
});

function splitArgs(s) {
  const out = []; const re = /"([^"]*)"|(\S+)/g; let m;
  while ((m = re.exec(s || ""))) out.push(m[1] !== undefined ? m[1] : m[2]);
  return out;
}
const run = (file, args) => new Promise(res => execFile(file, args, { windowsHide: true }, (err, stdout) => res({ err, stdout: String(stdout || "") })));
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

async function isRunning(imageName) {
  if (process.platform !== "win32") {
    const r = await run("pgrep", ["-x", imageName]); return !r.err && r.stdout.trim() !== "";
  }
  const r = await run("tasklist", ["/FI", "IMAGENAME eq " + imageName, "/NH", "/FO", "CSV"]);
  return r.stdout.toLowerCase().includes('"' + imageName.toLowerCase() + '"');
}

ipcMain.handle("restart-program", async (_e, programPath, argString) => {
  try {
    let target = String(programPath || "").trim().replace(/^"(.*)"$/, "$1");
    let args = splitArgs(argString);
    let cwd = null;
    if (!target) return { ok: false, message: "No program chosen." };
    if (/\.lnk$/i.test(target)) {                       // a shortcut: use what it points to
      const l = shell.readShortcutLink(target);
      target = l.target; if (l.args && !args.length) args = splitArgs(l.args); if (l.cwd) cwd = l.cwd;
    }
    if (!fs.existsSync(target)) return { ok: false, message: "Program not found: " + target };
    const imageName = path.basename(target);
    if (imageName.toLowerCase() === path.basename(process.execPath).toLowerCase())
      return { ok: false, message: "That is ID Finder itself – choose the other program." };

    const wasRunning = await isRunning(imageName);
    if (wasRunning) {
      if (process.platform === "win32") await run("taskkill", ["/F", "/T", "/IM", imageName]);
      else await run("pkill", ["-x", imageName]);
      for (let i = 0; i < 25 && await isRunning(imageName); i++) await sleep(200);   // wait up to 5 s
      if (await isRunning(imageName)) return { ok: false, name: imageName, message: imageName + " could not be closed." };
      await sleep(300);
    }
    const isScript = /\.(bat|cmd)$/i.test(target);
    const child = spawn(target, args, { cwd: cwd || path.dirname(target), detached: true, stdio: "ignore", shell: isScript, windowsHide: false });
    child.on("error", () => {});
    child.unref();
    return { ok: true, name: imageName, wasRunning };
  } catch (err) {
    return { ok: false, message: err.message };
  }
});
