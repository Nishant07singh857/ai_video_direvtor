import { test, expect, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

/**
 * Runtime panel sweep: one authenticated editor session (same journey shape as
 * editor.spec.ts) that actually clicks open every major inspector / bin /
 * modal panel and asserts it renders its honest empty/disabled state with no
 * JS page errors, plus the J/K/L shuttle and the Gen CC failure message
 * (forced via route interception). Soft assertions per panel so one broken
 * panel does not hide the state of the rest; page errors are a hard failure.
 */

function hasBinary(name: string): boolean {
  try {
    execFileSync(name, ['-version'], { stdio: 'ignore' });
    return true;
  } catch {
    return false;
  }
}

function apiBaseFor(pageUrl: string): string {
  const configured = process.env.E2E_API_BASE_URL ?? process.env.NEXT_PUBLIC_API_URL;
  if (configured) return configured.replace(/\/$/, '');
  const { hostname } = new URL(pageUrl);
  return `http://${hostname}:8000/api/v1`;
}

/** Register -> login -> create project -> upload sample -> canonical timeline. */
async function setupEditor(page: Page): Promise<{ projectId: string; tmpDir: string }> {
  const suffix = `${Date.now()}`;
  const email = `e2e_panels_${suffix}@example.com`;
  const password = 'E2EStrongPassword!123';

  await page.goto('/register');
  const regInputs = page.locator('form input');
  await regInputs.nth(0).fill(`E2E Panels ${suffix}`);
  await regInputs.nth(1).fill(email);
  await regInputs.nth(2).fill(password);
  await page.getByRole('button', { name: /^Register$/i }).click();
  await expect(page).toHaveURL(/\/login/, { timeout: 15_000 });

  await page.locator('input[type="email"]').fill(email);
  await page.locator('input[type="password"]').fill(password);
  await page.getByRole('button', { name: /Sign in/i }).click();
  await expect(page).toHaveURL(/\/projects/, { timeout: 15_000 });

  await page.getByRole('button', { name: /New project/i }).first().click();
  await page.locator('#project-name').fill(`E2E Panels Project ${suffix}`);
  await page.getByRole('dialog').getByRole('button', { name: /Create project/i }).click();
  await expect(page).toHaveURL(/\/projects\/[0-9a-f-]+/i, { timeout: 15_000 });
  const projectId = page.url().split('/projects/')[1].split(/[?#]/)[0];

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ai-vd-panels-'));
  const sampleMp4 = path.join(tmpDir, 'panels_sample.mp4');
  execFileSync(
    'ffmpeg',
    [
      '-y',
      '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=12:d=4',
      '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=16000:d=4',
      '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
      '-c:a', 'aac', '-shortest',
      sampleMp4,
    ],
    { stdio: 'ignore' }
  );
  await page.locator('input[type="file"]').first().setInputFiles(sampleMp4);
  await expect(page.getByText('panels_sample.mp4')).toBeVisible({ timeout: 25_000 });

  await page.evaluate(async ({ pid, apiBase }) => {
    const getCookie = (n: string) => {
      const m = document.cookie.split('; ').find((r) => r.startsWith(`${n}=`));
      return m ? decodeURIComponent(m.split('=').slice(1).join('=')) : '';
    };
    const csrf = getCookie('csrf_token');
    const headers = { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf };
    const mediaRes = await fetch(`${apiBase}/projects/${pid}/media`, { credentials: 'include' });
    const asset = (await mediaRes.json()).media_assets?.[0];
    if (!asset) throw new Error('Uploaded asset missing');

    const res = await fetch(`${apiBase}/projects/${pid}/timelines`, {
      method: 'POST', credentials: 'include', headers,
      body: JSON.stringify({ name: 'Panels Sequence', fps: 30 }),
    });
    if (!res.ok) throw new Error(`Create timeline failed: ${res.status}`);
    const created = await res.json();

    const patchRes = await fetch(`${apiBase}/projects/${pid}/timelines/${created.id}`, {
      method: 'PATCH', credentials: 'include', headers,
      body: JSON.stringify({
        version: 1,
        total_duration: 1.5,
        expected_version: created.version_number ?? 1,
        tracks: [
          { id: 'v1', name: 'Video 1', type: 'video', track_index: 0, clips: [] },
          { id: 'a1', name: 'Dialogue', type: 'audio', track_index: 1, volume: 1.0, clips: [] },
        ],
      }),
    });
    if (!patchRes.ok) throw new Error(`Patch timeline failed: ${patchRes.status}`);

    for (const trackId of ['v1', 'a1']) {
      const addRes = await fetch(`${apiBase}/projects/${pid}/timelines/${created.id}/clips`, {
        method: 'POST', credentials: 'include', headers,
        body: JSON.stringify({ media_id: asset.id, track_id: trackId, timeline_start: 0, source_start: 0, duration: 1.5 }),
      });
      if (!addRes.ok) throw new Error(`Add clip (${trackId}) failed: ${addRes.status}`);
    }
  }, { pid: projectId, apiBase: apiBaseFor(page.url()) });

  await page.getByRole('button', { name: /Refresh/i }).click();
  await expect(page.getByRole('button', { name: /Queue preview/i })).toBeEnabled({ timeout: 10_000 });
  return { projectId, tmpDir };
}

type PanelCase = {
  /** Inspector tab label (exact). */
  tab: string;
  /** Text that only renders once the panel body mounts. */
  marker: RegExp;
  /** Extra honest empty/disabled-state check inside the inspector. */
  check?: (inspector: ReturnType<Page['locator']>) => Promise<void>;
};

const INSPECTOR_PANELS: PanelCase[] = [
  { tab: 'Video Banao', marker: /Kaisa video banana hai/i,
    check: async (i) => {
      await expect.soft(i.getByRole('button', { name: /^Video Banao$/i })).toBeDisabled();
      await expect.soft(i.getByLabel(/Kaisa video banana hai/i)).toBeVisible();
    } },
  { tab: 'Perception', marker: /Run perception/,
    check: async (i) => { await expect.soft(i.getByRole('heading', { name: /Perception/i })).toBeVisible(); } },
  { tab: 'Template', marker: /Template from video/,
    check: async (i) => { await expect.soft(i.getByRole('button', { name: /Extract template/i })).toBeDisabled(); } },
  { tab: 'Screenplay', marker: /Parse & Import Fountain Script/,
    check: async (i) => { await expect.soft(i.getByRole('button', { name: /Parse & Import/i })).toBeDisabled(); } },
  { tab: 'Smart Cut', marker: /No Cuts Analyzed|No Cuts Found|Apply All Cuts/ },
  { tab: 'Chapters', marker: /Auto-Chapters/,
    check: async (i) => { await expect.soft(i.getByText(/No chapters yet/i)).toBeVisible({ timeout: 10_000 }); } },
  { tab: 'Titles', marker: /Title Cards/,
    check: async (i) => { await expect.soft(i.getByPlaceholder(/Enter title text/i)).toBeVisible(); } },
  { tab: 'Motion', marker: /Motion Tracking/ },
  { tab: 'Dub', marker: /Voice Dubbing/ },
  { tab: 'Calendar', marker: /Content Calendar/,
    check: async (i) => { await expect.soft(i.getByText(/No calendar entries yet/i)).toBeVisible({ timeout: 10_000 }); } },
  { tab: 'Plugins', marker: /Plugin Manager/ },
  { tab: 'Thumbnail', marker: /Thumbnail Generator/ },
  { tab: 'Social', marker: /Social AI/ },
  { tab: 'B-Roll', marker: /B-Roll Suggester/,
    check: async (i) => { await expect.soft(i.getByPlaceholder(/Paste transcript or scene description/i)).toBeVisible(); } },
  { tab: 'AI Critic', marker: /No Critique Available|Overall Rating|Analysis Error/,
    check: async (i) => { await expect.soft(i.getByRole('button', { name: /Analyze Edit|Re-analyze/i })).toBeVisible({ timeout: 10_000 }); } },
  { tab: 'Memory', marker: /AI Memory/,
    check: async (i) => { await expect.soft(i.getByText(/No preferences saved yet/i)).toBeVisible({ timeout: 10_000 }); } },
  { tab: 'Errors', marker: /Error Learning/,
    check: async (i) => { await expect.soft(i.getByText(/all clear/i)).toBeVisible({ timeout: 10_000 }); } },
  { tab: 'Color', marker: /Lumetri Color/ },
  { tab: 'Transform', marker: /Position/ },
  { tab: 'Script', marker: /Script → Video/ },
  { tab: 'Speed', marker: /Speed Ramp/ },
  { tab: 'Effects', marker: /FX & Effects/ },
  { tab: 'Graphics', marker: /Motion Graphics/,
    check: async (i) => {
      await i.getByRole('button', { name: /^Captions$/i }).click();
      await expect.soft(i.getByRole('button', { name: /Attach Captions from Transcript/i })).toBeVisible({ timeout: 10_000 });
    } },
  { tab: 'Image', marker: /Ken Burns Animation/ },
  { tab: 'Billing', marker: /Billing & Usage/,
    check: async (i) => { await expect.soft(i.getByText(/^Plans$/).first()).toBeVisible({ timeout: 10_000 }); } },
  { tab: 'Batch', marker: /Batch Export/,
    check: async (i) => { await expect.soft(i.getByText(/YouTube 1080p/i).first()).toBeVisible({ timeout: 10_000 }); } },
  { tab: 'Review', marker: /^Comments$/,
    check: async (i) => { await expect.soft(i.getByText(/No comments yet/i)).toBeVisible({ timeout: 10_000 }); } },
  { tab: 'Transcript', marker: /Transcript Editor/,
    check: async (i) => {
      await expect.soft(i.getByText(/No transcript available/i)).toBeVisible({ timeout: 10_000 });
      await expect.soft(i.getByRole('button', { name: /Select Fillers/i })).toBeDisabled();
    } },
];

test.describe('AI Video Director - Inspector panels, shuttle, Gen CC', () => {
  test('every major panel runtime-opens with honest state, J/K/L shuttle works, Gen CC failure is surfaced', async ({ page }, testInfo) => {
    test.setTimeout(420_000);
    if (process.env.CI && (!hasBinary('ffmpeg') || !hasBinary('ffprobe'))) {
      throw new Error('ffmpeg and ffprobe are required for the E2E panel sweep in CI');
    }
    test.skip(!hasBinary('ffmpeg') || !hasBinary('ffprobe'), 'ffmpeg/ffprobe required for panel sweep E2E');

    const pageErrors: string[] = [];
    const serverErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));
    page.on('response', (resp) => {
      if (resp.status() >= 500) serverErrors.push(`${resp.status()} ${resp.url()}`);
    });

    const { tmpDir } = await setupEditor(page);
    const inspector = page.locator('.director-inspector');
    const binPanel = page.locator('aside').first();
    let panelsCovered = 0;

    // --- Bin-side panels: project bin + semantic search -------------------
    await test.step('panel: project bin (create bin runtime flow)', async () => {
      await binPanel.getByRole('button', { name: /^Bins$/ }).click();
      await expect.soft(binPanel.getByPlaceholder(/New bin name/i)).toBeVisible({ timeout: 10_000 });
      await expect.soft(binPanel.getByRole('button', { name: /^\+ Bin$/ })).toBeDisabled();
      await binPanel.getByPlaceholder(/New bin name/i).fill('E2E Bin');
      await expect.soft(binPanel.getByRole('button', { name: /^\+ Bin$/ })).toBeEnabled();
      await binPanel.getByRole('button', { name: /^\+ Bin$/ }).click();
      // Either the bin appears, or the panel shows an honest error (never a
      // silent no-op / unhandled rejection).
      await expect.soft(
        binPanel.getByText(/E2E Bin/).or(binPanel.getByRole('alert')).first()
      ).toBeVisible({ timeout: 10_000 });
      panelsCovered += 1;
    });

    await test.step('panel: semantic search', async () => {
      await binPanel.getByRole('button', { name: /^Search$/ }).click();
      await expect.soft(binPanel.getByText(/Semantic Search/).first()).toBeVisible({ timeout: 10_000 });
      const input = binPanel.getByPlaceholder(/Search shots/i);
      await expect.soft(input).toBeVisible();
      await input.fill('red car driving');
      // Debounced search settles into results, an empty state, or an error.
      await expect.soft(
        binPanel.getByText(/No matching video shots found|No dialogue matches found|% Match/i)
          .or(binPanel.locator('.bg-red-950\\/40, [class*="red-950"]').first())
          .first()
      ).toBeVisible({ timeout: 15_000 });
      await binPanel.getByRole('button', { name: /^All media$/ }).click();
      panelsCovered += 1;
    });

    // --- Inspector panels --------------------------------------------------
    for (const panel of INSPECTOR_PANELS) {
      await test.step(`panel: ${panel.tab}`, async () => {
        const tabButton = inspector.locator('.director-tabs').first().getByRole('button', { name: panel.tab, exact: true });
        await tabButton.click();
        await expect.soft(tabButton).toHaveAttribute('aria-pressed', 'true');
        await expect.soft(inspector.getByText(panel.marker).first()).toBeVisible({ timeout: 15_000 });
        if (panel.check) await panel.check(inspector);
        // Let mount-time fetches settle so a crash/rejection is attributed
        // to this panel in the page-error list before moving on.
        await page.waitForTimeout(250);
        panelsCovered += 1;
      });
    }

    // --- Collaboration bar (sequence header) -------------------------------
    await test.step('panel: collaboration', async () => {
      await expect.soft(page.getByText(/\d+ online/).first()).toBeVisible({ timeout: 10_000 });
      await page.getByRole('button', { name: /Team \(\d+\)/ }).click();
      await expect.soft(page.getByText(/Workspace Team & ACLs/)).toBeVisible({ timeout: 10_000 });
      await expect.soft(page.getByPlaceholder(/teammate@email\.com/i)).toBeVisible();
      await page.getByRole('button', { name: /^✕$/ }).click();
      await expect.soft(page.getByText(/Workspace Team & ACLs/)).toBeHidden({ timeout: 5_000 });
      panelsCovered += 1;
    });

    // --- Export interchange modal ------------------------------------------
    await test.step('panel: export interchange (EDL / XML)', async () => {
      await page.getByRole('button', { name: /^EDL \/ XML$/ }).click();
      const dialog = page.getByRole('dialog');
      await expect.soft(dialog.getByText(/Export Timeline Interchange/)).toBeVisible({ timeout: 10_000 });
      await dialog.locator('select').first().selectOption('edl');
      await dialog.getByRole('button', { name: /^Close$/i }).click();
      await expect.soft(page.getByText(/Export Timeline Interchange/)).toBeHidden({ timeout: 5_000 });
      panelsCovered += 1;
    });

    // --- J/K/L shuttle -------------------------------------------------------
    await test.step('J/K/L keyboard shuttle drives monitor + indicator', async () => {
      await page.getByRole('button', { name: /^Source$/ }).click();
      const video = page.locator('video').first();
      await expect(video).toBeVisible({ timeout: 15_000 });
      // Move focus off any input/button so keydown reaches the timeline.
      await page.locator('.director-sequence').click({ position: { x: 5, y: 5 } });
      await page.keyboard.press('l');
      await expect(page.getByText(/J\/K\/L: 1x/)).toBeVisible({ timeout: 5_000 });
      await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.paused)).toBe(false);
      await page.keyboard.press('l');
      await expect(page.getByText(/J\/K\/L: 2x/)).toBeVisible({ timeout: 5_000 });
      await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.playbackRate)).toBe(2);
      await page.keyboard.press('k');
      await expect(page.getByText(/J\/K\/L: Paused/)).toBeVisible({ timeout: 5_000 });
      await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.paused)).toBe(true);
      await page.keyboard.press('j');
      await expect(page.getByText(/J\/K\/L: -1x/)).toBeVisible({ timeout: 5_000 });
      await page.keyboard.press('j');
      await expect(page.getByText(/J\/K\/L: -2x/)).toBeVisible({ timeout: 5_000 });
      await page.keyboard.press('k');
      await expect(page.getByText(/J\/K\/L: Paused/)).toBeVisible({ timeout: 5_000 });
    });

    // --- Gen CC failure message (forced 503 via route interception) --------
    await test.step('Gen CC failure surfaces the backend error, button recovers', async () => {
      await page.route('**/analysis/generate-subtitles/**', async (route) => {
        await route.fulfill({
          status: 503,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'Transcription unavailable (E2E forced failure)' }),
        });
      });
      const genCc = page.getByRole('button', { name: /Gen CC/i });
      await expect(genCc).toBeVisible({ timeout: 10_000 });
      await genCc.click();
      await expect(page.getByRole('alert').filter({ hasText: /Transcription unavailable \(E2E forced failure\)/ }))
        .toBeVisible({ timeout: 10_000 });
      // Busy state clears: the button is usable again, not stuck spinning.
      await expect(genCc).toBeEnabled({ timeout: 10_000 });
      await page.unroute('**/analysis/generate-subtitles/**');
    });

    testInfo.annotations.push({ type: 'panels-covered', description: String(panelsCovered) });
    if (serverErrors.length > 0) {
      // Panel endpoints returning 5xx are backend state, surfaced here rather
      // than masked; JS crashes below are the hard frontend failure.
      testInfo.annotations.push({ type: 'server-5xx', description: serverErrors.join('\n') });
      console.warn(`Panel sweep saw ${serverErrors.length} 5xx response(s):\n${serverErrors.join('\n')}`);
    }
    expect(panelsCovered).toBe(32);
    expect(
      pageErrors.filter((e) => !e.includes('hydration')),
      `JS page errors during panel sweep:\n${pageErrors.join('\n')}`
    ).toHaveLength(0);
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });
});
