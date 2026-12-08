import { test, expect } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

function hasFfmpeg(): boolean {
  try {
    execFileSync('ffmpeg', ['-version'], { stdio: 'ignore' });
    return true;
  } catch {
    return false;
  }
}

test.describe('AI Video Director - Editor & Operations', () => {
  test('projects list page loads cleanly', async ({ page }) => {
    await page.goto('/projects');
    await expect(page).toHaveTitle(/AI Video Director|Projects/i);
    await expect(page.locator('body')).toBeVisible();
  });

  test('login and register auth pages render interactive forms without JS errors', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(err.message));

    const loginResp = await page.goto('/login');
    expect(loginResp?.status()).toBeLessThan(500);
    await expect(page.locator('input[type="email"], input[name="email"]').first()).toBeVisible();
    await expect(page.locator('input[type="password"]').first()).toBeVisible();
    await expect(page.locator('button[type="submit"]').first()).toBeVisible();

    const regResp = await page.goto('/register');
    expect(regResp?.status()).toBeLessThan(500);
    await expect(page.locator('input[type="email"], input[name="email"]').first()).toBeVisible();
    await expect(page.locator('input[type="password"]').first()).toBeVisible();

    expect(errors.filter((e) => !e.includes('hydration'))).toHaveLength(0);
  });

  test('home page redirects or loads without server error', async ({ page }) => {
    const response = await page.goto('/');
    expect(response?.status()).toBeLessThan(500);
  });

  test('unauthenticated admin operations route redirects cleanly to /login', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(err.message));

    const adminResp = await page.goto('/admin');
    expect(adminResp?.status()).toBeLessThan(500);
    await expect(page).toHaveURL(/\/login/, { timeout: 10_000 });

    expect(errors.filter((e) => !e.includes('hydration'))).toHaveLength(0);
  });

  test('authenticated full-stack editor journey (register -> login -> upload -> timeline -> NLCommandBar -> HistoryPanel -> AudioMixer -> ColorWheels -> Render)', async ({
    page,
  }) => {
    test.setTimeout(300_000);
    test.skip(!hasFfmpeg(), 'FFmpeg binary is required for full-stack media E2E');

    const pageErrors: string[] = [];
    const serverErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));
    page.on('response', (resp) => {
      if (resp.status() >= 500) {
        serverErrors.push(`${resp.status()} ${resp.url()}`);
      }
    });

    const suffix = `${Date.now()}`;
    const email = `e2e_${suffix}@example.com`;
    const password = 'E2EStrongPassword!123';

    // 1. Register user via real backend API UI
    await page.goto('/register');
    const regInputs = page.locator('form input');
    await regInputs.nth(0).fill(`E2E Director ${suffix}`);
    await regInputs.nth(1).fill(email);
    await regInputs.nth(2).fill(password);
    await page.getByRole('button', { name: /^Register$/i }).click();
    await expect(page).toHaveURL(/\/login/, { timeout: 15_000 });

    // 2. Login via UI (HttpOnly access_token + csrf_token cookies, nothing sensitive in localStorage)
    await page.locator('input[type="email"]').fill(email);
    await page.locator('input[type="password"]').fill(password);
    await page.getByRole('button', { name: /Sign in/i }).click();
    await expect(page).toHaveURL(/\/projects/, { timeout: 15_000 });

    const storedToken = await page.evaluate(() => window.localStorage.getItem('access_token'));
    expect(storedToken).toBeNull();
    const hasCsrf = await page.evaluate(() => document.cookie.includes('csrf_token='));
    expect(hasCsrf).toBeTruthy();

    // 3. Create project via UI modal
    await page.getByRole('button', { name: /New project/i }).first().click();
    await page.locator('#project-name').fill(`E2E Director Project ${suffix}`);
    await page.getByRole('dialog').getByRole('button', { name: /Create project/i }).click();
    await expect(page).toHaveURL(/\/projects\/[0-9a-f-]+/i, { timeout: 15_000 });

    const projectId = page.url().split('/projects/')[1].split(/[?#]/)[0];

    // 4. Generate real 1.5s MP4 (video + audio) and upload through UI file input
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ai-vd-e2e-'));
    const sampleMp4 = path.join(tmpDir, 'e2e_sample.mp4');
    execFileSync(
      'ffmpeg',
      [
        '-y',
        '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=12:d=1.5',
        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=16000:d=1.5',
        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
        '-c:a', 'aac', '-shortest',
        sampleMp4,
      ],
      { stdio: 'ignore' }
    );

    const fileInput = page.locator('input[type="file"]').first();
    await fileInput.setInputFiles(sampleMp4);
    await expect(page.getByText('e2e_sample.mp4')).toBeVisible({ timeout: 25_000 });

    // 5. Create canonical timeline referencing uploaded asset via authenticated cookie + CSRF fetch
    const timelineCreated = await page.evaluate(async (pid) => {
      const getCookie = (n: string) => {
        const m = document.cookie.split('; ').find((r) => r.startsWith(`${n}=`));
        return m ? decodeURIComponent(m.split('=').slice(1).join('=')) : '';
      };
      const csrf = getCookie('csrf_token');
      const mediaRes = await fetch(`http://localhost:8000/api/v1/projects/${pid}/media`, {
        credentials: 'include',
      });
      const mediaJson = await mediaRes.json();
      const asset = mediaJson.media_assets?.[0];
      if (!asset) throw new Error('Uploaded asset missing');

      const tlPayload = {
        version: 1,
        total_duration: 1.5,
        tracks: [
          {
            id: 'v1',
            name: 'Video 1',
            type: 'video',
            track_index: 0,
            clips: [],
          },
          {
            id: 'a1',
            name: 'Dialogue',
            type: 'audio',
            track_index: 1,
            volume: 1.0,
            clips: [],
          },
        ],
      };

      const res = await fetch(`http://localhost:8000/api/v1/projects/${pid}/timelines`, {
        method: 'POST',
        credentials: 'include',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrf,
        },
        body: JSON.stringify({ name: 'E2E Sequence', fps: 30 }),
      });
      if (!res.ok) throw new Error(`Create timeline failed: ${res.status}`);
      const created = await res.json();

      const patchRes = await fetch(`http://localhost:8000/api/v1/projects/${pid}/timelines/${created.id}`, {
        method: 'PATCH',
        credentials: 'include',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrf,
        },
        body: JSON.stringify({
          ...tlPayload,
          expected_version: created.version_number ?? 1,
        }),
      });
      if (!patchRes.ok) throw new Error(`Patch timeline failed: ${patchRes.status}`);

      const addVideoRes = await fetch(`http://localhost:8000/api/v1/projects/${pid}/timelines/${created.id}/clips`, {
        method: 'POST',
        credentials: 'include',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrf,
        },
        body: JSON.stringify({ media_id: asset.id, track_id: 'v1', timeline_start: 0, source_start: 0, duration: 1.5 }),
      });
      if (!addVideoRes.ok) throw new Error(`Add video clip failed: ${addVideoRes.status}`);
      const addedVideo = await addVideoRes.json();

      const addAudioRes = await fetch(`http://localhost:8000/api/v1/projects/${pid}/timelines/${created.id}/clips`, {
        method: 'POST',
        credentials: 'include',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrf,
        },
        body: JSON.stringify({ media_id: asset.id, track_id: 'a1', timeline_start: 0, source_start: 0, duration: 1.5 }),
      });
      if (!addAudioRes.ok) throw new Error(`Add audio clip failed: ${addAudioRes.status}`);

      return { id: created.id, videoClipId: addedVideo.clip.id };
    }, projectId);
    expect(timelineCreated.id).toBeTruthy();
    expect(timelineCreated.videoClipId).toBeTruthy();

    await page.getByRole('button', { name: /Refresh/i }).click();
    await expect(page.getByRole('button', { name: /Queue preview/i })).toBeEnabled({ timeout: 10_000 });
    await expect(page.locator('strong').filter({ hasText: /^2$/ }).first()).toBeVisible({ timeout: 10_000 });

    // 6. AudioMixer: read-only on mount (NO automatic PATCH) and displays real dB scale (+0.0 dB)
    let autoPatchOnMount = false;
    const patchListener = (req: any) => {
      if (req.method() === 'PATCH' && req.url().includes('/timelines/')) {
        autoPatchOnMount = true;
      }
    };
    page.on('request', patchListener);
    await page.getByRole('button', { name: /^Audio$/i }).click();
    await expect(page.getByRole('heading', { name: /Audio Track Mixer/i })).toBeVisible({ timeout: 10_000 });
    await expect(page.getByText(/\+0\.0 dB/).first()).toBeVisible({ timeout: 10_000 });
    expect(autoPatchOnMount).toBe(false);
    page.off('request', patchListener);

    // 7. ColorWheels: adjust wheel + apply grade hits real backend /color-wheels/full-grade
    await page.getByRole('button', { name: /^Color$/i }).click();
    await expect(page.getByText('Color Wheels')).toBeVisible({ timeout: 10_000 });
    await page.getByRole('slider', { name: 'Shadows (Lift) color wheel' }).click({ position: { x: 72, y: 38 } });
    await page.getByRole('button', { name: /Apply Grade/i }).click();
    await expect(page.getByText(/Filter:\s*(eq=|colorbalance=)/)).toBeVisible({ timeout: 10_000 });

    // 8. HistoryPanel: create snapshot and rename inline with backend reload verification
    await page.getByRole('button', { name: /^History$/i }).click();
    await expect(page.getByText('Project Versions')).toBeVisible({ timeout: 10_000 });
    await page.getByPlaceholder('Snapshot label (optional)...').fill('Initial E2E Cut');
    await page.getByRole('button', { name: /Save Snapshot/i }).click();
    await expect(page.getByText('Initial E2E Cut')).toBeVisible({ timeout: 10_000 });
    await page.getByText('Initial E2E Cut').click();
    const saveLabelBtn = page.locator('button[title="Save label"]');
    await expect(saveLabelBtn).toBeVisible({ timeout: 5_000 });
    const editBox = saveLabelBtn.locator('..').locator('input');
    await editBox.fill('Renamed E2E Cut');
    await saveLabelBtn.click();
    await expect(page.getByText('Renamed E2E Cut')).toBeVisible({ timeout: 10_000 });

    // 9. NLCommandBar: invalid command shows real error (no fake close); valid speed command applies real edit
    await page.getByRole('button', { name: /AI Command/i }).click();
    const nlInput = page.getByPlaceholder(/Try: 'Make first 20 seconds faster'/i);
    await nlInput.fill('blorp completely invalid directive xyz');
    await page.getByRole('button', { name: /^Run$/i }).click();
    await expect(page.getByText(/Could not map instruction/i)).toBeVisible({ timeout: 10_000 });

    await nlInput.fill(`Make clip ${timelineCreated.videoClipId} 2x faster`);
    await page.getByRole('button', { name: /^Run$/i }).click();
    await expect(page.getByText(/AI PROPOSED TIMELINE CHANGES/i)).toBeVisible({ timeout: 10_000 });
    await page.getByRole('button', { name: /Confirm Changes/i }).click();
    await expect(page.getByText(/AI PROPOSED TIMELINE CHANGES/i)).toBeHidden({ timeout: 15_000 });

    // 10. Render preview dispatch -> job completes with real FFmpeg output
    await page.getByRole('button', { name: /Queue preview/i }).click();
    await expect(page.locator('.director-job').getByText(/^Ready$/)).toBeVisible({ timeout: 90_000 });

    // 11. Authenticated /admin governance console loads real backend data without errors
    await page.goto('/admin');
    await expect(page.getByText('System Monitoring, Backups & Governance')).toBeVisible({ timeout: 10_000 });
    await expect(page.getByText('Hardware Encoders & Recovery')).toBeVisible();
    await expect(page.getByText('AI Structural Benchmark Suite')).toBeVisible();
    await expect(page.getByRole('button', { name: /Run Eval Suite/i })).toBeVisible();
    await expect(page.getByRole('button', { name: /Run Benchmark/i })).toBeVisible();

    expect(pageErrors.filter((e) => !e.includes('hydration'))).toHaveLength(0);
    expect(serverErrors).toHaveLength(0);
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });
});
