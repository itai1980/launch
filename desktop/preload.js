// Exposes a small, safe API to the page as window.desktop (see id-finder-core.js).
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("desktop", {
  pickXml: () => ipcRenderer.invoke("pick-xml"),
  readFile: (filePath) => ipcRenderer.invoke("read-file", filePath),
  writeFile: (filePath, text) => ipcRenderer.invoke("write-file", filePath, text),
  pickProgram: () => ipcRenderer.invoke("pick-program"),
  restartProgram: (programPath, args) => ipcRenderer.invoke("restart-program", programPath, args)
});
