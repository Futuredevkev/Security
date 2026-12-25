import { readFileSync } from "node:fs";
import { join } from "node:path";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { resolve } from "node:path";
import { test, expect, type Route } from "@playwright/test";
import en from "../src/portal/en.json" with { type: "json" };
import es from "../src/portal/es-UY.json" with { type: "json" };

test("independent customer registration, loyalty, QR, permissions and logout", async ({
  page,
  browser,
}, info) => {
  expect(Object.keys(es).sort()).toEqual(Object.keys(en).sort());
  expect(Object.keys(es.actions).sort()).toEqual(
    Object.keys(en.actions).sort(),
  );
  const bridge = spawn(
    process.env.COMMERCIAL_PYTHON ?? "python",
    ["-u", "-m", "commercial.web.e2e.portal_bridge"],
    { cwd: resolve("../.."), stdio: ["pipe", "pipe", "inherit"] },
  );
  const lines = createInterface({ input: bridge.stdout })[
    Symbol.asyncIterator
  ]();
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));
  let sequence = Promise.resolve();
  let closing = false;
  try {
    const first = await lines.next();
    if (first.done) throw Error("Bridge failed to initialize");
    const invite = JSON.parse(first.value).code;
    const bridgeRoute = (staff: boolean) => async (route: Route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== (staff ? "https://store.test" : "https://club.test")) {
        errors.push(url.origin);
        await route.abort();
        return;
      }
      if (
        url.pathname === "/" ||
        (!staff && url.pathname === "/sw.js") ||
        /^\/assets\/[\w.-]+$/.test(url.pathname)
      ) {
        await route.fulfill({
          path: resolve(
            staff ? "dist" : "portal/dist",
            url.pathname === "/" ? "index.html" : url.pathname.slice(1),
          ),
          ...(url.pathname === "/sw.js"
            ? { contentType: "text/javascript; charset=utf-8" }
            : {}),
        });
        return;
      }
      if (!url.pathname.startsWith("/api/v1/")) {
        await route.abort();
        return;
      }
      const payload = {
        staff,
        method: req.method(),
        path: url.pathname + url.search,
        headers: await req.allHeaders(),
        body: req.postData(),
      };
      const runRequest = async () => {
        bridge.stdin.write(JSON.stringify(payload) + "\n");
        const line = await lines.next();
        if (line.done && closing) return;
        if (line.done) throw Error("Bridge stopped");
        await route.fulfill(JSON.parse(line.value));
      };
      const pending = sequence.then(runRequest, runRequest);
      sequence = pending.catch(() => undefined);
      await pending;
    };
    await page.route("**/*", bridgeRoute(false));
    const button = (name: string) =>
      page.getByRole("button", { name, exact: true });
    await page.goto("https://club.test");
    await button(en.register).click();
    await page.getByLabel(en.code).fill(invite);
    await page.getByLabel(en.alias, { exact: true }).fill("Synthetic");
    const number = await page.locator("input[name=number]").inputValue();
    await page.locator("input[name=password]").fill("Example.club.42");
    await page.locator("input[name=repeat]").fill("Example.club.42");
    await page.getByLabel(en.notice).check();
    await button(en.register).click();
    await page.getByLabel(en.consent).check();
    await page.getByLabel(en.segmentation).first().check();
    await button(en.join).click();
    await button(en.campaign.participate).click();
    await button(en.campaign.withdraw).click();
    await expect(button(en.campaign.participate)).toBeVisible();
    await expect(page.getByText(en.available)).toBeVisible();
    async function checkPages(list: string) {
      if (list !== en.registerLabel)
        await button(en.showAll + " · " + list).click();
      const group = page.getByRole("group", { name: list, exact: true });
      const control = (action: string) =>
        group.getByRole("button", { name: action + " · " + list, exact: true });
      await control(en.more).click();
      await expect(control(en.more)).toBeDisabled();
      await control(en.previous).click();
      await expect(control(en.previous)).toBeDisabled();
      await control(en.more).click();
      await control(en.first).click();
      await expect(control(en.first)).toBeDisabled();
    }
    await checkPages(en.history);
    await checkPages(en.purchases);
    await button(en.redeem).click();
    await checkPages(en.registerLabel);
    await page.locator("select[name=register_id]").selectOption({ index: 1 });
    await page
      .locator("form")
      .filter({ has: button(en.authorize) })
      .getByLabel(en.password, { exact: true })
      .fill("Example.club.42");
    await page.getByLabel(en.confirm).check();
    await button(en.authorize).click();
    await expect(
      page.getByRole("heading", { name: en.approval }),
    ).toBeFocused();
    await button(en.cancel).click();
    await expect(page.locator("code")).toHaveCount(0);
    await button(en.show).click();
    await expect(page.locator("code")).toHaveText(/^[A-F0-9]{32}$/);
    await expect(page.getByRole("heading", { name: en.scan })).toBeFocused();
    await button(en.cancel).click();
    await expect(page.locator("code")).toHaveCount(0);
    await page.getByLabel(en.birthday).selectOption("4");
    await page.getByLabel(en.visits).check();
    await page.getByLabel(en.preferenceLanguage).selectOption("es-UY");
    await button(en.save).click();
    await expect(page.getByText(es.saved)).toBeVisible();
    await page.reload();
    await expect(page.getByLabel(es.birthday)).toHaveValue("4");
    await expect(page.getByLabel(es.visits)).toBeChecked();
    await expect(page.getByText(es.available)).toBeVisible();
    await page.screenshot({
      path: info.outputPath("wallet.png"),
      mask: [page.locator(".font-mono")],
    });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBeTruthy();
    await button(es.language).click();
    await expect(page.getByText(en.available)).toBeVisible();
    await button(en.contrast).click();
    await button(en.campaign.claim).click();
    const proofText = page.getByText(new RegExp("^" + en.campaign.proof));
    await expect(proofText).toBeVisible();
    const proof = (await proofText.innerText()).split(" · ")[1];
    const manager = await browser.newPage({
      viewport: page.viewportSize(),
      locale: "en-US",
    });
    try {
      await manager.route("**/*", bridgeRoute(true));
      await manager.goto("https://store.test");
      await manager
        .getByLabel("Organization ID")
        .fill(JSON.parse(first.value).org);
      await manager.getByLabel("Username").fill("manager");
      await manager.getByLabel("Password").fill("a test credential only");
      const control = (name: string) =>
        manager.getByRole("button", { name, exact: true });
      await control("Sign in").click();
      await expect(manager.getByRole("navigation")).toBeVisible();
      const menu = manager.locator("#section-menu");
      if (
        !(await control("Sales and loyalty").isVisible()) &&
        (await menu.isVisible())
      )
        await menu.click();
      await control("Sales and loyalty").click();
      await control("Customer club").click();
      await control("Campaigns").click();
      await expect(manager.getByText("Campaign editor")).toHaveCount(0);
      await control("Review ranking").click();
      await manager.getByLabel(en.campaign.proof).fill(proof);
      await control("Confirm delivery").click();
      await expect(
        manager
          .getByRole("status")
          .filter({ hasText: /[a-f0-9]{32}/ })
          .first(),
      ).toBeVisible();
      await button(en.refresh).click();
      await expect(
        page.getByText(new RegExp("^" + en.campaign.receipt + " · ")),
      ).toBeVisible();
      await expect(proofText).toHaveCount(0);
    } finally {
      await manager.close();
    }
    await button(en.logout).click();
    await expect(page.getByText("Synthetic")).toHaveCount(0);
    await page.locator("input[name=number]").fill(number);
    await page.locator("input[name=password]").fill("Example.club.42");
    await button(en.login).click();
    await expect(page.getByText(es.available)).toBeVisible();
    expect(
      await page.evaluate(
        () => JSON.stringify(localStorage) + JSON.stringify(sessionStorage),
      ),
    ).not.toContain(number);
    expect(errors).toEqual([]);
  } finally {
    closing = true;
    await page.unrouteAll({ behavior: "ignoreErrors" });
    bridge.stdin.end();
    if (bridge.exitCode === null)
      await new Promise<void>((done) => bridge.once("exit", () => done()));
  }
});

// Minimal valid 32x32 synthetic PNG generated in memory (no real photos).
function syntheticPng32(): Buffer {
  const crcTable = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    crcTable[n] = c >>> 0;
  }
  const crc32 = (buf: Buffer) => {
    let c = 0xffffffff;
    for (const b of buf) c = crcTable[(c ^ b) & 0xff] ^ (c >>> 8);
    return (c ^ 0xffffffff) >>> 0;
  };
  const chunk = (type: string, data: Buffer) => {
    const t = Buffer.from(type, "ascii");
    const len = Buffer.alloc(4);
    len.writeUInt32BE(data.length, 0);
    const crc = Buffer.alloc(4);
    crc.writeUInt32BE(crc32(Buffer.concat([t, data])), 0);
    return Buffer.concat([len, t, data, crc]);
  };
  const width = 32;
  const height = 32;
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8;
  ihdr[9] = 2;
  const raw = Buffer.alloc(height * (1 + width * 3));
  for (let y = 0; y < height; y++) {
    const row = y * (1 + width * 3);
    raw[row] = 0;
    for (let x = 0; x < width; x++) {
      raw[row + 1 + x * 3] = 36;
      raw[row + 1 + x * 3 + 1] = 148;
      raw[row + 1 + x * 3 + 2] = 112;
    }
  }
  let a = 1;
  let b = 0;
  for (const byte of raw) {
    a = (a + byte) % 65521;
    b = (b + a) % 65521;
  }
  const adler = Buffer.alloc(4);
  adler.writeUInt32BE(((b << 16) | a) >>> 0, 0);
  const blockHdr = Buffer.alloc(5);
  blockHdr[0] = 0x01;
  blockHdr.writeUInt16LE(raw.length, 1);
  blockHdr.writeUInt16LE(~raw.length & 0xffff, 3);
  const idat = Buffer.concat([Buffer.from([0x78, 0x01]), blockHdr, raw, adler]);
  return Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk("IHDR", ihdr),
    chunk("IDAT", idat),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

test("member experience: private data, photo, verification, opt-out, reward inbox, isolation and 24h counter voucher", async ({
  page,
  browser,
}) => {
  test.slow();
  const bridge = spawn(
    process.env.COMMERCIAL_PYTHON ?? "python",
    ["-u", "-m", "commercial.web.e2e.portal_bridge", "--member-experience"],
    { cwd: resolve("../.."), stdio: ["pipe", "pipe", "inherit"] },
  );
  const lines = createInterface({ input: bridge.stdout })[
    Symbol.asyncIterator
  ]();
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));
  let sequence = Promise.resolve();
  let closing = false;
  const callBridge = async (payload: Record<string, unknown>) => {
    let out: Record<string, unknown> = {};
    const run = async () => {
      bridge.stdin.write(JSON.stringify(payload) + "\n");
      const line = await lines.next();
      if (line.done && closing) return;
      if (line.done) throw Error("Bridge stopped");
      out = JSON.parse(line.value) as Record<string, unknown>;
    };
    const pending = sequence.then(run, run);
    sequence = pending.catch(() => undefined);
    await pending;
    return out;
  };
  try {
    const first = await lines.next();
    if (first.done) throw Error("Bridge failed to initialize");
    const init = JSON.parse(first.value) as {
      code: string;
      code_b: string;
      org: string;
    };
    const bridgeRoute = (staff: boolean) => async (route: Route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== (staff ? "https://store.test" : "https://club.test")) {
        errors.push(url.origin);
        await route.abort();
        return;
      }
      if (
        url.pathname === "/" ||
        (!staff && url.pathname === "/sw.js") ||
        /^\/assets\/[\w.-]+$/.test(url.pathname)
      ) {
        await route.fulfill({
          path: resolve(
            staff ? "dist" : "portal/dist",
            url.pathname === "/" ? "index.html" : url.pathname.slice(1),
          ),
          ...(url.pathname === "/sw.js"
            ? { contentType: "text/javascript; charset=utf-8" }
            : {}),
        });
        return;
      }
      if (!url.pathname.startsWith("/api/v1/")) {
        await route.abort();
        return;
      }
      const isBinaryUpload =
        req.method() === "PUT" && url.pathname === "/api/v1/account/photo";
      const res = (await callBridge({
        staff,
        method: req.method(),
        path: url.pathname + url.search,
        headers: await req.allHeaders(),
        body: isBinaryUpload ? null : req.postData(),
        body_b64: isBinaryUpload
          ? (req.postDataBuffer()?.toString("base64") ?? null)
          : null,
      })) as {
        status: number;
        headers: Record<string, string>;
        body: string | null;
        body_b64?: string | null;
      };
      await route.fulfill({
        status: res.status,
        headers: res.headers,
        body: res.body_b64
          ? Buffer.from(res.body_b64, "base64")
          : (res.body ?? ""),
      });
    };

    await page.route("**/*", bridgeRoute(false));
    const button = (name: string) =>
      page.getByRole("button", { name, exact: true });

    // 1. Register Winner A in portal, join loyalty, check provisional standings disclaimer.
    await page.goto("https://club.test");
    await button(en.register).click();
    await page.getByLabel(en.code).fill(init.code);
    await page.getByLabel(en.alias, { exact: true }).fill("Winner A");
    const numberA = await page.locator("input[name=number]").inputValue();
    await page.locator("input[name=password]").fill("Example.club.42");
    await page.locator("input[name=repeat]").fill("Example.club.42");
    await page.getByLabel(en.notice).check();
    await button(en.register).click();
    await page.getByLabel(en.consent).check();
    await page.getByLabel(en.segmentation).first().check();
    await button(en.join).click();
    await expect(
      page.getByText(en.campaign.provisionalDisclaimer),
    ).toBeVisible();

    // 2. Open "My data": save private profile, upload voluntary photo (CSP data: preview + authenticated img), then delete photo.
    await page
      .getByRole("navigation", { name: en.nav.label })
      .getByRole("button", { name: en.nav.data })
      .click();
    await expect(
      page.getByRole("heading", { name: en.myData.title }),
    ).toBeVisible();
    await page.getByLabel(en.myData.greetingName, { exact: true }).fill("Ana");
    await page.getByLabel(en.myData.phone, { exact: true }).fill("099123456");
    await page.getByLabel(en.myData.whatsappAvailable, { exact: true }).check();
    await page
      .getByLabel(en.myData.email, { exact: true })
      .fill("ana@synthetic.test");
    await page
      .getByRole("combobox", { name: en.myData.preferredChannel })
      .selectOption("whatsapp");
    const profileForm = page
      .locator("form")
      .filter({ has: button(en.myData.saveProfile) });
    await profileForm
      .getByLabel(en.myData.reauthPassword)
      .fill("Example.club.42");
    await button(en.myData.saveProfile).click();
    await expect(page.getByText(en.myData.profileSaved)).toBeVisible();

    // Upload voluntary photo
    await page.getByLabel(en.myData.photoFileLabel).setInputFiles({
      name: "synthetic.png",
      mimeType: "image/png",
      buffer: syntheticPng32(),
    });
    await expect(page.getByAltText(en.myData.photoPreviewAlt)).toBeVisible();
    await page.getByLabel(en.myData.photoUploadConsent).check();
    const uploadForm = page
      .locator("form")
      .filter({ has: button(en.myData.uploadPhoto) });
    await uploadForm
      .getByLabel(en.myData.reauthPassword)
      .fill("Example.club.42");
    await button(en.myData.uploadPhoto).click();
    await expect(page.getByText(en.myData.photoSaved)).toBeVisible();
    const photoImg = page.getByAltText(en.myData.photoAlt);
    await expect(photoImg).toBeVisible();
    await expect
      .poll(() =>
        photoImg.evaluate(
          (el) => el instanceof HTMLImageElement && el.naturalWidth > 0,
        ),
      )
      .toBeTruthy();
    const photoSrcA = await photoImg.getAttribute("src");
    expect(photoSrcA).toMatch(/^\/api\/v1\/account\/photo\/[a-f0-9]{32}$/);

    // 3. Open "How I want to receive notices": verify phone via synthetic OTP, enable explicit WhatsApp consent (none pre-checked), then test destination change & opt-out.
    await page
      .getByRole("navigation", { name: en.nav.label })
      .getByRole("button", { name: en.nav.notices })
      .click();
    await expect(
      page.getByRole("heading", { name: en.noticePrefs.title }),
    ).toBeVisible();
    await expect(page.getByText(en.noticePrefs.noPromoNote)).toBeVisible();
    await page
      .getByLabel(en.noticePrefs.verifyChannel)
      .selectOption("whatsapp");
    const reqPhoneForm = page
      .locator("form")
      .filter({ has: button(en.noticePrefs.requestPhoneCode) });
    await reqPhoneForm
      .getByLabel(en.myData.reauthPassword)
      .fill("Example.club.42");
    await button(en.noticePrefs.requestPhoneCode).click();
    const otpRes = (await callBridge({ control: "last_otp" })) as {
      code: string;
    };
    expect(otpRes.code).toMatch(/^[0-9]{6}$/);
    await page.getByLabel(en.noticePrefs.enterPhoneCode).fill(otpRes.code);
    await button(en.noticePrefs.confirmCode).click();
    await expect(page.getByText(en.noticePrefs.verifyConfirmed)).toBeVisible();
    await expect(
      page.getByText(en.noticePrefs.status.verified, { exact: true }),
    ).toBeVisible();

    // Grant explicit WhatsApp award_available consent (must start unchecked).
    const consentForm = page
      .locator("form")
      .filter({ has: button(en.noticePrefs.saveConsents) });
    const waAwardCheck = consentForm
      .getByLabel(new RegExp("^" + en.noticePrefs.channels.whatsapp))
      .first();
    await expect(waAwardCheck).not.toBeChecked();
    await waAwardCheck.check();
    await button(en.noticePrefs.saveConsents).click();
    await expect(page.getByText(en.noticePrefs.consentsSaved)).toBeVisible();

    // Changing the phone number in My data must invalidate prior verification.
    await page
      .getByRole("navigation", { name: en.nav.label })
      .getByRole("button", { name: en.nav.data })
      .click();
    await page.getByLabel(en.myData.phone, { exact: true }).fill("099654321");
    await page
      .locator("form")
      .filter({ has: button(en.myData.saveProfile) })
      .getByLabel(en.myData.reauthPassword)
      .fill("Example.club.42");
    await button(en.myData.saveProfile).click();
    await expect(page.getByText(en.myData.profileSaved)).toBeVisible();
    await page
      .getByRole("navigation", { name: en.nav.label })
      .getByRole("button", { name: en.nav.notices })
      .click();
    await expect(
      page.getByText(en.noticePrefs.status.verified, { exact: true }),
    ).toHaveCount(0);
    await expect(
      page.getByText(en.noticePrefs.status.unverified, { exact: true }).first(),
    ).toBeVisible();

    // Immediate opt-out on SMS/WhatsApp must succeed without cancelling valid rewards.
    await page
      .getByLabel(en.noticePrefs.optOutChannelLabel)
      .selectOption("whatsapp");
    await page.getByLabel(en.noticePrefs.optOutConfirm).check();
    const optOutForm = page
      .locator("form")
      .filter({ has: button(en.noticePrefs.optOutButton) });
    await optOutForm
      .getByLabel(en.myData.reauthPassword)
      .fill("Example.club.42");
    await button(en.noticePrefs.optOutButton).click();
    await expect(page.getByText(en.noticePrefs.optOutDone)).toBeVisible();

    // 4. Close campaign awarding Winner A + Walk-in Winner C (no phone / no portal).
    await callBridge({ control: "seed_winner_and_close", number: numberA });
    await button(en.refresh).click();
    await expect(page.getByText(/1 unread reward notice/)).toBeVisible();

    // Open "My rewards": verify winner copy, mark as read without consuming prize, display private pickup QR.
    await button(en.myRewards.openInbox).click();
    await expect(page.getByText(/You won Tea!/)).toBeVisible();
    await button(en.myRewards.markRead).click();
    await expect(
      page.getByText(en.myRewards.readBadge, { exact: true }),
    ).toBeVisible();
    await expect(page.getByText(/1 unread reward notice/)).toHaveCount(0);
    await button(en.campaign.showQr).first().click();
    await expect(
      page.getByText(en.campaign.pickupKeepPhoneHint).first(),
    ).toBeVisible();
    await expect(page.locator("svg")).not.toHaveCount(0);

    // 5. Isolation: Titular B registers in a separate browser context, cannot see Winner A's photo or notices.
    const ctxB = await browser.newContext({
      viewport: page.viewportSize() ?? undefined,
      locale: "en-US",
    });
    const pageB = await ctxB.newPage();
    try {
      await pageB.route("**/*", bridgeRoute(false));
      await pageB.goto("https://club.test");
      await pageB
        .getByRole("button", { name: en.register, exact: true })
        .click();
      await pageB.getByLabel(en.code).fill(init.code_b);
      await pageB.getByLabel(en.alias, { exact: true }).fill("Titular B");
      await pageB.locator("input[name=password]").fill("Example.club.42");
      await pageB.locator("input[name=repeat]").fill("Example.club.42");
      await pageB.getByLabel(en.notice).check();
      await pageB
        .getByRole("button", { name: en.register, exact: true })
        .click();
      await expect(pageB.getByText("Titular B")).toBeVisible();
      await expect(pageB.getByText(/unread reward notice/)).toHaveCount(0);
      const stolenStatus = await pageB.evaluate(async (src) => {
        const resp = await fetch(src!, { cache: "no-store" });
        return resp.status;
      }, photoSrcA);
      expect(stolenStatus).toBe(404);
    } finally {
      await ctxB.close();
    }

    // 6. Delete photo cleanly in "My data" and verify neutral avatar returns.
    await page
      .getByRole("navigation", { name: en.nav.label })
      .getByRole("button", { name: en.nav.data })
      .click();
    await page.getByText(en.myData.deletePhotoSummary).click();
    await page.getByLabel(en.myData.deletePhotoConfirm).check();
    const deletePhotoForm = page
      .locator("form")
      .filter({ has: button(en.myData.deletePhotoButton) });
    await deletePhotoForm
      .getByLabel(en.myData.reauthPassword)
      .fill("Example.club.42");
    await button(en.myData.deletePhotoButton).click();
    await expect(page.getByText(en.myData.photoDeleted)).toBeVisible();
    await expect(page.getByText(en.myData.noPhoto)).toBeVisible();

    // 7. Walk-in Winner C (no phone / no portal): Manager issues 24h counter voucher, revokes it, issues fresh one, delivers atomically once, and never sees private profiles.
    const managerCtx = await browser.newContext({
      viewport: page.viewportSize() ?? undefined,
      locale: "en-US",
    });
    const manager = await managerCtx.newPage();
    try {
      await manager.route("**/*", bridgeRoute(true));
      await manager.goto("https://store.test");
      await manager.getByLabel("Organization ID").fill(init.org);
      await manager.getByLabel("Username").fill("manager");
      await manager.getByLabel("Password").fill("a test credential only");
      const mBtn = (name: string) =>
        manager.getByRole("button", { name, exact: true });
      await mBtn("Sign in").click();
      await expect(manager.getByRole("navigation")).toBeVisible();
      const menu = manager.locator("#section-menu");
      if (
        !(await mBtn("Sales and loyalty").isVisible()) &&
        (await menu.isVisible())
      )
        await menu.click();
      await mBtn("Sales and loyalty").click();
      await mBtn("Customer club").click();
      await mBtn("Campaigns").click();
      await mBtn("Review ranking").click();
      // Manager must never see private profile buttons or phone/email.
      await expect(manager.getByText("View private profile")).toHaveCount(0);
      await expect(manager.getByText("ana@synthetic.test")).toHaveCount(0);

      const walkinRow = manager
        .locator("tr")
        .filter({ hasText: "Walkin Winner" });
      await expect(walkinRow).toBeVisible();
      await walkinRow
        .getByRole("button", { name: "Issue 24h voucher" })
        .click();
      const dlg = manager.getByRole("dialog");
      await dlg
        .getByLabel("I independently verified the winner's identity.")
        .check();
      await dlg
        .getByRole("button", { name: "Issue single-use voucher" })
        .click();
      const code1 = (await dlg.locator("code").innerText()).trim();
      expect(code1).toMatch(/^[a-f0-9]{32}$/);
      await dlg.getByRole("button", { name: "Close" }).click();

      // Active badge appears; reopen to revoke first voucher.
      await expect(walkinRow.getByText(/24h voucher active/)).toBeVisible();
      await walkinRow
        .getByRole("button", { name: "Manage 24h voucher" })
        .click();
      const dlgRevoke = manager.getByRole("dialog");
      await dlgRevoke
        .getByLabel("Confirm revoking this active counter voucher immediately.")
        .check();
      await dlgRevoke
        .getByRole("button", { name: "Revoke active voucher" })
        .click();
      await expect(
        dlgRevoke.getByText("Active counter voucher revoked."),
      ).toBeVisible();
      await dlgRevoke.getByRole("button", { name: "Close" }).click();

      // Issue fresh voucher and deliver once.
      await walkinRow
        .getByRole("button", { name: "Issue 24h voucher" })
        .click();
      const dlg2 = manager.getByRole("dialog");
      await dlg2
        .getByLabel("I independently verified the winner's identity.")
        .check();
      await dlg2
        .getByRole("button", { name: "Issue single-use voucher" })
        .click();
      const code2 = (await dlg2.locator("code").innerText()).trim();
      expect(code2).toMatch(/^[a-f0-9]{32}$/);
      expect(code2).not.toBe(code1);
      await dlg2.getByRole("button", { name: "Close" }).click();

      await walkinRow.getByLabel(en.campaign.proof).fill(code2);
      await walkinRow.getByRole("button", { name: "Confirm delivery" }).click();
      await expect(
        manager
          .getByRole("status")
          .filter({ hasText: /[a-f0-9]{32}/ })
          .first(),
      ).toBeVisible();
    } finally {
      await managerCtx.close();
    }

    // Verify no horizontal overflow and no sensitive PII/codes stored in browser storage.
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBeTruthy();
    const storageDump = await page.evaluate(
      () => JSON.stringify(localStorage) + JSON.stringify(sessionStorage),
    );
    expect(storageDump).not.toContain("ana@synthetic.test");
    expect(storageDump).not.toContain("099123456");
    expect(storageDump).not.toContain(numberA);
    expect(errors).toEqual([]);
  } finally {
    closing = true;
    await page.unrouteAll({ behavior: "ignoreErrors" });
    bridge.stdin.end();
    if (bridge.exitCode === null)
      await new Promise<void>((done) => bridge.once("exit", () => done()));
  }
});

test("portal web push: link device, explicit consent, shared-device sync revocation, and unlink", async ({
  page,
  browser,
}) => {
  test.slow();
  const bridge = spawn(
    process.env.COMMERCIAL_PYTHON ?? "python",
    ["-u", "-m", "commercial.web.e2e.portal_bridge", "--member-experience"],
    { cwd: resolve("../.."), stdio: ["pipe", "pipe", "inherit"] },
  );
  const lines = createInterface({ input: bridge.stdout })[
    Symbol.asyncIterator
  ]();
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));
  let sequence = Promise.resolve();
  let closing = false;
  const callBridge = async (payload: Record<string, unknown>) => {
    let out: Record<string, unknown> = {};
    const run = async () => {
      bridge.stdin.write(JSON.stringify(payload) + "\n");
      const line = await lines.next();
      if (line.done && closing) return;
      if (line.done) throw Error("Bridge stopped");
      out = JSON.parse(line.value) as Record<string, unknown>;
    };
    const pending = sequence.then(run, run);
    sequence = pending.catch(() => undefined);
    await pending;
    return out;
  };

  // Valid synthetic P-256 uncompressed public key (RFC 8291 Appendix A) + 16-byte auth secret.
  const syntheticEndpoint =
    "https://127.0.0.1:44443/wpush/v2/synthetic-shared-browser";
  const syntheticP256dh =
    "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4";
  const syntheticAuth = "BTBZMqHH6r4Tts7J_aSIgg";

  const installMockPush = async (
    targetPage: import("@playwright/test").Page,
    preSubscribed: boolean,
  ) => {
    await targetPage.addInitScript(
      ({ endpoint, p256dh, auth, startSubscribed }) => {
        const b64ToBuf = (b64u: string) => {
          const pad = "=".repeat((4 - (b64u.length % 4)) % 4);
          const raw = atob((b64u + pad).replace(/-/g, "+").replace(/_/g, "/"));
          const buf = new ArrayBuffer(raw.length);
          const view = new Uint8Array(buf);
          for (let i = 0; i < raw.length; i += 1) view[i] = raw.charCodeAt(i);
          return buf;
        };
        const makeSub = (appKey?: ArrayBuffer) => ({
          endpoint,
          options: {
            userVisibleOnly: true,
            applicationServerKey: appKey ?? null,
          },
          getKey(name: string) {
            if (name === "p256dh") return b64ToBuf(p256dh);
            if (name === "auth") return b64ToBuf(auth);
            return null;
          },
          toJSON() {
            return { endpoint, keys: { p256dh, auth } };
          },
          async unsubscribe() {
            (
              window as unknown as { __pushUnsubCount: number }
            ).__pushUnsubCount =
              ((window as unknown as { __pushUnsubCount?: number })
                .__pushUnsubCount ?? 0) + 1;
            currentSub = null;
            return true;
          },
        });
        let currentSub: ReturnType<typeof makeSub> | null = startSubscribed
          ? makeSub()
          : null;
        const fakeReg = {
          pushManager: {
            async getSubscription() {
              return currentSub;
            },
            async subscribe(opts: { applicationServerKey?: BufferSource }) {
              let buf: ArrayBuffer | undefined;
              if (opts?.applicationServerKey instanceof ArrayBuffer) {
                buf = opts.applicationServerKey;
              } else if (opts?.applicationServerKey) {
                const view = opts.applicationServerKey as ArrayBufferView;
                buf = view.buffer.slice(
                  view.byteOffset,
                  view.byteOffset + view.byteLength,
                ) as ArrayBuffer;
              }
              currentSub = makeSub(buf);
              return currentSub;
            },
          },
        };
        Object.defineProperty(window, "PushManager", {
          value: function PushManager() {},
          configurable: true,
        });
        Object.defineProperty(window, "Notification", {
          value: {
            permission: "granted",
            async requestPermission() {
              return "granted";
            },
          },
          configurable: true,
        });
        Object.defineProperty(navigator, "serviceWorker", {
          value: {
            ready: Promise.resolve(fakeReg),
            async getRegistration() {
              return fakeReg;
            },
            async register(url: string) {
              const resp = await fetch(url, { cache: "no-store" });
              if (!resp.ok) throw new Error("sw_fetch_failed");
              return fakeReg;
            },
          },
          configurable: true,
        });
      },
      {
        endpoint: syntheticEndpoint,
        p256dh: syntheticP256dh,
        auth: syntheticAuth,
        startSubscribed: preSubscribed,
      },
    );
  };

  try {
    const first = await lines.next();
    if (first.done) throw Error("Bridge failed to initialize");
    const init = JSON.parse(first.value) as { code: string; code_b: string };

    const portalRoute = async (route: Route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== "https://club.test") {
        errors.push(url.origin);
        await route.abort();
        return;
      }
      if (
        url.pathname === "/" ||
        url.pathname === "/sw.js" ||
        /^\/assets\/[\w.-]+$/.test(url.pathname)
      ) {
        await route.fulfill({
          path: resolve(
            "portal/dist",
            url.pathname === "/" ? "index.html" : url.pathname.slice(1),
          ),
          ...(url.pathname === "/sw.js"
            ? { contentType: "text/javascript; charset=utf-8" }
            : {}),
        });
        return;
      }
      if (!url.pathname.startsWith("/api/v1/")) {
        await route.abort();
        return;
      }
      const res = (await callBridge({
        staff: false,
        method: req.method(),
        path: url.pathname + url.search,
        headers: await req.allHeaders(),
        body: req.postData(),
      })) as { status: number; headers: Record<string, string>; body: string };
      await route.fulfill({
        status: res.status,
        headers: res.headers,
        body: res.body ?? "",
      });
    };

    await installMockPush(page, false);
    await page.route("**/*", portalRoute);
    const button = (name: string) =>
      page.getByRole("button", { name, exact: true });

    // 1. Register Titular A without phone/email and navigate to "How I want to receive notices".
    await page.goto("https://club.test");
    await button(en.register).click();
    await page.getByLabel(en.code).fill(init.code);
    await page.getByLabel(en.alias, { exact: true }).fill("Push Member A");
    await page.locator("input[name=password]").fill("Example.club.42");
    await page.locator("input[name=repeat]").fill("Example.club.42");
    await page.getByLabel(en.notice).check();
    await button(en.register).click();

    await page
      .getByRole("navigation", { name: en.nav.label })
      .getByRole("button", { name: en.nav.notices })
      .click();
    await expect(
      page.getByRole("heading", { name: en.noticePrefs.pushTitle }),
    ).toBeVisible();
    await expect(page.getByText(en.noticePrefs.pushNoDevices)).toBeVisible();

    // 2. Link this browser device; verify explicit consent stays unchecked until toggled.
    const linkForm = page
      .locator("form")
      .filter({ has: button(en.noticePrefs.pushLinkButton) });
    await linkForm
      .getByLabel(en.noticePrefs.pushDeviceLabel)
      .fill("Synthetic Phone A");
    await linkForm.getByLabel(en.myData.reauthPassword).fill("Example.club.42");
    await button(en.noticePrefs.pushLinkButton).click();
    await expect(
      page.getByText(en.noticePrefs.pushLinkedSuccess),
    ).toBeVisible();
    await expect(page.getByText("Synthetic Phone A")).toBeVisible();
    await expect(
      page.getByText(en.noticePrefs.pushCurrentSession, { exact: true }),
    ).toBeVisible();

    const consentForm = page
      .locator("form")
      .filter({ has: button(en.noticePrefs.saveConsents) });
    const pushCheck = consentForm
      .getByLabel(new RegExp("^" + en.noticePrefs.channels.push))
      .first();
    await expect(pushCheck).not.toBeChecked();
    await pushCheck.check();
    await button(en.noticePrefs.saveConsents).click();
    await expect(page.getByText(en.noticePrefs.consentsSaved)).toBeVisible();
    await expect(
      consentForm
        .locator("label")
        .filter({ hasText: en.noticePrefs.channels.push })
        .first()
        .getByText(en.noticePrefs.reasons.eligible, { exact: true }),
    ).toBeVisible();

    // 3. Shared browser check: Titular B opens same browser endpoint (A forgot to sign out).
    // Portal startup calls push_sync_device -> unsubscribes B's stale browser sub & revokes A!
    const ctxB = await browser.newContext({
      viewport: page.viewportSize() ?? undefined,
      locale: "en-US",
    });
    const pageB = await ctxB.newPage();
    try {
      await installMockPush(pageB, true);
      await pageB.route("**/*", portalRoute);
      await pageB.goto("https://club.test");
      await pageB
        .getByRole("button", { name: en.register, exact: true })
        .click();
      await pageB.getByLabel(en.code).fill(init.code_b);
      await pageB.getByLabel(en.alias, { exact: true }).fill("Push Member B");
      await pageB.locator("input[name=password]").fill("Example.club.42");
      await pageB.locator("input[name=repeat]").fill("Example.club.42");
      await pageB.getByLabel(en.notice).check();
      await pageB
        .getByRole("button", { name: en.register, exact: true })
        .click();
      await expect(pageB.getByText("Push Member B")).toBeVisible();
      await expect
        .poll(() =>
          pageB.evaluate(
            () =>
              (window as unknown as { __pushUnsubCount?: number })
                .__pushUnsubCount ?? 0,
          ),
        )
        .toBeGreaterThanOrEqual(1);
    } finally {
      await ctxB.close();
    }

    // Reload Titular A's view -> A's device was revoked automatically!
    await button(en.refresh).click();
    await page
      .getByRole("navigation", { name: en.nav.label })
      .getByRole("button", { name: en.nav.notices })
      .click();
    await expect(page.getByText(en.noticePrefs.pushNoDevices)).toBeVisible();
    await expect(
      page.getByText(en.noticePrefs.reasons.push_not_subscribed).first(),
    ).toBeVisible();

    // 4. Titular A re-links and explicitly unlinks the device via UI confirmation.
    const linkForm2 = page
      .locator("form")
      .filter({ has: button(en.noticePrefs.pushLinkButton) });
    await linkForm2
      .getByLabel(en.noticePrefs.pushDeviceLabel)
      .fill("Personal Browser");
    await button(en.noticePrefs.pushLinkButton).click();
    await expect(page.getByText("Personal Browser")).toBeVisible();

    await page.getByLabel(en.noticePrefs.pushUnlinkConfirm).check();
    await button(en.noticePrefs.pushUnlinkButton).click();
    await expect(
      page.getByText(en.noticePrefs.pushUnlinkedSuccess),
    ).toBeVisible();
    await expect(page.getByText(en.noticePrefs.pushNoDevices)).toBeVisible();

    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBeTruthy();
    const storageDump = await page.evaluate(
      () => JSON.stringify(localStorage) + JSON.stringify(sessionStorage),
    );
    expect(storageDump).not.toContain(syntheticEndpoint);
    expect(storageDump).not.toContain(syntheticP256dh);
    expect(storageDump).not.toContain(syntheticAuth);
    expect(errors).toEqual([]);
  } finally {
    closing = true;
    await page.unrouteAll({ behavior: "ignoreErrors" });
    bridge.stdin.end();
    if (bridge.exitCode === null)
      await new Promise<void>((done) => bridge.once("exit", () => done()));
  }
});

test("cardless invite customer recovers portal access directly from Customers detail", async ({
  page,
  browser,
}) => {
  const bridge = spawn(
    process.env.COMMERCIAL_PYTHON ?? "python",
    ["-u", "-m", "commercial.web.e2e.portal_bridge"],
    { cwd: resolve("../.."), stdio: ["pipe", "pipe", "inherit"] },
  );
  const lines = createInterface({ input: bridge.stdout })[
    Symbol.asyncIterator
  ]();
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));
  let sequence = Promise.resolve();
  let closing = false;
  try {
    const first = await lines.next();
    if (first.done) throw Error("Bridge failed to initialize");
    const init = JSON.parse(first.value) as { code: string; org: string };
    const bridgeRoute = (staff: boolean) => async (route: Route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== (staff ? "https://store.test" : "https://club.test")) {
        errors.push(url.origin);
        await route.abort();
        return;
      }
      if (
        url.pathname === "/" ||
        (!staff && url.pathname === "/sw.js") ||
        /^\/assets\/[\w.-]+$/.test(url.pathname)
      ) {
        await route.fulfill({
          path: resolve(
            staff ? "dist" : "portal/dist",
            url.pathname === "/" ? "index.html" : url.pathname.slice(1),
          ),
          ...(url.pathname === "/sw.js"
            ? { contentType: "text/javascript; charset=utf-8" }
            : {}),
        });
        return;
      }
      if (!url.pathname.startsWith("/api/v1/")) {
        await route.abort();
        return;
      }
      const payload = {
        staff,
        method: req.method(),
        path: url.pathname + url.search,
        headers: await req.allHeaders(),
        body: req.postData(),
      };
      const runRequest = async () => {
        bridge.stdin.write(JSON.stringify(payload) + "\n");
        const line = await lines.next();
        if (line.done && closing) return;
        if (line.done) throw Error("Bridge stopped");
        await route.fulfill(JSON.parse(line.value));
      };
      const pending = sequence.then(runRequest, runRequest);
      sequence = pending.catch(() => undefined);
      await pending;
    };

    // 1. Customer enrolls via portal invite (no printed card exists) and signs out.
    await page.route("**/*", bridgeRoute(false));
    const button = (name: string) =>
      page.getByRole("button", { name, exact: true });
    await page.goto("https://club.test");
    await button(en.register).click();
    await page.getByLabel(en.code).fill(init.code);
    await page.getByLabel(en.alias, { exact: true }).fill("Cardless Member");
    await page.locator("input[name=password]").fill("Initial.secret.42");
    await page.locator("input[name=repeat]").fill("Initial.secret.42");
    await page.getByLabel(en.notice).check();
    await button(en.register).click();
    await expect(page.getByText("Cardless Member")).toBeVisible();
    await button(en.logout).click();

    // 2. Manager locates the cardless customer in Customers -> Detail and issues activate directly.
    const managerCtx = await browser.newContext({
      viewport: page.viewportSize() ?? undefined,
      locale: "en-US",
    });
    const manager = await managerCtx.newPage();
    let recoveryCode = "";
    try {
      await manager.route("**/*", bridgeRoute(true));
      await manager.goto("https://store.test");
      await manager.getByLabel("Organization ID").fill(init.org);
      await manager.getByLabel("Username").fill("manager");
      await manager.getByLabel("Password").fill("a test credential only");
      const mBtn = (name: string) =>
        manager.getByRole("button", { name, exact: true });
      await mBtn("Sign in").click();
      await expect(manager.getByRole("navigation")).toBeVisible();
      const menu = manager.locator("#section-menu");
      if (!(await mBtn("Customers").isVisible()) && (await menu.isVisible()))
        await menu.click();
      await mBtn("Customers").click();
      await manager.getByRole("button", { name: /Cardless Member/ }).click();
      await expect(
        manager.getByRole("heading", { name: "Cardless Member" }),
      ).toBeVisible();
      // Direct recovery buttons exist without minting a printed card.
      await expect(mBtn("Activate or recover portal access")).toBeVisible();
      await expect(mBtn("Issue physical authorization")).toBeVisible();
      await mBtn("Activate or recover portal access").click();
      await mBtn("Confirm").click();
      const codeEl = manager.locator("code");
      await expect(codeEl).toHaveText(/^[A-F0-9]{32}$/);
      recoveryCode = (await codeEl.innerText()).trim();
      await mBtn("Close").click();
      await expect(manager.locator("code")).toHaveCount(0);
    } finally {
      await managerCtx.close();
    }

    // 3. Customer activates/recovers portal access with the one-time code and new password.
    await button(en.activate).click();
    await page.getByLabel(en.code).fill(recoveryCode);
    const recoveredNumber = await page
      .locator("input[name=number]")
      .inputValue();
    await page.locator("input[name=password]").fill("Recovered.secret.99");
    await page.locator("input[name=repeat]").fill("Recovered.secret.99");
    await page.getByLabel(en.linkNotice).check();
    await button(en.activate).click();
    await expect(page.getByText("Cardless Member")).toBeVisible();
    await button(en.logout).click();

    // Sign in again with the recovered number and new password.
    await page.locator("input[name=number]").fill(recoveredNumber);
    await page.locator("input[name=password]").fill("Recovered.secret.99");
    await button(en.login).click();
    await expect(page.getByText("Cardless Member")).toBeVisible();
    expect(errors).toEqual([]);
  } finally {
    closing = true;
    await page.unrouteAll({ behavior: "ignoreErrors" });
    bridge.stdin.end();
    if (bridge.exitCode === null)
      await new Promise<void>((done) => bridge.once("exit", () => done()));
  }
});

test("portal self-closure surfaces benefit summary and direct finalize in Approvals", async ({
  page,
  browser,
}) => {
  const bridge = spawn(
    process.env.COMMERCIAL_PYTHON ?? "python",
    ["-u", "-m", "commercial.web.e2e.portal_bridge"],
    { cwd: resolve("../.."), stdio: ["pipe", "pipe", "inherit"] },
  );
  const lines = createInterface({ input: bridge.stdout })[
    Symbol.asyncIterator
  ]();
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));
  let sequence = Promise.resolve();
  let closing = false;
  try {
    const first = await lines.next();
    if (first.done) throw Error("Bridge failed to initialize");
    const init = JSON.parse(first.value) as { code: string; org: string };
    const bridgeRoute = (staff: boolean) => async (route: Route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== (staff ? "https://store.test" : "https://club.test")) {
        errors.push(url.origin);
        await route.abort();
        return;
      }
      if (
        url.pathname === "/" ||
        (!staff && url.pathname === "/sw.js") ||
        /^\/assets\/[\w.-]+$/.test(url.pathname)
      ) {
        await route.fulfill({
          path: resolve(
            staff ? "dist" : "portal/dist",
            url.pathname === "/" ? "index.html" : url.pathname.slice(1),
          ),
          ...(url.pathname === "/sw.js"
            ? { contentType: "text/javascript; charset=utf-8" }
            : {}),
        });
        return;
      }
      if (!url.pathname.startsWith("/api/v1/")) {
        await route.abort();
        return;
      }
      const payload = {
        staff,
        method: req.method(),
        path: url.pathname + url.search,
        headers: await req.allHeaders(),
        body: req.postData(),
      };
      const runRequest = async () => {
        bridge.stdin.write(JSON.stringify(payload) + "\n");
        const line = await lines.next();
        if (line.done && closing) return;
        if (line.done) throw Error("Bridge stopped");
        await route.fulfill(JSON.parse(line.value));
      };
      const pending = sequence.then(runRequest, runRequest);
      sequence = pending.catch(() => undefined);
      await pending;
    };

    // 1. Customer registers, joins loyalty (51 seeded points), and requests portal self-closure.
    await page.route("**/*", bridgeRoute(false));
    const button = (name: string) =>
      page.getByRole("button", { name, exact: true });
    await page.goto("https://club.test");
    await button(en.register).click();
    await page.getByLabel(en.code).fill(init.code);
    await page.getByLabel(en.alias, { exact: true }).fill("Closing Member");
    await page.locator("input[name=password]").fill("Closing.secret.42");
    await page.locator("input[name=repeat]").fill("Closing.secret.42");
    await page.getByLabel(en.notice).check();
    await button(en.register).click();
    await page.getByLabel(en.consent).check();
    await button(en.join).click();
    await expect(page.getByText(en.available)).toBeVisible();
    await page.locator("summary", { hasText: en.close }).click();
    await page.getByLabel(en.confirmClose).check();
    await page
      .locator("details")
      .filter({ hasText: en.close })
      .getByLabel(en.password, { exact: true })
      .fill("Closing.secret.42");
    await button(en.close).click();
    await expect(page.getByText(en.pending)).toBeVisible();

    // 2. Manager opens Sales -> Approvals, sees benefit counts and finalizes closure directly.
    const managerCtx = await browser.newContext({
      viewport: page.viewportSize() ?? undefined,
      locale: "en-US",
    });
    const manager = await managerCtx.newPage();
    try {
      await manager.route("**/*", bridgeRoute(true));
      await manager.goto("https://store.test");
      await manager.getByLabel("Organization ID").fill(init.org);
      await manager.getByLabel("Username").fill("manager");
      await manager.getByLabel("Password").fill("a test credential only");
      const mBtn = (name: string) =>
        manager.getByRole("button", { name, exact: true });
      await mBtn("Sign in").click();
      await expect(manager.getByRole("navigation")).toBeVisible();
      const menu = manager.locator("#section-menu");
      if (
        !(await mBtn("Sales and loyalty").isVisible()) &&
        (await menu.isVisible())
      )
        await menu.click();
      await mBtn("Sales and loyalty").click();
      // The tab gains a pending count in its name once the count loads.
      await manager
        .getByRole("button", { name: /^Approvals( \d+ pending)?$/ })
        .click();
      await expect(manager.getByText(/Closing Member/)).toBeVisible();
      await expect(
        manager.getByText(
          "Available points: 51 · Active coupons: 0 · Pending campaign awards: 0",
        ),
      ).toBeVisible();
      await expect(
        manager.getByText(
          /still has unspent benefits or pending campaign awards/i,
        ),
      ).toBeVisible();
      // Manager cannot see owner-only reopen control.
      await expect(manager.getByText("Cancel closure request")).toHaveCount(0);
      await mBtn("Finalize closure").click();
      await mBtn("Confirm").click();
      await expect(
        manager.getByText("Customer closure finalized."),
      ).toBeVisible();
      await expect(manager.getByText(/Closing Member/)).toHaveCount(0);
    } finally {
      await managerCtx.close();
    }
    expect(errors).toEqual([]);
  } finally {
    closing = true;
    await page.unrouteAll({ behavior: "ignoreErrors" });
    bridge.stdin.end();
    if (bridge.exitCode === null)
      await new Promise<void>((done) => bridge.once("exit", () => done()));
  }
});

test("home screen: the manifest and its icons are complete", async () => {
  const folder = join(process.cwd(), "portal", "public");
  const manifest = JSON.parse(
    readFileSync(join(folder, "manifest.webmanifest"), "utf8"),
  ) as {
    display: string;
    start_url: string;
    icons: { src: string; sizes: string }[];
  };
  expect(manifest).toMatchObject({ display: "standalone", start_url: "/" });
  for (const icon of manifest.icons) {
    const image = readFileSync(join(folder, icon.src));
    const size = `${image.readUInt32BE(16)}x${image.readUInt32BE(20)}`;
    expect(size).toBe(icon.sizes);
  }
});
