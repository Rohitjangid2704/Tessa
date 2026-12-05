import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MEMBER_USER } from "@/mocks/factories/users";
import { signInAs } from "@/tests/utils/api-session";
import { resetLocation } from "@/tests/utils/fake-navigation";
import { renderWithProviders, screen } from "@/tests/utils/render";
import { server } from "@/tests/utils/server";
import { TrustBlock } from "./trust-block";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

vi.mock("next/navigation", async () => await import("@/tests/utils/fake-navigation"));

const EMPTY = {
  suite_power: null,
  mutants: 0,
  mutation_measured_at: null,
  judge_agreement: null,
  judge_labels: 0,
  verdicts_by_tier: { code: 0, laya: 0, judge: 0, human: 0 },
  uncertain: 0,
  pass_hat_k: null,
  flaky_rate: null,
};

beforeEach(async () => {
  resetLocation("/");
  await signInAs(MEMBER_USER);
});

describe("TrustBlock", () => {
  it("shows the five measures of a run, each with what it rests on", async () => {
    renderWithProviders(<TrustBlock scope={{ runId: "00000000-0000-4000-8000-000000000001" }} />);

    expect(await screen.findByText("How far to trust these verdicts")).toBeInTheDocument();
    expect(screen.getByText("75% of 8 mutants killed")).toBeInTheDocument();
    expect(screen.getByText("kappa 0.62")).toBeInTheDocument();
    expect(screen.getByText("41 human labels behind it.")).toBeInTheDocument();
    expect(screen.getByText("code 120, Laya 14, judge 9, human 3")).toBeInTheDocument();
    expect(screen.getByText(/4 still uncertain/)).toBeInTheDocument();
    expect(screen.getByText("88%")).toBeInTheDocument();
    expect(screen.getByText("3%")).toBeInTheDocument();
  });

  it("says plainly when nothing has been measured yet", async () => {
    server.use(http.get("*/api/v1/trust", () => HttpResponse.json(EMPTY)));
    renderWithProviders(<TrustBlock scope={{ targetId: null }} />);

    expect(await screen.findByText("not measured")).toBeInTheDocument();
    expect(screen.getByText("too few labels")).toBeInTheDocument();
    expect(screen.getByText("No mutation run has finished yet.")).toBeInTheDocument();
    expect(screen.getAllByText("n/a")).toHaveLength(2);
  });
});
