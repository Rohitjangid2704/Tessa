import type { Page, Route } from "@playwright/test";

const TARGET_LIST_REQUEST = /\/api\/v1\/targets(\?|$)/;

interface ListedTarget {
  archived_at: string | null;
}

interface TargetList {
  items: ListedTarget[];
}

async function answerWithArchivedTargets(route: Route): Promise<void> {
  if (route.request().method() !== "GET") {
    await route.fallback();
    return;
  }
  const url = new URL(route.request().url());
  url.searchParams.set("include_archived", "true");
  const response = await route.fetch({ url: url.toString() });
  const { items } = (await response.json()) as TargetList;
  const archived = items.filter((item) => item.archived_at !== null);
  await route.fulfill({
    response,
    json: { items: archived, next_cursor: null, total: archived.length },
  });
}

export async function listOnlyArchivedTargets(page: Page): Promise<() => Promise<void>> {
  await page.route(TARGET_LIST_REQUEST, answerWithArchivedTargets);
  return () => page.unroute(TARGET_LIST_REQUEST, answerWithArchivedTargets);
}
