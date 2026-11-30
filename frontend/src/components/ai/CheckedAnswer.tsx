/**
 * A finished (or streaming) answer with its checks, and the one-time "regenerate with
 * corrections" flow. After a regeneration both versions stay available behind a switch;
 * each shows its own check results.
 */
import { useQueryClient } from "@tanstack/react-query";
import { RefreshCw, Square } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/api/client";
import type { Evidence, Report, RouteOverride } from "@/api/types";
import { Button, ProgressBar, Segmented } from "@/components/ui";
import { canRevise, FactCheckDetails, FactCheckStatus, issueClaims } from "./FactCheck";
import { ProviderErrorPanel, useCloudGate } from "./ModelControls";
import { CitedAnswer } from "./ReportView";
import { useAiStream } from "./useAiStream";

export type AnswerView = "original" | "corrected";

/** How many statements of a report still fail a check. */
export function openIssueCount(report: Pick<Report, "fact_issues" | "support_issues" | "unsupported"> | null | undefined): number {
  if (!report) return 0;
  return (report.fact_issues?.length ?? 0) + (report.support_issues?.length ?? 0) + (report.unsupported?.length ?? 0);
}

export function CheckedAnswer({
  report,
  text,
  evidence,
  streaming,
  showFacts = true,
  route: routeProp,
  transform,
  onShown,
}: {
  /** The finished report; null while the original answer is still streaming. */
  report: Report | null | undefined;
  text: string;
  evidence: Evidence[];
  streaming?: boolean;
  showFacts?: boolean;
  /** Model for the regeneration. By default the one that wrote the original. */
  route?: RouteOverride | null;
  /** Applied to answer text before rendering (the comparison narrative strips its table). */
  transform?: (text: string) => string;
  /** Tells the page which version is on screen, e.g. to show its evidence. */
  onShown?: (report: Report | null) => void;
}) {
  const qc = useQueryClient();
  const route = routeProp !== undefined ? routeProp : report?.provider_id && report.model ? { provider_id: report.provider_id, model: report.model } : null;
  const revise = useAiStream();
  const gate = useCloudGate(route);
  const [view, setView] = useState<AnswerView>("original");
  const rs = revise.state;
  const started = rs.phase !== "idle";
  const revising = rs.phase === "running";
  const corrected = rs.phase === "done" ? rs.report : null;
  const showCorrected = started && view === "corrected";
  const fmt = transform ?? ((t: string) => t);

  const start = (force = false) => {
    if (!report) return;
    gate.run((confirmCloud) => {
      setView("corrected");
      revise.start((opts) => api.streamRevise(report.id, { route, confirm_cloud: confirmCloud }, opts));
    }, force);
  };

  // The server can still ask for consent before sending content to a cloud model.
  useEffect(() => {
    if (rs.phase === "error" && rs.error?.kind === "confirmation_required") start(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rs.phase, rs.error?.kind]);

  useEffect(() => {
    if (!corrected || !report) return;
    qc.invalidateQueries({ queryKey: ["reports"] });
    qc.invalidateQueries({ queryKey: ["report", report.id] });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [corrected?.id]);

  useEffect(() => {
    onShown?.(showCorrected ? corrected : (report ?? null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showCorrected, corrected?.id, report?.id]);

  const shown = showCorrected ? corrected : report;
  const shownEvidence = showCorrected && (corrected?.evidence.length || rs.evidence.length) ? (corrected?.evidence.length ? corrected.evidence : rs.evidence) : evidence;
  const remaining = openIssueCount(corrected);

  const action =
    !showCorrected && report && canRevise(report) && !corrected && !revising ? (
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2" data-testid="revise-action">
        <Button icon={<RefreshCw className="size-3.5" />} onClick={() => start()}>
          Regenerate with corrections
        </Button>
        <p className="text-sm text-fg-3">One new version with these corrections supplied. The original is kept.</p>
      </div>
    ) : showCorrected && corrected && remaining > 0 ? (
      <p className="max-w-[72ch] text-sm leading-relaxed text-fg-2" data-testid="revise-remaining">
        The corrected version still has {remaining} statement{remaining === 1 ? "" : "s"} that {remaining === 1 ? "does" : "do"} not pass the checks. A report is regenerated only once, so treat the corrections above as the answer.
      </p>
    ) : undefined;

  return (
    <div data-testid="checked-answer" data-view={showCorrected ? "corrected" : "original"}>
      {started && (
        <div className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-2">
          <Segmented
            label="Answer version"
            size="sm"
            value={view}
            onChange={setView}
            options={[
              { value: "original", label: "Original" },
              { value: "corrected", label: "Corrected" },
            ]}
          />
          {revising && (
            <>
              <span className="text-xs text-fg-3" role="status">
                {rs.status?.message ?? "Writing the corrected version…"}
              </span>
              <Button size="sm" variant="ghost" icon={<Square className="size-3" />} onClick={revise.cancel}>
                Stop
              </Button>
            </>
          )}
          {corrected && (
            <Link to={`/reports/${corrected.id}`} className="text-xs text-fg-3 hover:text-fg">
              Open the corrected report
            </Link>
          )}
        </div>
      )}

      {!streaming && !(showCorrected && !corrected) && <FactCheckStatus report={shown} className="mb-3" />}

      {showCorrected ? (
        <>
          {revising && !rs.text && <ProgressBar className="max-w-[280px]" label="Writing the corrected version" />}
          {rs.text && <CitedAnswer text={fmt(rs.text)} evidence={shownEvidence} streaming={revising} issues={corrected ? issueClaims(corrected) : undefined} />}
          {rs.phase === "cancelled" && <p className="mt-3 text-sm text-fg-3">Stopped before the corrected version was finished. The original is unchanged.</p>}
          {rs.phase === "error" && rs.error && rs.error.kind !== "confirmation_required" && <ProviderErrorPanel className="mt-3" error={rs.error} alternatives={rs.alternatives} onRetry={() => start()} />}
        </>
      ) : (
        <CitedAnswer text={fmt(text)} evidence={evidence} streaming={streaming} issues={!streaming && report ? issueClaims(report) : undefined} />
      )}

      {!streaming && shown && <FactCheckDetails report={shown} evidence={shownEvidence} showFacts={showFacts} action={action} />}
      {gate.dialog}
    </div>
  );
}
