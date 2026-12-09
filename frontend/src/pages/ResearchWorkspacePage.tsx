import { BookOpen, Copy, FileText, Play, RefreshCw, Search, ShieldCheck, Square, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { ApiClientError } from "../api/client";
import { EvidenceCard } from "../components/research/EvidenceCard";
import { EvidenceDrawer } from "../components/research/EvidenceDrawer";
import { PaperCard } from "../components/research/PaperCard";
import { PipelineStepper } from "../components/research/PipelineStepper";
import { ReportReader } from "../components/research/ReportReader";
import { Button } from "../components/ui/button";
import { ConfirmationDialog } from "../components/ui/ConfirmationDialog";
import { EmptyState } from "../components/ui/EmptyState";
import { ErrorState } from "../components/ui/ErrorState";
import { LoadingSkeleton } from "../components/ui/LoadingSkeleton";
import { SearchInput } from "../components/ui/SearchInput";
import { StatusBadge } from "../components/ui/StatusBadge";
import {
  useCancelRun,
  useClaims,
  useDeleteRun,
  useDiscoverPapers,
  useExecuteRun,
  useGaps,
  usePapers,
  useReport,
  useResearchRun,
  useRunExecutionStatus,
  useStartBackgroundRun,
} from "../hooks/useResearch";
import { useToast } from "../hooks/useToast";
import { formatDateTime, formatDuration } from "../lib/format";
import type { EvidencePassage, PaperDiscoveryResult, ResearchPaper } from "../types/domain";

const TABS = [
  { id: "overview", label: "Agent Monitor" },
  { id: "literature", label: "Literature" },
  { id: "claims", label: "Claims & Evidence" },
  { id: "report", label: "Research Report" },
] as const;

type TabId = (typeof TABS)[number]["id"];

export function ResearchWorkspacePage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const tab = (TABS.some((t) => t.id === params.get("tab")) ? params.get("tab") : "overview") as TabId;
  const runQuery = useResearchRun(id);
  const execStatusQuery = useRunExecutionStatus(id, Boolean(id));
  const papersQuery = usePapers(id);
  const claimsQuery = useClaims(id, tab === "claims");
  const gapsQuery = useGaps(id, tab === "claims");
  const reportQuery = useReport(id, tab === "report");
  const discover = useDiscoverPapers(id ?? "");
  const startBg = useStartBackgroundRun(id ?? "");
  const cancelBg = useCancelRun(id ?? "");
  const execute = useExecuteRun(id ?? "");
  const deleteRun = useDeleteRun();
  const { toast } = useToast();
  const [confirmExecute, setConfirmExecute] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [evidence, setEvidence] = useState<EvidencePassage | null>(null);
  const [paperQuery, setPaperQuery] = useState("");
  const [yearFilter, setYearFilter] = useState("");
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null);

  const run = runQuery.data;
  const bgStatus = execStatusQuery.data;
  const activeStatus =
    bgStatus && bgStatus.status !== "not_found" ? bgStatus.status : run?.status;

  const papers = useMemo(() => {
    if (discover.data?.papers?.length) return discover.data.papers;
    if (bgStatus?.result?.papers?.length) return bgStatus.result.papers;
    return papersQuery.data?.papers ?? [];
  }, [discover.data?.papers, bgStatus?.result?.papers, papersQuery.data?.papers]);

  const claims = useMemo(() => {
    if (bgStatus?.result?.claims?.length) return bgStatus.result.claims;
    return claimsQuery.data?.claims ?? [];
  }, [bgStatus?.result?.claims, claimsQuery.data?.claims]);

  const gaps = useMemo(() => {
    if (bgStatus?.result?.gaps?.length) return bgStatus.result.gaps;
    return gapsQuery.data ?? [];
  }, [bgStatus?.result?.gaps, gapsQuery.data]);

  const reportVersions = useMemo(() => {
    if (reportQuery.data?.versions?.length) return reportQuery.data.versions;
    if (bgStatus?.result?.report) return [bgStatus.result.report];
    if (reportQuery.data?.report) return [reportQuery.data.report];
    return [];
  }, [reportQuery.data, bgStatus?.result?.report]);

  const activeReport = useMemo(() => {
    if (!reportVersions.length) return null;
    if (selectedVersion !== null) {
      return reportVersions.find((r) => r.version === selectedVersion) ?? reportVersions[0];
    }
    return reportVersions[0];
  }, [reportVersions, selectedVersion]);

  const duration = formatDuration(
    bgStatus?.started_at ?? run?.started_at,
    bgStatus?.completed_at ?? run?.completed_at,
  );
  const canDiscover = run && activeStatus !== "running" && activeStatus !== "completed";
  const canExecute =
    run &&
    activeStatus !== "running" &&
    activeStatus !== "completed" &&
    !discover.isPending;

  const filteredPapers = useMemo(() => {
    const q = paperQuery.toLowerCase();
    return papers.filter((paper) => {
      const yearOk = !yearFilter || String(paper.published_year ?? "") === yearFilter;
      const text = `${paper.title} ${paper.abstract ?? ""}`.toLowerCase();
      return yearOk && (!q || text.includes(q));
    });
  }, [papers, paperQuery, yearFilter]);

  const years = [...new Set(papers.map((p) => p.published_year).filter(Boolean))].sort();

  function setTab(next: TabId) {
    setParams({ tab: next });
  }

  async function onDiscover() {
    if (!run || discover.isPending) return;
    try {
      const result = await discover.mutateAsync({
        query: run.question,
        domain: run.filters?.domain,
        yearFrom: run.filters?.yearFrom,
        yearTo: run.filters?.yearTo,
        maxPapers: run.filters?.maxPapers ?? 20,
      });
      const failed = Object.values(result.providers).some(
        (provider) => provider && provider.status === "failed",
      );
      toast(
        failed
          ? "Discovery finished with provider warnings. Check the literature tab."
          : `Discovered ${result.discoveredCount} deduplicated papers.`,
        failed ? "warning" : "success",
      );
      setTab("literature");
    } catch (error) {
      toast(error instanceof ApiClientError ? error.message : "Discovery failed.", "error");
    }
  }

  async function onExecute() {
    if (!run || execute.isPending || startBg.isPending) return;
    try {
      await startBg.mutateAsync({
        question: run.question,
        papers,
        filters: (run.filters ?? {}) as Record<string, unknown>,
        maxIterations: run.filters?.maxIterations ?? 2,
      });
      toast("Multi-agent workflow started. Tracking real-time agent execution.", "success");
      setConfirmExecute(false);
      setTab("overview");
    } catch (error) {
      toast(error instanceof ApiClientError ? error.message : "Execution failed.", "error");
      setConfirmExecute(false);
    }
  }

  if (runQuery.isLoading) return <LoadingSkeleton rows={5} />;
  if (runQuery.isError) {
    return (
      <ErrorState
        title="Research run unavailable"
        message={runQuery.error instanceof Error ? runQuery.error.message : "Invalid or missing run."}
        onRetry={() => void runQuery.refetch()}
      />
    );
  }
  if (!run) return <ErrorState title="Not found" message="This research run does not exist." />;

  return (
    <div>
      <Link to="/" className="mb-4 inline-block text-sm text-fg-muted hover:text-fg">
        ← Overview
      </Link>
      <header className="specular-card mb-6 rounded-2xl bg-elevated/85 p-6 backdrop-blur-sm">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <h1 className="max-w-3xl text-xl leading-snug font-semibold tracking-tight text-fg">
            {run.question}
          </h1>
          <StatusBadge status={activeStatus ?? "pending"} />
        </div>
        <div className="mt-5 grid gap-4 text-sm sm:grid-cols-2 lg:grid-cols-4">
          <Meta
            label="Run ID"
            value={run.id}
            mono
            copyable
            onCopy={() => {
              void navigator.clipboard.writeText(run.id);
              toast("Run ID copied.", "success");
            }}
          />
          <Meta label="Created" value={formatDateTime(run.created_at)} />
          <Meta label="Completed" value={formatDateTime(bgStatus?.completed_at ?? run.completed_at)} />
          <Meta
            label="Scope"
            value={`${run.filters?.maxPapers ?? 20} papers${run.filters?.domain ? ` · ${run.filters.domain}` : ""}`}
          />
        </div>
        {duration ? <p className="mt-3 font-mono text-xs text-fg-muted">Duration {duration}</p> : null}
        {run.error_message || (bgStatus?.errors && bgStatus.errors.length > 0) ? (
          <p className="mt-3 text-sm text-error">
            {run.error_message || bgStatus?.errors[0]}
          </p>
        ) : null}
        <div className="mt-5 flex flex-wrap gap-2">
          {canDiscover ? (
            <Button
              variant="outline"
              size="sm"
              onClick={() => void onDiscover()}
              disabled={discover.isPending || execute.isPending}
              className="gap-2"
            >
              <Search size={14} />
              {discover.isPending ? "Discovering papers…" : "Discover papers"}
            </Button>
          ) : null}
          {canExecute ? (
            <Button
              variant="default"
              size="sm"
              onClick={() => setConfirmExecute(true)}
              disabled={execute.isPending || startBg.isPending}
              className="gap-2 shadow-sm"
            >
              <Play size={14} />
              {activeStatus === "failed" ? "Retry 9-agent workflow" : "Start 9-agent workflow"}
            </Button>
          ) : null}
          {activeStatus === "running" ? (
            <Button
              variant="destructive"
              size="sm"
              onClick={() => void cancelBg.mutateAsync()}
              disabled={cancelBg.isPending}
              className="gap-2"
            >
              <Square size={14} />
              {cancelBg.isPending ? "Cancelling…" : "Cancel run"}
            </Button>
          ) : null}
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              void runQuery.refetch();
              void execStatusQuery.refetch();
            }}
            className="gap-2"
          >
            <RefreshCw size={14} />
            Refresh
          </Button>
          <Button
            variant="destructive"
            size="sm"
            onClick={() => setConfirmDelete(true)}
            disabled={activeStatus === "running"}
            className="gap-2"
          >
            <Trash2 size={14} />
            Delete run
          </Button>
        </div>
      </header>

      <div className="mb-6 flex gap-1 overflow-x-auto rounded-xl border border-line bg-elevated/70 p-1 backdrop-blur-sm">
        {TABS.map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => setTab(item.id)}
            className={`shrink-0 rounded-lg px-3.5 py-1.5 text-sm font-medium transition-all duration-150 ${tab === item.id ? "bg-surface text-fg shadow-sm" : "text-fg-secondary hover:bg-surface/50 hover:text-fg"}`}
          >
            {item.label}
          </button>
        ))}
      </div>

      {tab === "overview" ? (
        <div className="space-y-6">
          <PipelineStepper
            runStatus={activeStatus}
            executing={startBg.isPending || execute.isPending}
            executions={bgStatus?.agent_executions ?? []}
            iteration={bgStatus?.iteration ?? 0}
            maxIterations={bgStatus?.max_iterations ?? run.filters?.maxIterations ?? 2}
            usage={bgStatus?.usage}
          />
          {bgStatus?.workflow_events?.length ? (
            <div className="rounded-xl border border-line bg-elevated/70 p-4">
              <p className="mb-2 text-xs font-medium text-fg">Workflow Event Log</p>
              <ul className="max-h-48 space-y-1.5 overflow-y-auto font-mono text-[11px] text-fg-secondary">
                {bgStatus.workflow_events.map((ev, idx) => (
                  <li key={`${ev.timestamp}-${idx}`} className="flex gap-2">
                    <span className="text-fg-muted">[{ev.agent_name}]</span>
                    <span>{ev.message}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {discover.data ? <DiscoverySummary result={discover.data} /> : null}
        </div>
      ) : null}

      {tab === "literature" ? (
        <LiteratureTab
          loading={papersQuery.isLoading || discover.isPending}
          error={papersQuery.error}
          onRetry={() => void papersQuery.refetch()}
          papers={filteredPapers}
          total={papers.length}
          query={paperQuery}
          setQuery={setPaperQuery}
          year={yearFilter}
          setYear={setYearFilter}
          years={years as number[]}
          onDiscover={canDiscover ? () => void onDiscover() : undefined}
          discovering={discover.isPending}
          discovery={discover.data}
        />
      ) : null}

      {tab === "claims" ? (
        claimsQuery.isLoading ? (
          <LoadingSkeleton />
        ) : claimsQuery.isError ? (
          <ErrorState
            message={claimsQuery.error instanceof Error ? claimsQuery.error.message : "Claims unavailable"}
            onRetry={() => void claimsQuery.refetch()}
          />
        ) : !claims.length ? (
          <EmptyState
            icon={ShieldCheck}
            title="No claims yet"
            description="Execute the research workflow to extract claims, classified evidence passages, and research gaps."
          />
        ) : (
          <div className="space-y-6">
            <div className="space-y-4">
              <p className="text-sm text-fg-muted">{claims.length} verified atomic claims</p>
              {claims.map((claim) => (
                <EvidenceCard key={claim.id} claim={claim} onSelectEvidence={setEvidence} />
              ))}
            </div>
            {gaps.length > 0 ? (
              <section className="rounded-xl border border-line bg-elevated/80 p-5">
                <h2 className="text-sm font-semibold text-fg">Identified Research Gaps ({gaps.length})</h2>
                <ul className="mt-3 space-y-3">
                  {gaps.map((g, i) => (
                    <li key={`${g.title}-${i}`} className="rounded-lg border border-line/70 bg-app p-3 text-sm">
                      <span className="font-mono text-[11px] uppercase text-accent">{g.gap_type}</span>
                      <p className="mt-1 font-medium text-fg">{g.title}</p>
                      <p className="mt-1 text-xs text-fg-secondary">{g.description}</p>
                      {g.suggested_direction ? (
                        <p className="mt-1.5 text-xs text-fg-muted">Next: {g.suggested_direction}</p>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}
          </div>
        )
      ) : null}

      {tab === "report" ? (
        reportQuery.isLoading ? (
          <LoadingSkeleton />
        ) : reportQuery.isError ? (
          <ErrorState
            message={reportQuery.error instanceof Error ? reportQuery.error.message : "Report unavailable"}
            onRetry={() => void reportQuery.refetch()}
          />
        ) : !activeReport?.markdown_content ? (
          <EmptyState
            icon={FileText}
            title="No report yet"
            description="A citation-audited report appears here after the Reviewer & Synthesizer agent completes."
          />
        ) : (
          <div className="space-y-4">
            {reportVersions.length > 1 ? (
              <div className="flex items-center gap-2 text-xs">
                <span className="text-fg-muted">Report version:</span>
                <select
                  value={activeReport.version ?? 1}
                  onChange={(e) => setSelectedVersion(Number(e.target.value))}
                  className="h-8 rounded-lg border border-line bg-elevated px-2 text-xs"
                >
                  {reportVersions.map((rv) => (
                    <option key={rv.version ?? 1} value={rv.version ?? 1}>
                      v{rv.version ?? 1}
                    </option>
                  ))}
                </select>
              </div>
            ) : null}
            <ReportReader report={activeReport} run={run} />
          </div>
        )
      ) : null}

      <EvidenceDrawer
        evidence={evidence}
        onClose={() => setEvidence(null)}
        onCopied={() => toast("Passage copied.", "success")}
      />
      <ConfirmationDialog
        open={confirmExecute}
        title="Start the 9-agent research workflow?"
        description="This launches the Research Director, Planner, Discovery, Document Intelligence, Hybrid RAG Retrieval, Scientific Reasoning, Verification, Gap Analyst, and Reviewer & Synthesizer agents."
        confirmLabel="Start workflow"
        loading={startBg.isPending || execute.isPending}
        onClose={() => setConfirmExecute(false)}
        onConfirm={() => void onExecute()}
      />
      <ConfirmationDialog
        open={confirmDelete}
        title="Delete this research run?"
        description="This will permanently delete this research run and all associated discovered papers, extracted claims, evidence, and synthesized reports."
        confirmLabel="Delete"
        loading={deleteRun.isPending}
        onClose={() => setConfirmDelete(false)}
        onConfirm={async () => {
          if (!run) return;
          try {
            await deleteRun.mutateAsync(run.id);
            toast("Research run deleted successfully.", "success");
            navigate("/");
          } catch (err) {
            toast(err instanceof Error ? err.message : "Failed to delete run.", "error");
          }
        }}
      />
    </div>
  );
}

function Meta({
  label,
  value,
  mono,
  copyable,
  onCopy,
}: {
  label: string;
  value: string;
  mono?: boolean;
  copyable?: boolean;
  onCopy?: () => void;
}) {
  return (
    <div>
      <p className="text-[11px] uppercase tracking-[0.08em] text-fg-muted">{label}</p>
      <p className={`mt-1 break-all text-fg-secondary ${mono ? "font-mono text-xs" : ""}`}>
        {value}
        {copyable ? (
          <button type="button" className="ml-2 text-accent" onClick={onCopy} aria-label="Copy run ID">
            <Copy size={12} className="inline" />
          </button>
        ) : null}
      </p>
    </div>
  );
}

function DiscoverySummary({ result }: { result: PaperDiscoveryResult }) {
  const s2 = result.providers.semanticScholar ?? result.providers.semantic_scholar;
  const oa = result.providers.openAlex ?? result.providers.openalex;
  return (
    <div className="rounded-xl border border-line bg-elevated p-4 text-sm">
      <p className="font-medium text-fg">Latest discovery result</p>
      <p className="mt-2 text-fg-secondary">
        Discovered {result.discoveredCount} deduplicated papers
      </p>
      <div className="mt-3 grid gap-2 sm:grid-cols-3">
        <p>
          arXiv: {result.providers.arxiv?.status ?? "not reported"}
          {result.providers.arxiv ? ` · ${result.providers.arxiv.count}` : ""}
        </p>
        <p>
          Semantic Scholar: {s2?.status ?? "not reported"}
          {s2 ? ` · ${s2.count}` : ""}
        </p>
        <p>
          OpenAlex: {oa?.status ?? "not reported"}
          {oa ? ` · ${oa.count}` : ""}
        </p>
      </div>
      {result.warnings?.length ? (
        <ul className="mt-3 space-y-1 text-warning">
          {result.warnings.map((warning) => (
            <li key={warning.provider}>
              {warning.provider}: {warning.message}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function LiteratureTab({
  loading,
  error,
  onRetry,
  papers,
  total,
  query,
  setQuery,
  year,
  setYear,
  years,
  onDiscover,
  discovering,
  discovery,
}: {
  loading: boolean;
  error: unknown;
  onRetry: () => void;
  papers: ResearchPaper[];
  total: number;
  query: string;
  setQuery: (v: string) => void;
  year: string;
  setYear: (v: string) => void;
  years: number[];
  onDiscover?: () => void;
  discovering: boolean;
  discovery: ReturnType<typeof useDiscoverPapers>["data"];
}) {
  if (loading) return <LoadingSkeleton />;
  if (error) {
    return (
      <ErrorState
        message={error instanceof Error ? error.message : "Papers unavailable"}
        onRetry={onRetry}
      />
    );
  }
  return (
    <div>
      {discovery ? <DiscoverySummary result={discovery} /> : null}
      {discovering ? (
        <p className="mb-4 text-sm text-info">Searching arXiv, Semantic Scholar, and OpenAlex…</p>
      ) : null}
      {total === 0 ? (
        <EmptyState
          icon={BookOpen}
          title="No papers discovered yet"
          description="Run literature discovery to search academic providers for this research question."
          action={
            onDiscover ? (
              <button
                type="button"
                onClick={onDiscover}
                disabled={discovering}
                className="rounded-lg bg-accent-strong px-3 py-2 text-sm text-white disabled:opacity-50"
              >
                Discover papers
              </button>
            ) : null
          }
        />
      ) : (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-2">
            <SearchInput value={query} onChange={setQuery} placeholder="Filter titles and abstracts" className="max-w-md flex-1" />
            <select
              value={year}
              onChange={(e) => setYear(e.target.value)}
              className="h-9 rounded-lg border border-line bg-surface px-2 text-sm"
              aria-label="Filter by year"
            >
              <option value="">All years</option>
              {years.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
            <span className="text-xs text-fg-muted">
              Showing {papers.length} of {total}
            </span>
          </div>
          <div className="max-w-3xl">
            {papers.map((paper) => (
              <PaperCard key={paper.id || paper.source_id || paper.title} paper={paper} />
            ))}
          </div>
        </>
      )}
    </div>
  );
}
