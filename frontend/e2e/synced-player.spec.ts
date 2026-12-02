import { expect, test } from "@playwright/test";

// Co-op cards ("— N angles of this moment") open the synced player, whose
// Featured video / Audio source pickers are Base UI single-select ToggleGroups.
test("co-op player toggle groups keep exactly one angle selected", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: /angles of this moment/ }).first().click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();

  for (const name of ["Featured video", "Audio source"]) {
    const group = dialog.getByRole("group", { name });
    const buttons = group.getByRole("button");
    expect(await buttons.count()).toBeGreaterThan(1);
    const pressed = group.locator('button[aria-pressed="true"]');
    await expect(pressed).toHaveCount(1);

    // Selecting another angle moves the selection; re-clicking it never empties the group.
    const other = buttons.nth(1);
    await other.click();
    await expect(other).toHaveAttribute("aria-pressed", "true");
    await expect(pressed).toHaveCount(1);
    await other.click();
    await expect(other).toHaveAttribute("aria-pressed", "true");

    // Arrow keys move focus within the group without changing the selection.
    await page.keyboard.press("ArrowLeft");
    await expect(buttons.first()).toBeFocused();
    await expect(other).toHaveAttribute("aria-pressed", "true");
  }

  // One audio source means exactly one unmuted tile.
  const unmuted = await dialog.locator("video").evaluateAll((vs) => vs.filter((v) => !(v as HTMLVideoElement).muted).length);
  expect(unmuted).toBe(1);
});
