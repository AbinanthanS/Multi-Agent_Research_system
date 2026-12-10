import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BarChart3, Play } from "lucide-react";
import { useState } from "react";
import { Button } from "../components/ui/button";
import { EmptyState } from "../components/ui/EmptyState";
import { ErrorState } from "../components/ui/ErrorState";
import { LoadingSkeleton } from "../components/ui/LoadingSkeleton";
import { PageHeader } from "../components/ui/PageHeader";
import { useToast } from "../hooks/useToast";

interface EvalReport {
  id: string;
  experiment_id: string;
  name: string;
  dataset_version: string;
  model_name: string;
  prompt_version: string;
  variants: Array<Record<string, string | number>>;
  created_at: string;
}

const EXPERIMENTS = [
  { id: "E3", label: "E3 — Retrieval Comparison (BM25 vs Dense vs Hybrid vs Rerank)" },
  { id: "E1", label: "E1 — Single-Pass vs 9-Agent Workflow" },
  { id: "E2", label: "E2 — Linear vs Conditional LangGraph" },
  { id: "E4", label: "E4 — Evidence Verification & Citation Audit" },
  { id: "E5", label: "E5 — One-Pass vs Bounded Iterative Research" },
] as const;

export function EvaluationPage() {
  const [selectedExp, setSelectedExp] = useState<string>("E3");
  const queryClient = useQueryClient();
  const { toast } = useToast();

  const runsQuery = useQuery<EvalReport[]>({
    queryKey: ["evaluations-runs"],
    queryFn: async () => {
      const resp = await fetch("/api/v1/evaluations/runs", { credentials: "include" });
      if (!resp.ok) throw new Error("Unable to load evaluation runs");
      return resp.json();
    },
  });

  const runMutation = useMutation({
    mutationFn: async (experimentId: string) => {
      const resp = await fetch("/api/v1/evaluations/run", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ experiment_id: experimentId }),
      });
      if (!resp.ok) throw new Error("Benchmark execution failed");
      return resp.json() as Promise<EvalReport>;
    },
    onSuccess: (report) => {
      toast(`Completed ${report.experiment_id} benchmark.`, "success");
      void queryClient.invalidateQueries({ queryKey: ["evaluations-runs"] });
    },
    onError: (err) => {
      toast(err instanceof Error ? err.message : "Benchmark failed.", "error");
    },
  });

  const reports = runsQuery.data ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Benchmarking"
        title="Evaluation & Ablations"
        description="Execute reproducible E1–E5 experiments over curated ground-truth scientific cases and inspect real measured retrieval, citation, and latency metrics."
      />

      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-line bg-elevated/80 p-4">
        <select
          value={selectedExp}
          onChange={(e) => setSelectedExp(e.target.value)}
          aria-label="Select experiment"
          className="h-10 min-w-[280px] flex-1 rounded-lg border border-line bg-app px-3 text-sm text-fg"
        >
          {EXPERIMENTS.map((exp) => (
            <option key={exp.id} value={exp.id}>
              {exp.label}
            </option>
          ))}
        </select>
        <Button
          onClick={() => runMutation.mutate(selectedExp)}
          disabled={runMutation.isPending}
          className="gap-2"
        >
          <Play size={14} />
          {runMutation.isPending ? "Running benchmark…" : "Run experiment"}
        </Button>
      </div>

      {runsQuery.isLoading ? (
        <LoadingSkeleton rows={3} />
      ) : runsQuery.isError ? (
        <ErrorState
          message={runsQuery.error instanceof Error ? runsQuery.error.message : "Failed to load evaluations"}
          onRetry={() => void runsQuery.refetch()}
        />
      ) : reports.length === 0 ? (
        <EmptyState
          icon={BarChart3}
          title="No benchmark runs recorded yet"
          description="Select an experiment (E1–E5) above and click Run experiment to measure real retrieval and agent metrics."
        />
      ) : (
        <div className="space-y-4">
          {reports.map((rep) => (
            <section key={rep.id} className="specular-card rounded-xl bg-elevated/85 p-5">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-sm font-semibold text-fg">{rep.name}</h2>
                  <p className="font-mono text-[11px] text-fg-muted">
                    Dataset {rep.dataset_version} · Model {rep.model_name} · Prompt {rep.prompt_version}
                  </p>
                </div>
                <span className="rounded-md border border-accent/30 bg-accent/10 px-2 py-0.5 font-mono text-xs text-accent">
                  {rep.experiment_id}
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left font-mono text-xs">
                  <thead>
                    <tr className="border-b border-line text-fg-muted">
                      {rep.variants[0] &&
                        Object.keys(rep.variants[0]).map((col) => (
                          <th key={col} className="px-2 py-2 font-medium">
                            {col}
                          </th>
                        ))}
                    </tr>
                  </thead>
                  <tbody>
                    {rep.variants.map((row, idx) => (
                      <tr key={idx} className="border-b border-line/50 last:border-0">
                        {Object.values(row).map((val, cIdx) => (
                          <td key={cIdx} className="px-2 py-2 text-fg-secondary">
                            {String(val)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
