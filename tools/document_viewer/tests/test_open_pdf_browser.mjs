// Native chooser and OS-drop regression with synthetic PDFs and a real isolated
// loopback backend. Never attaches to the live reader or imports user documents.
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const root=path.resolve(fileURLToPath(new URL('..',import.meta.url))),temporary=await fs.mkdtemp(path.join(os.tmpdir(),'pdf-opening-test-'));
const script=`
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from server import create_server
from pypdf import PdfWriter
root=Path(sys.argv[2])
for name,count in [('first.pdf',2),('second.pdf',3)]:
 writer=PdfWriter()
 for _ in range(count):writer.add_blank_page(width=500,height=300)
 with (root/name).open('wb') as stream:writer.write(stream)
(root/'welcome.txt').write_text('Open a PDF or drop one here.')
(root/'catalog.json').write_text(json.dumps({'version':1,'default_document':'welcome','documents':[{'id':'welcome','title':'Welcome','path':'welcome.txt'}]}))
server=create_server(root=root,catalog_path=root/'catalog.json',pdfjs_dir=Path(sys.argv[1])/'vendor/pdfjs',port=0,pdf_only=True)
print(json.dumps({'port':server.server_port}),flush=True)
server.serve_forever()
`;
const child=spawn(process.env.PDF_IMPORT_TEST_PYTHON||'python3',['-u','-c',script,root,temporary],{stdio:['ignore','pipe','pipe']});
let stderr='',browser;child.stderr.on('data',chunk=>stderr+=chunk);
try {
  const port=await new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>reject(Error('Backend did not start: '+stderr)),15000),lines=createInterface({input:child.stdout});
    lines.once('line',line=>{clearTimeout(timer);resolve(JSON.parse(line).port);lines.close();});
    child.once('exit',code=>{clearTimeout(timer);reject(Error(`Backend exited (${code}): ${stderr}`));});
  });
  const first=await fs.readFile(path.join(temporary,'first.pdf')),second=await fs.readFile(path.join(temporary,'second.pdf'));
  const base=`http://127.0.0.1:${port}`,errors=[];let imports=0;
  browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_EXECUTABLE_PATH?{executablePath:process.env.PLAYWRIGHT_EXECUTABLE_PATH}:{})});
  const page=await browser.newPage({viewport:{width:1100,height:850}});
  page.on('pageerror',error=>errors.push(error.message));page.on('request',request=>{if(request.url().endsWith('/api/open-pdf'))imports++;});
  await page.goto(base);await page.locator('#text-view').waitFor({state:'visible'});
  const health=await page.evaluate(async()=>await(await fetch('/health')).json());
  const brand=`PageLock ${health.version}`;
  assert.equal(brand,'PageLock 1.0.0');
  assert.equal(await page.locator('header strong').textContent(),brand);
  assert.equal(await page.title(),`Welcome · ${brand}`);
  const choose=async file=>{const chooser=page.waitForEvent('filechooser');await page.locator('#open-pdf').click();await(await chooser).setFiles(file);};
  const ready=async(title,pages)=>{await page.waitForFunction(({title,pages})=>document.querySelector('#documents option:checked')?.textContent===title&&document.querySelector('#total').textContent===`/ ${pages}`&&!document.querySelector('#viewerContainer').hidden,{title,pages});};
  const list=()=>page.evaluate(async()=>await(await fetch('/api/documents')).json());
  await choose({name:'Документ.PDF',mimeType:'application/pdf',buffer:first});await ready('Документ',2);
  assert.equal(await page.title(),`Документ · ${brand}`);
  assert.equal((await list()).documents.length,2);assert.equal(imports,1);
  await page.locator('#present').click();await page.waitForFunction(()=>document.body.classList.contains('presenting'));
  const drop=async(name,buffer,type='application/pdf')=>page.evaluate(({name,bytes,type})=>{
    const transfer=new DataTransfer();transfer.items.add(new File([new Uint8Array(bytes)],name,{type}));
    document.dispatchEvent(new DragEvent('dragenter',{bubbles:true,cancelable:true,dataTransfer:transfer}));
    document.dispatchEvent(new DragEvent('dragover',{bubbles:true,cancelable:true,dataTransfer:transfer}));
    const visible=!document.getElementById('pdf-drop-overlay').hidden;
    const event=new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:transfer});document.dispatchEvent(event);
    return {visible,prevented:event.defaultPrevented,hidden:document.getElementById('pdf-drop-overlay').hidden};
  },{name,bytes:Array.from(buffer),type});
  const dropped=await drop('Second.pdf',second);assert.deepEqual(dropped,{visible:true,prevented:true,hidden:true});
  await ready('Second',3);assert.equal(await page.locator('body').evaluate(el=>el.classList.contains('presenting')),false);
  assert.equal(new URL(page.url()).origin,base);assert.equal((await list()).documents.length,3);
  await choose({name:'Renamed.pdf',mimeType:'application/pdf',buffer:first});await ready('Документ',2);
  assert.equal((await list()).documents.length,3,'Duplicate bytes reuse the existing PDF and view state');
  const before=page.url(),beforeImports=imports;
  await drop('notes.txt',Buffer.from('not PDF'),'text/plain');await page.waitForTimeout(100);
  assert.equal(page.url(),before);assert.equal(imports,beforeImports);await page.locator('#pdf-open-notice').waitFor({state:'visible'});
  assert.match(await page.locator('#pdf-open-notice').textContent(),/Only PDF/);
  await drop('broken.pdf',Buffer.from('%PDF-1.7\nnot complete'));
  await page.waitForFunction(()=>document.getElementById('pdf-open-notice').textContent.includes('complete PDF'));
  assert.equal(page.url(),before);await ready('Документ',2);
  const chooser=page.waitForEvent('filechooser');await page.keyboard.press('Control+o');await(await chooser).setFiles([]);
  await page.waitForTimeout(100);assert.equal(page.url(),before);
  await page.reload();await ready('Документ',2);
  await page.locator('#page').fill('2');await page.locator('#page').press('Tab');
  await page.waitForFunction(()=>document.getElementById('page').value==='2');
  await page.locator('#remove-document').click();await page.waitForFunction(()=>document.querySelectorAll('#documents option').length===2);
  await page.locator('#undo-remove').click();await ready('Документ',2);
  await page.waitForFunction(()=>document.getElementById('page').value==='2');
  for(const remaining of [2,1,0]){
    await page.locator('#remove-document').click();
    await page.waitForFunction(remaining=>remaining?document.querySelectorAll('#documents option').length===remaining:document.getElementById('documents').disabled,remaining);
  }
  await page.waitForFunction(()=>document.querySelectorAll('#viewer .page').length===0);
  assert.equal(await page.title(),brand);
  assert.equal(await page.locator('#download').isVisible(),false);assert.equal(await page.locator('#remove-document').isDisabled(),true);
  assert.equal((await list()).documents.length,0);await page.reload();
  await page.locator('#message').waitFor({state:'visible'});assert.match(await page.locator('#message').textContent(),/Open a PDF/);
  await choose({name:'Reopened.pdf',mimeType:'application/pdf',buffer:first});await ready('Reopened',2);
  const stored=(await fs.readdir(path.join(temporary,'private/pdfs'))).filter(name=>name.endsWith('.pdf'));
  assert.equal(stored.length,2);assert.ok(stored.every(name=>/^[a-f0-9]{64}\.pdf$/.test(name)));
  assert.deepEqual(await fs.readFile(path.join(temporary,'first.pdf')),first);assert.deepEqual(await fs.readFile(path.join(temporary,'second.pdf')),second);
  assert.deepEqual(errors,[]);
  console.log('PASS: chooser/drop, PDF-only errors, remove/Undo, remove-all/reload/reopen, resource cleanup, unchanged originals and retained import copies.');
}finally{
  await browser?.close();child.kill('SIGTERM');await new Promise(resolve=>child.exitCode!==null?resolve():child.once('exit',resolve));
  await fs.rm(temporary,{recursive:true,force:true});
}
