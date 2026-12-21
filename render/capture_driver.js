// connect2mp4 - deterministic frame capture driver, with dirty-frame dedup.
//
// Steps a virtual clock through [startMs, endMs) at `fps`, calling the
// player's `seek(t)` for every frame and screenshotting #stage. This is NOT
// real-time screen capture - every frame is rendered and screenshotted
// independently, so sync is frame-accurate regardless of how fast/slow the
// machine renders (see docs/ARCHITECTURE.md's validation and the
// "why deterministic stepping" rationale). Invoked once per capture job by
// render/capture.py, which also owns starting/stopping the HTTP server
// these URLs are served from (player.js can't fetch() over file://).
//
// Dirty-frame dedup (ported from the sibling project's render-only-on-change
// idea): a slide-driven class barely changes pixel-to-pixel between frames,
// yet the old driver wrote one PNG per tick - a 94-minute session at 10fps
// produced ~56,000 files of which >99% were byte-identical. Now every
// screenshot is hashed; a frame is only WRITTEN when the stage actually
// changed, and frames.json records how long each unique frame is held.
// Identical-bytes is a conservative test: false negatives (writing a
// duplicate) cost a little disk, never correctness.
//
// Usage (all args required, in this order):
//   node capture_driver.js <playerUrl> <sceneUrl> <assetsUrl> <outDir> <fps> <startMs> <endMs> [browserChannel]

const { chromium } = require('./node_modules/playwright');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

async function main() {
  const [, , playerUrl, sceneUrl, assetsUrl, outDir, fpsStr, startMsStr, endMsStr, channel] = process.argv;
  const fps = Number(fpsStr);
  const startMsArg = startMsStr === '' ? null : Number(startMsStr);
  const endMsArg = endMsStr === '' ? null : Number(endMsStr);

  const launchOpts = channel ? { channel } : {};
  console.log(JSON.stringify({ info: `launching Chromium (${channel ? 'channel=' + channel : 'bundled headless'})` }));
  const browser = await chromium.launch(launchOpts);
  console.log(JSON.stringify({ info: `browser ready (version=${browser.version()})` }));

  const page = await browser.newPage({ viewport: { width: 1920, height: 1200 } });
  const pageErrors = [];
  page.on('pageerror', e => pageErrors.push(e.message));
  page.on('console', m => { if (m.type() === 'error') pageErrors.push(m.text()); });

  await page.goto(playerUrl);
  await page.waitForFunction(() => !!window.player, { timeout: 20000 });

  const durationMs = await page.evaluate(
    async ([sUrl, aUrl]) => window.player.load(sUrl, aUrl),
    [sceneUrl, assetsUrl]
  );
  const stageSize = await page.evaluate(() => window.player.getStageSize());

  const startMs = startMsArg !== null ? startMsArg : 0;
  const endMs = endMsArg !== null ? endMsArg : durationMs;
  const stepMs = 1000 / fps;

  const frameTimes = [];
  for (let t = startMs; t <= endMs; t += stepMs) frameTimes.push(Math.round(t));
  if (frameTimes.length === 0) frameTimes.push(startMs);

  console.log(JSON.stringify({
    info: `stage=${stageSize.width}x${stageSize.height}, window=[${startMs}..${endMs}]ms (session=${durationMs}ms), frames=${frameTimes.length} @ ${fps}fps (step=${stepMs.toFixed(1)}ms)`,
  }));

  const stageLocator = page.locator('#stage');
  // Unique frames written so far: {file, start_ms, end_ms, hash}. end_ms of
  // the last entry grows while consecutive screenshots stay identical.
  const uniqueFrames = [];
  let lastReport = Date.now();
  let written = 0;
  for (let i = 0; i < frameTimes.length; i++) {
    await page.evaluate(async (ms) => { await window.player.seek(ms); }, frameTimes[i]);
    const buf = await stageLocator.screenshot({ type: 'png' });
    const hash = crypto.createHash('sha1').update(buf).digest('hex');
    const last = uniqueFrames[uniqueFrames.length - 1];
    if (last && last.hash === hash) {
      last.end_ms = frameTimes[i];  // same picture: extend the previous frame
    } else {
      const framePath = path.join(outDir, `frame_${String(uniqueFrames.length).padStart(6, '0')}.png`);
      fs.writeFileSync(framePath, buf);
      written++;
      uniqueFrames.push({ file: path.basename(framePath), start_ms: frameTimes[i], end_ms: frameTimes[i], hash });
    }

    if (Date.now() - lastReport > 2000 || i === frameTimes.length - 1) {
      console.log(JSON.stringify({
        progress: true, frame: i + 1, total: frameTimes.length, t_ms: frameTimes[i],
        unique: uniqueFrames.length,
      }));
      lastReport = Date.now();
    }
  }

  // The final tick holds its last frame for one step (matches the old
  // N-frames-at-fps total duration exactly).
  if (uniqueFrames.length) {
    uniqueFrames[uniqueFrames.length - 1].end_ms = frameTimes[frameTimes.length - 1] + stepMs;
  }

  const framesManifest = {
    fps, start_ms: startMs, end_ms: endMs, step_ms: stepMs,
    total_frames: frameTimes.length,
    unique_frames: uniqueFrames.length,
    frames: uniqueFrames.map(({ hash, ...f }) => f),
  };
  fs.writeFileSync(path.join(outDir, 'frames.json'), JSON.stringify(framesManifest, null, 2));

  await browser.close();

  console.log('SUMMARY:' + JSON.stringify({
    frame_count: frameTimes.length,
    unique_frames: uniqueFrames.length,
    files_written: written,
    fps,
    start_ms: startMs,
    end_ms: endMs,
    duration_ms: durationMs,
    stage_width: stageSize.width,
    stage_height: stageSize.height,
    page_errors: pageErrors,
  }));
}

main().catch(e => {
  console.log('SUMMARY:' + JSON.stringify({ fatal_error: e.message + '\n' + e.stack }));
  process.exit(1);
});
