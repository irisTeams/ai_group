export interface DesktopState {
  version: string
  maximized: boolean
  focused: boolean
  status: 'starting' | 'ready' | 'error'
  error: string
}

export interface DesktopAbout {
  version: string
  packaged: boolean
  platform: string
  arch: string
  electron: string
  chromium: string
  installationPath: string
  dataPath: string
}

export interface DirectoryUsage {
  bytes: number | null
  status: 'complete' | 'partial' | 'unavailable'
}

export interface DesktopStorageUsage {
  installation: DirectoryUsage | null
  data: DirectoryUsage
}

export interface DesktopBridge {
  platform: string
  setTheme?: (value: 'light' | 'dark' | 'system') => Promise<void>
  getState: () => Promise<DesktopState>
  minimize: () => Promise<void>
  maximize: () => Promise<DesktopState>
  close: () => Promise<void>
  retry: () => Promise<void>
  openDataFolder: () => Promise<string>
  openInBrowser?: () => Promise<boolean>
  getAbout?: () => Promise<DesktopAbout>
  getStorageUsage?: () => Promise<DesktopStorageUsage>
  openAboutFolder?: (folder: 'installation' | 'data') => Promise<string>
  onState: (callback: (state: DesktopState) => void) => () => void
  onCloseRequested: (callback: () => void) => () => void
}

declare global {
  interface Window { aiGroupDesktop?: DesktopBridge }
}
