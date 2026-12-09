import type {
  BackgroundRunStatus,
  ClaimsResponse,
  CreateResearchRunInput,
  ExecuteResult,
  HealthStatus,
  PaperDiscoveryResult,
  PapersResponse,
  ReportResponse,
  ResearchGap,
  ResearchPaper,
  ResearchProject,
  ResearchReport,
  ResearchRun,
  ResearchRunList,
} from "../types/domain";

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "/api/v1";
const HEALTH_URL = `${API_BASE.replace(/\/api\/v1\/?$/, "")}/health`;

export class ApiClientError extends Error {
  status: number;
  code?: string;
  body?: unknown;

  constructor(message: string, status: number, code?: string, body?: unknown) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.body = body;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function extractError(payload: unknown, status: number): ApiClientError {
  if (isRecord(payload) && isRecord(payload.error)) {
    const message =
      typeof payload.error.message === "string"
        ? payload.error.message
        : `HTTP ${status}`;
    const code =
      typeof payload.error.code === "string" ? payload.error.code : undefined;
    return new ApiClientError(message, status, code, payload);
  }
  if (isRecord(payload) && typeof payload.detail === "string") {
    return new ApiClientError(payload.detail, status, undefined, payload);
  }
  if (isRecord(payload) && typeof payload.message === "string") {
    return new ApiClientError(payload.message, status, undefined, payload);
  }
  return new ApiClientError(`HTTP ${status}`, status, undefined, payload);
}

function unwrapMaybeData<T>(payload: unknown): T {
  if (isRecord(payload) && "data" in payload && payload.success === true) {
    return payload.data as T;
  }
  return payload as T;
}

async function request<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      credentials: "include",
      ...options,
      headers: {
        "Content-Type": "application/json",
        ...(options.headers ?? {}),
      },
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    throw new ApiClientError(
      "Unable to reach the ResearchOS API. Confirm the backend is running.",
      0,
    );
  }

  const text = await response.text();
  let json: unknown = null;
  if (text) {
    try {
      json = JSON.parse(text);
    } catch {
      throw new ApiClientError(
        "The server returned a non-JSON response.",
        response.status,
        undefined,
        text,
      );
    }
  }

  if (!response.ok) {
    throw extractError(json, response.status);
  }

  return json as T;
}

async function requestBlob(
  path: string,
  options: RequestInit = {},
): Promise<Blob> {
  const response = await fetch(`${API_BASE}${path}`, {
    credentials: "include",
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers ?? {}),
    },
  });
  if (!response.ok) {
    const text = await response.text();
    let payload: unknown = text;
    try {
      payload = JSON.parse(text);
    } catch {
      // ignore
    }
    throw extractError(payload, response.status);
  }
  return response.blob();
}

export const api = {
  async listProjects(signal?: AbortSignal): Promise<ResearchProject[]> {
    const payload = await request<unknown>("/projects", { signal });
    const data = unwrapMaybeData<ResearchProject[]>(payload);
    return Array.isArray(data) ? data : [];
  },

  async createProject(
    input: { title: string; description?: string },
    signal?: AbortSignal,
  ): Promise<ResearchProject> {
    const payload = await request<unknown>("/projects", {
      method: "POST",
      body: JSON.stringify(input),
      signal,
    });
    return unwrapMaybeData<ResearchProject>(payload);
  },

  async listRuns(
    params: { limit?: number; offset?: number; projectId?: string } = {},
    signal?: AbortSignal,
  ): Promise<ResearchRunList> {
    const query = new URLSearchParams();
    if (params.projectId) query.set("project_id", params.projectId);
    const qs = query.toString();
    const payload = await request<unknown>(`/runs${qs ? `?${qs}` : ""}`, { signal });
    const unwrapped = unwrapMaybeData<ResearchRun[] | ResearchRunList>(payload);

    if (Array.isArray(unwrapped)) {
      const limit = params.limit ?? 100;
      const offset = params.offset ?? 0;
      const sliced = unwrapped.slice(offset, offset + limit);
      return {
        items: sliced,
        pagination: {
          limit,
          offset,
          total: unwrapped.length,
          hasMore: offset + limit < unwrapped.length,
        },
      };
    }

    if (isRecord(unwrapped) && Array.isArray(unwrapped.items)) {
      return unwrapped as unknown as ResearchRunList;
    }

    return {
      items: [],
      pagination: { limit: params.limit ?? 100, offset: params.offset ?? 0, total: 0, hasMore: false },
    };
  },

  async getRun(id: string, signal?: AbortSignal): Promise<ResearchRun> {
    const payload = await request<unknown>(`/runs/${id}`, { signal });
    const data = unwrapMaybeData<ResearchRun>(payload);
    if (!data || typeof data.id !== "string") {
      throw new ApiClientError("Research run payload is invalid", 0, undefined, data);
    }
    return data;
  },

  async createRun(input: CreateResearchRunInput, signal?: AbortSignal): Promise<ResearchRun> {
    const payload = await request<unknown>("/runs", {
      method: "POST",
      body: JSON.stringify(input),
      signal,
    });
    const data = unwrapMaybeData<ResearchRun>(payload);
    if (!data || typeof data.id !== "string") {
      throw new ApiClientError("Create run response is missing an id", 0, undefined, data);
    }
    return data;
  },

  async deleteRun(
    id: string,
    signal?: AbortSignal,
  ): Promise<{ id: string; deleted: boolean }> {
    const payload = await request<unknown>(`/runs/${id}`, {
      method: "DELETE",
      signal,
    });
    return unwrapMaybeData<{ id: string; deleted: boolean }>(payload);
  },

  async discoverPapers(
    query: string,
    filters: { domain?: string; yearFrom?: number; yearTo?: number; maxPapers?: number } = {},
    signal?: AbortSignal,
  ): Promise<PaperDiscoveryResult> {
    const payload = await request<Record<string, unknown>>("/papers/discover", {
      method: "POST",
      body: JSON.stringify({
        query,
        domain: filters.domain,
        year_from: filters.yearFrom,
        year_to: filters.yearTo,
        max_papers: filters.maxPapers ?? 20,
      }),
      signal,
    });
    const discoveredCount = Number(payload.discovered_count ?? payload.discoveredCount ?? 0);
    const papers = (Array.isArray(payload.papers) ? payload.papers : []) as ResearchPaper[];
    return {
      query: typeof payload.query === "string" ? payload.query : query,
      discoveredCount,
      savedCount: discoveredCount,
      providers: (payload.providers ?? {}) as PaperDiscoveryResult["providers"],
      warnings: Array.isArray(payload.warnings)
        ? (payload.warnings as PaperDiscoveryResult["warnings"])
        : [],
      papers,
    };
  },

  async getPapers(id: string, signal?: AbortSignal): Promise<PapersResponse> {
    // Check background run status first for in-flight or completed runs
    try {
      const status = await this.getRunExecutionStatus(id, signal);
      const papers = status.result?.papers ?? [];
      if (papers.length > 0) {
        return { runId: id, count: papers.length, papers };
      }
    } catch {
      // Fallback to empty if run hasn't executed yet
    }
    return { runId: id, count: 0, papers: [] };
  },

  async startBackgroundRun(
    id: string,
    input: {
      question: string;
      papers?: ResearchPaper[];
      filters?: Record<string, unknown>;
      maxIterations?: number;
      enableIterativeDiscovery?: boolean;
    },
    signal?: AbortSignal,
  ): Promise<BackgroundRunStatus> {
    return request<BackgroundRunStatus>(`/research/runs/${id}/start`, {
      method: "POST",
      body: JSON.stringify({
        run_id: id,
        question: input.question,
        papers: input.papers ?? [],
        filters: input.filters ?? {},
        max_iterations: input.maxIterations ?? 2,
        enable_iterative_discovery: input.enableIterativeDiscovery ?? true,
      }),
      signal,
    });
  },

  async getRunExecutionStatus(
    id: string,
    signal?: AbortSignal,
  ): Promise<BackgroundRunStatus> {
    return request<BackgroundRunStatus>(`/research/runs/${id}/status`, { signal });
  },

  async cancelRun(id: string, signal?: AbortSignal): Promise<BackgroundRunStatus> {
    return request<BackgroundRunStatus>(`/research/runs/${id}/cancel`, {
      method: "POST",
      signal,
    });
  },

  async executeRun(
    id: string,
    question: string,
    papers: ResearchPaper[] = [],
    signal?: AbortSignal,
  ): Promise<ExecuteResult> {
    const payload = await request<Record<string, unknown>>("/research/execute", {
      method: "POST",
      body: JSON.stringify({
        run_id: id,
        question,
        papers,
      }),
      signal,
    });
    return {
      runId: String(payload.run_id ?? id),
      status: String(payload.status ?? "completed"),
      claims: Array.isArray(payload.claims) ? (payload.claims as ExecuteResult["claims"]) : [],
      gaps: Array.isArray(payload.gaps) ? (payload.gaps as ResearchGap[]) : [],
      agent_executions: Array.isArray(payload.agent_executions)
        ? (payload.agent_executions as ExecuteResult["agent_executions"])
        : [],
      report: (payload.report as ResearchReport | null) ?? null,
    };
  },

  async getClaims(id: string, signal?: AbortSignal): Promise<ClaimsResponse> {
    try {
      const payload = await request<{ run_id?: string; claims?: unknown[] }>(
        `/evidence/runs/${id}/claims`,
        { signal },
      );
      const rawClaims = Array.isArray(payload.claims) ? payload.claims : [];
      const mapped = rawClaims.map((c: unknown) => {
        const rec = c as Record<string, unknown>;
        const supporting = Array.isArray(rec.supporting_evidence) ? rec.supporting_evidence : [];
        const contradicting = Array.isArray(rec.contradicting_evidence) ? rec.contradicting_evidence : [];
        const contextual = Array.isArray(rec.contextual_evidence) ? rec.contextual_evidence : [];
        const evidence = [...supporting, ...contradicting, ...contextual].map((ev: unknown) => {
          const e = ev as Record<string, unknown>;
          return {
            passage_id: (e.passage_id as string) ?? null,
            support_type: String(e.support_type ?? "contextual"),
            explanation: (e.explanation as string) ?? null,
            passage_text: (e.text as string) ?? (e.passage_text as string) ?? null,
            page_number: (e.page_number as number) ?? null,
            section: (e.section as string) ?? null,
            paper_id: (e.paper_id as string) ?? null,
            paper_title: (e.paper_title as string) ?? null,
            published_year: (e.published_year as number) ?? null,
          };
        });
        return {
          id: String(rec.id),
          claim_text: String(rec.claim_text ?? ""),
          claim_type: (rec.claim_type as string) ?? null,
          verification_status: (rec.verification_status as string) ?? "unverified",
          confidence: typeof rec.confidence === "number" ? rec.confidence : null,
          created_at: String(rec.created_at ?? new Date().toISOString()),
          evidence,
        };
      });
      return { runId: id, claims: mapped };
    } catch {
      // Fallback to in-memory run_manager result if DB has not persisted yet
      try {
        const status = await this.getRunExecutionStatus(id, signal);
        return { runId: id, claims: status.result?.claims ?? [] };
      } catch {
        return { runId: id, claims: [] };
      }
    }
  },

  async getGaps(id: string, signal?: AbortSignal): Promise<ResearchGap[]> {
    try {
      const payload = await request<{ gaps?: ResearchGap[] }>(
        `/evidence/runs/${id}/gaps`,
        { signal },
      );
      return Array.isArray(payload.gaps) ? payload.gaps : [];
    } catch {
      try {
        const status = await this.getRunExecutionStatus(id, signal);
        return status.result?.gaps ?? [];
      } catch {
        return [];
      }
    }
  },

  async getReport(id: string, signal?: AbortSignal): Promise<ReportResponse> {
    try {
      const versionsPayload = await request<{ versions?: ResearchReport[] }>(
        `/reports/runs/${id}`,
        { signal },
      );
      const versions = Array.isArray(versionsPayload.versions) ? versionsPayload.versions : [];
      return {
        runId: id,
        report: versions[0] ?? null,
        versions,
      };
    } catch {
      try {
        const status = await this.getRunExecutionStatus(id, signal);
        const rep = status.result?.report ?? null;
        return { runId: id, report: rep, versions: rep ? [rep] : [] };
      } catch {
        return { runId: id, report: null, versions: [] };
      }
    }
  },

  async exportReportPdf(report: ResearchReport): Promise<Blob> {
    return requestBlob("/reports/export/pdf", {
      method: "POST",
      body: JSON.stringify({
        title: report.title || "ResearchOS Report",
        markdown_content: report.markdown_content || "",
        version: report.version ?? 1,
        citation_audit_score: report.citation_audit_score ?? null,
        citations: report.citations ?? [],
      }),
    });
  },

  async exportReportMarkdown(report: ResearchReport): Promise<Blob> {
    return requestBlob("/reports/export/markdown", {
      method: "POST",
      body: JSON.stringify({
        title: report.title || "ResearchOS Report",
        markdown_content: report.markdown_content || "",
        version: report.version ?? 1,
        citation_audit_score: report.citation_audit_score ?? null,
        citations: report.citations ?? [],
      }),
    });
  },

  async getHealth(signal?: AbortSignal): Promise<HealthStatus> {
    let response: Response;
    try {
      response = await fetch(HEALTH_URL, { credentials: "include", signal });
    } catch {
      throw new ApiClientError("Health endpoint is unreachable", 0);
    }
    const json = (await response.json()) as unknown;
    if (!response.ok) {
      throw extractError(json, response.status);
    }
    return unwrapMaybeData<HealthStatus>(json);
  },
};
