// Pending image requests must never hold the document refresh lock forever.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../app.mjs',import.meta.url),'utf8');
const timers=new Map(),images=[];let nextTimer=0;
class Image {
  constructor(){images.push(this);}
  removeAttribute(name){if(name==='src')this.src='';}
}
const context=vm.createContext({Image,setTimeout(callback){timers.set(++nextTimer,callback);return nextTimer;},clearTimeout:id=>timers.delete(id)});
vm.runInContext(source.slice(source.indexOf('let previewImageLoad='),source.indexOf('function setupPresentation()')),context);
const first=vm.runInContext("loadPreviewImage('/first.gif')",context);
const cancelled=assert.rejects(first,/cancelled/);
const second=vm.runInContext("loadPreviewImage('/second.gif')",context);
await cancelled;assert.equal(images[0].src,'');assert.equal(timers.size,1);
images[1].onload();assert.equal(await second,images[1]);assert.equal(timers.size,0);
const stalled=vm.runInContext("loadPreviewImage('/never-finishes.gif')",context);
const timedOut=assert.rejects(stalled,/timed out/);[...timers.values()][0]();await timedOut;
assert.equal(vm.runInContext('previewImageLoad',context),null);assert.equal(timers.size,0);
const failed=vm.runInContext("loadPreviewImage('/bad.gif')",context);
const failure=assert.rejects(failed,/Could not load/);images.at(-1).onerror();await failure;
assert.equal(timers.size,0);
const retry=vm.runInContext("loadPreviewImage('/retry.gif')",context);images.at(-1).onload();await retry;
assert.equal(vm.runInContext('previewImageLoad',context),null);
console.log('PASS: decoded image reuse, cancelling a pending image, timeout/error cleanup and successful retry.');

// Cancelling before the image request exists must also work: PDF scripting
// teardown yields, and a selection can change during that await.
let finishTeardown,imageLoads=0;
const stale=vm.createContext({generation:1,pdf:{scriptingGate:{enabled:true},scripts:{setDocument:()=>new Promise(resolve=>{finishTeardown=resolve;})}},loadPreviewImage(){imageLoads++;}});
vm.runInContext(source.slice(source.indexOf('async function displayOther('),source.indexOf('async function refresh()')),stale);
const oldSelection=vm.runInContext("displayOther({revision:'r'},{id:'old',kind:'image'},1)",stale);
stale.generation=2;finishTeardown();assert.equal(await oldSelection,false);assert.equal(imageLoads,0);
console.log('PASS: changing selection during PDF scripting teardown does not start a stale image request.');
