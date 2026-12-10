// Vercel Node function. This module is outside Vite's client entry graph.
import { getVercelOidcToken } from "@vercel/oidc"

const gateway = "https://ai-gateway.vercel.sh/v1"
const gatewayModel = "nvidia/nemotron-3.5-lightning-free"
const reply = (status, body) => Response.json(body, {
  status, headers: { "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" },
})
const error = (status, message) => reply(status, { error: message })

async function boundedJson(body, limit) {
  const reader = body?.getReader()
  if (!reader) throw new SyntaxError()
  const chunks = []
  let size = 0
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > limit) {
        await reader.cancel()
        throw new RangeError()
      }
      chunks.push(value)
    }
  } finally {
    reader.releaseLock()
  }
  return JSON.parse(Buffer.concat(chunks).toString("utf8"))
}

function validHistory(body) {
  const messages = body?.messages
  return Array.isArray(messages) && Object.keys(body).length === 1 &&
    messages.length >= 1 && messages.length <= 9 && messages.length % 2 === 1 &&
    messages.every((message, index) =>
      message && Object.keys(message).length === 2 &&
      message.role === (index % 2 ? "assistant" : "user") &&
      typeof message.content === "string" && message.content.trim() && message.content.length <= 4000)
}

export async function handleChat(request, { env = process.env, send = fetch, oidc = getVercelOidcToken } = {}) {
  if (request.method !== "POST") return error(405, "Use POST.")
  if (request.headers.get("origin") !== new URL(request.url).origin) return error(403, "Same-origin requests only.")
  if (request.headers.get("content-type")?.split(";")[0].trim() !== "application/json") return error(415, "Use application/json.")
  if (env.HOSTED_LLM_ENABLED !== "true") return error(503, "Hosted model chat is disabled. Guided recovery is available.")
  const provider = env.HOSTED_LLM_PROVIDER
  const groq = provider === "groq"
  if (!groq && provider !== "gateway") return error(503, "Select a hosted model provider on the server.")
  const model = groq ? "openai/gpt-oss-20b" : gatewayModel
  if (env.HOSTED_LLM_MODEL !== model) return error(503, "A supported free model must be configured.")
  if (groq && !env.GROQ_API_KEY) return error(503, "Groq chat is unconfigured.")
  let body
  try {
    body = await boundedJson(request.body, 32 * 1024)
  } catch (e) {
    return e instanceof RangeError ? error(413, "Message history is too large.") : error(400, "Invalid JSON.")
  }
  if (!validHistory(body)) return error(400, "Send up to nine alternating text messages ending with a user message, each at most 4000 characters.")
  const signal = AbortSignal.any([request.signal, AbortSignal.timeout(25000)])
  try {
    let token = groq ? env.GROQ_API_KEY : undefined
    if (!groq) {
      // Catalog checks are public and credential-free. Fail closed if pricing changes.
      const catalog = await send(gateway + "/models", { signal, redirect: "error" })
      if (!catalog.ok) return error(503, "Free model availability could not be checked.")
      const entry = (await boundedJson(catalog.body, 4 * 1024 * 1024)).data.find(item => item.id === model)
      if (String(entry?.pricing?.input) !== "0" || String(entry?.pricing?.output) !== "0") {
        return error(503, "The configured model is unavailable at zero token price.")
      }
      token = env.AI_GATEWAY_API_KEY
      if (!token) {
        try { token = await oidc() } catch { return error(503, "Gateway authentication is unavailable.") }
      }
      if (!token) return error(503, "Gateway authentication is unavailable.")
    }
    const endpoint = groq ? "https://api.groq.com/openai/v1/chat/completions" : gateway + "/chat/completions"
    const limits = groq ? { max_completion_tokens: 512, include_reasoning: false } : { max_tokens: 512 }
    const upstream = await send(endpoint, {
      method: "POST", redirect: "error", signal,
      headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
      body: JSON.stringify({ model, messages: body.messages, ...limits }),
    })
    if (!upstream.ok) {
      await upstream.body?.cancel()
      if (upstream.status === 429) return error(429, "Provider rate limit reached. Try again later.")
      if ([401, 402, 403].includes(upstream.status)) return error(503, "Provider access or credits are unavailable.")
      return error(502, "The model service could not complete this request.")
    }
    const result = await boundedJson(upstream.body, 128 * 1024)
    const content = result?.choices?.[0]?.message?.content
    if (typeof content !== "string" || !content.trim() || content.length > 16000) return error(502, "The model returned no usable text.")
    return reply(200, { reply: content })
  } catch {
    return signal.aborted ? error(504, "Chat request timed out or was cancelled.") : error(502, "Could not reach the model service.")
  }
}

export default { fetch: request => handleChat(request) }
