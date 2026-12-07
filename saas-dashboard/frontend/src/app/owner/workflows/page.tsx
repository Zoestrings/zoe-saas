"use client"

import { useEffect, useState } from "react"
import {
  Sparkles,
  Play,
  Loader2,
  CheckCircle2,
  AlertCircle,
  Zap,
  ShieldCheck,
  Coins,
} from "lucide-react"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { api, Project } from "@/lib/api"

interface WorkflowStepDef {
  id: string
  label: string
  credits: number
}

interface WorkflowTemplate {
  name: string
  title: string
  description: string
  input_label: string
  input_placeholder: string
  total_credits: number
  steps: WorkflowStepDef[]
}

const FALLBACK_WORKFLOWS: WorkflowTemplate[] = [
  {
    name: "full_token_research",
    title: "Full Token Research",
    description:
      "Autonomous 4-step due diligence: (1) On-chain contract scan, (2) Project OSINT & founder discovery, (3) X / Twitter sentiment analysis, and (4) Final synthesized investment risk brief.",
    input_label: "Contract Address (Solana CA)",
    input_placeholder: "e.g. So11111111111111111111111111111111111111112",
    total_credits: 45,
    steps: [
      { id: "scan_contract", label: "Scan Contract", credits: 15 },
      { id: "run_osint", label: "Run OSINT", credits: 10 },
      { id: "check_x_sentiment", label: "Check X Sentiment", credits: 10 },
      { id: "synthesize_report", label: "Synthesize Final Report", credits: 10 },
    ],
  },
  {
    name: "project_health_check",
    title: "Project Health Check",
    description:
      "Autonomous 4-step ecosystem check: (1) Check Liquidity & market depth, (2) Check Top Holders concentration, (3) Check Recent News & catalysts, and (4) Synthesize health summary.",
    input_label: "Token Name or Contract Address",
    input_placeholder: "e.g. SOL or DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
    total_credits: 30,
    steps: [
      { id: "check_liquidity", label: "Check Liquidity", credits: 10 },
      { id: "check_top_holders", label: "Check Top Holders", credits: 10 },
      { id: "check_recent_news", label: "Check Recent News", credits: 10 },
      { id: "synthesize_health", label: "Synthesize Health Report", credits: 0 },
    ],
  },
]

export default function OwnerWorkflowsPage() {
  const [workflows, setWorkflows] = useState<WorkflowTemplate[]>(FALLBACK_WORKFLOWS)
  const [projects, setProjects] = useState<Project[]>([])
  const [selectedWorkflow, setSelectedWorkflow] = useState<string>("full_token_research")
  const [projectId, setProjectId] = useState<string>("")
  const [inputData, setInputData] = useState<string>("")
  const [running, setRunning] = useState(false)
  const [progress, setProgress] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<any | null>(null)

  useEffect(() => {
    api.getWorkflowTemplates()
      .then((list) => {
        if (Array.isArray(list) && list.length > 0) setWorkflows(list)
      })
      .catch(() => {})

    api.getProjects()
      .then((projList) => {
        if (Array.isArray(projList) && projList.length > 0) {
          setProjects(projList)
          setProjectId(projList[0].id)
        }
      })
      .catch(() => {})
  }, [])

  useEffect(() => {
    if (!running) return
    setProgress(15)
    const timer = setInterval(() => {
      setProgress((prev) => (prev < 90 ? prev + 12 : prev))
    }, 900)
    return () => clearInterval(timer)
  }, [running])

  const activeTemplate =
    workflows.find((w) => w.name === selectedWorkflow) || workflows[0]

  const handleRun = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!inputData.trim()) return
    setRunning(true)
    setError(null)
    setResult(null)

    try {
      const res = await api.executeWorkflow(selectedWorkflow, inputData.trim(), projectId)
      setProgress(100)
      setResult(res)
    } catch (err: any) {
      setProgress(0)
      setError(err?.message || "Workflow execution failed.")
    } finally {
      setRunning(false)
    }
  }

  return (
    <div className="space-y-8">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-[#00ff66]/10 border border-[#00ff66]/30 text-[#00ff66] text-xs font-semibold mb-2">
            <Sparkles className="h-3.5 w-3.5" />
            <span>Autonomous AI Workflow Agents</span>
          </div>
          <h1 className="text-2xl md:text-3xl font-bold text-white tracking-tight">
            Workflow Agents
          </h1>
          <p className="text-sm text-neutral-400 mt-1">
            Chain multiple Zoe intelligence tools into a single autonomous execution plan with atomic credit protection.
          </p>
        </div>
      </div>

      {/* Available Workflows */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {workflows.map((wf) => {
          const isSelected = wf.name === selectedWorkflow
          return (
            <Card
              key={wf.name}
              onClick={() => setSelectedWorkflow(wf.name)}
              className={`cursor-pointer transition-all bg-[#121212] border ${
                isSelected
                  ? "border-[#00ff66] shadow-[0_0_24px_rgba(0,255,102,0.12)]"
                  : "border-neutral-800 hover:border-neutral-700"
              }`}
            >
              <CardHeader className="pb-3">
                <div className="flex items-center justify-between gap-2">
                  <CardTitle className="text-base font-bold text-white flex items-center gap-2">
                    <Zap className="h-4 w-4 text-[#00ff66]" />
                    <span>{wf.title}</span>
                  </CardTitle>
                  <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-[#00ff66]/10 text-[#00ff66] border border-[#00ff66]/30 text-xs font-bold">
                    <Coins className="h-3 w-3" />
                    {wf.total_credits} Credits
                  </span>
                </div>
                <CardDescription className="text-xs text-neutral-400 pt-1">
                  {wf.description}
                </CardDescription>
              </CardHeader>
              <CardContent className="pt-0">
                <div className="flex flex-wrap gap-1.5">
                  {wf.steps.map((s, idx) => (
                    <span
                      key={s.id}
                      className="text-[11px] px-2 py-0.5 rounded-md bg-neutral-900 border border-neutral-800 text-neutral-300"
                    >
                      {idx + 1}. {s.label} ({s.credits}c)
                    </span>
                  ))}
                </div>
              </CardContent>
            </Card>
          )
        })}
      </div>

      {/* Execution Form */}
      <Card className="bg-[#121212] border-neutral-800">
        <CardHeader>
          <CardTitle className="text-lg font-bold text-white">Run Autonomous Workflow</CardTitle>
          <CardDescription className="text-xs text-neutral-400">
            Credits are deducted atomically per step and automatically refunded if any step fails.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleRun} className="space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="space-y-1.5">
                <Label htmlFor="workflow-select" className="text-xs text-neutral-300">
                  Select Workflow
                </Label>
                <select
                  id="workflow-select"
                  value={selectedWorkflow}
                  onChange={(e) => setSelectedWorkflow(e.target.value)}
                  className="w-full h-10 px-3 rounded-lg bg-[#0a0a0a] border border-neutral-800 text-white text-sm focus:outline-none focus:border-[#00ff66]"
                >
                  {workflows.map((wf) => (
                    <option key={wf.name} value={wf.name}>
                      {wf.title} ({wf.total_credits} Credits)
                    </option>
                  ))}
                </select>
              </div>

              {projects.length > 0 && (
                <div className="space-y-1.5">
                  <Label htmlFor="project-select" className="text-xs text-neutral-300">
                    Project Context (Optional)
                  </Label>
                  <select
                    id="project-select"
                    value={projectId}
                    onChange={(e) => setProjectId(e.target.value)}
                    className="w-full h-10 px-3 rounded-lg bg-[#0a0a0a] border border-neutral-800 text-white text-sm focus:outline-none focus:border-[#00ff66]"
                  >
                    {projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="input-data" className="text-xs text-neutral-300">
                Input Data (CA or Token Name)
              </Label>
              <Input
                id="input-data"
                value={inputData}
                onChange={(e) => setInputData(e.target.value)}
                placeholder={activeTemplate?.input_placeholder || "Enter contract address or token name"}
                required
                className="bg-[#0a0a0a] border-neutral-800 text-white placeholder:text-neutral-600 h-11"
              />
            </div>

            {running && (
              <div className="space-y-2 pt-1">
                <div className="flex items-center justify-between text-xs text-[#00ff66]">
                  <span className="flex items-center gap-2">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    Executing {activeTemplate?.title} steps...
                  </span>
                  <span>{progress}%</span>
                </div>
                <div className="w-full h-2 bg-neutral-900 rounded-full overflow-hidden border border-neutral-800">
                  <div
                    className="h-full bg-[#00ff66] transition-all duration-500"
                    style={{ width: `${progress}%` }}
                  />
                </div>
              </div>
            )}

            {error && (
              <div className="flex items-start gap-2.5 p-3 rounded-xl bg-rose-950/40 border border-rose-800/60 text-rose-300 text-xs">
                <AlertCircle className="h-4 w-4 flex-shrink-0 mt-0.5 text-rose-400" />
                <span>{error}</span>
              </div>
            )}

            <Button
              type="submit"
              disabled={running || !inputData.trim()}
              className="bg-[#00ff66] hover:bg-[#00e65c] text-black font-bold px-6 h-10 rounded-full cursor-pointer"
            >
              {running ? (
                <>
                  <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                  Running Workflow...
                </>
              ) : (
                <>
                  <Play className="h-4 w-4 mr-2" />
                  Run Workflow ({activeTemplate?.total_credits ?? 45} Credits)
                </>
              )}
            </Button>
          </form>
        </CardContent>
      </Card>

      {/* Execution Result */}
      {result && (
        <Card className="bg-[#121212] border-[#00ff66]/40">
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle className="text-lg font-bold text-white flex items-center gap-2">
                <CheckCircle2 className="h-5 w-5 text-[#00ff66]" />
                <span>Workflow Report — {result.title || result.workflow_name}</span>
              </CardTitle>
              <span className="inline-flex items-center gap-1.5 text-xs text-neutral-300 bg-neutral-900 px-3 py-1 rounded-full border border-neutral-800">
                <ShieldCheck className="h-3.5 w-3.5 text-[#00ff66]" />
                Charged: {result.credits_charged} Credits
              </span>
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            {Array.isArray(result.steps) && (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
                {result.steps.map((s: any) => (
                  <div
                    key={s.id}
                    className="p-3 rounded-xl bg-neutral-900/80 border border-neutral-800 text-xs"
                  >
                    <div className="font-semibold text-white">{s.label}</div>
                    <div className="text-[#00ff66] mt-1">
                      {s.status} ({s.credits_charged}c)
                    </div>
                  </div>
                ))}
              </div>
            )}
            <pre className="whitespace-pre-wrap text-xs md:text-sm text-neutral-200 bg-[#0a0a0a] border border-neutral-800 rounded-xl p-4 leading-relaxed font-sans">
              {result.report}
            </pre>
          </CardContent>
        </Card>
      )}
    </div>
  )
}
