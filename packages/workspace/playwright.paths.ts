import path from 'node:path'
import { fileURLToPath } from 'node:url'

// Keep fixtures and artifacts in the same place when Playwright runs from the repository root.
export const workspaceDir = fileURLToPath(new URL('.', import.meta.url))
export const repositoryRoot = path.resolve(workspaceDir, '../..')
export const logPath = (...parts: string[]) => path.join(repositoryRoot, 'logs', ...parts)
