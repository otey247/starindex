import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { StreamOptions } from "@/api/sse";
import type { FactIssue, Report, SupportIssue } from "@/api/types";
import { makeEvidence, renderApp } from "@/test/utils";
import { CheckedAnswer } from "./CheckedAnswer";
import { canRevise, FactCheckDetails, FactCheckStatus, issueClaims, orderedSupportIssues } from "./FactCheck";

const api = vi.hoisted(() => ({ streamRevise: vi.fn(), modelOptions: vi.fn() }));
vi.mock("@/api/client", () => ({ api }));

const factIssue: FactIssue = { kind: "number", claim: "qdrant has 987,654,321 stars [E1].", detail: "qdrant/qdrant has 26,800 stars; 987,654,321 does not appear in the evidence.", evidence_refs: ["E1"] };
const unsupported: SupportIssue = { verdict: "unsupported", claim: "It is used by thousands of companies [E1].", detail: "The cited passage says nothing about companies.", evidence_refs: ["E1"], entailment: 0.05, contradiction: 0.1 };
const contradicted: SupportIssue = { verdict: "contradicted", claim: "It needs a GPU [E1].", detail: "The cited passage says it runs without a server or special hardware.", evidence_refs: ["E1"], entailment: 0.01, contradiction: 0.94 };

const report = (over: Partial<Report> = {}): Report =>
  ({
    id: 7,
    kind: "ask",
    status: "completed",
    title: "q",
    question: "q",
    provider_id: "fake",
    provider_kind: "openai_compat",
    model: "fake-wrongfacts",
    answer_md: "Qdrant is a vector database [E1]. qdrant has 987,654,321 stars [E1].",
    evidence: [makeEvidence()],
    facts: [],
    fact_issues: [factIssue],
    fact_check: "issues",
    support_issues: [],
    support_check: "not_run",
    support_checked: 0,
    support_note: null,
    unsupported: [],
    warnings: [],
    revision_of: null,
    revised_by: null,
    ...over,
  }) as unknown as Report;

beforeEach(() => {
  api.streamRevise.mockReset();
  api.modelOptions.mockReset();
  api.modelOptions.mockResolvedValue({ active: { configured: true, provider_id: "fake", provider_kind: "openai_compat", provider_name: "Fake", model: "fake-good", is_cloud: false }, options: [], cloud_allowed: false, confirm_before_cloud: true });
});

describe("support check in the status line", () => {
  it("adds the number of checked statements when both checks passed", () => {
    renderApp(<FactCheckStatus report={report({ fact_check: "passed", fact_issues: [], support_check: "passed", support_checked: 6 })} />);
    expect(screen.getByTestId("fact-check-status")).toHaveTextContent("Fact check passed");
    expect(screen.getByTestId("support-check-status")).toHaveTextContent("6 cited statements checked against their passages");
  });
  it("joins the support count onto the issues button", () => {
    renderApp(<FactCheckStatus report={report({ support_check: "issues", support_issues: [unsupported, contradicted] })} />);
    expect(screen.getByRole("button", { name: "1 statement disagrees with the data · 2 not backed by the cited passage" })).toBeInTheDocument();
  });
  it("reports support issues on their own when the fact check passed", () => {
    renderApp(<FactCheckStatus report={report({ fact_check: "passed", fact_issues: [], support_check: "issues", support_issues: [unsupported] })} />);
    expect(screen.getByTestId("fact-check-status")).toHaveTextContent("Fact check passed");
    expect(screen.getByRole("button", { name: "1 statement not backed by the cited passage" })).toBeInTheDocument();
  });
  it("shows the note when the support model could not load, and nothing for a plain not_run", () => {
    renderApp(<FactCheckStatus report={report({ fact_check: "passed", fact_issues: [], support_note: "the model could not be downloaded (offline mode)" })} />);
    expect(screen.getByTestId("support-check-note")).toHaveTextContent("Passage support not checked: the model could not be downloaded (offline mode)");
    const { container } = renderApp(<FactCheckStatus report={report({ fact_check: "not_run", fact_issues: [] })} />);
    expect(container).toBeEmptyDOMElement();
  });
  it("does not report zero checked statements", () => {
    renderApp(<FactCheckStatus report={report({ fact_check: "passed", fact_issues: [], support_check: "passed", support_checked: 0 })} />);
    expect(screen.queryByTestId("support-check-status")).toBeNull();
  });
});

describe("support issues in the list", () => {
  it("come after fact issues, contradicted first, labelled in words", () => {
    renderApp(<FactCheckDetails report={report({ support_check: "issues", support_issues: [unsupported, contradicted] })} evidence={[makeEvidence()]} />);
    const group = screen.getByTestId("support-issue-group");
    expect(within(group).getByRole("heading")).toHaveTextContent("Not backed by the cited passage");
    expect(group).toHaveTextContent("Judged by a small local model, which can be wrong.");
    const items = within(group).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Contradicted by the passage");
    expect(items[0]).toHaveTextContent("The cited passage says it runs without a server or special hardware.");
    expect(items[0]).toHaveTextContent("It needs a GPU");
    expect(items[1]).toHaveTextContent("Not found in the passage");
    expect(within(items[0]!).getByRole("button", { name: "Evidence E1" })).toBeEnabled();
    // numbering continues after the fact issues
    expect(within(screen.getByTestId("fact-issue-group")).getAllByRole("listitem")[0]).toHaveAttribute("data-fact-issue", "0");
    expect(items.map((i) => i.getAttribute("data-fact-issue"))).toEqual(["1", "2"]);
  });
  it("orders claims for inline marks the same way", () => {
    expect(orderedSupportIssues([unsupported, contradicted]).map((i) => i.verdict)).toEqual(["contradicted", "unsupported"]);
    expect(issueClaims(report({ support_check: "issues", support_issues: [unsupported, contradicted] }))).toEqual([factIssue.claim, contradicted.claim, unsupported.claim]);
  });
});

describe("canRevise", () => {
  it("needs a completed report with something to correct that was never revised", () => {
    expect(canRevise(report())).toBe(true);
    expect(canRevise(report({ fact_issues: [], support_issues: [unsupported] }))).toBe(true);
    expect(canRevise(report({ fact_issues: [], unsupported: [{ text: "x", reason: "y" }] }))).toBe(true);
    expect(canRevise(report({ fact_issues: [] }))).toBe(false);
    expect(canRevise(report({ revised_by: 9 }))).toBe(false);
    expect(canRevise(report({ revision_of: 3 }))).toBe(false);
    expect(canRevise(report({ status: "failed" }))).toBe(false);
    expect(canRevise(null)).toBe(false);
  });
});

function fakeStream(corrected: Report) {
  api.streamRevise.mockImplementation(async (_id: number, _body: unknown, opts: StreamOptions) => {
    opts.onEvent({ type: "status", data: { message: "Rewriting", report_id: corrected.id } } as never);
    opts.onEvent({ type: "delta", data: { text: corrected.answer_md } } as never);
    opts.onEvent({ type: "done", data: { report: corrected } } as never);
  });
}

describe("regenerate with corrections", () => {
  const original = report();
  const corrected = report({ id: 8, answer_md: "Qdrant is a vector database with 26,800 stars [E1].", fact_issues: [], fact_check: "passed", revision_of: 7 });

  it("offers one regeneration, then switches between the original and the corrected version", async () => {
    fakeStream(corrected);
    renderApp(<CheckedAnswer report={original} text={original.answer_md} evidence={original.evidence} />);
    expect(screen.getByTestId("fact-check-status")).toHaveTextContent("1 statement disagrees with the data");
    expect(screen.getByText("One new version with these corrections supplied. The original is kept.")).toBeInTheDocument();
    expect(screen.queryByRole("radiogroup", { name: "Answer version" })).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Regenerate with corrections" }));
    await waitFor(() => expect(screen.getByTestId("fact-check-status")).toHaveTextContent("Fact check passed"));
    // the request goes to the model that wrote the original
    expect(api.streamRevise).toHaveBeenCalledWith(7, { route: { provider_id: "fake", model: "fake-wrongfacts" }, confirm_cloud: false }, expect.anything());
    expect(screen.getByTestId("checked-answer")).toHaveAttribute("data-view", "corrected");
    expect(screen.getByText(/with 26,800 stars/)).toBeInTheDocument();
    expect(screen.queryByTestId("fact-issues")).toBeNull();
    expect(screen.queryByRole("button", { name: "Regenerate with corrections" })).toBeNull();
    expect(screen.getByRole("link", { name: "Open the corrected report" })).toHaveAttribute("href", "/reports/8");

    await userEvent.click(screen.getByRole("radio", { name: "Original" }));
    expect(screen.getByTestId("checked-answer")).toHaveAttribute("data-view", "original");
    expect(screen.getByTestId("fact-check-status")).toHaveTextContent("1 statement disagrees with the data");
    expect(screen.getByTestId("fact-issues")).toHaveTextContent("987,654,321 does not appear in the evidence");
    // the original cannot be regenerated a second time
    expect(screen.queryByRole("button", { name: "Regenerate with corrections" })).toBeNull();

    await userEvent.click(screen.getByRole("radio", { name: "Corrected" }));
    expect(screen.getByTestId("fact-check-status")).toHaveTextContent("Fact check passed");
  });

  it("says plainly when the corrected version still has issues and offers no second regeneration", async () => {
    fakeStream(report({ id: 9, revision_of: 7 }));
    renderApp(<CheckedAnswer report={original} text={original.answer_md} evidence={original.evidence} />);
    await userEvent.click(screen.getByRole("button", { name: "Regenerate with corrections" }));
    expect(await screen.findByTestId("revise-remaining")).toHaveTextContent("The corrected version still has 1 statement that does not pass the checks.");
    expect(screen.queryByRole("button", { name: "Regenerate with corrections" })).toBeNull();
  });

  it("has no regenerate button for a clean report, a revision, or an already revised report", () => {
    for (const r of [report({ fact_issues: [], fact_check: "passed" }), report({ revision_of: 3 }), report({ revised_by: 12 })]) {
      const { unmount } = renderApp(<CheckedAnswer report={r} text={r.answer_md} evidence={r.evidence} />);
      expect(screen.queryByRole("button", { name: "Regenerate with corrections" })).toBeNull();
      unmount();
    }
  });

  it("shows nothing but the text while the original is still streaming", () => {
    renderApp(<CheckedAnswer report={null} text="Qdrant is" evidence={[]} streaming />);
    expect(screen.queryByTestId("fact-check-status")).toBeNull();
    expect(screen.getByText(/Qdrant is/)).toBeInTheDocument();
  });
});
