import { zodResolver } from "@hookform/resolvers/zod";
import { ArrowRight, CheckCircle2, Sparkles } from "lucide-react";
import { useForm, useWatch } from "react-hook-form";
import { useNavigate } from "react-router-dom";
import { z } from "zod";
import { ApiClientError } from "../api/client";
import { Button } from "../components/ui/button";
import { PageHeader } from "../components/ui/PageHeader";
import { useCreateRun, useProjects } from "../hooks/useResearch";
import { useToast } from "../hooks/useToast";

const schema = z.object({
  question: z.string().trim().min(10, "Enter at least 10 characters").max(2000),
  domain: z.string().trim().max(100).optional(),
  projectId: z.string().optional(),
  maxPapers: z.number({ error: "Enter a paper limit" }).int().min(1).max(100),
  maxIterations: z.number().int().min(1).max(5),
  yearFrom: z.string().optional(),
  yearTo: z.string().optional(),
});

type FormValues = z.infer<typeof schema>;

const EXAMPLES = [
  "How do foundation models accelerate novel molecular structure generation?",
  "What evidence supports CRISPR base editing as a safer alternative to nuclease editing?",
  "How do retrieval-augmented language models affect factual reliability in scientific QA?",
];

const DOMAINS = [
  "Computational Chemistry",
  "Biomedical Informatics",
  "Machine Learning",
  "Neuroscience",
  "Immunology",
];

export function NewResearchPage() {
  const navigate = useNavigate();
  const create = useCreateRun();
  const projectsQuery = useProjects();
  const { toast } = useToast();
  const form = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: {
      question: "",
      domain: "",
      projectId: "",
      maxPapers: 20,
      maxIterations: 2,
      yearFrom: "",
      yearTo: "",
    },
  });
  const question = useWatch({ control: form.control, name: "question" }) ?? "";

  async function onSubmit(values: FormValues) {
    const filters: {
      maxPapers: number;
      maxIterations: number;
      domain?: string;
      yearFrom?: number;
      yearTo?: number;
    } = {
      maxPapers: values.maxPapers,
      maxIterations: values.maxIterations,
    };
    if (values.domain?.trim()) filters.domain = values.domain.trim();
    if (values.yearFrom?.trim()) {
      const yFrom = Number(values.yearFrom);
      if (Number.isInteger(yFrom) && yFrom >= 1900) filters.yearFrom = yFrom;
    }
    if (values.yearTo?.trim()) {
      const yTo = Number(values.yearTo);
      if (Number.isInteger(yTo) && yTo <= 2100) filters.yearTo = yTo;
    }

    try {
      const run = await create.mutateAsync({
        question: values.question.trim(),
        project_id: values.projectId || undefined,
        filters,
      });
      toast("Research run created.", "success");
      navigate(`/research/${run.id}`);
    } catch (error) {
      const message =
        error instanceof ApiClientError ? error.message : "Unable to create the research run.";
      toast(message, "error");
    }
  }

  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader
        eyebrow="New investigation"
        title="Frame a research question"
        description="ResearchOS will search academic literature, extract evidence-grounded claims, verify support classifications, and synthesize a citation-audited report."
      />

      <form
        onSubmit={form.handleSubmit(onSubmit)}
        className="specular-card mt-6 space-y-6 rounded-2xl bg-elevated/75 p-6 backdrop-blur-md sm:p-8"
      >
        <div>
          <label htmlFor="question" className="mb-2 block text-sm font-medium text-fg">
            Research question
          </label>
          <textarea
            id="question"
            rows={5}
            {...form.register("question")}
            className="w-full rounded-xl border border-line/80 bg-surface/70 p-4 text-base leading-relaxed text-fg transition-all placeholder:text-fg-muted focus:border-accent/40 focus:ring-1 focus:ring-accent/30 focus:outline-none"
            placeholder="What should this investigation answer?"
          />
          <div className="mt-2 flex justify-between text-xs text-fg-muted">
            <span className="text-error">{form.formState.errors.question?.message}</span>
            <span className="font-mono tabular-nums">{question.length}/2000</span>
          </div>
        </div>

        <div>
          <p className="mb-2.5 font-mono text-xs font-semibold uppercase tracking-wider text-fg-muted">
            Example prompts
          </p>
          <div className="flex flex-col gap-2">
            {EXAMPLES.map((example) => (
              <button
                key={example}
                type="button"
                onClick={() => form.setValue("question", example, { shouldValidate: true })}
                className="group flex items-center justify-between rounded-xl border border-line/80 bg-surface/60 px-4 py-2.5 text-left text-sm text-fg-secondary transition-all hover:border-accent/40 hover:bg-surface hover:text-fg"
              >
                <span className="flex items-center gap-2">
                  <Sparkles size={13} className="text-accent opacity-70 group-hover:opacity-100" />
                  {example}
                </span>
                <ArrowRight size={13} className="shrink-0 text-fg-muted opacity-0 transition-opacity group-hover:opacity-100" />
              </button>
            ))}
          </div>
        </div>

        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="domain" className="mb-2 block text-sm font-medium text-fg">
              Research domain <span className="text-xs font-normal text-fg-muted">(optional)</span>
            </label>
            <input
              id="domain"
              list="domain-options"
              {...form.register("domain")}
              className="h-10 w-full rounded-lg border border-line/80 bg-surface/70 px-3 text-sm text-fg transition-all placeholder:text-fg-muted focus:border-accent/40 focus:ring-1 focus:ring-accent/30 focus:outline-none"
              placeholder="e.g. Computational Chemistry"
            />
            <datalist id="domain-options">
              {DOMAINS.map((domain) => (
                <option key={domain} value={domain} />
              ))}
            </datalist>
          </div>
          <div>
            <label htmlFor="projectId" className="mb-2 block text-sm font-medium text-fg">
              Project <span className="text-xs font-normal text-fg-muted">(optional)</span>
            </label>
            <select
              id="projectId"
              {...form.register("projectId")}
              className="h-10 w-full rounded-lg border border-line/80 bg-surface/70 px-3 text-sm text-fg focus:border-accent/40 focus:outline-none"
            >
              <option value="">Default workspace</option>
              {(projectsQuery.data ?? []).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="grid gap-4 sm:grid-cols-4">
          <div>
            <label htmlFor="maxPapers" className="mb-2 block text-xs font-medium text-fg">
              Max papers
            </label>
            <input
              id="maxPapers"
              type="number"
              min={1}
              max={100}
              {...form.register("maxPapers", { valueAsNumber: true })}
              className="h-10 w-full rounded-lg border border-line/80 bg-surface/70 px-3 text-sm text-fg focus:border-accent/40 focus:outline-none"
            />
          </div>
          <div>
            <label htmlFor="maxIterations" className="mb-2 block text-xs font-medium text-fg">
              Research depth
            </label>
            <input
              id="maxIterations"
              type="number"
              min={1}
              max={5}
              {...form.register("maxIterations", { valueAsNumber: true })}
              className="h-10 w-full rounded-lg border border-line/80 bg-surface/70 px-3 text-sm text-fg focus:border-accent/40 focus:outline-none"
            />
          </div>
          <div>
            <label htmlFor="yearFrom" className="mb-2 block text-xs font-medium text-fg">
              Year from
            </label>
            <input
              id="yearFrom"
              type="number"
              min={1900}
              max={2100}
              placeholder="2020"
              {...form.register("yearFrom")}
              className="h-10 w-full rounded-lg border border-line/80 bg-surface/70 px-3 text-sm text-fg focus:border-accent/40 focus:outline-none"
            />
          </div>
          <div>
            <label htmlFor="yearTo" className="mb-2 block text-xs font-medium text-fg">
              Year to
            </label>
            <input
              id="yearTo"
              type="number"
              min={1900}
              max={2100}
              placeholder="2026"
              {...form.register("yearTo")}
              className="h-10 w-full rounded-lg border border-line/80 bg-surface/70 px-3 text-sm text-fg focus:border-accent/40 focus:outline-none"
            />
          </div>
        </div>

        <div className="rounded-xl border border-line/70 bg-surface/40 p-4 text-sm text-fg-secondary">
          <p className="font-medium text-fg">Automated 9-agent outputs</p>
          <ul className="mt-2.5 space-y-1.5 pl-0 text-xs text-fg-muted">
            <li className="flex items-center gap-2">
              <CheckCircle2 size={13} className="text-success" />
              <span>Multi-provider discovery across arXiv, Semantic Scholar, and OpenAlex</span>
            </li>
            <li className="flex items-center gap-2">
              <CheckCircle2 size={13} className="text-success" />
              <span>Hybrid RAG extraction with supporting, contradicting, or contextual passage tags</span>
            </li>
            <li className="flex items-center gap-2">
              <CheckCircle2 size={13} className="text-success" />
              <span>Citation-audited scientific synthesis with Markdown and PDF export</span>
            </li>
          </ul>
        </div>

        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="outline" onClick={() => form.reset()}>
            Clear
          </Button>
          <Button type="submit" disabled={create.isPending} className="shadow-sm">
            {create.isPending ? "Creating…" : "Create research run"}
          </Button>
        </div>
      </form>
    </div>
  );
}
