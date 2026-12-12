// Run explicitly with a trusted local animate PDF. Uses an isolated headless
// browser and ephemeral server; never touches the user's viewer or its state.
import fs from 'node:fs/promises';
import http from 'node:http';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import assert from 'node:assert/strict';
import {createFrameFixture} from './frame_fixture.mjs';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
if(!process.argv[2])throw Error('Usage: node tests/test_animations_browser.mjs TRUSTED_PDF [6,12,14,18,23]');
const root=path.resolve(fileURLToPath(new URL('..',import.meta.url))),pdfPath=path.resolve(process.argv[2]);
const bytes=await fs.readFile(pdfPath),pages=(process.argv[3]||'6,12,14,18,23').split(',').map(Number);
const frameFixture=await createFrameFixture(pdfPath);
const server=http.createServer(async(req,res)=>{
  try {
    const url=new URL(req.url,'http://localhost');let body,type='application/json';
    const frameResponse=await frameFixture?.serve(url);
    if(frameResponse){body=frameResponse.body;type=frameResponse.type;}
    else if(url.pathname==='/api/documents')body=JSON.stringify({documents:[{id:'animation-test',title:'Animation QA',path:'qa.pdf',kind:'pdf',available:true,pdf_scripting:true,animation_frames:!!frameFixture,review_enabled:false}],default_document:'animation-test'});
    else if(url.pathname==='/api/version')body=JSON.stringify({revision:'animation-qa',updated:1,document_version:1});
    else if(url.pathname==='/api/slide-review')body=JSON.stringify({enabled:false});
    else if(url.pathname==='/document'){body=bytes;type='application/pdf';}
    else {
      let target=url.pathname==='/'?'index.html':url.pathname.slice(1);
      if(target.startsWith('pdfjs/'))target='vendor/'+target;
      const filename=path.resolve(root,target);if(!filename.startsWith(root+path.sep))throw Error('Invalid path');
      body=await fs.readFile(filename);
      type=target.endsWith('.mjs')?'text/javascript':target.endsWith('.css')?'text/css':target.endsWith('.html')?'text/html':'application/octet-stream';
    }
    res.writeHead(200,{'Content-Type':type});res.end(body);
  }catch{res.writeHead(404);res.end();}
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
let browser;
try {
  browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_EXECUTABLE_PATH?{executablePath:process.env.PLAYWRIGHT_EXECUTABLE_PATH}:{})});
  const page=await browser.newPage({viewport:{width:Number(process.env.ANIMATION_TEST_WIDTH||1100),height:Number(process.env.ANIMATION_TEST_HEIGHT||850)},deviceScaleFactor:Number(process.env.ANIMATION_TEST_DPR||1)}),errors=[],consoleErrors=[];
  if(process.env.PDF_NATIVE_TIMER_FAULT)await page.addInitScript(()=>{
    const native=window.setInterval.bind(window);
    window.setInterval=(callback,delay,...args)=>{
      if(delay>0&&delay<1000)throw Error('Injected unavailable native playback timer');
      return native(callback,delay,...args);
    };
  });
  page.on('pageerror',error=>errors.push(error.message));
  page.on('console',message=>{if(message.type()==='error')consoleErrors.push(message.text());});
  await page.goto(`http://127.0.0.1:${server.address().port}/?page=${pages[0]}`);
  await page.locator(`.page[data-page-number="${pages[0]}"] .animation-frame`).first().waitFor({state:'attached'});
  const fields=await page.evaluate(async pages=>{
    const pdf=await pdfjsLib.getDocument({data:new Uint8Array(await (await fetch('/document')).arrayBuffer())}).promise;
    try {return await Promise.all(pages.map(async number=>({number,annotations:(await (await pdf.getPage(number)).getAnnotations()).map(({id,fieldName})=>({id,name:fieldName}))})));}
    finally {await pdf.destroy();}
  },pages);
  const ink=()=>page.locator('#laser-canvas').evaluate(canvas=>{
    const data=canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data;
    for(let i=3;i<data.length;i+=4)if(data[i]>0)return true;return false;
  });
  for(const {number,annotations} of fields){
    if(number!==pages[0]){
      await page.locator('#page').fill(String(number));await page.locator('#page').press('Tab');
    }
    const pageSelector=`.page[data-page-number="${number}"]`;
    const controller=annotations.find(({name})=>/^anm\d+$/.test(name));assert.ok(controller);
    const family=controller.name.slice(3),id=name=>annotations.find(a=>a.name===`${family}.${name}`).id;
    const hasPlayback=annotations.some(a=>a.name===`${family}.PlayPauseRight`);
    const frames=annotations.filter(a=>new RegExp(`^${family}\\.\\d+$`).test(a.name)).sort((a,b)=>Number(a.name.split('.')[1])-Number(b.name.split('.')[1]));
    assert.ok(frames.length>=2,'Exercise a genuine multi-frame animation');
    const widget=id=>page.locator(`${pageSelector} [data-annotation-id="${id}"]`);
    const frame=widget(controller.id);
    await frame.waitFor();await page.waitForFunction(selector=>document.querySelector(selector)?.classList.contains('animation-frame'),`${pageSelector} [data-annotation-id="${controller.id}"]`);
    const snapshot=()=>page.evaluate(({pageSelector,frameIds})=>frameIds.filter(id=>{
      const node=document.querySelector(`${pageSelector} [data-annotation-id="${id}"]`);
      return node&&getComputedStyle(node).visibility==='visible';
    }),{pageSelector,frameIds:annotations.filter(a=>new RegExp(`^${family}\\.\\d+$`).test(a.name)).map(a=>a.id)});
    const pauseVisible=()=>hasPlayback?widget(id('PauseRight')).evaluate(el=>getComputedStyle(el).visibility==='visible'):Promise.resolve(false);
    const clickControl=async name=>{const control=widget(id(name)).locator('a');await control.waitFor({state:'visible'});await control.scrollIntoViewIfNeeded();const box=await control.boundingBox();assert.ok(box,'Animation control has a visible hit target');await page.mouse.move(box.x+box.width/2,box.y+box.height/2);await control.click();};
    const goFirst=async()=>{
      await clickControl('EndLeft');
      await page.waitForFunction(selector=>getComputedStyle(document.querySelector(selector)).visibility==='visible',`${pageSelector} [data-annotation-id="${id('0')}"]`);
    };
    const untilChanged=async previous=>{
      await page.waitForFunction(({pageSelector,previous,frameIds})=>{
        const current=frameIds.filter(id=>{const n=document.querySelector(`${pageSelector} [data-annotation-id="${id}"]`);return n&&getComputedStyle(n).visibility==='visible';});
        return JSON.stringify(current)!==JSON.stringify(previous);
      },{pageSelector,previous,frameIds:annotations.filter(a=>new RegExp(`^${family}\\.\\d+$`).test(a.name)).map(a=>a.id)},{timeout:5000});
    };
    const expectFrame=async index=>{
      await page.waitForFunction(({pageSelector,frameIds,expected})=>{
        const visible=frameIds.filter(id=>{const node=document.querySelector(`${pageSelector} [data-annotation-id="${id}"]`);return node&&getComputedStyle(node).visibility==='visible';});
        return visible.length===1&&visible[0]===expected;
      },{pageSelector,frameIds:frames.map(frame=>frame.id),expected:frames[index].id},{timeout:5000});
    };
    const checkSteps=async()=>{
      await goFirst();await expectFrame(0);
      const captureStill=async index=>{
        if(!process.env.ANIMATION_TEST_STILL_OUTPUT)return;
        if(frameFixture&&frames.length>100)await page.waitForFunction(({pageSelector,index})=>document.querySelector(`${pageSelector} .streamed-animation-frame`)?.dataset.frameIndex===String(index),{pageSelector,index});
        await fs.mkdir(process.env.ANIMATION_TEST_STILL_OUTPUT,{recursive:true});
        await frame.screenshot({path:path.join(process.env.ANIMATION_TEST_STILL_OUTPUT,`page-${number}-${await page.locator('body').evaluate(el=>el.classList.contains('presenting'))?'present':'reader'}-frame-${index}.png`)});
      };
      await captureStill(0);
      await clickControl('StepLeft');await expectFrame(frames.length-1);
      await clickControl('StepRight');await expectFrame(0);
      await clickControl('StepRight');await expectFrame(1);
      await clickControl('StepLeft');await expectFrame(0);
      await clickControl('EndRight');await expectFrame(frames.length-1);
      await captureStill(frames.length-1);
      await clickControl('StepLeft');await expectFrame(frames.length-2);
      await clickControl('StepRight');await expectFrame(frames.length-1);
      await clickControl('StepRight');await expectFrame(0);
    };
    const checkPlayback=async(direction='Right')=>{
      const playingVisible=()=>widget(id(`Pause${direction}`)).evaluate(el=>getComputedStyle(el).visibility==='visible');
      await goFirst();const before=await snapshot();
      await clickControl(`PlayPause${direction}`);await untilChanged(before);
      // A two-frame, non-looping ROC can finish after its only step.
      if(frames.length>2)assert.equal(await playingVisible(),true);
      if(frames.length>2){
        const seen=new Set(),pictures=[];let painted=0;
        for(let sample=0;sample<25;sample++){
          for(const frame of await snapshot())seen.add(frame);
          if(frameFixture&&frames.length>100)painted+=await page.evaluate(({pageSelector,frameIds})=>{
            const canvas=document.querySelector(`${pageSelector} .streamed-animation-frame`);
            return !!canvas&&getComputedStyle(canvas.parentElement).visibility==='visible'&&canvas.parentElement.dataset.annotationId===frameIds[Number(canvas.dataset.frameIndex)];
          },{pageSelector,frameIds:frames.map(frame=>frame.id)});
          if([0,12,24].includes(sample)){
            const image=await frame.screenshot();pictures.push(image);
            if(process.env.ANIMATION_TEST_OUTPUT){await fs.mkdir(process.env.ANIMATION_TEST_OUTPUT,{recursive:true});await fs.writeFile(path.join(process.env.ANIMATION_TEST_OUTPUT,`page-${number}-${await page.locator('body').evaluate(el=>el.classList.contains('presenting'))?'present':'reader'}-${sample}.png`),image);}
          }
          await page.waitForTimeout(100);
        }
        console.log(`PLAYBACK page ${number}: ${seen.size} distinct frames over 2.5 seconds; direction=${direction}; presentation=${await page.locator('body').evaluate(el=>el.classList.contains('presenting'))}`);
        assert.ok(seen.size>=3,'Playback must continue across several frames, not merely respond once to Play');
        if(frameFixture&&frames.length>100){assert.ok(seen.size>=20,'Large animation must advance continuously');assert.ok(painted>=20,'The visible native field must have its decoded image ready');}
        assert.ok(!pictures[0].equals(pictures[1])&&!pictures[1].equals(pictures[2]),'The actual painted image must move, not only annotation visibility');
      }
      if(await playingVisible())await clickControl(`PlayPause${direction}`);
      await page.waitForTimeout(100);const paused=await snapshot();
      await page.waitForTimeout(1100);assert.deepEqual(await snapshot(),paused,'Lower pause button stops playback');
    };
    // Pause any autoplay through the real lower control, then verify stepping.
    if(await pauseVisible())await clickControl('PlayPauseRight');
    await page.waitForTimeout(100);
    await goFirst();
    let before=await snapshot();assert.equal(before.length,1);
    await clickControl('StepRight');await untilChanged(before);
    for(const name of ['Minus','Reset','Plus'].filter(name=>annotations.some(a=>a.name===`${family}.${name}`))){
      assert.equal(await widget(id(name)).isVisible(),false,`${name} speed button must be hidden`);
      assert.equal(await widget(id(name)).evaluate(el=>el.inert),true);
    }
    assert.equal(await page.locator('#zoom-in').isVisible(),true,'General reader zoom is preserved');
    await frame.evaluate(el=>{window.imageEvents=0;for(const name of ['pointerdown','mousedown','click','focusin'])el.addEventListener(name,()=>window.imageEvents++);});
    const box=await frame.boundingBox(),point={x:box.x+box.width*.4,y:box.y+box.height*.4};
    before=await snapshot();
    await page.mouse.click(point.x,point.y);await page.waitForTimeout(1100);
    assert.deepEqual(await snapshot(),before,'Clicking the picture must not activate playback');
    assert.equal(await page.evaluate(()=>window.imageEvents),0);
    assert.equal(await frame.evaluate(el=>el.inert),true);
    assert.equal(await frame.locator('a').evaluate(el=>getComputedStyle(el).backgroundColor),'rgba(0, 0, 0, 0)','No yellow highlight');

    for(const presenting of [false,true]){
      if(presenting){await page.locator('#present').click();await page.waitForFunction(()=>document.body.classList.contains('presenting'));}
      else await page.locator('#laser').click();
      assert.equal(await page.locator('#page').inputValue(),String(number),'Slide entry must preserve the page across fullscreen resizing');
      await frame.waitFor({state:'visible'});
      const b=await frame.boundingBox(),x=b.x+b.width*.4,y=b.y+b.height*.4;
      before=await snapshot();
      await page.mouse.move(x,y);await page.mouse.down();await page.mouse.move(x+60,y+20,{steps:8});await page.mouse.up();
      await page.waitForTimeout(50);assert.equal(await ink(),true,'Laser draws over the animation image');
      assert.deepEqual(await snapshot(),before,'Drawing cannot trigger frame scripts');
      await page.mouse.click(x+80,y);await page.waitForTimeout(50);assert.equal(await ink(),true,'Dots also work over the image');
      await goFirst();before=await snapshot();
      await clickControl('StepRight');await untilChanged(before);
      await checkSteps();
      if(hasPlayback)await checkPlayback();
      if(frameFixture&&frames.length>100&&annotations.some(a=>a.name===`${family}.PlayPauseLeft`))await checkPlayback('Left');
      assert.equal(await page.evaluate(()=>window.imageEvents),0,'The image never receives pointer/focus events');
      for(const name of ['Minus','Reset','Plus'].filter(name=>annotations.some(a=>a.name===`${family}.${name}`)))assert.equal(await widget(id(name)).isVisible(),false);
      if(presenting){await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.body.classList.contains('presenting'));}
    }
    await page.locator('#laser').click();
    console.log(`PASS page ${number} (${frames.length} frames): exact wrap in both directions, ordinary/near-boundary steps, laser/dots, native transport in reader and slide modes; PDF unchanged.`);
  }
  assert.deepEqual(errors,[]);
  assert.deepEqual(consoleErrors,[],'Sandbox timer errors must also be reported');
  assert.deepEqual(await fs.readFile(pdfPath),bytes,'Source PDF must remain byte-for-byte unchanged');
}finally{if(browser)await browser.close();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));await frameFixture?.close();}
