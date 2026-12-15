// Slide-mode lifecycle regressions with no real documents or browser windows.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

class Element {
  listeners=new Map();classes=new Set();attributes={};hidden=false;disabled=false;
  classList={add:name=>this.classes.add(name),remove:name=>this.classes.delete(name)};
  addEventListener(type,handler){this.listeners.set(type,handler);}
  setAttribute(name,value){this.attributes[name]=value;}
  focus(){}blur(){}
  emit(type,props={}){const event={type,...props,preventDefault(){this.defaultPrevented=true;},stopPropagation(){this.propagationStopped=true;}};this.listeners.get(type)?.(event);return event;}
}
const source=fs.readFileSync(new URL('../app.mjs',import.meta.url),'utf8');
const nodes=new Map(),$=id=>{if(!nodes.has(id))nodes.set(id,new Element());return nodes.get(id);};
const document=new Element();document.body=new Element();
const surface=new Element();$('viewerContainer').parentElement=surface;
let rejectFullscreen=false;
document.documentElement={async requestFullscreen(){if(rejectFullscreen)throw Error('Fullscreen denied');document.fullscreenElement=this;viewer.currentPageNumber--;document.emit('fullscreenchange');}};
document.exitFullscreen=async()=>{document.fullscreenElement=null;document.emit('fullscreenchange');};
let laser=false,saved=0,errors=0,now=0;
const viewer={currentPageNumber:7,pagesCount:20,currentScaleValue:'1.5',scrollMode:0,spreadMode:2,presentationModeState:1,
  update(){},scrollPageIntoView({pageNumber}){this.currentPageNumber=pageNumber;}};
const context=vm.createContext({$,document,pdf:{viewer},selected:{id:'test'},loadedId:'test',generation:0,restoring:false,
  performance:{now:()=>now},
  laser:{setPresentation(value){laser=value;}},syncZoomControls(){},saveState(){saved++;},positionSlideReview(){},
  notify(message){assert.equal(message,'Could not enter slide mode');errors++;},
  ResizeObserver:class{observe(){}},requestAnimationFrame:callback=>callback()});
vm.runInContext(source.slice(source.indexOf('function setupPresentation()'),source.indexOf('const slideReviewCache=')),context);
const active=()=>vm.runInContext('presentation.active',context);
await $('present').listeners.get('click')();
assert.equal(active(),true);assert.equal(laser,true);assert.ok(document.body.classes.has('presenting'));
assert.equal(viewer.currentPageNumber,7);assert.equal(viewer.currentScaleValue,'page-fit');
assert.equal(viewer.scrollMode,3);assert.equal(viewer.spreadMode,0);
assert.equal(vm.runInContext('presentation.readingZoom',context),'1.5');
const wheel=(deltaY,extra={})=>surface.emit('wheel',{deltaY,deltaX:0,deltaMode:0,...extra});
assert.equal(wheel(0).defaultPrevented,true);
assert.equal(wheel(0).propagationStopped,true,'The original event is handled above the laser/control layers');
wheel(1);wheel(120);assert.equal(viewer.currentPageNumber,7,'Two signals never change the slide, even with a large delta');
wheel(1,{deltaMode:1});assert.equal(viewer.currentPageNumber,8,'Exactly the third signal advances one slide');
now=50;wheel(120);wheel(120);wheel(120);assert.equal(viewer.currentPageNumber,8,'Momentum during cooldown cannot skip slides or prefill the counter');
now=500;wheel(-1);wheel(-1);assert.equal(viewer.currentPageNumber,8);wheel(-1);assert.equal(viewer.currentPageNumber,7);
now=1000;wheel(1);wheel(1);wheel(-1);wheel(-1);assert.equal(viewer.currentPageNumber,7,'Reversing direction starts a new three-signal sequence');
wheel(-1);assert.equal(viewer.currentPageNumber,6);
now=1500;wheel(1);wheel(1);now=2601;wheel(1);assert.equal(viewer.currentPageNumber,6,'A pause discards the previous partial sequence');
wheel(1);wheel(1);assert.equal(viewer.currentPageNumber,7);
now=3000;wheel(1);wheel(1);wheel(1,{ctrlKey:true});wheel(20,{deltaX:80});wheel(1);wheel(1);
assert.equal(viewer.currentPageNumber,7,'Pinch/horizontal gestures reset the partial sequence and never count as signals');
wheel(1);assert.equal(viewer.currentPageNumber,8);
now=4000;viewer.currentPageNumber=1;wheel(-120);wheel(-120);wheel(-120);assert.equal(viewer.currentPageNumber,1);
now=5000;viewer.currentPageNumber=20;wheel(120);wheel(120);wheel(120);assert.equal(viewer.currentPageNumber,20);
now=6000;viewer.currentPageNumber=5;wheel(1);wheel(1);vm.runInContext('presentation.resetWheelSignals()',context);
wheel(1);assert.equal(viewer.currentPageNumber,5,'Other navigation discards an unfinished wheel sequence');
viewer.currentPageNumber=9;
document.emit('keydown',{key:'Escape'});await Promise.resolve();await Promise.resolve();await Promise.resolve();
assert.equal(active(),false);assert.equal(laser,false);assert.equal(document.fullscreenElement,null);
assert.equal(viewer.currentPageNumber,9,'Leaving slides keeps the current page');
assert.equal(viewer.currentScaleValue,'1.5');assert.equal(viewer.scrollMode,0);assert.equal(viewer.spreadMode,2);
assert.ok(!document.body.classes.has('presenting'));assert.ok(saved>0);

rejectFullscreen=true;await $('present').listeners.get('click')();
assert.equal(active(),false);assert.equal(errors,1);assert.equal(laser,false);
rejectFullscreen=false;await $('present').listeners.get('click')();
await document.exitFullscreen();assert.equal(active(),false,'Browser-level fullscreen exit restores the reader');

// Returning the toolbar and resizing the fullscreen viewport can finish later
// than restore(); keep the last slide anchored after that resize.
await $('present').listeners.get('click')();viewer.currentPageNumber=19;
const nativeExit=document.exitFullscreen;
let releaseExit;
document.exitFullscreen=()=>new Promise(resolve=>{releaseExit=()=>{viewer.currentPageNumber=18;nativeExit().then(resolve);};});
const pendingExit=vm.runInContext('presentation.exit()',context);
releaseExit();await pendingExit;
assert.equal(viewer.currentPageNumber,19,'The retained slide is reanchored after asynchronous fullscreen resize');

await $('present').listeners.get('click')();viewer.currentPageNumber=15;
const staleExit=vm.runInContext('presentation.exit()',context);
context.generation++;context.selected={id:'other'};context.loadedId='other';
releaseExit();await staleExit;
assert.equal(viewer.currentPageNumber,18,'A stale fullscreen exit must not reanchor a newer document');
context.selected={id:'test'};context.loadedId='test';document.exitFullscreen=nativeExit;

// Existing fullscreen belongs to the user; entering/leaving slide layout preserves it.
document.fullscreenElement=document.documentElement;await $('present').listeners.get('click')();
await vm.runInContext('presentation.exit()',context);assert.equal(document.fullscreenElement,document.documentElement);
assert.equal(active(),false);
console.log('PASS: slide lifecycle, exact three-signal wheel threshold, magnitude independence, reversal/pause/noise resets, cooldown, boundaries and fullscreen recovery.');
