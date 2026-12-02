import { expect, test, type Page } from "@playwright/test";

// A single-angle clip card. Co-op cards ("— N angles of this moment") open the
// synced player instead, so they are excluded here.
function singleClipCard(page: Page) {
  return page.getByRole("button", { name: /^Play (?!.*angles of this moment)/ }).first();
}

async function openFirstClip(page: Page) {
  await page.goto("/");
  const card = singleClipCard(page);
  const title = (await card.getAttribute("aria-label"))!.replace(/^Play /, "");
  await card.click();
  const dialog = page.getByRole("dialog", { name: title });
  await expect(dialog).toBeVisible();
  return { card, dialog };
}

test("clip dialog traps focus, closes on Escape, and returns focus to its card", async ({ page }) => {
  const { card, dialog } = await openFirstClip(page);
  await expect(page).toHaveURL(/[?&]clip=\d+/);

  // More Tabs than the dialog has controls, so an escaped trap would land outside it.
  for (let i = 0; i < 25; i++) await page.keyboard.press("Tab");
  await expect(dialog.locator(":focus")).toHaveCount(1);

  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(page).not.toHaveURL(/[?&]clip=/);
  await expect(card).toBeFocused();
});

test("download menu lists both renditions and Escape closes only the menu", async ({ page }) => {
  const { dialog } = await openFirstClip(page);

  // The control bar auto-hides; hovering the player reveals it.
  await dialog.getByLabel("Video player").hover();
  await dialog.getByRole("button", { name: "Download" }).click();

  const menu = page.getByRole("menu", { name: "Download clip" });
  await expect(menu).toBeVisible();
  await expect(menu.getByRole("menuitem")).toHaveCount(2);
  await expect(menu.getByRole("menuitem", { name: /Web · 720p/ })).toHaveAttribute("href", /\/api\/clips\/\d+\/rendition/);
  await expect(menu.getByRole("menuitem", { name: /Original/ })).toHaveAttribute("download", /.+/);

  await page.keyboard.press("ArrowDown");
  await expect(menu.getByRole("menuitem", { name: /Web · 720p/ })).toBeFocused();

  await page.keyboard.press("Escape");
  await expect(menu).toBeHidden();
  await expect(dialog).toBeVisible();
});
