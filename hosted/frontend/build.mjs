import { cp, mkdir, writeFile } from 'node:fs/promises'

const raw = process.env.PUBLIC_API_ORIGIN
const api = new URL(raw)
if (api.origin !== raw || !(api.protocol === 'https:' || (api.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(api.hostname)))) {
  throw new Error('PUBLIC_API_ORIGIN must be an exact HTTPS origin or local HTTP origin')
}
await mkdir('dist', { recursive: true })
await cp('public', 'dist', { recursive: true })
await writeFile('dist/config.json', JSON.stringify({ apiOrigin: api.origin }))
