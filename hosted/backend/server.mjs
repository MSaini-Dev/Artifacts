import http from 'node:http'
import { pathToFileURL } from 'node:url'

const activities = new Map([
  ['focus', { label: 'Plan a focus session', steps: ['Choose one outcome and put distractions aside.', 'Work on the smallest next step.', 'Write down what you finished and where to resume.'] }],
  ['review', { label: 'Review recent work', steps: ['Pick one piece of work to review.', 'Compare the result with your original goal.', 'Record one improvement to try next time.'] }],
])
const lengths = new Map([['10', [1, 7, 2]], ['25', [3, 17, 5]]])

function screen(title, choices, extra = {}) {
  return { title, choices: choices.map(([value, label]) => ({ value, label })), ...extra }
}

// The path is the entire state. Each response is a pure lookup.
export function guide(parts) {
  const [action, minutes, confirmation] = parts
  if (!parts.length) return screen('What would you like to do?', [...activities].map(([id, a]) => [id, a.label]))
  const activity = activities.get(action)
  if (!activity) return
  if (parts.length === 1) return screen('How much time do you have?', [...lengths.keys()].map(n => [n, n + ' minutes']), { context: activity.label })
  const allocation = lengths.get(minutes)
  if (!allocation) return
  const context = activity.label + ' · ' + minutes + ' minutes'
  if (parts.length === 2) return screen('Show this plan?', [['confirm', 'Show my plan']], { context })
  if (parts.length === 3 && confirmation === 'confirm') {
    return screen('Your session plan', [], { context, steps: activity.steps.map((text, i) => ({ minutes: allocation[i], text })) })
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
    const data = root === '' && api === 'api' && route === 'guide' && guide(parts)
    return data ? send(200, data) : send(404, { error: 'Unknown choice or route' })
  })
  server.maxConnections = 64
  server.requestTimeout = 10000
  server.headersTimeout = 10000
  server.keepAliveTimeout = 3000
  return server
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  createServer(process.env.FRONTEND_ORIGIN).listen(Number(process.env.PORT || 3000), '0.0.0.0')
}
