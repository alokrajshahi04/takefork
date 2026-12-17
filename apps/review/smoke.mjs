// End-to-end, deliberately offline. The only inputs are the shipped staged sample
// and a second copy imported as a new manual recording. Never use a user's project.
import assert from 'node:assert/strict'
import { spawn, execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { once } from 'node:events'
import { copyFile, mkdir, mkdtemp, readFile, rm } from 'node:fs/promises'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from 'playwright'

const fixture = resolve('../../examples/sample/source.mp4')
const hash = async (path) =>
  createHash('sha256')
    .update(await readFile(path))
    .digest('hex')
const original = await hash(fixture)
const portProbe = createServer()
portProbe.listen(0, '127.0.0.1')
await once(portProbe, 'listening')
const { port } = portProbe.address()
portProbe.close()
await once(portProbe, 'close')
const base = 'http://127.0.0.1:' + port
const temp = await mkdtemp(join(tmpdir(), 'takefork-review-'))
const env = { ...process.env, TAKEFORK_HOME: join(temp, 'home') }
delete env.GEMINI_API_KEY
delete env.GOOGLE_API_KEY
const service = spawn(
  env.TAKEFORK_PYTHON || 'takefork',
  [...(env.TAKEFORK_PYTHON ? ['-m', 'takefork'] : []), 'review', '--no-browser', '--port', String(port)],
  { stdio: 'inherit', env }
)
let startupError
service.on('error', (err) => {
  startupError = err
})
const canary = 'test-only-not-a-provider-credential'
const errors = []
let browser, page
try {
  for (let i = 0; i < 150; i++) {
    if (startupError) throw startupError
    if (service.exitCode !== null) throw new Error('TakeFork stopped before the review opened.')
    if (
      await fetch(base, { redirect: 'error' }).then(
        (r) => r.ok,
        () => false
      )
    )
      break
    if (i === 149) throw new Error('Review service did not start in 15s.')
    await delay(100)
  }
  browser = await chromium.launch({ executablePath: env.TAKEFORK_BROWSER, env })
  page = await browser.newPage({ viewport: { width: 1440, height: 960 }, acceptDownloads: true })
  page.setDefaultTimeout(12000)
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('response', (res) => {
    if (res.status() >= 400) errors.push(res.status() + ' ' + new URL(res.url()).pathname)
  })
  page.on('console', (msg) => {
    if (msg.text().includes(canary)) errors.push('Secret appeared in console')
  })
  await page.route('**/*', (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const data = request.postDataBuffer()
    if (
      url.origin !== base ||
      url.pathname.endsWith('/jobs') ||
      request.url().includes(canary) ||
      JSON.stringify(request.headers()).includes(canary) ||
      data?.includes(canary)
    ) {
      errors.push('Unexpected network or analysis request')
      return route.abort()
    }
    return route.continue()
  })
  const btn = (name) => page.getByRole('button', { name, exact: true })
  const click = (name) => btn(name).click()
  const checkbox = (name) => page.getByRole('checkbox', { name })
  const fill = (id, val) => page.locator('#' + id).fill(String(val))
  const text = (value, timeout = 12000) =>
    page.getByText(value, { exact: true }).first().waitFor({ timeout })
  const closeDialog = () => page.locator('dialog').waitFor({ state: 'hidden' })
  async function layout(width, height) {
    await page.setViewportSize({ width, height })
    await page.evaluate(() => document.fonts.ready)
    assert(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      'Content overflow at ' + width
    )
  }
  async function clocks(expected) {
    await page.waitForFunction((values) => {
      const videos = [...document.querySelectorAll('.player video')]
      return (
        videos.length === values.length &&
        videos.every(
          (v, i) =>
            v.readyState >= 2 &&
            !v.seeking &&
            v.paused &&
            v.muted &&
            Math.abs(v.currentTime - values[i]) < 0.03
        )
      )
    }, expected)
  }
  const change = async (button) => {
    const response = page.waitForResponse(
      (r) => r.request().method() === 'PATCH' && r.url().endsWith('/review')
    )
    await click(button)
    const result = await response
    assert(result.ok(), 'Failed to edit via ' + button)
    return result.json()
  }

  await page.goto(base)
  await btn('Explore a sample instead').waitFor()
  await layout(390, 844)
  await click('How your data is handled')
  await text('Silent clips')
  await page.keyboard.press('Escape')
  await closeDialog()
  await layout(1440, 960)
  const start = performance.now()
  await click('Explore a sample instead')
  await clocks([18])
  console.log('Ready to review: ' + Math.round(performance.now() - start) + ' ms')
  await click('Compare takes')
  await clocks([8, 26])
  await page.evaluate(() => {
    window.drift = []
    function frame() {
      const [a, b] = document.querySelectorAll('video')
      if (!a || !b) return
      if (!a.paused && !b.paused && !a.seeking && !b.seeking)
        window.drift.push(1000 * Math.abs(b.currentTime - a.currentTime - 18))
      requestAnimationFrame(frame)
    }
    requestAnimationFrame(frame)
  })
  await click('Replay both')
  await text('First observed difference')
  await clocks([10, 28])
  const drift = await page.evaluate(() => window.drift)
  const maxDrift = Math.max(...drift)
  console.log('Paired playback: ' + drift.length + ' samples, ' + maxDrift.toFixed(1) + ' ms max drift')
  assert(drift.length > 5 && maxDrift < 100)
  await text('+2.00s')
  for (const [w, h] of [
    [1280, 720],
    [768, 1024],
    [390, 844],
    [360, 780],
    [320, 670],
  ])
    await layout(w, h)
  await click('Flip sides')
  await clocks([28, 10])
  await click('Flip sides')
  await clocks([10, 28])
  await click('Use stills')
  await page.waitForFunction(
    () =>
      document.querySelectorAll('.player img').length === 2 &&
      [...document.querySelectorAll('.player img')].every((img) => img.naturalWidth > 0)
  )
  await click('Use video')
  await clocks([10, 28])
  await layout(1440, 960)
  await page.keyboard.press('Escape')
  await clocks([18])
  await page.keyboard.press('j')
  await clocks([10])
  await page.keyboard.press('k')
  await clocks([28])
  await page.keyboard.press('c')
  await clocks([8, 26])
  await page.keyboard.press('Shift+ArrowRight')
  await clocks([9, 27])
  await click('Jump to difference')
  await clocks([10, 28])
  await click('Open source')
  await clocks([10])
  await click('Take')
  await clocks([18])
  await page.locator('h1').click()
  await page.keyboard.press('Space')
  await page.waitForFunction(() => document.querySelector('video').currentTime > 18.1)
  await page.keyboard.press('Space')
  assert(await page.locator('video').evaluate((v) => v.paused))

  // Evidence is gated by actual preview playback and an explicit second consent.
  await click('Export')
  const approve = checkbox(/I previewed and approve/)
  const submit = btn('Export selected files')
  await checkbox(/Also bundle selected files/).check()
  await checkbox(/I reviewed these exact/).check()
  assert((await approve.isDisabled()) && (await submit.isDisabled()))
  await click('Preview evidence/attempt-a.mp4')
  assert(await approve.isDisabled())
  await click('Play preview')
  await approve.check()
  await click('Export selected files')
  await text('Your files are ready', 60000)
  if (env.TAKEFORK_PROOF_DIR) {
    await mkdir(env.TAKEFORK_PROOF_DIR, { recursive: true })
    await page.screenshot({ path: join(env.TAKEFORK_PROOF_DIR, 'takefork-zip-ready.png') })
  }
  const files = ['demo.mp4', 'evidence/attempt-a.mp4', 'report.md', 'manifest.json']
  for (const name of files) {
    const [download] = await Promise.all([
      page.waitForEvent('download'),
      page.getByRole('link', { name, exact: true }).click(),
    ])
    await download.saveAs(join(temp, name))
  }
  const [packet] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('link', { name: 'takefork-handoff.zip', exact: true }).click(),
  ])
  await packet.saveAs(join(temp, 'takefork-handoff.zip'))
  if (env.TAKEFORK_PROOF_DIR) {
    await copyFile(join(temp, 'takefork-handoff.zip'), join(env.TAKEFORK_PROOF_DIR, 'takefork-sample-handoff.zip'))
  }
  execFileSync(env.TAKEFORK_PYTHON || 'python', [
    '-c',
    'import pathlib,sys,zipfile; d=pathlib.Path(sys.argv[1]); expected={"demo.mp4","evidence/attempt-a.mp4","report.md","manifest.json"}; z=zipfile.ZipFile(d/"takefork-handoff.zip"); assert set(z.namelist())==expected; assert all(z.read(n)==(d/n).read_bytes() for n in expected)',
    temp,
  ])
  const manifest = JSON.parse(await readFile(join(temp, 'manifest.json'), 'utf8'))
  assert.equal(manifest.origin, 'sample_hand_labeled')
  assert.deepEqual(
    manifest.outputs.map((o) => o.range_ms),
    [
      [18000, 32000],
      [3000, 13000],
    ]
  )
  const report = await readFile(join(temp, 'report.md'), 'utf8')
  for (const [i, name] of files.slice(0, 2).entries()) {
    assert(report.includes('](' + name + ')'))
    const file = join(temp, name)
    const metadata = JSON.parse(
      execFileSync('ffprobe', ['-v', 'error', '-of', 'json', '-show_format', '-show_streams', file])
    )
    assert.deepEqual(
      metadata.streams.map((s) => s.codec_type),
      ['video']
    )
    assert(Math.abs(Number(metadata.format.duration) - [14, 10][i]) < 0.08)
    assert.equal(manifest.outputs[i].sha256, await hash(file))
    execFileSync('ffmpeg', ['-v', 'error', '-xerror', '-i', file, '-f', 'null', '-'])
  }
  await click('Done')
  console.log('Verified both silent MP4s, report links and manifest.')

  await click('Move submit marker')
  await fill('marker-position', 26.25)
  const moved = await change('Apply change')
  assert.equal(moved.attempts[1].anchor_ms, 26250)
  await closeDialog()
  assert.equal((await change('Undo')).attempts[1].anchor_ms, 26000)
  await page.keyboard.press('j')
  await clocks([10])
  await click('Merge adjacent')
  assert.equal((await change('Apply change')).attempts.length, 1)
  await closeDialog()
  assert.equal((await change('Undo')).attempts.length, 2)
  await click('Split')
  await fill('marker-position', 6)
  assert.equal((await change('Apply change')).attempts.length, 3)
  await closeDialog()
  await change('Undo')
  await click('Adjust in / out')
  await fill('trim-in', 1)
  assert.equal((await change('Apply change')).attempts[0].start_ms, 1000)
  await closeDialog()
  await change('Undo')
  await page.keyboard.press('c')
  await clocks([8, 26])
  assert.equal((await change('Unpair')).pair, null)
  await click('Choose pair')
  assert.equal((await change('Compare selected')).pair.left, 'a')
  await closeDialog()
  await clocks([8, 26])
  console.log('Undo, marker, split, merge, trim and manual pair verified.')

  // Re-import as real local file. Disclosure and masked-key input must remain offline.
  await click('TakeFork projects')
  await page.locator('input[type=file]').setInputFiles(fixture)
  await click('Optional analysis')
  await page.getByPlaceholder('Join the waitlist').fill('Join the waitlist')
  await page.getByPlaceholder('A confirmation says I joined.').fill('A welcome message')
  await fill('end-0', 14)
  await click('Add included range')
  await fill('start-1', 18)
  const options = page.getByText('Optional model-assisted plan', { exact: true })
  assert(!(await btn('Preview local plan').isVisible()))
  await options.click()
  const planRequest = page.waitForResponse((r) => r.url().endsWith('/plan'), { timeout: 60000 })
  await click('Preview local plan')
  const plan = await (await planRequest).json()
  assert(
    plan.frames.length > 6 && plan.frames.every((f) => f.timestamp_ms < 14000 || f.timestamp_ms >= 18000)
  )
  await text('Review what leaves your device.')
  await layout(390, 844)
  const inspect = page.locator('.frame-grid img')
  await page.waitForFunction(() =>
    [...document.querySelectorAll('.frame-grid img')].every((i) => i.naturalWidth > 0)
  )
  await inspect.first().click()
  await click('Next')
  await click('Close')
  await click('Next frames')
  await page.waitForFunction(() =>
    [...document.querySelectorAll('.frame-grid img')].every((i) => i.naturalWidth > 0)
  )
  await page.locator('input[type=password]').fill(canary)
  assert(await btn('Analyse with Gemini').isDisabled())
  assert(
    !(await page.evaluate(
      (k) => JSON.stringify(localStorage).includes(k) || JSON.stringify(sessionStorage).includes(k),
      canary
    ))
  )
  await click('← Edit selection')
  await options.click()
  const cap = page.getByLabel('Maximum requests, including retries')
  await cap.fill('0')
  await click('Preview local plan')
  await text('The maximum request count is 1 to 60.')
  const scoped = await change('Review without Gemini')
  assert.deepEqual(scoped.included, [
    [0, 14000],
    [18000, 36000],
  ])
  await btn('Mark a take manually').waitFor()
  await layout(390, 844)
  assert(await btn('Export').isDisabled())
  await click('Mark a take manually')
  await fill('trim-in', 3)
  await fill('trim-out', 13)
  await checkbox(/Include a submit marker/).check()
  await fill('marker-position', 8)
  const added = await change('Add take')
  await closeDialog()
  assert.equal(added.attempts[0].anchor_ms, 8000)
  const demo = await change('Use for demo')
  assert.deepEqual(demo.outputs[0].range_ms, [3000, 13000])
  await text('Your demo')
  await click('TakeFork projects')
  await page.getByRole('button', { name: new RegExp('^' + demo.title) }).click()
  await text('Your demo')
  await click('Export')
  assert(!(await checkbox(/Include my task/).isChecked()))
  await click('Close')
  await click('TakeFork projects')
  await click('Delete ' + demo.title)
  await click('Delete project')
  await btn('Delete ' + demo.title).waitFor({ state: 'detached' })
  assert.equal(await hash(fixture), original)
  assert.deepEqual(errors, [])
  console.log(
    'Manual import, disclosure, exclusions, edits, reopening and deletion verified. Zero analysis requests.'
  )
} catch (error) {
  if (page)
    console.error(
      (
        await page
          .locator('body')
          .innerText()
          .catch(() => '')
      )
        .replaceAll(canary, '[redacted]')
        .slice(-1100)
    )
  throw error
} finally {
  await browser?.close()
  if (service.pid && service.exitCode === null) {
    const exited = new Promise((resolve) => service.once('exit', resolve))
    service.kill('SIGTERM')
    const hardStop = setTimeout(() => service.kill('SIGKILL'), 4000)
    await exited
    clearTimeout(hardStop)
  }
  await rm(temp, { recursive: true, force: true, maxRetries: 3 })
}
