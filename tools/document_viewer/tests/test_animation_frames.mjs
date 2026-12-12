import assert from 'node:assert/strict';
import {createAnimationFrames} from '../animation_frames.mjs';
let mutation,live=0,peak=0,requested=[],failed=false,lastCanvas;
const frames=Array.from({length:120},(_,index)=>({id:`${index}R`,index,width:100,height:70,imageBox:[0,0,1,1]}));
const manifest={pages:[{page:7,frames,skip_ids:frames.map(frame=>frame.id)}]};
const nodes=frames.map((frame,index)=>({id:frame.id,style:{visibility:index?'hidden':'visible'},append(canvas){canvas.parent=this;}}));
globalThis.CSS={escape:value=>value};
globalThis.getComputedStyle=node=>node.style;
globalThis.MutationObserver=class{constructor(callback){mutation=callback;}observe(){}disconnect(){}};
globalThis.document={createElement:()=>lastCanvas=({dataset:{},setAttribute(){},getContext:()=>({clearRect(){},drawImage(){}}),remove(){this.parent=null;}})};
globalThis.createImageBitmap=async()=>{live++;peak=Math.max(peak,live);let closed=false;return {close(){if(!closed){closed=true;live--;}}};};
globalThis.fetch=async(url,options)=>{
  if(url.startsWith('/api/'))return {ok:true,json:async()=>manifest};
  const id=new URL(url,'http://test').searchParams.get('id');requested.push(id);
  await new Promise(resolve=>setTimeout(resolve,2));
  if(options.signal.aborted)throw new DOMException('aborted','AbortError');
  return {ok:!failed,status:failed?503:200,blob:async()=>new Blob()};
};
const transport={getRenderingIntent:()=>({cacheKey:'original',modifiedIds:new Set(['other'])})},doc={_transport:transport};
const manager=createAnimationFrames({version:'5.6.205',onFallback(){}});
await manager.prepare(doc,{id:'trusted',animation_frames:true},{revision:'r'});manager.activate(doc);
const rendering=transport.getRenderingIntent('display',2);
assert.equal(rendering.modifiedIds.size,121);assert.ok(rendering.modifiedIds.has('other'));
assert.equal(transport.getRenderingIntent('print',2).modifiedIds.size,1,'Printing keeps native appearances');
assert.equal(transport.getRenderingIntent('display',0).modifiedIds.size,1,'DISABLE mode remains untouched');
const layer={querySelector:selector=>nodes.find(node=>selector.includes(`"${node.id}"`))};
let resets=0,renders=0;
const view={id:7,pdfPage:{_transport:transport},annotationLayer:{div:layer},cancelRendering(){},reset(){resets++;this.cancelRendering();},renderingQueue:{renderHighestPriority(){renders++;}}};
manager.attach(view);await new Promise(resolve=>setTimeout(resolve,30));
assert.equal(manager.decodedFrames,7);assert.equal(live,7);
function select(index){nodes.forEach(node=>node.style.visibility='hidden');nodes[index].style.visibility='visible';mutation([{target:nodes[index]}]);}
for(const index of [1,2,3,90,89,88,0,119]){select(index);await new Promise(resolve=>setTimeout(resolve,15));assert.ok(manager.decodedFrames<=7);assert.ok(live<=7);}
assert.ok(peak<=8,'Only a seven-frame window plus the just-decoded incoming bitmap can be alive');
assert.ok(requested.length<70,'Jumps must not decode all intermediate frames');
view.cancelRendering({keepAnnotationLayer:true});assert.equal(live,7);
view.cancelRendering();await new Promise(resolve=>setTimeout(resolve,10));assert.equal(live,0);assert.equal(manager.decodedFrames,0);
nodes.forEach((node,index)=>node.style.visibility=index?'hidden':'visible');
manager.attach(view);select(70);select(119);
await new Promise(resolve=>setTimeout(resolve,30));
assert.equal(lastCanvas.dataset.frameIndex,'119','A desired frame canceled during a rapid jump must retry even while paused');
view.cancelRendering();await new Promise(resolve=>setTimeout(resolve,10));assert.equal(live,0);
// Failure restores native appearances and schedules a new render under a fresh
// operator-list cache key, instead of leaving an empty/frozen frame forever.
failed=true;manager.attach(view);await new Promise(resolve=>setTimeout(resolve,30));
assert.equal(resets,1);assert.equal(renders,1);assert.equal(live,0);
assert.equal(transport.getRenderingIntent('display',2).modifiedIds.size,1);
assert.notEqual(transport.getRenderingIntent('display',2).cacheKey,rendering.cacheKey);
manager.clear();
failed=false;
const transport2={getRenderingIntent:()=>({cacheKey:'base',modifiedIds:new Set()})},doc2={_transport:transport2};
await manager.prepare(doc2,{id:'trusted',animation_frames:true},{revision:'r'});manager.activate(doc2);
const missing={...view,pdfPage:{_transport:transport2},annotationLayer:{div:{querySelector:()=>null}},cancelRendering(){}};
assert.doesNotThrow(()=>manager.attach(missing));
assert.equal(resets,2,'An incomplete annotation layer must restore native appearances too');
assert.equal(transport2.getRenderingIntent('display',2).modifiedIds.size,0);
manager.clear();
console.log('PASS: seven decoded frames, bounded fetches on jumps/reverse, native print/forms, explicit bitmap cleanup, native fallback with fresh render state.');
