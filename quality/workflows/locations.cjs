// Resolve dependencies from their packages regardless of the working directory.
const { createRequire } = require('node:module')
const path = require('node:path')

const root = path.resolve(__dirname, '../..')
const desktop = path.join(root, 'apps/desktop')
const workspace = path.join(root, 'packages/workspace')
const windows = path.join(root, 'dist/windows')
const desktopResources = path.join(windows, 'win-unpacked/resources')
const webExecutable = path.join(windows, 'AI Group Web/AI Group Web.exe')
const python = path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
const desktopService = path.join(desktop, 'service.py')
const webService = path.join(root, 'apps/web/main.py')
const playwright = createRequire(path.join(workspace, 'package.json'))('@playwright/test')
const desktopRequire = createRequire(path.join(desktop, 'package.json'))

module.exports = { root, desktop, workspace, desktopResources, webExecutable, python, desktopService, webService,
  playwright, desktopRequire }
