// Old workspaces contain numbered headings. New responses use those identifiers
// only while streaming and in structured metadata. Leave prose and code intact.
const legacy = /^(\s*)\*\*(?:主张 P\d+-C[1-6] · (事实|推断|偏好|建议)|对主张 P\d+-C[1-6] 的质疑|回应主张 P\d+-C[1-6] · (修订|保留|撤回|待核实))\*\*/
const live = /^(\s*(?:(?:[-+*]|\d{1,3}[.)、])\s+)?)(?:\*\*|__)?[\[【［]\s*(?:P\d+-C[1-6]\s*[|｜]\s*(事实|推断|偏好|建议)|质疑\s+P\d+-C[1-6]|回应\s+P\d+-C[1-6]\s*[|｜]\s*(修订|保留|撤回|待核实))\s*[\]】］](?:\*\*|__)?[ ：:\t]*/

export function readableDiscussion(text: string, streaming = false) {
  if (!text.includes('P') || !text.includes('-C')) return text
  let fence = ''
  return text.split('\n').map(line => {
    const delimiter = /^\s*(`{3,}|~{3,})/.exec(line)?.[1]
    if (delimiter) {
      if (!fence) fence = delimiter
      else if (delimiter[0] === fence[0] && delimiter.length >= fence.length) fence = ''
      return line
    }
    if (fence) return line
    return line.replace(streaming ? live : legacy, (_, prefix, kind, response) =>
      prefix + '**' + (kind || (response ? '回应 · ' + response : '质疑')) + '**' + (streaming ? '　' : ''))
  }).join('\n')
}
