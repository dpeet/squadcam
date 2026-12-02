import { test, expect } from "@playwright/test";

// The auto editor's lines on the clip page (auto-editor 3.4). Read-only: Undo trim,
// Trim and Keep whole all write, so the spec checks they are offered and never clicks
// them. It needs a clip the editor has cut, which a prod-copy harness only has after
// `SQUADCAM_DEV_AUTO_EDIT=1` ingested one from a seeded scratch drop; otherwise it skips.
type FeedClip = {
  id: number;
  edit?: {
    live?: boolean;
    trimmed_text?: string | null;
    proposal_span?: string | null;
    proposal?: { decision?: string } | null;
  } | null;
};

test.describe("Auto editor on the clip page", () => {
  test("an edited clip shows its trimmed line with Undo, and a pending proposal with Trim and Keep whole", async ({ page }) => {
    const feed = (await (await page.request.get("/api/feed")).json()) as FeedClip[];
    const edited = feed.find((c) => c.edit?.live && c.edit.trimmed_text);
    test.skip(!edited, "no auto-edited clip in this DB (seed one with SQUADCAM_DEV_AUTO_EDIT=1)");
    const edit = edited!.edit!;

    await page.goto(`/clip/${edited!.id}`);

    await expect(page.getByText(edit.trimmed_text!, { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Undo trim", exact: true })).toBeEnabled();
    // One Undo per clip: a live copy hides the manual trim's own Undo.
    await expect(page.getByRole("button", { name: "Undo trim", exact: true })).toHaveCount(1);

    if (edit.proposal?.decision === "pending" && edit.proposal_span) {
      await expect(page.getByText(`Trim to ${edit.proposal_span}?`)).toBeVisible();
      await expect(page.getByRole("button", { name: "Trim", exact: true })).toBeEnabled();
      await expect(page.getByRole("button", { name: "Keep whole", exact: true })).toBeEnabled();
    }
  });
});
