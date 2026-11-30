import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/api/client";
import { errorMessage } from "@/api/errors";
import { keys } from "@/api/queries";
import type { IndexProgress, Schedule } from "@/api/types";
import { ErrorState, Input, Skeleton, Switch } from "@/components/ui";
import { cn } from "@/lib/cn";
import { Link } from "react-router-dom";
import { EMBED_DEVICE_LABEL, formatNumber, formatRate, humanizeEta, INDEX_LEVEL_LABEL, JOB_LABEL, pct, slowCpuEmbedding, sortLevels, timeAgo } from "@/lib/format";
import { toast } from "@/state/stores";

/** Monochrome segmented bar: the accent marks finished work, neutrals mark the rest. */
export function IndexBar({ index }: { index: IndexProgress }) {
  const segments = [
    { key: "indexed", label: "Indexed", value: index.indexed, color: "var(--color-accent)" },
    { key: "indexing", label: "Indexing", value: index.indexing, color: "#b6bcc5" },
    { key: "queued", label: "Queued", value: index.queued, color: "#7b8491" },
    { key: "pending", label: "Pending", value: index.pending, color: "#4a515a" },
    { key: "skipped", label: "Skipped", value: index.skipped, color: "#30353b" },
    { key: "failed", label: "Failed", value: index.failed, color: "var(--color-danger)" },
  ];
  const total = Math.max(1, index.total);
  return (
    <div>
      <div className="flex h-2 w-full gap-px overflow-hidden rounded-full bg-line" role="img" aria-label={`Indexed ${index.indexed} of ${index.total} repositories`}>
        {segments.map((s) => (s.value > 0 ? <span key={s.key} style={{ width: `${(s.value / total) * 100}%`, background: s.color }} className="transition-[width] duration-500" /> : null))}
      </div>
      <ul className="mt-2.5 flex flex-wrap gap-x-5 gap-y-1">
        {segments.map((s) => (
          <li key={s.key} className="flex items-center gap-1.5 text-xs">
            <span className="size-2 rounded-[2px]" style={{ background: s.color }} aria-hidden />
            <span className="text-fg-3">{s.label}</span>
            <span className={cn("tnum", s.key === "failed" && s.value > 0 ? "font-medium text-fg" : "text-fg-2")}>{formatNumber(s.value)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** "README only 412 · Documentation 96 · Deep 3", shallowest level first. */
export function levelCounts(byLevel: Record<string, number>): string {
  return sortLevels(Object.keys(byLevel))
    .map((level) => `${INDEX_LEVEL_LABEL[level] ?? level} ${formatNumber(byLevel[level]!)}`)
    .join(" · ");
}

/** The facts of the embedding backlog as short phrases, for a one-line summary. */
export function embeddingSummary(index: IndexProgress): string[] {
  const out = [`${formatNumber(index.chunks_embedded)} of ${formatNumber(index.chunks)} passages embedded`];
  if (index.chunks_pending_embedding > 0) out.push(`${formatNumber(index.chunks_pending_embedding)} pending`);
  if (index.embed_device) out.push(`on ${EMBED_DEVICE_LABEL[index.embed_device] ?? index.embed_device}`);
  if (index.chunks_pending_embedding > 0) {
    const rate = formatRate(index.embed_rate_per_s);
    if (rate) out.push(rate);
    const eta = humanizeEta(index.embed_eta_seconds);
    if (eta) out.push(`${eta} left`);
  } else if (index.chunks > 0) out.push("up to date");
  return out;
}

/** Embedding backlog: how much is done, on what device, how fast, and how long it will take. */
export function EmbeddingProgress({ index, compact }: { index: IndexProgress; compact?: boolean }) {
  const pending = index.chunks_pending_embedding;
  const rate = formatRate(index.embed_rate_per_s);
  const eta = pending > 0 ? humanizeEta(index.embed_eta_seconds) : null;
  const slow = pending > 0 && slowCpuEmbedding(index.embed_device, index.embed_eta_seconds);
  const cpuNote = slow && (
    <p className="mt-2 max-w-[70ch] text-sm leading-relaxed text-fg-2" data-testid="embed-cpu-note">
      Embeddings are running on the CPU; see{" "}
      <Link to="/settings/diagnostics" className="link">
        Diagnostics
      </Link>{" "}
      for the GPU option.
    </p>
  );
  const capped = index.capped_repos > 0 && (
    <p className="mt-2 text-xs leading-relaxed text-fg-3" data-testid="capped-repos">
      {formatNumber(index.capped_repos)} repositor{index.capped_repos === 1 ? "y is" : "ies are"} capped at the passage limit for {index.capped_repos === 1 ? "its" : "their"} level.{" "}
      <Link to="/settings/indexing" className="link">
        Change the caps
      </Link>
    </p>
  );
  if (compact) {
    return (
      <div data-testid="embedding-progress">
        <p className="text-xs text-fg-3">{embeddingSummary(index).join(" · ")}</p>
        {cpuNote}
        {capped}
      </div>
    );
  }
  const items: [string, string, string?][] = [
    ["Embedded", formatNumber(index.chunks_embedded), `of ${formatNumber(index.chunks)} passages`],
    ["Pending", formatNumber(pending), pending > 0 ? "waiting for a vector" : "nothing waiting"],
    ["Device", index.embed_device ? (EMBED_DEVICE_LABEL[index.embed_device] ?? index.embed_device) : "—", index.embed_device ? undefined : "no embedding model loaded"],
    pending > 0 ? ["Rate", rate ?? "starting", eta ? `${eta} left` : "estimating time left"] : ["Status", "Up to date", "every passage has a vector"],
  ];
  return (
    <div data-testid="embedding-progress">
      <div className="h-1 w-full overflow-hidden rounded-full bg-line" role="progressbar" aria-label="Passages embedded" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct(index.chunks_embedded, index.chunks))}>
        <span className="block h-full bg-accent transition-[width] duration-500" style={{ width: `${pct(index.chunks_embedded, index.chunks)}%` }} />
      </div>
      <dl className="mt-3 grid grid-cols-2 gap-x-8 gap-y-4 sm:grid-cols-4">
        {items.map(([label, value, sub]) => (
          <div key={label}>
            <dt className="label">{label}</dt>
            <dd className="mt-0.5 text-lg font-semibold text-fg tnum" data-testid={`embed-${label === "Status" ? "rate" : label.toLowerCase()}`}>
              {value}
            </dd>
            {sub && <dd className="text-xs text-fg-3">{sub}</dd>}
          </div>
        ))}
      </dl>
      {cpuNote}
      {capped}
    </div>
  );
}

const SCHEDULE_LABEL: Record<string, string> = {
  sync_incremental: "Check for new stars",
  sync_full: "Full reconciliation",
  backup: "Back up the database",
  cleanup: "Clean up old data",
  refresh_metadata: "Refresh repository metadata",
};

export function ScheduleEditor() {
  const qc = useQueryClient();
  const schedules = useQuery({ queryKey: keys.schedules, queryFn: api.schedules });
  const patch = useMutation({
    mutationFn: ({ name, body }: { name: string; body: { interval_minutes?: number; enabled?: boolean } }) => api.patchSchedule(name, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: keys.schedules });
      qc.invalidateQueries({ queryKey: keys.sync });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (schedules.isLoading) return <Skeleton className="mt-2 h-24 w-full" />;
  if (schedules.isError) return <ErrorState className="mt-2" message={errorMessage(schedules.error)} onRetry={() => schedules.refetch()} />;
  const Row = ({ s }: { s: Schedule }) => {
    const hours = s.interval_minutes / 60;
    const [draft, setDraft] = useState(String(hours >= 1 ? Math.round(hours * 10) / 10 : s.interval_minutes));
    const unit = hours >= 1 ? "h" : "min";
    const commit = () => {
      const n = Number(draft);
      if (!Number.isFinite(n) || n <= 0) return setDraft(String(hours));
      const minutes = Math.max(5, Math.round(unit === "h" ? n * 60 : n));
      if (minutes !== s.interval_minutes) patch.mutate({ name: s.name, body: { interval_minutes: minutes } });
    };
    return (
      <li className="grid grid-cols-[1fr_auto_auto] items-center gap-x-4 border-b border-line py-2.5">
        <div className="min-w-0">
          <p className="truncate text-sm font-medium text-fg">{SCHEDULE_LABEL[s.job_type] ?? JOB_LABEL[s.job_type] ?? s.name}</p>
          <p className="truncate text-xs text-fg-3" title={s.job_type === "sync_full" ? "Walks the whole starred list; detects unstars and renames" : undefined}>
            {s.enabled ? (s.next_run_at ? `Next ${timeAgo(s.next_run_at)}` : "Scheduled") : "Paused"}
            {s.last_run_at ? ` · last ran ${timeAgo(s.last_run_at)}` : " · never ran"}
          </p>
        </div>
        <label className="flex items-center gap-1.5 text-xs text-fg-3">
          every
          <Input value={draft} onChange={(e) => setDraft(e.target.value)} onBlur={commit} onKeyDown={(e) => e.key === "Enter" && commit()} inputMode="decimal" aria-label={`Interval for ${s.name} in ${unit}`} className="!h-7 !w-16 text-right text-xs" />
          {unit}
        </label>
        <Switch checked={s.enabled} onChange={(enabled) => patch.mutate({ name: s.name, body: { enabled } })} label={`Enable ${s.name}`} />
      </li>
    );
  };
  return (
    <ul className="mt-1">
      {(schedules.data ?? []).map((s) => (
        <Row key={s.name} s={s} />
      ))}
    </ul>
  );
}

