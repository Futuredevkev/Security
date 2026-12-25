/**
 * Live dashboard + single-camera page object.
 *
 * Encapsulates selectors and viewport-conditional openers for the
 * Live route. Does NOT own assertions — specs call expect on the
 * locators returned from these getters.
 */

import { expect, type Locator, type Page } from "@playwright/test";
import { BasePage } from "./base.page";

export class LivePage extends BasePage {
  constructor(page: Page, isDesktop: boolean) {
    super(page, isDesktop);
  }

  /** The camera card wrapper on the dashboard, keyed by camera name. */
  cameraCard(name: string): Locator {
    return this.page.locator(`[data-camera='${name}']`);
  }

  async expectIdleFrame(name: string) {
    const card = this.cameraCard(name).first();
    await card.scrollIntoViewIfNeeded();
    const frame = card.locator('img[src*="latest.webp"]');
    await expect(frame).toBeVisible();
    await expect(frame).toHaveJSProperty("naturalWidth", 640);
    await expect(frame).toHaveJSProperty("naturalHeight", 360);
  }

  // Layout resets detach the images. Verify the fresh frame after the
  // cached placeholder so a reload cannot cancel the request under test.
  async expectGridFrames(cameras: readonly string[]) {
    for (const camera of cameras) {
      if (camera === "birdseye") continue;
      await expect(this.cameraCard(camera).first()).toBeInViewport();
      const frame = this.cameraCard(camera)
        .first()
        .locator('img[src*="latest.webp"]:not([src*="store=1"])');
      await expect(frame).toBeVisible();
      await expect(frame).toHaveJSProperty("complete", true);
      await expect(frame).toHaveJSProperty("naturalHeight", 360);
      await expect(frame).toHaveJSProperty("naturalWidth", 640);
    }
  }

  /** Back button on the single-camera view header (desktop text). */
  get backButton(): Locator {
    return this.page.getByText("Back", { exact: true });
  }

  /** History button on the single-camera view header (desktop text). */
  get historyButton(): Locator {
    return this.page.getByText("History", { exact: true });
  }

  /** All CameraFeatureToggle elements (active + inactive). */
  get featureToggles(): Locator {
    // Use div selector to exclude NavItem anchor elements that share the same classes.
    return this.page.locator(
      "div.flex.flex-col.items-center.justify-center.bg-selected, div.flex.flex-col.items-center.justify-center.bg-secondary",
    );
  }

  /** Only the active (bg-selected) feature toggles. */
  get activeFeatureToggles(): Locator {
    // Use div selector to exclude NavItem anchor elements that share the same classes.
    return this.page.locator(
      "div.flex.flex-col.items-center.justify-center.bg-selected",
    );
  }

  /** Birdseye tile on the draggable grid, the one without a camera card. */
  get birdseyeTile(): Locator {
    return this.page.locator(".react-grid-item:not(:has([data-camera]))");
  }

  /** Edit-layout toggle on the draggable grid (desktop, custom groups). */
  get editLayoutButton(): Locator {
    return this.page.getByTestId("toggle-edit-layout");
  }

  /** Open the right-click context menu on a camera card (desktop only). */
  async openContextMenuOn(cameraName: string): Promise<Locator> {
    await this.cameraCard(cameraName).first().click({ button: "right" });
    return this.page
      .locator('[role="menu"], [data-radix-menu-content]')
      .first();
  }
}
