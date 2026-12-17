import { existsSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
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

export default defineConfig({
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
