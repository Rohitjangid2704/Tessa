import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import type { ReactElement } from "react";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { qk } from "@/lib/api/query-keys";
import { buildTargetSummary, type TargetSummary } from "@/mocks/factories/targets";
import { MEMBER_USER } from "@/mocks/factories/users";
import { STAGE_ONE_IDS } from "@/mocks/stage1/seed";
import { signInAs } from "@/tests/utils/api-session";
import { resetLocation } from "@/tests/utils/fake-navigation";
import { renderWithProviders } from "@/tests/utils/render";
import {
  CURRENT_TARGET_STORAGE_KEY,
  defaultTargetId,
  destinationAfterSwitch,
  isTargetId,
  readLastTarget,
  rememberTarget,
  resolveCurrentTarget,
  targetIdFromPath,
  useCurrentTarget,
  useRememberCurrentTarget,
} from "./current-target";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

vi.mock("next/navigation", async () => await import("@/tests/utils/fake-navigation"));

const GRACIE = STAGE_ONE_IDS.gracie;
const BILLING = STAGE_ONE_IDS.billing;
const SHOP = STAGE_ONE_IDS.liveShop;
const LEGACY = STAGE_ONE_IDS.legacyPortal;

const GRACIE_SUMMARY = buildTargetSummary({
  id: GRACIE,
  name: "Gracie",
  created_at: "2026-09-10T08:00:00.000Z",
});
const BILLING_SUMMARY = buildTargetSummary({
  id: BILLING,
  name: "Billing API",
  created_at: "2026-09-12T08:00:00.000Z",
});
const LEGACY_SUMMARY = buildTargetSummary({
  id: LEGACY,
  name: "Legacy Portal",
  created_at: "2026-09-01T08:00:00.000Z",
  archived_at: "2026-09-20T08:00:00.000Z",
});

function params(search: string): URLSearchParams {
  return new URLSearchParams(search);
}

function clientWithTargets(items: readonly TargetSummary[]): QueryClient {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  client.setQueryData(qk.targets.options(), {
    items: [...items],
    next_cursor: null,
    total: items.length,
  });
  return client;
}

function withClient(client: QueryClient, ui: ReactElement): ReactElement {
  return <QueryClientProvider client={client}>{ui}</QueryClientProvider>;
}

function renderWithTargets(ui: ReactElement, items: readonly TargetSummary[] = []) {
  return render(withClient(clientWithTargets(items), ui));
}

function Probe() {
  const current = useCurrentTarget();
  return (
    <p data-testid="probe">
      {`${current.targetId ?? "none"}|${current.source ?? "none"}|${String(current.isResolved)}`}
    </p>
  );
}

function RememberingProbe() {
  useRememberCurrentTarget();
  return <Probe />;
}

function probeText(): string {
  return screen.getByTestId("probe").textContent ?? "";
}

beforeEach(() => {
  resetLocation("/");
  window.localStorage.clear();
  rememberTarget(null);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("isTargetId and targetIdFromPath", () => {
  it("accepts only hyphenated UUIDs", () => {
    expect(isTargetId(GRACIE)).toBe(true);
    expect(isTargetId(GRACIE.toUpperCase())).toBe(true);
    expect(isTargetId("gracie")).toBe(false);
    expect(isTargetId(`${GRACIE}x`)).toBe(false);
    expect(isTargetId(null)).toBe(false);
    expect(isTargetId(undefined)).toBe(false);
  });

  it("reads the id from the target pages and ignores everything else", () => {
    expect(targetIdFromPath(`/targets/${GRACIE}`)).toBe(GRACIE);
    expect(targetIdFromPath(`/targets/${GRACIE}/bundles/abc`)).toBe(GRACIE);
    expect(targetIdFromPath("/targets/new")).toBeNull();
    expect(targetIdFromPath("/targets")).toBeNull();
    expect(targetIdFromPath("/catalog")).toBeNull();
    expect(targetIdFromPath(null)).toBeNull();
  });
});

describe("resolveCurrentTarget precedence", () => {
  it("lets ?target_id= win over the path and over the last used target", () => {
    expect(
      resolveCurrentTarget({
        searchParams: params(`target_id=${GRACIE}`),
        pathname: `/targets/${BILLING}`,
        stored: SHOP,
      }),
    ).toEqual({ targetId: GRACIE, source: "url" });
  });

  it("uses the target of a /targets/[id] page before the last used target", () => {
    expect(
      resolveCurrentTarget({
        searchParams: params(""),
        pathname: `/targets/${BILLING}/bundles`,
        stored: SHOP,
      }),
    ).toEqual({ targetId: BILLING, source: "path" });
  });

  it("falls back to the last used target", () => {
    expect(
      resolveCurrentTarget({ searchParams: params(""), pathname: "/catalog", stored: SHOP }),
    ).toEqual({ targetId: SHOP, source: "stored" });
  });

  it("ignores a malformed target_id and a malformed stored value", () => {
    expect(
      resolveCurrentTarget({
        searchParams: params("target_id=not-an-id"),
        pathname: "/catalog",
        stored: SHOP,
      }),
    ).toEqual({ targetId: SHOP, source: "stored" });
    expect(
      resolveCurrentTarget({
        searchParams: params("target_id=not-an-id"),
        pathname: "/catalog",
        stored: "junk",
      }),
    ).toEqual({ targetId: null, source: null });
  });

  it("resolves to nothing without a url, path or stored target", () => {
    expect(resolveCurrentTarget({ searchParams: null, pathname: "/", stored: null })).toEqual({
      targetId: null,
      source: null,
    });
  });
});

describe("defaultTargetId", () => {
  it("picks the oldest active target", () => {
    expect(defaultTargetId([BILLING_SUMMARY, GRACIE_SUMMARY])).toBe(GRACIE);
  });

  it("skips archived targets, even when they are the oldest", () => {
    expect(defaultTargetId([LEGACY_SUMMARY, BILLING_SUMMARY])).toBe(BILLING);
  });

  it("has no default without an active target", () => {
    expect(defaultTargetId([LEGACY_SUMMARY])).toBeNull();
    expect(defaultTargetId([])).toBeNull();
    expect(defaultTargetId(undefined)).toBeNull();
  });
});

describe("useCurrentTarget", () => {
  it("reads the last used target from localStorage", () => {
    window.localStorage.setItem(CURRENT_TARGET_STORAGE_KEY, SHOP);

    renderWithTargets(<Probe />, [GRACIE_SUMMARY]);

    expect(probeText()).toBe(`${SHOP}|stored|true`);
  });

  it("prefers the URL over localStorage and follows URL changes", () => {
    window.localStorage.setItem(CURRENT_TARGET_STORAGE_KEY, SHOP);
    resetLocation(`/catalog?target_id=${BILLING}`);

    renderWithTargets(<Probe />, [GRACIE_SUMMARY]);

    expect(probeText()).toBe(`${BILLING}|url|true`);
  });

  it("does not load the target list while a target is known", () => {
    window.localStorage.setItem(CURRENT_TARGET_STORAGE_KEY, SHOP);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(withClient(client, <Probe />));

    expect(probeText()).toBe(`${SHOP}|stored|true`);
    expect(client.getQueryState(qk.targets.options())?.fetchStatus).toBe("idle");
  });

  it("reports unresolved with no target at all on the server snapshot", () => {
    window.localStorage.setItem(CURRENT_TARGET_STORAGE_KEY, SHOP);

    const html = renderToString(withClient(new QueryClient(), <Probe />));

    expect(html).toContain("none|none|false");
  });

  it("falls back to the oldest active target when nothing else is known", () => {
    renderWithTargets(<Probe />, [LEGACY_SUMMARY, BILLING_SUMMARY, GRACIE_SUMMARY]);

    expect(probeText()).toBe(`${GRACIE}|default|true`);
  });

  it("waits for the target list before it resolves", async () => {
    await signInAs(MEMBER_USER);

    renderWithProviders(<Probe />);

    expect(probeText()).toBe("none|none|false");
    await waitFor(() => expect(probeText()).toBe(`${GRACIE}|default|true`));
  });

  it("resolves to nothing when no target is active", () => {
    renderWithTargets(<Probe />, [LEGACY_SUMMARY]);

    expect(probeText()).toBe("none|none|true");
  });

  it("re-renders when the last used target changes, in this tab and from another tab", () => {
    renderWithTargets(<Probe />);
    expect(probeText()).toBe("none|none|true");

    act(() => rememberTarget(BILLING));
    expect(probeText()).toBe(`${BILLING}|stored|true`);

    act(() => {
      window.localStorage.setItem(CURRENT_TARGET_STORAGE_KEY, SHOP);
      window.dispatchEvent(new StorageEvent("storage", { key: CURRENT_TARGET_STORAGE_KEY }));
    });
    expect(probeText()).toBe(`${SHOP}|stored|true`);
  });

  it("keeps working in memory when localStorage throws", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("denied", "SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("denied", "SecurityError");
    });
    renderWithTargets(<Probe />);
    expect(probeText()).toBe("none|none|true");

    act(() => rememberTarget(GRACIE));

    expect(probeText()).toBe(`${GRACIE}|stored|true`);
    expect(readLastTarget()).toBe(GRACIE);
  });
});

describe("rememberTarget", () => {
  it("stores a valid id, clears with null and refuses a malformed id", () => {
    rememberTarget(GRACIE);
    expect(window.localStorage.getItem(CURRENT_TARGET_STORAGE_KEY)).toBe(GRACIE);

    rememberTarget("junk");
    expect(window.localStorage.getItem(CURRENT_TARGET_STORAGE_KEY)).toBe(GRACIE);

    rememberTarget(null);
    expect(window.localStorage.getItem(CURRENT_TARGET_STORAGE_KEY)).toBeNull();
  });

  it("does not notify when nothing changed", () => {
    rememberTarget(GRACIE);
    const setItem = vi.spyOn(Storage.prototype, "setItem");

    rememberTarget(GRACIE);

    expect(setItem).not.toHaveBeenCalled();
  });
});

describe("useRememberCurrentTarget", () => {
  it("remembers the target of the URL as the last used target", () => {
    resetLocation(`/catalog?target_id=${BILLING}`);

    renderWithTargets(<RememberingProbe />);

    expect(window.localStorage.getItem(CURRENT_TARGET_STORAGE_KEY)).toBe(BILLING);
  });

  it("remembers the target of a target page", () => {
    resetLocation(`/targets/${SHOP}/environment`);

    renderWithTargets(<RememberingProbe />);

    expect(window.localStorage.getItem(CURRENT_TARGET_STORAGE_KEY)).toBe(SHOP);
  });

  it("leaves the last used target alone when none is in the URL", () => {
    window.localStorage.setItem(CURRENT_TARGET_STORAGE_KEY, SHOP);

    renderWithTargets(<RememberingProbe />);

    expect(window.localStorage.getItem(CURRENT_TARGET_STORAGE_KEY)).toBe(SHOP);
  });

  it("does not remember the default target", () => {
    renderWithTargets(<RememberingProbe />, [GRACIE_SUMMARY]);

    expect(probeText()).toBe(`${GRACIE}|default|true`);
    expect(window.localStorage.getItem(CURRENT_TARGET_STORAGE_KEY)).toBeNull();
  });
});

describe("destinationAfterSwitch", () => {
  it("moves a target page to the same tab of the new target", () => {
    expect(destinationAfterSwitch(`/targets/${GRACIE}`, params(""), BILLING)).toEqual({
      href: `/targets/${BILLING}`,
      replace: false,
    });
    expect(destinationAfterSwitch(`/targets/${GRACIE}/bundles`, params(""), BILLING)).toEqual({
      href: `/targets/${BILLING}/bundles`,
      replace: false,
    });
    expect(destinationAfterSwitch(`/targets/${GRACIE}/environment`, params(""), BILLING)).toEqual({
      href: `/targets/${BILLING}/environment`,
      replace: false,
    });
  });

  it("drops the bundle of the old target when switching from a bundle page", () => {
    expect(
      destinationAfterSwitch(`/targets/${GRACIE}/bundles/0198f6f2`, params(""), BILLING),
    ).toEqual({ href: `/targets/${BILLING}/bundles`, replace: false });
  });

  it("replaces target_id on pages that carry the target and drops other filters", () => {
    expect(
      destinationAfterSwitch("/catalog", params(`target_id=${GRACIE}&area=Rooms`), BILLING),
    ).toEqual({ href: `/catalog?target_id=${BILLING}`, replace: true });
    expect(destinationAfterSwitch("/runs", params(""), BILLING)).toEqual({
      href: `/runs?target_id=${BILLING}`,
      replace: true,
    });
  });

  it("only remembers the target on pages that do not carry one", () => {
    expect(destinationAfterSwitch("/targets", params(""), BILLING)).toBeNull();
    expect(destinationAfterSwitch("/settings", params(""), BILLING)).toBeNull();
    expect(destinationAfterSwitch("/targets/new", params(""), BILLING)).toBeNull();
  });
});
