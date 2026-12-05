import { expect, test, type Locator, type Page } from "@playwright/test";
import { SIGNED_OUT_STORAGE_STATE } from "../helpers/auth-files";
import { readE2eCredentials } from "../helpers/env";
import { signInThroughForm } from "../helpers/login";

const SETTLE_TIMEOUT_MS = 15_000;

const pages: ReadonlyArray<{ link: string; path: string; loaded: (page: Page) => Locator }> = [
  {
    link: "Scenarios",
    path: "/scenarios",
    loaded: (page) => page.getByText(/^Showing \d+ of \d+ scenarios$/),
  },
  { link: "Runs", path: "/runs", loaded: (page) => page.getByText(/^Showing \d+ of \d+ runs$/) },
  {
    link: "Findings",
    path: "/findings",
    loaded: (page) => page.getByRole("heading", { level: 2, name: /^New/ }),
  },
  {
    link: "Seeds",
    path: "/seeds",
    loaded: (page) => page.getByText(/^Showing \d+ of \d+ versions$/),
  },
];

const navLabels = [
  "Targets",
  "Catalog",
  "Coverage",
  "Scenarios",
  "Runs",
  "Findings",
  "Labels",
  "Mutation",
  "Seeds",
  "Oracle",
  "Settings",
];

test.describe("signed out", () => {
  test.use({ storageState: SIGNED_OUT_STORAGE_STATE });

  test("redirects to login and keeps the callback URL", async ({ page }) => {
    await page.goto("/runs");

    await expect(page).toHaveURL(/\/login\?callbackUrl=%2Fruns$/);
    await expect(page.getByRole("button", { name: /sign in/i })).toBeVisible();
  });

  test("signs in, returns to the page asked for and shows the whole shell", async ({ page }) => {
    await page.goto("/settings");
    await expect(page).toHaveURL(/\/login\?callbackUrl=%2Fsettings$/);

    await signInThroughForm(page, readE2eCredentials());

    await expect(page).toHaveURL(/\/settings$/);
    await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();

    const nav = page.getByRole("navigation", { name: "Main" });
    await expect(nav.getByRole("link")).toHaveText(navLabels);
    await expect(nav.getByRole("link", { name: "Settings" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    await expect(page.getByRole("link", { name: "Tessa home" })).toBeVisible();

    for (const shellPage of pages) {
      await nav.getByRole("link", { name: shellPage.link }).click();

      await expect(page).toHaveURL(new RegExp(`${shellPage.path}(\\?target_id=[0-9a-f-]{36})?$`));
      await expect(page.getByRole("heading", { level: 1, name: shellPage.link })).toBeVisible();
      await expect(shellPage.loaded(page)).toBeVisible({ timeout: SETTLE_TIMEOUT_MS });
      await expect(nav.getByRole("link", { name: shellPage.link })).toHaveAttribute(
        "aria-current",
        "page",
      );
      await expect(nav.locator("[aria-current=page]")).toHaveCount(1);
    }

    await page.getByRole("link", { name: "Tessa home" }).click();
    await expect(page).toHaveURL(/\/$/);
    await expect(page.getByRole("heading", { level: 1, name: "Home" })).toBeVisible();
    await expect(page.getByRole("table", { name: "Last runs" })).toBeVisible({
      timeout: SETTLE_TIMEOUT_MS,
    });
  });
});

test.describe("signed in", () => {
  test("lists the pages with the Truth group, the user menu and a working sign out", async ({
    page,
  }) => {
    await page.goto("/");

    const nav = page.getByRole("navigation", { name: "Main" });
    await expect(nav.getByRole("link")).toHaveText(navLabels);
    await expect(page.getByRole("link", { name: "Tessa home" })).toHaveAttribute(
      "aria-current",
      "page",
    );

    await page.getByRole("button", { name: /tessa\.local/ }).click();
    await expect(page.getByText(/^Role: /)).toBeVisible();
    await page.getByRole("menuitem", { name: "Sign out" }).click();

    await expect(page).toHaveURL(/\/login/);
    await page.goto("/targets");
    await expect(page).toHaveURL(/\/login\?callbackUrl=%2Ftargets$/);
  });

  test("skips to the main content from the keyboard", async ({ page }) => {
    await page.goto("/targets");

    await page.keyboard.press("Tab");
    const skipLink = page.getByRole("link", { name: "Skip to content" });
    await expect(skipLink).toBeFocused();
    await expect(skipLink).toBeVisible();
    await page.keyboard.press("Enter");

    await expect(page).toHaveURL(/#main-content$/);
    await expect(page.getByRole("main")).toBeFocused();
  });

  test("collapses the sidebar and remembers it across a reload", async ({ page }) => {
    await page.goto("/targets");
    const sidebar = page.locator("[data-slot=sidebar][data-state]");
    await expect(sidebar).toHaveAttribute("data-state", "expanded");

    await page.getByRole("button", { name: "Toggle Sidebar" }).click();
    await expect(sidebar).toHaveAttribute("data-state", "collapsed");

    await page.reload();
    await expect(sidebar).toHaveAttribute("data-state", "collapsed");
  });
});
