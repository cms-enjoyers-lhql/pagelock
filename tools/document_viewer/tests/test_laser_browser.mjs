// Isolated input/paint regression: no source documents, user profile or reader state.
import assert from 'node:assert/strict';
import http from 'node:http';
import {readFile,mkdir,writeFile} from 'node:fs/promises';
import path from 'node:path';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const root=new URL('../',import.meta.url),source=await readFile(new URL('app.mjs',root),'utf8');
const setup=source.slice(source.indexOf('function setupLaser()'),source.indexOf('const status ='));
const css=await readFile(new URL('style.css',root),'utf8');
// A two-frame GIF with a green background; no external assets are fetched.
const gif=Buffer.from('4749463839610100010080000000ff0000000021ff0b4e45545343415045322e30030100000021f904000a0000002c000000000100010000020244010021f904000a0000002c00000000010001000002024401003b','hex').toString('base64');
const html=`<!doctype html><html><head><style>${css}</style></head><body>
<header><button id="laser">Laser</button><input id="laser-duration" value="3"><output id="laser-duration-value"></output></header>
<main><div id="viewerContainer"><div id="high-stack" style="position:absolute;left:60px;top:70px;width:300px;height:220px;z-index:999999999"><a href="#gif" id="gif-link"><img id="gif" alt="Animated GIF" draggable="true" src="data:image/gif;base64,${gif}" style="width:300px;height:220px"></a></div>
<iframe id="embedded" title="Embedded content" srcdoc="<body style='background:#246'><button>Embedded button</button></body>" style="position:absolute;left:400px;top:70px;width:300px;height:220px"></iframe>
<video id="video" controls style="position:absolute;left:750px;top:70px;width:300px;height:220px;background:#246"></video>
<button id="transport" class="animation-control" style="position:absolute;left:450px;top:390px">Play</button>
</div><div id="image-view" hidden></div><pre id="text-view" hidden></pre><iframe id="html-view" hidden></iframe><canvas id="laser-canvas" hidden></canvas></main>
<script>const $=id=>document.getElementById(id);${setup};laser.setAvailable(true);window.underlyingClicks=0;document.getElementById('gif-link').addEventListener('click',e=>{e.preventDefault();window.underlyingClicks++});window.controlClicks=0;document.getElementById('transport').onclick=()=>window.controlClicks++;</script></body></html>`;
const server=http.createServer((req,res)=>{res.writeHead(200,{'Content-Type':'text/html'});res.end(html)});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
let browser;const errors=[],checks=[];
const output=process.env.LASER_TEST_OUTPUT;
try{
 browser=await chromium.launch({headless:true,...(process.env.PLAYWRIGHT_EXECUTABLE_PATH?{executablePath:process.env.PLAYWRIGHT_EXECUTABLE_PATH}:{})});
 const page=await browser.newPage({viewport:{width:1200,height:850}});page.on('pageerror',e=>errors.push(e.message));
 await page.goto(`http://127.0.0.1:${server.address().port}/`);await page.locator('#laser').click();
 const ink=()=>page.locator('#laser-canvas').evaluate(c=>c.getContext('2d').getImageData(0,0,c.width,c.height).data.some((v,i)=>i%4===3&&v>0));
 async function draw(selector){
  await page.evaluate(()=>laser.clear());const b=await page.locator(selector).boundingBox(),x=b.x+b.width*.35,y=b.y+b.height*.45;
  await page.mouse.move(x,y);assert.equal(await page.evaluate(({x,y})=>document.elementFromPoint(x,y).id,{x,y}),'laser-canvas',selector+' must be covered by the laser input layer');
  await page.mouse.down();await page.mouse.move(x+65,y+25,{steps:8});await page.mouse.up();await page.waitForTimeout(40);assert.equal(await ink(),true,selector+' receives visible laser ink');
  checks.push(selector);
 }
 async function rectangle(selector,reverse=false){
  await page.evaluate(()=>laser.clear());const box=await page.locator(selector).boundingBox();
  const x=box.x+box.width*(reverse?.75:.2),y=box.y+box.height*(reverse?.75:.2),dx=box.width*.45*(reverse?-1:1),dy=box.height*.45*(reverse?-1:1);
  await page.mouse.click(x,y);await page.waitForTimeout(75);await page.mouse.move(x+3,y+2);await page.mouse.down();await page.mouse.move(x+dx,y+dy,{steps:8});await page.waitForTimeout(40);
  const result=await page.locator('#laser-canvas').evaluate((c,{x,y,dx,dy})=>{
   const b=c.getBoundingClientRect(),ratio=c.width/b.width,ctx=c.getContext('2d');
   const inkAt=(px,py)=>{const data=ctx.getImageData(Math.round((px-b.left)*ratio)-3,Math.round((py-b.top)*ratio)-3,7,7).data;return data.some((v,i)=>i%4===3&&v>30)};
   return {horizontal:inkAt(x+dx/2,y),vertical:inkAt(x+dx,y+dy/2),opposite:inkAt(x+dx/2,y+dy),center:inkAt(x+dx/2,y+dy/2)};
  },{x,y,dx,dy});
  assert.deepEqual(result,{horizontal:true,vertical:true,opposite:true,center:false},'Second-press drag previews an outline, not a diagonal stroke');
  await page.mouse.up();assert.equal(await ink(),true,'The rectangle remains after release');checks.push('rectangle '+selector+(reverse?' reverse':''));
 }
 for(const selector of ['#gif','#embedded','#video'])await draw(selector);
 await rectangle('#gif');await rectangle('#embedded');
 assert.equal(await page.evaluate(()=>window.underlyingClicks),0,'Linked GIF cannot consume or activate a laser stroke');
 const b=await page.locator('#transport').boundingBox();await page.mouse.move(b.x+b.width/2,b.y+b.height/2);await page.locator('#transport').click();assert.equal(await page.evaluate(()=>window.controlClicks),1,'Real controls still receive trusted clicks');await draw('#embedded');
 await page.evaluate(()=>laser.setPresentation(true));await draw('#gif');await draw('#embedded');await rectangle('#gif',true);
 // A captured stroke stays above a control even when crossing it.
 await page.evaluate(()=>laser.clear());await page.mouse.move(b.x-50,b.y+b.height/2);await page.mouse.down();await page.mouse.move(b.x+b.width+50,b.y+b.height/2,{steps:12});await page.mouse.up();await page.waitForTimeout(40);assert.equal(await ink(),true);assert.equal(await page.evaluate(()=>window.controlClicks),1);
 if(output){await mkdir(output,{recursive:true});await draw('#gif');await page.screenshot({path:path.join(output,'laser-over-gif.png')});await writeFile(path.join(output,'report.json'),JSON.stringify({status:'PASS',checks,errors},null,2)+'\n')}
 await page.evaluate(()=>laser.setPresentation(false));await page.locator('#laser').click();assert.equal(await page.locator('#laser-canvas').isVisible(),false);await page.locator('#gif-link').click();assert.equal(await page.evaluate(()=>window.underlyingClicks),1,'Disabling laser restores normal content clicks');
 assert.deepEqual(errors,[]);console.log('PASS: top-layer freehand/rectangle ink over GIF, video and iframe; reader/slide mode, controls and captured crossings.');
}finally{await browser?.close();await new Promise(resolve=>server.close(resolve))}
