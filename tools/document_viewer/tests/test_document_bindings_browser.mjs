// Isolated real-backend regression. All PDFs, forms, catalogs and browser state
// are synthetic and temporary; this never attaches to an existing reader.
// DOCUMENT_BINDINGS_TEST_PYTHON=/path/to/python PLAYWRIGHT_MODULE=/path/to/playwright/index.mjs
// PDFJS_TEST_DIR=/path/to/pdfjs node tools/document_viewer/tests/test_document_bindings_browser.mjs
// Optional DOCUMENT_BINDINGS_TEST_OUTPUT saves a screenshot and report outside this repository.
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';

const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const root=path.resolve(fileURLToPath(new URL('..',import.meta.url)));
const temporary=await fs.mkdtemp(path.join(os.tmpdir(),'document-bindings-test-'));
const output=process.env.DOCUMENT_BINDINGS_TEST_OUTPUT?path.resolve(process.env.DOCUMENT_BINDINGS_TEST_OUTPUT):null;
const pdfjs=path.resolve(process.env.PDFJS_TEST_DIR||path.join(root,'vendor/pdfjs'));
const script=String.raw`
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from server import create_server
from pypdf import PdfWriter
from pypdf.generic import (ArrayObject,BooleanObject,DecodedStreamObject,DictionaryObject,
 NameObject,NumberObject,TextStringObject)
root=Path(sys.argv[2])
def numbers(values):return ArrayObject([NumberObject(value) for value in values])
for name,title,count in [('alpha.pdf','Alpha',2),('beta.pdf','Beta',3)]:
 writer=PdfWriter()
 for _ in range(count):writer.add_blank_page(width=500,height=300)
 writer.add_metadata({'/Title':title,'/Author':'Synthetic test','/Creator':'Synthetic test'})
 if name=='alpha.pdf':
  font=writer._add_object(DictionaryObject({NameObject('/Type'):NameObject('/Font'),
   NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')}))
  resources=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/Helv'):font})})
  form=DecodedStreamObject();form.set_data(b'q 1 1 1 rg 0 0 180 35 re f 0 .4 .4 RG 1 w .5 .5 179 34 re S Q')
  form.update({NameObject('/Subtype'):NameObject('/Form'),NameObject('/BBox'):numbers([0,0,180,35]),NameObject('/Resources'):resources})
  page=writer.pages[1]
  field=writer._add_object(DictionaryObject({NameObject('/Type'):NameObject('/Annot'),NameObject('/Subtype'):NameObject('/Widget'),
   NameObject('/FT'):NameObject('/Tx'),NameObject('/T'):TextStringObject('synthetic-field'),NameObject('/TU'):TextStringObject('Synthetic text input'),
   NameObject('/Rect'):numbers([40,40,220,75]),NameObject('/F'):NumberObject(4),NameObject('/Ff'):NumberObject(0),
   NameObject('/V'):TextStringObject(''),NameObject('/DA'):TextStringObject('/Helv 16 Tf 0 g'),
   NameObject('/P'):page.indirect_reference,NameObject('/AP'):DictionaryObject({NameObject('/N'):writer._add_object(form)})}))
  page[NameObject('/Annots')]=ArrayObject([field])
  writer.root_object[NameObject('/AcroForm')]=DictionaryObject({NameObject('/Fields'):ArrayObject([field]),NameObject('/DR'):resources,
   NameObject('/DA'):TextStringObject('/Helv 16 Tf 0 g'),NameObject('/NeedAppearances'):BooleanObject(False)})
 with (root/name).open('wb') as stream:writer.write(stream)
 writer.close()
(root/'catalog.json').write_text(json.dumps({'version':1,'default_document':'alpha','documents':[
 {'id':'alpha','title':'Alpha','path':'alpha.pdf'},{'id':'beta','title':'Beta','path':'beta.pdf'}]}))
server=create_server(root=root,catalog_path=root/'catalog.json',pdfjs_dir=Path(sys.argv[3]),port=0)
print(json.dumps({'port':server.server_port}),flush=True)
server.serve_forever()
`;
const child=spawn(process.env.DOCUMENT_BINDINGS_TEST_PYTHON||process.env.PAGE_LOCK_TEST_PYTHON||'python3',
  ['-B','-u','-c',script,root,temporary,pdfjs],{stdio:['ignore','pipe','pipe']});
let stderr='',browser,page;
child.stderr.on('data',chunk=>{stderr=(stderr+chunk).slice(-20000);});
const report={checks:[],errors:[],states:{},modifierEvents:[]};
const check=message=>{report.checks.push(message);console.log('PASS: '+message);};
const digest=bytes=>createHash('sha256').update(bytes).digest('hex');
try {
  const port=await new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>reject(Error('Isolated backend did not start: '+stderr)),20000);
    const lines=createInterface({input:child.stdout});
    lines.once('line',line=>{clearTimeout(timer);try{resolve(JSON.parse(line).port);}catch(error){reject(error);}lines.close();});
    child.once('exit',code=>{clearTimeout(timer);reject(Error(`Isolated backend exited (${code}): ${stderr}`));});
    child.once('error',error=>{clearTimeout(timer);reject(error);});
  });
  const originals={alpha:await fs.readFile(path.join(temporary,'alpha.pdf')),beta:await fs.readFile(path.join(temporary,'beta.pdf'))};
  browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_EXECUTABLE_PATH?{executablePath:process.env.PLAYWRIGHT_EXECUTABLE_PATH}:{})});
  page=await browser.newPage({viewport:{width:1250,height:900},acceptDownloads:true});
  page.setDefaultTimeout(15000);page.on('pageerror',error=>report.errors.push(error.message));
  const base=`http://127.0.0.1:${port}`;
  const selected=()=>page.locator('#documents').inputValue();
  let readyAttempt=0;
  async function ready(id,number=null,zoom=null){
    await page.waitForFunction(({id,number,zoom,attempt})=>{
      const stamp=JSON.stringify({id,number,zoom,attempt});
      const valid=document.getElementById('documents').value===id&&
        !document.getElementById('viewerContainer').hidden&&document.getElementById('total').textContent===`/ ${id==='alpha'?2:3}`&&
        (number===null||Number(document.getElementById('page').value)===number)&&
        (zoom===null||Number(document.getElementById('zoom-percent').value)===zoom);
      if(!valid){if(window.bindingStableView?.stamp===stamp)window.bindingStableView=null;return false;}
      if(window.bindingStableView?.stamp!==stamp){window.bindingStableView={stamp,since:performance.now()};return false;}
      return performance.now()-window.bindingStableView.since>=500;
    },{id,number,zoom,attempt:++readyAttempt});
  }
  async function leaveTyping(){await page.evaluate(()=>document.activeElement?.blur());}
  async function select(id){await page.locator('#documents').selectOption(id);await ready(id);await leaveTyping();}
  async function setView(number,zoom){
    await page.locator('#zoom-percent').fill(String(zoom));await page.locator('#zoom-percent').press('Enter');
    await page.locator('#page').fill(String(number));await page.locator('#page').press('Tab');await leaveTyping();
    await ready(await selected(),number,zoom);
  }
  async function press(key){await leaveTyping();await page.keyboard.press(key);}
  async function assign(key){
    await leaveTyping();await page.locator('#bind').click();
    await page.waitForFunction(()=>document.getElementById('bind').getAttribute('aria-pressed')==='true');
    await page.locator('#bind-notice').waitFor({state:'visible'});await page.keyboard.press(key);
    await page.waitForFunction(key=>document.getElementById('bind').getAttribute('aria-pressed')==='false'&&
      document.getElementById('bind').dataset.binding===key,key);
  }
  async function stay(id){await page.waitForTimeout(120);assert.equal(await selected(),id);}
  async function observe(){return page.evaluate(()=>{
    const container=document.getElementById('viewerContainer'),bounds=container.getBoundingClientRect();
    return {document:document.getElementById('documents').value,page:Number(document.getElementById('page').value),
      zoom:Number(document.getElementById('zoom-percent').value),innerWidth,innerHeight,
      fullscreen:!!document.fullscreenElement,presenting:document.body.classList.contains('presenting'),
      scrollTop:container.scrollTop,scrollHeight:container.scrollHeight,containerHeight:container.clientHeight,
      containerTop:bounds.top,activeElement:document.activeElement?.id,
      pages:[...document.querySelectorAll('#viewer .page')].map(node=>{const rect=node.getBoundingClientRect();return {page:Number(node.dataset.pageNumber),top:rect.top,bottom:rect.bottom,height:rect.height};})};
  });}
  async function deferFullscreenExit(){
    await page.evaluate(()=>{
      const original=document.exitFullscreen.bind(document);
      window.bindingExitCalls=0;
      document.exitFullscreen=()=>{window.bindingExitCalls++;return new Promise(resolve=>{
        window.releaseBindingExit=()=>{document.exitFullscreen=original;original().catch(()=>{}).then(resolve);};
      });};
    });
  }
  async function releaseFullscreenExit(){
    await page.evaluate(()=>window.releaseBindingExit?.());
    await page.waitForFunction(()=>!document.fullscreenElement&&!document.body.classList.contains('presenting'));
  }
  await page.goto(base);await ready('alpha');
  const layout=await page.evaluate(()=>{
    const download=document.getElementById('download'),bind=document.getElementById('bind');
    const style=node=>{const css=getComputedStyle(node);return ['backgroundColor','borderStyle','borderRadius','fontFamily','fontSize'].map(key=>css[key]);};
    return {downloadTag:download.tagName,bindTag:bind.tagName,adjacent:download.nextElementSibling===bind,downloadStyle:style(download),bindStyle:style(bind)};
  });
  assert.equal(layout.downloadTag,'BUTTON');assert.equal(layout.bindTag,'BUTTON');assert.equal(layout.adjacent,true);
  assert.deepEqual(layout.downloadStyle,layout.bindStyle);report.layout=layout;
  assert.equal(await page.locator('#zoom').count(),0,'The duplicate zoom menu is removed');
  await setView(1,100);
  await page.locator('#zoom-in').click();await ready('alpha',1,110);
  await page.locator('#zoom-out').click();await ready('alpha',1,100);
  assert.equal(await page.locator('#bind').getAttribute('data-binding'),'');
  await press('2');await stay('alpha');await select('beta');
  await press('1');await stay('beta');await press('2');await stay('beta');
  check('Download and Bind are matching adjacent buttons; no numeric bindings exist initially');

  await select('alpha');await setView(2,75);await assign('1');
  await select('beta');await setView(3,100);await assign('2');
  await press('1');await ready('alpha',2,75);await press('2');await ready('beta',3,100);
  report.states={alpha:{page:2,zoom:75},beta:{page:3,zoom:100}};
  await page.reload();await ready('beta',3,100);await press('1');await ready('alpha',2,75);
  await press('2');await ready('beta',3,100);
  assert.equal(await page.locator('#bind').getAttribute('data-binding'),'2');
  report.savedBindings=await page.evaluate(()=>JSON.parse(localStorage.getItem('presenter-document-bindings')));
  check('Manual 1/2 assignments switch documents, restore page/zoom, and survive reload');

  const downloadEvent=page.waitForEvent('download');await page.locator('#download').click();
  const download=await downloadEvent;assert.equal(await download.failure(),null);
  const downloaded=await fs.readFile(await download.path());assert.deepEqual(downloaded,originals.beta);
  report.download={sha256:digest(downloaded),bytes:downloaded.length};
  check('Download emits an actual browser download with byte-identical selected PDF contents');

  await press('1');await ready('alpha',2,75);
  await page.locator('#page').fill('');await page.locator('#page').press('2');await stay('alpha');
  await page.locator('#page').fill('2');await page.locator('#page').press('Tab');
  await page.locator('#documents').focus();await page.keyboard.press('2');await stay('alpha');
  await page.locator('#add').click();await page.locator('#path').press('2');await stay('alpha');
  assert.equal(await page.locator('#register').evaluate(node=>node.open),true);await page.locator('#cancel').click();
  await page.evaluate(()=>{
    const node=document.createElement('div');node.id='binding-editable';node.contentEditable='true';node.tabIndex=0;
    node.textContent='Synthetic editor';document.body.append(node);node.focus();
  });
  await page.keyboard.press('2');await stay('alpha');
  assert.match(await page.locator('#binding-editable').textContent(),/2/);await page.locator('#binding-editable').evaluate(node=>node.remove());
  await setView(2,75);
  const field=page.locator('.annotationLayer input[name="synthetic-field"]');
  await field.fill('');await field.press('2');await stay('alpha');assert.equal(await field.inputValue(),'2');
  await leaveTyping();
  check('Typing in number inputs, selects, dialogs, contenteditable and a real PDF form never switches documents');

  await press('2');await ready('beta',3,100);
  report.modifierEvents=await page.evaluate(()=>['ctrlKey','metaKey'].map(modifier=>{
    const event=new KeyboardEvent('keydown',{key:'1',code:'Digit1',[modifier]:true,bubbles:true,cancelable:true});
    const accepted=document.dispatchEvent(event);return {modifier,accepted,defaultPrevented:event.defaultPrevented};
  }));
  assert.ok(report.modifierEvents.every(event=>event.accepted&&!event.defaultPrevented));await stay('beta');
  check('Ctrl/Cmd+1 events remain unconsumed and do not switch documents');

  await page.locator('#bind').click();await page.keyboard.press('Escape');
  await page.waitForFunction(()=>document.getElementById('bind').getAttribute('aria-pressed')==='false');
  assert.equal(await page.locator('#bind').getAttribute('data-binding'),'2');
  await page.locator('#bind').click();await page.locator('#status').click();
  await page.waitForFunction(()=>document.getElementById('bind').getAttribute('aria-pressed')==='false');
  await page.locator('#bind').click();await page.evaluate(()=>window.dispatchEvent(new Event('blur')));
  await page.waitForFunction(()=>document.getElementById('bind').getAttribute('aria-pressed')==='false');
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  await press('1');await ready('alpha',2,75);
  await page.locator('#bind').click();await page.keyboard.press('Backspace');
  await page.waitForFunction(()=>document.getElementById('bind').dataset.binding===''&&document.getElementById('bind').getAttribute('aria-pressed')==='false');
  await select('beta');await press('1');await stay('beta');
  await select('alpha');await assign('1');
  check('Escape/outside click/window blur cancel capture; Backspace removes a binding without deleting its document');

  await select('beta');await assign('1');await select('alpha');
  assert.equal(await page.locator('#bind').getAttribute('data-binding'),'');
  await press('2');await stay('alpha');await press('1');await ready('beta',3,100);
  await select('alpha');await assign('1');await select('beta');await assign('2');
  check('Reassigning a key replaces its prior document and removes the current document\'s old key');

  await press('1');await ready('alpha',2,75);await page.locator('#remove-document').click();
  await page.waitForFunction(()=>!Array.from(document.getElementById('documents').options).some(option=>option.value==='alpha'));
  await page.locator('#undo-remove').click();await ready('alpha',2,75);
  assert.equal(await page.locator('#bind').getAttribute('data-binding'),'1');
  await press('2');await ready('beta',3,100);await press('1');await ready('alpha',2,75);
  check('Remove/Undo retains bindings and each document\'s saved view');

  await page.locator('#present').click();await page.waitForFunction(()=>document.body.classList.contains('presenting'));
  await page.keyboard.press('2');await ready('beta',3,100);
  await page.waitForFunction(()=>!document.body.classList.contains('presenting')&&!document.fullscreenElement);
  await page.waitForTimeout(400);report.normalPresentExit=await observe();await ready('beta',3,100);
  await press('1');await ready('alpha',2,75);
  check('A bound key exits Present, opens its document, and preserves both reading states');

  await page.locator('#present').click();await page.waitForFunction(()=>document.body.classList.contains('presenting'));
  await deferFullscreenExit();await page.keyboard.press('2');
  await page.waitForFunction(()=>window.bindingExitCalls===1);
  await page.keyboard.press('1');await releaseFullscreenExit();await ready('alpha',2,75);await stay('alpha');
  await page.waitForTimeout(400);report.currentDocumentExit=await observe();await ready('alpha',2,75);
  await press('2');await press('1');await press('2');await ready('beta',3,100);
  check('Rapid keys, including a current-document key during asynchronous Present exit, keep the latest intent');

  await page.locator('#present').click();await page.waitForFunction(()=>document.body.classList.contains('presenting'));
  await deferFullscreenExit();await page.keyboard.press('1');
  await page.waitForFunction(()=>window.bindingExitCalls===1);
  await page.evaluate(()=>window.dispatchEvent(new Event('blur')));
  await releaseFullscreenExit();await ready('beta',3,100);await stay('beta');
  report.beforeFocus=await observe();
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  await page.waitForTimeout(500);report.afterFocus=await observe();await ready('beta',3,100);
  check('Window blur invalidates an activation waiting for fullscreen exit');

  assert.deepEqual(report.errors,[]);
  assert.deepEqual(await fs.readFile(path.join(temporary,'alpha.pdf')),originals.alpha);
  assert.deepEqual(await fs.readFile(path.join(temporary,'beta.pdf')),originals.beta);
  check('No pageerror and both original PDF files remain unchanged');
  report.status='PASS';
  if(output){await fs.mkdir(output,{recursive:true});report.beforeScreenshot=await observe();await page.screenshot({path:path.join(output,'document-bindings.png')});await page.waitForTimeout(200);report.afterScreenshot=await observe();assert.equal(report.afterScreenshot.page,3);await fs.writeFile(path.join(output,'report.json'),JSON.stringify(report,null,2)+'\n');}
  console.log(`PASS: ${report.checks.length} isolated document-binding integration checks.`);
}catch(error){
  report.status='FAIL';report.failure=error.message;
  if(output){await fs.mkdir(output,{recursive:true});if(page)await page.screenshot({path:path.join(output,'failure.png')}).catch(()=>{});await fs.writeFile(path.join(output,'report.json'),JSON.stringify(report,null,2)+'\n');}
  throw error;
}finally{
  if(page)await page.evaluate(()=>window.releaseBindingExit?.()).catch(()=>{});
  await browser?.close();child.kill('SIGTERM');
  await new Promise(resolve=>child.exitCode!==null?resolve():child.once('exit',resolve));
  await fs.rm(temporary,{recursive:true,force:true});
}
