// Isolated first-run demo regression. Only bundled, reviewed example PDFs run scripts.
// DEMO_TEST_PYTHON=/path/to/python PLAYWRIGHT_MODULE=/path/to/playwright/index.mjs
// PDFJS_TEST_DIR=/path/to/pdfjs node tools/document_viewer/tests/test_demo_animation_browser.mjs
// Optional DEMO_TEST_OUTPUT saves curated example screenshots and a JSON report.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';

const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const root=path.resolve(fileURLToPath(new URL('..',import.meta.url)));
const temporary=await fs.mkdtemp(path.join(os.tmpdir(),'presenter-demo-test-'));
const output=process.env.DEMO_TEST_OUTPUT?path.resolve(process.env.DEMO_TEST_OUTPUT):null;
const runtime=path.resolve(process.env.PDFJS_TEST_DIR||path.join(root,'vendor/pdfjs'));
const script=String.raw`
import json,sys
from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[1]).parents[1]))
from tools.document_viewer.cli import initialize
from tools.document_viewer.server import create_server
root=Path(sys.argv[2])
catalog,base=initialize(root/'documents.json',root)
server=create_server(root=base,catalog_path=catalog,static_dir=Path(sys.argv[1]),pdfjs_dir=Path(sys.argv[3]),port=0,pdf_only=True)
print(json.dumps({'port':server.server_port}),flush=True)
server.serve_forever()
`;
const child=spawn(process.env.DEMO_TEST_PYTHON||process.env.PAGE_LOCK_TEST_PYTHON||'python3',
  ['-B','-u','-c',script,root,temporary,runtime],{stdio:['ignore','pipe','pipe']});
let stderr='',browser;
child.stderr.on('data',data=>{stderr=(stderr+data).slice(-20000);});
const report={checks:[],errors:[],consoleErrors:[],playback:[]};
const check=message=>{report.checks.push(message);console.log('PASS: '+message);};
const hash=data=>createHash('sha256').update(data).digest('hex');
try {
  const originals=new Map();
  for(const name of ['demo-slides.pdf','sample-document.pdf'])originals.set(name,await fs.readFile(path.join(root,'examples',name)));
  const port=await new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>reject(Error('Backend did not start: '+stderr)),20000),lines=createInterface({input:child.stdout});
    lines.once('line',line=>{clearTimeout(timer);try{resolve(JSON.parse(line).port);}catch(error){reject(error);}lines.close();});
    child.once('exit',code=>{clearTimeout(timer);reject(Error(`Backend exited (${code}): ${stderr}`));});
  });
  browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_EXECUTABLE_PATH?{executablePath:process.env.PLAYWRIGHT_EXECUTABLE_PATH}:{})});
  const page=await browser.newPage({viewport:{width:1200,height:850},deviceScaleFactor:1});page.setDefaultTimeout(15000);
  page.on('pageerror',error=>report.errors.push(error.message));
  page.on('console',message=>{if(message.type()==='error')report.consoleErrors.push(message.text());});
  const base=`http://127.0.0.1:${port}`;
  const ready=number=>page.waitForFunction(number=>document.getElementById('documents').value==='demo-slides'&&
    document.getElementById('total').textContent==='/ 8'&&document.getElementById('page').value===String(number)&&
    !document.getElementById('viewerContainer').hidden&&document.querySelector(`.page[data-page-number="${number}"] canvas`),number);
  const lock=number=>page.locator(`.page[data-page-number="${number}"] .page-lock`);
  const lockState=(number,locked)=>page.waitForFunction(({number,locked})=>{
    const button=document.querySelector(`.page[data-page-number="${number}"] .page-lock`);
    return button&&!button.disabled&&button.getAttribute('aria-pressed')===String(locked);
  },{number,locked});
  await page.goto(base);await ready(1);await lockState(1,false);
  const catalog=await page.evaluate(async()=>await(await fetch('/api/documents')).json());
  assert.equal(catalog.documents.find(document=>document.id==='demo-slides').pdf_scripting,true);
  assert.equal(catalog.documents.find(document=>document.id==='sample-document').pdf_scripting,false);
  check('Fresh catalog trusts only the packaged demo and starts on its first slide');

  assert.equal(await page.locator('#laser-settings').isVisible(),false);
  assert.equal(await page.locator('#laser-duration').inputValue(),'1');
  const laserButton=await page.locator('#laser').boundingBox();
  await page.mouse.move(laserButton.x+laserButton.width/2,laserButton.y+laserButton.height/2);
  await page.mouse.down();await page.waitForTimeout(650);await page.mouse.up();
  await page.locator('#laser-settings').waitFor({state:'visible'});
  assert.equal(await page.locator('#laser').getAttribute('aria-pressed'),'false');
  await page.mouse.click(10,830);await page.locator('#laser-settings').waitFor({state:'hidden'});
  check('Trail defaults to one second and stays hidden until a long press on Laser');

  await page.locator('#laser').click();
  const box=await page.locator('.page[data-page-number="1"]').boundingBox();
  const x=box.x+box.width*.25,y=box.y+box.height*.35,dx=Math.min(160,box.width*.3),dy=Math.min(110,box.height*.3);
  const pixels=points=>page.locator('#laser-canvas').evaluate((canvas,points)=>{
    const box=canvas.getBoundingClientRect(),ratio=canvas.width/box.width,context=canvas.getContext('2d');
    return points.map(([x,y])=>context.getImageData(Math.round((x-box.left)*ratio)-3,Math.round((y-box.top)*ratio)-3,7,7).data.some((value,index)=>index%4===3&&value>30));
  },points);
  await page.mouse.click(x,y);await page.waitForTimeout(40);
  assert.deepEqual(await pixels([[x,y],[x+40,y+40]]),[true,false]);
  check('A single mouse click leaves a visible laser dot');
  await page.locator('#laser').click();await page.locator('#laser').click();
  await page.mouse.click(x,y);await page.waitForTimeout(75);await page.mouse.move(x+3,y+2);
  await page.mouse.down();await page.mouse.move(x+dx,y+dy,{steps:10});await page.waitForTimeout(40);
  assert.deepEqual(await pixels([[x+dx/2,y],[x+dx,y+dy/2],[x+dx/2,y+dy],[x+dx/2,y+dy/2]]),[true,true,true,false]);
  await page.mouse.up();assert.deepEqual(await pixels([[x+dx/2,y]]),[true]);
  check('Double-click, hold the second press and drag previews a rectangle with an empty center');
  if(output){await fs.mkdir(output,{recursive:true});await page.screenshot({path:path.join(output,'laser-rectangle.png')});}
  const buttonBox=await lock(1).boundingBox();await page.mouse.move(buttonBox.x+buttonBox.width/2,buttonBox.y+buttonBox.height/2);
  await lock(1).click();await lockState(1,true);assert.equal(await page.locator('#page').inputValue(),'1');
  await page.locator('#laser').click();await page.reload();await ready(1);await lockState(1,true);
  check('Page-lock click works through the laser and persists after reload without navigation');

  await page.locator('#bind').click();await page.keyboard.press('1');
  await page.waitForFunction(()=>document.getElementById('bind').dataset.binding==='1');
  await page.locator('#documents').selectOption('sample-document');
  await page.waitForFunction(()=>document.getElementById('documents').value==='sample-document'&&document.getElementById('total').textContent==='/ 2');
  await page.locator('#bind').click();await page.keyboard.press('2');
  await page.waitForFunction(()=>document.getElementById('bind').dataset.binding==='2');
  await page.keyboard.press('1');await ready(1);
  await page.keyboard.press('2');
  await page.waitForFunction(()=>document.getElementById('documents').value==='sample-document'&&document.getElementById('total').textContent==='/ 2');
  await page.keyboard.press('1');await ready(1);
  check('Bind assigns demo to 1 and reading sample to 2; both keys open the expected document');

  await page.locator('#page').fill('5');await page.locator('#page').press('Enter');await ready(5);
  const jumpId=await page.evaluate(async()=>{
    const document=await pdfjsLib.getDocument({data:new Uint8Array(await(await fetch('/document?doc=demo-slides')).arrayBuffer())}).promise;
    try{return (await(await document.getPage(5)).getAnnotations()).find(annotation=>annotation.subtype==='Link'&&annotation.dest)?.id;}
    finally{await document.destroy();}
  });
  assert.ok(jumpId,'Smart Back slide has a real internal PDF link');
  await page.locator(`.page[data-page-number="5"] [data-annotation-id="${jumpId}"] a`).click();await ready(8);
  await page.locator('#previous').click();await ready(7);
  await page.locator('#back').click();await ready(5);
  await page.locator('#back').click();await ready(8);
  check('Slide 5 links natively to 8; browsing to 7 preserves repeated Smart Back 5/8 swaps');

  await page.locator('.page[data-page-number="8"] .animation-control').first().waitFor({state:'attached'});
  const annotations=await page.evaluate(async()=>{
    const document=await pdfjsLib.getDocument({data:new Uint8Array(await(await fetch('/document?doc=demo-slides')).arrayBuffer())}).promise;
    try{return (await(await document.getPage(8)).getAnnotations()).map(({id,fieldName})=>({id,name:fieldName}));}
    finally{await document.destroy();}
  });
  const controller=annotations.find(({name})=>/^anm\d+$/.test(name));assert.ok(controller,'Animation controller is present');
  const family=controller.name.slice(3),frames=annotations.filter(({name})=>new RegExp(`^${family}\\.\\d+$`).test(name)).sort((a,b)=>Number(a.name.split('.')[1])-Number(b.name.split('.')[1]));
  assert.equal(frames.length,4,'The bundled example must have four genuine PDF appearance frames');
  const prefix='.page[data-page-number="8"]',widget=id=>page.locator(`${prefix} [data-annotation-id="${id}"]`);
  const id=name=>annotations.find(annotation=>annotation.name===`${family}.${name}`)?.id;
  await widget(frames[0].id).waitFor({state:'visible'});
  const visible=()=>page.evaluate(({prefix,ids})=>ids.filter(id=>{
    const node=document.querySelector(`${prefix} [data-annotation-id="${id}"]`);
    return node&&getComputedStyle(node).visibility==='visible'&&getComputedStyle(node).display!=='none';
  }),{prefix,ids:frames.map(frame=>frame.id)});
  const captureFrame=async()=>{
    const shown=await visible();assert.equal(shown.length,1);
    // The empty controller can be hidden. Crop the actual visible frame's box.
    const rect=await widget(shown[0]).boundingBox();assert.ok(rect,'Visible frame has a rendered rectangle');
    return page.screenshot({clip:rect});
  };
  const expectFrame=index=>page.waitForFunction(({prefix,ids,expected})=>{
    const shown=ids.filter(id=>{const node=document.querySelector(`${prefix} [data-annotation-id="${id}"]`);return node&&getComputedStyle(node).visibility==='visible'&&getComputedStyle(node).display!=='none';});
    return shown.length===1&&shown[0]===expected;
  },{prefix,ids:frames.map(frame=>frame.id),expected:frames[index].id});
  async function click(name){
    assert.ok(id(name),`Native ${name} control exists`);
    const target=widget(id(name)).locator('a');await target.waitFor({state:'visible'});await target.scrollIntoViewIfNeeded();
    const rect=await target.boundingBox();await page.mouse.move(rect.x+rect.width/2,rect.y+rect.height/2);await target.click();
  }
  await click('EndLeft');await expectFrame(0);await click('StepRight');await expectFrame(1);
  await click('StepLeft');await expectFrame(0);await click('StepLeft');await expectFrame(3);
  await click('StepRight');await expectFrame(0);await click('EndRight');await expectFrame(3);
  check('Native frame buttons step forward/backward, wrap and reach both endpoints');
  async function playback(mode,alreadyPlaying=false){
    if(!alreadyPlaying){await click('EndLeft');await expectFrame(0);await click('PlayPauseRight');}
    const seen=new Set(),pictures=new Set(),deadline=Date.now()+6500;
    while(Date.now()<deadline&&(seen.size<4||pictures.size<4)){
      const current=await visible();assert.equal(current.length,1);
      seen.add(current[0]);const picture=await captureFrame();pictures.add(hash(picture));
      if(output)await fs.writeFile(path.join(output,`${mode}-frame-${seen.size}-${pictures.size}.png`),picture);
      await page.waitForTimeout(100);
    }
    assert.equal(seen.size,4,`${mode}: playback reaches all four visible frames`);
    assert.ok(pictures.size>=4,`${mode}: the actual rendered frame changes in at least four ways`);
    await click('PlayPauseRight');await page.waitForTimeout(100);const paused=await visible(),still=await captureFrame();
    await page.waitForTimeout(700);assert.deepEqual(await visible(),paused,`${mode}: Pause stops frame advancement`);
    assert.equal(hash(await captureFrame()),hash(still),`${mode}: Pause freezes the actual picture`);
    report.playback.push({mode,visibleFrames:seen.size,distinctPictures:pictures.size});
    check(`${mode}: Play visibly cycles through four frames; Pause freezes the frame`);
  }
  await playback('reader');
  await click('EndLeft');await expectFrame(0);await click('PlayPauseRight');
  await page.locator('#present').click();await page.waitForFunction(()=>document.body.classList.contains('presenting'));
  assert.equal(await page.locator('.page-lock:visible').count(),0);
  await playback('present',true);await click('EndLeft');await expectFrame(0);await click('StepRight');await expectFrame(1);
  await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.body.classList.contains('presenting'));
  assert.equal(await page.locator('#page').inputValue(),'8');
  check('Entering Present keeps active playback running; native controls remain clickable');

  const imported=await page.evaluate(async bytes=>{
    const catalog=await(await fetch('/api/documents')).json();
    const response=await fetch('/api/open-pdf',{method:'POST',headers:{'Content-Type':'application/pdf','X-Document-Token':catalog.csrf_token,'X-PDF-Name':'Imported-demo.pdf'},body:new Uint8Array(bytes)});
    if(!response.ok)throw Error('Import failed: '+response.status);return response.json();
  },Array.from(originals.get('demo-slides.pdf')));
  assert.equal(imported.pdf_scripting,false,'An imported copy must not inherit the curated example trust');
  check('An imported copy of the demo still requires an explicit scripting opt-in');
  for(const [name,bytes] of originals)assert.deepEqual(await fs.readFile(path.join(root,'examples',name)),bytes);
  assert.deepEqual(report.errors,[]);assert.deepEqual(report.consoleErrors,[]);
  report.status='PASS';report.demoSha256=hash(originals.get('demo-slides.pdf'));
  check('Bundled PDF bytes stay unchanged and the browser reports no script errors');
  if(output)await fs.writeFile(path.join(output,'report.json'),JSON.stringify(report,null,2)+'\n');
} catch(error){
  if(output){await fs.mkdir(output,{recursive:true});await fs.writeFile(path.join(output,'failure.json'),JSON.stringify({...report,error:error.stack,serverLog:stderr},null,2)+'\n');}
  throw error;
} finally {
  await browser?.close();child.kill('SIGTERM');await new Promise(resolve=>child.exitCode!==null?resolve():child.once('exit',resolve));
  await fs.rm(temporary,{recursive:true,force:true});
}
