import { existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { defineConfig } from "@playwright/test";

function resolveChromiumExecutable(): string | undefined {
  const systemChrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
  if (existsSync(systemChrome)) return systemChrome;

  const cacheDir = join(homedir(), "Library/Caches/ms-playwright");
  if (existsSync(cacheDir)) {
    const dirs = readdirSync(cacheDir).filter((d) => d.startsWith("chromium-")).sort().reverse();
    for (const d of dirs) {
      for (const arch of ["chrome-mac-arm64", "chrome-mac"]) {
        const candidate = join(
          cacheDir,
          d,
          arch,
          "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
        );
        if (existsSync(candidate)) return candidate;
      }
    }
  }
  return undefined;
}

const executablePath = resolveChromiumExecutable();

// Explicit QA sessions can still supply their own URL and data directory.
function isolatedServer() {
  if (process.env.DAHRI_QA_BASE_URL || process.env.DAHRI_DATA_DIR) return undefined;

  const home = mkdtempSync(join(tmpdir(), "dahri-playwright-"));
  process.once("exit", () => rmSync(home, { recursive: true, force: true }));
  // The sandbox probe must see an access denial, not a missing directory.
  mkdirSync(join(home, ".ssh"), { mode: 0o700 });
  process.env.DAHRI_DATA_DIR = join(home, "data");
  return {
    command: 'pnpm build --outDir "$QA_HOME/dist" && cd ../.. && make build-helper && ' +
      'exec uv run --frozen python tests/e2e/serve_ui.py',
    env: { QA_HOME: home, DAHRI_DATA_DIR: process.env.DAHRI_DATA_DIR, OLLAMA_NO_CLOUD: "1" },
    url: "http://127.0.0.1:47829/api/v1/health",
    timeout: 120_000,
  };
}

export default defineConfig({
  webServer: isolatedServer(),
  testDir: "./src/__tests__",
  testMatch: "**/*.spec.ts",
  timeout: 45_000,
  retries: 0,
  workers: 1,
  use: {
    headless: true,
    viewport: { width: 1440, height: 900 },
    launchOptions: executablePath ? { executablePath } : {},
  },
});
