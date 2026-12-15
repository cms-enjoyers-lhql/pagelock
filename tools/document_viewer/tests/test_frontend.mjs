// Focused failure/recovery regressions, without a browser or scientific inputs.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import {fileURLToPath} from 'node:url';
const source=fs.readFileSync(fileURLToPath(new URL('../app.mjs',import.meta.url)),'utf8');
const extract=(name,next)=>source.slice(source.indexOf(`async function ${name}(`),source.indexOf(`async function ${next}(`));

let removed=0,destroyed=0;
const bus={on(){},off(){removed++;}};
const doc={numPages:4,getPage:async()=>({})};
const task={promise:Promise.resolve(doc),destroy:async()=>{}};
const viewer={setDocument(){this.pagesPromise=Promise.reject(new Error('first-page initialization failed'));}};
const p={lib:{getDocument:()=>task},bus,viewer,links:{setDocument(){}},scriptingGate:{enabled:false}};
const context=vm.createContext({URL,URLSearchParams,setTimeout,clearTimeout,location:{href:'http://127.0.0.1:8766/?page=3'},
  presentation:{active:false},ensurePdf:async()=>p,savedState:()=>({page:3,zoom:'page-fit'}),currentState:()=>({}),show(){},saveState(){},
  slideOverlay:{hidden:false},document:{querySelector:()=>({append(){}})},
  previous:{destroy:async()=>{destroyed++;}}});
vm.runInContext("let generation=1,loadedId='old',loadingTask=previous,restoring=false;"+extract('displayPdf','displayOther'),context);
await assert.rejects(vm.runInContext("displayPdf({revision:'r'},{id:'new',pdf_scripting:false},1)",context),/initialization failed/);
assert.equal(vm.runInContext('restoring',context),false);assert.equal(removed,1);assert.equal(destroyed,1);
console.log('PASS: PDF initialization failure rejects and releases restoring/listener state.');

// A new PDF must wait for its review map, then follow the stable ID of the current slide.
let mapReady=false, swaps=0, discarded=0;
const changingViewer={
  currentPageNumber:2,
  setDocument(){swaps++; this.pagesPromise=Promise.resolve();}
};
const changingTask={promise:Promise.resolve(doc),destroy:async()=>{discarded++;}};
const changingPdf={...p,viewer:changingViewer,lib:{getDocument:()=>changingTask}};
const publication=vm.createContext({
  URL,URLSearchParams,setTimeout,clearTimeout,location:{href:'http://127.0.0.1:8766/'},
  presentation:{active:false},ensurePdf:async()=>changingPdf,currentState:()=>({page:2,zoom:'page-fit'}),
  slideReviewCache:new Map([['slides:old:2',{slide_id:'locked-slide',locked:true}]]),
  cacheSlideReview(key,value){publication.slideReviewCache.set(key,value);},
  async getJson(url){
    const query=new URL(url,'http://127.0.0.1:8766').searchParams;
    assert.equal(query.get('slide_id'),'locked-slide');
    assert.equal(query.get('revision'),'new');
    if(!mapReady)throw Object.assign(new Error('publication mismatch'),{status:409});
    return {enabled:true,page:1,slide_id:'locked-slide',locked:true};
  },
  slideOverlay:{},document:{querySelector:()=>({append(){}})},
  $:()=>({}),show(){},syncZoomControls(){},saveState(){},syncBackButton(){}
});
vm.runInContext("let generation=1,loadedId='slides',revision='old',loadingTask=null,restoring=false;"+
  extract('displayPdf','displayOther'),publication);
const update="displayPdf({revision:'new'},{id:'slides',review_enabled:true},1)";
await assert.rejects(vm.runInContext(update,publication),/publication mismatch/);
assert.equal(swaps,0);
assert.equal(discarded,1);
mapReady=true;
assert.equal(await vm.runInContext(update,publication),true);
assert.equal(changingViewer.currentPageNumber,1);
assert.equal(publication.slideReviewCache.get('slides:new:1').locked,true);
publication.presentation.active=true;
assert.equal(await vm.runInContext(update,publication),false);
assert.equal(swaps,1,'An in-flight update must not replace a slide during presentation');
console.log('PASS: updates wait for the matching review map and retain the moved slide lock.');
publication.presentation.active=false;
publication.getJson=async()=>{throw new Error('Ordinary PDF must not require a TeX slide publication map');};
assert.equal(await vm.runInContext("displayPdf({revision:'ordinary-update'},{id:'slides',review_enabled:true,review_mode:'page'},1)",publication),true);
assert.equal(swaps,2);
console.log('PASS: ordinary PDF refresh retains the page without requiring presentation source metadata.');

let attempt=0,ready=false;
const recovery=vm.createContext({Date,queueMicrotask,presentation:{active:false},console:{error(){}},
  getJson:async()=>({revision:'new',updated:100}),notify(){},showReady(){ready=true;},
  displayPdf:async()=>{if(++attempt===1)throw new Error('transient document failure');return true;}});
vm.runInContext("let busy=false,queued=false,generation=1,catalog={},lastCatalogRead=Date.now(),selected={id:'p',kind:'pdf'},revision='old',lastMeta=null;"+source.slice(source.indexOf('async function refresh()'),source.indexOf('selector.onchange')),recovery);
await vm.runInContext('refresh()',recovery);assert.equal(vm.runInContext('busy',recovery),false);assert.equal(ready,false);
await vm.runInContext('refresh()',recovery);assert.equal(vm.runInContext('busy',recovery),false);assert.equal(ready,true);assert.equal(vm.runInContext('revision',recovery),'new');
recovery.presentation.active=true;await vm.runInContext('refresh()',recovery);
assert.equal(attempt,2,'Presentation pauses automatic file replacement');
console.log('PASS: failed document load does not latch busy; the next poll recovers.');

// Document identity, not tab loads, advances the fallback update counter.
const values=new Map();
const versionSource=source.slice(source.indexOf('const versionMemory ='),source.indexOf('const readyMessage'));
function versionContext(){const ctx=vm.createContext({Map,JSON,Number,localStorage:{getItem:key=>values.get(key)||null,setItem:(key,value)=>values.set(key,value)}});vm.runInContext(versionSource,ctx);return ctx;}
const versions=versionContext();
assert.equal(vm.runInContext("documentVersion('paper',{revision:'a'})",versions),'update 1');
assert.equal(vm.runInContext("documentVersion('paper',{revision:'a'})",versions),'update 1');
assert.equal(vm.runInContext("documentVersion('slides',{revision:'s',document_version:30})",versions),'v30');
assert.equal(vm.runInContext("documentVersion('slides',{revision:'s',document_version:null})",versions),'v30');
assert.equal(vm.runInContext("documentVersion('paper',{revision:'b'})",versions),'update 2');
assert.equal(vm.runInContext("documentVersion('paper',{revision:'b'})",versionContext()),'update 2');
assert.equal(vm.runInContext("documentVersion('slides',{revision:'new',document_version:null})",versions),'update 2');
assert.equal(vm.runInContext("documentVersion('slides',{revision:'new',document_version:31})",versions),'v31');
console.log('PASS: publisher versions and per-document update counters survive switching/reload without false increments.');

// Page-lock race, lifecycle and per-page controls are exercised in test_page_locks.mjs.

// A native PDF /Named /GoBack uses the same Smart Back action.
const namedActionBridge=source.split('\n').find(line=>line.includes("bus.on('namedaction',"));
assert.ok(namedActionBridge,'The PDF.js namedaction listener must be registered.');
let smartBackCalls=0;
const namedListeners=new Map();
const namedContext=vm.createContext({bus:{on:(name,handler)=>namedListeners.set(name,handler)},goBack(){smartBackCalls++;}});
vm.runInContext(namedActionBridge,namedContext);
namedListeners.get('namedaction')({action:'Print'});
namedListeners.get('namedaction')({action:'GoForward'});
assert.equal(smartBackCalls,0);
namedListeners.get('namedaction')({action:'GoBack'});
assert.equal(smartBackCalls,1);
console.log('PASS: native PDF GoBack reaches Smart Back; unrelated named actions stay unchanged.');
