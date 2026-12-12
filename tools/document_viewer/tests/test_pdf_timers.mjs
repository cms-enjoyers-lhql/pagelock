// The sandbox's PDF intervals use display-clock callbacks, not window intervals.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../app.mjs',import.meta.url),'utf8');
let now=0,nextFrame=0,calls=0,clearedNative=0;
const frames=new Map(),errors=[];
const host={performance:{now:()=>now},console:{error:error=>errors.push(error.message)},
  setInterval(){throw Error('Native interval unavailable');},
  clearInterval(){clearedNative++;},clearTimeout(){clearedNative++;},
  requestAnimationFrame(callback){frames.set(++nextFrame,callback);return nextFrame;},cancelAnimationFrame:id=>frames.delete(id)};
const context=vm.createContext({host});
vm.runInContext(source.slice(source.indexOf('function createPdfTimerHost('),source.indexOf('function createPdfScripting(')),context);
const timers=vm.runInContext('createPdfTimerHost(host)',context);
function tick(time){now=time;const pending=[...frames.values()];frames.clear();for(const callback of pending)callback(now);}
const id=timers.window.setInterval(()=>calls++,1000/24);
tick(40);assert.equal(calls,0);tick(50);tick(90);tick(130);assert.equal(calls,3);
tick(3000);assert.equal(calls,4,'A delayed/hidden render must not generate a backlog of callbacks');
timers.window.clearInterval(id);tick(4000);assert.equal(calls,4);assert.equal(frames.size,0);
const cancelled=timers.window.setInterval(()=>calls++,40);timers.window.clearTimeout(cancelled);
tick(5000);assert.equal(calls,4,'Destroy cleanup may cancel an interval via clearTimeout');
const self=timers.window.setInterval(()=>{calls++;timers.window.clearInterval(self);},10);
tick(5020);tick(5040);assert.equal(calls,5);
timers.window.setInterval(()=>{throw Error('Callback failed');},10);tick(5060);assert.deepEqual(errors,['Callback failed']);
timers.destroy();tick(5100);assert.equal(frames.size,0);assert.throws(()=>timers.window.setInterval(()=>{},10),/closed/);
timers.window.clearTimeout(42);assert.equal(clearedNative,1,'Ordinary timeout IDs still use the native host');
console.log('PASS: PDF interval cadence without native timers, cancellation, self-cancellation, callback errors, hidden-tab recovery and sandbox cleanup.');
