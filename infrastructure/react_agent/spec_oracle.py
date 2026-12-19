"""Write a disposable Playwright + Express probe harness outside shipping sources."""

import json
from pathlib import Path


ORACLE_HARNESS = "scripts/_arc_oracle_harness.mjs"
ORACLE_REPORT = "scripts/oracle-probe-report.json"
ORACLE_SCRATCH_FILES = (ORACLE_HARNESS, "scripts/oracle_probe.mjs", ORACLE_REPORT)


def write_oracle_harness(output, playwright_module=None, browser_executable=None, channel=None):
    """Write the disposable diagnostic harness and return its application-relative path."""
    path = Path(output) / ORACLE_HARNESS
    path.parent.mkdir(parents=True, exist_ok=True)
    options = {"playwrightModule": playwright_module, "executablePath": browser_executable, "channel": channel}
    path.write_text(f"const options = {json.dumps(options)};\n" + _HARNESS, encoding="utf-8")
    return ORACLE_HARNESS


_HARNESS = r"""
import { spawn } from 'node:child_process';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';

export async function runOracleProbe(fn) {
  const root = fileURLToPath(new URL('../', import.meta.url));
  const checks = [];
  let directory, server, closed, browser, error;
  let serverError, log = '', baseURL;
  try {
    directory = await mkdtemp(join(tmpdir(), 'arc-oracle-'));
    server = spawn(process.execPath, ['backend/dist/server.js'], {
      cwd: root,
      env: { ...process.env, PORT: '0', HOST: '127.0.0.1', DATABASE_URL: join(directory, 'probe.db'),
        OPENAI_API_KEY: '', VISUAL_API_KEY: '', DEEPSEEK_API_KEY: '' },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    server.on('error', err => { serverError = err; });
    closed = new Promise(resolve => server.once('close', resolve));
    for (const stream of [server.stdout, server.stderr]) {
      stream.on('data', chunk => {
        log = (log + chunk).slice(-6000);
        const match = log.match(/Application listening at (http:\/\/127\.0\.0\.1:\d+)/);
        if (match) baseURL = match[1];
      });
    }
    const deadline = Date.now() + 30_000;
    let healthy = false;
    while (Date.now() < deadline && server.exitCode === null && !serverError) {
      if (baseURL) {
        try {
          const response = await fetch(baseURL + '/api/health', { signal: AbortSignal.timeout(1000) });
          healthy = response.ok && (await response.json()).status === 'ok';
        } catch {}
        if (healthy) break;
      }
      await delay(100);
    }
    if (!healthy) throw serverError ?? new Error('Probe server failed health check: ' + log);
    await fn({
      baseURL,
      api: (path, init) => fetch(baseURL + path, init),
      async withBrowser(callback) {
        if (!options.playwrightModule) throw new Error('Playwright is unavailable');
        const { chromium } = await import(options.playwrightModule);
        const launch = options.channel ? { channel: options.channel }
          : options.executablePath ? { executablePath: options.executablePath } : {};
        browser ??= await chromium.launch(launch);
        const page = await browser.newPage();
        if (!('page' in page)) Object.defineProperty(page, 'page', { value: page, configurable: true });
        if (!('browser' in page)) Object.defineProperty(page, 'browser', { value: browser, configurable: true });
        try {
          return await callback(page);
        } finally {
          await page.close();
        }
      },
      check(reqId, name, ok, details) {
        checks.push({ reqId, name, ok: Boolean(ok), details });
      },
    });
  } catch (err) {
    error = String(err);
  } finally {
    try {
      const summary = { passed: checks.filter(check => check.ok).length,
        failed: checks.filter(check => !check.ok).length, error };
      const payload = JSON.stringify({ ...summary, checks }, null, 2);
      const arc = join(root, '.arc');
      await mkdir(arc, { recursive: true });
      await writeFile(join(arc, 'oracle-probe-report.json'), payload);
      await mkdir(join(root, 'scripts'), { recursive: true });
      await writeFile(join(root, 'scripts', 'oracle-probe-report.json'), payload);
      console.log(JSON.stringify({
        ...summary,
        failedChecks: checks.filter(check => !check.ok),
        checks: checks.slice(0, 40),
      }, null, 2));
    } finally {
      try {
        await browser?.close();
      } finally {
        if (server) {
          if (server.exitCode === null && server.signalCode === null) server.kill('SIGKILL');
          await closed;
        }
        if (directory) await rm(directory, { recursive: true, force: true });
      }
    }
    process.exitCode = 0;
  }
}
"""
