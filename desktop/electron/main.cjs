const { app, BrowserWindow, clipboard, dialog, ipcMain, nativeTheme, shell } = require('electron')
const { spawn } = require('node:child_process')
const { existsSync } = require('node:fs')
const path = require('node:path')
const { createInterface } = require('node:readline')
const { pathToFileURL } = require('node:url')

const project = path.resolve(__dirname, '..', '..')
const page = path.join(project, 'desktop', 'dist', 'index.html')
const pageUrl = pathToFileURL(page).href
const backendCommands = new Set([
  'state', 'timeline', 'history', 'scanNow', 'setMonitoring', 'previewSchedule',
  'saveSchedule', 'appearance', 'codex',
])
let window
let worker

class PythonMonitor {
  constructor() {
    const python = path.join(project, '.venv', 'Scripts', 'python.exe')
    if (!existsSync(python)) {
      throw new Error('Python environment missing. Install the project requirements first.')
    }
    const args = ['-X', 'utf8', '-u', path.join(project, 'sastra_desktop.py')]
    if (process.env.SASTRA_DATA_DIR) args.push('--data-dir', path.resolve(process.env.SASTRA_DATA_DIR))
    this.child = spawn(python, args, { cwd: project, windowsHide: true, stdio: 'pipe' })
    this.pending = new Map()
    this.sequence = 0
    this.error = null
    this.child.stderr.setEncoding('utf8')
    this.child.stderr.on('data', (data) => console.error(data.trimEnd()))
    this.child.on('error', (error) => this.fail(error))
    this.child.stdin.on('error', (error) => this.fail(error))
    this.child.on('exit', (code) => this.fail(new Error(
      `The Python monitor exited (${code ?? 'terminated'}). Reopen the app to reconnect.`,
    )))
    createInterface({ input: this.child.stdout }).on('line', (line) => {
      let message
      try {
        message = JSON.parse(line)
      } catch (error) {
        console.error('Invalid response from Python:', error.message)
        return
      }
      const request = this.pending.get(message.id)
      if (!request) return
      this.pending.delete(message.id)
      clearTimeout(request.timer)
      if (message.error) request.reject(new Error(message.error))
      else request.resolve(message.result)
    })
  }

  fail(error) {
    this.error = error
    for (const { timer, reject } of this.pending.values()) {
      clearTimeout(timer)
      reject(error)
    }
    this.pending.clear()
  }

  request(method, args = {}) {
    if (this.error) return Promise.reject(this.error)
    return new Promise((resolve, reject) => {
      const id = ++this.sequence
      const timer = setTimeout(() => {
        this.pending.delete(id)
        reject(new Error('The Python monitor did not respond. Try again.'))
      }, 45_000)
      this.pending.set(id, { resolve, reject, timer })
      this.child.stdin.write(JSON.stringify({ id, method, args }) + '\n')
    })
  }

  stop() {
    this.child.stdin.end()
  }
}

function invoke(event, channel, args) {
  if (!window || event.senderFrame !== window.webContents.mainFrame || event.senderFrame.url !== pageUrl) {
    throw new Error('Unrecognized desktop window.')
  }
  if (channel === 'openLink') {
    const url = new URL(args.url)
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
      throw new Error('Only HTTP and HTTPS links can open in the browser.')
    }
    return shell.openExternal(url.href)
  }
  if (channel === 'copy') {
    if (typeof args.text !== 'string' || args.text.length > 16_000) throw new Error('Text cannot be copied.')
    clipboard.writeText(args.text)
    return
  }
  if (!worker) worker = new PythonMonitor()
  if (channel === 'exportCsv') return exportCsv(args)
  if (!backendCommands.has(channel)) throw new Error('Unknown desktop action.')
  if (channel === 'appearance') {
    return worker.request(channel, args).then(() => {
      nativeTheme.themeSource = args.value.toLowerCase()
    })
  }
  return worker.request(channel, args)
}

async function exportCsv(filters) {
  const suffix = ['Found', 'Added', 'Removed', 'Unchanged'].includes(filters.view)
    ? filters.view.toLowerCase() : 'links'
  const result = await dialog.showSaveDialog(window, {
    title: 'Export website links',
    defaultPath: `sastra-${suffix}.csv`,
    filters: [{ name: 'CSV files', extensions: ['csv'] }],
  })
  if (result.canceled || !result.filePath) return null
  const count = await worker.request('exportCsv', { ...filters, path: result.filePath })
  return count
}

function createWindow() {
  window = new BrowserWindow({
    title: 'SASTRA Live Monitor',
    width: 1370, height: 900, minWidth: 830, minHeight: 560,
    backgroundColor: '#f4f5f2',
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true, nodeIntegration: false, sandbox: true,
    },
  })
  window.removeMenu()
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  window.webContents.on('will-navigate', (event) => event.preventDefault())
  window.webContents.session.setPermissionRequestHandler((_contents, _permission, callback) => callback(false))
  window.on('closed', () => { window = null })
  window.loadFile(page)
}

if (app.requestSingleInstanceLock()) {
  app.on('second-instance', () => {
    if (window?.isMinimized()) window.restore()
    window?.focus()
  })
  app.whenReady().then(() => {
    ipcMain.handle('sastra:request', invoke)
    createWindow()
  })
  app.on('window-all-closed', () => app.quit())
  app.on('before-quit', () => worker?.stop())
} else {
  app.quit()
}
