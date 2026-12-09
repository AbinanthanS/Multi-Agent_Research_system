import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import { queryKeys } from "../lib/query-keys";
import type {
  CreateResearchRunInput,
  ResearchPaper,
  ResearchRunStatus,
} from "../types/domain";

const TERMINAL: ResearchRunStatus[] = ["completed", "failed", "cancelled"];

export function useProjects() {
  return useQuery({
    queryKey: ["projects"],
    queryFn: ({ signal }) => api.listProjects(signal),
    retry: false,
  });
}

export function useCreateProject() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: { title: string; description?: string }) =>
      api.createProject(input),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["projects"] });
    },
  });
}

export function useResearchRuns() {
  return useQuery({
    queryKey: queryKeys.runs({ limit: 100, offset: 0 }),
    queryFn: ({ signal }) => api.listRuns({ limit: 100, offset: 0 }, signal),
  });
}

export function useResearchRun(id: string | undefined) {
  return useQuery({
    queryKey: queryKeys.run(id ?? ""),
    queryFn: ({ signal }) => api.getRun(id!, signal),
    enabled: Boolean(id),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      if (status === "running") return 3000;
      if (status === "pending") return 6000;
      return false;
    },
  });
}

export function useRunExecutionStatus(id: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ["run-execution-status", id ?? ""],
    queryFn: ({ signal }) => api.getRunExecutionStatus(id!, signal),
    enabled: Boolean(id) && enabled,
    retry: false,
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      if (status === "running") return 2000;
      return false;
    },
  });
}

export function usePapers(id: string | undefined, enabled = true) {
  return useQuery({
    queryKey: queryKeys.papers(id ?? ""),
    queryFn: ({ signal }) => api.getPapers(id!, signal),
    enabled: Boolean(id) && enabled,
  });
}

export function useClaims(id: string | undefined, enabled = true) {
  return useQuery({
    queryKey: queryKeys.claims(id ?? ""),
    queryFn: ({ signal }) => api.getClaims(id!, signal),
    enabled: Boolean(id) && enabled,
  });
}

export function useGaps(id: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ["gaps", id ?? ""],
    queryFn: ({ signal }) => api.getGaps(id!, signal),
    enabled: Boolean(id) && enabled,
  });
}

export function useReport(id: string | undefined, enabled = true) {
  return useQuery({
    queryKey: queryKeys.report(id ?? ""),
    queryFn: ({ signal }) => api.getReport(id!, signal),
    enabled: Boolean(id) && enabled,
  });
}

export function useHealth() {
  return useQuery({
    queryKey: queryKeys.health,
    queryFn: ({ signal }) => api.getHealth(signal),
    refetchInterval: 30000,
    retry: 1,
  });
}

export function useCreateRun() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: CreateResearchRunInput) => api.createRun(input),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["research-runs"] });
    },
  });
}

export function useDeleteRun() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.deleteRun(id),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["research-runs"] });
    },
  });
}

export function useDiscoverPapers(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: {
      query: string;
      domain?: string;
      yearFrom?: number;
      yearTo?: number;
      maxPapers?: number;
    }) => api.discoverPapers(input.query, input, undefined),
    onSuccess: (result) => {
      if (result.papers) {
        client.setQueryData(queryKeys.papers(id), {
          runId: id,
          count: result.papers.length,
          papers: result.papers,
        });
      }
      void client.invalidateQueries({ queryKey: queryKeys.run(id) });
    },
  });
}

export function useStartBackgroundRun(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: {
      question: string;
      papers?: ResearchPaper[];
      filters?: Record<string, unknown>;
      maxIterations?: number;
    }) => api.startBackgroundRun(id, input),
    onSuccess: (status) => {
      client.setQueryData(["run-execution-status", id], status);
      void client.invalidateQueries({ queryKey: queryKeys.run(id) });
    },
  });
}

export function useCancelRun(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => api.cancelRun(id),
    onSuccess: (status) => {
      client.setQueryData(["run-execution-status", id], status);
      void client.invalidateQueries({ queryKey: queryKeys.run(id) });
    },
  });
}

export function useExecuteRun(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: { question: string; papers?: ResearchPaper[] }) =>
      api.executeRun(id, input.question, input.papers ?? []),
    onSuccess: (result) => {
      void client.invalidateQueries({ queryKey: queryKeys.run(id) });
      void client.invalidateQueries({ queryKey: queryKeys.claims(id) });
      void client.invalidateQueries({ queryKey: queryKeys.report(id) });
      void client.invalidateQueries({ queryKey: ["gaps", id] });
      void client.invalidateQueries({ queryKey: ["research-runs"] });
      if (result.report) {
        client.setQueryData(queryKeys.report(id), {
          runId: id,
          report: result.report,
          versions: [result.report],
        });
      }
      if (result.claims) {
        client.setQueryData(queryKeys.claims(id), {
          runId: id,
          claims: result.claims,
        });
      }
    },
    onError: () => {
      void client.invalidateQueries({ queryKey: queryKeys.run(id) });
    },
  });
}

export function isTerminalStatus(status?: ResearchRunStatus) {
  return Boolean(status && TERMINAL.includes(status));
}
