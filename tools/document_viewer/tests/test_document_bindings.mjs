import assert from 'node:assert/strict';
import {setupDocumentBindings} from '../document_bindings.mjs';

class Target {
  listeners=new Map();dataset={};attributes={};hidden=false;disabled=false;textContent='';tagName='BODY';isContentEditable=false;
  addEventListener(type,callback){const values=this.listeners.get(type)||new Set();values.add(callback);this.listeners.set(type,values);}
  removeEventListener(type,callback){this.listeners.get(type)?.delete(callback);if(!this.listeners.get(type)?.size)this.listeners.delete(type);}
  dispatch(type,event={}){for(const callback of [...this.listeners.get(type)||[]])callback(event);}
  setAttribute(key,value){this.attributes[key]=value;}
  getAttribute(key){return this.attributes[key];}
  contains(target){return target===this||target?.parentElement===this;}
  closest(){return this.isContentEditable||['INPUT','TEXTAREA','SELECT','VIDEO','AUDIO'].includes(this.tagName)?this:null;}
  click(){if(!this.disabled)this.dispatch('click');}
}
class Storage {
  values=new Map();writes=0;failRead=false;failWrite=false;
  getItem(key){if(this.failRead)throw Error('Storage disabled');return this.values.get(key)??null;}
  setItem(key,value){if(this.failWrite)throw Error('Storage read only');this.writes++;this.values.set(key,value);}
}
const KEY='presenter-document-bindings',A={id:'a',title:'Alpha'},B={id:'b',title:'Beta'},C={id:'c',title:'Gamma'};
const tick=()=>new Promise(setImmediate);
function fixture(storage=new Storage(),activate){
  const window=new Target(),document=new Target(),body=new Target(),button=new Target(),notice=new Target(),message=new Target();
  window.localStorage=storage;document.defaultView=window;document.focused=true;document.hidden=false;document.activeElement=body;document.hasFocus=()=>document.focused;
  let modal=false;document.querySelector=()=>modal?{}:null;button.ownerDocument=document;button.tagName='BUTTON';
  const state={active:A,documents:[A,B,C],opened:[]};let controller;
  controller=setupDocumentBindings({button,notice,message,current:()=>state.active,documents:()=>state.documents,
    activate:activate?((doc,isCurrent)=>activate(doc,isCurrent,state,controller)):async(doc,isCurrent)=>{if(isCurrent()){state.active=doc;state.opened.push(doc.id);controller.sync();}}});
  const key=(value,options={})=>{
    const event={key:value,target:document.activeElement,defaultPrevented:false,repeat:false,isComposing:false,ctrlKey:false,metaKey:false,altKey:false,
      preventDefault(){this.defaultPrevented=true;},stopImmediatePropagation(){this.stopped=true;},...options};
    document.dispatch('keydown',event);return event;
  };
  const select=doc=>{state.active=doc;controller.sync();};
  const bind=(doc,value)=>{select(doc);button.click();const event=key(value);assert.equal(event.defaultPrevented,true);};
  return {window,document,body,button,notice,message,storage,state,controller,key,select,bind,modal(value){modal=value;},destroy(){controller.destroy();}};
}
function records(storage){return JSON.parse(storage.getItem(KEY)||'{"bindings":[]}').bindings;}

// There is no automatic numeric mapping; only explicit captures create shortcuts.
{
  const f=fixture();assert.equal(f.button.textContent,'Bind');assert.equal(f.storage.writes,0);
  assert.equal(f.key('1').defaultPrevented,false);assert.equal(f.state.active,A);
  f.bind(A,'K');assert.equal(f.button.textContent,'Bind · K');assert.equal(f.button.dataset.binding,'k');
  assert.deepEqual(records(f.storage),[{documentId:'a',key:'k'}]);
  f.select(B);assert.equal(f.key('k').stopped,true);await tick();assert.equal(f.state.active,A);
  f.bind(A,'ф');f.select(B);assert.equal(f.key('Ф').defaultPrevented,true);await tick();assert.equal(f.state.active,A);
  assert.equal(f.key('k').defaultPrevented,false,'Rebinding releases the previous key');
  f.destroy();
}

// Capture cancellation never changes existing bindings; Delete/Backspace are explicit removal.
{
  const f=fixture();f.bind(A,'a');const before=f.storage.getItem(KEY);
  f.button.click();assert.equal(f.button.getAttribute('aria-pressed'),'true');assert.match(f.message.textContent,/Press one/);
  assert.equal(f.key('Escape').stopped,true);assert.equal(f.storage.getItem(KEY),before);
  f.button.click();f.button.click();assert.equal(f.button.dataset.capturing,'false');assert.equal(f.storage.getItem(KEY),before);
  f.button.click();f.document.dispatch('pointerdown',{target:f.body});assert.equal(f.button.dataset.capturing,'false');
  f.button.click();f.document.dispatch('focusin',{target:f.body});assert.equal(f.button.dataset.capturing,'false');
  f.button.click();f.select(B);assert.equal(f.button.dataset.capturing,'false');assert.equal(f.storage.getItem(KEY),before);
  f.select(A);f.button.click();f.key('Backspace');assert.deepEqual(records(f.storage),[]);assert.match(f.message.textContent,/removed/);
  f.bind(A,'3');f.button.click();f.key('Delete');assert.deepEqual(records(f.storage),[]);
  f.destroy();
}

// Assignment steals one key atomically and leaves one shortcut per document.
{
  const f=fixture();f.bind(A,'1');f.bind(B,'2');const writes=f.storage.writes;f.bind(B,'1');
  assert.equal(f.storage.writes,writes+1);assert.deepEqual(records(f.storage),[{documentId:'b',key:'1'}]);
  assert.match(f.message.textContent,/removed from “Alpha”/);assert.equal(f.key('2').defaultPrevented,false);
  f.select(A);f.key('1');await tick();assert.equal(f.state.active,B);
  const storage=f.storage;f.destroy();const restored=fixture(storage);restored.key('1');await tick();assert.equal(restored.state.active,B);
  restored.state.documents=[A,C];restored.select(A);assert.equal(restored.key('1').defaultPrevented,false,'Missing document does not consume its key');
  restored.state.documents.push(B);restored.key('1');await tick();assert.equal(restored.state.active,B,'Undo/reopen under the same ID restores the shortcut');
  restored.destroy();
}

// Typing, dialogs, composition, repeat, modified keys and reserved navigation stay native.
{
  const f=fixture();f.bind(A,'x');f.select(B);
  for(const tagName of ['INPUT','TEXTAREA','SELECT','VIDEO','AUDIO']){
    const input=new Target();input.tagName=tagName;f.document.activeElement=input;
    assert.equal(f.key('x').defaultPrevented,false,tagName);
  }
  f.document.activeElement=new Target();f.document.activeElement.isContentEditable=true;assert.equal(f.key('x').defaultPrevented,false);
  f.document.activeElement=f.body;
  const input=new Target();input.tagName='INPUT';assert.equal(f.key('x',{target:input}).defaultPrevented,false);
  f.modal(true);assert.equal(f.key('x').defaultPrevented,false);f.modal(false);
  for(const options of [{ctrlKey:true},{metaKey:true},{altKey:true},{repeat:true},{isComposing:true},{keyCode:229}])assert.equal(f.key('x',options).defaultPrevented,false);
  const prevented=f.key('x',{defaultPrevented:true});assert.equal(prevented.stopped,undefined);
  for(const key of ['Escape','ArrowLeft','ArrowRight','ArrowUp','ArrowDown','PageUp','PageDown',' ','Enter','Tab','Backspace','Delete','Dead'])assert.equal(f.key(key).defaultPrevented,false,key);
  f.button.click();for(const key of ['ArrowLeft',' ','Enter'])assert.equal(f.key(key).defaultPrevented,false,'Capture preserves '+key);
  f.key('Escape');
  f.document.focused=false;assert.equal(f.key('x').defaultPrevented,false);f.document.focused=true;
  f.document.hidden=true;f.document.dispatch('visibilitychange');assert.equal(f.key('x').defaultPrevented,false);f.document.hidden=false;f.document.dispatch('visibilitychange');
  f.key('x');await tick();assert.equal(f.state.active,A);
  f.destroy();
}

function deferred(){let resolve;const promise=new Promise(done=>resolve=done);return {promise,resolve};}
// Async preparation cannot let an old request override the latest key, including a no-op key.
{
  const gates=new Map();const f=fixture(new Storage(),async(doc,isCurrent,state,controller)=>{
    const gate=deferred();gates.set(doc.id,gate);await gate.promise;
    if(isCurrent()){state.active=doc;state.opened.push(doc.id);controller.sync();}
  });
  f.bind(A,'1');f.bind(B,'2');f.bind(C,'3');f.select(A);
  f.key('2');f.key('3');gates.get('c').resolve();await tick();gates.get('b').resolve();await tick();assert.equal(f.state.active,C);assert.deepEqual(f.state.opened,['c']);
  f.select(A);f.key('2');f.key('1');gates.get('b').resolve();await tick();assert.equal(f.state.active,A,'Current document key cancels a stale queued switch');
  f.key('2');f.document.focused=false;f.window.dispatch('blur');gates.get('b').resolve();await tick();assert.equal(f.state.active,A,'Window blur cancels queued activation');
  f.document.focused=true;f.window.dispatch('focus');f.key('2');f.destroy();gates.get('b').resolve();await tick();assert.equal(f.state.active,A,'Destroy cancels queued activation');
  assert.equal(f.document.listeners.size,0);assert.equal(f.window.listeners.size,0);assert.equal(f.button.listeners.size,0);
}

// Invalid/blocked storage stays usable for this session and is never silently overwritten.
{
  const invalid=new Storage();invalid.values.set(KEY,'not JSON');
  const unreadable=new Storage();unreadable.failRead=true;
  const readonly=new Storage();readonly.failWrite=true;
  for(const storage of [invalid,unreadable,readonly,false]){
    const f=fixture(storage);f.bind(A,'!');assert.match(f.message.textContent,/session only/);
    f.select(B);f.key('!');await tick();assert.equal(f.state.active,A);
    if(storage===invalid)assert.equal(storage.writes,0);
    f.destroy();
  }
}

// The storage bound must never allow a new assignment to invalidate every saved record.
{
  const storage=new Storage();storage.values.set(KEY,JSON.stringify({version:1,bindings:Array.from({length:512},(_,index)=>({documentId:'saved'+index,key:String.fromCodePoint(0x3400+index)}))}));
  const before=storage.getItem(KEY),f=fixture(storage);f.bind(A,'!');
  assert.equal(storage.getItem(KEY),before);assert.equal(storage.writes,0);assert.match(f.message.textContent,/limit reached/);f.destroy();
}

// Cross-tab updates and removals are adopted, with malformed updates failing safely.
{
  const f=fixture();f.bind(A,'a');
  const update=JSON.stringify({version:1,bindings:[{documentId:'b',key:'B'}]});
  f.window.dispatch('storage',{key:KEY,newValue:update,storageArea:new Storage()});assert.equal(f.key('b').defaultPrevented,false);
  f.window.dispatch('storage',{key:KEY,newValue:update,storageArea:f.storage});f.key('B');await tick();assert.equal(f.state.active,B);assert.equal(f.button.dataset.binding,'b');
  f.window.dispatch('storage',{key:KEY,newValue:'broken',storageArea:f.storage});assert.match(f.message.textContent,/session only/);f.select(A);f.key('b');await tick();assert.equal(f.state.active,B);
  f.window.dispatch('storage',{key:null,newValue:null,storageArea:f.storage});assert.equal(f.button.textContent,'Bind');assert.equal(f.key('b').defaultPrevented,false);
  f.destroy();
}
console.log('PASS: explicit bindings, cancellation/removal/conflicts, typing and native-key guards, persistence/cross-tab sync, async latest-wins/blur races, storage failures and cleanup.');
