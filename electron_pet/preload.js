const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("holoPet", {
  setIgnoreMouse: (ignore) => ipcRenderer.send("pet-ignore-mouse", !!ignore),
  moveBy: (dx, dy) => ipcRenderer.send("pet-move-by", dx, dy),
  getBounds: () => ipcRenderer.invoke("pet-get-bounds"),
  getScreenWorkArea: () => ipcRenderer.invoke("pet-work-area"),
  setPosition: (x, y) => ipcRenderer.send("pet-set-pos", Math.round(x), Math.round(y)),
  openExternal: (url) => ipcRenderer.send("pet-open-ext", url),
  quit: () => ipcRenderer.send("pet-quit"),
});
