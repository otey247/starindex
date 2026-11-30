import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AppSettings } from "@/api/types";
import { renderApp } from "@/test/utils";
import { SHRINK_CONFIRM_TEXT, TiersGroup } from "./GeneralSettings";

const api = vi.hoisted(() => ({ enqueueJob: vi.fn() }));
vi.mock("@/api/client", () => ({ api }));

const indexing = (over: Record<string, unknown> = {}) => ({ tiering_enabled: true, tail_level: "readme", max_chunks_readme: 40, max_chunks_docs: 400, max_chunks_deep: 2000, ...over }) as unknown as AppSettings["indexing"];

beforeEach(() => {
  api.enqueueJob.mockReset();
  api.enqueueJob.mockResolvedValue({ id: 1 });
});

describe("TiersGroup", () => {
  it("shows the policy, the tail level and the three passage caps", async () => {
    const onChange = vi.fn();
    renderApp(<TiersGroup indexing={indexing()} onChange={onChange} />);
    expect(screen.getByText(/get full documentation\. The long tail gets the README only, which costs one GitHub request each\./)).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Tiered indexing" })).toHaveAttribute("aria-checked", "true");
    const tail = screen.getByRole("combobox", { name: "Tail level" });
    expect(tail).toHaveValue("readme");
    expect(within(tail).getAllByRole("option").map((o) => o.textContent)).toEqual(["Metadata", "README only", "Documentation"]);
    expect(screen.getByLabelText("Max passages, README only")).toHaveValue(40);
    expect(screen.getByLabelText("Max passages, Documentation")).toHaveValue(400);
    expect(screen.getByLabelText("Max passages, Deep")).toHaveValue(2000);

    await userEvent.selectOptions(tail, "metadata");
    expect(onChange).toHaveBeenCalledWith({ tail_level: "metadata" });
    await userEvent.click(screen.getByRole("switch", { name: "Tiered indexing" }));
    expect(onChange).toHaveBeenCalledWith({ tiering_enabled: false });
    const cap = screen.getByLabelText("Max passages, Documentation");
    await userEvent.clear(cap);
    await userEvent.type(cap, "250{Enter}");
    expect(onChange).toHaveBeenCalledWith({ max_chunks_docs: 250 });
  });

  it("'Apply tiers' queues the job without downgrading", async () => {
    renderApp(<TiersGroup indexing={indexing()} onChange={() => {}} />);
    await userEvent.click(screen.getByRole("button", { name: "Apply tiers" }));
    await waitFor(() => expect(api.enqueueJob).toHaveBeenCalledWith("apply_index_tiers", { downgrade: false }));
  });

  it("'Apply and shrink' asks first, saying what is deleted and what is left alone", async () => {
    renderApp(<TiersGroup indexing={indexing()} onChange={() => {}} />);
    await userEvent.click(screen.getByRole("button", { name: "Apply and shrink" }));
    expect(api.enqueueJob).not.toHaveBeenCalled();
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(SHRINK_CONFIRM_TEXT);
    expect(SHRINK_CONFIRM_TEXT).toMatch(/Re-indexes every policy-managed repository at its tier/);
    expect(SHRINK_CONFIRM_TEXT).toMatch(/deletes the extra passages of those indexed above it/);
    expect(SHRINK_CONFIRM_TEXT).toMatch(/pinned to a level are untouched/);
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(api.enqueueJob).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("button", { name: "Apply and shrink" }));
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Apply and shrink" }));
    await waitFor(() => expect(api.enqueueJob).toHaveBeenCalledWith("apply_index_tiers", { downgrade: true }));
  });

  it("disables the actions while tiering is off", () => {
    renderApp(<TiersGroup indexing={indexing({ tiering_enabled: false })} onChange={() => {}} />);
    expect(screen.getByRole("button", { name: "Apply tiers" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Apply and shrink" })).toBeDisabled();
    expect(screen.getByRole("combobox", { name: "Tail level" })).toBeDisabled();
  });
});
