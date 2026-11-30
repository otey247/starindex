/**
 * The issues state against the real backend: the scripted model `fake-wrongfacts` states a
 * star count that is in no evidence, the fact check flags it, and one regeneration fixes it.
 */
import { expect, test } from "@playwright/test";
import { api, watchForErrors } from "./helpers";

interface ReportJson {
  id: number;
  fact_check: string;
  fact_issues: { detail: string }[];
  revision_of: number | null;
  revised_by: number | null;
}

test.describe("fact issues and regeneration", () => {
  test("a wrong figure is flagged, regenerated once, and both versions stay available", async ({ page }) => {
    test.setTimeout(120_000);
    const problems = watchForErrors(page);
    await page.goto("/ask");
    await page.getByLabel("Model provider for this request").selectOption({ label: "Fake LLM · local" });
    await page.getByLabel("Model for this request").selectOption("fake-wrongfacts");
    await page.getByLabel("Question").fill("Which repositories provide vector search?");
    await page.getByLabel("Question").press("Enter");
    const turn = page.getByTestId("ask-turn").last();
    await expect(turn.getByRole("button", { name: "Save report" })).toBeVisible({ timeout: 30_000 });

    // the status line counts the issue and leads to the correction
    const status = turn.getByTestId("fact-check-status");
    await expect(status).toHaveAttribute("data-state", "issues");
    await expect(status).toContainText(/\d+ statements? disagrees? with the data/);
    await status.click();
    const issues = turn.getByTestId("fact-issues");
    await expect(issues).toBeVisible();
    await expect(issues).toContainText("987,654,321");
    await expect(issues.getByRole("listitem").first()).toContainText("Written as:");
    // the sentence is annotated in the answer itself
    await expect(turn.locator("[data-fact-mark]").first()).toBeVisible();
    await expect(turn.getByText("One new version with these corrections supplied. The original is kept.")).toBeVisible();

    await turn.getByRole("button", { name: "Regenerate with corrections" }).click();
    const answer = turn.getByTestId("checked-answer");
    await expect(answer).toHaveAttribute("data-view", "corrected");
    await expect(turn.getByTestId("fact-check-status")).toHaveText("Fact check passed", { timeout: 30_000 });
    await expect(turn.getByTestId("fact-issues")).toHaveCount(0);
    await expect(answer).not.toContainText("987,654,321");
    await expect(turn.getByRole("button", { name: "Regenerate with corrections" })).toHaveCount(0);

    // Original | Corrected swaps the answer, its check and its issues
    const versions = turn.getByRole("radiogroup", { name: "Answer version" });
    await versions.getByRole("radio", { name: "Original" }).click();
    await expect(answer).toHaveAttribute("data-view", "original");
    await expect(answer).toContainText("987,654,321");
    await expect(turn.getByTestId("fact-check-status")).toHaveAttribute("data-state", "issues");
    await expect(turn.getByRole("button", { name: "Regenerate with corrections" })).toHaveCount(0);
    await versions.getByRole("radio", { name: "Corrected" }).click();
    await expect(turn.getByTestId("fact-check-status")).toHaveText("Fact check passed");

    // the two reports point at each other, and the saved pages say so
    const href = await turn.getByRole("link", { name: "Open the corrected report" }).getAttribute("href");
    const correctedId = Number(href!.split("/").pop());
    const corrected = await api<ReportJson>(page, `/reports/${correctedId}`);
    expect(corrected.fact_check).toBe("passed");
    expect(corrected.revision_of).not.toBeNull();
    const original = await api<ReportJson>(page, `/reports/${corrected.revision_of}`);
    expect(original.revised_by).toBe(correctedId);
    expect(original.fact_issues.some((i) => i.detail.includes("987,654,321"))).toBeTruthy();

    await page.goto(`/reports/${original.id}`);
    await expect(page.getByTestId("revision-link")).toContainText("A corrected version exists.");
    await expect(page.getByTestId("fact-issues")).toContainText("987,654,321");
    await expect(page.getByRole("button", { name: "Regenerate with corrections" })).toHaveCount(0);
    await page.getByTestId("revision-link").getByRole("link").click();
    await expect(page).toHaveURL(new RegExp(`/reports/${correctedId}$`));
    await expect(page.getByTestId("revision-link")).toContainText("Corrected version of");
    await expect(page.getByTestId("fact-check-status")).toHaveText("Fact check passed");
    expect(problems).toEqual([]);
  });
});
