import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'
import { createServer } from './server.mjs'

const origin = 'https://planner.example'
const server = createServer(origin)
let base
before(async () => {
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  base = 'http://127.0.0.1:' + server.address().port
})
after(() => new Promise(resolve => server.close(resolve)))

test('unknown parser results offer explicit cooldown previews', async () => {
  async function get(path) {
    const r = await fetch(base + path, { headers: { Origin: origin } })
    assert.equal(r.status, 200)
    assert.equal(r.headers.get('access-control-allow-origin'), origin)
    return r.json()
  }
  const root = '/api/recovery'
  const choices = (await get(root)).choices
  assert.deepEqual(choices.map(c => c.value), ['model', 'provider', 'key'])
  for (const option of choices) {
    const path = root + '/' + option.value
    const question = await get(path)
    assert.deepEqual(question.choices.map(c => c.value), ['confirm'])
    const result = await get(path + '/confirm')
    assert.deepEqual(result.choices, [])
    assert.match(result.message, /look for another available route/)
    assert.deepEqual(result, await get(path + '/confirm'))
  }
})

test('only public GET routes and the configured browser origin are accepted', async () => {
  assert.equal((await fetch(base + '/health')).status, 200)
  for (const path of ['/api/tools', '/api/chat', '/api/conversations', '/.env', '/api/recovery/toString', '/api/recovery/focus/11', '/api/recovery/review/10/run', '/api/recovery?url=any']) {
    assert.equal((await fetch(base + path)).status, 404)
  }
  assert.equal((await fetch(base + '/api/recovery', { method: 'POST' })).status, 405)
  const rejected = await fetch(base + '/api/recovery', { headers: { Origin: 'https://another.example' } })
  assert.equal(rejected.status, 403)
  assert.equal(rejected.headers.get('access-control-allow-origin'), null)
})
