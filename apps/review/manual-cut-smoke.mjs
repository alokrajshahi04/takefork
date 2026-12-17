import assert from 'node:assert/strict'
import { spawn, execFileSync } from 'node:child_process'
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from 'playwright'

const port = Number(process.env.TAKEFORK_REAL_PORT || 18179), base = 'http://127.0.0.1:' + port
const temp = await mkdtemp(join(tmpdir(), 'real-cut-'))
const env = {...process.env, TAKEFORK_HOME: join(temp,'home')}
delete env.GEMINI_API_KEY
delete env.GOOGLE_API_KEY
const proof = resolve(process.env.TAKEFORK_PROOF_DIR || join(temp,'proof'))
await mkdir(proof, {recursive:true})
const recording = join(temp,'manual-signup-test.mp4')
// A new local input, not the bundled sample, synthetic and without personal data.
execFileSync('ffmpeg',['-v','error','-f','lavfi','-i','color=c=0x18222c:s=640x360:r=25:d=12',
  '-vf',"drawbox=x=95:y=55:w=450:h=250:color=0x273343:t=fill,drawtext=text='SIGNUP PROTOTYPE':fontcolor=white:fontsize=22:x=125:y=87,drawtext=text='Email address':fontcolor=white:fontsize=17:x=125:y=145,drawbox=x=125:y=180:w=390:h=45:color=0x34485d:t=fill,drawtext=text='user@example.test':fontcolor=white:fontsize=19:x=137:y=192,drawtext=text='Submit':fontcolor=white:fontsize=19:x=125:y=250:enable='lt(t,2)+between(t,6,8)',drawtext=text='Could not submit':fontcolor=salmon:fontsize=20:x=125:y=250:enable='between(t,2,6)',drawtext=text='You are on the list':fontcolor=lightgreen:fontsize=20:x=125:y=250:enable='gte(t,8)'",
  '-c:v','libx264','-pix_fmt','yuv420p','-movflags','+faststart','-y',recording])
const service = spawn(env.TAKEFORK_PYTHON || 'python', ['-m','takefork','review','--no-browser','--port',String(port)], {env,stdio:'inherit'})
let browser
try {
  for (let i=0;i<140;i++) {
    if (await fetch(base).then(r=>r.ok,()=>false)) break
    if (i===139 || service.exitCode!==null) throw new Error('TakeFork did not start')
    await delay(100)
  }
  browser = await chromium.launch({executablePath: env.TAKEFORK_BROWSER, args:['--disable-gpu','--renderer-process-limit=2']})
  for (const width of [1440,390]) {
    const page = await browser.newPage({viewport:{width,height:900},acceptDownloads:true})
    const failures = [], paths = []
    page.on('pageerror',e=>failures.push(e.message))
    await page.route('**/*',r=>{
      const u=new URL(r.request().url());paths.push(u.pathname)
      if(u.origin!==base||u.pathname.endsWith('/jobs')) {failures.push('Unexpected network request');return r.abort()}
      return r.continue()
    })
    const button = name => page.getByRole('button',{name, exact:typeof name==='string'})
    async function seek(ms) {
      await page.getByRole('slider',{name:'Source playhead'}).fill(String(ms))
      await page.waitForFunction(t => Math.abs(document.querySelector('video').currentTime-t)<.04,ms/1000)
    }
    async function update(label) {
      const reply=page.waitForResponse(r=>r.request().method()==='PATCH'&&r.url().endsWith('/review'))
      await button(label).click()
      const response=await reply
      assert(response.ok(),await response.text())
      return response.json()
    }
    await page.goto(base)
    await button('Open a recording').waitFor()
    await page.locator('input[type=file]').setInputFiles(recording)
    await page.getByRole('heading',{name:width===1440?'manual-signup-test':'manual-signup-test-2',exact:true}).waitFor()
    await page.getByRole('region',{name:'Mark a clip'}).waitFor()
    assert(!(await page.getByText('Optional model-assisted plan',{exact:true}).isVisible()))
    assert(await button('Export').isDisabled())
    await seek(400);await button(/Set in/).click()
    await seek(1800);await button(/Sync point/).click()
    await seek(4900);await button(/Set out/).click()
    const evidence=await update('Save evidence')
    assert.deepEqual(evidence.outputs[0].range_ms,[400,4900])
    await seek(6200);await button(/Set in/).click()
    await seek(7800);await button(/Sync point/).click()
    await seek(11000);await button(/Set out/).click()
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'layout overflow')
    await page.screenshot({path:join(proof,'takefork-cut-'+width+'.png'),fullPage:true})
    const demo=await update('Keep as demo')
    assert.deepEqual(demo.outputs.map(o=>o.range_ms),[[6200,11000],[400,4900]])
    await button('Choose pair').click()
    const compared=await update('Compare selected')
    assert.equal(compared.pair.offset_ms,null)  // no model-claimed first difference
    assert.equal(compared.attempts[1].anchor_ms - compared.attempts[0].anchor_ms,6000)
    await page.getByRole('region',{name:'Synchronised comparison'}).waitFor()
    await page.getByRole('slider',{name:'Shared offset'}).fill('2750')
    await page.waitForFunction(() => {
      const [a,b]=document.querySelectorAll('video');
      return a?.readyState>=2 && b?.readyState>=2 && !a.seeking && !b.seeking && Math.abs(b.currentTime-a.currentTime-6)<.08;
    })
    await page.screenshot({path:join(proof,'takefork-compare-'+width+'.png'),fullPage:true})
    await button('Export').click()
    const preview = page.getByRole('button',{name:/^Preview evidence\//})
    await preview.click()
    await button('Play preview').click()
    await page.getByRole('checkbox',{name:/I previewed and approve/}).check()
    await page.getByRole('checkbox',{name:/Also bundle selected files/}).check()
    await page.getByRole('checkbox',{name:/I reviewed these exact/}).check()
    await button('Export selected files').click()
    await page.getByText('Your files are ready',{exact:true}).waitFor({timeout:60000})
    // Read the same download targets from the real export dialog.
    // This also checks Content-Disposition without needing a desktop download folder.
    async function downloadFile(name, target) {
      const href=await page.getByRole('link',{name,exact:true}).getAttribute('href');
      const response=await page.request.get(new URL(href,base).href);
      assert(response.ok() && /attachment/i.test(response.headers()['content-disposition'] || ''));
      await writeFile(target,await response.body());
    }
    for (const [name, duration] of [['demo.mp4',4.8],[demo.outputs[1].file,4.5]]) {
      const target=join(proof,(name==='demo.mp4'?'demo':'evidence')+'-'+width+'.mp4')
      await downloadFile(name,target)
      const seconds=Number(execFileSync('ffprobe',['-v','error','-show_entries','format=duration','-of','csv=p=0',target]).toString())
      assert(Math.abs(seconds-duration)<.1)
    }
    const packet=join(temp,'handoff-'+width+'.zip')
    await downloadFile('takefork-handoff.zip',packet)
    const fresh=join(temp,'unpacked-'+width)
    const archive=execFileSync(process.env.TAKEFORK_PYTHON || 'python',['-c',`
import pathlib,zipfile,sys,hashlib,json
archive, dest, evidence = sys.argv[1:]
expected={"demo.mp4",evidence,"report.md","manifest.json"}
with zipfile.ZipFile(archive) as z:
 assert set(z.namelist())==expected, z.namelist()
 assert z.testzip() is None
 z.extractall(dest)
root=pathlib.Path(dest)
report=(root/"report.md").read_text()
manifest=json.loads((root/"manifest.json").read_text())
for item in manifest["outputs"]:
 name=item["file"]
 data=(root/name).read_bytes()
 assert hashlib.sha256(data).hexdigest()==item["sha256"]
 assert f"]({name})" in report
assert sorted(i["range_ms"] for i in manifest["outputs"])==[[400,4900],[6200,11000]]
print(json.dumps(sorted(expected)))
`,packet,fresh,demo.outputs[1].file],{encoding:'utf8'})
    assert(JSON.parse(archive).includes('report.md'))
    const exportedPlayer=await browser.newPage()
    for (const file of ['demo.mp4',demo.outputs[1].file]) {
      await exportedPlayer.goto('file://'+join(fresh,file))
      await exportedPlayer.waitForFunction(() => document.querySelector('video')?.readyState>=2)
      await exportedPlayer.locator('video').evaluate(v=>{v.muted=true;return v.play()})
      await exportedPlayer.waitForFunction(()=>document.querySelector('video').currentTime>.15)
    }
    await exportedPlayer.close()
    assert.deepEqual(failures,[])
    assert(!paths.some(p=>p.endsWith('/jobs')))
    console.log('Passed real import → manual cuts → synced compare → two exports at',width)
    await page.close()
  }
} finally {
  await browser?.close()
  service.kill('SIGTERM')
  await rm(temp,{recursive:true,force:true})
}
