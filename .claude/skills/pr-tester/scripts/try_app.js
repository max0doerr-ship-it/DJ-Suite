// Runs a checkout of Setwing for real (all parts, Linux) and opens every tab in a browser.
// Usage: node try_app.js <checkout> <folder for pictures> [python]
// Exit 0: every tab came up without a page error. Uses its own empty home folder, and only ever
// stops the processes it started. Needs Playwright and scripts/setup.sh.
const { spawn } = require('child_process');
const fs = require('fs'), os = require('os'), path = require('path'), http = require('http');
const { chromium } = require('playwright');

const [checkout, out, python = path.join(os.homedir(), '.dj-suite-venv/bin/python')] = process.argv.slice(2);
if (!checkout || !out) { console.error('usage: node try_app.js <checkout> <pictures folder> [python]'); process.exit(2); }
const URL = 'http://127.0.0.1:8770/';
const TABS = { live: 'segue', sets: 'segue', fx: 'fxbox', cues: 'queset' };
const sleep = ms => new Promise(r => setTimeout(r, ms));

function get(url) {
  return new Promise(resolve => {
    const req = http.get(url, { timeout: 3000 }, res => {
      let body = ''; res.on('data', d => body += d); res.on('end', () => resolve(body));
    });
    req.on('error', () => resolve(null)); req.on('timeout', () => req.destroy());
  });
}

// Tools outlive the suite's server, so find ours by the marker they inherited.
function stopOurs(marker) {
  for (const pid of fs.readdirSync('/proc').filter(p => /^\d+$/.test(p))) {
    try {
      if (fs.readFileSync(`/proc/${pid}/environ`, 'latin1').includes(`DJSUITE_TRY=${marker}`)) process.kill(+pid, 'SIGKILL');
    } catch { /* gone already, or not ours */ }
  }
}

(async () => {
  for (const port of [8765, 8766, 8767, 8768, 8770])
    if (await get(`http://127.0.0.1:${port}/`) !== null) { console.error(`port ${port} is in use: stop that copy first`); process.exit(2); }
  fs.mkdirSync(out, { recursive: true });
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'dj-suite-try-'));
  const serverLog = path.join(out, 'server.log'), logFd = fs.openSync(serverLog, 'w');
  const problems = [];
  spawn(python, ['djsuite.py', '--no-window'], {
    cwd: path.resolve(checkout), stdio: ['ignore', logFd, logFd],
    env: { ...process.env, HOME: home, APPDATA: '', DJSUITE_TRY: home },
  }).on('error', e => problems.push(`couldn't start: ${e.message}`));
  let browser;
  try {
    let up = false;
    for (let i = 0; i < 60 && !up && !problems.length; i++) { await sleep(500); up = await get(URL + 'api/status') !== null; }
    if (!up) throw new Error(`the suite didn't answer within 30 s, see ${serverLog}`);
    browser = await chromium.launch();
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    page.on('pageerror', e => problems.push(`page error: ${e.message}`));
    page.on('console', m => { if (m.type() === 'error') problems.push(`console: ${m.text()} (${m.location().url})`); });
    await page.goto(URL);
    if (await page.waitForSelector('#rep', { timeout: 10000 }).catch(() => null)) {  // the crash report question covers the tabs
      await sleep(300); await page.screenshot({ path: path.join(out, 'question.png') });
      await page.click('#rep-no');
    }
    for (const [tab, tool] of Object.entries(TABS)) {
      await page.click(`.tab[data-tab="${tab}"]`);
      try {
        if (tab === 'fx' && await page.locator('html[data-fx="later"]').count()) {  // Setwing Beta
          await page.waitForSelector('#fx-later', { timeout: 5000 });
          console.log('ok   fx (coming later)');
          await sleep(800); await page.screenshot({ path: path.join(out, 'fx.png') });
          continue;
        }
        await page.waitForSelector(`#${tool}-frame.ready`, { timeout: 40000 });
        await sleep(2500);  // let the part's own page draw and ask its server once
        const frame = await (await page.$(`#${tool}-frame`)).contentFrame();
        const text = (await frame.locator('body').innerText()).trim();
        if (!text) problems.push(`${tab}: the page is empty`);
        else console.log(`ok   ${tab}`);
      } catch (e) { problems.push(`${tab}: didn't come up (${e.message.split('\n')[0]})`); }
      await page.screenshot({ path: path.join(out, `${tab}.png`) });
    }
  } catch (e) { problems.push(e.message); }
  finally {
    if (browser) await browser.close();
    stopOurs(home);
    fs.rmSync(home, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
  for (const p of new Set(problems)) console.log(`FAIL ${p}`);
  process.exit(problems.length ? 1 : 0);
})();
