'use strict';

// Electron main process: starts the Python backend, then opens the settings
// window and the transparent subtitle overlay window.

const { app, BrowserWindow, globalShortcut, ipcMain, screen } = require('electron');
const path = require('node:path');
const fs = require('node:fs');
const { spawn } = require('node:child_process');

const PORT = Number(process.env.CAPTIONBOT_PORT || 8765) || 8765;
const BACKEND_URL = `http://127.0.0.1:${PORT}`;

const PROJECT_ROOT = path.join(__dirname, '..', '..');
const BACKEND_CWD = path.join(PROJECT_ROOT, 'backend');
const PRELOAD = path.join(__dirname, 'preload.js');
const RENDERER_INDEX = path.join(__dirname, '..', 'dist', 'index.html');
const RENDERER_OVERLAY = path.join(__dirname, '..', 'dist', 'overlay.html');

let backendProcess = null;
let settingsWindow = null;
let overlayWindow = null;

// Mirrors the backend overlay settings we control from the shell.
const overlayState = { visible: true, click_through: true };

// --- backend -----------------------------------------------------------------

function resolvePython() {
  const venvPython = path.join(PROJECT_ROOT, 'venv', 'Scripts', 'python.exe');
  if (fs.existsSync(venvPython)) return venvPython;
  return process.platform === 'win32' ? 'python' : 'python3';
}

function startBackend() {
  const python = resolvePython();
  console.log(`[main] starting backend: ${python} -m captionbot --port ${PORT}`);
  backendProcess = spawn(python, ['-m', 'captionbot', '--port', String(PORT)], {
    cwd: BACKEND_CWD,
    env: { ...process.env, PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8' },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  backendProcess.stdout.on('data', (chunk) => process.stdout.write(`[backend] ${chunk}`));
  backendProcess.stderr.on('data', (chunk) => process.stderr.write(`[backend] ${chunk}`));
  backendProcess.on('error', (error) => {
    console.error('[main] backend failed to start:', error);
  });
  backendProcess.on('exit', (code, signal) => {
    console.error(`[main] backend exited (code=${code}, signal=${signal})`);
    backendProcess = null;
  });
}

function stopBackend() {
  if (!backendProcess) return;
  const child = backendProcess;
  backendProcess = null;
  try {
    child.kill();
  } catch (error) {
    console.error('[main] could not stop the backend:', error);
  }
}

async function waitForBackend(timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${BACKEND_URL}/api/health`);
      if (response.ok) return true;
    } catch {
      // Backend not ready yet.
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  return false;
}

async function syncOverlayFromBackend() {
  try {
    const response = await fetch(`${BACKEND_URL}/api/settings`);
    if (!response.ok) return;
    const settings = await response.json();
    if (settings && settings.overlay) applyOverlayState(settings.overlay);
  } catch (error) {
    console.error('[main] could not read backend settings:', error);
  }
}

async function pushOverlaySettings() {
  try {
    await fetch(`${BACKEND_URL}/api/settings`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        overlay: {
          visible: overlayState.visible,
          click_through: overlayState.click_through,
        },
      }),
    });
  } catch (error) {
    console.error('[main] could not update overlay settings:', error);
  }
}

// --- windows -----------------------------------------------------------------

function overlayBounds(display = screen.getPrimaryDisplay()) {
  const { workArea } = display;
  const height = Math.round(workArea.height * 0.42);
  return {
    x: workArea.x,
    y: workArea.y + workArea.height - height,
    width: workArea.width,
    height,
  };
}

function applyOverlayState(next = {}) {
  if (typeof next.visible === 'boolean') overlayState.visible = next.visible;
  if (typeof next.click_through === 'boolean') overlayState.click_through = next.click_through;

  const win = overlayWindow;
  if (!win || win.isDestroyed()) return;

  win.setIgnoreMouseEvents(overlayState.click_through, { forward: true });
  win.setAlwaysOnTop(true, 'screen-saver');

  if (overlayState.visible) {
    if (!win.isVisible()) win.showInactive();
  } else if (win.isVisible()) {
    win.hide();
  }
}

function createSettingsWindow() {
  settingsWindow = new BrowserWindow({
    width: 900,
    height: 760,
    title: 'CaptionBot',
    backgroundColor: '#14161a',
    webPreferences: {
      preload: PRELOAD,
      contextIsolation: true,
      nodeIntegration: false,
      additionalArguments: [`--backend-port=${PORT}`],
    },
  });
  settingsWindow.loadFile(RENDERER_INDEX);
  settingsWindow.on('closed', () => {
    settingsWindow = null;
  });
}

function createOverlayWindow() {
  overlayWindow = new BrowserWindow({
    ...overlayBounds(),
    frame: false,
    transparent: true,
    backgroundColor: '#00000000',
    alwaysOnTop: true,
    skipTaskbar: true,
    hasShadow: false,
    resizable: false,
    movable: false,
    focusable: false,
    show: false,
    webPreferences: {
      preload: PRELOAD,
      contextIsolation: true,
      nodeIntegration: false,
      additionalArguments: [`--backend-port=${PORT}`],
    },
  });
  overlayWindow.setAlwaysOnTop(true, 'screen-saver');
  overlayWindow.loadFile(RENDERER_OVERLAY);
  overlayWindow.once('ready-to-show', () => applyOverlayState());
  overlayWindow.on('closed', () => {
    overlayWindow = null;
  });
}

// --- shortcuts and IPC -------------------------------------------------------

function registerShortcuts() {
  const register = (accelerator, handler) => {
    if (!globalShortcut.register(accelerator, handler)) {
      console.error(`[main] could not register shortcut ${accelerator}`);
    }
  };

  register('CommandOrControl+Shift+S', () => {
    overlayState.visible = !overlayState.visible;
    applyOverlayState();
    void pushOverlaySettings();
  });

  register('CommandOrControl+Shift+L', () => {
    overlayState.click_through = !overlayState.click_through;
    applyOverlayState();
    void pushOverlaySettings();
  });
}

function registerIpc() {
  ipcMain.handle('overlay:set-click-through', (_event, value) => {
    overlayState.click_through = Boolean(value);
    applyOverlayState();
    void pushOverlaySettings();
  });

  ipcMain.handle('overlay:set-visible', (_event, value) => {
    overlayState.visible = Boolean(value);
    applyOverlayState();
    void pushOverlaySettings();
  });

  ipcMain.handle('overlay:resize-height', (_event, value) => {
    const win = overlayWindow;
    if (!win || win.isDestroyed()) return;
    const { workArea } = screen.getPrimaryDisplay();
    const height = Math.max(80, Math.min(workArea.height, Math.round(Number(value) || 0)));
    const bounds = win.getBounds();
    win.setBounds({
      x: bounds.x,
      y: workArea.y + workArea.height - height,
      width: bounds.width,
      height,
    });
  });
}

// --- lifecycle ---------------------------------------------------------------

app.whenReady().then(async () => {
  if (!fs.existsSync(RENDERER_INDEX)) {
    console.error('[main] dist/index.html is missing. Run "npm run build" first.');
  }

  startBackend();
  createSettingsWindow();
  createOverlayWindow();
  registerShortcuts();
  registerIpc();

  const healthy = await waitForBackend(60000);
  if (healthy) {
    await syncOverlayFromBackend();
  } else {
    console.error('[main] backend did not become ready within 60s');
  }

  screen.on('display-metrics-changed', () => {
    if (overlayWindow && !overlayWindow.isDestroyed()) {
      overlayWindow.setBounds(overlayBounds());
    }
    applyOverlayState();
  });

  app.on('activate', () => {
    if (!settingsWindow) createSettingsWindow();
    if (!overlayWindow) createOverlayWindow();
  });
});

app.on('will-quit', () => {
  globalShortcut.unregisterAll();
  stopBackend();
});

app.on('window-all-closed', () => {
  app.quit();
});
