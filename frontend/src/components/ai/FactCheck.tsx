/**
 * Deterministic fact check of a generated answer, and the repository facts it was checked
 * against. The status and the issue list describe the model's text; the facts table is
 * rendered from GitHub metadata and never from model output.
 */
import { ChevronDown, ChevronRight, ExternalLink, ShieldCheck, TriangleAlert } from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { Evidence, FactIssue, RepoFact, Report } from "@/api/types";
import { CiteChip } from "@/components/Markdown";
import { Tooltip } from "@/components/ui";
import { cn } from "@/lib/cn";
import { formatDate, formatNumber, MAINTENANCE_LABEL, timeAgo } from "@/lib/format";
import { useEvidenceViewer } from "@/state/stores";

export const FACT_CHECK_EXPLAINER = "Figures, comparisons, licenses, dates and maintenance claims agree with the evidence. Other claims rest on their citations.";

type Checked = Pick<Report, "fact_check" | "fact_issues">;

export function factIssueSummary(n: number): string {
  return `${n} statement${n === 1 ? "" : "s"} disagree${n === 1 ? "s" : ""} with the data`;
}

/** Scroll to an issue (or the list) inside the nearest answer, so several answers on a page don't collide. */
export function jumpToFactIssue(from: Element | null, index?: number): void {
  const scope = from?.closest("[data-fact-scope]") ?? document;
  const target = scope.querySelector<HTMLElement>(index === undefined ? "[data-fact-issues]" : `[data-fact-issue="${index}"]`) ?? scope.querySelector<HTMLElement>("[data-fact-issues]");
  if (!target) return;
  target.scrollIntoView?.({ behavior: "smooth", block: "center" });
  target.focus?.({ preventScroll: true });
}

/** One compact line for the answer header. Renders nothing when the check did not run. */
export function FactCheckStatus({ report, className }: { report: Checked | null | undefined; className?: string }) {
  if (!report || report.fact_check === "not_run") return null;
  if (report.fact_check === "passed") {
    return (
      <Tooltip content={<span className="block max-w-[300px] leading-relaxed">{FACT_CHECK_EXPLAINER}</span>}>
        <span tabIndex={0} className={cn("inline-flex cursor-help items-center gap-1.5 text-xs font-medium text-fg-2", className)} data-testid="fact-check-status" data-state="passed" aria-label={`Fact check passed. ${FACT_CHECK_EXPLAINER}`}>
          <ShieldCheck className="size-3.5 text-accent" aria-hidden />
          Fact check passed
        </span>
      </Tooltip>
    );
  }
  const n = report.fact_issues.length;
  return (
    <button
      type="button"
      onClick={(e) => jumpToFactIssue(e.currentTarget)}
      className={cn("inline-flex cursor-pointer items-center gap-1.5 text-xs font-semibold text-fg underline-offset-4 hover:underline", className)}
      data-testid="fact-check-status"
      data-state="issues"
    >
      <TriangleAlert className="size-3.5 text-warn" aria-hidden />
      {factIssueSummary(n)}
    </button>
  );
}

const KIND_LABEL: Record<FactIssue["kind"], string> = { number: "Figure", comparison: "Comparison", license: "License", date: "Date", maintenance: "Maintenance" };

/** The corrections, most important text first: what the data says, then the sentence as written. */
export function FactIssueList({ issues, evidence, className }: { issues: FactIssue[]; evidence: Evidence[]; className?: string }) {
  const open = useEvidenceViewer((s) => s.open);
  const byRef = useMemo(() => new Map(evidence.map((e) => [e.ref, e])), [evidence]);
  if (issues.length === 0) return null;
  return (
    <section className={cn("mt-6 border-t border-line-strong pt-4", className)} aria-label="Fact check issues" data-fact-issues tabIndex={-1} data-testid="fact-issues">
      <h3 className="flex items-center gap-2 text-base font-semibold text-fg">
        <TriangleAlert className="size-4 text-warn" aria-hidden />
        {factIssueSummary(issues.length)}
      </h3>
      <p className="mt-1 max-w-[72ch] text-sm leading-relaxed text-fg-3">The answer was checked against the cited evidence and GitHub metadata. Trust the corrections below over the sentences as written.</p>
      <ol className="mt-3 flex flex-col">
        {issues.map((issue, i) => (
          <li key={i} data-fact-issue={i} tabIndex={-1} className="grid grid-cols-[22px_1fr] gap-x-2 border-t border-line py-3 first:border-t-0 focus:outline-none focus-visible:outline-none [&:focus_.fact-detail]:underline">
            <span className="mono pt-0.5 text-xs text-fg-4 tnum">{i + 1}</span>
            <div className="min-w-0">
              <p className="label">{KIND_LABEL[issue.kind] ?? issue.kind}</p>
              <p className="fact-detail mt-0.5 text-base font-medium leading-snug text-fg decoration-fg-4 underline-offset-4">{issue.detail}</p>
              <blockquote className="mt-1.5 text-sm leading-relaxed text-fg-3">
                <span className="text-fg-4">Written as: </span>“{issue.claim.replace(/\*\*|__|`/g, "")}”
              </blockquote>
              {issue.evidence_refs.length > 0 && (
                <p className="mt-1.5 flex flex-wrap items-center gap-1 text-xs text-fg-4">
                  Evidence
                  {issue.evidence_refs.map((ref) => (
                    <CiteChip
                      key={ref}
                      refId={ref}
                      known={byRef.has(ref)}
                      onCite={(r) => {
                        const ev = byRef.get(r);
                        if (ev) open({ type: "evidence", evidence: ev });
                      }}
                    />
                  ))}
                </p>
              )}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

const COLLAPSE_ABOVE = 6;

/** Numbers straight from the database, so they can be compared with what the model wrote. */
export function RepoFactsTable({ facts, className, defaultOpen }: { facts: RepoFact[]; className?: string; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen ?? facts.length <= COLLAPSE_ABOVE);
  if (facts.length === 0) return null;
  return (
    <section className={cn("mt-6 border-t border-line pt-4", className)} aria-label="Repository facts" data-testid="repo-facts">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} className="inline-flex cursor-pointer items-center gap-1.5 text-left">
          {open ? <ChevronDown className="size-3.5 text-fg-3" aria-hidden /> : <ChevronRight className="size-3.5 text-fg-3" aria-hidden />}
          <h3 className="label !text-fg-2">Repository facts</h3>
          <span className="text-xs text-fg-4 tnum">{facts.length}</span>
        </button>
        <p className="text-xs text-fg-3">From GitHub metadata, not written by the model</p>
      </div>
      {open && (
        <div className="mt-2 overflow-x-auto">
          <table className="w-full min-w-[680px] border-collapse text-sm">
            <thead>
              <tr className="border-b border-line text-left">
                <th className="label py-1.5 pr-4 font-medium">Repository</th>
                <th className="label py-1.5 pr-4 text-right font-medium">Stars</th>
                <th className="label py-1.5 pr-4 text-right font-medium">Forks</th>
                <th className="label py-1.5 pr-4 text-right font-medium">Open issues</th>
                <th className="label py-1.5 pr-4 font-medium">License</th>
                <th className="label py-1.5 pr-4 font-medium">Last push</th>
                <th className="label py-1.5 font-medium">Maintenance</th>
              </tr>
            </thead>
            <tbody>
              {facts.map((f) => (
                <tr key={f.repo_id} className="border-b border-line">
                  <td className="py-1.5 pr-4">
                    <span className="inline-flex max-w-[280px] items-center gap-1.5">
                      <Link to={`/repo/${f.repo_id}`} className="mono truncate text-xs text-fg hover:underline">
                        {f.full_name}
                      </Link>
                      <a href={f.html_url} target="_blank" rel="noopener noreferrer" aria-label={`Open ${f.full_name} on GitHub`} className="shrink-0 text-fg-4 hover:text-fg">
                        <ExternalLink className="size-3" aria-hidden />
                      </a>
                    </span>
                  </td>
                  <td className="py-1.5 pr-4 text-right text-fg tnum">{formatNumber(f.stars)}</td>
                  <td className="py-1.5 pr-4 text-right text-fg-2 tnum">{formatNumber(f.forks)}</td>
                  <td className="py-1.5 pr-4 text-right text-fg-2 tnum">{formatNumber(f.open_issues)}</td>
                  <td className="py-1.5 pr-4 text-fg-2">{f.license ?? <span className="text-fg-4">none detected</span>}</td>
                  <td className="py-1.5 pr-4 text-fg-2 tnum" title={f.pushed_at ? timeAgo(f.pushed_at) : undefined}>
                    {f.pushed_at ? formatDate(f.pushed_at) : "—"}
                  </td>
                  <td className="py-1.5 text-fg-2">
                    {f.archived ? "Archived" : (MAINTENANCE_LABEL[f.maintenance] ?? f.maintenance)}
                    {f.fork && <span className="text-fg-4"> · fork</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

/** Everything that belongs directly under an answer: corrections first, then the facts. */
export function FactCheckDetails({
  report,
  evidence,
  className,
  showFacts = true,
}: {
  report: Pick<Report, "fact_check" | "fact_issues" | "facts"> | null | undefined;
  evidence: Evidence[];
  className?: string;
  /** Off where a comparison table already shows the same metadata. */
  showFacts?: boolean;
}) {
  if (!report) return null;
  const facts = showFacts ? report.facts : [];
  const issues = report.fact_check === "issues" ? report.fact_issues : [];
  if (issues.length === 0 && facts.length === 0) return null;
  return (
    <div className={className}>
      <FactIssueList issues={issues} evidence={evidence} />
      <RepoFactsTable facts={facts} />
    </div>
  );
}
