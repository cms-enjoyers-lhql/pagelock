import assert from 'node:assert/strict';
import {setupPageLocks} from '../page_locks.mjs';

class Node {
  listeners=new Map();children=[];attributes={};dataset={};parentElement=null;hidden=false;disabled=false;
  constructor(ownerDocument){this.ownerDocument=ownerDocument;}
  addEventListener(type,listener){this.listeners.set(type,listener);}
  removeEventListener(type){this.listeners.delete(type);}
  setAttribute(name,value){this.attributes[name]=value;}
  getAttribute(name){return this.attributes[name];}
  append(node){node.remove();this.children.push(node);node.parentElement=this;}
  remove(){if(this.parentElement)this.parentElement.children=this.parentElement.children.filter(child=>child!==this);this.parentElement=null;}
  contains(node){return this===node||this.children.some(child=>child.contains(node));}
  querySelectorAll(){return this.children.filter(child=>child.dataset.pageNumber);}
  getBoundingClientRect(){return this.bounds||{top:0,bottom:700,left:0,right:900};}
}
const window=new Node(),frames=new Map();let frameId=0;
window.requestAnimationFrame=callback=>{frames.set(++frameId,callback);return frameId;};window.cancelAnimationFrame=id=>frames.delete(id);
let observed=false;window.MutationObserver=class{constructor(callback){this.callback=callback;}observe(){observed=true;}disconnect(){observed=false;}};
const document={defaultView:window,createElement:()=>new Node(document)};
const viewer=new Node(document),container=new Node(document);
for(let page=1;page<=3;page++){
  const node=new Node(document);node.dataset.pageNumber=String(page);node.bounds={top:(page-1)*350,bottom:page*350,left:0,right:500};viewer.append(node);
}
let active={doc:{id:'ordinary'},revision:'first',page:1,presenting:false},revision=2,locks=new Map([[2,true]]),calls=[],pending=null;
const responses=(pages,value=active)=>({enabled:true,mode:'page',review_revision:revision,pages:pages.map(page=>({enabled:true,mode:value.doc.id==='legacy'?'slide':'page',page,label:String(page),slide_id:'p'+page,locked:locks.get(page)||false,source_matches:true,review_revision:revision}))});
async function request(url,options={}){
  calls.push({url,options});
  if(options.method==='POST'){
    const body=JSON.parse(options.body);
    assert.equal(body.expected_review_revision,revision);revision++;locks.set(body.page,body.locked);
    return responses([body.page]).pages[0];
  }
  const pages=new URL(url,'http://localhost').searchParams.get('pages').split(',').map(Number);
  if(pending)return pending.promise;
  return responses(pages);
}
let credentialGate=null,status=[];
const controller=setupPageLocks({container,viewer,context:()=>active,request,credentials:async()=>{if(credentialGate)await credentialGate;return 'csrf';},onStatus:(...value)=>status.push(value)});
const buttons=()=>viewer.children.map(page=>page.children[0]);
controller.sync();assert.equal(buttons().length,3);assert.ok(buttons().every(button=>button.disabled&&button.getAttribute('aria-pressed')==='mixed'));
await controller.refresh();
assert.equal(calls.length,1);assert.match(calls[0].url,/pages=1%2C2/);
assert.equal(buttons()[0].getAttribute('aria-pressed'),'false');assert.equal(buttons()[1].getAttribute('aria-pressed'),'true');assert.equal(buttons()[2].getAttribute('aria-pressed'),'mixed');
await controller.toggle(2);await new Promise(setImmediate);
assert.equal(locks.get(2),false);assert.equal(buttons()[1].getAttribute('aria-pressed'),'false');assert.equal(active.page,1,'Clicking another page lock must not navigate');
assert.equal(JSON.parse(calls.find(call=>call.options.method==='POST').options.body).page,2);
assert.equal(calls.find(call=>call.options.method==='POST').options.headers['X-Document-Token'],'csrf');
const originalButton=buttons()[0];originalButton.remove();controller.sync();assert.equal(buttons()[0],originalButton,'PDF.js page teardown must reattach the same control');
controller.sync();assert.equal(viewer.children[0].children.length,1,'No duplicated lock after rerender');

function deferred(){let resolve;const promise=new Promise(done=>resolve=done);return {promise,resolve};}
// A read started for one document cannot paint the next document, even if a transport ignores abort.
pending=deferred();const oldRead=controller.refresh(true),oldCall=calls.at(-1);active={doc:{id:'other'},revision:'second',page:1,presenting:false};controller.sync();
assert.equal(oldCall.options.signal.aborted,true);
pending.resolve(responses([1,2],{doc:{id:'ordinary'}}));pending=null;await oldRead;
assert.ok(buttons().every(button=>button.getAttribute('aria-pressed')==='mixed'));
locks=new Map();await controller.refresh();assert.equal(buttons()[1].getAttribute('aria-pressed'),'false');assert.equal(buttons()[0].dataset.documentId,'other');

// A document switch while credentials refresh cancels the queued write.
credentialGate=deferred();const gate=credentialGate,postCount=calls.filter(call=>call.options.method==='POST').length;
const oldWrite=controller.toggle(1);active={doc:{id:'third'},revision:'third',page:1,presenting:false};controller.sync();gate.resolve();credentialGate=null;await oldWrite;
assert.equal(calls.filter(call=>call.options.method==='POST').length,postCount);
await controller.refresh();

// A late pre-mutation GET must not replace the successful mutation's state.
pending=deferred();const late=pending,lateRead=controller.refresh(true);pending=null;
await controller.toggle(1);await new Promise(setImmediate);assert.equal(buttons()[0].getAttribute('aria-pressed'),'true');
late.resolve({enabled:true,pages:[{enabled:true,mode:'page',page:1,label:'1',locked:false,review_revision:1},{enabled:true,mode:'page',page:2,label:'2',locked:false,review_revision:1}]});await lateRead;
assert.equal(buttons()[0].getAttribute('aria-pressed'),'true');

active.presenting=true;const count=calls.length;await controller.refresh(true);await controller.toggle(1);assert.equal(calls.length,count,'Presentation mode keeps locks passive');
active.presenting=false;
controller.destroy();assert.equal(observed,false);assert.equal(viewer.listeners.size,0);assert.equal(container.listeners.size,0);assert.equal(window.listeners.size,0);assert.ok(viewer.children.every(page=>!page.children.length));
console.log('PASS: per-page controls, visible-page batches, toggle without navigation, teardown repair, stale GET/POST isolation, presentation mode and cleanup.');
