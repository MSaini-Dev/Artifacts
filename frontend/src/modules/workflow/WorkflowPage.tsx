import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { apiRequest } from "@/shared/lib/api"
import "./WorkflowPage.css"

type FlowEvent = {
  type?: string
  event_id?: string
  interaction_id?: number
  timestamp?: number
  stage?: string
  status?: string
  prompt?: string
  answer?: string
  error?: string
  threshold?: number
  fallback?: boolean
  selected_agents?: { id: string; name: string; similarity?: number }[]
  candidates?: { id: string; name: string; similarity?: number }[]
  ranked_tools?: { name: string; similarity: number; pinned?: boolean }[]
  top_k?: number
  tools?: string[]
  agent_id?: string
  request?: string
  summary?: string
  sender?: string
  recipient?: string
  message?: string
  provider?: string
  model?: string
  attempts?: number
  duration_ms?: number
  tool_name?: string
  result_preview?: string
}

type LogConversation = {
  ID: number
  Title: string | null
  Created_At: string
  Updated_At: string
}

type ApiCall = {
  API_Call_Id: number
  Interaction_Id: number
  Iteration_Id: number
  URL: string | null
  Model: string | null
  API_Name: string | null
  Payload: string | null
  Response: string | null
  Request_Status: "Failed" | "Success"
  Timestamp: string
  Duration: number | null
  Recovery_Mode: string | null
  Recovery_Request: string | null
  Recovery_Action: string | null
  Wait_Duration_Seconds: number | null
  Interaction_Prompt: string | null
  Final_Response: number | null
}

type LogInteractive = {
  ID: number
  Created_At: string
  Response_Status: string
  Duration_Seconds: number | null
  Interaction_Prompt: string | null
  Actual_Response: string | null
  iterations: { ID: number; api_calls: ApiCall[] }[]
  tasks?: unknown[]
  execution_records?: {
    type: "task" | "tool"
    Timestamp: string
    ID: number
    task?: unknown
    tool?: {
      ID: number
      Name: string
      Parameters: string | null
      Response: string | null
      Error: string | null
      Status: string
      Timestamp: string
    }
  }[]
}

type LogDetails = {
  conversation: LogConversation
  interactives: LogInteractive[]
}

type DbCard = {
  name: string
  kind?: "log"
  cols: string[]
  rows: (string | number | null | boolean)[][] 
}

const nodeDefs = [
  { id: "prompt", title: "User Prompt", subtitle: "call_orchestrator / chat input", x: 40, y: 90 },
  { id: "ctx", title: "Interaction Context", subtitle: "Conversation history + memory recall", x: 420, y: 90 },
  { id: "router", title: "Agent Router", subtitle: "embeddings + cosine >= threshold", x: 800, y: 90 },
  { id: "orch", title: "Orchestrator / Planner", subtitle: "v1 delegates once, v2 schedules a task graph", x: 1180, y: 90 },
  { id: "brain", title: "Brain", subtitle: "BrainChatModel -> call_api", x: 1560, y: 90 },
  { id: "callagent", title: "Specialist dispatch", subtitle: "v1 call_agent, v2 scheduler", x: 1940, y: 90 },
  { id: "toolrouter", title: "Tool Discovery", subtitle: "Profile scope, relevance, fixed tools and find_tools", x: 1940, y: 450 },
  { id: "specialist", title: "Specialist", subtitle: "isolated loop · calls Brain each turn", x: 1560, y: 450 },
  { id: "gateway", title: "Tool Gateway", subtitle: "classify -> decide -> execute", x: 1180, y: 450, critical: true },
  { id: "perms", title: "Permissions", subtitle: "risk · trust mode · approval · undo", x: 800, y: 450, critical: true },
  { id: "bb", title: "Result Processing", subtitle: "Envelopes, pending 207 items, and verified artifacts", x: 420, y: 450 },
  { id: "result", title: "Final Response", subtitle: "Answer from verified specialist results", x: 40, y: 450 },
  { id: "memory", title: "Memory Persistence", subtitle: "Extract durable facts and update the configured vault", x: 40, y: 790 },
  { id: "script", title: "Script Runner", subtitle: "Isolated Python, gateway for every nested tool call", x: 1180, y: 790 },
] as const

const edgeDefs = [
  ["prompt", "ctx", "prompt · string"],
  ["ctx", "router", "messages[]"],
  ["router", "orch", "agents · selected"],
  ["orch", "brain", "payload · JSON"],
  ["brain", "callagent", "tool_calls"],
  ["callagent", "toolrouter", "agent + request"],
  ["toolrouter", "specialist", "filtered tools"],
  ["specialist", "brain", "payload · JSON"],
  ["specialist", "gateway", "tool invoke"],
  ["gateway", "perms", "classify / decide"],
  ["perms", "bb", "audit + facts"],
  ["bb", "orch", "facts available"],
  ["specialist", "orch", "structured result"],
  ["orch", "brain", "synthesis payload"],
  ["brain", "result", "final answer"],
  ["result", "memory", "completed turn"],
  ["gateway", "script", "run_script"],
  ["script", "gateway", "scoped tool calls"],
] as const

const internalNodes = [
  { id: "b_entry", title: "api_caller", subtitle: "entry · seed logging context", x: 0, y: 0 },
  { id: "b_setup", title: "Initialize request", subtitle: "create / reuse IDs · MAX_ITERATIONS", x: 268, y: 0 },
  { id: "b_route", title: "find_best_api", subtitle: "size-rank · active provider/model/key", x: 536, y: 0 },
  { id: "b_http", title: "call_openai_compatible", subtitle: "POST payload · parse text / tool_calls", x: 804, y: 0 },
  { id: "b_check", title: "Provider succeeded?", subtitle: "status_code / success flag", x: 1072, y: 0, critical: true },
  { id: "b_ok", title: "Finalize success", subtitle: "mark Final · return chosen route", x: 1340, y: 0 },
  { id: "b_wait", title: "waiting_node", subtitle: "WAITING_TYPE · cooldown wait / fail", x: 536, y: 155 },
  { id: "b_loop", title: "Max iterations?", subtitle: "loop or fail after MAX_ITERATIONS", x: 268, y: 155, critical: true },
  { id: "b_fail", title: "Return failure", subtitle: "Not_Final · error to BrainResponse", x: 0, y: 155, critical: true },
  { id: "b_recover", title: "update_api_database", subtitle: "disable / cooldown · exclude route", x: 804, y: 155 },
  { id: "b_decide", title: "decide_action", subtitle: "parse_api_response -> optional Laya", x: 1072, y: 155, critical: true },
] as const

const internalEdges = [
  ["b_entry", "b_setup"], ["b_setup", "b_route"], ["b_route", "b_http"],
  ["b_route", "b_wait"], ["b_wait", "b_loop"], ["b_http", "b_check"],
  ["b_check", "b_ok"], ["b_check", "b_decide"], ["b_decide", "b_recover"],
  ["b_recover", "b_loop"], ["b_loop", "b_route"], ["b_loop", "b_fail"],
] as const

function pretty(value: unknown) {
  if (value == null) return "—"
  if (typeof value === "string") return value
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

function stageStatus(events: FlowEvent[], stage: string): "idle" | "running" | "done" | "crit" {
  const event = [...events].reverse().find((item) => item.stage === stage)
  if (!event) return "idle"
  if (["started", "running", "pending"].includes(event.status ?? "")) return "running"
  if (event.status === "failed" || event.status === "blocked" || event.status === "error" || event.status === "denied") return "crit"
  return "done"
}

export default function WorkflowPage() {
  const [conversations, setConversations] = useState<LogConversation[]>([])
  const [conversationId, setConversationId] = useState<number>(0)
  const [details, setDetails] = useState<LogDetails | null>(null)
  const [interactionId, setInteractionId] = useState<number>(0)
  const [events, setEvents] = useState<FlowEvent[]>([])
  const [stepIndex, setStepIndex] = useState(-1)
  const [playing, setPlaying] = useState(false)
  const [brainExpanded, setBrainExpanded] = useState(false)
  const [dbOpen, setDbOpen] = useState(true)
  const [dbHeight, setDbHeight] = useState(290)
  const [transform, setTransform] = useState({ x: 0, y: 0, scale: 1 })
  const [pan, setPan] = useState<{ x: number; y: number } | null>(null)
  const [dragNode, setDragNode] = useState<{ id: string; x: number; y: number } | null>(null)
  const [positions, setPositions] = useState<Record<string, { x: number; y: number }>>(
    () => Object.fromEntries(nodeDefs.map((node) => [node.id, { x: node.x, y: node.y }])),
  )
  const [dbCards, setDbCards] = useState<DbCard[]>([])
  const [error, setError] = useState("")
  const worldRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    void (async () => {
      try {
        const rows = await apiRequest<LogConversation[]>("/api/logs/conversations?limit=25")
        setConversations(rows)
        if (rows[0]) setConversationId(rows[0].ID)
      } catch (loadError) {
        setError(loadError instanceof Error ? loadError.message : String(loadError))
      }
    })()
  }, [])

  useEffect(() => {
    if (!conversationId) return
    let current = true
    void (async () => {
      try {
        const result = await apiRequest<LogDetails>(`/api/logs/conversations/${conversationId}`)
        if (!current) return
        setDetails(result)
        const first = result.interactives[0]
        setInteractionId(first?.ID ?? 0)
      } catch (loadError) {
        setError(loadError instanceof Error ? loadError.message : String(loadError))
      }
    })()
    return () => { current = false }
  }, [conversationId])

  useEffect(() => {
    if (!conversationId || !interactionId) return
    let current = true
    void (async () => {
      try {
        const result = await apiRequest<{ events: FlowEvent[] }>(
          `/api/conversations/${conversationId}/interactions/${interactionId}/events`,
        )
        if (!current) return
        setEvents(result.events)
        setStepIndex(-1)
      } catch (loadError) {
        if (!current) return
        setEvents([])
        setError(loadError instanceof Error ? loadError.message : String(loadError))
      }
    })()
    return () => { current = false }
  }, [conversationId, interactionId])

  useEffect(() => {
    void (async () => {
      try {
        const tables = await apiRequest<Record<string, { cols: string[]; rows: (string | number | null | boolean)[][] }>>("/api/database/flow-tables")
        const liveCards: DbCard[] = Object.entries(tables).map(([name, table]) => ({
          name,
          kind: "log",
          cols: table.cols,
          rows: table.rows,
        }))
        setDbCards(liveCards)
      } catch {
        // Keep the selected conversation logs usable if ancillary database endpoints fail.
      }
    })()
  }, [])

  const visibleEvents = useMemo(
    () => stepIndex < 0 ? events : events.slice(0, stepIndex + 1),
    [events, stepIndex],
  )

  const selectedInteractive = useMemo(
    () => details?.interactives.find((item) => item.ID === interactionId) ?? null,
    [details, interactionId],
  )

  const latestEvent = stepIndex >= 0 ? events[stepIndex] : undefined
  const promptText = selectedInteractive?.Interaction_Prompt ?? ""
  const answerText = selectedInteractive?.Actual_Response ?? ""

  const dbCardsWithLogs = useMemo(() => {
    if (!selectedInteractive) return dbCards
    const apiRows: (string | number | null)[][] = []
    selectedInteractive.iterations.forEach((iteration) => {
      iteration.api_calls.forEach((call) => {
        apiRows.push([
          call.API_Call_Id,
          call.Interaction_Id,
          call.Iteration_Id,
          call.API_Name,
          call.Model,
          call.Request_Status,
          call.Recovery_Mode,
          call.Recovery_Action,
          call.Timestamp,
        ])
      })
    })
    const toolRows: (string | number | null)[][] = (selectedInteractive.execution_records ?? [])
      .filter((record) => record.type === "tool" && record.tool)
      .map((record) => {
        const tool = record.tool!
        return [tool.ID, tool.Name, tool.Status, tool.Error, tool.Timestamp]
      })
    return [
      ...dbCards,
      {
        name: "Interaction",
        kind: "log" as const,
        cols: ["id", "prompt", "status", "response"],
        rows: [[selectedInteractive.ID, promptText, selectedInteractive.Response_Status, answerText]],
      },
      {
        name: "API_Call_Log",
        kind: "log" as const,
        cols: ["id", "interaction", "iteration", "key", "model", "status", "mode", "action", "timestamp"],
        rows: apiRows,
      },
      {
        name: "Tool_Execution",
        kind: "log" as const,
        cols: ["id", "name", "status", "error", "timestamp"],
        rows: toolRows,
      },
    ]
  }, [answerText, dbCards, promptText, selectedInteractive])

  const prevStep = useCallback(() => {
    setPlaying(false)
    setStepIndex((current) => {
      if (!events.length) return -1
      if (current < 0) return events.length - 2
      return Math.max(-1, current - 1)
    })
  }, [events.length])

  const nextStep = useCallback(() => {
    setPlaying(false)
    setStepIndex((current) => {
      if (!events.length) return -1
      if (current >= events.length - 1) return -1
      return current + 1
    })
  }, [events.length])

  useEffect(() => {
    const onKeyDown = (keyboardEvent: KeyboardEvent) => {
      if (keyboardEvent.target instanceof HTMLInputElement || keyboardEvent.target instanceof HTMLSelectElement || keyboardEvent.target instanceof HTMLTextAreaElement) return
      if (keyboardEvent.key === "ArrowLeft") prevStep()
      if (keyboardEvent.key === "ArrowRight") nextStep()
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [nextStep, prevStep])

  useEffect(() => {
    if (!playing || !events.length) return
    const timer = window.setTimeout(() => {
      if (stepIndex >= events.length - 1) {
        setPlaying(false)
        setStepIndex(-1)
      } else {
        setStepIndex((current) => current + 1)
      }
    }, 650)
    return () => window.clearTimeout(timer)
  }, [events.length, playing, stepIndex])

  const updateNodePosition = (nodeId: string, clientX: number, clientY: number) => {
    if (!dragNode) return
    setPositions((current) => ({
      ...current,
      [nodeId]: {
        x: current[nodeId].x + (clientX - dragNode.x) / transform.scale,
        y: current[nodeId].y + (clientY - dragNode.y) / transform.scale,
      },
    }))
    setDragNode({ id: nodeId, x: clientX, y: clientY })
  }

  const nodeStatus = (nodeId: string) => {
    const stageMap: Record<string, string> = {
      prompt: "run",
      ctx: "run",
      router: "agent_router",
      orch: "arya_plan",
      brain: "brain_call",
      callagent: "agent_call",
      toolrouter: "tool_router",
      specialist: "specialist",
      gateway: "tool",
      perms: "approval_request",
      bb: "specialist_report",
      result: "run",
      memory: "memory",
    }
    if (nodeId === "script") {
      return stageStatus(visibleEvents.filter((event) => event.tool_name === "run_script"), "tool")
    }
    if (nodeId === "perms") {
      const events = visibleEvents.filter((event) => ["approval_request", "approval_resolved"].includes(event.stage ?? ""))
      const last = events.at(-1)
      return last ? stageStatus(events, last.stage ?? "") : "idle"
    }
    if (nodeId === "prompt" && (promptText || visibleEvents.length)) return "done"
    if (nodeId === "ctx" && visibleEvents.length) return "done"
    if (nodeId === "result" && latestEvent?.stage === "run" && latestEvent.status === "completed") return "done"
    return stageStatus(visibleEvents, stageMap[nodeId])
  }

  const edgeStatus = (from: string, to: string) => {
    const edgeStageMap: Record<string, string> = {
      "prompt-ctx": "run",
      "ctx-router": "run",
      "router-orch": "agent_router",
      "orch-brain": "brain_call",
      "brain-callagent": "agent_call",
      "callagent-toolrouter": "tool_router",
      "toolrouter-specialist": "specialist",
      "specialist-gateway": "tool",
      "gateway-perms": "approval_request",
      "perms-bb": "specialist_report",
    }
    const stage = edgeStageMap[`${from}-${to}`]
    if (!stage) return ""
    return stageStatus(visibleEvents, stage)
  }

  const clearReplay = () => {
    setEvents([])
    setStepIndex(-1)
    setPlaying(false)
  }

  const currentInteractionLabel = selectedInteractive
    ? `interaction ${selectedInteractive.ID}`
    : "no interaction"

  return (
    <section className="arya-flow-page" aria-label="Arya complete orchestration flow">
      <div className="arya-flow-controls">
        <button type="button" className="primary" onClick={() => { setStepIndex(events.length ? 0 : -1); setPlaying(true) }} disabled={!events.length}>
          <span aria-hidden="true">▶</span> Run
        </button>
        <button type="button" onClick={() => setPlaying((current) => !current)} disabled={!events.length}>
          <span aria-hidden="true">{playing ? "⏸" : "▶"}</span> {playing ? "Pause" : "Resume"}
        </button>
        <button type="button" onClick={prevStep} disabled={!events.length}><span aria-hidden="true">◀</span> Prev</button>
        <button type="button" onClick={nextStep} disabled={!events.length}>Next <span aria-hidden="true">▶</span></button>
        <button type="button" onClick={() => setDbOpen((current) => !current)}>🗄 DB</button>
        <button type="button" className={brainExpanded ? "active" : ""} onClick={() => setBrainExpanded((current) => !current)}>🧠 {brainExpanded ? "Collapse" : "Expand"} Brain</button>
        <label className="arya-flow-select">
          <span>Conversation</span>
          <select value={conversationId || ""} onChange={(event) => { clearReplay(); setDetails(null); setInteractionId(0); setConversationId(Number(event.target.value)) }}>
            {conversations.map((conversation) => (
              <option value={conversation.ID} key={conversation.ID}>
                #{conversation.ID} · {conversation.Title || "Untitled"}
              </option>
            ))}
          </select>
        </label>
        <label className="arya-flow-select">
          <span>Interaction</span>
          <select value={interactionId || ""} onChange={(event) => { clearReplay(); setInteractionId(Number(event.target.value)) }}>
            {(details?.interactives ?? []).map((interaction) => (
              <option value={interaction.ID} key={interaction.ID}>
                #{interaction.ID} · {interaction.Response_Status}
              </option>
            ))}
          </select>
        </label>
        <span className="arya-step-label">
          step {stepIndex < 0 ? 0 : stepIndex + 1} / {events.length}
        </span>
      </div>

      <div
        className={`arya-flow-canvas${pan ? " pan" : ""}`}
        onPointerDown={(event) => {
          if ((event.target as HTMLElement).closest(".arya-flow-node, .arya-flow-controls, #dbDrawer")) return
          setPan({ x: event.clientX, y: event.clientY })
        }}
        onPointerMove={(event) => {
          if (!pan) return
          setTransform((current) => ({
            ...current,
            x: current.x + event.clientX - pan.x,
            y: current.y + event.clientY - pan.y,
          }))
          setPan({ x: event.clientX, y: event.clientY })
        }}
        onPointerUp={() => setPan(null)}
        onPointerCancel={() => setPan(null)}
        onWheel={(event) => {
          event.preventDefault()
          const nextScale = Math.min(1.6, Math.max(0.2, transform.scale * (event.deltaY < 0 ? 1.1 : 0.9)))
          setTransform((current) => ({ ...current, scale: nextScale }))
        }}
      >
        <div
          ref={worldRef}
          className="arya-flow-world"
          style={{
            transform: `translate(${transform.x}px, ${transform.y}px) scale(${transform.scale})`,
          }}
        >
          <svg className="arya-flow-wires" width="5200" height="2400" aria-hidden="true">
            <defs>
              <marker id="arya-arrow-idle" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
                <path d="M0 1l9 4-9 4z" fill="#3b484f" />
              </marker>
              <marker id="arya-arrow-run" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
                <path d="M0 1l9 4-9 4z" fill="#f5a524" />
              </marker>
              <marker id="arya-arrow-done" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
                <path d="M0 1l9 4-9 4z" fill="#1e7a62" />
              </marker>
            </defs>
            {edgeDefs.map(([from, to, label], index) => {
              const a = positions[from]
              const b = positions[to]
              if (!a || !b) return null
              const ax = a.x + 300
              const ay = a.y + 24
              let bx = b.x
              let by = b.y + 24
              if (to === "brain") bx = b.x
              if (from === "specialist" && to === "brain") {
                bx = b.x + 150
                by = b.y + 48
              }
              const midX = (ax + bx) / 2
              const midY = (ay + by) / 2
              const status = edgeStatus(from, to)
              return (
                <g key={`edge-${index}`}>
                  <path
                    className={`arya-flow-edge ${status}`}
                    d={`M${ax},${ay} C${ax + 50},${ay} ${bx - 50},${by} ${bx},${by}`}
                    markerEnd={`url(#arya-arrow-${status === "running" ? "run" : status === "done" ? "done" : "idle"})`}
                  />
                  <text className="arya-flow-edge-label" x={midX} y={midY - 8}>{label}</text>
                </g>
              )
            })}
            {brainExpanded && internalEdges.map(([from, to], index) => {
              const a = internalNodes.find((node) => node.id === from)!
              const b = internalNodes.find((node) => node.id === to)!
              const bx = 1560 + 18 + b.x
              const by = 90 + 52 + b.y + 24
              const ax = 1560 + 18 + a.x + 220
              const ay = 90 + 52 + a.y + 24
              return (
                <g key={`internal-edge-${index}`}>
                  <path className="arya-flow-edge" d={`M${ax},${ay} C${ax + 40},${ay} ${bx - 40},${by} ${bx},${by}`} />
                </g>
              )
            })}
          </svg>

          {nodeDefs.map((node) => {
            const position = positions[node.id]
            const status = nodeStatus(node.id)
            const isBrain = node.id === "brain"
            return (
              <article
                key={node.id}
                className={`arya-flow-node${status === "running" ? " running" : ""}${status === "done" ? " done" : ""}${status === "crit" ? " crit" : ""}${isBrain && brainExpanded ? " brain-expanded" : ""}`}
                style={{ left: position.x, top: position.y, width: isBrain && brainExpanded ? 1680 : 300 }}
                onPointerDown={(event) => {
                  if ((event.target as HTMLElement).closest("button,select,textarea")) return
                  setDragNode({ id: node.id, x: event.clientX, y: event.clientY })
                  event.currentTarget.setPointerCapture(event.pointerId)
                }}
                onPointerMove={(event) => {
                  if (dragNode?.id === node.id) updateNodePosition(node.id, event.clientX, event.clientY)
                }}
                onPointerUp={() => setDragNode(null)}
                onPointerCancel={() => setDragNode(null)}
              >
                <i className="node-handle left" /><i className="node-handle right" /><i className="node-handle top" />
                <header className="arya-flow-node-header">
                  <div>
                    <b>{node.title}</b>
                    <small>{node.subtitle}</small>
                  </div>
                  <span className="arya-flow-dot" />
                </header>
                {isBrain && brainExpanded ? (
                  <div className="arya-brain-internal-frame">
                    {internalNodes.map((internal) => (
                      <article
                        key={internal.id}
                        className={`arya-flow-node arya-flow-node--internal${"critical" in internal && internal.critical ? " crit" : ""}`}
                        style={{ left: 18 + internal.x, top: 52 + internal.y, width: 220 }}
                      >
                        <header className="arya-flow-node-header">
                          <div><b>{internal.title}</b><small>{internal.subtitle}</small></div>
                          <span className="arya-flow-dot" />
                        </header>
                        <div className="arya-flow-section">
                          <label>live state</label>
                          <pre>{internal.id === "b_route" && selectedInteractive
                            ? pretty(selectedInteractive.iterations)
                            : internal.id === "b_http"
                              ? pretty(selectedInteractive?.iterations.flatMap((iteration) => iteration.api_calls) ?? [])
                              : internal.id === "b_decide"
                                ? pretty(selectedInteractive?.iterations.flatMap((iteration) => iteration.api_calls.map((call) => ({
                                    mode: call.Recovery_Mode,
                                    action: call.Recovery_Action,
                                  }))) ?? [])
                                : "waiting for selected interaction"}</pre>
                        </div>
                      </article>
                    ))}
                  </div>
                ) : (
                  <>
                    {node.id === "prompt" && (
                      <div className="arya-flow-section">
                        <label>message</label>
                        <pre>{promptText || "Select an interaction"}</pre>
                      </div>
                    )}
                    {node.id === "ctx" && (
                      <div className="arya-flow-section">
                        <label>messages <span>{currentInteractionLabel}</span></label>
                        <pre>{pretty(selectedInteractive?.iterations.flatMap((iteration) => iteration.api_calls) ?? [])}</pre>
                      </div>
                    )}
                    {node.id === "router" && (
                      <div className="arya-flow-section">
                        <label>scores vs profiles</label>
                        <pre>{pretty([...visibleEvents].reverse().find((event) => event.stage === "agent_router")?.candidates ?? [])}</pre>
                      </div>
                    )}
                    {node.id === "orch" && (
                      <div className="arya-flow-section">
                        <label>selected agents</label>
                        <pre>{pretty([...visibleEvents].reverse().find((event) => event.stage === "agent_router")?.selected_agents ?? [])}</pre>
                      </div>
                    )}
                    {node.id === "brain" && (
                      <>
                        <div className="arya-flow-section">
                          <label>payload</label>
                          <pre>{pretty([...visibleEvents].reverse().find((event) => event.stage === "brain_call")?.request ?? promptText)}</pre>
                        </div>
                        <div className="arya-flow-section">
                          <label>response</label>
                          <pre>{answerText || "—"}</pre>
                        </div>
                      </>
                    )}
                    {node.id === "callagent" && (
                      <div className="arya-flow-section"><label>handoff</label><pre>{pretty([...visibleEvents].reverse().find((event) => event.stage === "agent_call") ?? {})}</pre></div>
                    )}
                    {node.id === "toolrouter" && (
                      <div className="arya-flow-section"><label>ranked tools</label><pre>{pretty([...visibleEvents].reverse().find((event) => event.stage === "tool_router")?.ranked_tools ?? [])}</pre></div>
                    )}
                    {node.id === "specialist" && (
                      <div className="arya-flow-section"><label>agent + turns</label><pre>{pretty([...visibleEvents].reverse().find((event) => event.stage === "specialist") ?? {})}</pre></div>
                    )}
                    {node.id === "gateway" && (
                      <div className="arya-flow-section"><label>tool decisions</label><pre>{pretty(selectedInteractive?.execution_records ?? [])}</pre></div>
                    )}
                    {node.id === "perms" && (
                      <div className="arya-flow-section"><label>policy</label><pre>{pretty([...visibleEvents].reverse().filter((event) => event.stage?.startsWith("approval")).at(-1) ?? "ALLOW / ASK / DENY")}</pre></div>
                    )}
                    {node.id === "bb" && (
                      <div className="arya-flow-section"><label>shared state</label><pre>{pretty(selectedInteractive?.iterations ?? [])}</pre></div>
                    )}
                    {node.id === "result" && (
                      <div className="arya-flow-section"><label>final answer</label><pre>{answerText || "—"}</pre></div>
                    )}
                  </>
                )}
              </article>
            )
          })}
        </div>
      </div>

      {selectedInteractive && (
        <aside
          className="arya-chat-panel"
          style={{ bottom: dbOpen ? dbHeight + 18 : 18 }}
        >
          <div className="arya-chat-heading">User screen <span>{currentInteractionLabel}</span></div>
          <div className="arya-chat-log">
            {promptText && <article className="arya-chat-message user"><span>You</span>{promptText}</article>}
            {answerText && <article className="arya-chat-message assistant"><span>Arya</span>{answerText}</article>}
            {latestEvent?.error && <article className="arya-chat-message system">{latestEvent.error}</article>}
          </div>
        </aside>
      )}

      {dbOpen && (
        <aside id="dbDrawer" className="arya-db-drawer" style={{ height: dbHeight }}>
          <div
            className="arya-db-splitter"
            onPointerDown={(event) => {
              const startY = event.clientY
              const startHeight = dbHeight
              const onMove = (moveEvent: PointerEvent) => setDbHeight(Math.min(560, Math.max(180, startHeight + startY - moveEvent.clientY)))
              const onUp = () => {
                window.removeEventListener("pointermove", onMove)
                window.removeEventListener("pointerup", onUp)
              }
              window.addEventListener("pointermove", onMove)
              window.addEventListener("pointerup", onUp)
            }}
          />
          <header className="arya-db-header">
            <b>Database</b>
            <span>blue = read · green = insert · live tables + selected interaction logs</span>
            <button type="button" aria-label="Close database" onClick={() => setDbOpen(false)}>✕</button>
          </header>
          <div className="arya-db-body">
            {dbCardsWithLogs.map((card) => (
              <section className="arya-db-table" key={card.name}>
                <header><b>{card.name}</b><span>{card.rows.length} rows</span></header>
                <div className="arya-db-table-scroll">
                  <table>
                    <thead><tr>{card.cols.map((column) => <th key={column}>{column}</th>)}</tr></thead>
                    <tbody>
                      {card.rows.map((row, rowIndex) => (
                        <tr key={`${card.name}-${rowIndex}`}>
                          {row.map((value, columnIndex) => <td key={columnIndex}>{pretty(value)}</td>)}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            ))}
          </div>
        </aside>
      )}

      {error && <div className="arya-flow-error" role="alert">{error}</div>}
    </section>
  )
}
