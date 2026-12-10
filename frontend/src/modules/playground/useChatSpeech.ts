import { useCallback, useEffect, useRef, useState } from "react"
import { apiRequest, jsonBody } from "@/shared/lib/api"

type SpeechEngine = "piper" | "coqui"
type VoiceCatalog = { voices: string[]; languages: string[] }

export function useChatSpeech(active: boolean) {
  const [enabled, setEnabled] = useState(false)
  const [engine, setEngine] = useState<SpeechEngine>("piper")
  const [voice, setVoice] = useState("")
  const [language, setLanguage] = useState("")
  const [catalog, setCatalog] = useState<VoiceCatalog | null>(null)
  const [catalogError, setCatalogError] = useState("")
  const [status, setStatus] = useState("")
  const [canPlay, setCanPlay] = useState(false)
  const [playing, setPlaying] = useState(false)
  const settings = useRef({ active, enabled, engine, voice, language })
  const pending = useRef<AbortController | null>(null)
  const audio = useRef<HTMLAudioElement | null>(null)

  const discard = useCallback(() => {
    pending.current?.abort()
    pending.current = null
    if (audio.current) {
      audio.current.onended = null
      audio.current.onerror = null
      audio.current.pause()
      audio.current = null
    }
    setCanPlay(false)
    setPlaying(false)
    setStatus("")
  }, [])

  useEffect(() => {
    settings.current = { active, enabled, engine, voice, language }
  }, [active, enabled, engine, voice, language])

  useEffect(() => discard, [discard])

  useEffect(() => {
    if (!active || !enabled) return
    const request = new AbortController()
    apiRequest<VoiceCatalog>(`/api/chat/speech/voices?engine=${engine}`, { signal: request.signal })
      .then((available) => {
        if (request.signal.aborted) return
        setCatalog(available)
        setVoice(available.voices[0] ?? "")
        setLanguage(available.languages.includes("en") ? "en" : (available.languages[0] ?? ""))
      })
      .catch((error: unknown) => {
        if (!request.signal.aborted) {
          setCatalogError(error instanceof Error ? error.message : String(error))
        }
      })
    return () => request.abort()
  }, [active, enabled, engine])

  const replay = useCallback(async () => {
    const player = audio.current
    if (!player) return
    try {
      await player.play()
      if (audio.current !== player) return
      setPlaying(!player.paused)
      setStatus("")
    } catch {
      if (audio.current === player) setStatus("Press Play reply to hear the audio.")
    }
  }, [])

  const speak = useCallback(async (reply: string) => {
    const { active, enabled, engine, voice, language } = settings.current
    if (!active || !enabled || !reply.trim()) return
    discard()
    const request = new AbortController()
    pending.current = request
    setStatus("Preparing audio…")
    try {
      const result = await apiRequest<{ audio_base64: string }>("/api/chat/speech", {
        method: "POST",
        body: jsonBody({ reply, engine, voice, language }),
        signal: request.signal,
      })
      if (request.signal.aborted) return
      const player = new Audio(`data:audio/wav;base64,${result.audio_base64}`)
      player.onended = () => setPlaying(false)
      player.onerror = () => {
        setPlaying(false)
        setStatus("The browser could not play the reply audio.")
      }
      audio.current = player
      setCanPlay(true)
      await replay()
    } catch (error) {
      if (!request.signal.aborted) {
        setStatus(`Voice reply unavailable. ${error instanceof Error ? error.message : String(error)}`)
      }
    } finally {
      if (pending.current === request) pending.current = null
    }
  }, [discard, replay])

  return {
    enabled, engine, voice, language, catalog, catalogError, status, canPlay, playing,
    toggle() {
      discard()
      setCatalog(null)
      setCatalogError("")
      setEnabled(!enabled)
    },
    changeEngine(next: SpeechEngine) {
      discard()
      setCatalog(null)
      setCatalogError("")
      setVoice("")
      setLanguage("")
      setEngine(next)
    },
    setVoice, setLanguage, speak, replay, discard,
    stop() {
      if (audio.current) {
        audio.current.pause()
        audio.current.currentTime = 0
      }
      setPlaying(false)
    },
  }
}
