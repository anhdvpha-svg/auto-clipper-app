// The only bridge between the page and the shell: a small, fixed set of calls.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('shell', {
  backend: () => ipcRenderer.invoke('backend'),
  backendLog: () => ipcRenderer.invoke('backend-log'),
  restartBackend: () => ipcRenderer.invoke('restart-backend'),
  openPath: (p) => ipcRenderer.invoke('open-path', p),
  reveal: (p) => ipcRenderer.invoke('reveal', p),
  openExternal: (u) => ipcRenderer.invoke('open-external', u),
  copy: (t) => ipcRenderer.invoke('copy', t),
  pickFile: (kind) => ipcRenderer.invoke('pick-file', kind),
  pickFolder: () => ipcRenderer.invoke('pick-folder'),
  notify: (title, body, ok) => ipcRenderer.invoke('notify', { title, body, ok }),
  ready: (ok) => ipcRenderer.send('renderer-ready', ok),
  onBackendExit: (fn) => ipcRenderer.on('backend-exit', (_e, d) => fn(d)),
});
