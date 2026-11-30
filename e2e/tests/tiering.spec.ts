/**
 * Runs against the TIER instance (started with --tiering): the long tail is indexed at the
 * README level and interest in a repository promotes it to full documentation.
 */
import { expect, test, type Page } from "@playwright/test";
import { api, watchForErrors } from "./helpers";

interface Repo {
  id: number;
  full_name: string;
  index_level: string;
  indexed_level: string | null;
  index_level_source: string;
  index_status: string;
}

/** Policy-managed repositories that are still at the README level. */
async function tailRepos(page: Page): Promise<Repo[]> {
  const { items } = await api<{ items: { id: number }[] }>(page, "/repos/list", { method: "POST", body: { filters: { indexed_level: ["readme"] } } });
  const out: Repo[] = [];
  for (const item of items.slice(0, 12)) {
    const repo = await api<Repo>(page, `/repos/${item.id}`);
    if (repo.index_level === "readme" && repo.index_level_source === "auto" && repo.index_status === "indexed") out.push(repo);
  }
  return out;
}

test.describe("tiered indexing", () => {
  test("after a sync the library shows README-only repositories", async ({ page }) => {
    const problems = watchForErrors(page);
    const status = await api<{ index: { by_level: Record<string, number> } }>(page, "/sync/status");
    expect(status.index.by_level.readme).toBeGreaterThan(0);

    await page.goto("/library?level=readme");
    const row = page.locator("[data-result-row]").first();
    await expect(row).toBeVisible();
    await expect(row).toContainText("README only");
    // the level filter names the new level
    const section = page.getByRole("button", { name: /^Indexing/ });
    if ((await section.getAttribute("aria-expanded")) !== "true") await section.click();
    await expect(page.getByRole("checkbox", { name: /README only/ })).toBeChecked();
    expect(problems).toEqual([]);
  });

  test("opening a README-only repository promotes it to Documentation", async ({ page }) => {
    const candidates = await tailRepos(page);
    expect(candidates.length).toBeGreaterThan(0);
    const repo = candidates[candidates.length - 1]!;

    await page.goto(`/repo/${repo.id}`);
    await expect(page.getByRole("heading", { level: 1 })).toContainText(repo.full_name.split("/")[1]!);
    await expect
      .poll(async () => (await api<Repo>(page, `/repos/${repo.id}`)).indexed_level, { timeout: 60_000, intervals: [500] })
      .toBe("docs");
    const after = await api<Repo>(page, `/repos/${repo.id}`);
    expect(after.index_level).toBe("docs");
    expect(after.index_level_source).toBe("auto");
    // the page settles on its own and says who chose the level
    await expect(page.getByTestId("index-level-source")).toHaveText("Documentation · set by policy — opened in the app", { timeout: 20_000 });
    await expect(page.getByTestId("tier-promote-note")).toHaveCount(0);
    await expect(page.getByRole("combobox", { name: "Index level" })).toHaveValue("docs");
    await expect(page.getByRole("combobox", { name: "Index level" }).getByRole("option")).toHaveText(["Metadata only", "README only", "Documentation", "Deep (source code)"]);
  });

  test("choosing a level pins the repository", async ({ page }) => {
    const repo = (await tailRepos(page))[0]!;
    await api(page, `/repos/${repo.id}/index`, { method: "POST", body: { level: "readme", force: true } });
    await expect.poll(async () => (await api<Repo>(page, `/repos/${repo.id}`)).index_status, { timeout: 30_000 }).toBe("indexed");
    await page.goto(`/repo/${repo.id}`);
    await expect(page.getByTestId("index-level-source")).toHaveText("README only · set by you");
    // pinned repositories are not promoted by a visit
    await page.waitForTimeout(1500);
    expect((await api<Repo>(page, `/repos/${repo.id}`)).index_level).toBe("readme");
    await expect(page.getByTestId("tier-promote-note")).toHaveCount(0);
  });

  test("the Sync page shows embedding progress and README-only counts", async ({ page }) => {
    await page.goto("/sync");
    const embeddings = page.getByRole("region", { name: "Embeddings" });
    await expect(embeddings.getByTestId("embedding-progress")).toBeVisible();
    const idx = (await api<{ index: { chunks_embedded: number; chunks_pending_embedding: number; embed_device: string | null } }>(page, "/sync/status")).index;
    await expect(embeddings.getByTestId("embed-embedded")).toHaveText(idx.chunks_embedded.toLocaleString("en-US"));
    await expect(embeddings.getByTestId("embed-pending")).toHaveText(String(idx.chunks_pending_embedding));
    await expect(embeddings.getByTestId("embed-device")).not.toBeEmpty();
    await expect(embeddings.getByTestId("embed-rate")).toHaveText(/passages\/s|starting|Up to date/);
    await expect(page.getByTestId("by-level")).toContainText(/README only \d+/);
  });

  test("Settings → Indexing has the tiers group and 'Apply tiers' queues a job", async ({ page }) => {
    const problems = watchForErrors(page);
    const before = (await api<{ total: number }>(page, "/jobs?type=apply_index_tiers")).total;
    await page.goto("/settings/indexing");
    await expect(page.getByRole("switch", { name: "Tiered indexing" })).toHaveAttribute("aria-checked", "true");
    await expect(page.getByRole("combobox", { name: "Tail level" })).toHaveValue("readme");
    for (const label of ["README only", "Documentation", "Deep"]) await expect(page.getByLabel(`Max passages, ${label}`)).toHaveValue(/^\d+$/);

    await page.getByRole("button", { name: "Apply tiers" }).click();
    await expect(page.getByText(/Applying tiers\./)).toBeVisible();
    await expect.poll(async () => (await api<{ total: number }>(page, "/jobs?type=apply_index_tiers")).total).toBe(before + 1);

    // shrinking asks first and can be cancelled
    await page.getByRole("button", { name: "Apply and shrink" }).click();
    const dialog = page.getByRole("dialog", { name: "Apply tiers and shrink the index?" });
    await expect(dialog).toContainText("deletes the extra passages");
    await expect(dialog).toContainText("pinned to a level are untouched");
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toBeHidden();
    expect((await api<{ total: number }>(page, "/jobs?type=apply_index_tiers")).total).toBe(before + 1);
    expect(problems).toEqual([]);
  });

  test("an Ask answer shows 'Fact check passed' and the facts table", async ({ page }) => {
    const problems = watchForErrors(page);
    await page.goto("/ask");
    await page.getByLabel("Question").fill("Which repositories provide vector search?");
    await page.getByLabel("Question").press("Enter");
    const turn = page.getByTestId("ask-turn").last();
    await expect(turn.getByRole("button", { name: "Save report" })).toBeVisible({ timeout: 30_000 });
    const status = turn.getByTestId("fact-check-status");
    await expect(status).toHaveText("Fact check passed");
    await status.hover();
    await expect(page.getByRole("tooltip")).toContainText("Figures, comparisons, licenses, dates and maintenance claims agree with the evidence.");
    await expect(turn.getByTestId("fact-issues")).toHaveCount(0);

    const facts = turn.getByTestId("repo-facts");
    await expect(facts).toContainText("From GitHub metadata");
    const toggle = facts.getByRole("button", { name: /Repository facts/ });
    if ((await toggle.getAttribute("aria-expanded")) === "false") await toggle.click();
    await expect(facts.getByRole("columnheader")).toHaveText(["Repository", "Stars", "Forks", "Open issues", "License", "Last push", "Maintenance"]);
    const first = facts.getByRole("row").nth(1);
    const name = (await first.getByRole("link").first().textContent())!.trim();
    const repo = await api<{ stars: number }>(page, `/repos/by-name/${name}`);
    await expect(first).toContainText(repo.stars.toLocaleString("en-US"));

    // the saved report page shows the same check
    await turn.getByRole("button", { name: "Save report" }).click();
    const reports = await api<{ items?: { id: number }[] } | { id: number }[]>(page, "/reports?limit=1");
    const id = (Array.isArray(reports) ? reports : reports.items!)[0]!.id;
    await page.goto(`/reports/${id}`);
    await expect(page.getByTestId("fact-check-status")).toHaveText("Fact check passed");
    await expect(page.getByTestId("repo-facts")).toBeVisible();
    expect(problems).toEqual([]);
  });

  test("a repository cited in an answer is promoted and its page says why", async ({ page }) => {
    test.setTimeout(120_000);
    await page.goto("/ask");
    await page.getByLabel("Question").fill("Which projects handle workflow orchestration?");
    await page.getByLabel("Question").press("Enter");
    const turn = page.getByTestId("ask-turn").last();
    await expect(turn.getByRole("button", { name: "Save report" })).toBeVisible({ timeout: 30_000 });
    await turn.getByRole("button", { name: "Save report" }).click();
    await expect(turn.getByRole("button", { name: "Saved", exact: true })).toBeVisible();
    const reports = await api<{ items?: { id: number }[] } | { id: number }[]>(page, "/reports?limit=1");
    const reportId = (Array.isArray(reports) ? reports : reports.items!)[0]!.id;
    const report = await api<{ repo_ids: number[]; answer_md: string; evidence: { ref: string; repo_id: number }[] }>(page, `/reports/${reportId}`);
    const citedRefs = new Set(Array.from(report.answer_md.matchAll(/E\d+/g)).map((m) => m[0]));
    const citedIds = [...new Set(report.evidence.filter((e) => citedRefs.has(e.ref)).map((e) => e.repo_id))];
    expect(citedIds.length).toBeGreaterThan(0);

    // promotion is a background job: wait until one cited repository carries the reason
    let promoted: (Repo & { tier_reason: string | null }) | undefined;
    await expect
      .poll(
        async () => {
          for (const id of citedIds) {
            const repo = await api<Repo & { tier_reason: string | null }>(page, `/repos/${id}`);
            if (repo.tier_reason === "cited in a generated answer" && repo.indexed_level === "docs") promoted = repo;
          }
          return Boolean(promoted);
        },
        { timeout: 60_000, intervals: [1000] },
      )
      .toBe(true);
    // Visiting a repository records "opened in the app", which replaces the earlier reason on the
    // server. Hold that call back so the page shows the reason the policy actually acted on.
    await page.route("**/api/repos/*/opened", (route) => route.fulfill({ json: { ok: true, message: "" } }));
    await page.goto(`/repo/${promoted!.id}`);
    await expect(page.getByTestId("index-level-source")).toHaveText("Documentation · set by policy — cited in a generated answer");
  });

  test("promotion, research and check settings persist", async ({ page }) => {
    const settings = () => api<{ indexing: { implicit_promotion: boolean; promote_search_hits: number }; research: { auto_deepen: boolean; max_deepen_repos: number }; checks: { support_check: boolean; support_model: string } }>(page, "/settings");
    const before = await settings();

    await page.goto("/settings/indexing");
    const promote = page.getByRole("switch", { name: "Promote on use" });
    await expect(promote).toHaveAttribute("aria-checked", String(before.indexing.implicit_promotion));
    await promote.click();
    await expect.poll(async () => (await settings()).indexing.implicit_promotion).toBe(!before.indexing.implicit_promotion);
    const hits = page.getByLabel("Searches before promotion");
    await hits.fill("5");
    await hits.press("Enter");
    await expect.poll(async () => (await settings()).indexing.promote_search_hits).toBe(5);

    await page.goto("/settings/models");
    const deepen = page.getByRole("switch", { name: "Load documentation during research" });
    await deepen.click();
    await expect.poll(async () => (await settings()).research.auto_deepen).toBe(!before.research.auto_deepen);
    const perRun = page.getByLabel("Repositories deepened per run");
    await perRun.fill("0");
    await perRun.press("Enter");
    await expect.poll(async () => (await settings()).research.max_deepen_repos).toBe(0);
    const support = page.getByRole("switch", { name: "Check cited statements against their passages" });
    await expect(page.getByTestId("support-model")).toContainText(before.checks.support_model);
    await support.click();
    await expect.poll(async () => (await settings()).checks.support_check).toBe(!before.checks.support_check);

    // a reload shows the stored values, then everything is put back
    await page.reload();
    await expect(page.getByRole("switch", { name: "Load documentation during research" })).toHaveAttribute("aria-checked", String(!before.research.auto_deepen));
    await expect(page.getByLabel("Repositories deepened per run")).toHaveValue("0");
    await expect(page.getByRole("switch", { name: "Check cited statements against their passages" })).toHaveAttribute("aria-checked", String(!before.checks.support_check));
    await page.goto("/settings/indexing");
    await expect(page.getByRole("switch", { name: "Promote on use" })).toHaveAttribute("aria-checked", String(!before.indexing.implicit_promotion));
    await expect(page.getByLabel("Searches before promotion")).toHaveValue("5");
    await api(page, "/settings", {
      method: "PATCH",
      body: {
        patch: {
          indexing: { implicit_promotion: before.indexing.implicit_promotion, promote_search_hits: before.indexing.promote_search_hits },
          research: { auto_deepen: before.research.auto_deepen, max_deepen_repos: before.research.max_deepen_repos },
          checks: { support_check: before.checks.support_check },
        },
      },
    });

    await page.goto("/settings/search");
    for (const label of ["Exact passage limit", "Stage repositories", "Stage passage repositories"]) await expect(page.getByLabel(label)).toHaveValue(/^\d+$/);
  });
});
