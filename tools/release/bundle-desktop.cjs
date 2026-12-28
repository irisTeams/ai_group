const fs = require('node:fs')
const path = require('node:path')
const { buildWorkspace, desktop, desktopRequire, release, run } = require('./layout.cjs')

buildWorkspace()
const builder = [desktopRequire.resolve('electron-builder/cli.js'), '--win', '--x64', '--dir']
// Reuse the pinned runtime installed by npm ci.
const dist = path.join(path.dirname(desktopRequire.resolve('electron/package.json')), 'dist')
if (process.platform === 'win32' && process.arch === 'x64'
    && fs.existsSync(path.join(dist, 'electron.exe')) && fs.existsSync(path.join(dist, 'version'))
    && fs.readFileSync(path.join(dist, 'version'), 'utf8').trim() === desktopRequire('./package.json').devDependencies.electron) {
  builder.push('--config.electronDist=' + dist)
}
run(process.execPath, builder, { cwd: desktop, env: { ...process.env, CSC_IDENTITY_AUTO_DISCOVERY: 'false' } })
// Electron's sample app must never enter the product installer.
for (const name of ['resources/default_app.asar', 'version']) {
  fs.rmSync(path.join(release, 'win-unpacked', name), { force: true })
}
