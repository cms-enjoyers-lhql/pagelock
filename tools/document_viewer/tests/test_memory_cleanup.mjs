// Resource ownership regression independent of browser allocator/RSS behavior.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../app.mjs',import.meta.url),'utf8');
function view(id,connected=false,visible=false){
  const canvases=[{width:1000,height:600},{width:1000,height:600}];let cancelled=0,destroyed=0;
  return {id,canvases,div:{isConnected:connected,contains:()=>false,querySelectorAll:()=>canvases,getBoundingClientRect:()=>visible?{top:0,left:0,right:800,bottom:600}:{top:2000,left:0,right:800,bottom:2600}},
    cancelRendering(){cancelled++;},destroy(){destroyed++;},get cancelled(){return cancelled;},get destroyed(){return destroyed;}};
}
const current=view(1,true,true),adjacent=view(2),far=view(7),visible=view(15,true,true),ordinary=view(20);
const all=[current,adjacent,far,visible,ordinary];
let clearedDocument=0,clearedLinks=0,destroyedTask=0;
const viewer={pdfDocument:{},currentPageNumber:1,pagesCount:all.length,container:{getBoundingClientRect:()=>({top:0,left:0,right:800,bottom:600})},
  getCachedPageViews:()=>new Set(all),getPageView:index=>all[index],setDocument(value){assert.equal(value,null);clearedDocument++;this.pdfDocument=null;}};
const context=vm.createContext({pdf:{viewer,links:{setDocument(value){assert.equal(value,null);clearedLinks++;}}},restoring:false,
  $:()=>({hidden:false}),
  loadingTask:{async destroy(){destroyedTask++;}},requestAnimationFrame:()=>1,cancelAnimationFrame(){}});
vm.runInContext(source.slice(source.indexOf('let pdfCacheTrimFrame='),source.indexOf('async function configureAnimationWidgets(')),context);
vm.runInContext('trimInactivePdfPages();',context);
assert.equal(current.destroyed,0);assert.equal(adjacent.destroyed,0,'Preserve prefetch neighbors to avoid a render/evict loop');
assert.equal(visible.destroyed,0,'A visible page must remain rendered');assert.equal(ordinary.destroyed,1,'Distant ordinary pages must also release decoded source images');
assert.equal(far.destroyed,1);assert.equal(far.cancelled,1);assert.ok(far.canvases.every(canvas=>canvas.width===0&&canvas.height===0));
vm.runInContext(source.slice(source.indexOf('async function releasePdfDocument('),source.indexOf('async function displayOther(')),context);
await vm.runInContext('releasePdfDocument()',context);
assert.equal(clearedDocument,1);assert.equal(clearedLinks,1);assert.equal(destroyedTask,1);
// Per-page review controls now follow the page DOM; their eviction/reattachment
// lifecycle is covered by test_page_locks rather than parking a shared overlay.
assert.equal(context.loadingTask,null);assert.ok(all.every(view=>view.canvases.every(canvas=>canvas.width===0&&canvas.height===0)));
await vm.runInContext('releasePdfDocument()',context);assert.equal(destroyedTask,1,'Repeated release is harmless');
console.log('PASS: distant animation buffers are explicitly freed, visible/adjacent pages stay live, PDF unload clears worker/task/link ownership, repeat cleanup is safe.');
