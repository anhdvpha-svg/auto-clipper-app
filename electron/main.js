// Auto Clipper - Electron shell. The window (renderer/) is the UI; the Python engine runs as a local backend
// process (AutoClipperBackend --serve PORT TOKEN PID) that this file starts, watches and stops.
const { app, BrowserWindow, ipcMain, shell, dialog, clipboard, Notification, nativeImage } = require('electron');
const { spawn } = require('child_process');
const crypto = require('crypto');
const net = require('net');
const path = require('path');
const fs = require('fs');

const SMOKE = process.argv.includes('--smoke-test');
let win = null;
let backend = null;
let backendInfo = null;
let backendLog = [];
let quitting = false;

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (win) {
      if (win.isMinimized()) win.restore();
      win.focus();
    }
  });
}

app.setAppUserModelId('app.autoclipper');

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

function backendCommand(port, token) {
  const args = ['--serve', String(port), token, String(process.pid)];
  if (app.isPackaged) {
    const exe = path.join(process.resourcesPath, 'backend',
      process.platform === 'win32' ? 'AutoClipperBackend.exe' : 'AutoClipperBackend');
    return { cmd: exe, args, cwd: path.dirname(exe) };
  }
  // development: run the Python sources next to this folder
  const root = path.resolve(__dirname, '..');
  const py = process.env.AUTOCLIPPER_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
  return { cmd: py, args: [path.join(root, 'run_app.py'), ...args], cwd: root };
}

async function startBackend() {
  const port = await freePort();
  const token = crypto.randomBytes(24).toString('hex');
  const { cmd, args, cwd } = backendCommand(port, token);
  backendLog = [];
  backendInfo = { base: `http://127.0.0.1:${port}`, token, error: null };
  try {
    backend = spawn(cmd, args, { cwd, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
  } catch (e) {
    backendInfo.error = `Không chạy được bộ xử lý: ${e.message}`;
    return;
  }
  const keep = (buf) => {
    backendLog.push(...buf.toString('utf8').split(/\r?\n/).filter(Boolean));
    if (backendLog.length > 200) backendLog = backendLog.slice(-200);
  };
  backend.stdout.on('data', keep);
  backend.stderr.on('data', keep);
  backend.on('error', (e) => {
    backendInfo.error = `Không chạy được bộ xử lý (${cmd}): ${e.message}`;
    if (win) win.webContents.send('backend-exit', { error: backendInfo.error, log: backendLog.slice(-30) });
  });
  backend.on('exit', (code) => {
    backend = null;
    if (quitting) return;
    backendInfo.error = `Bộ xử lý đã dừng (mã ${code}).`;
    if (win) win.webContents.send('backend-exit', { error: backendInfo.error, log: backendLog.slice(-30) });
    if (SMOKE) {
      console.error('backend exited', code, backendLog.slice(-30).join('\n'));
      app.exit(3);
    }
  });
}

function stopBackend() {
  if (!backend) return;
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/pid', String(backend.pid), '/t', '/f'], { windowsHide: true });
    } else {
      backend.kill();
    }
  } catch (e) { /* already gone */ }
  backend = null;
}

function createWindow() {
  const icon = path.join(__dirname, 'icon.png');
  win = new BrowserWindow({
    width: 1320, height: 860, minWidth: 1040, minHeight: 680,
    backgroundColor: '#0E0F12', title: 'Auto Clipper', show: !SMOKE,
    icon: fs.existsSync(icon) ? nativeImage.createFromPath(icon) : undefined,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true, nodeIntegration: false, sandbox: true, spellcheck: false,
    },
  });
  win.removeMenu();
  win.loadFile(path.join(__dirname, 'renderer', 'index.html'));
  // links open in the user's browser, never inside the app window
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  win.webContents.on('will-navigate', (e, url) => {
    if (!url.startsWith('file://')) {
      e.preventDefault();
      if (/^https?:\/\//i.test(url)) shell.openExternal(url);
    }
  });
  win.on('focus', () => win.flashFrame(false));
  win.on('closed', () => { win = null; });
}

// ---------- IPC: what the page may ask the shell to do ----------
ipcMain.handle('backend', () => backendInfo);
ipcMain.handle('backend-log', () => backendLog.slice(-60));
ipcMain.handle('restart-backend', async () => { stopBackend(); await startBackend(); return backendInfo; });
ipcMain.handle('open-path', (_e, p) => (p ? shell.openPath(String(p)) : ''));
ipcMain.handle('reveal', (_e, p) => { if (p) shell.showItemInFolder(String(p)); });
ipcMain.handle('open-external', (_e, url) => {
  if (/^https?:\/\//i.test(String(url))) shell.openExternal(String(url));
});
ipcMain.handle('copy', (_e, text) => { clipboard.writeText(String(text || '')); return true; });
ipcMain.handle('pick-file', async (_e, kind) => {
  const filters = kind === 'cookies'
    ? [{ name: 'cookies.txt', extensions: ['txt'] }, { name: 'Tất cả', extensions: ['*'] }]
    : [{ name: 'Video', extensions: ['mp4', 'mov', 'mkv', 'webm', 'avi', 'm4v'] }, { name: 'Tất cả', extensions: ['*'] }];
  const r = await dialog.showOpenDialog(win, {
    title: kind === 'cookies' ? 'Chọn file cookies.txt' : 'Chọn video', properties: ['openFile'], filters,
  });
  return r.canceled ? null : r.filePaths[0];
});
ipcMain.handle('pick-folder', async () => {
  const r = await dialog.showOpenDialog(win, { title: 'Chọn thư mục lưu clip', properties: ['openDirectory', 'createDirectory'] });
  return r.canceled ? null : r.filePaths[0];
});
ipcMain.handle('notify', (_e, { title, body, ok }) => {
  // in front: the page shows its own toast; otherwise a Windows notification + flashing taskbar button
  if (win && win.isFocused()) return false;
  if (Notification.isSupported()) {
    const n = new Notification({ title: `Auto Clipper · ${title}`, body: body || '', silent: false });
    n.on('click', () => { if (win) { win.show(); win.focus(); } });
    n.show();
  }
  if (win) win.flashFrame(true);
  return true;
});
ipcMain.on('renderer-ready', (_e, ok) => {
  if (SMOKE) {
    console.log(ok ? 'SMOKE OK' : 'SMOKE FAILED');
    quitting = true;
    stopBackend();
    app.exit(ok ? 0 : 2);
  }
});

app.whenReady().then(async () => {
  await startBackend();
  createWindow();
  if (SMOKE) setTimeout(() => { console.error('smoke test timed out', backendLog.slice(-30).join('\n')); app.exit(4); }, 180000);
});

app.on('before-quit', () => { quitting = true; stopBackend(); });
app.on('window-all-closed', () => { quitting = true; stopBackend(); app.quit(); });
