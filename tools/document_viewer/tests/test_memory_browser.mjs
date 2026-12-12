// Isolated memory audit: use an explicit trusted PDF; never attach to the live
// reader. CDP GC runs only in this test profile. Pixel storage is an estimate,
// reported separately from measured browser RSS and V8 heap.
import assert from 'node:assert/strict';
import http from 'node:http';
import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {createFrameFixture} from './frame_fixture.mjs';
const execute=promisify(execFile),{chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
if(!process.argv[2])throw Error('Usage: node test_memory_browser.mjs TRUSTED_PDF [7,15]');
const root=path.resolve(fileURLToPath(new URL('..',import.meta.url))),pdfPath=path.resolve(process.argv[2]);
const bytes=await fs.readFile(pdfPath),animationPages=(process.argv[3]||'7,15').split(',').map(Number);
const frameFixture=await createFrameFixture(pdfPath);
const cycles=Number(process.env.MEMORY_TEST_CYCLES||6),width=Number(process.env.MEMORY_TEST_WIDTH||960),height=Number(process.env.MEMORY_TEST_HEIGHT||700),deviceScaleFactor=Number(process.env.MEMORY_TEST_DPR||1);
const gif=Buffer.from('4749463839610100010080000000ff0000000021ff0b4e45545343415045322e30030100000021f904000a0000002c000000000100010000020244010021f904000a0000002c00000000010001000002024401003b','hex');
const documents=[{id:'pdf',title:'PDF memory audit',path:'audit.pdf',kind:'pdf',available:true,pdf_scripting:true,review_enabled:false},
  {id:'gif',title:'GIF memory audit',path:'audit.gif',kind:'image',available:true,pdf_scripting:false,review_enabled:false}];
documents[0].animation_frames=!!frameFixture;
const probe=`globalThis.memoryAudit={
  go(number){pdf.viewer.currentPageNumber=number;},
  state(){
    const viewer=pdf?.viewer,views=viewer?Array.from({length:viewer.pagesCount},(_,i)=>viewer.getPageView(i)):[];
    const canvases=new Set(document.querySelectorAll('canvas'));for(const view of views)for(const canvas of view.div.querySelectorAll('canvas'))canvases.add(canvas);
    const pixels=[...canvases].reduce((sum,canvas)=>sum+canvas.width*canvas.height*4,0);
    const timers=(globalThis.memoryTimerRefs||[]).map(ref=>ref.deref()).filter(Boolean);
    return {selected:selected?.id,loadedId,busy,restoring,presenting:presentation.active,page:viewer?.currentPageNumber,pageCount:viewer?.pagesCount||0,
      rendering:viewer?.getPageView(viewer.currentPageNumber-1)?.renderingState,scriptingReady:pdf?.scripts.ready,
      cachedPages:viewer?[...viewer.getCachedPageViews()].map(view=>view.id):[],canvasCount:canvases.size,estimatedCanvasMiB:Math.round(pixels/1048576),
      decodedAnimationFrames:pdf?.frames?.decodedFrames||0,
      activePdfIntervalJobs:timers.reduce((sum,host)=>sum+host.activeJobCount,0),liveTimerHosts:timers.length,closedTimerHosts:timers.filter(host=>host.closed).length};
  },
  async annotationSummary(){const doc=pdf.viewer.pdfDocument;return Promise.all(Array.from({length:doc.numPages},async(_,i)=>{const a=await(await doc.getPage(i+1)).getAnnotations();return {page:i+1,frames:a.filter(x=>/^\\d+\\.\\d+$/.test(x.fieldName||'')).length};}));}
};
`;
const server=http.createServer(async(req,res)=>{
  try {
    const url=new URL(req.url,'http://localhost');let body,type='application/json';
    const frameResponse=await frameFixture?.serve(url);
    if(frameResponse){body=frameResponse.body;type=frameResponse.type;}
    else if(url.pathname==='/api/documents')body=JSON.stringify({documents,default_document:'pdf'});
    else if(url.pathname==='/api/version')body=JSON.stringify({revision:url.searchParams.get('doc')||'pdf',updated:1,document_version:1});
    else if(url.pathname==='/api/slide-review')body=JSON.stringify({enabled:false});
    else if(url.pathname==='/document'){const image=url.searchParams.get('doc')==='gif';body=image?gif:bytes;type=image?'image/gif':'application/pdf';}
    else {
      let name=url.pathname==='/'?'index.html':url.pathname.slice(1);if(name.startsWith('pdfjs/'))name='vendor/'+name;
      const filename=path.resolve(root,name);if(!filename.startsWith(root+path.sep))throw Error();body=await fs.readFile(filename);
      type=name.endsWith('.mjs')?'text/javascript':name.endsWith('.css')?'text/css':name.endsWith('.html')?'text/html':'application/octet-stream';
      if(name==='app.mjs')body=body.toString()
        .replace('return {window:windowProxy,destroy(){','return {get activeJobCount(){return jobs.size;},get closed(){return closed;},window:windowProxy,destroy(){')
        .replace('const timers=createPdfTimerHost(window);let closed=false;','const timers=createPdfTimerHost(window);let closed=false;(globalThis.memoryTimerRefs||=[]).push(new WeakRef(timers));')
        .replace('await refresh();setInterval(refresh,1000);',probe+'await refresh();setInterval(refresh,1000);');
    }
    res.writeHead(200,{'Content-Type':type,'Cache-Control':'no-store'});res.end(body);
  }catch{res.writeHead(404);res.end();}
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const report={viewport:{width,height,deviceScaleFactor},cycles,animationPages,samples:[],errors:[],consoleErrors:[]};let browser;
try {
  browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_EXECUTABLE_PATH?{executablePath:process.env.PLAYWRIGHT_EXECUTABLE_PATH}:{})});
  const page=await browser.newPage({viewport:{width,height},deviceScaleFactor}),cdp=await page.context().newCDPSession(page),browserCdp=await browser.newBrowserCDPSession();
  await cdp.send('Performance.enable');
  page.on('pageerror',error=>report.errors.push(error.message));page.on('console',message=>{if(message.type()==='error')report.consoleErrors.push(message.text());if(message.type()==='warning')console.log('BROWSER WARNING: '+message.text());});
  await page.goto(`http://127.0.0.1:${server.address().port}/?page=1`);
  const ready=number=>page.waitForFunction(number=>{const s=memoryAudit.state();return s.selected==='pdf'&&s.loadedId==='pdf'&&!s.busy&&!s.restoring&&s.page===number&&s.rendering===3;},number,{timeout:45000});
  await ready(1);await page.waitForFunction(()=>memoryAudit.state().scriptingReady);
  const summary=await page.evaluate(()=>memoryAudit.annotationSummary());
  report.frameCounts=summary.filter(row=>row.frames);
  if(frameFixture)for(const row of summary.filter(row=>row.frames>32))assert.equal(frameFixture.manifest.pages.find(page=>page.page===row.page)?.frames.length,row.frames,'Exercise the compressed frame path, without silently falling back to eager rendering');
  const sample=async phase=>{
    await cdp.send('HeapProfiler.collectGarbage');await page.waitForTimeout(200);
    const state=await page.evaluate(()=>memoryAudit.state()),heap=await cdp.send('Runtime.getHeapUsage'),dom=await cdp.send('Memory.getDOMCounters');
    const {processInfo}=await browserCdp.send('SystemInfo.getProcessInfo');
    const pids=processInfo.map(row=>Number(row.id)).filter(Number.isSafeInteger);
    const {stdout}=await execute('ps',['-o','pid=,rss=','-p',pids.join(',')]);
    const rss=new Map(stdout.trim().split('\n').map(line=>line.trim().split(/\s+/).map(Number)));
    const rssByType={};for(const info of processInfo){rssByType[info.type]=(rssByType[info.type]||0)+(rss.get(info.id)||0)/1024;}
    const entry={phase,time:new Date().toISOString(),...state,jsHeapMiB:Math.round(heap.usedSize/1048576),jsHeapCapacityMiB:Math.round(heap.totalSize/1048576),backingStorageMiB:Math.round((heap.backingStorageSize||0)/1048576),embedderHeapMiB:Math.round((heap.embedderHeapUsedSize||0)/1048576),...dom,
      browserRssMiB:Math.round([...rss.values()].reduce((sum,value)=>sum+value,0)/1024),rssByType:Object.fromEntries(Object.entries(rssByType).map(([type,value])=>[type,Math.round(value)]))};
    report.samples.push(entry);console.log(JSON.stringify(entry));return entry;
  };
  await sample('loaded-cover');
  for(let cycle=1;cycle<=cycles;cycle++){
    await page.locator('#present').click();await page.waitForFunction(()=>document.body.classList.contains('presenting'));
    for(const number of animationPages){
      await page.evaluate(number=>memoryAudit.go(number),number);await ready(number);
      await page.locator(`.page[data-page-number="${number}"] .animation-control`).first().waitFor({state:'attached'});
      await page.waitForTimeout(400);
      const picture=await page.evaluate(()=>{
        const view=document.querySelector(`.page[data-page-number="${memoryAudit.state().page}"]`);
        for(const section of view.querySelectorAll('.animation-frame')){
          if(getComputedStyle(section).visibility!=='visible')continue;
          const canvas=section.querySelector('canvas');if(!canvas||!canvas.width||!canvas.height)continue;
          const pixels=canvas.getContext('2d').getImageData(0,0,Math.min(32,canvas.width),Math.min(32,canvas.height)).data;
          for(let i=3;i<pixels.length;i+=4)if(pixels[i])return true;
        }
        return false;
      });
      assert.equal(picture,true,'A released animation must recreate its painted frame on every revisit');
      if(cycle===1){const entry=await sample(`first-animation-${number}`);if(frameFixture){assert.ok(entry.decodedAnimationFrames>0&&entry.decodedAnimationFrames<=14);assert.ok(entry.canvasCount<100,'Large animations must not allocate one canvas per frame');}}
    }
    await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.body.classList.contains('presenting'));
    await page.evaluate(()=>memoryAudit.go(1));await ready(1);
    await sample(`round-trip-${cycle}`);
  }
  // Visit enough static pages to evict both large sequences from the bounded
  // PDF.js page cache. Avoid pages that pre-render a large next page.
  const staticPages=summary.filter(row=>!row.frames&&!summary.some(next=>next.page===row.page+1&&next.frames>100)).map(row=>row.page);
  for(const number of staticPages){await page.evaluate(number=>memoryAudit.go(number),number);await ready(number);}
  await page.waitForTimeout(1000);await sample('after-static-page-eviction');
  await page.locator('#documents').selectOption('gif');await page.waitForFunction(()=>!document.getElementById('image-view').hidden&&document.getElementById('image').complete);
  const unloaded=await sample('gif-after-pdf');await page.waitForTimeout(1500);await sample('gif-idle');
  if(process.env.MEMORY_TEST_ASSERT_CLEANUP){
    assert.equal(unloaded.pageCount,0);assert.equal(unloaded.cachedPages.length,0);assert.equal(unloaded.activePdfIntervalJobs,0);
  }
  for(let repeat=1;repeat<=3;repeat++){
    await page.locator('#documents').selectOption('pdf');await page.waitForFunction(()=>memoryAudit.state().selected==='pdf'&&!memoryAudit.state().busy&&!memoryAudit.state().restoring);
    await page.locator('#documents').selectOption('gif');await page.waitForFunction(()=>memoryAudit.state().loadedId==='gif'&&!memoryAudit.state().busy);
    await sample(`document-switch-${repeat}`);
  }
  if(process.env.MEMORY_TEST_PRESSURE){
    // Signal only this isolated Chromium instance; allocate no system memory.
    await cdp.send('Memory.simulatePressureNotification',{level:'critical'});
    await page.waitForTimeout(1000);await sample('after-test-memory-pressure');
  }
  assert.deepEqual(report.errors,[]);assert.deepEqual(await fs.readFile(pdfPath),bytes,'PDF input must not change');
  console.log('PASS: isolated memory audit completed; interpret cached canvas storage separately from V8 heap and measured browser RSS.');
}finally{
  if(process.env.MEMORY_TEST_OUTPUT)await fs.writeFile(process.env.MEMORY_TEST_OUTPUT,JSON.stringify(report,null,2)+'\n');
  await browser?.close();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));await frameFixture?.close();
}
