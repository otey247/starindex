import { useQueryClient } from "@tanstack/react-query";
import { ArrowUp, Cloud, FlaskConical, HardDrive, History, MessagesSquare, Mic, MicOff, Paperclip, Plus, Settings2, Square, Volume2 } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "@/api/client";
import { errorMessage } from "@/api/errors";
import { useModelOptions, useRepo } from "@/api/queries";
import type { Conversation, ConversationAttachment, ProviderErrorInfo, ReasoningEffort, Report, RouteOverride } from "@/api/types";
import { ModelPicker, ProviderErrorPanel, UsageLine, useCloudGate, useProviderName } from "@/components/ai/ModelControls";
import { CheckedAnswer } from "@/components/ai/CheckedAnswer";
import { ConversationFiles, ConversationHistory } from "@/components/ai/ConversationTools";
import { useConversationVoice } from "@/components/ai/useConversationVoice";
import { EvidenceAside, ReportActions } from "@/components/ai/ReportView";
import { IDLE_STREAM, useAiStream, type AiStreamState } from "@/components/ai/useAiStream";
import { Button, Chip, ProgressBar } from "@/components/ui";
import { cn } from "@/lib/cn";
import { toast } from "@/state/stores";

interface Turn {
  id: string;
  question: string;
  state: AiStreamState;
  attachments: ConversationAttachment[];
}

const STARTERS = [
  "Which of my starred repositories are relevant to AI governance and observability?",
  "What have I starred that could help build a Sims-style 3D house builder?",
  "Which projects offer semantic search without requiring a cloud service?",
  "Find Python libraries I starred that can process PDFs locally.",
];

function restoredTurns(conversation: Conversation): Turn[] {
  return conversation.turns.map((turn) => ({
    id: turn.key, question: turn.question, attachments: turn.attachments,
    state: {
      ...IDLE_STREAM, phase: turn.report ? "done" : turn.error ? "error" : "cancelled",
      text: turn.report?.answer_md ?? "", report: turn.report ?? null, reportId: turn.report?.id ?? null,
      evidence: turn.report?.evidence ?? turn.evidence ?? [], error: (turn.error as ProviderErrorInfo | null) ?? null,
    },
  }));
}

function TurnView({
  turn,
  threadId,
  retryable,
  onRead,
  speaking,
  onRetry,
  onSwitch,
  onReport,
  selected,
  onSelect,
}: {
  turn: Turn;
  threadId: number | null;
  retryable: boolean;
  onRead?: (text: string) => void;
  speaking: boolean;
  onRetry: () => void;
  onSwitch: (route: RouteOverride) => void;
  onReport: (report: Report) => void;
  selected: boolean;
  onSelect: () => void;
}) {
  const s = turn.state;
  const providerName = useProviderName();
  const running = s.phase === "running";
  const evidence = s.evidence;
  // After a regeneration the actions and notes below follow the version on screen.
  const [shown, setShown] = useState<Report | null>(null);
  const shownReport = shown ?? s.report;
  const providerId = s.status?.provider_id ?? shownReport?.provider_id;
  const model = s.status?.model ?? shownReport?.model;
  return (
    <article className={cn("border-b border-line py-6", !selected && "opacity-90")} onMouseDown={onSelect} data-testid="ask-turn" data-fact-scope>
      <h2 className="text-xl font-semibold leading-snug text-fg">{turn.question}</h2>
      {turn.attachments.length > 0 && <div className="mt-2"><ConversationFiles threadId={threadId} files={turn.attachments} /></div>}

      {(providerId || running) && (
        <p className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-3">
          {s.status && (s.status.is_cloud ? <Cloud className="size-3.5" aria-hidden /> : <HardDrive className="size-3.5" aria-hidden />)}
          {providerId && <span className="font-medium text-fg-2">{s.status?.provider_name ?? providerName(providerId)}</span>}
          {model && <span className="mono">{model}</span>}
          {typeof shownReport?.data?.reasoning_effort === "string" && <span>· Reasoning {shownReport.data.reasoning_effort}</span>}
          {running && <span>· {s.status?.message ?? "Retrieving evidence…"}</span>}
          {s.phase === "cancelled" && <span>· stopped</span>}
        </p>
      )}

      {running && !s.text && <ProgressBar className="mt-3 max-w-[280px]" label="Generating answer" />}
      {s.notices.map((n) => (
        <p key={n} className="mt-2 text-xs text-fg-3">
          {n}
        </p>
      ))}

      {s.text && (
        <div className="mt-4">
          <CheckedAnswer report={s.phase === "done" ? s.report : null} text={s.text} evidence={evidence} streaming={running} onShown={setShown} />
        </div>
      )}

      {s.phase === "error" && s.error && s.error.kind === "not_configured" && (
        <div className="mt-3 max-w-[70ch] text-base leading-relaxed text-fg-2" role="status" data-testid="ask-evidence-only">
          <p>
            <span className="font-semibold text-fg">No answer was written because no model is configured.</span>{" "}
            {evidence.length > 0
              ? `Retrieval still ran: the ${evidence.length} most relevant passages from your library are in the evidence panel, each with its source file, lines and commit.`
              : "Retrieval still ran, but nothing in your library matched this question."}
          </p>
          <Link to="/settings/models" className="link mt-1.5 inline-block text-sm">
            Configure a model to get written answers
          </Link>
        </div>
      )}
      {s.phase === "error" && s.error && s.error.kind !== "not_configured" && (
        <div className="mt-4">
          <ProviderErrorPanel
            error={s.error}
            alternatives={s.alternatives}
            onRetry={retryable ? onRetry : undefined}
            onSwitch={retryable ? (opt) => onSwitch({ provider_id: opt.provider_id, model: opt.default_model ?? "" }) : undefined}
          />
        </div>
      )}

      {retryable && s.phase === "cancelled" && (
        <Button className="mt-2" variant="secondary" onClick={onRetry}>Retry message</Button>
      )}

      {s.phase === "done" && shownReport && (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
          <ReportActions report={shownReport} onChanged={(r) => (shown && r.id === shown.id ? setShown(r) : onReport(r))} />
          {onRead && <Button variant="ghost" icon={speaking ? <Square className="size-3.5" /> : <Volume2 className="size-4" />}
            onClick={() => onRead(shownReport.answer_md)}>
            {speaking ? "Stop reading" : "Read aloud"}
          </Button>}
          <UsageLine usage={shownReport.usage} />
        </div>
      )}
      {s.phase === "done" && shownReport && shownReport.warnings.length > 0 && (
        <ul className="mt-3 flex flex-col gap-1 text-sm text-fg-3">
          {shownReport.warnings.map((w, i) => (
            <li key={i}>· {w}</li>
          ))}
        </ul>
      )}
    </article>
  );
}

export default function AskPage() {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const requestedThread = Number(params.get("thread")) || null;
  const repoId = Number(params.get("repo")) || null;
  const scopedRepo = useRepo(repoId ?? Number.NaN);
  const options = useModelOptions();
  const queries = useQueryClient();
  const [route, setRoute] = useState<RouteOverride | null>(null);
  const [reasoningEffort, setReasoningEffort] = useState<ReasoningEffort | null>(null);
  const gate = useCloudGate(route, "Your question, recent conversation messages, retrieved repository passages, and relevant uploaded files and images");
  const stream = useAiStream();
  const [threadId, setThreadId] = useState<number | null>(null);
  const [history, setHistory] = useState<Turn[]>([]);
  const [current, setCurrent] = useState<Omit<Turn, "state"> | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [drafts, setDrafts] = useState<ConversationAttachment[]>([]);
  const [showHistory, setShowHistory] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const active = useRef<number | null>(null);
  const epoch = useRef(0);
  const pendingCreation = useRef<Promise<number> | null>(null);
  const consentRetried = useRef<string | null>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const autoRan = useRef(false);
  const voice = useConversationVoice((text) => setDraft((value) => [value.trimEnd(), text].filter(Boolean).join(" ").slice(0, 4000)));

  const liveTurn: Turn | null = current ? { ...current, state: stream.state } : null;
  const turns = liveTurn ? [...history, liveTurn] : history;
  const selected = turns.find((t) => t.id === selectedId) ?? turns[turns.length - 1] ?? null;
  const running = stream.state.phase === "running";
  const working = running || uploading || preparing || restarting || threadId !== requestedThread;
  const configured = !options.data || gate.effective.configured;

  function showThread(id: number | null, scoped: number | null, replace = false) {
    const next = new URLSearchParams();
    if (id) next.set("thread", String(id));
    if (scoped) next.set("repo", String(scoped));
    setParams(next, { replace });
  }

  function activate(saved?: Conversation, question = "") {
    epoch.current++;
    pendingCreation.current = null;
    consentRetried.current = null;
    active.current = saved?.id ?? null;
    setThreadId(active.current);
    stream.reset();
    gate.cancel();
    voice.reset();
    setHistory(saved ? restoredTurns(saved) : []);
    setCurrent(null);
    setSelectedId(null);
    setDraft(question);
    setDrafts(saved?.drafts ?? []);
  }

  useEffect(() => {
    if (requestedThread === active.current) return;
    if (!requestedThread) {
      activate();
      return;
    }
    let cancelled = false;
    api.conversation(requestedThread).then((saved) => {
      if (cancelled) return;
      activate(saved);
      if (saved.repo_id !== repoId) showThread(saved.id, saved.repo_id, true);
      requestAnimationFrame(() => endRef.current?.scrollIntoView({ block: "end" }));
    }).catch((err) => {
      if (cancelled) return;
      toast.error(errorMessage(err));
      activate();
      showThread(null, null, true);
    });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [requestedThread]);

  async function ensureThread() {
    if (active.current) return active.current;
    if (pendingCreation.current) return pendingCreation.current;
    const generation = epoch.current;
    const pending = api.createConversation(repoId).then((saved) => {
      if (epoch.current !== generation) throw new Error("The active conversation changed.");
      active.current = saved.id;
      setThreadId(saved.id);
      showThread(saved.id, saved.repo_id, true);
      void queries.invalidateQueries({ queryKey: ["conversations"] });
      return saved.id;
    });
    pendingCreation.current = pending;
    try {
      return await pending;
    } finally {
      if (pendingCreation.current === pending) pendingCreation.current = null;
    }
  }

  async function upload(files: File[]) {
    if (working || !files.length) return;
    if (files.length + drafts.length > 4 || files.some((file) => !file.size || file.size > 5 * 1024 * 1024)) {
      toast.error("Choose up to four non-empty files, each no larger than 5 MB.");
      return;
    }
    setUploading(true);
    const generation = epoch.current;
    try {
      const id = await ensureThread();
      for (const file of files) {
        if (epoch.current !== generation) break;
        const uploaded = await api.uploadConversationFile(id, file);
        if (epoch.current === generation) setDrafts((items) => [...items, uploaded]);
      }
    } catch (err) {
      if (epoch.current === generation) toast.error(errorMessage(err));
    } finally {
      setUploading(false);
    }
  }

  async function removeFile(file: ConversationAttachment) {
    const id = active.current;
    if (!id || working) return;
    setUploading(true);
    try {
      await api.removeConversationDraft(id, file.id);
      if (active.current === id) setDrafts((items) => items.filter((item) => item.id !== file.id));
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setUploading(false);
    }
  }

  function newConversation(scoped = repoId) {
    activate();
    setShowHistory(false);
    showThread(null, scoped);
    requestAnimationFrame(() => inputRef.current?.focus());
  }

  async function restart(id: number) {
    const generation = epoch.current;
    setRestarting(true);
    try {
      const restarted = await api.restartConversation(id);
      if (epoch.current !== generation) return;
      activate(restarted.conversation, restarted.question);
      showThread(restarted.conversation.id, restarted.conversation.repo_id);
      setShowHistory(false);
      void queries.invalidateQueries({ queryKey: ["conversations"] });
      requestAnimationFrame(() => inputRef.current?.focus());
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setRestarting(false);
    }
  }

  const ask = (question: string, useRoute = route, retry?: Turn, forceConsent = false) => {
    const q = question.trim();
    if (!q || working || voice.listening) return;
    const generation = epoch.current;
    const effort = useRoute === route ? reasoningEffort : null;
    const start = async (confirmCloud: boolean) => {
      if (generation !== epoch.current) return;
      setPreparing(true);
      try {
        const thread = await ensureThread();
        if (generation !== epoch.current) return;
        const id = retry?.id ?? crypto.getRandomValues(new Uint32Array(4)).join("-");
        const attachments = retry?.attachments ?? drafts;
        if (retry) setHistory((items) => items.filter((turn) => turn.id !== id));
        else {
          if (liveTurn) setHistory((items) => [...items, liveTurn]);
          setDrafts([]);
          setDraft("");
        }
        setCurrent({ id, question: q, attachments });
        setSelectedId(id);
        void stream.start((opts) => api.streamConversation(thread, {
          key: id, question: q, attachment_ids: attachments.map((file) => file.id), route: useRoute,
          reasoning_effort: effort, confirm_cloud: confirmCloud,
        }, opts)).finally(() => queries.invalidateQueries({ queryKey: ["conversations"] }));
        requestAnimationFrame(() => endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" }));
      } catch (err) {
        if (generation === epoch.current) toast.error(errorMessage(err));
      } finally {
        setPreparing(false);
      }
    };
    gate.run((confirmed) => void start(confirmed), forceConsent, useRoute);
  };

  // A stream that asks for confirmation (server-side check) re-opens the consent dialog.
  useEffect(() => {
    if (stream.state.phase === "error" && stream.state.error?.kind === "confirmation_required" && liveTurn && consentRetried.current !== liveTurn.id) {
      consentRetried.current = liveTurn.id;
      ask(liveTurn.question, route, liveTurn, true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stream.state.phase, stream.state.error?.kind]);

  // Arriving with ?q= runs the question once.
  useEffect(() => {
    const q = params.get("q");
    if (!q) {
      autoRan.current = false;
    } else if (!autoRan.current && options.data && !working) {
      autoRan.current = true;
      const next = new URLSearchParams(params);
      next.delete("q");
      setParams(next, { replace: true });
      ask(q);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params, options.data, working]);

  const evidence = useMemo(() => {
    if (!selected) return [];
    return selected.state.evidence;
  }, [selected]);

  return (
    <div className="mx-auto grid h-full w-full max-w-[1500px] grid-rows-[minmax(0,1fr)] gap-x-10 px-4 md:px-8 grid-cols-1 xl:grid-cols-[minmax(0,1fr)_400px]">
      <section className="flex min-h-0 min-w-0 flex-col" aria-label="Conversation">
        <header className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-b border-line py-4">
          <div className="min-w-0">
            <h1 className="text-2xl font-semibold text-fg">Ask AI</h1>
            <p className="mt-0.5 text-sm text-fg-3">Chat about your starred repositories and the files you bring.</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <ModelPicker value={route} disabled={working} reasoning={{ value: reasoningEffort, onChange: setReasoningEffort }}
              onChange={(next) => { setRoute(next); setReasoningEffort(null); }} />
            <Button variant="ghost" onClick={() => setShowHistory(true)} disabled={working} icon={<History className="size-4" />}>
              History
            </Button>
            <Button variant="ghost" onClick={() => newConversation()} disabled={working} aria-label="New conversation" title="New conversation"
              icon={<Plus className="size-4" />} />
          </div>
        </header>

        {repoId && (
          <div className="flex items-center gap-2 border-b border-line py-2 text-sm text-fg-3">
            Scoped to
            <Chip
              onRemove={working ? undefined : () => newConversation(null)}
            >
              {scopedRepo.data?.full_name ?? `repository #${repoId}`}
            </Chip>
          </div>
        )}

        {!configured && (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line py-3 text-sm" role="status">
            <Settings2 className="size-4 shrink-0 text-fg-3" aria-hidden />
            <p className="min-w-0 flex-1 text-fg-2">
              <span className="font-medium text-fg">No model is configured.</span> Ask AI needs a local or cloud model. Until then you still get the retrieved evidence for any question, and Search works fully.
            </p>
            <Link to="/settings/models" className="inline-flex h-7 items-center rounded-sm bg-accent-solid px-2.5 text-xs font-medium text-white hover:bg-accent-solid-hover">
              Configure a model
            </Link>
          </div>
        )}

        <div className="min-h-0 flex-1 overflow-y-auto">
          {turns.length === 0 ? (
            <div className="max-w-[760px] py-10 animate-rise">
              <MessagesSquare className="size-6 text-fg-4" aria-hidden />
              <h2 className="mt-3 text-xl font-semibold text-fg">
                {repoId && scopedRepo.data ? `Ask about ${scopedRepo.data.full_name}` : "Ask a question about what you have starred"}
              </h2>
              <p className="mt-1.5 max-w-[62ch] text-base leading-relaxed text-fg-3">
                Ask follow-up questions, attach files for context, or dictate a message. Repository answers include citations to indexed sources.
              </p>
              {!repoId && (
                <ul className="mt-6 flex flex-col">
                  {STARTERS.map((s) => (
                    <li key={s}>
                      <button type="button" disabled={working} onClick={() => ask(s)} className="group flex w-full cursor-pointer items-center gap-3 border-b border-line py-2.5 text-left text-md text-fg-2 hover:text-fg">
                        <span className="min-w-0 flex-1">{s}</span>
                        <ArrowUp className="size-3.5 shrink-0 rotate-45 text-fg-4 group-hover:text-accent" aria-hidden />
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ) : (
            <div className="max-w-[860px]">
              {turns.map((turn, index) => {
                const isLive = liveTurn?.id === turn.id;
                return (
                  <TurnView
                    key={turn.id}
                    turn={turn}
                    threadId={threadId}
                    retryable={!working && index === turns.length - 1}
                    onRead={voice.canSpeak && turn.state.text ? (text) => voice.read(turn.id, text) : undefined}
                    speaking={voice.speaking === turn.id}
                    selected={selected?.id === turn.id}
                    onSelect={() => setSelectedId(turn.id)}
                    onRetry={() => ask(turn.question, route, turn)}
                    onSwitch={(next) => {
                      setRoute(next);
                      setReasoningEffort(null);
                      // Without a model for that provider, wait for the user to choose one.
                      if (next.model) ask(turn.question, next, turn);
                      else toast.info("Choose a model for that provider above, then try again.");
                    }}
                    onReport={(report) => {
                      if (isLive) stream.setState((st) => ({ ...st, report }));
                      else setHistory((h) => h.map((t) => (t.id === turn.id ? { ...t, state: { ...t.state, report } } : t)));
                    }}
                  />
                );
              })}
              {/* On narrower screens the evidence list follows the conversation. */}
              {evidence.length > 0 && (
                <div className="py-4 xl:hidden">
                  <EvidenceAside evidence={evidence} text={selected?.state.text} />
                </div>
              )}
              <div ref={endRef} className="h-4" />
            </div>
          )}
        </div>

        <form
          className="shrink-0 border-t border-line bg-bg py-3"
          onSubmit={(e) => {
            e.preventDefault();
            ask(draft);
          }}
        >
          {drafts.length > 0 && <div className="mb-2 max-w-[860px]"><ConversationFiles threadId={threadId} files={drafts}
            remove={(file) => void removeFile(file)} disabled={working} /></div>}
          <div className="flex max-w-[860px] items-end gap-2 rounded-lg border border-line-strong bg-surface p-2 focus-within:border-accent">
            <input ref={fileRef} type="file" multiple hidden aria-label="Choose attachments"
              accept="image/png,image/jpeg,image/webp,.pdf,.txt,.md,.markdown,.csv,.tsv,.json,.jsonl,.yaml,.yml,.xml,.html,.toml,.ini,.log,.py,.js,.jsx,.ts,.tsx,.css,.rs,.go,.java,.rb,.sh,.ps1,.sql,.c,.cpp,.h,.cs,.diff,.patch,.rst"
              onChange={(event) => {
                const files = Array.from(event.target.files ?? []);
                event.target.value = "";
                void upload(files);
              }} />
            <Button type="button" variant="ghost" disabled={working || drafts.length >= 4} aria-label="Attach files" title="Attach documents or images up to 5 MB each"
              icon={<Paperclip className="size-4" />} onClick={() => fileRef.current?.click()} />
            <Button type="button" variant="ghost" disabled={working || !voice.canDictate} aria-pressed={voice.listening}
              aria-label={voice.listening ? "Stop dictation" : "Start dictation"} onClick={voice.dictate}
              title={voice.canDictate ? "Dictate a question. Your browser may transcribe audio online." : "Use your system’s dictation shortcut in the question field."}
              icon={voice.listening ? <MicOff className="size-4 text-accent" /> : <Mic className="size-4" />} />
            <textarea
              ref={inputRef}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  ask(draft);
                }
              }}
              rows={draft.split("\n").length > 2 || draft.length > 120 ? 3 : 1}
              placeholder={turns.length ? "Ask a follow-up…" : "Ask about your starred repositories…"}
              aria-label="Question"
              maxLength={4000}
              data-search-input
              className="max-h-40 min-h-8 flex-1 resize-none bg-transparent px-2 py-1.5 text-md text-fg outline-none placeholder:text-fg-4"
            />
            {running ? (
              <Button key="stop" variant="secondary" icon={<Square className="size-3" />} onClick={stream.cancel}>
                Stop
              </Button>
            ) : (
              <Button key="ask" type="submit" variant="primary" disabled={!draft.trim() || working || voice.listening} icon={<ArrowUp className="size-3.5" />}>
                Send
              </Button>
            )}
          </div>
          <div className="mt-1.5 flex max-w-[860px] flex-wrap items-center justify-between gap-2 text-xs text-fg-4">
            <span role="status">
              {uploading ? "Uploading files…" : voice.listening ? "Listening. Your browser may process microphone audio online."
                : gate.effective.configured
                  ? `${gate.effective.isCloud ? "Cloud" : "Local"} · ${gate.effective.providerName ?? ""} ${gate.effective.model ? `· ${gate.effective.model}` : ""}`
                  : "Choose a model to start chatting"}
            </span>
            <span className="flex items-center gap-3">
              {turns.length > 0 && (
                  <button
                    type="button"
                    className="inline-flex cursor-pointer items-center gap-1 hover:text-fg"
                    onClick={() => navigate(`/research?q=${encodeURIComponent(turns[turns.length - 1]!.question)}${repoId ? `&repo=${repoId}` : ""}`)}
                  >
                    <FlaskConical className="size-3" /> Research this in depth
                  </button>
              )}
            </span>
          </div>
        </form>
      </section>

      <div className="hidden min-h-0 overflow-y-auto border-l border-line py-4 pl-6 xl:block">
        <EvidenceAside
          evidence={evidence}
          text={selected?.state.text}
          live={selected ? selected.state.phase === "running" : false}
        />
      </div>
      <ConversationHistory open={showHistory} busy={working} active={threadId} close={() => setShowHistory(false)}
        create={() => newConversation()} resume={(id) => { setShowHistory(false); showThread(id, null); }} restart={(id) => void restart(id)} />
      {gate.dialog}
    </div>
  );
}
