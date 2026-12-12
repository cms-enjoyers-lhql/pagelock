// Repeated startup/navigation regression in an isolated profile, with explicit
// trusted PDF input. Never uses the running reader or changes source documents.
import assert from 'node:assert/strict';
import http from 'node:http';
import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {createFrameFixture} from './frame_fixture.mjs';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
if(!process.argv[2])throw Error('Usage: node test_presentation_browser.mjs TRUSTED_PDF [animation-page]');
const root=path.resolve(fileURLToPath(new URL('..',import.meta.url))),pdfPath=path.resolve(process.argv[2]);
const bytes=await fs.readFile(pdfPath),primaryPage=Number(process.argv[3]||10),cycles=Number(process.env.PRESENTATION_TEST_CYCLES||6);
const frameFixture=await createFrameFixture(pdfPath);
let animationPage=primaryPage;
const gif=Buffer.from('4749463839610100010080000000ff0000000021ff0b4e45545343415045322e30030100000021f904000a0000002c000000000100010000020244010021f904000a0000002c00000000010001000002024401003b','hex');
const documents=[{id:'pdf',title:'PDF lifecycle test',path:'qa.pdf',kind:'pdf',available:true,pdf_scripting:true,review_enabled:false},
  {id:'gif',title:'GIF decode test',path:'qa.gif',kind:'image',available:true,pdf_scripting:false,review_enabled:false}];
documents[0].animation_frames=!!frameFixture;
const probe=`globalThis.viewerTest={
  go(page){pdf.viewer.currentPageNumber=page;},
  annotations(){return pdf.viewer.getPageView(pdf.viewer.currentPageNumber-1).pdfPage.getAnnotations({intent:'display'});},
  state(){const v=pdf?.viewer,p=v?.getPageView(v.currentPageNumber-1);let bytes=0,count=0;for(const c of document.querySelectorAll('.annotationContent')){bytes+=c.width*c.height*4;count++;}return {active:presentation.active,busy,restoring,imagePending:!!previewImageLoad,loadedId,selectedId:selected?.id,page:v?.currentPageNumber,rendering:p?.renderingState,scripting:pdf?.scripts.ready,annotationVisible:!!p?.annotationLayer?.div&&!p.annotationLayer.div.hidden,canvases:count,canvasMiB:Math.round(bytes/1048576),maxHeartbeatGap:globalThis.maxHeartbeatGap||0};}
};let lastHeartbeat=performance.now();setInterval(()=>{const now=performance.now();globalThis.maxHeartbeatGap=Math.max(globalThis.maxHeartbeatGap||0,now-lastHeartbeat);lastHeartbeat=now;},50);
`;
let gifRequests=0,holdNextGif=false;
const server=http.createServer(async(req,res)=>{
  try {
    const url=new URL(req.url,'http://localhost');let body,type='application/json';
    const frameResponse=await frameFixture?.serve(url);
    if(frameResponse){body=frameResponse.body;type=frameResponse.type;}
    else if(url.pathname==='/test/hold-gif'){holdNextGif=true;body='{}';}
    else if(url.pathname==='/api/documents')body=JSON.stringify({documents,default_document:'pdf'});
    else if(url.pathname==='/api/version')body=JSON.stringify({revision:url.searchParams.get('doc')||'pdf',updated:1,document_version:1});
    else if(url.pathname==='/api/slide-review')body=JSON.stringify({enabled:false});
    else if(url.pathname==='/document'){
      const isGif=url.searchParams.get('doc')==='gif';body=isGif?gif:bytes;type=isGif?'image/gif':'application/pdf';if(isGif)gifRequests++;
      if(isGif&&holdNextGif){holdNextGif=false;res.writeHead(200,{'Content-Type':type});res.write(gif.subarray(0,15));return;}
    }else{
      let target=url.pathname==='/'?'index.html':url.pathname.slice(1);if(target.startsWith('pdfjs/'))target='vendor/'+target;
      const filename=path.resolve(root,target);if(!filename.startsWith(root+path.sep))throw Error();
      body=await fs.readFile(filename);type=target.endsWith('.mjs')?'text/javascript':target.endsWith('.css')?'text/css':target.endsWith('.html')?'text/html':'application/octet-stream';
      if(target==='app.mjs')body=body.toString().replace('await refresh();setInterval(refresh,1000);',probe+'await refresh();setInterval(refresh,1000);');
    }
    res.writeHead(200,{'Content-Type':type,'Cache-Control':'no-store'});res.end(body);
  }catch{res.writeHead(404);res.end();}
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
let browser;const report={cycles:[],errors:[],consoleErrors:[]};
try {
  browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_EXECUTABLE_PATH?{executablePath:process.env.PLAYWRIGHT_EXECUTABLE_PATH}:{})});
  const page=await browser.newPage({viewport:{width:960,height:700},deviceScaleFactor:1});
  page.on('pageerror',error=>report.errors.push(error.message));
  page.on('console',message=>{if(message.type()==='error')report.consoleErrors.push(message.text());});
  await page.goto(`http://127.0.0.1:${server.address().port}/?page=1`);
  const waitPage=async number=>{
    await page.waitForFunction(number=>{const s=viewerTest.state();return s.selectedId==='pdf'&&s.loadedId==='pdf'&&!s.busy&&!s.restoring&&s.page===number&&s.rendering===3;},number,{timeout:30000});
  };
  const expectPage=number=>page.waitForFunction(number=>document.getElementById('page').value===String(number),number,{timeout:3000});
  const scrollThree=async(direction,before,after)=>{
    await page.waitForTimeout(400);
    for(let signal=1;signal<=3;signal++){
      await page.mouse.wheel(0,direction);await page.waitForTimeout(40);
      await expectPage(signal<3?before:after);
    }
  };
  for(let cycle=0;cycle<cycles;cycle++){
    animationPage=cycle%2?Number(process.env.PRESENTATION_TEST_ALTERNATE_PAGE||primaryPage):primaryPage;
    if(cycle){await page.evaluate(()=>viewerTest.go(1));await waitPage(1);}
    const start=Date.now();await page.locator('#present').click();
    await page.waitForFunction(()=>document.body.classList.contains('presenting'));
    await expectPage(1);
    await page.mouse.move(400,300);await scrollThree(1,1,2);
    await scrollThree(-1,2,1);
    await page.evaluate(number=>viewerTest.go(number),animationPage);
    await waitPage(animationPage);
    await page.waitForFunction(()=>viewerTest.state().scripting&&viewerTest.state().annotationVisible,null,{timeout:30000});
    const annotations=await page.evaluate(()=>viewerTest.annotations());
    const controller=annotations.find(a=>/^anm\d+$/.test(a.fieldName));assert.ok(controller);
    const family=controller.fieldName.slice(3),prefix=`.page[data-page-number="${animationPage}"]`;
    const id=name=>annotations.find(a=>a.fieldName===`${family}.${name}`).id;
    const control=name=>page.locator(`${prefix} [data-annotation-id="${id(name)}"] a`);
    const click=async name=>{const el=control(name);await el.waitFor({state:'visible'});const box=await el.boundingBox();await page.mouse.move(box.x+box.width/2,box.y+box.height/2);await el.click();};
    const visible=()=>page.evaluate(prefix=>[...document.querySelectorAll(`${prefix} .animation-frame`)].filter(el=>getComputedStyle(el).visibility==='visible').map(el=>el.dataset.annotationId),prefix);
    for(let revisit=0;revisit<2;revisit++){
      await click('EndLeft');await page.waitForFunction(selector=>getComputedStyle(document.querySelector(selector)).visibility==='visible',`${prefix} [data-annotation-id="${id('0')}"]`);
      await click('StepRight');await page.waitForFunction(selector=>getComputedStyle(document.querySelector(selector)).visibility==='visible',`${prefix} [data-annotation-id="${id('1')}"]`);
      await page.evaluate(number=>viewerTest.go(number+1),animationPage);await waitPage(animationPage+1);
      await page.evaluate(number=>viewerTest.go(number),animationPage);await waitPage(animationPage);
    }
    await click('EndLeft');await page.waitForTimeout(100);const before=await visible();
    await click('PlayPauseRight');
    await page.waitForFunction(({prefix,before})=>JSON.stringify([...document.querySelectorAll(`${prefix} .animation-frame`)].filter(el=>getComputedStyle(el).visibility==='visible').map(el=>el.dataset.annotationId))!==JSON.stringify(before),{prefix,before},{timeout:6000});
    await click('PlayPauseRight');
    // Catch at the main surface even when a lower control stops bubbling.
    await control('StepRight').evaluate(el=>el.addEventListener('wheel',event=>event.stopPropagation()));
    const box=await control('StepRight').boundingBox();await page.mouse.move(box.x+box.width/2,box.y+box.height/2);
    await scrollThree(1,animationPage,animationPage+1);
    await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.body.classList.contains('presenting'));
    const state=await page.evaluate(()=>viewerTest.state());report.cycles.push({cycle:cycle+1,animationPage,elapsedMs:Date.now()-start,...state});
    console.log(JSON.stringify(report.cycles.at(-1)));
  }
  // Real GIF decode/selection is separate from native animate/PDF scripting.
  for(let i=0;i<3;i++){
    const before=gifRequests;await page.locator('#documents').selectOption('gif');
    await page.waitForFunction(()=>{const img=document.getElementById('image');return !document.getElementById('image-view').hidden&&img.complete&&img.naturalWidth>0;});
    assert.equal(gifRequests-before,1,'Show the already decoded GIF instead of fetching it twice');
    if(i<2){await page.locator('#documents').selectOption('pdf');await waitPage(animationPage+1);}
  }
  await page.locator('#documents').selectOption('pdf');await waitPage(animationPage+1);
  await page.evaluate(()=>fetch('/test/hold-gif'));
  await page.locator('#documents').selectOption('gif');
  await page.waitForFunction(()=>viewerTest.state().busy&&viewerTest.state().selectedId==='gif');
  let cancellationStart=Date.now();
  await page.locator('#documents').selectOption('pdf');await waitPage(animationPage+1);
  report.quickSelectionRecoveryMs=Date.now()-cancellationStart;
  assert.ok(report.quickSelectionRecoveryMs<5000,'A stale image must not start loading after switching back to PDF');
  await page.evaluate(()=>fetch('/test/hold-gif'));
  await page.locator('#documents').selectOption('gif');
  await page.waitForFunction(()=>viewerTest.state().imagePending);
  cancellationStart=Date.now();
  await page.locator('#documents').selectOption('pdf');await waitPage(animationPage+1);
  report.stalledImageRecoveryMs=Date.now()-cancellationStart;
  assert.ok(report.stalledImageRecoveryMs<5000,'A stalled GIF must not block switching back to the PDF');
  await page.locator('#documents').selectOption('gif');
  await page.waitForFunction(()=>!document.getElementById('image-view').hidden&&document.getElementById('image').complete);
  assert.deepEqual(report.errors,[]);
  assert.deepEqual(await fs.readFile(pdfPath),bytes,'Source PDF is unchanged');
  console.log(`PASS: ${cycles} first-slide presentation entries/exits, ${cycles*2} animation revisits, playback, exactly three wheel signals over laser and controls, GIF decodes and stalled GIF recovery.`);
}finally{
  if(process.env.PRESENTATION_TEST_OUTPUT)await fs.writeFile(process.env.PRESENTATION_TEST_OUTPUT,JSON.stringify(report,null,2)+'\n');
  await browser?.close();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));await frameFixture?.close();
}
