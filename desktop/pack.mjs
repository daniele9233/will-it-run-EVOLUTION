import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const read = file => readFileSync(join('dist', file), 'utf8')
const html = read('index.html').replace('<head>', `<head>
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; media-src blob:; font-src data:; connect-src 'none'; base-uri 'none'; form-action 'none'">`)
const output = html
  .replace(/<link rel="stylesheet"[^>]+href="([^"]+)"[^>]*>/, (_, src) => '<style>' + read(src) + '</style>')
  .replace(/<script type="module"[^>]+src="([^"]+)"[^>]*><\/script>/, (_, src) => '<script type="module">' + read(src).replace(/<\/script/gi, '<\\/script') + '</script>')
if (!output.includes('<style>') || !output.includes('<script type="module">')) throw Error('Bundle not found')
writeFileSync('../kikkoderiso.html', output)
