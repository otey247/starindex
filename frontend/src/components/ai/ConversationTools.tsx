import { useQuery } from "@tanstack/react-query";
import { FileText, MessageSquare, Plus, RotateCcw, X } from "lucide-react";
import { api } from "@/api/client";
import type { ConversationAttachment } from "@/api/types";
import { Button, Dialog, ErrorState, Skeleton } from "@/components/ui";

export function ConversationHistory({ open, busy, active, close, create, resume, restart }: {
  open: boolean;
  busy: boolean;
  active: number | null;
  close: () => void;
  create: () => void;
  resume: (id: number) => void;
  restart: (id: number) => void;
}) {
  const query = useQuery({ queryKey: ["conversations"], queryFn: api.conversations, enabled: open });
  return (
    <Dialog open={open} onClose={close} title="Conversation history" footer={
      <Button icon={<Plus className="size-4" />} disabled={busy} onClick={create}>New conversation</Button>
    }>
      {query.isLoading && <Skeleton className="h-24 w-full" />}
      {query.isError && <ErrorState message="Couldn’t load conversations." onRetry={() => query.refetch()} />}
      {query.data?.length === 0 && <p className="py-6 text-sm text-fg-3">Your saved conversations will appear here.</p>}
      <ul className="max-h-[55vh] divide-y divide-line overflow-y-auto">
        {query.data?.map((item) => (
          <li key={item.id} className="flex items-center gap-2 py-2.5">
            <button type="button" disabled={busy} aria-current={item.id === active ? "true" : undefined}
              onClick={() => resume(item.id)} className="flex min-w-0 flex-1 cursor-pointer items-center gap-3 rounded-sm px-2 py-1.5 text-left hover:bg-surface-hover">
              <MessageSquare className="size-4 shrink-0 text-fg-3" aria-hidden />
              <span className="min-w-0">
                <span className="block truncate text-sm font-medium text-fg">{item.title}</span>
                <time className="text-xs text-fg-3" dateTime={item.updated_at}>{new Date(item.updated_at).toLocaleString()}</time>
              </span>
            </button>
            <Button variant="ghost" disabled={busy} aria-label={`Restart ${item.title}`} title="Start a new conversation with the original question and files"
              onClick={() => restart(item.id)} icon={<RotateCcw className="size-3.5" />}>Restart</Button>
          </li>
        ))}
      </ul>
    </Dialog>
  );
}

export function ConversationFiles({ threadId, files, remove, disabled }: {
  threadId: number | null;
  files: ConversationAttachment[];
  remove?: (file: ConversationAttachment) => void;
  disabled?: boolean;
}) {
  if (!threadId || !files.length) return null;
  return (
    <ul className="flex flex-wrap gap-2" aria-label={remove ? "Files ready to send" : "Message attachments"}>
      {files.map((file) => {
        const url = api.conversationFileUrl(threadId, file.id);
        return (
          <li key={file.id} className="flex max-w-full items-center gap-1 rounded-md border border-line bg-surface px-2 py-1.5">
            <a href={url} target="_blank" rel="noopener noreferrer" className="flex min-w-0 items-center gap-2 text-xs text-fg-2 hover:text-fg">
              {file.media_type.startsWith("image/") ? <img src={url} alt="" loading="lazy" className="size-8 shrink-0 rounded object-cover" />
                : <FileText className="size-4 shrink-0 text-fg-3" aria-hidden />}
              <span className="truncate" title={file.name}>{file.name}</span>
              {file.truncated && <span className="shrink-0 text-fg-3">Excerpt</span>}
            </a>
            {remove && <button type="button" disabled={disabled} className="cursor-pointer rounded p-1 text-fg-3 hover:text-fg"
              onClick={() => remove(file)} aria-label={`Remove ${file.name}`}><X className="size-3.5" /></button>}
          </li>
        );
      })}
    </ul>
  );
}
