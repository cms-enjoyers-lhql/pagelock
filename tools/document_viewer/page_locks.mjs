/* Page-anchored review controls. State stays on the server, never in PDF bytes. */
const ICON='<svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true" focusable="false"><path class="shackle-closed" d="M8 10V7a4 4 0 0 1 8 0v3"/><path class="shackle-open" d="M8 10V7a4 4 0 0 1 7.8-1.2"/><rect x="5" y="10" width="14" height="11" rx="2"/><path d="M12 14v3"/></svg>';

export function setupPageLocks({container,viewer,context,request,credentials,onStatus=()=>{},onReview=()=>{}}) {
  const document=viewer.ownerDocument,window=document.defaultView;
  const entries=new Map();
  let key='',epoch=0,flight=null,saving=false,frame=0,messageTimer=0,destroyed=false,suspended=false;
  const identity=value=>value?`${value.doc.id}:${value.revision}`:'';
  const current=()=>destroyed||suspended?null:context();
  function message(text,state='warning') {
    clearTimeout(messageTimer);onStatus(text,state);
    if(text){const selectedKey=key;messageTimer=setTimeout(()=>{messageTimer=0;if(selectedKey===identity(current()))onStatus('');},state==='ready'?3500:8000);}
  }
  function reset() {
    const hadContext=!!key;clearTimeout(messageTimer);messageTimer=0;
    epoch++;flight?.controller.abort();flight=null;key='';saving=false;
    for(const entry of entries.values())entry.button.remove();
    entries.clear();if(hadContext)onStatus('');
  }
  function paint(entry) {
    const {button,data,page}=entry;
    button.disabled=saving||!data?.enabled||!!entry.failed;
    button.setAttribute('aria-busy',String(saving||!data));
    button.setAttribute('aria-pressed',data?String(!!data.locked):'mixed');
    const noun=data?.mode==='slide'?'slide':'page',label=data?.label||page;
    button.setAttribute('aria-label',data?`${data.locked?'Unlock':'Lock'} ${noun} ${label}`:`Checking page ${page} lock`);
    if(entry.failed){button.title=entry.failed;return;}
    if(!data){button.title='Checking page lock';return;}
    const policy=data.mode==='slide'?'Text and figures are locked. Titles and page counters remain editable.':'This entire page is locked against edits.';
    button.title=data.warning||(data.locked?policy:data.mode==='slide'?'Lock text and figures; keep titles and page counters editable.':'Lock this entire page against edits.');
    button.dataset.conflict=String(data.locked&&data.source_matches===false);
  }
  function sync() {
    const value=current(),next=identity(value);
    if(next!==key){reset();key=next;}
    if(!value||container.hidden)return;
    const seen=new Set();
    for(const node of viewer.querySelectorAll('.page[data-page-number]')) {
      const page=Number(node.dataset.pageNumber);if(!Number.isSafeInteger(page)||page<1)continue;
      seen.add(page);let entry=entries.get(page);
      if(entry?.node!==node){entry?.button.remove();entry=null;}
      if(!entry){
        const button=document.createElement('button');button.type='button';button.className='page-lock';
        button.dataset.pageNumber=String(page);button.dataset.documentId=value.doc.id;button.dataset.revision=value.revision;
        button.innerHTML=ICON;
        entry={page,node,button,data:null,checked:0,failed:''};entries.set(page,entry);paint(entry);
      }
      // PDF.js can clear a page's children during cache eviction or rerender.
      if(entry.button.parentElement!==node)node.append(entry.button);
    }
    for(const [page,entry] of entries)if(!seen.has(page)){entry.button.remove();entries.delete(page);}
  }
  function visible(value) {
    const bounds=container.getBoundingClientRect();
    return [...entries.values()].filter(entry=>{
      if(entry.page===value.page)return true;
      const rect=entry.node.getBoundingClientRect();
      return rect.bottom>bounds.top&&rect.top<bounds.bottom&&rect.right>bounds.left&&rect.left<bounds.right;
    }).sort((a,b)=>(a.page===value.page?-1:b.page===value.page?1:a.page-b.page));
  }
  function apply(entry,data,value) {
    if(!entry||data.page!==entry.page)return;
    entry.data=data;entry.failed='';entry.checked=Date.now();paint(entry);onReview(data,value);
    if(data.page===value.page&&data.source_matches===false){
      message(data.locked?(data.mode==='slide'?'Locked slide sources have changed':'Locked page has changed'):'Sources contain a new draft',data.locked?'error':'warning');
    }
  }
  async function refresh(force=false) {
    sync();const value=current();if(!value||identity(value)!==key||value.presenting||document.hidden||flight||saving)return;
    const targets=visible(value).filter(entry=>force||Date.now()-entry.checked>=2000).slice(0,32);
    if(!targets.length)return;
    const token=epoch,selectedKey=key,controller=new AbortController(),pending={controller};flight=pending;
    const timeout=setTimeout(()=>controller.abort(),8000);
    try {
      const query=new URLSearchParams({doc:value.doc.id,revision:value.revision,pages:targets.map(entry=>entry.page).join(',')});
      const result=await request(`/api/page-review?${query}`,{signal:controller.signal});
      if(token!==epoch||selectedKey!==identity(current()))return;
      if(!result.enabled||!Array.isArray(result.pages))throw new Error('Page lock status is unavailable');
      const received=new Map(result.pages.map(data=>[data.page,data]));
      for(const entry of targets){
        const data=received.get(entry.page);if(!data)throw new Error(`Missing page ${entry.page} lock status`);
        apply(entries.get(entry.page),data,value);
      }
    } catch(error) {
      if(token!==epoch||selectedKey!==identity(current())||controller.signal.aborted)return;
      for(const entry of targets){entry.failed=error.message;entry.checked=Date.now();paint(entry);}
      message(error.status===409?'Wait for document publication to complete':'Could not read page lock status','error');
    } finally {
      clearTimeout(timeout);
      if(flight===pending){flight=null;if(token===epoch&&selectedKey===identity(current()))schedule();}
    }
  }
  async function toggle(page) {
    sync();const value=current(),entry=entries.get(page);
    if(!value||value.presenting||!entry?.data?.enabled||entry.button.disabled||saving)return;
    const selectedKey=key,wanted=!entry.data.locked,expected=entry.data.review_revision;
    // Invalidate any read started before this mutation; it must not paint an old lock.
    epoch++;const token=epoch;flight?.controller.abort();flight=null;saving=true;
    for(const item of entries.values())paint(item);
    try {
      const csrf=await credentials();if(token!==epoch||selectedKey!==identity(current()))return;
      const data=await request('/api/page-review',{method:'POST',headers:{'Content-Type':'application/json','X-Document-Token':csrf},body:JSON.stringify({doc:value.doc.id,revision:value.revision,page,locked:wanted,expected_review_revision:expected})});
      if(token!==epoch||selectedKey!==identity(current()))return;
      apply(entry,data,value);
      for(const item of entries.values())if(item.data){item.data={...item.data,review_revision:data.review_revision};item.checked=0;}
      message(`${data.mode==='slide'?'Slide':'Page'} ${data.label||page} ${wanted?'locked':'unlocked'}`,'ready');
    } catch(error) {
      if(token!==epoch||selectedKey!==identity(current()))return;
      entry.failed=error.message;entry.checked=0;message(error.message,'error');
    } finally {
      if(token===epoch&&selectedKey===identity(current())){saving=false;for(const item of entries.values())paint(item);refresh(true);}
    }
  }
  function schedule() {if(!destroyed&&!suspended&&!frame)frame=window.requestAnimationFrame(()=>{frame=0;refresh();});}
  function click(event) {
    const button=event.target.closest?.('.page-lock');if(!button||!viewer.contains(button))return;
    event.preventDefault();event.stopPropagation();toggle(Number(button.dataset.pageNumber));
  }
  const observer=new window.MutationObserver(schedule);observer.observe(viewer,{childList:true,subtree:true});
  viewer.addEventListener('click',click);container.addEventListener('scroll',schedule,{passive:true});window.addEventListener('resize',schedule);
  const hide=()=>{suspended=true;reset();},show=()=>{suspended=false;schedule();};
  window.addEventListener('pagehide',hide);window.addEventListener('pageshow',show);
  return {sync,refresh,reset,toggle,destroy(){
    if(destroyed)return;destroyed=true;reset();observer.disconnect();window.cancelAnimationFrame(frame);
    viewer.removeEventListener('click',click);container.removeEventListener('scroll',schedule);window.removeEventListener('resize',schedule);
    window.removeEventListener('pagehide',hide);window.removeEventListener('pageshow',show);
  }};
}
