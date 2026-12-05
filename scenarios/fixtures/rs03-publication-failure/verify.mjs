import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { chromium, expect } from '@playwright/test';

const server = new URL(process.argv[2] ?? 'http://127.0.0.1:3373');
if (server.protocol !== 'http:' || !['127.0.0.1', 'localhost'].includes(server.hostname)) {
  throw new Error('Use the loopback server for the controlled RS03 fixture.');
}

const portal = new URL('../../', import.meta.url);
const git = args => execFileSync('git', args, { cwd: portal, encoding: 'utf8' }).trim();
const reason = 'Calculation completed; required text or publication failed. Read the existing execution outputs for details.';
const fixture = await readFile(new URL('main.tsx', import.meta.url));
const browser = await chromium.launch();

try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' });
  const blockedOrigins = new Set();
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin === server.origin || ['data:', 'blob:'].includes(url.protocol)) {
      await route.continue();
      return;
    }
    blockedOrigins.add(url.origin);
    await route.abort();
  });

  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.name));
  await page.goto(new URL('/tools/rs03-publication-failure/', server).href);
  const status = page.getByRole('status', { name: 'Study execution status', exact: true });
  await expect(page.getByRole('heading', { name: 'RS03 retained study', exact: true })).toBeVisible({ timeout: 45_000 });
  await expect(status.getByText('Study failed', { exact: true })).toBeVisible();
  await expect(status.getByText(reason, { exact: true })).toBeVisible();
  await expect(page.getByText('This run has no results.', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Export', exact: true })).toHaveCount(0);

  await page.getByRole('button', { name: 'Script', exact: true }).click();
  const source = page.locator('.epoch-source-viewer');
  await expect(source.getByText('Analysis · Source as run', { exact: true })).toBeVisible();
  await expect(source.getByText('View only', { exact: true })).toBeVisible();
  const editor = source.locator('.cm-content');
  await expect(editor).toContainText('# RS03 saved source');
  await expect(editor).toContainText('report_values = (2, 4, 6)');
  await source.getByRole('button', { name: 'Close source', exact: true }).click();
  await expect(source).toHaveCount(0);
  await expect(status.getByText(reason, { exact: true })).toBeVisible();
  await expect(page.getByText('This run has no results.', { exact: true })).toBeVisible();
  expect(errors).toEqual([]);

  console.log(JSON.stringify({
    at: new Date().toISOString(),
    case: 'RS03',
    scope: 'Controlled LOCAL browser fixture',
    portal_source: git(['rev-parse', 'HEAD']),
    portal_tracked_files_modified: Boolean(git(['status', '--porcelain', '--untracked-files=no'])),
    fixture_sha256: createHash('sha256').update(fixture).digest('hex'),
    browser_version: browser.version(),
    result: 'pass',
    failure_visible: true,
    results_absent: true,
    retained_source_visible_read_only: true,
    failure_after_closing_source: true,
    blocked_external_origins: [...blockedOrigins],
    live_signed_in_DEV_verified: false,
  }, null, 2));
} finally {
  await browser.close();
}
