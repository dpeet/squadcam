import { expect, test } from "@playwright/test";

// Exercises the edit form's Base UI Inputs and the dialog's discard guard, then
// cancels, because Save would write to the harness DB (see docs/reference/e2e-testing.md).
test("edit form takes input, guards unsaved edits on Escape, and Cancel discards them", async ({ page }) => {
  await page.goto("/");
  const card = page.getByRole("button", { name: /^Play (?!.*angles of this moment)/ }).first();
  const title = (await card.getAttribute("aria-label"))!.replace(/^Play /, "");
  await card.click();
  const dialog = page.getByRole("dialog", { name: title });
  await dialog.getByRole("button", { name: "Edit" }).click();

  const titleInput = dialog.getByRole("textbox", { name: "Clip title" });
  await expect(titleInput).toHaveValue(title);
  await titleInput.fill(`${title} (edited)`);
  const tagInput = dialog.getByRole("textbox", { name: "Add a tag" });
  await tagInput.fill("e2e-unsaved");
  await tagInput.press("Enter");
  await expect(dialog.getByRole("button", { name: "Remove tag e2e-unsaved" })).toBeVisible();

  // Escape with unsaved edits asks first; declining keeps the dialog and the edits.
  const prompts: string[] = [];
  page.once("dialog", (d) => {
    prompts.push(d.message());
    void d.dismiss();
  });
  await page.keyboard.press("Escape");
  await expect.poll(() => prompts).toEqual(["Discard your unsaved edits?"]);
  await expect(dialog).toBeVisible();
  await expect(titleInput).toHaveValue(`${title} (edited)`);

  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(titleInput).toBeHidden();
  await expect(dialog.getByRole("heading", { level: 2, name: title, exact: true })).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Remove tag e2e-unsaved" })).toHaveCount(0);
});
