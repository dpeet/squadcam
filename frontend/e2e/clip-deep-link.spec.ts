import { test, expect } from "@playwright/test";

test.describe("Clip deep links", () => {
  test('?clip= URL opens the dialog and "Open full page" goes to the clip page', async ({ page }) => {
    await page.goto("/");

    // 1. Click the first single-angle clip card and note the clip id from the ?clip= URL
    // Multi-angle cards mention "angles of this moment" in their aria-label.
    const card = page
      .getByRole("button", { name: /^Play (?!.*angles of this moment)/ })
      .first();
    await expect(card).toBeVisible();
    const cardLabel = (await card.getAttribute("aria-label")) ?? "";
    await card.click();
    await expect(page).toHaveURL(/\?clip=\d+/);
    const clipId = new URL(page.url()).searchParams.get("clip");
    expect(clipId).toBeTruthy();

    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    const title = ((await dialog.getByRole("heading", { level: 2 }).textContent()) ?? "").trim();
    expect(title.length).toBeGreaterThan(0);
    expect(cardLabel).toContain(title);

    // 2. Reload the page at that same ?clip=<id> URL
    await page.goto(`/?clip=${clipId}`);

    // 3. Verify the clip dialog is open again with the same clip title
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole("heading", { level: 2, name: title })).toBeVisible();

    // 4. Click "Open full page"
    await page.getByRole("button", { name: "Open full page" }).click();

    // 5. Verify the URL is /clip/<id> and the title heading is visible without a dialog
    await expect(page).toHaveURL(new RegExp(`/clip/${clipId}$`));
    await expect(page.getByRole("heading", { name: title })).toBeVisible();
    await expect(page.getByRole("dialog")).toHaveCount(0);
  });
});
