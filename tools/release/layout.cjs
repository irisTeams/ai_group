const path = require('node:path')
const { createRequire } = require('node:module')
const { spawnSync } = require('node:child_process')

const root = path.resolve(__dirname, '../..')
const desktop = path.join(root, 'apps', 'desktop')
const engine = path.join(root, 'packages', 'engine')
const workspace = path.join(root, 'packages', 'workspace')
const release = path.join(root, 'dist', 'windows')
const build = path.join(root, 'build')
const desktopRequire = createRequire(path.join(desktop, 'package.json'))

function run(program, args, options = {}) {
  const result = spawnSync(program, args, { cwd: root, stdio: 'inherit', ...options })
  if (result.error) throw result.error
  if (result.status !== 0) process.exit(result.status || 1)
}

function buildWorkspace() {
  if (!process.env.npm_execpath) throw new Error('Run through npm or manage.py')
  run(process.execPath, [process.env.npm_execpath, '--prefix', workspace, 'run', 'build'], {
    env: { ...process.env, VITE_API_BASE_URL: '' },
  })
}

module.exports = { root, desktop, engine, workspace, release, build, desktopRequire, run, buildWorkspace }
