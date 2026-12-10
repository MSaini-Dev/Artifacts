import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react"
import {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  MarkerType,
  Panel,
  Position,
  ReactFlow,
  useEdgesState,
  useNodesState,
  type Edge,
  type Node,
  type NodeProps,
  type NodeTypes,
} from "@xyflow/react"
import {
  Bot,
  Brain,
  Check,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  GitBranch,
  LoaderCircle,
  Pause,
  Play,
  Send,
  Sparkles,
} from "lucide-react"
import { apiRequest, jsonBody, type ChatMessage } from "@/shared/lib/api"
import "./MasterFlowPage.css"

type RunStatus = "ready" | "connecting" | "running" | "completed" | "failed"
type StageStatus = "idle" | "running" | "completed" | "failed" | "blocked"
type AgentScore = { id: string; name: string; similarity?: number }
type ToolScore = { name: string; similarity: number }
type FlowMessage = { sender: string; recipient: string; message: string; turn?: number }
type FlowEvent = {
  type?: string
  event_id?: string
  interaction_id?: number | null
  timestamp?: number
  stage?: string
  status?: string
  prompt?: string
  answer?: string
  error?: string
  threshold?: number
  fallback?: boolean
  selected_agents?: AgentScore[]
  candidates?: AgentScore[]
  ranked_tools?: ToolScore[]
  agent_id?: string
  request?: string
  result_status?: string
  summary?: string
  steps_used?: number
  top_k?: number
  tools?: string[]
  tool_name?: string
  provider?: string
  model?: string
  attempts?: number
  duration_ms?: number
  actor?: string
  turn?: number
  result_preview?: string
  sender?: string
  recipient?: string
  message?: string
}
type FlowNodeData = {
  title: string
  subtitle: string
  status: StageStatus
  details: string[]
  icon: typeof Send
  kind?: "io" | "route" | "agent"
  frame?: boolean
  messages?: FlowMessage[]
  scores?: { id: string; name: string; score: number; selected: boolean }[]
  scoreLimit?: number
  scoreThreshold?: number
}
type FlowNode = Node<FlowNodeData, "masterStage">
type MasterFlowPageProps = {
  conversationId: number | null
  messages: ChatMessage[]
  messagesLoading: boolean
  onConversationCreated: (conversationId: number) => void
  onRunCompleted: (conversationId: number) => void
}
type ChatResponse = {
  success: boolean
  response?: string | null
  error?: string
  duration_ms?: number
  conversation_id?: number
}
type InteractionEventsResponse = {
  interaction_id: number
  events: FlowEvent[]
}

const initialNodes: FlowNode[] = [
  { id: "prompt", type: "masterStage", position: { x: 40, y: 50 }, style: { width: 210 }, data: { title: "User prompt", subtitle: "Input to this live run", icon: Send, kind: "io", status: "idle", details: [] } },
  { id: "router", type: "masterStage", position: { x: 300, y: 50 }, style: { width: 240 }, data: { title: "Agent Router", subtitle: "Selected specialists", icon: GitBranch, kind: "route", status: "idle", details: [] } },
  { id: "arya", type: "masterStage", position: { x: 580, y: 50 }, style: { width: 300 }, data: { title: "Arya Coordinator", subtitle: "Plans, delegates, answers", icon: Sparkles, kind: "agent", status: "idle", details: [] } },
  { id: "call-agent", type: "masterStage", position: { x: 920, y: 50 }, style: { width: 210 }, data: { title: "call_agent", subtitle: "Specialist handoff", icon: Bot, kind: "agent", status: "idle", details: [] } },
  { id: "tool-router", type: "masterStage", position: { x: 1180, y: 50 }, style: { width: 240 }, data: { title: "Tool Router", subtitle: "Top tools for request", icon: GitBranch, kind: "route", status: "idle", details: [] } },
  { id: "specialist", type: "masterStage", position: { x: 1180, y: 300 }, style: { width: 280 }, data: { title: "Specialist", subtitle: "Isolated tool context", icon: Bot, kind: "agent", status: "idle", details: [] } },
  { id: "brain", type: "masterStage", position: { x: 920, y: 300 }, style: { width: 210 }, data: { title: "Brain / API", subtitle: "LLM API calls · request / response", icon: Brain, kind: "agent", status: "idle", details: [] } },
  { id: "final", type: "masterStage", position: { x: 580, y: 300 }, style: { width: 210 }, data: { title: "User screen", subtitle: "Final response", icon: Check, kind: "io", status: "idle", details: [] } },
  { id: "sandbox-frame", type: "masterStage", position: { x: 900, y: 14 }, zIndex: 0, draggable: false, selectable: false, style: { width: 560, height: 470 }, data: { title: "specialist sandbox · isolated context", subtitle: "", icon: Send, status: "idle", details: [], frame: true } },
]

const nodeTypes: NodeTypes = { masterStage: MasterStageNode }

const edgeSpecs: {
  id: string
  source: string
  target: string
  sourceHandle: string
  targetHandle: string
  stage: string
  label?: string
}[] = [
  { id: "prompt-router", source: "prompt", target: "router", sourceHandle: "right", targetHandle: "left", stage: "agent_router" },
  { id: "router-arya", source: "router", target: "arya", sourceHandle: "right", targetHandle: "left", stage: "arya_plan" },
  { id: "arya-brain", source: "arya", target: "brain", sourceHandle: "bottom", targetHandle: "top", stage: "arya_brain", label: "Arya ↔ Brain/API" },
  { id: "arya-call", source: "arya", target: "call-agent", sourceHandle: "right", targetHandle: "left", stage: "agent_call" },
  { id: "call-tools", source: "call-agent", target: "tool-router", sourceHandle: "right", targetHandle: "left", stage: "tool_router" },
  { id: "tools-specialist", source: "tool-router", target: "specialist", sourceHandle: "bottom", targetHandle: "top", stage: "specialist" },
  { id: "specialist-brain", source: "specialist", target: "brain", sourceHandle: "left", targetHandle: "right", stage: "specialist_brain", label: "Specialist → Brain/API" },
  { id: "specialist-report", source: "specialist", target: "arya", sourceHandle: "left", targetHandle: "bottom", stage: "specialist_report", label: "Specialist → Arya · direct result" },
  { id: "arya-final", source: "arya", target: "final", sourceHandle: "bottom", targetHandle: "top", stage: "final_answer" },
]

const nodeHandles: Record<string, { targets: Position[]; sources: Position[] }> = {
  prompt: { targets: [], sources: [Position.Right] },
  router: { targets: [Position.Left], sources: [Position.Right] },
  arya: { targets: [Position.Left, Position.Bottom], sources: [Position.Right, Position.Bottom] },
  "call-agent": { targets: [Position.Left], sources: [Position.Right] },
  "tool-router": { targets: [Position.Left], sources: [Position.Bottom] },
  specialist: { targets: [Position.Top], sources: [Position.Left] },
  brain: { targets: [Position.Top, Position.Right], sources: [] },
  final: { targets: [Position.Top], sources: [] },
}

function MasterStageNode({ id, data }: NodeProps<FlowNode>) {
  if (data.frame) {
    return <div className="master-flow__sandbox-frame"><span>{data.title}</span></div>
  }

  const Icon = data.icon

  return (
    <article className={`master-stage master-stage--${data.status}`}>
      {nodeHandles[id]?.targets.map((position) => (
        <Handle key={`target-${position}`} id={position} className="master-stage__handle" type="target" position={position} isConnectable={false} />
      ))}
      <header className="master-stage__header">
        <span className={`master-stage__icon master-stage__icon--${data.kind || "io"}`}><Icon aria-hidden="true" /></span>
        <span className="master-stage__heading">
          <strong>{data.title}</strong>
          <small>{data.subtitle}</small>
        </span>
        <span className="master-stage__dot" aria-label={data.status} />
      </header>
      <div className="master-stage__body">
        {data.details.map((detail, index) => (
          <div className="master-stage__detail" key={`${index}-${detail}`} title={detail}>{detail}</div>
        ))}
        {data.scores?.length ? data.scores.slice(0, data.scoreLimit ?? data.scores.length).map((score) => (
          <div className={`master-stage__score${score.selected ? " is-selected" : ""}`} key={score.id}>
            <span title={score.name}>{score.name}</span>
            <span className="master-stage__bar">
              <i style={{ width: `${Math.min(100, Math.max(0, score.score * 100))}%` }} />
              {data.scoreThreshold != null && <s style={{ left: `${data.scoreThreshold * 100}%` }} />}
            </span>
            <em>{score.score.toFixed(2)}</em>
          </div>
        )) : null}
        {data.messages?.map((message, index) => (
          <section className="master-stage__message" key={`${message.turn ?? 0}-${index}`}>
            <div><strong>{message.sender}</strong><span>said</span><em>→ ({message.recipient})</em></div>
            <p>{message.message}</p>
          </section>
        ))}
        {!data.details.length && !data.scores?.length && !data.messages?.length
          ? <span className="master-stage__waiting">Waiting for this step</span>
          : null}
      </div>
      {nodeHandles[id]?.sources.map((position) => (
        <Handle key={`source-${position}`} id={position} className="master-stage__handle" type="source" position={position} isConnectable={false} />
      ))}
    </article>
  )
}

function eventStatus(event: FlowEvent): StageStatus {
  if (event.status === "started" || event.status === "running") return "running"
  if (event.status === "completed" || event.status === "success") return "completed"
  if (event.status === "failed" || event.status === "error") return "failed"
  if (event.status === "blocked") return "blocked"
  return "idle"
}

function latestFor(events: FlowEvent[], stage: string, agentId?: string): FlowEvent | undefined {
  return [...events].reverse().find((event) =>
    event.stage === stage && (agentId === undefined || event.agent_id === agentId),
  )
}

function latestBrainCall(events: FlowEvent[]): FlowEvent | undefined {
  return [...events].reverse().find((event) => event.stage === "brain_call")
}

function latestFinalMessage(events: FlowEvent[]): FlowEvent | undefined {
  return [...events].reverse().find((event) =>
    event.stage === "arya_message" && event.recipient === "You",
  )
}

function latestCompletedFinalMessage(events: FlowEvent[]): FlowEvent | undefined {
  return [...events].reverse().find((event) =>
    event.stage === "arya_message" && event.recipient === "You" && event.status === "completed",
  )
}

function buildNodes(events: FlowEvent[], prompt: string, answer: string, runStatus: RunStatus, replaying: boolean): FlowNode[] {
  const routerEvent = latestFor(events, "agent_router")
  const selected = routerEvent?.selected_agents ?? []
  const candidates = routerEvent?.candidates ?? []
  const agentIds = new Set(selected.map((agent) => agent.id))
  const agentScores = candidates.map((agent) => ({
    id: agent.id,
    name: agent.name,
    score: agent.similarity ?? 0,
    selected: agentIds.has(agent.id),
  }))
  const agentCall = latestFor(events, "agent_call")
  const toolRouter = latestFor(events, "tool_router")
  const specialist = latestFor(events, "specialist")
  const toolEvents = events.filter((event) => event.stage === "tool")
  const latestTool = toolEvents.at(-1)
  const coordinatorBrainEvents = events.filter((event) =>
    event.stage === "brain_call" && (event.actor || "Arya") === "Arya",
  )
  const specialistBrainEvents = events.filter((event) =>
    event.stage === "brain_call" && (event.actor || "Arya") !== "Arya",
  )
  const latestBrain = latestBrainCall(events)
  const latestCoordinatorBrain = coordinatorBrainEvents.at(-1)
  const latestReport = latestFor(events, "specialist_report")
  const currentAgentId = specialist?.agent_id || agentCall?.agent_id
  const currentAgent = selected.find((agent) => agent.id === currentAgentId)?.name
    || candidates.find((agent) => agent.id === currentAgentId)?.name
    || currentAgentId
    || "specialist"
  const promptStatus: StageStatus = events.length || runStatus === "running" || runStatus === "completed"
    ? "completed"
    : "idle"
  const runEvent = latestFor(events, "run")
  const finalMessage = latestFinalMessage(events)
  const finalMessageCompleted = finalMessage?.status === "completed"
  const runStage: StageStatus = finalMessageCompleted || runEvent?.status === "completed"
    ? "completed"
    : runEvent?.status === "failed" || runStatus === "failed"
      ? "failed"
      : runEvent?.status === "started"
        || (!replaying && (runStatus === "running" || runStatus === "connecting"))
        || (replaying && events.length > 0)
        ? "running"
        : !replaying && runStatus === "completed"
          ? "completed"
          : "idle"
  const aryaStatus: StageStatus = finalMessageCompleted
    ? "completed"
    : runStatus === "failed"
      ? "failed"
      : coordinatorBrainEvents.length || latestReport || runStatus === "running"
        ? "running"
        : "idle"

  const dynamic: Record<string, Partial<FlowNodeData>> = {
    prompt: {
      status: promptStatus,
      details: prompt ? [prompt] : [],
    },
    router: {
      status: routerEvent ? eventStatus(routerEvent) : events.length ? "running" : "idle",
      details: routerEvent ? [
        `${candidates.length || selected.length} agents · threshold ${(routerEvent.threshold ?? 0).toFixed(2)} · ${selected.length} selected`,
        ...(routerEvent.fallback ? ["Fallback: all specialists available"] : []),
      ] : [],
      scores: agentScores,
      scoreThreshold: routerEvent?.threshold,
      scoreLimit: 12,
    },
    arya: {
      status: aryaStatus,
      details: [
        finalMessageCompleted
          ? "Final response ready"
          : latestReport
            ? "Specialist result received · writing final answer"
            : latestCoordinatorBrain
              ? `${latestCoordinatorBrain.provider || "Brain/API"} · planning · turn ${latestCoordinatorBrain.turn ?? 1}`
              : "Waiting for planning call",
      ].filter(Boolean),
      messages: events
        .filter((event) => (
          event.stage === "arya_message" && event.message
        ) || (
          event.stage === "specialist_report" && event.message
        ))
        .map((event) => ({
          sender: event.sender || (event.stage === "specialist_report" ? currentAgent : "Arya"),
          recipient: event.recipient || (event.stage === "specialist_report" ? "Arya" : "You"),
          message: event.message || "",
          turn: event.turn,
        }))
        .slice(-3),
    },
    "call-agent": {
      status: agentCall ? eventStatus(agentCall) : "idle",
      details: agentCall ? [
        `agent: ${currentAgent}`,
        agentCall.request || agentCall.error || agentCall.result_status || "",
      ].filter(Boolean) : [],
    },
    "tool-router": {
      status: toolRouter ? eventStatus(toolRouter) : "idle",
      details: toolRouter ? [
        `top-${toolRouter.top_k ?? 0} of ${toolRouter.ranked_tools?.length ?? toolRouter.tools?.length ?? 0} tools · ${toolRouter.tools?.length ?? 0} selected`,
      ] : [],
      scores: (toolRouter?.ranked_tools ?? []).map((tool, index) => ({
        id: tool.name,
        name: tool.name,
        score: tool.similarity,
        selected: index < (toolRouter?.top_k ?? 0),
      })),
      scoreLimit: 12,
    },
    specialist: {
      status: specialist ? eventStatus(latestFor(events, "specialist", currentAgentId) ?? specialist) : "idle",
      details: [
        latestTool ? `${latestTool.tool_name || "tool"} · ${latestTool.status}` : specialist ? `${specialist.steps_used ?? 0} tool steps` : "",
        latestTool?.result_preview || specialist?.summary || specialist?.error || "",
      ].filter(Boolean),
    },
    brain: {
      status: latestBrain ? eventStatus(latestBrain) : "idle",
      details: [
        latestBrain
          ? `${latestBrain.actor || "Arya"} · ${[latestBrain.provider, latestBrain.model].filter(Boolean).join(" · ") || "API call"}`
          : "Waiting for an LLM call",
        `${coordinatorBrainEvents.filter((event) => event.status === "started").length} coordinator · ${specialistBrainEvents.filter((event) => event.status === "started").length} specialist calls`,
        latestBrain?.duration_ms != null ? `${(latestBrain.duration_ms / 1000).toFixed(2)}s · ${latestBrain.attempts ?? 1} attempt(s)` : "",
      ].filter(Boolean),
    },
    final: {
      status: runStage,
      details: finalMessageCompleted
        ? [answer || finalMessage?.message || "Final response ready"]
        : events.length
          ? [runStatus === "failed" || runEvent?.status === "failed" ? "Run failed" : "Waiting for final response"]
          : [],
    },
  }

  return initialNodes.map((node) => ({
    ...node,
    zIndex: node.data.frame ? 0 : 2,
    data: { ...node.data, ...dynamic[node.id] },
  }))
}

function buildEdges(events: FlowEvent[], runStatus: RunStatus): Edge[] {
  return edgeSpecs.map((spec) => {
    let stageEvent: FlowEvent | undefined
    if (spec.stage === "arya_plan") {
      const coordinatorCalls = events.filter((event) =>
        event.stage === "brain_call" && (event.actor || "Arya") === "Arya",
      )
      stageEvent = coordinatorCalls.at(-1)
    } else if (spec.stage === "arya_brain") {
      const currentBrainCall = latestBrainCall(events)
      stageEvent = currentBrainCall && (currentBrainCall.actor || "Arya") === "Arya"
        ? currentBrainCall
        : undefined
    } else if (spec.stage === "specialist_brain") {
      const currentBrainCall = latestBrainCall(events)
      stageEvent = currentBrainCall && (currentBrainCall.actor || "Arya") !== "Arya"
        ? currentBrainCall
        : undefined
    } else if (spec.stage === "final_answer") {
      stageEvent = latestCompletedFinalMessage(events)
    } else {
      stageEvent = latestFor(events, spec.stage)
    }
    const status = stageEvent ? eventStatus(stageEvent) : "idle"
    const isRunning = status === "running" || (!stageEvent && runStatus === "running" && spec.id === "prompt-router")
    const isDone = status === "completed"
    const color = isRunning ? "#f5a524" : isDone ? "#1e7a62" : "#3b484f"
    const label = spec.id === "tools-specialist" && stageEvent?.status === "completed"
      ? `${stageEvent.tools?.length ?? 0} tools`
      : spec.label
    return {
      ...spec,
      zIndex: 1,
      type: "smoothstep",
      animated: isRunning,
      style: { stroke: color, strokeWidth: isRunning || isDone ? 2 : 1.5 },
      markerEnd: { type: MarkerType.ArrowClosed, color },
      label,
      labelStyle: { fill: "#6f7d85", fontSize: 10 },
      labelBgStyle: { fill: "#0c0f10", fillOpacity: 0.9 },
    }
  })
}

function describeEvent(event: FlowEvent): { title: string; detail: string } {
  const stageNames: Record<string, string> = {
    run: "Run",
    agent_router: "Agent Router",
    arya_message: "Arya message",
    agent_call: "Specialist handoff",
    tool_router: "Tool Router",
    specialist: "Specialist",
    specialist_report: "Specialist report",
    brain_call: "Model call",
    tool: event.tool_name || "Tool",
  }
  const title = `${stageNames[event.stage || ""] || event.stage || "Flow"} ${event.status || "updated"}`
  const detail = event.error
    || event.summary
    || event.result_preview
    || event.request
    || event.answer
    || event.message
    || (event.tools?.length ? event.tools.join(", ") : "")
    || (event.selected_agents?.length ? event.selected_agents.map((agent) => agent.name).join(", ") : "")
    || [event.provider, event.model].filter(Boolean).join(" · ")
    || ""
  return { title, detail }
}

function formatElapsed(milliseconds: number): string {
  return `${(milliseconds / 1000).toFixed(2)}s`
}

function messageInteractionId(message: ChatMessage): number | null {
  if (message.interactive_id != null) return message.interactive_id
  const match = String(message.id).match(/^[ua]_(\d+)$/)
  return match ? Number(match[1]) : null
}

function MasterFlowPage({
  conversationId,
  messages,
  messagesLoading,
  onConversationCreated,
  onRunCompleted,
}: MasterFlowPageProps) {
  const [prompt, setPrompt] = useState("")
  const [runStatus, setRunStatus] = useState<RunStatus>("ready")
  const [events, setEvents] = useState<FlowEvent[]>([])
  const [answer, setAnswer] = useState("")
  const [error, setError] = useState("")
  const [activityError, setActivityError] = useState("")
  const [elapsed, setElapsed] = useState(0)
  const [startedAt, setStartedAt] = useState<number | null>(null)
  const [selectedStep, setSelectedStep] = useState(-1)
  const [playing, setPlaying] = useState(false)
  const [activeTab, setActiveTab] = useState<"chat" | "events">("chat")
  const [selectedInteractionId, setSelectedInteractionId] = useState<number | null>(null)
  const [historyLoading, setHistoryLoading] = useState(false)
  const [nodes, setNodes, onNodesChange] = useNodesState(initialNodes)
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([])
  const socketRef = useRef<WebSocket | null>(null)
  const playTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const runningRef = useRef(false)

  const visibleEvents = useMemo(
    () => selectedStep < 0 ? events : events.slice(0, selectedStep + 1),
    [events, selectedStep],
  )
  const liveMetrics = useMemo(() => ({
    agents: latestFor(visibleEvents, "agent_router")?.selected_agents?.length ?? 0,
    tools: latestFor(visibleEvents, "tool_router")?.tools?.length ?? 0,
    calls: visibleEvents.filter((event) => event.stage === "brain_call" && event.status === "started").length,
  }), [visibleEvents])

  useEffect(() => {
    setNodes(buildNodes(visibleEvents, prompt, answer, runStatus, selectedStep >= 0))
    setEdges(buildEdges(visibleEvents, runStatus))
  }, [answer, prompt, runStatus, selectedStep, setEdges, setNodes, visibleEvents])

  useEffect(() => {
    if (runStatus !== "running" || startedAt === null) return
    const timer = window.setInterval(() => setElapsed(Date.now() - startedAt), 100)
    return () => window.clearInterval(timer)
  }, [runStatus, startedAt])

  useEffect(() => () => {
    socketRef.current?.close()
    if (playTimerRef.current) window.clearTimeout(playTimerRef.current)
  }, [])

  const appendEvent = useCallback((event: FlowEvent) => {
    if (event.type !== "orchestration_event") return
    setEvents((current) => {
      if (event.event_id && current.some((item) => item.event_id === event.event_id)) return current
      return [...current, event]
    })
  }, [])

  const connectActivity = useCallback((id: number, baseline: number) => new Promise<WebSocket>((resolve, reject) => {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:"
    const socket = new WebSocket(`${protocol}//${window.location.host}/ws/conversations/${id}/activity?after_interaction_id=${baseline}`)
    socketRef.current = socket
    const timeout = window.setTimeout(() => {
      socket.close()
      reject(new Error("Timed out connecting to live flow events. The request will still run."))
    }, 3500)
    socket.onopen = () => {
      window.clearTimeout(timeout)
      setActivityError("")
      resolve(socket)
    }
    socket.onmessage = (message) => {
      try {
        appendEvent(JSON.parse(message.data) as FlowEvent)
      } catch (parseError) {
        setActivityError(`Could not read a live flow event: ${parseError instanceof Error ? parseError.message : String(parseError)}`)
      }
    }
    socket.onerror = () => {
      window.clearTimeout(timeout)
      reject(new Error("Live flow events are unavailable. The request will still run."))
    }
    socket.onclose = () => {
      window.clearTimeout(timeout)
      if (runningRef.current) setActivityError("Live event connection closed; waiting for the run result.")
    }
  }), [appendEvent])

  const submitPrompt = useCallback(async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const message = prompt.trim()
    if (!message || runningRef.current) return

    runningRef.current = true
    setRunStatus("connecting")
    setEvents([])
    setAnswer("")
    setError("")
    setActivityError("")
    setElapsed(0)
    setSelectedStep(-1)
    setSelectedInteractionId(null)
    setHistoryLoading(false)
    const runStartedAt = Date.now()
    setStartedAt(runStartedAt)
    setPlaying(false)
    setActiveTab("chat")

    let activeId = conversationId
    let socket: WebSocket | null = null
    try {
      if (activeId === null) {
        const created = await apiRequest<{ id: number }>("/api/conversations", {
          method: "POST",
          body: jsonBody({ title: message.slice(0, 50) || "New Chat" }),
        })
        activeId = created.id
        onConversationCreated(activeId)
      }

      const baseline = messages.reduce((latest, item) => Math.max(latest, item.interactive_id || 0), 0)
      try {
        socket = await connectActivity(activeId, baseline)
      } catch (connectionError) {
        setActivityError(connectionError instanceof Error ? connectionError.message : String(connectionError))
      }

      setRunStatus("running")
      const result = await apiRequest<ChatResponse>("/api/chat", {
        method: "POST",
        body: jsonBody({
          message,
          mode: "agent",
          agent_id: "assistant",
          conversation_id: activeId,
        }),
      })
      if (!result.success) throw new Error(result.error || "The flow could not complete.")

      setAnswer(result.response || "")
      setRunStatus("completed")
      setElapsed(result.duration_ms ?? (Date.now() - runStartedAt))
      setSelectedInteractionId(baseline + 1)
      if (activeId !== null) onRunCompleted(result.conversation_id ?? activeId)
    } catch (runError) {
      setError(runError instanceof Error ? runError.message : String(runError))
      setRunStatus("failed")
    } finally {
      runningRef.current = false
      socket?.close()
      if (socketRef.current === socket) socketRef.current = null
    }
  }, [connectActivity, conversationId, messages, onConversationCreated, onRunCompleted, prompt])

  const showInteraction = useCallback(async (message: ChatMessage) => {
    const interactionId = messageInteractionId(message)
    if (interactionId == null || conversationId === null || runningRef.current) return

    const userMessage = messages.find(
      (item) => item.interactive_id === interactionId && item.role === "user",
    )
    const assistantMessage = messages.find(
      (item) => item.interactive_id === interactionId && item.role === "assistant",
    )
    setSelectedInteractionId(interactionId)
    const messagePrompt = userMessage?.content || (message.role === "user" ? message.content : "")
    if (messagePrompt) setPrompt(messagePrompt)
    setAnswer(assistantMessage?.content || "")
    setError("")
    setActivityError("")
    setElapsed(assistantMessage?.duration_ms ?? 0)
    setStartedAt(null)
    setSelectedStep(-1)
    setPlaying(false)
    setHistoryLoading(true)
    setRunStatus("connecting")
    try {
      const saved = await apiRequest<InteractionEventsResponse>(
        `/api/conversations/${conversationId}/interactions/${interactionId}/events`,
      )
      setEvents(saved.events)
      const savedPrompt = [...saved.events].reverse().find(
        (flowEvent) => flowEvent.stage === "run" && typeof flowEvent.prompt === "string",
      )?.prompt
      if (savedPrompt || messagePrompt) setPrompt(savedPrompt || messagePrompt)
      setRunStatus(saved.events.length ? "completed" : "ready")
      if (!saved.events.length) {
        setActivityError(
          "No flow event log was saved for this message. Only runs recorded after logging was enabled can be replayed.",
        )
      } else {
        const runCompleted = [...saved.events].reverse().find(
          (flowEvent) => flowEvent.stage === "run" && flowEvent.status === "completed",
        )
        if (runCompleted?.duration_ms != null) setElapsed(runCompleted.duration_ms)
      }
    } catch (historyError) {
      setEvents([])
      setRunStatus("failed")
      setError(historyError instanceof Error ? historyError.message : String(historyError))
    } finally {
      setHistoryLoading(false)
    }
  }, [conversationId, messages])

  const setStep = useCallback((step: number) => {
    setSelectedStep(step)
    setPlaying(false)
    if (playTimerRef.current) window.clearTimeout(playTimerRef.current)
  }, [])

  const stepCount = events.length
  const displayedStep = selectedStep < 0 ? stepCount : Math.min(selectedStep + 1, stepCount)

  const togglePlayback = useCallback(() => {
    if (playing) {
      setPlaying(false)
      if (playTimerRef.current) window.clearTimeout(playTimerRef.current)
      return
    }
    if (!stepCount) return
    setPlaying(true)
    const start = selectedStep < 0 || selectedStep >= stepCount - 1 ? 0 : selectedStep + 1
    setSelectedStep(start)
  }, [playing, selectedStep, stepCount])

  useEffect(() => {
    if (!playing) return
    playTimerRef.current = window.setTimeout(() => {
      if (selectedStep >= events.length - 1) {
        setPlaying(false)
        setSelectedStep(-1)
      } else {
        setSelectedStep((step) => step + 1)
      }
    }, 650)
    return () => {
      if (playTimerRef.current) window.clearTimeout(playTimerRef.current)
    }
  }, [events.length, playing, selectedStep])

  const visibleMessages = messages.filter((message) => message.status !== "Not_Final")
  const busy = runStatus === "connecting" || runStatus === "running"
  const statusLabel = historyLoading
    ? "Loading history"
    : selectedInteractionId !== null && runStatus === "completed"
      ? "Viewing past run"
      : runStatus === "ready" && selectedInteractionId !== null
        ? "No saved flow"
        : runStatus === "ready"
          ? "Ready"
          : runStatus[0].toUpperCase() + runStatus.slice(1)

  return (
    <section className="master-flow" aria-label="Master Flow live orchestration">
      <header className="master-flow__top">
        <div>
          <h1>Master Flow</h1>
          <p>Separate Brain/API calls — Coordinator first, Specialist later.</p>
        </div>
        <div className={`master-flow__status master-flow__status--${runStatus}`} role="status">
          {busy ? <LoaderCircle className="master-flow__spin" /> : runStatus === "failed" ? <CircleAlert /> : <i />}
          {statusLabel}
        </div>
      </header>

      <form className="master-flow__command" onSubmit={(event) => void submitPrompt(event)}>
        <span aria-hidden="true">›</span>
        <input
          aria-label="Prompt"
          placeholder="Ask Arya to do something..."
          value={prompt}
          onChange={(event) => setPrompt(event.target.value)}
          disabled={busy}
        />
        <button className="master-flow__run" type="submit" disabled={busy || !prompt.trim()}>
          {busy ? <LoaderCircle className="master-flow__spin" /> : <Play />}
          {busy ? "Running" : "Run flow"}
        </button>
      </form>

      <div className="master-flow__metrics">
        <div><strong>{formatElapsed(elapsed)}</strong><span>elapsed</span></div>
        <div><strong>{liveMetrics.agents}</strong><span>agents routed</span></div>
        <div><strong>{liveMetrics.tools}</strong><span>tools selected</span></div>
        <div><strong>{liveMetrics.calls}</strong><span>model calls</span></div>
        <div className="master-flow__steps" aria-label="Flow event playback controls">
          <button type="button" aria-label="Previous event" disabled={!stepCount} onClick={() => setStep(selectedStep < 0 ? Math.max(0, stepCount - 2) : Math.max(0, selectedStep - 1))}><ChevronLeft /></button>
          <span>Step {displayedStep} / {stepCount}</span>
          <button type="button" aria-label="Next event" disabled={!stepCount || selectedStep < 0} onClick={() => setStep(selectedStep >= stepCount - 2 ? -1 : selectedStep + 1)}><ChevronRight /></button>
          <button type="button" aria-label={playing ? "Pause playback" : "Play events"} disabled={!stepCount} onClick={togglePlayback}>{playing ? <Pause /> : <Play />}</button>
        </div>
        {conversationId !== null && <div className="master-flow__conversation">conversation #{conversationId}</div>}
      </div>
      <p className="master-flow__hint">
        {selectedStep >= 0 && events[selectedStep]
          ? `${selectedStep + 1}. ${describeEvent(events[selectedStep]).title}`
          : "Arya plans with Brain/API first; the Specialist makes independent calls and reports directly to Arya."}
      </p>

      <div className="master-flow__canvas">
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          fitView
          fitViewOptions={{ padding: 0.08, minZoom: 0.3, maxZoom: 1 }}
          minZoom={0.25}
          maxZoom={1.5}
          nodesConnectable={false}
          proOptions={{ hideAttribution: true }}
        >
          <Background variant={BackgroundVariant.Dots} gap={22} size={1} color="#263136" />
          <Controls showInteractive={false} />
          <Panel position="bottom-left" className="master-flow__canvas-hint">Drag nodes · pan canvas · scroll to zoom</Panel>
        </ReactFlow>
      </div>

      {(error || activityError) && (
        <div className={`master-flow__notice${error ? " master-flow__notice--error" : ""}`} role={error ? "alert" : "status"}>
          <CircleAlert />
          <span>{error || activityError}</span>
        </div>
      )}

      <section className="master-flow__bottom">
        <div className="master-flow__tabs" role="tablist" aria-label="Flow details">
          <button type="button" role="tab" aria-selected={activeTab === "chat"} className={activeTab === "chat" ? "is-active" : ""} onClick={() => setActiveTab("chat")}>
            Chat <span>{visibleMessages.length}</span>
          </button>
          <button type="button" role="tab" aria-selected={activeTab === "events"} className={activeTab === "events" ? "is-active" : ""} onClick={() => setActiveTab("events")}>
            Live events <span>{events.length}</span>
          </button>
        </div>
        {activeTab === "chat" ? (
          <div className="master-flow__chat" role="tabpanel" aria-live="polite">
            {messagesLoading ? <p className="master-flow__empty">Loading conversation…</p> : null}
            {!messagesLoading && visibleMessages.length === 0 && !busy && !answer && <p className="master-flow__empty">Your conversation will appear here.</p>}
            {visibleMessages.map((message) => {
              const interactionId = messageInteractionId(message)
              return (
              <button
                type="button"
                className={`master-flow__message master-flow__message--${message.role}${interactionId === selectedInteractionId ? " master-flow__message--selected" : ""}`}
                key={message.id}
                disabled={interactionId == null || busy || historyLoading}
                onClick={() => void showInteraction(message)}
                title={interactionId == null ? "This message has no interaction log" : "Show this interaction in the flow"}
              >
                <small>{message.role === "user" ? "You" : "Arya"}</small>
                <p>{message.content}</p>
              </button>
              )
            })}
            {busy && (
              <article className="master-flow__message master-flow__message--user"><small>You</small><p>{prompt}</p></article>
            )}
            {busy && (
              <article className="master-flow__message master-flow__message--arya"><small>Arya</small><p className="master-flow__typing"><i /><i /><i /></p></article>
            )}
            {!busy && answer && !visibleMessages.some((message) => message.role === "assistant" && message.content === answer) && (
              <article className="master-flow__message master-flow__message--arya"><small>Arya</small><p>{answer}</p></article>
            )}
          </div>
        ) : (
          <div className="master-flow__event-list" role="tabpanel" aria-live="polite">
            {events.length === 0 && <p className="master-flow__empty">Live orchestration events will appear here.</p>}
            {visibleEvents.map((flowEvent, index) => {
              const description = describeEvent(flowEvent)
              return (
                <article className="master-flow__event" key={flowEvent.event_id || `${flowEvent.stage}-${index}`}>
                  <i className={`master-flow__event-dot master-flow__event-dot--${flowEvent.status || "idle"}`} />
                  <div>
                    <strong>{description.title}</strong>
                    {description.detail && <p>{description.detail}</p>}
                    {flowEvent.duration_ms != null && <small>{formatElapsed(flowEvent.duration_ms)}</small>}
                  </div>
                </article>
              )
            })}
          </div>
        )}
      </section>
    </section>
  )
}

export default MasterFlowPage
