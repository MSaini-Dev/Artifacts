import { useEffect, useMemo, useRef, useState } from "react"
import { LoaderCircle, Mic, MicOff, Play, RotateCcw, Send, Volume2 } from "lucide-react"
import { apiRequest, jsonBody } from "@/shared/lib/api"
import { Button } from "@/shared/components/ui/button"
import { Textarea } from "@/shared/components/ui/textarea"
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/shared/components/ui/card"

type TurnResult = {
  transcript: string
  reply: string
  audio_base64: string | null
  timings: {
    transcription_ms: number
    response_ms: number
    tts_ms: number
    total_ms: number
  }
  tts_error: string | null
}

function formatDuration(milliseconds: number | undefined): string {
  if (milliseconds == null) return "—"
  return milliseconds >= 1000 ? `${(milliseconds / 1000).toFixed(2)} s` : `${milliseconds} ms`
}

function blobToBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(new Error("Could not read the recording."))
    reader.onload = () => {
      if (typeof reader.result !== "string") {
        reject(new Error("Could not encode the recording."))
        return
      }
      resolve(reader.result.slice(reader.result.indexOf(",") + 1))
    }
    reader.readAsDataURL(blob)
  })
}

function speakInBrowser(text: string): Promise<void> {
  return new Promise((resolve, reject) => {
    if (!("speechSynthesis" in window)) {
      reject(new Error("Browser speech playback is unavailable."))
      return
    }
    window.speechSynthesis.cancel()
    const utterance = new SpeechSynthesisUtterance(text)
    utterance.onend = () => resolve()
    utterance.onerror = (event) => reject(new Error(`Browser speech failed: ${event.error}`))
    window.speechSynthesis.speak(utterance)
  })
}

export default function PlaygroundPage() {
  const [recording, setRecording] = useState(false)
  const [pushToTalk, setPushToTalk] = useState(false)
  const [recordedAudio, setRecordedAudio] = useState<Blob | null>(null)
  const [processing, setProcessing] = useState(false)
  const [transcriptInput, setTranscriptInput] = useState("")
  const [result, setResult] = useState<TurnResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [usingBrowserVoice, setUsingBrowserVoice] = useState(false)
  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const chunksRef = useRef<Blob[]>([])
  const pushToTalkHeldRef = useRef(false)
  const autoTranscribeOnStopRef = useRef(false)
  const responseAudioRef = useRef<HTMLAudioElement | null>(null)
  const recordingUrl = useMemo(
    () => recordedAudio ? URL.createObjectURL(recordedAudio) : null,
    [recordedAudio],
  )

  useEffect(() => () => {
    if (recordingUrl) URL.revokeObjectURL(recordingUrl)
  }, [recordingUrl])

  useEffect(() => {
    if (!result?.audio_base64 || !responseAudioRef.current) return
    void responseAudioRef.current.play().catch(() => {
      setNotice("Automatic playback was blocked. Press Play response to hear the audio.")
    })
  }, [result?.audio_base64])

  const releaseMicrophone = () => {
    streamRef.current?.getTracks().forEach((track) => track.stop())
    streamRef.current = null
    mediaRecorderRef.current = null
    pushToTalkHeldRef.current = false
    setPushToTalk(false)
    setRecording(false)
  }

  useEffect(() => () => {
    streamRef.current?.getTracks().forEach((track) => track.stop())
    window.speechSynthesis?.cancel()
  }, [])

  const transcribeAudio = async (audio: Blob) => {
    setProcessing(true)
    setError(null)
    setNotice(null)
    setResult(null)
    try {
      const audioBase64 = await blobToBase64(audio)
      const mimeType = audio.type.toLowerCase().startsWith("audio/webm")
        ? "audio/webm"
        : audio.type.toLowerCase().startsWith("audio/mp4")
          ? "audio/mp4"
          : audio.type.toLowerCase().startsWith("audio/ogg")
            ? "audio/ogg"
            : audio.type.split(";")[0]
      const response = await apiRequest<{ transcript: string }>("/api/playground/transcribe", {
        method: "POST",
        body: jsonBody({
          audio_base64: audioBase64,
          mime_type: mimeType,
          language_codes: [],
        }),
      })
      setTranscriptInput(response.transcript)
      setNotice("Transcript added to the text box. Review or edit it before using it.")
    } catch (transcriptionError) {
      const message = transcriptionError instanceof Error ? transcriptionError.message : String(transcriptionError)
      setError(
        message === "Not Found"
          ? "The Brain API is still running an older version. Restart the Brain API so it loads the Playground transcription route, then try again."
          : message,
      )
    } finally {
      setProcessing(false)
    }
  }

  const startRecording = async (transcribeOnStop = false) => {
    setError(null)
    setNotice(null)
    setResult(null)
    setRecordedAudio(null)
    setUsingBrowserVoice(false)
    autoTranscribeOnStopRef.current = transcribeOnStop
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setError("Audio recording is not supported in this browser.")
      autoTranscribeOnStopRef.current = false
      pushToTalkHeldRef.current = false
      setPushToTalk(false)
      return
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const mimeType = ["audio/webm;codecs=opus", "audio/webm"]
        .find((type) => MediaRecorder.isTypeSupported(type))
      const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined)
      streamRef.current = stream
      mediaRecorderRef.current = recorder
      chunksRef.current = []
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) chunksRef.current.push(event.data)
      }
      recorder.onerror = () => {
        setError("The browser could not record audio.")
        autoTranscribeOnStopRef.current = false
        releaseMicrophone()
      }
      recorder.onstop = () => {
        const type = recorder.mimeType || "audio/webm"
        const blob = new Blob(chunksRef.current, { type })
        const shouldTranscribe = autoTranscribeOnStopRef.current
        autoTranscribeOnStopRef.current = false
        if (blob.size === 0) {
          setError("No audio was recorded. Try recording again.")
        } else {
          if (shouldTranscribe) {
            void transcribeAudio(blob)
          } else {
            setRecordedAudio(blob)
          }
        }
        releaseMicrophone()
      }
      recorder.start()
      setRecording(true)
      if (transcribeOnStop && !pushToTalkHeldRef.current) recorder.stop()
    } catch (recordingError) {
      autoTranscribeOnStopRef.current = false
      releaseMicrophone()
      setError(recordingError instanceof Error ? recordingError.message : String(recordingError))
    }
  }

  const stopRecording = () => {
    if (mediaRecorderRef.current?.state === "recording") {
      mediaRecorderRef.current.stop()
    }
  }

  const startPushToTalk = () => {
    if (processing || recording || pushToTalkHeldRef.current) return
    pushToTalkHeldRef.current = true
    setPushToTalk(true)
    void startRecording(true)
  }

  const stopPushToTalk = () => {
    if (!pushToTalkHeldRef.current) return
    pushToTalkHeldRef.current = false
    setPushToTalk(false)
    stopRecording()
  }

  const submitRecording = async () => {
    if (!recordedAudio) return
    setProcessing(true)
    setError(null)
    setNotice(null)
    setResult(null)
    setUsingBrowserVoice(false)
    try {
      const audioBase64 = await blobToBase64(recordedAudio)
      const mimeType = recordedAudio.type.toLowerCase().startsWith("audio/webm")
        ? "audio/webm"
        : recordedAudio.type.toLowerCase().startsWith("audio/mp4")
          ? "audio/mp4"
          : recordedAudio.type.toLowerCase().startsWith("audio/ogg")
            ? "audio/ogg"
            : recordedAudio.type.split(";")[0]
      const response = await apiRequest<TurnResult>("/api/playground/turn", {
        method: "POST",
        body: jsonBody({
          audio_base64: audioBase64,
          mime_type: mimeType,
          history: [],
          voice: "af_sarah",
          speed: 1,
          language_codes: [],
        }),
      })
      setResult(response)
      if (response.audio_base64) {
        setNotice(null)
      } else {
        setUsingBrowserVoice(true)
        setNotice("Kokoro isn't available, so the browser's built-in voice is playing the reply.")
        try {
          await speakInBrowser(response.reply)
        } catch {
          setNotice("Kokoro isn't available. Press Play response to use the browser's built-in voice.")
        }
      }
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : String(submitError))
    } finally {
      setProcessing(false)
    }
  }

  const clear = () => {
    if (recording) stopRecording()
    pushToTalkHeldRef.current = false
    autoTranscribeOnStopRef.current = false
    setPushToTalk(false)
    window.speechSynthesis?.cancel()
    setTranscriptInput("")
    setRecordedAudio(null)
    setResult(null)
    setError(null)
    setNotice(null)
    setUsingBrowserVoice(false)
  }

  return (
    <div className="mx-auto grid w-full max-w-4xl gap-6">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><Mic className="size-5" /> Voice Playground</CardTitle>
          <CardDescription>
            Hold the button below to record. Headset Play/Pause buttons are controlled by the browser or operating system and may not provide reliable press-and-release events.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4">
          <div className="grid gap-2">
            <Button
              variant={pushToTalk ? "destructive" : "default"}
              disabled={processing || (recording && !pushToTalk)}
              aria-pressed={pushToTalk}
              onPointerDown={(event) => {
                if (event.button !== 0) return
                event.preventDefault()
                event.currentTarget.setPointerCapture(event.pointerId)
                startPushToTalk()
              }}
              onPointerUp={stopPushToTalk}
              onPointerCancel={stopPushToTalk}
              onLostPointerCapture={stopPushToTalk}
              onKeyDown={(event) => {
                if (event.key !== " " && event.key !== "Enter") return
                event.preventDefault()
                startPushToTalk()
              }}
              onKeyUp={(event) => {
                if (event.key !== " " && event.key !== "Enter") return
                event.preventDefault()
                stopPushToTalk()
              }}
              onBlur={stopPushToTalk}
              className="w-fit touch-none select-none"
            >
              {processing
                ? <LoaderCircle className="size-4 animate-spin" />
                : pushToTalk
                  ? <MicOff className="size-4" />
                  : <Mic className="size-4" />}
              {processing ? "Transcribing..." : pushToTalk ? "Release to transcribe" : "Hold to talk"}
            </Button>
            <p className="text-sm text-muted-foreground">
              Audio is sent to Gemini when you release. The transcript is added below; it is not sent automatically.
            </p>
            <Textarea
              aria-label="Transcribed text"
              placeholder="Your transcript will appear here. You can edit it before using it."
              value={transcriptInput}
              onChange={(event) => setTranscriptInput(event.target.value)}
              className="min-h-24"
            />
          </div>

          <div className="border-t pt-4">
            <p className="mb-3 text-sm font-medium">Existing voice reply recording</p>
            <div className="flex flex-wrap gap-3">
              {!recording ? (
                <Button onClick={() => void startRecording()} disabled={processing}>
                  <Mic className="size-4" /> Record
                </Button>
              ) : !pushToTalk ? (
                <Button variant="destructive" onClick={stopRecording}>
                  <MicOff className="size-4" /> Stop recording
                </Button>
              ) : (
                <p role="status" className="self-center text-sm text-muted-foreground">
                  Push-to-talk recording...
                </p>
              )}
              <Button
                onClick={() => void submitRecording()}
                disabled={!recordedAudio || recording || processing}
              >
                {processing ? <LoaderCircle className="size-4 animate-spin" /> : <Send className="size-4" />}
                {processing ? "Processing..." : "Submit recording"}
              </Button>
              <Button variant="outline" onClick={clear} disabled={processing || recording}>
                <RotateCcw className="size-4" /> Clear
              </Button>
            </div>
          </div>

          {recording && <p role="status" className="text-sm text-destructive">Recording... Press Stop recording when finished.</p>}
          {recordedAudio && !recording && (
            <div className="grid gap-2">
              <p className="text-sm font-medium">Recording ready — listen before submitting:</p>
              {recordingUrl && <audio controls src={recordingUrl} className="w-full" />}
            </div>
          )}
          {error && <p role="alert" className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">{error}</p>}
          {notice && <p role="status" className="rounded-md border bg-muted p-3 text-sm text-muted-foreground">{notice}</p>}
        </CardContent>
      </Card>

      {result && (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><Volume2 className="size-5" /> Result</CardTitle>
            <CardDescription>
              {usingBrowserVoice ? "Playing with your browser's built-in speech voice." : "Arya's reply audio plays automatically."}
            </CardDescription>
          </CardHeader>
          <CardContent className="grid gap-5">
            <div className="grid gap-2">
              <p className="text-sm font-semibold">Recognized speech</p>
              <p className="rounded-md bg-muted p-3 text-sm">{result.transcript}</p>
            </div>
            <div className="grid gap-2">
              <p className="text-sm font-semibold">Arya</p>
              <p className="rounded-md bg-muted p-3 text-sm">{result.reply}</p>
            </div>
            {result.audio_base64 && (
              <audio
                ref={responseAudioRef}
                controls
                src={`data:audio/wav;base64,${result.audio_base64}`}
                className="w-full"
              />
            )}
            {usingBrowserVoice && (
              <Button
                variant="outline"
                onClick={() => void speakInBrowser(result.reply).catch((playError) => {
                  setError(playError instanceof Error ? playError.message : String(playError))
                })}
              >
                <Play className="size-4" /> Play response
              </Button>
            )}
            <div className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-4">
              {([
                ["Gemini STT", result.timings.transcription_ms],
                ["Arya", result.timings.response_ms],
                ["TTS", result.timings.tts_ms],
                ["Total", result.timings.total_ms],
              ] as const).map(([label, duration]) => (
                <div key={label} className="rounded-md border p-3">
                  <p className="text-muted-foreground">{label}</p>
                  <p className="font-mono">{formatDuration(duration)}</p>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  )
}
