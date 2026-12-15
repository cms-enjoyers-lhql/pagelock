/* One explicit-jump pair per document. Ordinary browsing never replaces it. */
function validPair(value) {
  return value?.version===1&&Number.isSafeInteger(value.from)&&value.from>0&&
    Number.isSafeInteger(value.to)&&value.to>0&&value.from!==value.to&&['from','to'].includes(value.next);
}
export function setupSmartBack({button,context,storage,storageKeyPrefix='document-reader-smart-back:'}) {
  const window=button.ownerDocument?.defaultView;
  if(storage===undefined){try{storage=window?.localStorage;}catch{storage=null;}}
  const pairs=new Map(),attached=new Map(),stack=[];
  let sequence=0,destroyed=false;
  function snapshot() {
    const value=destroyed?null:context(),viewer=value?.viewer;
    if(!value||!viewer?.pdfDocument||!Number.isSafeInteger(viewer.pagesCount)||viewer.pagesCount<1)return null;
    return {id:value.id,viewer,pdfDocument:viewer.pdfDocument,generation:value.generation,from:viewer.currentPageNumber};
  }
  function same(before,after=snapshot()) {
    return !!before&&!!after&&before.id===after.id&&before.viewer===after.viewer&&
      before.pdfDocument===after.pdfDocument&&before.generation===after.generation;
  }
  function pairFor(id) {
    if(!pairs.has(id)){
      let value=null;
      try{const parsed=JSON.parse(storage?.getItem(storageKeyPrefix+id)||'null');if(validPair(parsed))value=parsed;}catch{}
      pairs.set(id,value);
      while(pairs.size>128)pairs.delete(pairs.keys().next().value);
    }
    return pairs.get(id);
  }
  function save(id,pair) {
    pairs.set(id,pair);
    try{storage?.setItem(storageKeyPrefix+id,JSON.stringify(pair));}catch{}
  }
  function targetFor(value,pair) {
    if(!value||!validPair(pair)||pair.from>value.viewer.pagesCount||pair.to>value.viewer.pagesCount)return null;
    const page=value.viewer.currentPageNumber;
    return page===pair.from?pair.to:page===pair.to?pair.from:pair[pair.next];
  }
  function sync() {
    const value=snapshot(),pair=value?pairFor(value.id):null,target=targetFor(value,pair);
    button.disabled=target===null;
    button.title=target===null?'Smart Back is available after an explicit page jump.':`Smart Back to page ${target} · ${pair.from} ↔ ${pair.to}`;
    button.setAttribute('aria-label',target===null?'Smart Back':`Smart Back to page ${target}; pair ${pair.from} and ${pair.to}`);
    if(button.dataset){button.dataset.target=target===null?'':String(target);button.dataset.from=target===null?'':String(pair.from);button.dataset.to=target===null?'':String(pair.to);}
  }
  function record(before,token) {
    const after=snapshot();if(token!==sequence||!same(before,after))return false;
    const from=before.from,to=after.viewer.currentPageNumber;
    if(!Number.isSafeInteger(from)||from<1||from>after.viewer.pagesCount||!Number.isSafeInteger(to)||to<1||to>after.viewer.pagesCount||from===to){sync();return false;}
    save(after.id,{version:1,from,to,next:'from'});sync();return true;
  }
  function jump(page) {
    const token=++sequence,before=snapshot();
    if(!before||!Number.isSafeInteger(page)){sync();return false;}
    try{before.viewer.currentPageNumber=Math.max(1,Math.min(before.viewer.pagesCount,page));}
    catch{sync();return false;}
    return record(before,token);
  }
  function goBack() {
    ++sequence;const before=snapshot(),pair=before?pairFor(before.id):null,target=targetFor(before,pair);
    if(target===null){sync();return false;}
    try{before.viewer.scrollPageIntoView({pageNumber:target,ignoreDestinationZoom:true});}
    catch{sync();return false;}
    if(!same(before)||before.viewer.currentPageNumber!==target){sync();return false;}
    save(before.id,{...pair,next:target===pair.from?'to':'from'});sync();return true;
  }
  function complete(operation,failed=false) {
    operation.failed ||= failed;
    if(--operation.pending!==0)return;
    // Native Promise settlement must retain native rejection/return semantics.
    try{if(!operation.failed)record(operation.before,operation.token);else sync();}catch{}
  }
  function attach(links) {
    if(destroyed||attached.has(links))return;
    const methods=[];
    for(const name of ['goToDestination','goToPage','setHash']){
      const original=links[name];if(typeof original!=='function')continue;
      function wrapped(...args) {
        const operation=stack.at(-1)||{before:snapshot(),token:++sequence,pending:0,failed:false};
        operation.pending++;stack.push(operation);
        let result;
        try{result=original.apply(this,args);}
        catch(error){stack.pop();complete(operation,true);throw error;}
        stack.pop();
        if(result&&typeof result.then==='function')result.then(()=>complete(operation),()=>complete(operation,true));
        else complete(operation);
        return result;
      }
      links[name]=wrapped;methods.push({name,original,wrapped});
    }
    attached.set(links,methods);
  }
  function stored(event) {
    if(event.storageArea&&storage&&event.storageArea!==storage)return;
    if(event.key===null)pairs.clear();
    else if(event.key?.startsWith(storageKeyPrefix))pairs.delete(event.key.slice(storageKeyPrefix.length));
    else return;
    sync();
  }
  button.addEventListener('click',goBack);window?.addEventListener('storage',stored);sync();
  return {sync,jump,attach,goBack,destroy(){
    if(destroyed)return;destroyed=true;sequence++;button.removeEventListener('click',goBack);window?.removeEventListener('storage',stored);
    for(const [links,methods] of attached)for(const {name,original,wrapped} of methods)if(links[name]===wrapped)links[name]=original;
    attached.clear();pairs.clear();sync();
  }};
}
