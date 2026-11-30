import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { FactIssue, RepoFact } from "@/api/types";
import { CitedAnswer } from "@/components/ai/ReportView";
import { markClaims, normalizeClaim } from "@/lib/markClaims";
import { makeEvidence, renderApp } from "@/test/utils";
import { FACT_CHECK_EXPLAINER, FactCheckDetails, FactCheckStatus, factIssueSummary, RepoFactsTable } from "./FactCheck";

const issue = (over: Partial<FactIssue> = {}): FactIssue => ({ kind: "number", claim: "**qdrant/qdrant** has 28,200 forks [E1].", detail: "qdrant/qdrant has 2,820 forks; 28,200 does not appear in the evidence.", evidence_refs: ["E1"], ...over });
const fact = (i: number, over: Partial<RepoFact> = {}): RepoFact => ({
  repo_id: i,
  full_name: `owner/repo-${i}`,
  html_url: `https://github.com/owner/repo-${i}`,
  stars: 1000 * i + 234,
  forks: 10 * i,
  open_issues: i,
  license: "MIT",
  license_family: "permissive",
  language: "Rust",
  pushed_at: "2026-10-01T00:00:00Z",
  created_at: "2020-01-01T00:00:00Z",
  archived: false,
  fork: false,
  maintenance: "active",
  ...over,
});

describe("FactCheckStatus", () => {
  it("says the check passed and explains what was checked", () => {
    renderApp(<FactCheckStatus report={{ fact_check: "passed", fact_issues: [] }} />);
    const status = screen.getByTestId("fact-check-status");
    expect(status).toHaveTextContent("Fact check passed");
    expect(status).toHaveAttribute("data-state", "passed");
    expect(status).toHaveAccessibleName(`Fact check passed. ${FACT_CHECK_EXPLAINER}`);
  });
  it("counts the disagreeing statements", () => {
    renderApp(<FactCheckStatus report={{ fact_check: "issues", fact_issues: [issue(), issue({ kind: "comparison" })] }} />);
    expect(screen.getByRole("button", { name: "2 statements disagree with the data" })).toHaveAttribute("data-state", "issues");
    expect(factIssueSummary(1)).toBe("1 statement disagrees with the data");
  });
  it("shows nothing when the check did not run", () => {
    const { container } = renderApp(<FactCheckStatus report={{ fact_check: "not_run", fact_issues: [] }} />);
    expect(container).toBeEmptyDOMElement();
    expect(renderApp(<FactCheckStatus report={null} />).container).toBeEmptyDOMElement();
  });
});

describe("FactCheckDetails", () => {
  it("lists each correction with the sentence as written and its citations", () => {
    renderApp(<FactCheckDetails report={{ fact_check: "issues", fact_issues: [issue(), issue({ kind: "license", claim: "It is GPL licensed [E9].", detail: "qdrant/qdrant is licensed Apache-2.0.", evidence_refs: ["E9"] })], facts: [] }} evidence={[makeEvidence()]} />);
    const list = screen.getByTestId("fact-issues");
    expect(within(list).getByRole("heading")).toHaveTextContent("2 statements disagree with the data");
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("Figure");
    expect(items[0]).toHaveTextContent("qdrant/qdrant has 2,820 forks; 28,200 does not appear in the evidence.");
    expect(items[0]).toHaveTextContent("has 28,200 forks");
    expect(within(items[0]!).getByRole("button", { name: "Evidence E1" })).toBeEnabled();
    expect(items[1]).toHaveTextContent("License");
    // a reference that is not in the evidence list is shown but cannot be opened
    expect(within(items[1]!).getByRole("button", { name: "Evidence E9" })).toHaveClass("line-through");
    expect(screen.queryByTestId("repo-facts")).toBeNull();
  });
  it("shows no issue list when the check passed, only the facts", () => {
    renderApp(<FactCheckDetails report={{ fact_check: "passed", fact_issues: [], facts: [fact(1)] }} evidence={[]} />);
    expect(screen.queryByTestId("fact-issues")).toBeNull();
    expect(screen.getByTestId("repo-facts")).toBeInTheDocument();
  });
  it("renders nothing without issues or facts", () => {
    const { container } = renderApp(<FactCheckDetails report={{ fact_check: "not_run", fact_issues: [], facts: [] }} evidence={[]} />);
    expect(container.querySelector("section")).toBeNull();
  });
});

describe("RepoFactsTable", () => {
  it("renders metadata values and says where they come from", () => {
    renderApp(<RepoFactsTable facts={[fact(1), fact(2, { license: null, archived: true, fork: true })]} />);
    const table = screen.getByTestId("repo-facts");
    expect(table).toHaveTextContent("From GitHub metadata");
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    expect(within(rows[0]!).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Repository", "Stars", "Forks", "Open issues", "License", "Last push", "Maintenance"]);
    expect(within(rows[1]!).getByRole("link", { name: "owner/repo-1" })).toHaveAttribute("href", "/repo/1");
    expect(rows[1]).toHaveTextContent("1,234");
    expect(rows[1]).toHaveTextContent("MIT");
    expect(rows[1]).toHaveTextContent("Oct 1, 2026");
    expect(rows[1]).toHaveTextContent("Active");
    expect(rows[2]).toHaveTextContent("none detected");
    expect(rows[2]).toHaveTextContent("Archived · fork");
  });
  it("is collapsed by default above six rows and expands on demand", () => {
    renderApp(<RepoFactsTable facts={[1, 2, 3, 4, 5, 6, 7].map((i) => fact(i))} />);
    expect(screen.queryByRole("table")).toBeNull();
    const toggle = screen.getByRole("button", { name: /Repository facts/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(screen.getAllByRole("row")).toHaveLength(8);
  });
  it("is open with six rows or fewer", () => {
    renderApp(<RepoFactsTable facts={[1, 2, 3, 4, 5, 6].map((i) => fact(i))} />);
    expect(screen.getByRole("table")).toBeInTheDocument();
  });
});

describe("inline marking of disputed sentences", () => {
  const text = "Qdrant is a vector database [E1].\n\n- **qdrant/qdrant** has 28,200 forks [E1]. It is written in Rust.\n- Chroma is smaller.";
  it("annotates the sentence that matches a claim and nothing else", () => {
    renderApp(<CitedAnswer text={text} evidence={[makeEvidence()]} issues={[issue()]} />);
    const marks = document.querySelectorAll("[data-fact-mark]");
    expect(Array.from(marks).map((m) => m.textContent).join("")).toBe("qdrant/qdranthas 28,200 forks.");
    expect(screen.getByText("It is written in Rust.", { exact: false }).closest("[data-fact-mark]")).toBeNull();
    // citations inside the sentence stay working chips
    expect(screen.getAllByRole("button", { name: "Evidence E1" })).toHaveLength(2);
  });
  it("skips a claim that is not found verbatim or is ambiguous", () => {
    renderApp(<CitedAnswer text={"Same words here twice. Same words here twice."} evidence={[]} issues={[issue({ claim: "Same words here twice." }), issue({ claim: "A sentence that is not in the answer at all." })]} />);
    expect(document.querySelectorAll("[data-fact-mark]")).toHaveLength(0);
  });
  it("does not mark while the answer is still streaming", () => {
    renderApp(<CitedAnswer text={text} evidence={[]} streaming issues={[issue()]} />);
    expect(document.querySelectorAll("[data-fact-mark]")).toHaveLength(0);
  });
  it("normalises markdown emphasis, whitespace and grouped citations", () => {
    expect(normalizeClaim("**A** has  `x` [E1, E2].")).toBe("Ahasx[E1][E2].");
  });
  it("reports which claims were marked", () => {
    const tree = { type: "root", children: [{ type: "element", tagName: "p", children: [{ type: "text", value: "Alpha has 5 stars and beta has 9." }] }] };
    expect(markClaims(tree, ["Alpha has 5 stars and beta has 9.", "Nothing like this."])).toEqual([0]);
    expect(markClaims({ type: "root", children: [] }, ["short"])).toEqual([]);
  });
});
