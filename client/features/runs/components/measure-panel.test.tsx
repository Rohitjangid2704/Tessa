import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { CaseMeasure } from "@/lib/api/types";
import { formatRate } from "../measure-format";
import { MeasureChip, MeasurePanel } from "./measure-panel";

function makeMeasure(overrides: Partial<CaseMeasure> = {}): CaseMeasure {
  return {
    total: 50,
    passed: 42,
    rate: 0.84,
    min_rate: 0.95,
    failing: [
      { index: 3, case: { room: "103", nights: "2" }, reason: "The total was wrong" },
      { index: 7, case: { room: "107", nights: "4" }, reason: "The city tax was missing" },
    ],
    failing_total: 2,
    ...overrides,
  };
}

describe("MeasurePanel", () => {
  it("states how many cases passed and the rate", () => {
    render(<MeasurePanel measure={makeMeasure()} />);

    expect(screen.getByText("42 of 50 cases passed (84%)")).toBeInTheDocument();
  });

  it("shows the rate on a meter and marks the threshold", () => {
    render(<MeasurePanel measure={makeMeasure()} />);

    const meter = screen.getByRole("meter", { name: "Pass rate" });
    expect(meter).toHaveAttribute("aria-valuenow", "84");
    expect(meter).toHaveAttribute("aria-valuetext", "84%, threshold 95%");
    const marker = document.querySelector('[data-slot="measure-threshold"]');
    expect(marker).toHaveStyle({ left: "95%" });
    expect(screen.getByText("The rate is below it.")).toBeInTheDocument();
  });

  it("says when the rate meets the threshold", () => {
    render(<MeasurePanel measure={makeMeasure({ passed: 49, rate: 0.98 })} />);

    expect(screen.getByText("The rate meets it.")).toBeInTheDocument();
  });

  it("draws no marker when the scenario has no threshold", () => {
    render(<MeasurePanel measure={makeMeasure({ min_rate: null })} />);

    expect(document.querySelector('[data-slot="measure-threshold"]')).toBeNull();
    expect(screen.getByText("No pass threshold is set.")).toBeInTheDocument();
    expect(screen.getByRole("meter")).toHaveAttribute(
      "aria-valuetext",
      "84%, threshold no threshold",
    );
  });

  it("lists every failing case with its index, columns and reason", () => {
    render(<MeasurePanel measure={makeMeasure()} />);

    const table = screen.getByRole("table", { name: "Failing cases" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3);
    const cells = within(table).getAllByRole("cell");
    expect(cells.slice(0, 3).map((cell) => cell.textContent)).toEqual([
      "3",
      "room=103, nights=2",
      "The total was wrong",
    ]);
    expect(screen.queryByText(/more not shown/)).not.toBeInTheDocument();
  });

  it("counts the failing cases that are not listed", () => {
    render(<MeasurePanel measure={makeMeasure({ failing_total: 32 })} />);

    expect(screen.getByText("30 more not shown")).toBeInTheDocument();
  });

  it("shows no table when every case passed", () => {
    render(
      <MeasurePanel
        measure={makeMeasure({ passed: 50, rate: 1, failing: [], failing_total: 0 })}
      />,
    );

    expect(screen.getByText("No case failed.")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});

describe("MeasureChip", () => {
  it("shows the count and the rate in the tone of the threshold", () => {
    render(<MeasureChip measure={makeMeasure()} />);

    const chip = screen.getByText("42/50 (84%)");
    expect(chip).toHaveAttribute("data-tone", "verdict-fail");
  });

  it("is neutral without a threshold", () => {
    render(<MeasureChip measure={makeMeasure({ min_rate: null })} />);

    expect(screen.getByText("42/50 (84%)")).toHaveAttribute("data-tone", "hollow");
  });
});

describe("formatRate", () => {
  it("keeps one decimal and never rounds a miss up to a full pass", () => {
    expect(formatRate(0.84)).toBe("84%");
    expect(formatRate(0.946)).toBe("94.6%");
    expect(formatRate(1)).toBe("100%");
    expect(formatRate(0.9996)).toBe("99.9%");
    expect(formatRate(0)).toBe("0%");
  });
});
