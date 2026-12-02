import { test, type Page } from "@playwright/test";

// Screenshots every Base UI surface in a fixed order so two builds of the
// frontend can be pixel-diffed. Driven by scripts/ui-compare.sh, which sets
// SHOT_BASE (the build's Vite URL) and SHOT_DIR (where the PNGs go).
// Read-only: the edit form is opened and left unsaved.
const OUT = process.env.SHOT_DIR!;
const BASE = process.env.SHOT_BASE!;
const sizes = [
  { name: "desktop", width: 1280, height: 800 },
  { name: "mobile", width: 375, height: 812 },
];

const singleCard = (page: Page) => page.getByRole("button", { name: /^Play (?!.*angles of this moment)/ }).first();

// Transitions off, the seek bar's buffered fill (.vbuf) hidden, and a short
// settle, because a mid-animation frame and how far the video happened to
// buffer differ between runs and would read as false visual changes.
async function load(page: Page) {
  await page.goto(BASE + "/");
  await page.addStyleTag({
    content:
      "*,*::before,*::after{transition:none!important;animation:none!important;caret-color:transparent!important}.vbuf{visibility:hidden!important}",
  });
  await singleCard(page).waitFor();
  await page.waitForTimeout(800);
}

async function shot(page: Page, name: string, fullPage = false) {
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${OUT}/${name}.png`, fullPage });
}

for (const s of sizes) {
  test(`states ${s.name}`, async ({ page }) => {
    await page.setViewportSize({ width: s.width, height: s.height });
    await load(page);
    await shot(page, `${s.name}-01-feed`);

    // Renders only when some clip has user tags (see docs/reference/e2e-testing.md).
    const tags = page.getByRole("button", { name: /^Tags/ });
    if (await tags.isVisible()) {
      await tags.click();
      await shot(page, `${s.name}-02-tag-popover`);
      await page.getByLabel("Filter by tag").getByRole("checkbox").first().click();
      await shot(page, `${s.name}-02b-tag-checked`);
      await page.keyboard.press("Escape");
    }
    const chip = page.getByRole("group", { name: "Filter by game" }).getByRole("button").first();
    if (await chip.isVisible()) {
      await chip.click();
      await shot(page, `${s.name}-03-game-chip-on`);
    }
    const byGame = page.getByRole("button", { name: "By game" });
    if (await byGame.isVisible()) {
      await byGame.click();
      await shot(page, `${s.name}-04-by-game`);
    }

    await load(page);
    await singleCard(page).click();
    const dialog = page.getByRole("dialog");
    await dialog.waitFor();
    await page.mouse.move(0, 0);
    await shot(page, `${s.name}-05-dialog`);
    await dialog.getByLabel("Video player").hover();
    await dialog.getByRole("button", { name: "Download" }).click();
    // No accessible name here: Base UI 1.8 named this menu "Download", 1.9 "Download clip".
    await page.getByRole("menu").waitFor();
    await shot(page, `${s.name}-06-download-menu`);
    await page.keyboard.press("Escape");
    await dialog.getByRole("button", { name: "Edit" }).click();
    await page.mouse.move(0, 0);
    await shot(page, `${s.name}-07-edit-form`);
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await dialog.getByRole("button", { name: "Open full page" }).click();
    await page.mouse.move(0, 0);
    await shot(page, `${s.name}-08-clip-page`, true);

    await load(page);
    const coop = page.getByRole("button", { name: /angles of this moment/ }).first();
    if (await coop.count()) {
      await coop.click();
      await page.getByRole("dialog").waitFor();
      await page.mouse.move(0, 0);
      await shot(page, `${s.name}-09-coop-player`);
    }
  });
}
