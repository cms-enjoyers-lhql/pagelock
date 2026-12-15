// Isolated Smart Back integration: synthetic PDFs, temporary catalog and headless browser.
// SMART_NAVIGATION_TEST_PYTHON=/path/to/python PLAYWRIGHT_MODULE=/path/to/playwright/index.mjs
// PDFJS_TEST_DIR=/path/to/pdfjs node tools/document_viewer/tests/test_smart_navigation_browser.mjs
// SMART_NAVIGATION_TEST_OUTPUT writes private QA artifacts outside this repository.
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const root=path.resolve(fileURLToPath(new URL('..',import.meta.url)));
const temporary=await fs.mkdtemp(path.join(os.tmpdir(),'smart-navigation-test-'));
const output=process.env.SMART_NAVIGATION_TEST_OUTPUT?path.resolve(process.env.SMART_NAVIGATION_TEST_OUTPUT):null;
const script=String.raw`
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from server import create_server
from pypdf import PdfWriter
from pypdf.generic import ArrayObject,DecodedStreamObject,DictionaryObject,NameObject,NumberObject,TextStringObject
root=Path(sys.argv[2]);links={}
def numbers(values):return ArrayObject([NumberObject(value) for value in values])
for name,title,count in [('alpha.pdf','Alpha',120),('beta.pdf','Beta',6)]:
 writer=PdfWriter()
 font=writer._add_object(DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')}))
 resources=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):font})})
 for number in range(1,count+1):
  page=writer.add_blank_page(width=500,height=300)
  content=f'BT /F1 20 Tf 40 245 Td ({title} page {number}) Tj ET\n'
  if name=='alpha.pdf' and number==20:content+='q .88 .95 .93 rg 40 155 350 45 re f Q BT /F1 16 Tf 50 171 Td (Jump to page 100) Tj ET\n'
  if name=='alpha.pdf' and number==100:content+='q .88 .95 .93 rg 40 155 350 45 re f 40 75 350 40 re f Q BT /F1 16 Tf 50 171 Td (Named destination: page 80) Tj 0 -80 Td (Native GoBack action) Tj ET\n'
  stream=DecodedStreamObject();stream.set_data(content.encode())
  page[NameObject('/Contents')]=writer._add_object(stream);page[NameObject('/Resources')]=resources
 if name=='alpha.pdf':
  writer.add_named_destination('detail',79)
  def link(page_number,key,rect,destination=None,action=None):
   page=writer.pages[page_number-1]
   obj=DictionaryObject({NameObject('/Type'):NameObject('/Annot'),NameObject('/Subtype'):NameObject('/Link'),
    NameObject('/Rect'):numbers(rect),NameObject('/Border'):numbers([0,0,0]),NameObject('/Contents'):TextStringObject(key)})
   if destination is not None:obj[NameObject('/Dest')]=destination
   if action is not None:obj[NameObject('/A')]=action
   ref=writer._add_object(obj)
   if '/Annots' not in page:page[NameObject('/Annots')]=ArrayObject()
   page['/Annots'].append(ref);links[key]=f'{ref.idnum}R'
  link(20,'to100',[40,155,390,200],ArrayObject([writer.pages[99].indirect_reference,NameObject('/Fit')]))
  link(100,'to80',[40,155,390,200],TextStringObject('detail'))
  link(100,'goBack',[40,75,390,115],action=DictionaryObject({NameObject('/S'):NameObject('/Named'),NameObject('/N'):NameObject('/GoBack')}))
 writer.add_metadata({'/Title':title,'/Author':'Synthetic test'})
 with (root/name).open('wb') as stream:writer.write(stream)
 writer.close()
(root/'catalog.json').write_text(json.dumps({'version':1,'default_document':'alpha','documents':[
 {'id':'alpha','title':'Alpha','path':'alpha.pdf'},{'id':'beta','title':'Beta','path':'beta.pdf'}]}))
server=create_server(root=root,catalog_path=root/'catalog.json',pdfjs_dir=Path(sys.argv[3]),port=0)
print(json.dumps({'port':server.server_port,'links':links}),flush=True)
server.serve_forever()
`;
const child=spawn(process.env.SMART_NAVIGATION_TEST_PYTHON||process.env.DOCUMENT_BINDINGS_TEST_PYTHON||'python3',
  ['-B','-u','-c',script,root,temporary,path.resolve(process.env.PDFJS_TEST_DIR||path.join(root,'vendor/pdfjs'))],{stdio:['ignore','pipe','pipe']});
let stderr='',browser,page;
child.stderr.on('data',chunk=>{stderr=(stderr+chunk).slice(-20000);});
const report={checks:[],errors:[],views:[]};
const check=message=>{report.checks.push(message);console.log('PASS: '+message);};
try{
  const {port,links}=await new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>reject(Error('Backend startup timed out: '+stderr)),20000),lines=createInterface({input:child.stdout});
    lines.once('line',line=>{clearTimeout(timer);try{resolve(JSON.parse(line));}catch(error){reject(error);}lines.close();});
    child.once('error',error=>{clearTimeout(timer);reject(error);});
    child.once('exit',code=>{clearTimeout(timer);reject(Error(`Backend exited (${code}): ${stderr}`));});
  });
  const originals={alpha:await fs.readFile(path.join(temporary,'alpha.pdf')),beta:await fs.readFile(path.join(temporary,'beta.pdf'))};
  browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_EXECUTABLE_PATH?{executablePath:process.env.PLAYWRIGHT_EXECUTABLE_PATH}:{})});
  page=await browser.newPage({viewport:{width:1250,height:900}});page.setDefaultTimeout(15000);
  page.on('pageerror',error=>report.errors.push(error.message));
  let probe=0;
  async function ready(id,number=null){
    await page.waitForFunction(({id,number,probe})=>{
      const valid=document.getElementById('documents').value===id&&!document.getElementById('viewerContainer').hidden&&
        document.getElementById('total').textContent===`/ ${id==='alpha'?120:6}`&&
        (number===null||Number(document.getElementById('page').value)===number);
      if(!valid){window.smartNavigationReady=null;return false;}
      if(window.smartNavigationReady?.probe!==probe){window.smartNavigationReady={probe,since:performance.now()};return false;}
      return performance.now()-window.smartNavigationReady.since>=350;
    },{id,number,probe:++probe});
  }
  async function type(number,id='alpha',commit='Tab'){
    await page.locator('#page').fill(String(number));await page.locator('#page').press(commit);await ready(id,Number(number));
  }
  async function browse(number,id='alpha'){
    while(Number(await page.locator('#page').inputValue())!==number){
      const current=Number(await page.locator('#page').inputValue());
      await page.locator(current<number?'#next':'#previous').click();await ready(id,current+(current<number?1:-1));
    }
  }
  async function back(number,id='alpha'){
    assert.equal(await page.locator('#back').isEnabled(),true);await page.locator('#back').click();await ready(id,number);
    report.views.push({id,page:number,title:await page.locator('#back').getAttribute('title')});
  }
  async function clickLink(key,number){
    const link=page.locator(`[data-annotation-id="${links[key]}"] a`);
    await link.scrollIntoViewIfNeeded();await link.click();await ready('alpha',number);
  }
  async function select(id,number){await page.locator('#documents').selectOption(id);await ready(id,number);}
  await page.goto(`http://127.0.0.1:${port}`);await ready('alpha',1);
  const icon=await page.locator('#back').evaluate(node=>({text:node.textContent.trim(),classes:node.className,label:node.getAttribute('aria-label'),title:node.title,svg:!!node.querySelector('svg')}));
  assert.equal(icon.text,'');assert.ok(icon.classes.split(/\s+/).includes('icon-button'));assert.equal(icon.svg,true);
  assert.match(icon.label,/Smart Back/i);assert.match(icon.title,/Smart Back/i);report.icon=icon;
  await browse(3);assert.equal(await page.locator('#back').isDisabled(),true);
  await page.locator('#page').fill('');await page.locator('#page').press('Tab');
  assert.equal(await page.locator('#back').isDisabled(),true);
  check('Smart Back is icon-only and ordinary browsing/invalid input create no jump pair');

  await type(20);await clickLink('to100',100);await browse(104);
  await back(20);await back(100);await back(20);
  check('Native page20→100 link records a pair; browsing to104 preserves repeated20↔100 swaps');
  await type(70);await browse(72);await back(20);await back(70);
  check('A new typed jump replaces the pair; intervening next/previous navigation does not overwrite it');
  await type(71,'alpha','Enter');await back(70);
  await type(70);await page.locator('#page').fill('');await page.locator('#page').press('Tab');
  await back(71);await back(70);
  check('Adjacent-page jumps work; same-page and invalid submissions keep the existing pair');

  await type(20);await clickLink('to100',100);await clickLink('to80',80);
  await browse(82);await back(100);await back(80);await back(100);
  await clickLink('goBack',80);await back(100);
  check('Nested named destinations replace the pair and native GoBack uses the same Smart Back behavior');

  await page.locator('#zoom-percent').fill('125');await page.locator('#zoom-percent').press('Enter');
  await ready('alpha',100);await back(80);
  assert.equal(Number(await page.locator('#zoom-percent').inputValue()),125);
  await select('beta',1);assert.equal(await page.locator('#back').isDisabled(),true);
  await type(4,'beta');await browse(5,'beta');await back(1,'beta');await back(4,'beta');
  await select('alpha',80);await back(100);
  await page.reload();await ready('alpha',100);await back(80);
  await select('beta',4);await back(1,'beta');await select('alpha',80);await back(100);
  check('Each document keeps its own pair and saved view across switching/reload; Smart Back preserves zoom');

  await type(20);await page.locator('#present').click();await page.waitForFunction(()=>document.body.classList.contains('presenting'));
  // Presentation uses the laser layer: real pointer movement opens its native-link hit-test hole.
  const link=page.locator(`[data-annotation-id="${links.to100}"] a`);await link.waitFor({state:'visible'});
  const rect=await link.boundingBox();await page.mouse.move(rect.x+rect.width/2,rect.y+rect.height/2);
  await link.click();await ready('alpha',100);
  await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.body.classList.contains('presenting'));
  await ready('alpha',100);await back(20);await back(100);
  check('A real internal PDF link works in Present mode and its jump pair remains available after exit');
  assert.deepEqual(report.errors,[]);
  for(const id of ['alpha','beta'])assert.deepEqual(await fs.readFile(path.join(temporary,id+'.pdf')),originals[id]);
  check('No pageerror and neither original synthetic PDF is changed');
  report.status='PASS';
  if(output){await fs.mkdir(output,{recursive:true});await page.screenshot({path:path.join(output,'smart-back.png')});await fs.writeFile(path.join(output,'report.json'),JSON.stringify(report,null,2)+'\n');}
  console.log(`PASS: ${report.checks.length} isolated Smart Back integration checks.`);
}catch(error){
  report.status='FAIL';report.failure=error.message;
  if(output){await fs.mkdir(output,{recursive:true});if(page)await page.screenshot({path:path.join(output,'failure.png')}).catch(()=>{});await fs.writeFile(path.join(output,'report.json'),JSON.stringify(report,null,2)+'\n');}
  throw error;
}finally{
  await browser?.close();child.kill('SIGTERM');
  await new Promise(resolve=>child.exitCode!==null?resolve():child.once('exit',resolve));
  await fs.rm(temporary,{recursive:true,force:true});
}
