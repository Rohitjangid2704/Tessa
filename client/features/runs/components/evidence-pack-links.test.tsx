import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api/errors";
import { makeRun, RUN_ID } from "@/tests/utils/run-detail-fixtures";
import { renderWithProviders, screen, userEvent, waitFor } from "@/tests/utils/render";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

const download = vi.hoisted(() => ({ downloadAuthedFile: vi.fn() }));

vi.mock("@/lib/api/download", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/download")>()),
  downloadAuthedFile: download.downloadAuthedFile,
}));

const { EvidencePackLinks, evidencePackFallbackFilename, evidencePackPath } =
  await import("./evidence-pack-links");

const JSON_BUTTON = "Download the evidence pack as JSON";
const HTML_BUTTON = "Download the printable evidence pack";

function downloaded(filename: string) {
  return { blob: new Blob([]), filename, contentType: "application/json" };
}

beforeEach(() => {
  download.downloadAuthedFile.mockReset();
});

describe("evidence pack paths", () => {
  it("points at the evidence pack routes of the run", () => {
    expect(evidencePackPath(RUN_ID, "json")).toBe(`/api/v1/runs/${RUN_ID}/evidence-pack`);
    expect(evidencePackPath(RUN_ID, "html")).toBe(`/api/v1/runs/${RUN_ID}/evidence-pack.html`);
  });

  it("names the files after the run when the server names none", () => {
    expect(evidencePackFallbackFilename(RUN_ID, "json")).toBe(`run-${RUN_ID}-evidence-pack.json`);
    expect(evidencePackFallbackFilename(RUN_ID, "html")).toBe(`run-${RUN_ID}-evidence-pack.html`);
  });
});

describe("EvidencePackLinks", () => {
  it("is switched off while the run has not finished", () => {
    renderWithProviders(<EvidencePackLinks run={makeRun({ status: "running" })} />);

    expect(screen.getByRole("button", { name: JSON_BUTTON })).toBeDisabled();
    expect(screen.getByRole("button", { name: HTML_BUTTON })).toBeDisabled();
  });

  it("downloads the JSON pack of a finished run", async () => {
    download.downloadAuthedFile.mockResolvedValue(downloaded("pack.json"));
    renderWithProviders(<EvidencePackLinks run={makeRun({ status: "completed" })} />);

    await userEvent.click(screen.getByRole("button", { name: JSON_BUTTON }));

    await waitFor(() => expect(download.downloadAuthedFile).toHaveBeenCalledTimes(1));
    expect(download.downloadAuthedFile).toHaveBeenCalledWith(
      `/api/v1/runs/${RUN_ID}/evidence-pack`,
      { accept: "application/json", fallbackFilename: `run-${RUN_ID}-evidence-pack.json` },
    );
  });

  it("downloads the printable page of a finished run", async () => {
    download.downloadAuthedFile.mockResolvedValue(downloaded("pack.html"));
    renderWithProviders(<EvidencePackLinks run={makeRun({ status: "failed" })} />);

    await userEvent.click(screen.getByRole("button", { name: HTML_BUTTON }));

    await waitFor(() => expect(download.downloadAuthedFile).toHaveBeenCalledTimes(1));
    expect(download.downloadAuthedFile).toHaveBeenCalledWith(
      `/api/v1/runs/${RUN_ID}/evidence-pack.html`,
      { accept: "text/html", fallbackFilename: `run-${RUN_ID}-evidence-pack.html` },
    );
  });

  it("stays usable after the server refuses", async () => {
    download.downloadAuthedFile.mockRejectedValue(
      new ApiError({
        status: 409,
        code: "evidence_pack_not_ready",
        message: "Not ready",
        requestId: "req-1",
      }),
    );
    renderWithProviders(<EvidencePackLinks run={makeRun({ status: "completed" })} />);

    await userEvent.click(screen.getByRole("button", { name: JSON_BUTTON }));

    await waitFor(() => expect(screen.getByRole("button", { name: JSON_BUTTON })).toBeEnabled());
    expect(screen.getByRole("button", { name: HTML_BUTTON })).toBeEnabled();
  });
});
