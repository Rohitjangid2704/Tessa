import { describe, expect, it } from "vitest";
import { buildFinding } from "@/mocks/factories/finding";
import { renderWithProviders, screen } from "@/tests/utils/render";
import { previewHost, readVerification, shortCommit } from "../detail-schemas";
import { VerifiedNotice } from "./verified-notice";

const COMMIT = "9f3c2a1b7d8e4f60a5b1c2d3e4f5a6b7c8d9e0f1";
const PREVIEW = "https://pr-42.preview.example.test/app";
const IDS = {
  id: "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9a10",
  target_id: "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9a11",
};

const VERIFIED = {
  ...IDS,
  status: "verifying" as const,
  verified_commit: COMMIT,
  verified_at: "2026-11-18T09:30:00.000Z",
  verified_url: PREVIEW,
};

describe("VerifiedNotice", () => {
  it("names the short commit, the date and the preview host", () => {
    renderWithProviders(<VerifiedNotice finding={buildFinding(VERIFIED)} />);

    expect(screen.getByText("Verified, not yet resolved")).toBeInTheDocument();
    expect(screen.getByText("9f3c2a1")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "pr-42.preview.example.test" })).toHaveAttribute(
      "href",
      PREVIEW,
    );
    expect(screen.getByText(/on the preview/)).toBeInTheDocument();
  });

  it("leaves the commit out when the run named none", () => {
    renderWithProviders(
      <VerifiedNotice finding={buildFinding({ ...VERIFIED, verified_commit: null })} />,
    );

    expect(screen.getByText("Verified, not yet resolved")).toBeInTheDocument();
    expect(screen.queryByText("9f3c2a1")).not.toBeInTheDocument();
  });

  it.each([
    ["resolved" as const, VERIFIED.verified_at],
    ["verifying" as const, null],
  ])("shows nothing for a %s finding with verified_at %s", (status, verifiedAt) => {
    renderWithProviders(
      <VerifiedNotice finding={buildFinding({ ...VERIFIED, status, verified_at: verifiedAt })} />,
    );

    expect(screen.queryByText("Verified, not yet resolved")).not.toBeInTheDocument();
  });
});

describe("verification helpers", () => {
  it("cuts a commit to seven characters", () => {
    expect(shortCommit(COMMIT)).toBe("9f3c2a1");
    expect(shortCommit("abc")).toBe("abc");
  });

  it("reads the host of a web address only", () => {
    expect(previewHost(PREVIEW)).toBe("pr-42.preview.example.test");
    expect(previewHost("javascript:alert(1)")).toBeNull();
    expect(previewHost(null)).toBeNull();
  });

  it("reads a verification only from a verifying finding that has a date", () => {
    expect(readVerification(buildFinding(VERIFIED))).toEqual({
      commit: COMMIT,
      at: VERIFIED.verified_at,
      url: PREVIEW,
      host: "pr-42.preview.example.test",
    });
    expect(readVerification(buildFinding({ ...VERIFIED, status: "in_fix" }))).toBeNull();
  });
});
