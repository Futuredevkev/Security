import { test, expect } from "../../fixtures/frigate-test";

test.describe("Settings Page @high @mobile", () => {
  test("settings page renders with content", async ({ frigateApp }) => {
    await frigateApp.goto("/settings");
    await expect(frigateApp.page.locator("#pageRoot")).toContainText(
      /Settings/i,
    );
  });

  test("camera management opens the setup form", async ({ frigateApp }) => {
    await frigateApp.goto("/settings?page=cameraManagement");
    const page = frigateApp.page;
    await expect(
      page.getByRole("heading", { name: /Manage Cameras/i }),
    ).toBeVisible();
    await page.getByRole("button", { name: /Add New Camera/i }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByPlaceholder(/front_door/i)).toBeEditable();
    await expect(dialog.getByPlaceholder("192.168.1.100")).toBeEditable();
  });
});
