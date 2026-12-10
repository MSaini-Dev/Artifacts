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
