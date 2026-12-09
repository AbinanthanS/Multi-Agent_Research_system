import { AlertTriangle, Check, Circle, Loader2, SkipForward, X } from "lucide-react";
import { cn } from "../../lib/cn";
import type { AgentExecutionRecord, ResearchRunStatus, UsageSummary } from "../../types/domain";

const AGENT_PIPELINE = [
  {
    id: "research_director",
    title: "Research Director",
    description: "Scope objective, budgets & termination gates.",
  },
  {
    id: "research_planner",
    title: "Research Planner",
    description: "Decompose into investigative sub-questions.",
  },
  {
    id: "literature_discovery",
    title: "Literature Discovery",
    description: "Search arXiv, Semantic Scholar & OpenAlex.",
  },
  {
    id: "document_intelligence",
    title: "Document Intelligence",
    description: "Extract PDFs, methods, metrics & limitations.",
  },
  {
    id: "evidence_retrieval",
    title: "Evidence Retrieval",
    description: "Hybrid RAG (BM25 + Dense + RRF + Rerank).",
  },
  {
    id: "scientific_reasoning",
    title: "Scientific Reasoning",
    description: "Extract atomic claims & hypotheses.",
  },
  {
    id: "evidence_verification",
    title: "Evidence Verification",
    description: "Verify claims against source passages.",
  },
  {
    id: "gap_analyst",
    title: "Research Gap Analyst",
    description: "Detect contradictions & coverage gaps.",
  },
  {
    id: "reviewer_synthesizer",
    title: "Reviewer & Synthesizer",
    description: "Audit citations & synthesize report.",
  },
] as const;

type StageVisual = "pending" | "running" | "completed" | "failed" | "skipped";

function resolveAgentRecord(
  agentId: string,
  executions: AgentExecutionRecord[],
): AgentExecutionRecord | undefined {
  const matches = executions.filter((e) => e.agent_name === agentId);
  return matches.length > 0 ? matches[matches.length - 1] : undefined;
}

function resolveVisual(
  rec: AgentExecutionRecord | undefined,
  runStatus: ResearchRunStatus | undefined,
  executing: boolean,
): StageVisual {
  if (rec) return rec.status;
  if (runStatus === "failed") return "failed";
  if (runStatus === "completed") return "completed";
  if (executing || runStatus === "running") return "pending";
  return "pending";
}

export function PipelineStepper({
  runStatus,
  executing,
  executions = [],
  iteration = 0,
  maxIterations = 2,
  usage,
}: {
  runStatus?: ResearchRunStatus;
  executing?: boolean;
  executions?: AgentExecutionRecord[];
  iteration?: number;
  maxIterations?: number;
  usage?: UsageSummary;
}) {
  const isRunning = Boolean(executing || runStatus === "running");

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="text-xs font-medium text-fg">
            9-Agent Autonomous Research Pipeline
          </p>
          <p className="text-[11px] text-fg-muted">
            Persisted agent execution telemetry · Iteration {iteration + 1} of {maxIterations}
          </p>
        </div>
        <div className="flex items-center gap-3">
          {usage && usage.requests > 0 ? (
            <span className="rounded-md border border-line bg-surface/70 px-2.5 py-1 font-mono text-[11px] text-fg-secondary">
              {usage.requests} Gemini calls · {usage.total_tokens.toLocaleString()} tokens
            </span>
          ) : null}
          {isRunning && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-accent/30 bg-accent/10 px-2.5 py-0.5 text-[11px] font-medium text-accent">
              <span className="relative flex h-2 w-2">
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-accent opacity-75" />
                <span className="relative inline-flex h-2 w-2 rounded-full bg-accent" />
              </span>
              Orchestrating agents…
            </span>
          )}
        </div>
      </div>

      <ol className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
        {AGENT_PIPELINE.map((stage, index) => {
          const rec = resolveAgentRecord(stage.id, executions);
          const visual = resolveVisual(rec, runStatus, Boolean(executing));

          return (
            <li
              key={stage.id}
              className={cn(
                "rounded-xl border p-3.5 transition-all duration-200",
                visual === "completed" && "border-success/30 bg-success/5",
                visual === "failed" && "border-error/30 bg-error/5",
                visual === "running" && "border-accent/40 bg-accent/5 ring-1 ring-accent/30",
                visual === "skipped" && "border-warning/30 bg-warning/5",
                visual === "pending" && "border-line bg-elevated/70",
              )}
            >
              <div className="mb-1.5 flex items-center justify-between">
                <span className="font-mono text-[10px] font-medium text-fg-muted">
                  0{index + 1} · {rec ? `${Math.round(rec.duration_ms)}ms` : visual}
                </span>
                <StageIcon visual={visual} />
              </div>
              <p className="text-xs font-medium text-fg">{stage.title}</p>
              <p className="mt-1 text-[11px] leading-relaxed text-fg-muted">
                {rec?.error ? (
                  <span className="text-error">{rec.error}</span>
                ) : rec?.summary ? (
                  rec.summary
                ) : (
                  stage.description
                )}
              </p>
              {rec && (rec.tokens_in > 0 || rec.tokens_out > 0 || rec.prompt_version) ? (
                <div className="mt-2 flex flex-wrap gap-2 font-mono text-[10px] text-fg-muted">
                  {rec.prompt_version ? <span>{rec.prompt_version}</span> : null}
                  {rec.tokens_in + rec.tokens_out > 0 ? (
                    <span>{rec.tokens_in + rec.tokens_out} tok</span>
                  ) : null}
                </div>
              ) : null}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function StageIcon({ visual }: { visual: StageVisual }) {
  if (visual === "completed") return <Check size={14} className="text-success" />;
  if (visual === "failed") return <X size={14} className="text-error" />;
  if (visual === "skipped") return <SkipForward size={14} className="text-warning" />;
  if (visual === "running") {
    return <Loader2 size={14} className="animate-spin text-accent" />;
  }
  return <Circle size={14} className="text-fg-muted/60" />;
}

export { AlertTriangle };
