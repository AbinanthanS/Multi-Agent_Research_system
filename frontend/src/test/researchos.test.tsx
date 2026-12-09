import "@testing-library/jest-dom/vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { AppHeader } from "../components/layout/AppHeader";
import { ProtectedRoute } from "../components/layout/ProtectedRoute";
import { EvidenceCard } from "../components/research/EvidenceCard";
import { EvidenceDrawer } from "../components/research/EvidenceDrawer";
import { PipelineStepper } from "../components/research/PipelineStepper";
import { ReportReader } from "../components/research/ReportReader";
import { AuthProvider } from "../context/AuthContext";
import { WorkspaceProvider } from "../context/WorkspaceContext";
import { ToastProvider } from "../hooks/useToast";
import { DashboardPage } from "../pages/DashboardPage";
import { LoginPage } from "../pages/LoginPage";
import { NewResearchPage } from "../pages/NewResearchPage";
import type { EvidencePassage } from "../types/domain";

function renderWithProviders(ui: React.ReactElement, initialRoute = "/") {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <ToastProvider>
        <AuthProvider>
          <WorkspaceProvider>
            <MemoryRouter initialEntries={[initialRoute]}>{ui}</MemoryRouter>
          </WorkspaceProvider>
        </AuthProvider>
      </ToastProvider>
    </QueryClientProvider>,
  );
}

describe("ResearchOS Frontend Integration", () => {
  it("renders LoginPage with Google OIDC sign-in button", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ detail: "Unauthenticated" }), { status: 401 }),
    );

    renderWithProviders(<LoginPage />, "/login");
    expect(await screen.findByText("ResearchOS")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Continue with Google/i })).toBeInTheDocument();
  });

  it("renders ProtectedRoute content for authenticated user and shows profile & logout", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/v1/auth/me")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: "u-1",
              email: "alice@researchos.org",
              name: "Dr. Alice",
              picture: null,
              is_active: true,
              is_superuser: false,
            }),
            { status: 200 },
          ),
        );
      }
      if (url.includes("/api/v1/runs")) {
        return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }));
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    });

    renderWithProviders(
      <Routes>
        <Route element={<ProtectedRoute />}>
          <Route path="/" element={<AppHeader onMenu={() => {}} />} />
        </Route>
      </Routes>,
    );

    const userMenuBtn = await screen.findByRole("button", { name: /User menu/i });
    expect(userMenuBtn).toHaveTextContent("Dr. Alice");
    fireEvent.click(userMenuBtn);

    const signOutBtn = await screen.findByRole("button", { name: /Sign out/i });
    fireEvent.click(signOutBtn);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/v1/auth/logout",
        expect.objectContaining({ method: "POST" }),
      );
    });
  });

  it("renders DashboardPage with real API runs and computed metrics", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/v1/auth/me")) {
        return Promise.resolve(new Response(null, { status: 401 }));
      }
      if (url.includes("/api/v1/runs")) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              {
                id: "run-1",
                question: "How does hybrid RAG improve verification?",
                status: "completed",
                filters: { maxPapers: 10 },
                created_at: "2026-12-09T10:00:00Z",
              },
              {
                id: "run-2",
                question: "What are LLM hallucination benchmarks?",
                status: "running",
                filters: { maxPapers: 15 },
                created_at: "2026-12-09T11:00:00Z",
              },
            ]),
            { status: 200 },
          ),
        );
      }
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    });

    renderWithProviders(<DashboardPage />);
    expect(await screen.findByText("How does hybrid RAG improve verification?")).toBeInTheDocument();
    expect(screen.getByText("What are LLM hallucination benchmarks?")).toBeInTheDocument();
  });

  it("submits NewResearchPage form with filters to /api/v1/runs", async () => {
    const createRunSpy = vi.spyOn(api, "createRun").mockResolvedValue({
      id: "new-run-123",
      question: "How do multi-agent systems audit scientific claims?",
      status: "pending",
      filters: { maxPapers: 20, maxIterations: 2 },
      created_at: "2026-12-09T12:00:00Z",
    });
    vi.spyOn(api, "listProjects").mockResolvedValue([]);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 401 }));

    renderWithProviders(
      <Routes>
        <Route path="/research/new" element={<NewResearchPage />} />
        <Route path="/research/:id" element={<div>Workspace Loaded</div>} />
      </Routes>,
      "/research/new",
    );

    const textarea = await screen.findByLabelText(/Research question/i);
    fireEvent.change(textarea, {
      target: { value: "How do multi-agent systems audit scientific claims?" },
    });

    const submitBtn = screen.getByRole("button", { name: /Create research run/i });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(createRunSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          question: "How do multi-agent systems audit scientific claims?",
        }),
      );
    });
    expect(await screen.findByText("Workspace Loaded")).toBeInTheDocument();
  });

  it("displays all 9 agents and real execution telemetry in PipelineStepper", () => {
    render(
      <PipelineStepper
        runStatus="running"
        iteration={0}
        maxIterations={2}
        usage={{
          run_id: "r1",
          requests: 4,
          embedding_requests: 1,
          input_tokens: 400,
          output_tokens: 200,
          total_tokens: 600,
          estimated_cost_usd: 0.001,
        }}
        executions={[
          {
            agent_name: "research_director",
            iteration: 0,
            status: "completed",
            started_at: "2026-12-09T10:00:00Z",
            completed_at: "2026-12-09T10:00:01Z",
            duration_ms: 120,
            tokens_in: 100,
            tokens_out: 50,
            prompt_version: "v1.0.0",
            summary: "Scoped objective with max_iterations=2",
          },
          {
            agent_name: "research_planner",
            iteration: 0,
            status: "running",
            started_at: "2026-12-09T10:00:01Z",
            completed_at: "2026-12-09T10:00:01Z",
            duration_ms: 0,
            tokens_in: 0,
            tokens_out: 0,
          },
        ]}
      />,
    );

    expect(screen.getByText("Research Director")).toBeInTheDocument();
    expect(screen.getByText("Reviewer & Synthesizer")).toBeInTheDocument();
    expect(screen.getByText("Scoped objective with max_iterations=2")).toBeInTheDocument();
    expect(screen.getByText(/4 Gemini calls · 600 tokens/i)).toBeInTheDocument();
  });

  it("inspects supporting & contradicting evidence in EvidenceCard and EvidenceDrawer", () => {
    let selected: EvidencePassage | null = null;
    const onSelect = (ev: EvidencePassage) => {
      selected = ev;
    };

    const { rerender } = render(
      <EvidenceCard
        claim={{
          id: "c1",
          claim_text: "Hybrid RAG improves recall by 19%.",
          claim_type: "finding",
          verification_status: "supported",
          confidence: 0.91,
          created_at: "2026-12-09T10:00:00Z",
          evidence: [
            {
              passage_id: "p1",
              support_type: "supporting",
              explanation: "Matches Table 2.",
              passage_text: "Table 2 reports 19% recall gain.",
              page_number: 4,
              section: "Results",
            },
          ],
        }}
        onSelectEvidence={onSelect}
      />,
    );

    expect(screen.getByText("supported")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Inspect evidence/i }));
    fireEvent.click(screen.getByText("Table 2 reports 19% recall gain."));
    expect(selected).not.toBeNull();

    rerender(
      <EvidenceDrawer evidence={selected} onClose={() => {}} onCopied={() => {}} />,
    );
    expect(screen.getByText("Evidence inspector")).toBeInTheDocument();
    expect(screen.getByText("Results")).toBeInTheDocument();
  });

  it("renders ReportReader with citation audit score and PDF export", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 401 }));
    const pdfSpy = vi
      .spyOn(api, "exportReportPdf")
      .mockResolvedValue(new Blob(["%PDF-1.4"], { type: "application/pdf" }));
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:mock");
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});

    renderWithProviders(
      <ReportReader
        report={{
          id: "rep-1",
          run_id: "run-1",
          version: 2,
          title: "Scientific Review of Hybrid RAG",
          markdown_content: "## 1. Executive Summary\nHybrid retrieval improves recall.",
          structured_content: { total_papers_analyzed: 5, claims_count: 3 },
          citation_audit_score: 1.0,
          created_at: "2026-12-09T10:05:00Z",
        }}
      />,
    );

    expect(screen.getByText("Scientific Review of Hybrid RAG")).toBeInTheDocument();
    expect(screen.getByText(/Citation Audit: 100%/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Export PDF/i }));
    await waitFor(() => {
      expect(pdfSpy).toHaveBeenCalledTimes(1);
    });
  });
});
