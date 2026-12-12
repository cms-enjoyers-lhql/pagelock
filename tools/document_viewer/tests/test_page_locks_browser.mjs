// Real isolated backend + headless Chromium; all PDFs/TeX/state are synthetic.
// PAGE_LOCK_TEST_PYTHON=/path/to/python PLAYWRIGHT_MODULE=/path/to/playwright/index.mjs
// node tools/document_viewer/tests/test_page_locks_browser.mjs
// Optional PAGE_LOCK_TEST_OUTPUT saves screenshots/report outside the source tree.
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';

const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const root=path.resolve(fileURLToPath(new URL('..',import.meta.url)));
const temporary=await fs.mkdtemp(path.join(os.tmpdir(),'page-locks-test-'));
const output=process.env.PAGE_LOCK_TEST_OUTPUT?path.resolve(process.env.PAGE_LOCK_TEST_OUTPUT):null;
const script=String.raw`
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
sys.path.insert(0,str(Path(sys.argv[1]).parents[1]))
from server import create_server
from slide_review import SlideReview,ReviewConfig,digest
from tools.document_viewer.tests.test_slide_review import COVER,NORMAL,BACKUP
from pypdf import PdfWriter
root=Path(sys.argv[2])
for name,title in [('ordinary.pdf','Synthetic ordinary'),('legacy.pdf','Synthetic presentation')]:
 writer=PdfWriter()
 for _ in range(3):writer.add_blank_page(width=500,height=300)
 writer.add_metadata({'/Title':title})
 with (root/name).open('wb') as stream:writer.write(stream)
 writer.close()
# Identical bytes under another path must have independent page decisions.
(root/'other.pdf').write_bytes((root/'ordinary.pdf').read_bytes())
(root/'assets').mkdir()
(root/'assets/a.pdf').write_bytes((root/'ordinary.pdf').read_bytes())
(root/'main.tex').write_text(COVER+'\n'+NORMAL)
(root/'backup.tex').write_text(BACKUP)
(root/'preamble.tex').write_text('% Synthetic shared style\n')
(root/'review.json').write_text(json.dumps({'frozen_slides':[2], 'unknown':{'preserved':True},
 'slides':{'2':{'approval':'Synthetic prior approval','frame_sha256':digest(NORMAL),
 'asset_sha256':{'a.pdf':digest((root/'assets/a.pdf').read_bytes())}}}}))
mapping={'state_file':'review.json','publication_file':'publication.json','main_source':'main.tex',
 'backup_source':'backup.tex','asset_root':'.','shared_files':['preamble.tex']}
review=SlideReview(ReviewConfig.from_mapping(mapping,root))
review.initialize(root/'legacy.pdf')
(root/'catalog.json').write_text(json.dumps({'version':1,'default_document':'ordinary','documents':[
 {'id':'ordinary','title':'Ordinary','path':'ordinary.pdf'},
 {'id':'other','title':'Other','path':'other.pdf'},
 {'id':'legacy','title':'Legacy presentation','path':'legacy.pdf','slide_review':mapping}]}))
server=create_server(root=root,catalog_path=root/'catalog.json',pdfjs_dir=Path(sys.argv[1])/'vendor/pdfjs',port=0)
print(json.dumps({'port':server.server_port}),flush=True)
server.serve_forever()
`;
const child=spawn(process.env.PAGE_LOCK_TEST_PYTHON||process.env.PDF_IMPORT_TEST_PYTHON||'python3',
  ['-B','-u','-c',script,root,temporary],{stdio:['ignore','pipe','pipe']});
let stderr='',browser,releaseRace;
child.stderr.on('data',chunk=>{stderr=(stderr+chunk).slice(-20000);});
const report={checks:[],errors:[],posts:[],geometry:[]};
const check=message=>{report.checks.push(message);console.log('PASS: '+message);};
try {
  const port=await new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>reject(Error('Isolated backend did not start: '+stderr)),20000);
    const lines=createInterface({input:child.stdout});
    lines.once('line',line=>{clearTimeout(timer);try{resolve(JSON.parse(line).port);}catch(error){reject(error);}lines.close();});
    child.once('exit',code=>{clearTimeout(timer);reject(Error(`Isolated backend exited (${code}): ${stderr}`));});
  });
  const originals=new Map();
  for(const name of ['ordinary.pdf','other.pdf','legacy.pdf'])originals.set(name,await fs.readFile(path.join(temporary,name)));
  assert.deepEqual(originals.get('ordinary.pdf'),originals.get('other.pdf'));
  const legacyInitial=JSON.parse(await fs.readFile(path.join(temporary,'review.json'),'utf8'));
  browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_EXECUTABLE_PATH?{executablePath:process.env.PLAYWRIGHT_EXECUTABLE_PATH}:{})});
  const page=await browser.newPage({viewport:{width:1100,height:850}});
  page.setDefaultTimeout(15000);
  page.on('pageerror',error=>report.errors.push(error.message));
  page.on('request',request=>{
    if(request.method()==='POST'&&new URL(request.url()).pathname==='/api/page-review')report.posts.push(request.postDataJSON());
  });
  const base=`http://127.0.0.1:${port}`;
  const button=number=>page.locator(`.page[data-page-number="${number}"] .page-lock[data-page-number="${number}"]`);
  async function ready(id){
    await page.waitForFunction(id=>document.getElementById('documents').value===id&&
      document.getElementById('total').textContent==='/ 3'&&!document.getElementById('viewerContainer').hidden&&
      document.querySelectorAll('#viewer .page').length===3,id);
  }
  async function zoom50(){
    await page.locator('#zoom-percent').fill('50');await page.locator('#zoom-percent').press('Enter');
    await page.waitForFunction(()=>Number(document.getElementById('zoom-percent').value)===50);
  }
  async function state(number,locked,id){
    await page.waitForFunction(({number,locked,id})=>{
      const node=document.querySelector(`.page[data-page-number="${number}"] .page-lock`);
      return node&&!node.disabled&&node.getAttribute('aria-pressed')===String(locked)&&(!id||node.dataset.documentId===id);
    },{number,locked,id});
  }
  async function select(id){await page.locator('#documents').selectOption(id);await ready(id);await zoom50();}
  async function batch(id,pages='1,2,3'){
    return page.evaluate(async({id,pages})=>{
      const meta=await(await fetch('/api/version?'+new URLSearchParams({doc:id}))).json();
      const response=await fetch('/api/page-review?'+new URLSearchParams({doc:id,revision:meta.revision,pages}));
      if(!response.ok)throw Error('Page status request failed: '+response.status);
      return {revision:meta.revision,...await response.json()};
    },{id,pages});
  }
  const row=(data,number)=>data.pages.find(item=>item.page===number);
  await page.goto(base);await ready('ordinary');await zoom50();
  await state(1,false,'ordinary');await state(2,false,'ordinary');await state(3,false,'ordinary');
  const geometry=await page.locator('#viewer .page').evaluateAll(nodes=>{
    const viewport=document.getElementById('viewerContainer').getBoundingClientRect();
    return nodes.map(node=>{const page=node.getBoundingClientRect(),lock=node.querySelector('.page-lock'),rect=lock.getBoundingClientRect(),css=getComputedStyle(lock);
      const color=css.backgroundColor.match(/[\d.]+/g)||[];
      return {page:Number(node.dataset.pageNumber),visible:rect.bottom>viewport.top&&rect.top<viewport.bottom,
        right:page.right-rect.right,top:rect.top-page.top,width:rect.width,height:rect.height,
        translucent:Number(css.opacity)<1||(color.length===4&&Number(color[3])<1)};});
  });
  assert.ok(geometry.filter(item=>item.visible).length>=2,'At least two page locks must be visible together at 50%');
  for(const item of geometry){assert.ok(item.right>=0&&item.right<=24);assert.ok(item.top>=0&&item.top<=24);assert.ok(item.width>=25&&item.height>=25);assert.equal(item.translucent,true);}
  report.geometry=geometry;check('Every page has its own translucent top-right control; multiple pages visible at 50%');
  let ordinary=await batch('ordinary','1,2');assert.equal(ordinary.mode,'page');assert.deepEqual(ordinary.pages.map(item=>item.page),[1,2]);
  await button(2).click();await state(2,true,'ordinary');
  ordinary=await batch('ordinary');assert.equal(row(ordinary,2).locked,true);assert.equal(row(ordinary,1).locked,false);assert.equal(row(ordinary,3).locked,false);
  assert.ok(report.posts.some(value=>value.doc==='ordinary'&&value.page===2&&value.locked===true&&Number.isInteger(value.expected_review_revision)));
  await page.reload();await ready('ordinary');await zoom50();await state(2,true,'ordinary');
  check('Ordinary page 2 locks through the UI and remains locked after reload');
  if(output){await fs.mkdir(output,{recursive:true});await page.screenshot({path:path.join(output,'page-locks.png')});}
  await page.locator('#laser').click();
  assert.equal(await page.locator('#laser').getAttribute('aria-pressed'),'true');
  // The laser opens its control hit-test hole on an actual pointer hover.
  // Locator click checks hit-testing before moving the mouse, unlike a user.
  const control=await button(1).boundingBox();await page.mouse.move(control.x+control.width/2,control.y+control.height/2);
  await button(1).click();await state(1,true,'ordinary');
  await button(1).click();await state(1,false,'ordinary');
  assert.equal(await page.locator('#documents').inputValue(),'ordinary');
  await page.locator('#laser').click();
  await button(2).evaluate(node=>node.remove());await state(2,true,'ordinary');
  assert.equal(await button(2).count(),1);
  check('Laser allows lock clicks; page DOM teardown reattaches one control with its saved state');
  await select('other');await state(2,false,'other');
  const other=await batch('other');assert.equal(row(other,2).locked,false);assert.equal(other.mode,'page');
  check('A different PDF path with byte-identical content has independent decisions');
  await select('ordinary');await state(2,true,'ordinary');await button(2).click();await state(2,false,'ordinary');
  await page.reload();await ready('ordinary');await zoom50();await state(2,false,'ordinary');
  await button(2).click();await state(2,true,'ordinary');
  check('Unlock persists after reload; page 2 can be locked again');
  await page.locator('#remove-document').click();
  await page.waitForFunction(()=>!Array.from(document.getElementById('documents').options).some(option=>option.value==='ordinary'));
  await page.locator('#undo-remove').click();await ready('ordinary');await zoom50();await state(2,true,'ordinary');
  await page.locator('#remove-document').click();
  await page.waitForFunction(()=>!Array.from(document.getElementById('documents').options).some(option=>option.value==='ordinary'));
  await page.locator('#add').click();await page.locator('#path').fill(path.join(temporary,'ordinary.pdf'));
  await page.locator('#title').fill('Ordinary reopened');await page.locator('#register-form button[type=submit]').click();
  await page.waitForFunction(()=>document.querySelector('#documents option:checked')?.textContent==='Ordinary reopened');
  const reopened=await page.locator('#documents').inputValue();assert.notEqual(reopened,'ordinary');
  await ready(reopened);await zoom50();await state(2,true,reopened);
  check('Remove/Undo and reopen of the same original path under a new ID retain decisions');
  await select('legacy');await state(2,true,'legacy');
  let legacy=await batch('legacy');assert.equal(legacy.mode,'slide');assert.equal(row(legacy,2).locked,true);
  let legacyDisk=JSON.parse(await fs.readFile(path.join(temporary,'review.json'),'utf8'));
  assert.equal(legacyDisk.review_revision,legacyInitial.review_revision,'Reading locks must not migrate/rewrite existing slide state');
  await button(2).click();await state(2,false,'legacy');
  legacyDisk=JSON.parse(await fs.readFile(path.join(temporary,'review.json'),'utf8'));assert.ok(!legacyDisk.frozen_slides.includes(2));
  assert.deepEqual(legacyDisk.unknown,{preserved:true});
  await button(2).click();await state(2,true,'legacy');
  legacyDisk=JSON.parse(await fs.readFile(path.join(temporary,'review.json'),'utf8'));assert.ok(legacyDisk.frozen_slides.includes(2));
  legacy=await batch('legacy');assert.equal(row(legacy,2).locked,true);assert.equal(legacy.mode,'slide');
  check('Legacy presentation uses its existing SlideReview locks and writes the same original state');
  await page.locator('#present').click();await page.waitForFunction(()=>document.body.classList.contains('presenting'));
  assert.equal(await page.locator('.page-lock:visible').count(),0);
  await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.body.classList.contains('presenting'));
  await zoom50();await state(2,true,'legacy');assert.equal(await button(2).isVisible(),true);
  check('Present hides every page lock and restores them on exit');
  // Hold a real status response while changing documents; aborted/late replies
  // must never put the departing document's locked state on the new PDF.
  await select('other');await state(2,false,'other');
  let held=false,entered;
  const started=new Promise(resolve=>entered=resolve),gate=new Promise(resolve=>releaseRace=resolve);
  await page.route('**/api/page-review?**',async route=>{
    if(!held&&new URL(route.request().url()).searchParams.get('doc')===reopened){
      held=true;entered();await gate;
    }
    try{await route.continue();}catch{} // A canceled old-document fetch is expected.
  });
  await page.locator('#documents').selectOption(reopened);
  let raceTimer;
  try{await Promise.race([started,new Promise((_,reject)=>{raceTimer=setTimeout(()=>reject(Error('No page-lock request to delay')),10000);})]);}
  finally{clearTimeout(raceTimer);}
  await select('other');await state(2,false,'other');releaseRace();
  await page.waitForTimeout(150);await page.unroute('**/api/page-review?**');await state(2,false,'other');
  for(const id of [reopened,'legacy','other',reopened]){
    await select(id);await state(2,id!=='other',id);
    await page.locator('#viewerContainer').evaluate(node=>{node.scrollTop=node.scrollHeight;});
    await state(3,false,id);await button(3).scrollIntoViewIfNeeded();assert.equal(await button(3).isVisible(),true);
    await page.locator('#zoom-percent').fill('80');await page.locator('#zoom-percent').press('Enter');await state(2,id!=='other',id);
    assert.equal(await page.locator('.page-lock').evaluateAll((nodes,id)=>nodes.every(node=>node.dataset.documentId===id),id),true);
  }
  check('Scroll/zoom and delayed status responses never attach stale document locks');
  assert.deepEqual(report.errors,[]);
  for(const [name,bytes] of originals)assert.deepEqual(await fs.readFile(path.join(temporary,name)),bytes);
  check('No pageerror and all original synthetic PDF bytes remain unchanged');
  report.status='PASS';
  if(output){await fs.mkdir(output,{recursive:true});await zoom50();await page.screenshot({path:path.join(output,'page-locks-after-reopen.png')});await fs.writeFile(path.join(output,'report.json'),JSON.stringify(report,null,2)+'\n');}
  console.log(`PASS: ${report.checks.length} isolated page-lock integration checks.`);
}catch(error){
  report.status='FAIL';report.failure=error.message;
  if(output){await fs.mkdir(output,{recursive:true});await fs.writeFile(path.join(output,'report.json'),JSON.stringify(report,null,2)+'\n');}
  throw error;
}finally{
  releaseRace?.();await browser?.close();child.kill('SIGTERM');
  await new Promise(resolve=>child.exitCode!==null?resolve():child.once('exit',resolve));
  await fs.rm(temporary,{recursive:true,force:true});
}
