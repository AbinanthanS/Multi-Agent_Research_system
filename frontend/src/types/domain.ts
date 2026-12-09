export type ResearchRunStatus =
  | "pending"
  | "running"
  | "completed"
  | "failed"
  | "cancelled";

export type VerificationStatus =
  | "supported"
  | "partially_supported"
  | "contradicted"
  | "insufficient_evidence"
  | "unverified";

export interface ResearchFilters {
  maxPapers?: number;
  domain?: string;
  yearFrom?: number;
  yearTo?: number;
  maxIterations?: number;
}

export interface ResearchProject {
  id: string;
  workspace_id: string;
  title: string;
  description: string | null;
  created_at: string;
}

export interface ResearchRun {
  id: string;
  project_id?: string | null;
  question: string;
  status: ResearchRunStatus;
  filters: ResearchFilters | null;
  started_at?: string | null;
  completed_at?: string | null;
  error_message?: string | null;
  created_at: string;
  updated_at?: string;
  version?: number;
}

export interface Pagination {
  limit: number;
  offset: number;
  total: number;
  hasMore: boolean;
}

export interface ResearchRunList {
  items: ResearchRun[];
  pagination: Pagination;
}

export interface ResearchPaper {
  id: string;
  title: string;
  abstract: string | null;
  authors: unknown;
  published_year: number | null;
  url: string | null;
  pdf_url: string | null;
  source?: string;
  source_id?: string | null;
  doi?: string | null;
  relevance_score?: number;
}

export interface ProviderDiscoveryResult {
  status: "succeeded" | "failed" | string;
  count: number;
}

export interface DiscoveryWarning {
  provider: string;
  message: string;
}

export interface PaperDiscoveryResult {
  runId?: string;
  query?: string;
  discoveredCount: number;
  savedCount?: number;
  providers: {
    arxiv?: ProviderDiscoveryResult;
    semanticScholar?: ProviderDiscoveryResult;
    semantic_scholar?: ProviderDiscoveryResult;
    openAlex?: ProviderDiscoveryResult;
    openalex?: ProviderDiscoveryResult;
  };
  warnings: DiscoveryWarning[];
  papers?: ResearchPaper[];
}

export interface PapersResponse {
  runId: string;
  count: number;
  papers: ResearchPaper[];
}

export type SupportType = "supporting" | "contradicting" | "contextual" | string;

export interface EvidencePassage {
  passage_id: string | null;
  support_type: SupportType;
  explanation: string | null;
  passage_text: string | null;
  page_number: number | null;
  section: string | null;
  paper_id?: string | null;
  paper_title?: string | null;
  published_year?: number | null;
}

export interface ResearchClaim {
  id: string;
  claim_text: string;
  claim_type: string | null;
  verification_status?: VerificationStatus | string;
  confidence: number | null;
  created_at?: string;
  evidence: EvidencePassage[];
}

export interface ClaimsResponse {
  runId: string;
  claims: ResearchClaim[];
}

export interface ResearchGap {
  id?: string;
  gap_type: string;
  title: string;
  description: string;
  is_retrieval_gap?: boolean;
  suggested_direction?: string | null;
}

export interface AgentExecutionRecord {
  agent_name: string;
  iteration: number;
  status: "pending" | "running" | "completed" | "failed" | "skipped";
  started_at: string;
  completed_at: string;
  duration_ms: number;
  tokens_in: number;
  tokens_out: number;
  prompt_name?: string | null;
  prompt_version?: string | null;
  summary?: string | null;
  error?: string | null;
}

export interface WorkflowEventRecord {
  timestamp: string;
  iteration: number;
  agent_name: string;
  event_type: string;
  message: string;
}

export interface UsageSummary {
  run_id: string;
  requests: number;
  embedding_requests: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number;
}

export interface BackgroundRunStatus {
  run_id: string;
  question?: string;
  status: ResearchRunStatus | "not_found";
  iteration: number;
  max_iterations: number;
  started_at?: string | null;
  completed_at?: string | null;
  papers_count: number;
  passages_count: number;
  claims_count: number;
  gaps_count: number;
  agent_executions: AgentExecutionRecord[];
  workflow_events: WorkflowEventRecord[];
  errors: string[];
  usage?: UsageSummary;
  result?: {
    papers: ResearchPaper[];
    claims: ResearchClaim[];
    evidence: EvidencePassage[];
    gaps: ResearchGap[];
    report: ResearchReport;
  };
}

export interface ReportCitation {
  id?: string;
  paper_id: string;
  passage_id?: string | null;
  citation_index: number;
  inline_tag: string;
  verified: boolean;
}

export interface StructuredReportContent {
  summary?: string;
  executive_summary?: string;
  papers_analyzed?: number;
  total_papers_analyzed?: number;
  passages_extracted?: number;
  total_passages_extracted?: number;
  claims_count?: number;
  citation_audit_score?: number;
  [key: string]: unknown;
}

export interface ResearchReport {
  id?: string;
  run_id?: string;
  version?: number;
  title: string | null;
  markdown_content: string | null;
  structured_content: StructuredReportContent | string | null;
  citation_audit_score?: number | null;
  citations?: ReportCitation[];
  created_at?: string;
}

export interface ReportResponse {
  runId: string;
  report: ResearchReport | null;
  versions?: ResearchReport[];
}

export interface ExecuteResult {
  runId: string;
  status: string;
  report?: ResearchReport | null;
  claims?: ResearchClaim[];
  gaps?: ResearchGap[];
  agent_executions?: AgentExecutionRecord[];
}

export interface CreateResearchRunInput {
  question: string;
  project_id?: string;
  filters?: ResearchFilters;
}

export interface HealthStatus {
  status: string;
  service?: string;
  database?: string;
}
