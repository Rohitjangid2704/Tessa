import { expect, test, type Response } from "@playwright/test";

const API_PATH_PREFIX = "/api/v1/";
const SERVICE_UNAVAILABLE = 503;
const MISSING_ROUTE_STATUSES = new Set([404, 405]);
const SERVER_ERROR_FROM = 500;
const SETTLE_MS = 1500;
const TEST_TIMEOUT_MS = 120_000;

function isApiCall(response: Response): boolean {
  return new URL(response.url()).pathname.startsWith(API_PATH_PREFIX);
}

function isFailedApiCall(response: Response): boolean {
  if (!isApiCall(response)) {
    return false;
  }
  const status = response.status();
  return (
    MISSING_ROUTE_STATUSES.has(status) ||
    (status >= SERVER_ERROR_FROM && status !== SERVICE_UNAVAILABLE)
  );
}

test("every sidebar item loads without a missing or failing API call", async ({ page }) => {
  test.setTimeout(TEST_TIMEOUT_MS);
  const failedCalls: string[] = [];
  const pageErrors: string[] = [];
  let apiCallCount = 0;
  page.on("response", (response) => {
    if (isApiCall(response)) {
      apiCallCount += 1;
    }
    if (isFailedApiCall(response)) {
      failedCalls.push(
        `${response.status()} ${response.request().method()} ${new URL(response.url()).pathname}`,
      );
    }
  });
  page.on("pageerror", (error) => pageErrors.push(error.message));

  await page.goto("/");
  const navigation = page.getByRole("navigation", { name: "Main" });
  await expect(navigation).toBeVisible();
  const entries = await navigation.getByRole("link").evaluateAll((links) =>
    links.map((link) => ({
      label: link.textContent?.trim() ?? "",
      href: link.getAttribute("href"),
    })),
  );
  expect(entries.length).toBeGreaterThan(0);

  for (const entry of entries) {
    expect(entry.href, `the sidebar item ${entry.label} has no link`).not.toBeNull();
    await page.goto(entry.href ?? "/");
    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
    await page.waitForTimeout(SETTLE_MS);
  }

  expect(apiCallCount, "the pages made no API call at all").toBeGreaterThan(entries.length);
  expect(failedCalls).toEqual([]);
  expect(pageErrors).toEqual([]);
});
