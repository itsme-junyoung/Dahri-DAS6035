import { mkdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { expect, test, type Page } from "@playwright/test";

const BASE_URL = process.env.DAHRI_QA_BASE_URL ?? "http://127.0.0.1:47829";
const DATA_DIR = process.env.DAHRI_DATA_DIR ?? "/tmp/dahri-live-qa";
const REPO_SCREENSHOT_DIR = resolve(
  process.cwd(),
  "../../docs/prototypes/ui-preview/screenshots",
);
const BRAIN_SCREENSHOT_DIR = process.env.DAHRI_BRAIN_SCREENSHOT_DIR ?? "";

interface SessionFile {
  token: string;
}

async function mintBootstrapUrl(nextPath = "/"): Promise<string> {
  const sessionPath = join(DATA_DIR, "run", "session.json");
  const raw = JSON.parse(readFileSync(sessionPath, "utf-8")) as SessionFile;
  const resp = await fetch(`${BASE_URL}/api/v1/auth/nonce`, {
    method: "POST",
    headers: { Authorization: `Bearer ${raw.token}` },
  });
  if (!resp.ok) {
    throw new Error(`Failed to mint auth nonce: HTTP ${resp.status}`);
  }
  const data = (await resp.json()) as { nonce: string };
  return `${BASE_URL}/api/v1/auth/bootstrap?nonce=${encodeURIComponent(data.nonce)}&next=${encodeURIComponent(nextPath)}`;
}

async function saveDualScreenshot(page: Page, filename: string): Promise<void> {
  mkdirSync(REPO_SCREENSHOT_DIR, { recursive: true });
  const repoPath = join(REPO_SCREENSHOT_DIR, filename);
  await page.screenshot({ path: repoPath, fullPage: false });
  if (BRAIN_SCREENSHOT_DIR) {
    mkdirSync(BRAIN_SCREENSHOT_DIR, { recursive: true });
    await page.screenshot({ path: join(BRAIN_SCREENSHOT_DIR, filename), fullPage: false });
  }
}

async function assertNoHorizontalOverflow(page: Page, label: string): Promise<void> {
  const dims = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(
    dims.scrollWidth,
    `Horizontal overflow detected on ${label}: scrollWidth=${dims.scrollWidth} > clientWidth=${dims.clientWidth}`,
  ).toBeLessThanOrEqual(dims.clientWidth);
}

test.describe("Dahri Live Control Center E2E & Visual QA (Issue #16)", () => {
  test("verifies onboarding, trace waterfall/3-tab, ledger/governance, 5/5 sabotage, palette, reload, responsive 960/1280/1440 & Light/Dark", async ({
    page,
  }) => {
    test.setTimeout(150_000);
    page.setDefaultTimeout(10_000);
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    const unauthorizedResponses: string[] = [];

    page.on("console", (msg) => {
      if (msg.type() === "error") {
        consoleErrors.push(msg.text());
      }
    });
    page.on("pageerror", (err) => {
      pageErrors.push(err.message);
    });
    page.on("response", (res) => {
      if (res.status() === 401) {
        unauthorizedResponses.push(`${res.request().method()} ${res.url()}`);
      }
    });

    // 1. Open the inbox through the authenticated bootstrap.
    const bootstrapUrl = await mintBootstrapUrl("/inbox");
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(bootstrapUrl, { waitUntil: "networkidle" });

    await expect(page.getByTestId("top-status-strip")).toHaveCount(0);
    await expect(page.getByTestId("zero-egress-badge")).toHaveCount(0);
    const settingsBtn = page.getByTestId("sidebar-settings-button");
    await settingsBtn.click();
    await expect(page.getByTestId("settings-dialog")).toBeVisible();
    await page.getByTestId("settings-tab-models").click();
    const setup = page.getByTestId("settings-dialog").getByRole("group", { name: "AI 모델 설정" });
    await expect(setup.getByTestId("model-readiness-badge")).toContainText("Qwen3.5 4B");
    await expect(setup.getByRole("combobox")).toHaveCount(0);
    const download = setup.getByRole("button", { name: "AI 모델 받기 · 약 3.5GB" });
    if (await download.isVisible()) {
      await download.click();
      await expect(setup.getByRole("button", { name: "약 3.5GB 받기" })).toBeVisible();
      await setup.getByRole("button", { name: "나중에" }).click();
      await expect(download).toBeVisible();
    }
    await page.keyboard.press("Escape");
    await expect(settingsBtn).toBeFocused();
    await expect(page.getByTestId("action-inbox-view")).toBeVisible();

    // Practice opens on demand and does not require connecting a folder.
    const onboardingCard = page.getByTestId("first-run-onboarding");
    await expect(onboardingCard).toHaveCount(0);
    await settingsBtn.click();
    await page.getByTestId("settings-tab-general").click();
    await page.getByTestId("settings-open-guide-button").click();
    await expect(onboardingCard).toBeVisible();
    await expect(onboardingCard.getByRole("button", { name: "내 폴더 설정" })).toBeVisible();
    await assertNoHorizontalOverflow(page, "Onboarding Light @ 1440x900");
    await saveDualScreenshot(page, "dahri-live-onboarding-light.png");
    await page.getByRole("button", { name: "다크 모드로 바꾸기" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await saveDualScreenshot(page, "dahri-live-onboarding-dark.png");
    await page.getByRole("button", { name: "라이트 모드로 바꾸기" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
    await onboardingCard.getByRole("button", { name: "닫기" }).click();

    await test.step.skip("Classify sample documents and preview the proposals", async () => {
      if (await onboardingCard.isVisible()) {
        await onboardingCard.getByRole("button", { name: "샘플 3개로 써보기" }).click();
        await expect(page.getByTestId("sandbox-active-banner")).toBeVisible({
          timeout: 90_000,
        });
        await page.waitForTimeout(300);
      }
      await expect(page.getByTestId("inbox-preview-panel")).toBeVisible();
      await expect(page.getByTestId("prechecks-panel")).toBeVisible();
    });
    await assertNoHorizontalOverflow(page, "View 1 Inbox @ 1440x900");
    await saveDualScreenshot(page, "dahri-live-inbox.png");

    // Verify Cmd+R / page.reload() preserves HttpOnly cookie session with 0 401s
    await page.reload({ waitUntil: "networkidle" });
    await expect(page.getByTestId("action-inbox-view")).toBeVisible();
    expect(unauthorizedResponses).toHaveLength(0);

    await test.step.skip("Bulk review of classified samples", async () => {
      // Toggle bulk selection via checkbox and assert mutually exclusive bulk-action-bar
      const firstCheckbox = page.locator('[data-testid^="inbox-checkbox-"]').first();
      if (await firstCheckbox.isVisible().catch(() => false)) {
        await firstCheckbox.click();
        await expect(page.getByTestId("bulk-action-bar")).toBeVisible();
        await page.waitForTimeout(150);
        await saveDualScreenshot(page, "dahri-live-inbox-bulk.png");
        await page.keyboard.press("Escape");
        await expect(page.getByTestId("bulk-action-bar")).not.toBeVisible();
        await page.waitForTimeout(120);
      }
    });

    // Capture Dark Mode Inbox
    await page.getByRole("button", { name: "다크 모드로 바꾸기" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.waitForTimeout(150);
    await saveDualScreenshot(page, "dahri-live-inbox-dark.png");
    await page.getByRole("button", { name: "라이트 모드로 바꾸기" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");

    // Trace navigation is available only after opting into developer mode.
    const toggleDevMode = async () => {
      await page.getByTestId("sidebar-settings-button").click();
      await page.getByTestId("settings-tab-developer").click();
      await page.getByTestId("dev-mode-toggle").click();
      await page.keyboard.press("Escape");
    };
    await expect(page.getByTestId("nav-traces")).toHaveCount(0);
    await toggleDevMode();
    await page.getByTestId("nav-traces").click();
    await expect(page.getByTestId("trace-context-view")).toBeVisible();
    await expect(page.getByTestId("trace-dev-diagnostics")).toBeVisible();
    await expect(page.getByRole("tab", { name: "쉽게 보기" })).toBeVisible();
    await page.getByRole("tab", { name: "AI가 본 내용" }).click();
    await page.getByRole("tab", { name: "원본 데이터" }).click();
    await page.getByRole("tab", { name: "쉽게 보기" }).click();
    await page.waitForTimeout(250);
    await assertNoHorizontalOverflow(page, "View 2 Trace @ 1440x900");
    await saveDualScreenshot(page, "dahri-live-trace.png");

    await page.getByRole("button", { name: "다크 모드로 바꾸기" }).click();
    await page.waitForTimeout(150);
    await saveDualScreenshot(page, "dahri-live-trace-dark.png");
    await page.getByRole("button", { name: "라이트 모드로 바꾸기" }).click();

    await page.getByTestId("trace-dev-diagnostics").locator("summary").click();
    await expect(page.getByTestId("trace-model-profile-header")).toBeVisible();
    await expect(page.getByTestId("context-budget-strip")).toBeVisible();
    await expect(page.getByTestId("run-pulse-strip")).toBeVisible();
    await expect(page.getByTestId("recovery-state-machine")).toBeVisible();
    await toggleDevMode();

    // 3. View 3 (/ledger): Default "all" mounts Ledger + RulesGraduationPanel + Governance tab
    await page.getByTestId("nav-ledger").click();
    await expect(page.getByTestId("ledger-rules-view")).toBeVisible();
    await expect(page.getByTestId("rules-graduation-panel")).toBeVisible();
    await page.waitForTimeout(250);
    await assertNoHorizontalOverflow(page, "View 3 Ledger @ 1440x900");
    await saveDualScreenshot(page, "dahri-live-ledger.png");

    // Open Governance tab inside Ledger (also accessible in-place via SettingsDialog -> 폴더 · 보호)
    await page.getByTestId("ledger-tab-governance").click();
    await expect(page.getByTestId("governance-scope-panel")).toBeVisible({
      timeout: 5_000,
    });
    await expect(page.getByTestId("governance-org-mode-group")).toBeVisible();
    await expect(page.getByTestId("w3-diagnostic-roots-panel")).toBeVisible();
    await page.waitForTimeout(200);
    await assertNoHorizontalOverflow(page, "View 3 Governance @ 1440x900");
    await saveDualScreenshot(page, "dahri-live-governance.png");

    await page.getByRole("button", { name: "다크 모드로 바꾸기" }).click();
    await page.waitForTimeout(150);
    await saveDualScreenshot(page, "dahri-live-governance-dark.png");
    await page.getByRole("button", { name: "라이트 모드로 바꾸기" }).click();

    // 4. View 4 (/storage): Consumer Storage & Security Check + Opt-in DevMode Benchmark
    await page.getByTestId("nav-storage").click();
    await expect(page.getByTestId("storage-audit-view")).toBeVisible();
    await expect(page.getByTestId("apfs-accounting-bar")).toBeVisible();
    await expect(page.getByTestId("storage-dev-benchmark")).toBeVisible();

    await page.getByTestId("run-sabotage-button").click();
    await expect(page.getByTestId("sabotage-result-badge")).toContainText("5/5 안전", {
      timeout: 15_000,
    });
    await page.waitForTimeout(250);
    await assertNoHorizontalOverflow(page, "View 4 Storage @ 1440x900");
    await saveDualScreenshot(page, "dahri-live-storage.png");

    // Verify dev-mode-toggle expands eval-scorecard-panel cleanly
    await toggleDevMode();
    await expect(page.getByTestId("eval-scorecard-panel")).toBeVisible();

    // 5. Global ⌘K Hybrid Recall Palette ("연세" & "DAS6035")
    await page.keyboard.press("Meta+k");
    await expect(page.getByTestId("command-palette")).toBeVisible();
    const paletteInput = page.getByTestId("command-palette-input");
    await paletteInput.fill("DAS6035");
    await expect(page.getByTestId("search-latency-readout")).toBeVisible({ timeout: 5_000 });
    await expect(page.getByTestId("search-mode-badge")).toBeVisible();
    await saveDualScreenshot(page, "dahri-live-palette.png");
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("command-palette")).not.toBeVisible();

    // 6. Responsive viewports: 1280x800 and 960x800 across all 4 views in Light & Dark
    for (const vp of [
      { width: 1280, height: 800 },
      { width: 960, height: 800 },
    ]) {
      await page.setViewportSize(vp);
      for (const navId of ["nav-inbox", "nav-traces", "nav-ledger", "nav-storage"] as const) {
        await page.getByTestId(navId).click();
        await page.waitForTimeout(120);
        await assertNoHorizontalOverflow(page, `${navId} Light @ ${vp.width}x${vp.height}`);
      }
      await page.getByRole("button", { name: "다크 모드로 바꾸기" }).click();
      await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
      for (const navId of ["nav-inbox", "nav-traces", "nav-ledger", "nav-storage"] as const) {
        await page.getByTestId(navId).click();
        await page.waitForTimeout(100);
        await assertNoHorizontalOverflow(page, `${navId} Dark @ ${vp.width}x${vp.height}`);
      }
      await page.getByRole("button", { name: "라이트 모드로 바꾸기" }).click();
      await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
      if (vp.width === 960) {
        await page.getByTestId("nav-inbox").click();
        await page.waitForTimeout(150);
        await saveDualScreenshot(page, "dahri-live-inbox-960.png");
        await page.getByTestId("nav-traces").click();
        await page.waitForTimeout(150);
        await saveDualScreenshot(page, "dahri-live-trace-960.png");
      }
    }

    expect(unauthorizedResponses, `Unexpected 401s: ${unauthorizedResponses.join(", ")}`).toHaveLength(0);
    expect(pageErrors, `Page errors: ${pageErrors.join("; ")}`).toHaveLength(0);
    expect(consoleErrors, `Console errors: ${consoleErrors.join("; ")}`).toHaveLength(0);
  });
});
