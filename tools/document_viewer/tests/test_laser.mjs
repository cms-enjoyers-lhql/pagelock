// Deterministic pointer/timing regression; no documents, browser state or datasets.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

class Element {
  listeners=new Map();hidden=false;disabled=false;value='3';textContent='';
  style={};attributes={};classes=new Set();captures=new Set();clientWidth=800;clientHeight=600;
  scrollTop=0;scrollLeft=0;
  classList={toggle:(name,on)=>on?this.classes.add(name):this.classes.delete(name)};
  addEventListener(name,callback){this.listeners.set(name,callback);}
  dispatchEvent(event){this.listeners.get(event.type)?.(event);return !event.defaultPrevented;}
  setAttribute(name,value){this.attributes[name]=value;}
  getBoundingClientRect(){return {left:0,top:0,bottom:36};}
  showPopover(){this.open=true;this.emit('toggle',{newState:'open'});}
  hidePopover(){this.open=false;this.emit('toggle',{newState:'closed'});}
  matches(){return !!this.open;}
  contains(){return true;}
  setPointerCapture(id){this.captures.add(id);}
  hasPointerCapture(id){return this.captures.has(id);}
  releasePointerCapture(id){this.captures.delete(id);this.emit('lostpointercapture',{pointerId:id});}
  emit(type,props={}){const event={type,preventDefault(){this.defaultPrevented=true;},...props};this.dispatchEvent(event);return event;}
}
const nodes=new Map();
const $=id=>{if(!nodes.has(id))nodes.set(id,new Element());return nodes.get(id);};
let now=0,nextFrame=0,resize,paint=[],fills=0,rectangles=[];
const frames=new Map(),storage=new Map(),timers=new Map();let nextTimer=0;
const context={clearRect(){paint=[];rectangles=[];},setTransform(){},beginPath(){},moveTo(){},lineTo(){},arc(){},rect(...args){rectangles.push(args);},
  stroke(){paint.push(this.globalAlpha);},fill(){paint.push(this.globalAlpha);fills++;}};
const canvas=$('laser-canvas');canvas.parentElement=new Element();canvas.getContext=()=>context;
const window=new Element(),document=new Element();
document.elementsFromPoint=()=>[];
const sandbox=vm.createContext({$,window,document,setTimeout(callback){const id=++nextTimer;timers.set(id,callback);return id;},clearTimeout(id){timers.delete(id);},performance:{now:()=>now},
  localStorage:{getItem:key=>storage.get(key)??null,setItem:(key,value)=>storage.set(key,value)},
  ResizeObserver:class {constructor(callback){resize=callback;}observe(){resize();}},
  WheelEvent:class {constructor(type,props){Object.assign(this,{type},props);}preventDefault(){this.defaultPrevented=true;}},
  requestAnimationFrame(callback){const id=++nextFrame;frames.set(id,callback);return id;},
  cancelAnimationFrame(id){frames.delete(id);}});
const source=fs.readFileSync(new URL('../app.mjs',import.meta.url),'utf8');
vm.runInContext(source.slice(source.indexOf('function setupLaser()'),source.indexOf('const status =')),sandbox);
function tick(time){now=time;const pending=[...frames.values()];frames.clear();for(const callback of pending)callback(now);}
const state=expression=>vm.runInContext(expression,sandbox);
function draw(pointer=1){canvas.emit('pointerdown',{button:0,pointerId:pointer,clientX:20,clientY:30});canvas.emit('pointermove',{pointerId:pointer,clientX:40,clientY:50});}
function up(pointer=1){canvas.emit('pointerup',{pointerId:pointer,clientX:40,clientY:50});}
const button=$('laser');
state('laser.setAvailable(true)');
assert.equal(Number($('laser-duration').value),1,'New sessions start with exactly one second');
button.emit('pointerdown',{button:0});button.emit('pointerup');button.emit('click');
assert.equal(!!$('laser-settings').open,false,'An ordinary click never opens Trail');
button.emit('pointerdown',{button:0});
for(const callback of [...timers.values()])callback();timers.clear();
button.emit('pointerup');button.emit('click');
assert.equal($('laser-settings').open,true,'Holding Laser opens Trail');
assert.equal(button.attributes['aria-pressed'],'true','The release click after a hold must not toggle the tool');
document.emit('keydown',{key:'Escape'});
assert.equal($('laser-settings').open,false);assert.equal(button.attributes['aria-pressed'],'true','Escape closes settings before turning the laser off');
draw();up();tick(1001);assert.deepEqual(paint,[],'The default sketch expires after one second');
now=0;$('laser-duration').value='3';$('laser-duration').emit('input');
assert.equal(button.attributes['aria-pressed'],'true');
draw();tick(5000);assert.deepEqual(paint,[1],'Held drawings must stay visible');
up();tick(6000);assert.deepEqual(paint,[1]);
tick(7250);assert.equal(paint[0],.5,'The released stroke must fade smoothly');
tick(8001);assert.deepEqual(paint,[]);assert.equal(frames.size,0,'Stop animation once the last stroke expires');

$('laser-duration').value='1';$('laser-duration').emit('input');
assert.equal($('laser-duration-value').textContent,'1 s');
assert.equal(storage.has('document-reader-laser-duration'),false,'Trail changes apply only to the current session');
draw();up();tick(8300);draw(2);tick(10000);
assert.deepEqual(paint,[1,1],'A new held stroke keeps the entire sketch visible past the old deadline');
up(2);tick(10750);assert.deepEqual(paint,[.5,.5],'All strokes fade together after the last release');
draw(2);tick(12000);assert.deepEqual(paint,[1,1,1],'Drawing during a fade restores the entire sketch');
up(2);tick(13001);assert.equal(paint.length,0);
// Expiry must also be respected if a new pointer arrives before the next frame.
draw();up();now=14002;draw(2);tick(14003);
assert.deepEqual(paint,[1],'A new sketch must not revive strokes whose timer already expired');
up(2);tick(15004);assert.equal(paint.length,0);
// A real quick click releases at the same position before the first paint.
const beforeClick=fills;
canvas.emit('pointerdown',{button:0,pointerId:3,clientX:10,clientY:10});
canvas.emit('pointerup',{pointerId:3,clientX:10,clientY:10});
tick(15005);assert.equal(fills,beforeClick+1,'A stationary click must paint a filled dot, not a zero-length path');
assert.deepEqual(paint,[1]);state('laser.clear()');
canvas.emit('pointerdown',{button:0,pointerId:3,clientX:10,clientY:10});
tick(15010);assert.equal(paint.length,1,'A click must draw a visible dot');
canvas.emit('pointercancel',{pointerId:3});tick(16100);assert.equal(paint.length,0);
assert.equal(canvas.captures.size,0);

draw();tick(16110);canvas.parentElement.emit('scroll');assert.equal(paint.length,0);assert.equal(canvas.captures.size,0);
draw();tick(16120);resize();assert.equal(paint.length,0);
draw();tick(16130);window.emit('blur');assert.equal(paint.length,0);
draw();tick(16140);document.emit('keydown',{key:'Escape'});
assert.equal(canvas.hidden,true);assert.equal(button.attributes['aria-pressed'],'false');
assert.equal(paint.length,0);
button.emit('click');draw();tick(16150);state('laser.setAvailable(false)');
assert.equal(button.disabled,true);assert.equal(canvas.hidden,true);assert.equal(paint.length,0);
button.emit('click');assert.equal(canvas.hidden,true,'Unavailable views must not enable the laser');

state('laser.setAvailable(true)');button.emit('click');
for(const id of ['image-view','text-view','html-view'])$(id).hidden=true;
draw();tick(16160);const wheel=canvas.emit('wheel',{deltaX:0,deltaY:50,deltaMode:0});
assert.equal(wheel.defaultPrevented,true);assert.equal($('viewerContainer').scrollTop,50);assert.equal(paint.length,0);
$('viewerContainer').addEventListener('wheel',event=>{if(event.ctrlKey)event.preventDefault();});
canvas.emit('wheel',{deltaX:0,deltaY:10,deltaMode:0,ctrlKey:true});
assert.equal($('viewerContainer').scrollTop,50,'Pinch zoom must not also scroll');

// Slide-mode drawing listens behind the document, leaving interactive controls untouched.
state('laser.setPresentation(true)');
assert.equal(canvas.classes.has('active'),false,'Slide mode retains its presentation marker');
const blank={closest:()=>null},control={closest:()=>({closest:()=>null,querySelector:()=>null})};
const nativeClick=canvas.parentElement.emit('pointerdown',{target:control,button:0,pointerId:4,clientX:20,clientY:20});
assert.equal(nativeClick.defaultPrevented,undefined);assert.equal(canvas.captures.size,0);
canvas.parentElement.emit('pointerdown',{target:blank,button:0,pointerId:5,clientX:20,clientY:20});
tick(16170);assert.ok(paint.length>0);up(5);
state('laser.setPresentation(false)');
assert.equal(canvas.classes.has('active'),true,'Restore the previous drawing-tool setting');
$('laser-duration').value='0.3';$('laser-duration').emit('input');
assert.equal($('laser-duration-value').textContent,'0.3 s');assert.equal(storage.has('document-reader-laser-duration'),false);
draw();up();tick(16400);assert.ok(paint[0]>0&&paint[0]<1,'Fractional lifetimes fade at sub-second precision');
tick(16471);assert.equal(paint.length,0);
// Double-press near a tap converts only that tap into a live rectangle.
state('laser.clear()');$('laser-duration').value='1';$('laser-duration').emit('input');
function press(x,y){canvas.emit('pointerdown',{button:0,pointerId:9,clientX:x,clientY:y});}
function move(x,y){canvas.emit('pointermove',{pointerId:9,clientX:x,clientY:y});}
function release(x,y){canvas.emit('pointerup',{pointerId:9,clientX:x,clientY:y});}
now=20000;press(100,100);release(100,100);now=20150;press(105,103);move(300,240);tick(20160);
assert.deepEqual(rectangles,[[100,100,200,140]],'A nearby double press previews a rectangle from the first corner');
assert.equal(paint.length,1,'The first tap is replaced, not left as an extra dot');
release(300,240);tick(20910);assert.deepEqual(paint,[.5],'Rectangles share the inactivity fade');tick(21161);assert.equal(paint.length,0);
state('laser.clear()');now=22000;press(400,300);release(400,300);now=22100;press(398,302);move(200,100);release(200,100);tick(22101);
assert.deepEqual(rectangles,[[200,100,200,200]],'Rectangles also work in the reverse diagonal');
state('laser.clear()');now=23000;press(100,100);release(100,100);now=23100;press(150,150);move(200,200);release(200,200);tick(23101);assert.equal(rectangles.length,0,'Distant taps keep freehand drawing');
state('laser.clear()');now=24000;press(100,100);release(100,100);now=24500;press(100,100);move(200,200);release(200,200);tick(24501);assert.equal(rectangles.length,0,'A late second press is a normal stroke');
state('laser.clear()');now=25000;press(100,100);move(150,150);release(100,100);now=25100;press(100,100);move(200,200);release(200,200);tick(25101);assert.equal(rectangles.length,0,'Returning a freehand stroke to its start is not a tap');
state('laser.clear()');now=26000;press(100,100);release(100,100);state('laser.clear()');now=26100;press(100,100);move(200,200);release(200,200);tick(26101);assert.equal(rectangles.length,0,'Clearing the layer resets the double-press gesture');
storage.set('document-reader-laser-duration','15');state('setupLaser()');
assert.equal(Number($('laser-duration').value),1,'Old saved durations do not override the one-second default');
storage.set('document-reader-laser-duration','0.7');state('setupLaser()');
assert.equal(Number($('laser-duration').value),1,'Every new session starts with one second');
console.log('PASS: double-press rectangles, tolerance/direction/reset guards, shared inactivity timer, whole-sketch hold/fade/expiry, continuation during fading, expired-sketch isolation, dot/cancel/capture, clearing, controls, settings and wheel forwarding.');
