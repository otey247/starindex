import { describe, expect, it } from "vitest";
import type { IndexProgress } from "@/api/types";
import { embeddingSummary, levelCounts } from "@/components/sync/SyncBits";
import { EMPTY_FILTERS } from "@/api/types";
import { activeChips } from "./filters";
import { levelSourceText } from "./format";
import { formatRate, humanizeEta, INDEX_LEVEL_LABEL, INDEX_LEVELS, levelPhrase, slowCpuEmbedding, sortLevels } from "./format";

const progress = (over: Partial<IndexProgress> = {}): IndexProgress =>
  ({ total: 100, indexed: 90, pending: 0, queued: 10, indexing: 0, failed: 0, skipped: 0, by_level: {}, documents: 300, chunks: 12000, chunks_embedded: 9000, repos_embedded: 80, chunks_pending_embedding: 3000, embed_device: "cpu", embed_rate_per_s: 12.34, embed_eta_seconds: 243, capped_repos: 0, ...over }) as IndexProgress;

describe("index level labels", () => {
  it("names every level, in order", () => {
    expect(INDEX_LEVELS.map((l) => INDEX_LEVEL_LABEL[l])).toEqual(["Metadata", "README only", "Documentation", "Deep"]);
  });
  it("orders level keys shallowest first and keeps unknown ones last", () => {
    expect(sortLevels(["deep", "future", "readme", "metadata", "docs"])).toEqual(["metadata", "readme", "docs", "deep", "future"]);
  });
  it("writes level counts including README only", () => {
    expect(levelCounts({ docs: 96, deep: 3, readme: 1412 })).toBe("README only 1,412 · Documentation 96 · Deep 3");
  });
  it("phrases levels for sentences", () => {
    expect(levelPhrase("readme")).toBe("README-only");
    expect(levelPhrase("docs")).toBe("documentation");
  });
});

describe("who set the level", () => {
  it("names the policy's reason when there is one", () => {
    expect(levelSourceText({ index_level: "docs", index_level_source: "auto", tier_reason: "cited in a generated answer" })).toBe("Documentation · set by policy — cited in a generated answer");
    expect(levelSourceText({ index_level: "readme", index_level_source: "auto", tier_reason: null })).toBe("README only · set by policy");
    expect(levelSourceText({ index_level: "deep", index_level_source: "user", tier_reason: "favorite" })).toBe("Deep · set by you");
  });
  it("labels the level in the active-filter chip", () => {
    const chips = activeChips({ ...EMPTY_FILTERS, indexed_level: ["readme", "docs"], languages: ["Rust"] });
    expect(chips.map((c) => c.label)).toEqual(expect.arrayContaining(["level: README only", "level: Documentation", "lang: Rust"]));
    expect(chips.some((c) => c.label === "level: readme")).toBe(false);
  });
});

describe("embedding progress formatting", () => {
  it("humanises the time left", () => {
    expect(humanizeEta(20)).toBe("less than a minute");
    expect(humanizeEta(60)).toBe("about 1 minute");
    expect(humanizeEta(14 * 60 + 10)).toBe("about 14 minutes");
    expect(humanizeEta(3600)).toBe("about 1 hour");
    expect(humanizeEta(2 * 3600 + 22 * 60)).toBe("about 2 hours 20 min");
    expect(humanizeEta(2 * 3600 + 59 * 60)).toBe("about 3 hours");
    expect(humanizeEta(3 * 86400)).toBe("about 3 days");
    expect(humanizeEta(null)).toBeNull();
    expect(humanizeEta(-1)).toBeNull();
  });
  it("formats the rate", () => {
    expect(formatRate(12.34)).toBe("12 passages/s");
    expect(formatRate(3.21)).toBe("3.2 passages/s");
    expect(formatRate(0)).toBeNull();
    expect(formatRate(null)).toBeNull();
  });
  it("flags only CPU embedding that takes more than an hour", () => {
    expect(slowCpuEmbedding("cpu", 3601)).toBe(true);
    expect(slowCpuEmbedding("cpu", 3600)).toBe(false);
    expect(slowCpuEmbedding("cuda", 99999)).toBe(false);
    expect(slowCpuEmbedding("cpu", null)).toBe(false);
  });
  it("summarises the backlog in one line", () => {
    expect(embeddingSummary(progress())).toEqual(["9,000 of 12,000 passages embedded", "3,000 pending", "on CPU", "12 passages/s", "about 4 minutes left"]);
    expect(embeddingSummary(progress({ chunks_embedded: 12000, chunks_pending_embedding: 0, embed_device: null, embed_rate_per_s: null, embed_eta_seconds: null }))).toEqual(["12,000 of 12,000 passages embedded", "up to date"]);
    // a rate left over from the last run is not shown once nothing is pending
    expect(embeddingSummary(progress({ chunks_embedded: 12000, chunks_pending_embedding: 0, embed_rate_per_s: 4577 }))).toEqual(["12,000 of 12,000 passages embedded", "on CPU", "up to date"]);
  });
});
