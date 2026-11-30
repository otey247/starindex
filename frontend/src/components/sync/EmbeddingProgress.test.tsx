import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { IndexProgress } from "@/api/types";
import { renderApp } from "@/test/utils";
import { EmbeddingProgress } from "./SyncBits";

const progress = (over: Partial<IndexProgress> = {}): IndexProgress =>
  ({ total: 100, indexed: 90, pending: 0, queued: 10, indexing: 0, failed: 0, skipped: 0, by_level: {}, documents: 300, chunks: 12000, chunks_embedded: 9000, repos_embedded: 80, chunks_pending_embedding: 3000, embed_device: "cuda", embed_rate_per_s: 240, embed_eta_seconds: 13, capped_repos: 0, ...over }) as IndexProgress;

describe("EmbeddingProgress", () => {
  it("shows embedded, pending, device, rate and time left", () => {
    renderApp(<EmbeddingProgress index={progress()} />);
    expect(screen.getByTestId("embed-embedded")).toHaveTextContent("9,000");
    expect(screen.getByTestId("embed-pending")).toHaveTextContent("3,000");
    expect(screen.getByTestId("embed-device")).toHaveTextContent("GPU (CUDA)");
    expect(screen.getByTestId("embed-rate")).toHaveTextContent("240 passages/s");
    expect(screen.getByText("less than a minute left")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Passages embedded" })).toHaveAttribute("aria-valuenow", "75");
    expect(screen.queryByTestId("embed-cpu-note")).toBeNull();
    expect(screen.queryByTestId("capped-repos")).toBeNull();
  });
  it("points to the GPU option when the CPU needs more than an hour", () => {
    renderApp(<EmbeddingProgress index={progress({ embed_device: "cpu", embed_rate_per_s: 0.4, embed_eta_seconds: 7500 })} />);
    const note = screen.getByTestId("embed-cpu-note");
    expect(note).toHaveTextContent("Embeddings are running on the CPU; see Diagnostics for the GPU option.");
    expect(screen.getByRole("link", { name: "Diagnostics" })).toHaveAttribute("href", "/settings/diagnostics");
    expect(screen.getByText("about 2 hours 5 min left")).toBeInTheDocument();
  });
  it("has no CPU note for a short CPU run or when nothing is pending", () => {
    renderApp(<EmbeddingProgress index={progress({ embed_device: "cpu", embed_eta_seconds: 600 })} />);
    expect(screen.queryByTestId("embed-cpu-note")).toBeNull();
  });
  it("says 'Up to date' and shows no rate when nothing is pending, keeping the device", () => {
    renderApp(<EmbeddingProgress index={progress({ chunks_embedded: 12000, chunks_pending_embedding: 0, embed_rate_per_s: 4577, embed_eta_seconds: null, capped_repos: 3 })} />);
    expect(screen.getByTestId("capped-repos")).toHaveTextContent("3 repositories are capped at the passage limit for their level.");
    expect(screen.getByTestId("embed-rate")).toHaveTextContent("Up to date");
    expect(screen.queryByText(/passages\/s/)).toBeNull();
    expect(screen.getByTestId("embed-device")).toHaveTextContent("GPU (CUDA)");
    expect(screen.getByText("nothing waiting")).toBeInTheDocument();
  });
  it("has a compact one-line form for onboarding", () => {
    renderApp(<EmbeddingProgress index={progress()} compact />);
    expect(screen.getByTestId("embedding-progress")).toHaveTextContent("9,000 of 12,000 passages embedded · 3,000 pending · on GPU (CUDA) · 240 passages/s · less than a minute left");
  });
});
