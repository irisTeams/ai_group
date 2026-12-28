import { marked, type Token } from 'marked'

const maxCache = 1_000_000
const options = { breaks: true, gfm: true }

// Keep a stable prefix only at an unambiguous top-level blank line. A list,
// quote, indented code block or unfinished fence can still absorb more lines.
function endsBlock(token: Token | undefined) {
  return token && (['paragraph', 'heading', 'table', 'hr'].includes(token.type)
    || (token.type === 'code' && /^ {0,3}(?:~{3,}|\x60{3,})/.test(token.raw)))
}

// Cache sanitized HTML within one mounted answer. Keep the active tail in
// Marked's parser and re-lex the whole answer if new definitions can affect
// earlier links, or if the text or citation destinations have changed.
export function createMarkdownBlocks(render: (tokens: Token[]) => string) {
  let previous = new Map<string, string>()
  let previousContext = ''
  let prefix: { text: string; html: string[]; size: number; citations: string } | undefined
  const clear = () => {
    previous.clear()
    previousContext = ''
    prefix = undefined
  }
  return {
    clear,
    render(content: string, citations: string) {
      if (prefix && (citations !== prefix.citations || !content.startsWith(prefix.text))) prefix = undefined
      let tokens = marked.lexer(content.slice(prefix?.text.length || 0), options)
      if (prefix && Object.keys(tokens.links).length) {
        prefix = undefined
        tokens = marked.lexer(content, options)
      }
      let html = false
      marked.walkTokens(tokens, token => { if (token.type === 'html') html = true })
      // Raw HTML may span Markdown tokens. Sanitize it as one complete fragment
      // with the ordinary renderer rather than changing its nesting semantics.
      if (html || tokens.some(token => token.type === 'text')) { clear(); return null }
      const context = JSON.stringify(tokens.links) + citations
      if (context !== previousContext) previous.clear()
      const next = new Map<string, string>()
      let cacheSize = 0, htmlSize = prefix?.size || 0
      const result = prefix?.html.slice() || []
      let offset = prefix?.text.length || 0
      let boundary = 0, count = 0, size = 0
      let reusable = content.length <= maxCache && !Object.keys(tokens.links).length
      for (const [index, token] of tokens.entries()) {
        // Marked normalizes some inputs (CRLF, tabs). Never use offsets that
        // are not an exact match for the original text.
        if (reusable && !content.startsWith(token.raw, offset)) reusable = false
        offset += token.raw.length
        if (token.type === 'space' || token.type === 'def') {
          if (reusable && token.type === 'space' && /^\n\n+$/u.test(token.raw) && index + 1 < tokens.length
            && endsBlock(tokens[index - 1]) && offset + htmlSize < maxCache) {
            boundary = offset
            count = result.length
            size = htmlSize
          }
          continue
        }
        const key = token.type + '\n' + token.raw
        const value = next.get(key) ?? previous.get(key) ?? render([token])
        if (!next.has(key) && cacheSize + key.length + value.length <= maxCache) {
          next.set(key, value)
          cacheSize += key.length + value.length
        }
        result.push(value)
        htmlSize += value.length
      }
      if (boundary) prefix = { text: content.slice(0, boundary), html: result.slice(0, count), size, citations }
      previous = next
      previousContext = context
      return result
    },
  }
}
