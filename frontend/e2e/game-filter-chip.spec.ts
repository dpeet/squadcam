import { test, expect } from "@playwright/test";

test.describe("Feed filters", () => {
  test("Game filter chip narrows the feed and clears on second click", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "The Feed", level: 1 })).toBeVisible();
    const cards = page.getByRole("button", { name: /^Play / });
    await expect(cards.first()).toBeVisible();

    const firstGame = page.getByRole("group", { name: "Filter by game" }).getByRole("button").first();

    // 1. In the "Filter by game" group, click the first game button and note its name.
    const gameName = ((await firstGame.textContent()) ?? "").trim();
    expect(gameName).not.toBe("");
    await firstGame.click();

    // 2. Verify that game button now reports pressed, and every visible clip card's byline mentions that game.
    await expect(firstGame).toHaveAttribute("aria-pressed", "true");
    await expect(cards.first()).toBeVisible();
    const count = await cards.count();
    expect(count).toBeGreaterThan(0);
    // Byline format is "<user> · <game>"; the thumbnail badge also shows the game, so match the byline text.
    await expect(cards.filter({ hasText: `· ${gameName}` })).toHaveCount(count);

    // 3. Click the same game button again.
    await firstGame.click();

    // 4. Verify it is no longer pressed and clips from more than one game are visible again.
    await expect(firstGame).toHaveAttribute("aria-pressed", "false");
    await expect(async () => {
      const texts = await cards.allInnerTexts();
      const games = new Set(texts.map((t) => (t.match(/·\s*(.+)/) ?? [])[1]));
      expect(games.size).toBeGreaterThan(1);
    }).toPass();
  });
});
