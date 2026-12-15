import assert from 'node:assert/strict';
import {setupSmartBack} from '../smart_navigation.mjs';
class Target{
  listeners=new Map();dataset={};attributes={};disabled=false;
  addEventListener(type,callback){this.listeners.set(type,callback);}
  removeEventListener(type,callback){if(this.listeners.get(type)===callback)this.listeners.delete(type);}
  setAttribute(name,value){this.attributes[name]=value;}
}
class Storage{
  values=new Map();writes=0;fail=false;
  getItem(key){if(this.fail)throw Error('Storage disabled');return this.values.get(key)??null;}
  setItem(key,value){if(this.fail)throw Error('Storage disabled');this.writes++;this.values.set(key,value);}
}
const PREFIX='document-reader-smart-back:';
const settle=()=>new Promise(setImmediate);
function viewer(page=20,count=200){return {pdfDocument:{},pagesCount:count,currentPageNumber:page,scrolls:[],scrollPageIntoView(options){this.scrolls.push(options);this.currentPageNumber=options.pageNumber;}};}
function fixture(storage=new Storage()){
  const button=new Target(),window=new Target();button.ownerDocument={defaultView:window};window.localStorage=storage;
  let value={id:'a',viewer:viewer(),generation:1};
  const controller=setupSmartBack({button,context:()=>value});
  return {button,window,storage,controller,get context(){return value;},set context(next){value=next;},pair(id='a'){return JSON.parse(storage.values.get(PREFIX+id)||'null');}};
}
function deferred(){let resolve,reject;const promise=new Promise((yes,no)=>{resolve=yes;reject=no;});return {promise,resolve,reject};}

// A nearby browse never replaces the explicit hyperlink pair; each Back flips sides.
{
  const f=fixture(),v=f.context.viewer;assert.equal(f.button.disabled,true);
  assert.equal(f.controller.jump(100),true);assert.deepEqual(f.pair(),{version:1,from:20,to:100,next:'from'});
  v.currentPageNumber=104;f.controller.sync();assert.equal(f.button.dataset.target,'20');
  assert.equal(f.controller.goBack(),true);assert.equal(v.currentPageNumber,20);assert.equal(f.button.dataset.target,'100');
  f.controller.goBack();assert.equal(v.currentPageNumber,100);f.controller.goBack();assert.equal(v.currentPageNumber,20);
  assert.deepEqual(v.scrolls[0],{pageNumber:20,ignoreDestinationZoom:true});
  v.currentPageNumber=103;f.controller.sync();assert.equal(f.button.dataset.target,'100');f.controller.goBack();assert.equal(v.currentPageNumber,100);
  f.controller.jump(99);assert.deepEqual(f.pair(),{version:1,from:100,to:99,next:'from'},'A tiny explicit jump replaces the pair');
  const saved=f.storage.values.get(PREFIX+'a');f.controller.jump(99);f.controller.jump(NaN);f.controller.jump(1.5);f.controller.jump('40');
  assert.equal(f.storage.values.get(PREFIX+'a'),saved,'Same-page and invalid jumps preserve the pair');
  f.controller.jump(500);assert.deepEqual(f.pair(),{version:1,from:99,to:200,next:'from'});
  f.controller.jump(-5);assert.deepEqual(f.pair(),{version:1,from:200,to:1,next:'from'});
  assert.match(f.button.title,/200/);assert.match(f.button.attributes['aria-label'],/Smart Back/);
  f.controller.destroy();
}

// Reload and different documents preserve independent pairs; new PDF bounds gate availability.
{
  const f=fixture();f.storage.values.set('document-reader-document-history:a',JSON.stringify({back:[7]}));f.controller.sync();assert.equal(f.button.disabled,true,'Old visit stacks do not seed Smart Back');
  f.controller.jump(100);f.context={id:'b',viewer:viewer(3,10),generation:2};f.controller.sync();assert.equal(f.button.disabled,true);
  f.controller.jump(8);assert.deepEqual(f.pair('b'),{version:1,from:3,to:8,next:'from'});
  f.controller.destroy();const restored=fixture(f.storage);assert.equal(restored.button.dataset.target,'100','At original from page, target is the other side');
  restored.context.viewer.currentPageNumber=104;restored.controller.sync();assert.equal(restored.button.dataset.target,'20');
  restored.context.viewer.pagesCount=40;restored.controller.sync();assert.equal(restored.button.disabled,true);
  restored.context.viewer.pagesCount=200;restored.controller.sync();assert.equal(restored.button.disabled,false);
  const ready=restored.context;restored.context=null;restored.controller.sync();assert.equal(restored.button.disabled,true);restored.context=ready;restored.controller.sync();assert.equal(restored.button.disabled,false);
  restored.controller.destroy();
}

// Native synchronous returns, receiver, arguments and destination zoom remain untouched.
{
  const f=fixture(),v=f.context.viewer,seen=[];
  const links={goToPage(page){assert.equal(this,links);seen.push(page);v.currentPageNumber=Number(page);return 42;},setHash(hash){seen.push(hash);if(hash==='action=GoBack')f.controller.goBack();else this.goToPage(Number(hash.split('=')[1]));},goToDestination(dest){seen.push(dest);v.currentPageNumber=dest.page;}};
  const originals={...links};f.controller.attach(links);f.controller.attach(links);
  assert.equal(links.goToPage('80'),42);assert.deepEqual(f.pair(),{version:1,from:20,to:80,next:'from'});
  const writes=f.storage.writes;assert.equal(links.setHash('page=81'),undefined);assert.equal(f.storage.writes,writes+1,'Nested native calls record just one pair');
  assert.deepEqual(f.pair(),{version:1,from:80,to:81,next:'from'});
  const destination={page:2,zoom:1.75};links.goToDestination(destination);assert.equal(seen.at(-1),destination);
  assert.deepEqual(f.pair(),{version:1,from:81,to:2,next:'from'});
  // Named GoBack is bridged by the parent to goBack, not captured as a new pair.
  const pair=f.pair(),beforeBackWrites=f.storage.writes;links.setHash('action=GoBack');assert.equal(f.pair().from,pair.from);assert.equal(f.pair().to,pair.to);
  assert.equal(f.storage.writes,beforeBackWrites+1,'A nested Named GoBack bridge must not create another explicit-jump pair');
  f.controller.destroy();for(const name of Object.keys(originals))assert.equal(links[name],originals[name]);assert.equal(f.button.listeners.size,0);
}

// setHash's undefined return must still wait for its nested async destination.
{
  const f=fixture(),v=f.context.viewer,gate=deferred();let nativePromise;
  const links={goToDestination(page){nativePromise=gate.promise.then(()=>{v.currentPageNumber=page;});return nativePromise;},setHash(hash){this.goToDestination(Number(hash));}};
  f.controller.attach(links);assert.equal(links.setHash('100'),undefined);assert.equal(f.pair(),null);
  gate.resolve();await settle();assert.deepEqual(f.pair(),{version:1,from:20,to:100,next:'from'});assert.equal(f.storage.writes,1);
  f.controller.destroy();
}

// Native Promise identity/rejections are preserved; stale completions cannot replace a pair.
{
  const f=fixture(),v=f.context.viewer,gates=new Map();let returned;
  const links={goToDestination(page){const gate=deferred();gates.set(page,gate);returned=gate.promise.then(()=>{v.currentPageNumber=page;});return returned;}};
  f.controller.attach(links);const old=links.goToDestination(50);assert.equal(old,returned);const latest=links.goToDestination(100);
  gates.get(100).resolve();await latest;await settle();const saved=f.storage.values.get(PREFIX+'a');
  gates.get(50).resolve();await old;await settle();assert.equal(f.storage.values.get(PREFIX+'a'),saved);
  const failure=links.goToDestination(60);gates.get(60).reject(Error('Destination unavailable'));await assert.rejects(failure,/unavailable/);await settle();assert.equal(f.storage.values.get(PREFIX+'a'),saved);
  const changing=links.goToDestination(70);f.context={...f.context,generation:2};gates.get(70).resolve();await changing;await settle();assert.equal(f.storage.values.get(PREFIX+'a'),saved);
  const replaced=links.goToDestination(71);v.pdfDocument={};gates.get(71).resolve();await replaced;await settle();assert.equal(f.storage.values.get(PREFIX+'a'),saved);
  const other=links.goToDestination(72);f.context={id:'b',viewer:viewer(),generation:3};gates.get(72).resolve();await other;await settle();assert.equal(f.pair('b'),null);assert.equal(f.storage.values.get(PREFIX+'a'),saved);
  const afterDestroy=links.goToDestination(73);f.controller.destroy();gates.get(73).resolve();await afterDestroy;await settle();assert.equal(f.storage.values.get(PREFIX+'a'),saved);
}

// Setter/scroll errors and bad persisted state fail safely, retaining the old pair.
{
  const f=fixture();f.controller.jump(100);const pair=f.storage.values.get(PREFIX+'a');
  const links={goToDestination(){throw Error('Bad link');}};f.controller.attach(links);assert.throws(()=>links.goToDestination(),/Bad link/);assert.equal(f.storage.values.get(PREFIX+'a'),pair);
  f.context.viewer.scrollPageIntoView=()=>{throw Error('Not ready');};assert.equal(f.controller.goBack(),false);assert.equal(f.storage.values.get(PREFIX+'a'),pair);
  f.controller.destroy();
  for(const payload of ['bad JSON',JSON.stringify({version:1,from:1,to:1,next:'from'}),JSON.stringify({version:1,from:1,to:20,next:'elsewhere'})]){
    const storage=new Storage();storage.values.set(PREFIX+'a',payload);const broken=fixture(storage);assert.equal(broken.button.disabled,true);assert.equal(storage.writes,0);broken.controller.destroy();
  }
  const storage=new Storage();storage.fail=true;const memory=fixture(storage);memory.controller.jump(100);assert.equal(memory.button.disabled,false);memory.controller.goBack();assert.equal(memory.context.viewer.currentPageNumber,20);memory.controller.destroy();
}
console.log('PASS: Smart Back pair alternation, explicit vs ordinary navigation, persistence/bounds, native nested/hash/async calls, stale/failure isolation and cleanup.');
