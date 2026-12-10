export const hosted = import.meta.env.MODE === "hosted"

export type RecoveryScreen = {
  message: string
  choices: { value: string; label: string }[]
}

export async function readRecovery(parts: string[]): Promise<RecoveryScreen> {
  const path = ["/api/recovery", ...parts.map(encodeURIComponent)].join("/")
  const response = await fetch(new URL(path, import.meta.env.VITE_PUBLIC_API_ORIGIN), {
    credentials: "omit",
    signal: AbortSignal.timeout(8000),
  })
  if (!response.ok) throw new Error("Could not load recovery choices. Please try again.")
  return response.json()
}

export async function readHostedReply(
  history: { role: "user" | "assistant"; content: string }[], text: string, signal: AbortSignal,
): Promise<string> {
  const messages = history.slice(-8).map(({ role, content }) => ({ role, content: content.slice(0, 4000) }))
  messages.push({ role: "user", content: text })
  // Retain complete recent turns within the server's UTF-8 budget.
  while (messages.length > 1 && new TextEncoder().encode(JSON.stringify({ messages })).length > 32768) {
    messages.splice(0, 2)
  }
  const response = await fetch("/api/chat", {
    method: "POST", headers: { "Content-Type": "application/json" },
    credentials: "same-origin", signal, body: JSON.stringify({ messages }),
  })
  const data = await response.json().catch(() => null)
  if (!response.ok || typeof data?.reply !== "string") throw new Error(data?.error || "Hosted chat is unavailable. Please try again.")
  return data.reply
}
