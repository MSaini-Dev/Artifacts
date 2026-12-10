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

test('each offered choice leads to a confirmed plan of the requested duration', async () => {
  async function get(path) {
    const r = await fetch(base + path, { headers: { Origin: origin } })
    assert.equal(r.status, 200)
    assert.equal(r.headers.get('access-control-allow-origin'), origin)
    return r.json()
  }
  const root = '/api/guide'
  for (const action of (await get(root)).choices) {
    const path = root + '/' + action.value
    for (const length of (await get(path)).choices) {
      const review = path + '/' + length.value
      const question = await get(review)
      assert.equal(question.steps, undefined)
      assert.deepEqual(question.choices.map(c => c.value), ['confirm'])
      const result = await get(review + '/confirm')
      assert.equal(result.steps.length, 3)
      assert.equal(result.steps.reduce((total, step) => total + step.minutes, 0), Number(length.value))
      assert.deepEqual(result, await get(review + '/confirm'))
    }
  }
})

test('only public GET routes and the configured browser origin are accepted', async () => {
  assert.equal((await fetch(base + '/health')).status, 200)
  for (const path of ['/api/tools', '/api/chat', '/api/conversations', '/.env', '/api/guide/toString', '/api/guide/focus/11', '/api/guide/review/10/run', '/api/guide?url=any']) {
    assert.equal((await fetch(base + path)).status, 404)
  }
  assert.equal((await fetch(base + '/api/guide', { method: 'POST' })).status, 405)
  const rejected = await fetch(base + '/api/guide', { headers: { Origin: 'https://another.example' } })
  assert.equal(rejected.status, 403)
  assert.equal(rejected.headers.get('access-control-allow-origin'), null)
})
