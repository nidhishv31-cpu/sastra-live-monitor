const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('sastra', {
  request: (method, args = {}) => ipcRenderer.invoke('sastra:request', method, args),
})
