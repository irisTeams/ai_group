import { FRAGMENT, VERTEX } from '@/components/ui/orb/shaders'

const COLORS = ['#06121f', '#2f6fed', '#8ad8ff', '#ffffff']
const FRAME_MS = 1000 / 30
const DURATION_SECONDS = 10
const TAU = Math.PI * 2

// Upstream Glass preset, with lower grain for this small workspace ornament.
const UNIFORMS: Record<string, number> = {
  uCount: 4, uScaleN: 1.45 / 1.7, uFlow: 0.6, uTurb: 0.4,
  uShift: 0.23, uBalance: 1, uChroma: 1, uContrast: 1.2,
  uRim: 2, uSpec: 0.7, uInner: 0.22, uShading: 0.05,
  uRefract: 0.25, uIrid: 0.5, uAberr: 0.8, uGrain: 0.12,
  uSoft: 0.005, uWobble: 0, uGlow: 0,
}

function hexToOklab(hex: string): [number, number, number] {
  const value = Number.parseInt(hex.slice(1), 16)
  const channel = (shift: number) => {
    const v = ((value >> shift) & 255) / 255
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
  }
  const r = channel(16), g = channel(8), b = channel(0)
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b)
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b)
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b)
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ]
}

function compileShader(gl: WebGL2RenderingContext, type: number, source: string) {
  const shader = gl.createShader(type)
  if (!shader) return null
  gl.shaderSource(shader, source)
  gl.compileShader(shader)
  if (gl.getShaderParameter(shader, gl.COMPILE_STATUS)) return shader
  gl.deleteShader(shader)
  return null
}

export function createOrbRenderer(canvas: HTMLCanvasElement, setAvailable: (available: boolean) => void) {
  let gl: WebGL2RenderingContext | null
  try {
    gl = canvas.getContext('webgl2', {
      alpha: true, antialias: false, depth: false, stencil: false,
      powerPreference: 'low-power', premultipliedAlpha: true,
    })
  } catch {
    gl = null
  }
  if (!gl) {
    setAvailable(false)
    return () => {}
  }
  const context = gl
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)')
  let program: WebGLProgram | null = null
  let phaseUniform: WebGLUniformLocation | null = null
  let resolutionUniform: WebGLUniformLocation | null = null
  let phase = 0
  let raf = 0
  let lastTime = 0
  let pending = 0
  let onScreen = false
  let disposed = false
  let lost = false

  function draw() {
    if (!program || lost || disposed) return
    context.uniform1f(phaseUniform, phase * TAU)
    context.drawArrays(context.TRIANGLES, 0, 3)
  }

  function resize() {
    if (!program || lost || disposed) return
    const rect = canvas.getBoundingClientRect()
    const dpr = Math.min(window.devicePixelRatio || 1, 2)
    // Cap both DPR and absolute allocation, including browser zoom changes.
    const width = Math.max(1, Math.min(256, Math.round(rect.width * dpr)))
    const height = Math.max(1, Math.min(256, Math.round(rect.height * dpr)))
    if (canvas.width !== width) canvas.width = width
    if (canvas.height !== height) canvas.height = height
    context.viewport(0, 0, width, height)
    context.uniform2f(resolutionUniform, width, height)
    if (!document.hidden) draw()
  }

  function initialize() {
    const vertex = compileShader(context, context.VERTEX_SHADER, VERTEX)
    const fragment = compileShader(context, context.FRAGMENT_SHADER, FRAGMENT)
    const candidate = context.createProgram()
    if (vertex && fragment && candidate) {
      context.attachShader(candidate, vertex)
      context.attachShader(candidate, fragment)
      context.linkProgram(candidate)
    }
    if (vertex) context.deleteShader(vertex)
    if (fragment) context.deleteShader(fragment)
    if (!vertex || !fragment || !candidate || !context.getProgramParameter(candidate, context.LINK_STATUS)) {
      if (candidate) context.deleteProgram(candidate)
      setAvailable(false)
      return false
    }
    program = candidate
    context.useProgram(program)
    context.disable(context.DEPTH_TEST)
    context.disable(context.BLEND)
    phaseUniform = context.getUniformLocation(program, 'uPhase')
    resolutionUniform = context.getUniformLocation(program, 'uRes')
    context.uniform3fv(context.getUniformLocation(program, 'uLab'), new Float32Array(COLORS.flatMap(hexToOklab)))
    context.uniform3f(context.getUniformLocation(program, 'uLight'), -0.6, -1, 0.65)
    for (const [name, value] of Object.entries(UNIFORMS)) {
      context.uniform1f(context.getUniformLocation(program, name), value)
    }
    resize()
    setAvailable(true)
    return true
  }

  function shouldAnimate() {
    return !disposed && !lost && !!program && onScreen && !document.hidden && !reduce.matches
  }

  function tick(now: number) {
    raf = 0
    if (!shouldAnimate()) return
    const elapsed = lastTime ? Math.min(now - lastTime, 100) : FRAME_MS
    lastTime = now
    pending += elapsed
    if (pending >= FRAME_MS - 0.5) {
      phase = (phase + pending / 1000 / DURATION_SECONDS) % 1
      pending = 0
      draw()
    }
    raf = requestAnimationFrame(tick)
  }

  function stop() {
    if (raf) cancelAnimationFrame(raf)
    raf = 0
    lastTime = 0
    pending = 0
  }

  function syncMotion() {
    stop()
    if (!onScreen || document.hidden || disposed || lost) return
    if (reduce.matches) phase = 0
    draw()
    if (shouldAnimate()) raf = requestAnimationFrame(tick)
  }

  function onContextLost(event: Event) {
    event.preventDefault()
    lost = true
    stop()
    program = null
    setAvailable(false)
  }

  function onContextRestored() {
    if (disposed) return
    lost = false
    if (initialize()) syncMotion()
  }

  canvas.addEventListener('webglcontextlost', onContextLost)
  canvas.addEventListener('webglcontextrestored', onContextRestored)
  initialize()
  const sizeObserver = new ResizeObserver(resize)
  sizeObserver.observe(canvas)
  const visibilityObserver = new IntersectionObserver(entries => {
    onScreen = entries.at(-1)?.isIntersecting ?? false
    syncMotion()
  })
  visibilityObserver.observe(canvas)
  reduce.addEventListener('change', syncMotion)
  document.addEventListener('visibilitychange', syncMotion)
  window.addEventListener('resize', resize)

  return () => {
    disposed = true
    stop()
    sizeObserver.disconnect()
    visibilityObserver.disconnect()
    reduce.removeEventListener('change', syncMotion)
    document.removeEventListener('visibilitychange', syncMotion)
    window.removeEventListener('resize', resize)
    canvas.removeEventListener('webglcontextlost', onContextLost)
    canvas.removeEventListener('webglcontextrestored', onContextRestored)
    if (program) context.deleteProgram(program)
    context.getExtension('WEBGL_lose_context')?.loseContext()
  }
}
