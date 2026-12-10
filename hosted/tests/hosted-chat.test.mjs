import assert from 'node:assert/strict'
import test from 'node:test'
import { handleChat } from '../../frontend/api/chat.js'

const origin = 'https://studio.example'
const gatewayModel = 'nvidia/nemotron-3.5-lightning-free'
const history = [{ role: 'user', content: 'Describe a triangle.' }]
function request(body = { messages: history }, options = {}) {
  return new Request(origin + '/api/chat', {
    method: 'POST', headers: { origin, 'content-type': 'application/json' }, body: JSON.stringify(body), ...options,
  })
}
function setup(provider) {
  return {
    env: {
      HOSTED_LLM_ENABLED: 'true', HOSTED_LLM_PROVIDER: provider,
      HOSTED_LLM_MODEL: provider === 'groq' ? 'openai/gpt-oss-20b' : gatewayModel,
      GROQ_API_KEY: 'synthetic-groq',
    },
    oidc: async () => 'synthetic-oidc',
  }
}

for (const provider of ['groq', 'gateway']) {
  test(provider + ' returns only final text using its fixed endpoint and token cap', async () => {
    const opt = setup(provider)
    const calls = []
    opt.send = async (url, init) => {
      calls.push(url)
      if (url.endsWith('/models')) return Response.json({ data: [{ id: gatewayModel, pricing: { input: '0', output: '0' } }] })
      const body = JSON.parse(init.body)
      assert.equal(body.model, opt.env.HOSTED_LLM_MODEL)
      assert.deepEqual(body.messages, history)
      assert.equal(body.tools, undefined)
      assert.equal(init.headers.Authorization, 'Bearer synthetic-' + (provider === 'groq' ? 'groq' : 'oidc'))
      assert.equal(body.max_completion_tokens ?? body.max_tokens, 512)
      if (provider === 'groq') assert.equal(body.include_reasoning, false)
      return Response.json({ choices: [{ message: { role: 'assistant', content: 'Three sides.', reasoning: 'internal' } }] })
    }
    assert.deepEqual(await (await handleChat(request(), opt)).json(), { reply: 'Three sides.' })
    assert.deepEqual(calls, provider === 'groq' ? ['https://api.groq.com/openai/v1/chat/completions'] :
      ['https://ai-gateway.vercel.sh/v1/models', 'https://ai-gateway.vercel.sh/v1/chat/completions'])
  })
}

test('disabled, unconfigured and malformed requests stop before outbound access', async () => {
  let calls = 0
  const opt = { ...setup('groq'), send: async () => { calls++; throw Error() } }
  for (const [req, status] of [
    [request({}, {headers:{origin:'https://other.example'}}),403],
    [request({}, {headers:{origin}}),415],
    [request({messages:[{role:'system',content:'hello'}]}),400],
    [request({messages:history,model:'other'}),400],
    [request({messages:Array(11).fill(history[0])}),400],
    [request({messages:[{role:'user',content:'x'.repeat(4001)}]}),400],
    [request({messages:'x'.repeat(33000)}),413],
  ]) assert.equal((await handleChat(req,opt)).status,status)
  for (const config of [{HOSTED_LLM_ENABLED:'false'},{HOSTED_LLM_PROVIDER:''},{GROQ_API_KEY:''},{HOSTED_LLM_MODEL:'other'}]) {
    assert.equal((await handleChat(request(),{...opt,env:{...opt.env,...config}})).status,503)
  }
  assert.equal(calls,0)
})

test('provider errors are bounded, sanitized and never retried on another provider', async () => {
  for (const [upstream, status] of [[401,503],[402,503],[429,429],[500,502],[200,502]]) {
    let calls = 0
    const response = await handleChat(request(),{...setup('groq'),send:async () => {
      calls++
      return Response.json({error:'synthetic upstream diagnostic'}, {status:upstream})
    }})
    assert.equal(response.status,status)
    assert.doesNotMatch(await response.text(),/synthetic/)
    assert.equal(calls,1)
  }
})

test('gateway refuses an unknown price before OIDC or inference', async () => {
  let calls = 0
  const response = await handleChat(request(),{...setup('gateway'),send: async () => {
    calls++
    return Response.json({data:[{id:gatewayModel,pricing:{input:'0.01',output:'0'}}]})
  }})
  assert.equal(response.status,503)
  assert.equal(calls,1)
})

test('client abort propagates to transport', async () => {
  const controller = new AbortController()
  const response = await handleChat(request(undefined,{signal:controller.signal}),{
    ...setup('groq'),send:async (_,init) => { controller.abort(); init.signal.throwIfAborted() },
  })
  assert.equal(response.status,504)
})
