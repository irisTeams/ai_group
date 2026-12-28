const fs = require('node:fs')
const path = require('node:path')
const { build, desktop, engine, release, root, run, workspace } = require('./layout.cjs')
const web = process.argv.includes('--web')
const python = process.env.DESKTOP_PYTHON || path.join(root, '.venv', 'Scripts', 'python.exe')
const cache = path.join(build, 'token-cache')
const entry = web ? path.join(root, 'apps/web/main.py') : path.join(desktop, 'service.py')
const name = web ? 'AI Group Web' : 'ai-group-api'
const destination = web ? release : path.join(build, 'runtime')
const work = path.join(build, web ? 'pyinstaller-web' : 'pyinstaller')
fs.mkdirSync(cache, { recursive: true })
run(python, ['-c', 'import tiktoken; tiktoken.get_encoding("cl100k_base"); tiktoken.get_encoding("o200k_base")'], { env: { ...process.env, TIKTOKEN_CACHE_DIR: cache } })
run(python, ['-m', 'PyInstaller', '--noconfirm', '--clean', '--name', name, '--onedir', '--console',
  '--distpath', destination, '--workpath', work,
  '--specpath', build, '--paths', engine,
  ...(web ? ['--add-data', path.join(workspace, 'dist') + ';frontend',
    '--icon', path.join(desktop, 'assets', 'icon.ico')] : []),
  '--add-data', cache + ';token-cache', '--collect-submodules', 'tiktoken_ext',
  '--collect-data', 'pypdfium2', '--collect-data', 'pypdfium2_raw', '--collect-binaries', 'pypdfium2_raw',
  '--exclude-module', 'pymupdf', '--exclude-module', 'fitz',
  '--collect-submodules', 'autogen_ext.models.openai', '--collect-submodules', 'autogen_agentchat',
  '--copy-metadata', 'autogen-core', '--copy-metadata', 'autogen-ext', '--copy-metadata', 'autogen-agentchat',
  '--hidden-import', 'sqlalchemy.dialects.sqlite.aiosqlite', '--hidden-import', 'aiosqlite', '--hidden-import', 'uvicorn.logging',
  '--hidden-import', 'uvicorn.loops.asyncio', '--hidden-import', 'uvicorn.protocols.http.h11_impl',
  '--hidden-import', 'uvicorn.lifespan.on', '--exclude-module', 'torch', '--exclude-module', 'transformers',
  '--exclude-module', 'matplotlib', '--exclude-module', 'tkinter', '--exclude-module', 'pytest',
  entry])
run(python, [path.join(__dirname, 'notices.py'), path.join(work, name, 'Analysis-00.toc'), path.join(destination, name)])
if (web) run(python, [path.join(__dirname, 'package-web.py')])
