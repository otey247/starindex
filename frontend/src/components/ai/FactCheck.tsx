/**
 * Checks of a generated answer, and the repository facts it was checked against.
 *
 * Two checks report here. The fact check is deterministic: figures, comparisons, licenses,
 * dates and maintenance claims against the evidence and GitHub metadata. The support check
 * asks a small local model whether each cited sentence is backed by the passage it cites.
 * The facts table is rendered from GitHub metadata and never from model output.
 */
import { ChevronDown, ChevronRight, ExternalLink, ShieldCheck, TriangleAlert } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import type { Evidence, FactIssue, RepoFact, Report, SupportIssue } from "@/api/types";
import { CiteChip } from "@/components/Markdown";
import { Tooltip } from "@/components/ui";
import { cn } from "@/lib/cn";
import { formatDate, formatNumber, MAINTENANCE_LABEL, timeAgo } from "@/lib/format";
import { useEvidenceViewer } from "@/state/stores";

export const FACT_CHECK_EXPLAINER = "Figures, comparisons, licenses, dates and maintenance claims agree with the evidence. Other claims rest on their citations.";
export const SUPPORT_EXPLAINER = "Judged by a small local model, which can be wrong. Each passage is one click away: open the citation and read it.";

export type CheckedReport = Pick<Report, "fact_check" | "fact_issues" | "support_check" | "support_issues" | "support_checked" | "support_note">;

/** Older or partial reports may lack the support fields; treat them as "not run". */
function support(report: Partial<CheckedReport>) {
  const issues = report.support_check === "issues" ? (report.support_issues ?? []) : [];
  return { state: report.support_check ?? "not_run", issues, checked: report.support_checked ?? 0, note: report.support_note ?? null };
}

export function factIssueSummary(n: number): string {
  return `${n} statement${n === 1 ? "" : "s"} disagree${n === 1 ? "s" : ""} with the data`;
}

export function supportIssueSummary(n: number, joined = false): string {
  return joined ? `${n} not backed by the cited passage` : `${n} statement${n === 1 ? "" : "s"} not backed by the cited passage`;
}

export function supportPassedSummary(n: number): string {
  return `${n} cited statement${n === 1 ? "" : "s"} checked against ${n === 1 ? "its passage" : "their passages"}`;
}

/** Contradictions are the stronger finding, so they come first. */
export function orderedSupportIssues(issues: SupportIssue[]): SupportIssue[] {
  return [...issues.filter((i) => i.verdict === "contradicted"), ...issues.filter((i) => i.verdict !== "contradicted")];
}

/** Sentences to annotate in the answer, in the order the issue list numbers them. */
export function issueClaims(report: Partial<CheckedReport> | null | undefined): string[] {
  if (!report) return [];
  const facts = report.fact_check === "issues" ? (report.fact_issues ?? []) : [];
  return [...facts.map((i) => i.claim), ...orderedSupportIssues(support(report).issues).map((i) => i.claim)];
}

/** A report can be regenerated once, and only when a check found something to correct. */
export function canRevise(report: Pick<Report, "status" | "fact_issues" | "support_issues" | "unsupported" | "revision_of" | "revised_by"> | null | undefined): boolean {
  if (!report || report.status !== "completed") return false;
  if (report.revision_of != null || report.revised_by != null) return false;
  return (report.fact_issues?.length ?? 0) + (report.support_issues?.length ?? 0) + (report.unsupported?.length ?? 0) > 0;
}

/** Scroll to an issue (or the list) inside the nearest answer, so several answers on a page don't collide. */
export function jumpToFactIssue(from: Element | null, index?: number): void {
  const scope = from?.closest("[data-fact-scope]") ?? document;
  const target = scope.querySelector<HTMLElement>(index === undefined ? "[data-fact-issues]" : `[data-fact-issue="${index}"]`) ?? scope.querySelector<HTMLElement>("[data-fact-issues]");
  if (!target) return;
  target.scrollIntoView?.({ behavior: "smooth", block: "center" });
  target.focus?.({ preventScroll: true });
}

/** One compact line for the answer header. Renders nothing when no check ran. */
export function FactCheckStatus({ report, className }: { report: Partial<CheckedReport> | null | undefined; className?: string }) {
  if (!report) return null;
  const sup = support(report);
  const factState = report.fact_check ?? "not_run";
  const factIssues = factState === "issues" ? (report.fact_issues?.length ?? 0) : 0;
  const parts: ReactNode[] = [];
  if (factState === "passed") {
    parts.push(
      <Tooltip key="fact" content={<span className="block max-w-[300px] leading-relaxed">{FACT_CHECK_EXPLAINER}</span>}>
        <span tabIndex={0} className="inline-flex cursor-help items-center gap-1.5 text-xs font-medium text-fg-2" data-testid="fact-check-status" data-state="passed" aria-label={`Fact check passed. ${FACT_CHECK_EXPLAINER}`}>
          <ShieldCheck className="size-3.5 text-accent" aria-hidden />
          Fact check passed
        </span>
      </Tooltip>,
    );
  }
  if (factIssues > 0 || sup.issues.length > 0) {
    const text = factIssues > 0 ? [factIssueSummary(factIssues), sup.issues.length ? supportIssueSummary(sup.issues.length, true) : null].filter(Boolean).join(" · ") : supportIssueSummary(sup.issues.length);
    parts.push(
      <button
        key="issues"
        type="button"
        onClick={(e) => jumpToFactIssue(e.currentTarget)}
        className="inline-flex cursor-pointer items-center gap-1.5 text-left text-xs font-semibold text-fg underline-offset-4 hover:underline"
        data-testid={factIssues > 0 ? "fact-check-status" : "support-check-status"}
        data-state="issues"
      >
        <TriangleAlert className="size-3.5 shrink-0 text-warn" aria-hidden />
        {text}
      </button>,
    );
  }
  if (sup.state === "passed" && sup.checked > 0) {
    parts.push(
      <Tooltip key="support" content={<span className="block max-w-[300px] leading-relaxed">Each cited sentence was compared with the passage it cites. {SUPPORT_EXPLAINER}</span>}>
        <span tabIndex={0} className="cursor-help text-xs text-fg-3" data-testid="support-check-status" data-state="passed">
          {supportPassedSummary(sup.checked)}
        </span>
      </Tooltip>,
    );
  }
  if (sup.note) {
    parts.push(
      <span key="note" className="text-xs text-fg-4" data-testid="support-check-note">
        Passage support not checked: {sup.note}
      </span>,
    );
  }
  if (parts.length === 0) return null;
  return <span className={cn("inline-flex flex-wrap items-center gap-x-3 gap-y-1", className)}>{parts}</span>;
}

const KIND_LABEL: Record<FactIssue["kind"], string> = { number: "Figure", comparison: "Comparison", license: "License", date: "Date", maintenance: "Maintenance" };
const VERDICT_LABEL: Record<SupportIssue["verdict"], string> = { contradicted: "Contradicted by the passage", unsupported: "Not found in the passage" };

function IssueItem({ index, label, detail, claim, refs, evidence }: { index: number; label: string; detail: string; claim: string; refs: string[]; evidence: Map<string, Evidence> }) {
  const open = useEvidenceViewer((s) => s.open);
  return (
    <li data-fact-issue={index} tabIndex={-1} className="grid grid-cols-[22px_1fr] gap-x-2 border-t border-line py-3 first:border-t-0 focus:outline-none [&:focus_.fact-detail]:underline">
      <span className="mono pt-0.5 text-xs text-fg-4 tnum">{index + 1}</span>
      <div className="min-w-0">
        <p className="label">{label}</p>
        <p className="fact-detail mt-0.5 text-base font-medium leading-snug text-fg decoration-fg-4 underline-offset-4">{detail}</p>
        <blockquote className="mt-1.5 text-sm leading-relaxed text-fg-3">
          <span className="text-fg-4">Written as: </span>“{claim.replace(/\*\*|__|`/g, "")}”
        </blockquote>
        {refs.length > 0 && (
          <p className="mt-1.5 flex flex-wrap items-center gap-1 text-xs text-fg-4">
            Evidence
            {refs.map((ref) => (
              <CiteChip
                key={ref}
                refId={ref}
                known={evidence.has(ref)}
                onCite={(r) => {
                  const ev = evidence.get(r);
                  if (ev) open({ type: "evidence", evidence: ev });
                }}
              />
            ))}
          </p>
        )}
      </div>
    </li>
  );
}

/**
 * The corrections, most important text first: what the data says, then the sentence as
 * written. Fact issues come first; statements the cited passage does not back follow under
 * their own heading. `action` sits between the list and whatever follows (the regenerate button).
 */
export function FactIssueList({
  issues,
  supportIssues = [],
  evidence,
  className,
  action,
}: {
  issues: FactIssue[];
  supportIssues?: SupportIssue[];
  evidence: Evidence[];
  className?: string;
  action?: ReactNode;
}) {
  const byRef = useMemo(() => new Map(evidence.map((e) => [e.ref, e])), [evidence]);
  const ordered = useMemo(() => orderedSupportIssues(supportIssues), [supportIssues]);
  if (issues.length === 0 && ordered.length === 0) return action ? <div className={cn("mt-6 border-t border-line pt-4", className)}>{action}</div> : null;
  return (
    <section className={cn("mt-6 border-t border-line-strong pt-4", className)} aria-label="Answer check issues" data-fact-issues tabIndex={-1} data-testid="fact-issues">
      {issues.length > 0 && (
        <div data-testid="fact-issue-group">
          <h3 className="flex items-center gap-2 text-base font-semibold text-fg">
            <TriangleAlert className="size-4 text-warn" aria-hidden />
            {factIssueSummary(issues.length)}
          </h3>
          <p className="mt-1 max-w-[72ch] text-sm leading-relaxed text-fg-3">The answer was checked against the cited evidence and GitHub metadata. Trust the corrections below over the sentences as written.</p>
          <ol className="mt-3 flex flex-col">
            {issues.map((issue, i) => (
              <IssueItem key={i} index={i} label={KIND_LABEL[issue.kind] ?? issue.kind} detail={issue.detail} claim={issue.claim} refs={issue.evidence_refs} evidence={byRef} />
            ))}
          </ol>
        </div>
      )}
      {ordered.length > 0 && (
        <div className={cn(issues.length > 0 && "mt-5 border-t border-line pt-4")} data-testid="support-issue-group">
          <h3 className="flex items-center gap-2 text-base font-semibold text-fg">
            <TriangleAlert className="size-4 text-warn" aria-hidden />
            Not backed by the cited passage
            <span className="text-sm font-normal text-fg-3 tnum">{ordered.length}</span>
          </h3>
          <p className="mt-1 max-w-[72ch] text-sm leading-relaxed text-fg-3">{SUPPORT_EXPLAINER}</p>
          <ol className="mt-3 flex flex-col">
            {ordered.map((issue, i) => (
              <IssueItem key={i} index={issues.length + i} label={VERDICT_LABEL[issue.verdict] ?? issue.verdict} detail={issue.detail} claim={issue.claim} refs={issue.evidence_refs} evidence={byRef} />
            ))}
          </ol>
        </div>
      )}
      {action && <div className="mt-2 border-t border-line pt-4">{action}</div>}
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
  action,
}: {
  report: (Partial<CheckedReport> & Pick<Report, "facts">) | null | undefined;
  evidence: Evidence[];
  className?: string;
  /** Off where a comparison table already shows the same metadata. */
  showFacts?: boolean;
  /** Shown with the issues, e.g. the regenerate control. */
  action?: ReactNode;
}) {
  if (!report) return null;
  const issues = report.fact_check === "issues" ? (report.fact_issues ?? []) : [];
  const supportIssues = support(report).issues;
  const facts = showFacts ? (report.facts ?? []) : [];
  if (issues.length === 0 && supportIssues.length === 0 && facts.length === 0 && !action) return null;
  return (
    <div className={className}>
      <FactIssueList issues={issues} supportIssues={supportIssues} evidence={evidence} action={action} />
      <RepoFactsTable facts={facts} />
    </div>
  );
}
