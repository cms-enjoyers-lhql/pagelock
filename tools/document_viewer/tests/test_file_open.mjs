import assert from 'node:assert/strict';
import {setupPdfOpening,MAX_PDF_BYTES} from '../file_open.mjs';
class Target {
  listeners=new Map();hidden=true;disabled=false;value='';clicks=0;files=[];
  addEventListener(type,callback){const list=this.listeners.get(type)||[];list.push(callback);this.listeners.set(type,list);}
  removeEventListener(type,callback){this.listeners.set(type,(this.listeners.get(type)||[]).filter(item=>item!==callback));}
  dispatch(type,extra={}){const event={key:'',preventDefault(){this.prevented=true;},stopPropagation(){this.stopped=true;},...extra};for(const callback of this.listeners.get(type)||[])callback(event);return event;}
  click(){this.clicks++;if(!this.disabled)this.dispatch('click');}
}
globalThis.window=new Target();
const button=new Target(),input=new Target(),surface=new Target(),overlay=new Target(),notice=new Target();
let prepared=0,credentials=0,requests=[],opened=[],rejectNext=false;
const opener=setupPdfOpening({button,input,surface,overlay,notice,prepare:async()=>{prepared++;},credentials:async()=>{credentials++;return {token:'test-token'};},onOpen:async value=>opened.push(value),fetchFile:async(url,options)=>{
  requests.push({url,options});if(rejectNext){rejectNext=false;throw Error('Network unavailable');}
  return {ok:true,json:async()=>({id:'pdf-'+opened.length})};
}});
const pdf=name=>Object.assign(new Blob(['%PDF-1.7\nvalid synthetic upload\n%%EOF\n'],{type:'application/pdf'}),{name});
const settle=async()=>{for(let i=0;opener.busy&&i<100;i++)await new Promise(resolve=>setTimeout(resolve,2));assert.equal(opener.busy,false);};
button.click();assert.equal(input.clicks,1,'Open invokes a native file input');
input.files=[pdf('Example.PDF')];input.dispatch('change');await settle();
assert.equal(opened.length,1);assert.equal(input.value,'');assert.equal(prepared,1);assert.equal(credentials,1);
assert.equal(requests[0].url,'/api/open-pdf');assert.equal(requests[0].options.headers['X-Document-Token'],'test-token');
assert.equal(requests[0].options.headers['X-PDF-Name'],'Example.PDF');assert.ok(requests[0].options.body instanceof Blob);
assert.equal('Content-Length' in requests[0].options.headers,false,'The browser streams the File body with its own length');
const keyboard=surface.dispatch('keydown',{ctrlKey:true,key:'o'});assert.equal(keyboard.prevented,true);assert.equal(input.clicks,2);
input.files=[];input.dispatch('change');await settle();assert.equal(requests.length,1,'Cancel is harmless');
const transfer={types:['Files'],files:[pdf('First.pdf'),pdf('Second.pdf')],items:[]};
surface.dispatch('dragenter',{dataTransfer:transfer});surface.dispatch('dragenter',{dataTransfer:transfer});assert.equal(overlay.hidden,false);
surface.dispatch('dragleave');assert.equal(overlay.hidden,false,'Nested leave does not hide the drop target early');
const over=surface.dispatch('dragover',{dataTransfer:transfer});assert.equal(over.prevented,true);assert.equal(transfer.dropEffect,'copy');
const drop=surface.dispatch('drop',{dataTransfer:transfer});await settle();assert.equal(drop.prevented,true);assert.equal(drop.stopped,true);assert.equal(overlay.hidden,true);assert.equal(opened.length,3);
const count=requests.length;
opener.enqueue([Object.assign(new Blob(['text']),{name:'note.txt'}),Object.assign(new Blob(['bad']),{name:'bad.pdf'}),{name:'large.pdf',size:MAX_PDF_BYTES+1}]);await settle();
assert.equal(requests.length,count,'Unsupported/invalid/oversized files never reach the server');assert.equal(notice.hidden,false);
const folderDrop=surface.dispatch('drop',{dataTransfer:{types:['Files'],items:[{kind:'file',webkitGetAsEntry:()=>({isDirectory:true})}],files:[pdf('fake.pdf')]}});await settle();
assert.equal(folderDrop.prevented,true);assert.equal(requests.length,count);assert.match(notice.textContent,/folders/);
rejectNext=true;opener.enqueue([pdf('Retry.pdf')]);await settle();assert.match(notice.textContent,/Network/);assert.equal(button.disabled,false);
opener.enqueue([pdf('Retry.pdf')]);await settle();assert.equal(opened.length,4,'A failed request does not block the next open');
const plain=surface.dispatch('dragover',{dataTransfer:{types:['text/plain']}});assert.equal(plain.prevented,undefined);
window.dispatch('pagehide');window.dispatch('pageshow');opener.enqueue([pdf('Restored.pdf')]);await settle();assert.equal(opened.length,5,'Restoring a cached browser page keeps file opening available');
opener.destroy();assert.equal((surface.listeners.get('drop')||[]).length,0);
for(const action of ['destroy','restore']){
  let resolveToken,posted=0;
  const delayed=setupPdfOpening({button:new Target(),input:new Target(),surface:new Target(),overlay:new Target(),notice:new Target(),credentials:()=>new Promise(resolve=>{resolveToken=resolve;}),onOpen(){},fetchFile:async()=>{posted++;return {ok:true,json:async()=>({})};}});
  delayed.enqueue([pdf('Pending.pdf')]);
  for(let i=0;!resolveToken&&i<100;i++)await new Promise(resolve=>setTimeout(resolve,1));
  assert.ok(resolveToken);
  if(action==='destroy')delayed.destroy();else{window.dispatch('pagehide');window.dispatch('pageshow');}
  resolveToken({token:'unused'});for(let i=0;delayed.busy&&i<100;i++)await new Promise(resolve=>setTimeout(resolve,1));
  assert.equal(posted,0,'Closing/restoring while credentials are pending must not start a stale import');delayed.destroy();
}
console.log('PASS: native picker, Ctrl/Cmd+O, PDF-only checks, nested drag/drop, sequential batches, cancel/error recovery and listener cleanup.');
