import http from 'node:http'
import { pathToFileURL } from 'node:url'

// Safe, read-only examples of the minute cooldown actions in LAYA_ACTIONS.
const targets = new Map([
  ['model', 'model'],
  ['provider', 'provider'],
  ['key', 'API key'],
])

export function guide(parts) {
  if (!parts.length) return {
    message: 'Example: a provider request failed and the parser returned UNKNOWN. Which route component should cool down for one minute?',
    choices: [...targets].map(([value, target]) => ({ value, label: 'Cool down the ' + target })),
  }
  const target = targets.get(parts[0])
  if (!target) return
  if (parts.length === 1) return {
    message: 'Preview a one-minute cooldown for the ' + target + '?',
    choices: [{ value: 'confirm', label: 'Confirm preview' }],
  }
  if (parts.length === 2 && parts[1] === 'confirm') return {
    message: 'In this example the router would temporarily exclude the ' + target + ' and look for another available route. No provider, model or key was changed.',
    choices: [],
  }
}

export function createServer(frontendOrigin) {
  const server = http.createServer({ maxHeaderSize: 8192 }, (req, res) => {
    const send = (status, data) => {
      res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' })
      res.end(JSON.stringify(data))
    }
    if (req.headers.origin) {
      if (req.headers.origin !== frontendOrigin) return send(403, { error: 'Origin unavailable' })
      res.setHeader('Access-Control-Allow-Origin', frontendOrigin)
      res.setHeader('Vary', 'Origin')
    }
    if (req.method !== 'GET') {
      res.setHeader('Allow', 'GET')
      return send(405, { error: 'Use GET' })
    }
    if (req.url === '/health') return send(200, { status: 'ok' })
    const [root, api, route, ...parts] = req.url.split('/')
    const data = root === '' && api === 'api' && route === 'recovery' && guide(parts)
    return data ? send(200, data) : send(404, { error: 'Unknown choice or route' })
  })
  server.maxConnections = 64
  server.requestTimeout = 10000
  server.headersTimeout = 10000
  server.keepAliveTimeout = 3000
  return server
}

if (typeof Bun !== 'undefined' || (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)) {
  createServer(process.env.FRONTEND_ORIGIN || 'https://artifacts-lite.vercel.app').listen(Number(process.env.PORT || 3000), '0.0.0.0')
}
