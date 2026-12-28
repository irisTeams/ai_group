import { expect, test } from '@playwright/test'
import { createHash } from 'node:crypto'
import { readdir, readFile } from 'node:fs/promises'
import path from 'node:path'
import { repositoryRoot, workspaceDir } from '../playwright.paths'

test('service icons match the pinned artwork, license and provider presets', async ({ page }) => {
  const root = path.join(workspaceDir, 'public/logos')
  const manifest = path.join(repositoryRoot, 'assets/provider-logos/sources.json')
  const { icons, licenseSha256 } = JSON.parse(await readFile(manifest, 'utf8')) as {
    icons: Record<string, { file: string, sha256: string }>
    licenseSha256: string
  }
  const names = Object.keys(icons).sort()
  const license = 'LICENSE.lobe-icons.txt'
  const digest = async (name: string) => createHash('sha256').update(await readFile(path.join(root, name))).digest('hex')
  expect(await digest(license)).toBe(licenseSha256)
  const images = (await readdir(root)).filter(file => /\.(png|svg)$/.test(file))
  expect(images.sort()).toEqual(names.flatMap(name => [name + '.png', name + '.svg']).sort())
  for (const [name, source] of Object.entries(icons)) {
    expect(await digest(name + '.svg'), source.file).toBe(source.sha256)
  }

  await page.goto('/logos/' + license)
  const { presets, custom, pixels } = await page.evaluate(async names => {
    const presetsModule = '/src/utils/providerPresets.ts'
    const iconsModule = '/src/utils/modelIcons.ts'
    const { providerPresets } = await import(presetsModule)
    const { getLogoForProvider, getLogoThumbnailForProvider } = await import(iconsModule)
    const presets = providerPresets.map(({ name, apiBase }: { name: string, apiBase: string }) => [
      getLogoForProvider(name, apiBase), getLogoThumbnailForProvider(name, apiBase),
    ])
    const custom = getLogoForProvider('自定义', 'https://api.openai.com.example.invalid/v1')
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 72
    const ctx = canvas.getContext('2d', { willReadFrequently: true })!
    const pixels = []
    for (const name of names) {
      const svg = new Image()
      const png = new Image()
      svg.src = '/logos/' + name + '.svg'
      png.src = '/logos/' + name + '.png'
      await Promise.all([svg.decode(), png.decode()])
      const draw = (image: HTMLImageElement) => {
        ctx.clearRect(0, 0, 72, 72)
        ctx.drawImage(image, 0, 0, 72, 72)
        return ctx.getImageData(0, 0, 72, 72).data
      }
      const expected = draw(svg)
      const actual = draw(png)
      let error = 0, transparent = 0, visible = 0
      for (let i = 0; i < actual.length; i += 4) {
        const alpha = actual[i + 3]
        if (!alpha) transparent++
        if (alpha > 200 && Math.min(actual[i], actual[i + 1], actual[i + 2]) < 180) visible++
        error += Math.abs(alpha - expected[i + 3])
        for (let c = 0; c < 3; c++) {
          error += Math.abs(actual[i + c] * alpha - expected[i + c] * expected[i + 3]) / 255
        }
      }
      pixels.push({ name, size: [png.naturalWidth, png.naturalHeight], transparent, visible, delta: error / actual.length })
    }
    return { presets, custom, pixels }
  }, names)
  expect(custom).toBeNull()
  expect(presets.sort()).toEqual(names.map(name => ['/logos/' + name + '.svg', '/logos/' + name + '.png']))
  for (const icon of pixels) {
    expect(icon.size, icon.name).toEqual([72, 72])
    expect(icon.transparent, icon.name).toBeGreaterThan(50)
    expect(icon.visible, icon.name).toBeGreaterThan(100)
    expect(icon.delta, icon.name).toBeLessThan(5)
  }
})
