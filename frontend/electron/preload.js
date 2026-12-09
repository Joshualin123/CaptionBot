'use strict';

const { contextBridge, ipcRenderer } = require('electron');

function readPort() {
  const flag = process.argv.find((value) => value.startsWith('--backend-port='));
  const fromFlag = flag ? Number(flag.split('=')[1]) : Number.NaN;
  if (Number.isFinite(fromFlag) && fromFlag > 0) return fromFlag;
  const fromEnv = Number(process.env.CAPTIONBOT_PORT || '');
  if (Number.isFinite(fromEnv) && fromEnv > 0) return fromEnv;
  return 8765;
}

contextBridge.exposeInMainWorld('captionbot', {
  port: readPort(),
  setClickThrough: (value) => ipcRenderer.invoke('overlay:set-click-through', Boolean(value)),
  setVisible: (value) => ipcRenderer.invoke('overlay:set-visible', Boolean(value)),
  resizeHeight: (height) => ipcRenderer.invoke('overlay:resize-height', Number(height)),
});
