import { test, expect } from "@playwright/test";

test.describe("Feed filters", () => {
  test("Search narrows the feed and shows an empty state for no match", async ({ page }) => {
    await page.goto("/");
    const cards = page.getByRole("button", { name: /^Play / });
    await expect(cards.first()).toBeVisible();

    // 1. Note the title of the first single-angle clip card (aria-label "Play <title>")
    // Multi-angle cards carry "— N angles of this moment" in their label, so exclude them.
    const firstSingle = page
      .getByRole("button", { name: /^Play (?!.*angles of this moment)/ })
      .first();
    const label = await firstSingle.getAttribute("aria-label");
    const title = (label ?? (await firstSingle.innerText())).replace(/^Play /, "");
    expect(title).toBeTruthy();

    // 2. Type that title into the "Search clips" box
    const search = page.getByRole("textbox", { name: "Search clips" });
    await search.fill(title);

    // 3. Verify a card with that title is visible
    await expect(page.getByRole("button", { name: `Play ${title}`, exact: true }).first()).toBeVisible();

    // 4. Replace the search text with "zzzz-no-such-clip"
    await search.fill("zzzz-no-such-clip");

    // 5. Verify no clip cards are visible and an empty-state message is shown
    await expect(cards).toHaveCount(0);
    await expect(page.getByText("No clips match those filters.")).toBeVisible();
  });
});
