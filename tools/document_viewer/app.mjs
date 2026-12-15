/* Local selected-document viewer. Each file has independent persistent view state. */
import {bindAnimationHoldSteps} from './animation_hold.mjs';
import {setupPdfOpening} from './file_open.mjs';
import {setupDocumentRemoval} from './document_list.mjs';
import {setupDocumentBindings} from './document_bindings.mjs';
import {setupPageLocks} from './page_locks.mjs';
import {setupSmartBack} from './smart_navigation.mjs';
const $ = id => document.getElementById(id);
// Temporary laser drawings live only in the viewport, never in document bytes.
function setupLaser() {
  const canvas=$('laser-canvas'),button=$('laser'),duration=$('laser-duration'),settings=$('laser-settings');
  const context=canvas.getContext('2d'),surface=canvas.parentElement;
  let enabled=false,available=false,active=null,strokes=[],frame=0,presenting=false,previousEnabled=false;
  let idleSince=null,lifetime=1000,lastTap=null;
  let seconds=1,pressTimer=0,held=false;
  const normalizeDuration=value=>Math.round(Math.max(.1,Math.min(3,value))*10)/10;
  function updateDuration() {
    duration.value=seconds;$('laser-duration-value').textContent=`${seconds} s`;
    duration.setAttribute('aria-valuetext',`${seconds} seconds`);
  }
  updateDuration();
  duration.addEventListener('input',()=>{
    seconds=normalizeDuration(Number(duration.value)||1);updateDuration();
  });
  function cancelPress(){clearTimeout(pressTimer);pressTimer=0;}
  function closeSettings(){cancelPress();settings.hidePopover();}
  function showSettings(){
    const rect=button.getBoundingClientRect();
    settings.style.left=`${Math.max(8,Math.min(rect.left,window.innerWidth-250))}px`;
    settings.style.top=`${rect.bottom+8}px`;
    settings.showPopover();
  }
  button.addEventListener('pointerdown',event=>{
    if(event.button!==0||button.disabled)return;
    cancelPress();held=false;
    pressTimer=setTimeout(()=>{pressTimer=0;held=true;showSettings();},600);
  });
  for(const name of ['pointerup','pointercancel','pointerleave','lostpointercapture'])button.addEventListener(name,cancelPress);
  button.addEventListener('contextmenu',event=>{event.preventDefault();cancelPress();showSettings();});
  settings.addEventListener('toggle',event=>button.setAttribute('aria-expanded',String(event.newState==='open')));
  document.addEventListener('pointerdown',event=>{
    if(!button.contains(event.target)&&!settings.contains(event.target))closeSettings();
  },true);
  function releasePointer() {
    const pointer=active?.pointer;active=null;
    if(pointer!==undefined&&canvas.hasPointerCapture(pointer))canvas.releasePointerCapture(pointer);
  }
  function clear() {
    releasePointer();strokes=[];idleSince=null;lastTap=null;cancelAnimationFrame(frame);frame=0;
    context.clearRect(0,0,canvas.width,canvas.height);
  }
  function setEnabled(value) {
    enabled=value&&available;clear();button.setAttribute('aria-pressed',String(enabled));
    canvas.classList.toggle('active',enabled&&!presenting);canvas.hidden=!enabled;
    canvas.style.pointerEvents=enabled?'auto':'none';
    surface.classList.toggle('laser-enabled',enabled&&!presenting);
  }
  button.addEventListener('click',event=>{cancelPress();if(held){held=false;event.preventDefault();return;}closeSettings();setEnabled(!enabled);});
  document.addEventListener('keydown',event=>{if(event.key==='Escape'){if(settings.matches(':popover-open')){closeSettings();event.preventDefault();}else if(!presenting)setEnabled(false);}});
  function render(now) {
    frame=0;context.clearRect(0,0,canvas.width,canvas.height);
    const age=active||idleSince===null?0:now-idleSince;
    if(age>=lifetime)strokes=[];
    const fade=Math.min(1500,lifetime*.5);
    const ratio=window.devicePixelRatio||1;
    context.setTransform(ratio,0,0,ratio,0,0);
    context.lineCap='round';context.lineJoin='round';
    context.globalAlpha=Math.min(1,Math.max(0,(lifetime-age)/fade));
    for(const stroke of strokes) {
      context.strokeStyle='#ff365b';context.fillStyle='#ff365b';
      context.lineWidth=3;context.shadowColor='#ff365b';context.shadowBlur=9;
      context.beginPath();
      const [first,...rest]=stroke.points;
      if(stroke.kind==='rectangle'&&rest.length){const end=rest.at(-1);context.rect(Math.min(first.x,end.x),Math.min(first.y,end.y),Math.abs(end.x-first.x),Math.abs(end.y-first.y));context.stroke();}
      else if(!rest.length){context.arc(first.x,first.y,2.5,0,Math.PI*2);context.fill();}
      else {context.moveTo(first.x,first.y);for(const point of rest)context.lineTo(point.x,point.y);context.stroke();}
    }
    context.globalAlpha=1;context.shadowBlur=0;
    if(strokes.length)frame=requestAnimationFrame(render);
  }
  function redraw() {if(!frame)frame=requestAnimationFrame(render);}
  function addPoint(event) {
    const rect=canvas.getBoundingClientRect();
    const point={x:event.clientX-rect.left,y:event.clientY-rect.top},last=active.points.at(-1);
    if(active.kind==='rectangle'){active.points[1]=point;return;}
    const origin=active.points[0];if(origin)active.maxDistance=Math.max(active.maxDistance,Math.hypot(point.x-origin.x,point.y-origin.y));
    // Pointer-up repeats the down position on a click. Keep that as a single
    // point so it renders as a filled dot rather than a zero-length path.
    if(!last||last.x!==point.x||last.y!==point.y)active.points.push(point);
  }
  function start(event) {
    if(!enabled||event.button!==0||active)return;
    event.preventDefault();
    document.activeElement?.blur();
    // All visible strokes share one inactivity timer. Continuing a drawing
    // restores the whole sketch; an already expired sketch stays cleared.
    if(idleSince!==null&&performance.now()-idleSince>=lifetime)strokes=[];
    const now=performance.now(),type=event.pointerType||'mouse';
    const pair=lastTap&&lastTap.type===type&&now-lastTap.time<=400&&Math.hypot(event.clientX-lastTap.x,event.clientY-lastTap.y)<=14?lastTap:null;
    lastTap=null;if(pair)strokes=strokes.filter(stroke=>stroke!==pair.stroke);
    idleSince=null;lifetime=seconds*1000;
    active={pointer:event.pointerId,kind:pair?'rectangle':'freehand',points:pair?[pair.origin]:[],maxDistance:0,startedAt:now,type};
    strokes.push(active);addPoint(event);canvas.setPointerCapture(event.pointerId);redraw();
  }
  const controlSelector='a,button,input,select,textarea,[role="button"],[contenteditable]';
  function interactiveTarget(target) {
    if(target?.closest('.animation-control'))return true;
    const control=target?.closest(controlSelector);
    if(!control||control.closest('.animation-frame'))return false;
    // A linked GIF/image is still part of the drawing surface. Native PDF
    // transport buttons retain their trusted clicks, including canvas appearances.
    return Boolean(control.closest('.animation-control')||!control.querySelector('img,video,iframe'));
  }
  function routePointer(event) {
    if(!enabled||active)return;
    const target=document.elementsFromPoint(event.clientX,event.clientY).find(node=>node!==canvas&&surface.contains(node));
    canvas.style.pointerEvents=interactiveTarget(target)?'none':'auto';
  }
  // One input/paint layer covers PDF annotations, GIFs, video and iframe content.
  // Mouse hover opens a hit-test hole for real controls; a captured drawing
  // continues above those controls until release.
  surface.addEventListener('pointermove',routePointer,true);
  surface.addEventListener('pointerover',routePointer,true);
  canvas.addEventListener('pointerdown',start);
  surface.addEventListener('pointerdown',event=>{
    if(enabled){if(interactiveTarget(event.target))lastTap=null;else start(event);}
  },true);
  canvas.addEventListener('pointermove',event=>{
    if(!active||event.pointerId!==active.pointer)return;
    event.preventDefault();
    const samples=event.getCoalescedEvents?.()||[];
    for(const sample of samples.length?samples:[event])addPoint(sample);
  });
  function finish(event) {
    if(!active||event.pointerId!==active.pointer)return;
    if(event.type==='pointerup')addPoint(event);
    const now=performance.now();
    if(event.type==='pointerup'&&active.kind==='freehand'&&active.maxDistance<=6&&now-active.startedAt<=500){
      const origin=active.points[0];lastTap={time:now,x:event.clientX,y:event.clientY,origin,type:active.type,stroke:active};
    }
    idleSince=now;releasePointer();routePointer(event);redraw();
  }
  for(const name of ['pointerup','pointercancel','lostpointercapture'])canvas.addEventListener(name,finish);
  // Let scrolling and pinch zoom reach the viewer even while the drawing layer is active.
  canvas.addEventListener('wheel',event=>{
    clear();
    const targets=['viewerContainer','image-view','text-view','html-view'];
    const target=targets.map($).find(node=>!node.hidden);if(!target)return;
    const forwarded=new WheelEvent('wheel',{deltaX:event.deltaX,deltaY:event.deltaY,
      deltaMode:event.deltaMode,ctrlKey:event.ctrlKey,clientX:event.clientX,clientY:event.clientY,
      bubbles:true,cancelable:true});
    if(!target.dispatchEvent(forwarded)){event.preventDefault();return;}
    if(target.id==='html-view')return;
    event.preventDefault();
    const unit=event.deltaMode===1?16:event.deltaMode===2?target.clientHeight:1;
    target.scrollLeft+=event.deltaX*unit;target.scrollTop+=event.deltaY*unit;
  },{passive:false});
  surface.addEventListener('scroll',clear,true);
  window.addEventListener('blur',()=>{closeSettings();clear();});
  document.addEventListener('visibilitychange',()=>{if(document.hidden){closeSettings();clear();}});
  new ResizeObserver(()=>{
    clear();const ratio=window.devicePixelRatio||1;
    canvas.width=Math.round(surface.clientWidth*ratio);canvas.height=Math.round(surface.clientHeight*ratio);
  }).observe(surface);
  return {clear,setAvailable(value){available=value;button.disabled=!value;if(!value){closeSettings();setEnabled(false);}},
    setPresentation(value){closeSettings();if(value===presenting)return;if(value)previousEnabled=enabled;presenting=value;setEnabled(value||previousEnabled);}};
}
const laser=setupLaser();
const status = $('status'), selector = $('documents');
let catalog = null, selected = null, loadedId = null, revision = null;
let catalogReadSequence=0,documentRemoval=null,documentBindings=null;
let busy = false, queued = false, generation = 0, pdf = null, loadingTask = null;
let restoring = false, lastCatalogRead = 0, lastMeta = null;
let previewImageLoad=null;
function loadPreviewImage(url) {
  previewImageLoad?.cancel();
  const image=new Image(),request={cancel:null};previewImageLoad=request;
  return new Promise((resolve,reject)=>{
    let settled=false;
    function finish(error) {
      if(settled)return;settled=true;
      clearTimeout(timer);image.onload=image.onerror=null;
      if(previewImageLoad===request)previewImageLoad=null;
      if(error){image.removeAttribute('src');reject(error);}else resolve(image);
    }
    const timer=setTimeout(()=>finish(new Error('Image loading timed out · retrying…')),12000);
    request.cancel=()=>finish(new Error('Image loading cancelled'));
    image.onload=()=>finish();image.onerror=()=>finish(new Error('Could not load image'));
    image.src=url;
  });
}
function createPdfTimerHost(host) {
  const jobs=new Map();let frame=0,nextId=-1,closed=false;
  function tick(now) {
    frame=0;if(closed)return;
    for(const [id,job] of [...jobs]){
      if(!jobs.has(id)||now<job.next)continue;
      // Keep the requested cadence without queueing a burst of missed frames
      // after a hidden tab or a long render. Only PDF interval jobs use this.
      job.next+=Math.max(1,Math.floor((now-job.next)/job.period)+1)*job.period;
      try {job.callback();}catch(error){host.console.error(error);}
    }
    if(jobs.size&&!frame)frame=host.requestAnimationFrame(tick);
  }
  function clear(id) {
    if(!jobs.delete(id))return false;
    if(!jobs.size&&frame){host.cancelAnimationFrame(frame);frame=0;}
    return true;
  }
  const overrides={
    setInterval(callback,period){
      if(closed)throw new Error('PDF scripting has closed');
      const id=nextId--,delay=Math.max(4,Number(period)||0);
      jobs.set(id,{callback,period:delay,next:host.performance.now()+delay});
      if(!frame)frame=host.requestAnimationFrame(tick);
      return id;
    },
    clearInterval(id){if(!clear(id))host.clearInterval(id);},
    // PDF.js also uses clearTimeout to clean interval handles on destruction.
    clearTimeout(id){if(!clear(id))host.clearTimeout(id);}
  };
  const windowProxy=new Proxy(host,{get(target,key){
    if(Object.hasOwn(overrides,key))return overrides[key];
    const value=Reflect.get(target,key,target);return typeof value==='function'?value.bind(target):value;
  }});
  return {window:windowProxy,destroy(){closed=true;jobs.clear();if(frame)host.cancelAnimationFrame(frame);frame=0;}};
}
function createPdfScripting(sandboxBundleSrc) {
  const timers=createPdfTimerHost(window);let closed=false;
  const ready=import(sandboxBundleSrc).then(module=>module.QuickJSSandbox()).then(sandbox=>{
    // Pinned PDF.js 5.6.205 exposes this host bridge. Its sandbox, PDF scripts,
    // security boundary and native frame/button actions remain unchanged.
    if(!sandbox.support?.win)throw new Error('Unsupported PDF timer bridge');
    sandbox.support.win=timers.window;return sandbox;
  });
  return {
    async createSandbox(data){const sandbox=await ready;if(closed)throw new Error('PDF scripting has closed');sandbox.create(data);},
    async dispatchEventInSandbox(event){const sandbox=await ready;setTimeout(()=>{if(!closed)sandbox.dispatchEvent(event);},0);},
    async destroySandbox(){closed=true;timers.destroy();const sandbox=await ready;sandbox.nukeSandbox();}
  };
}
function setupPresentation() {
  const button=$('present'),container=$('viewerContainer'),surface=container.parentElement;
  let active=false,previous=null,transitioning=false,ownsFullscreen=false;
  let lastTurnAt=-Infinity,lastWheelAt=-Infinity,wheelDirection=0,wheelCount=0;
  function resetWheelSignals(){lastWheelAt=-Infinity;wheelDirection=wheelCount=0;}
  function fit() {
    if(!active||!pdf)return;
    pdf.viewer.currentScaleValue='page-fit';
    pdf.viewer.update();
  }
  function restore() {
    if(!active)return;
    active=false;laser.setPresentation(false);
    document.body.classList.remove('presenting');button.setAttribute('aria-pressed','false');
    container.classList.remove('pdfPresentationMode');
    if(pdf&&loadedId===previous.id){
      const viewer=pdf.viewer,page=viewer.currentPageNumber;
      viewer.presentationModeState=previous.presentationModeState;
      viewer.scrollMode=previous.scrollMode;viewer.spreadMode=previous.spreadMode;
      viewer.currentScaleValue=previous.zoom;viewer.currentPageNumber=page;
      viewer.scrollPageIntoView({pageNumber:page});
    }
    previous=null;ownsFullscreen=false;
    syncZoomControls();saveState();positionSlideReview();button.focus({preventScroll:true});
  }
  async function exit() {
    const fullscreen=ownsFullscreen&&document.fullscreenElement;
    const retained=active&&pdf&&loadedId===previous?.id
      ? {viewer:pdf.viewer,id:loadedId,page:pdf.viewer.currentPageNumber,generation}:null;
    restore();
    if(fullscreen){
      await document.exitFullscreen().catch(()=>{});
      // Fullscreen viewport resize follows the reading toolbar's return. Reanchor
      // after layout so a retained last page cannot drift to its predecessor.
      await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
      if(retained&&!active&&pdf?.viewer===retained.viewer&&loadedId===retained.id&&
         selected?.id===retained.id&&generation===retained.generation){
        retained.viewer.scrollPageIntoView({pageNumber:retained.page});
        syncZoomControls();saveState();positionSlideReview();
      }
    }
  }
  async function enter() {
    if(active||transitioning||!pdf||loadedId!==selected?.id||restoring||container.hidden)return;
    const viewer=pdf.viewer,pageNumber=viewer.currentPageNumber;
    const readingState={id:loadedId,zoom:viewer.currentScaleValue,scrollMode:viewer.scrollMode,
      spreadMode:viewer.spreadMode,presentationModeState:viewer.presentationModeState};
    transitioning=true;
    try {
      // Request from this trusted button click; a rejection leaves the reader intact.
      ownsFullscreen=!document.fullscreenElement;
      if(ownsFullscreen)await document.documentElement.requestFullscreen();
      if(container.hidden||loadedId!==selected?.id||pdf.viewer!==viewer){if(ownsFullscreen)await document.exitFullscreen();return;}
      previous=readingState;
      active=true;document.body.classList.add('presenting');button.setAttribute('aria-pressed','true');
      lastTurnAt=lastWheelAt=-Infinity;wheelDirection=wheelCount=0;
      button.blur();container.classList.add('pdfPresentationMode');
      // PDF.js 5.6's fullscreen state also keeps internal links at whole-slide fit.
      viewer.presentationModeState=3;viewer.spreadMode=0;viewer.scrollMode=3;
      viewer.currentPageNumber=pageNumber;
      laser.setPresentation(true);fit();
    } catch(error) {await exit();notify('Could not enter slide mode','error',error.message);}
    finally {transitioning=false;}
  }
  button.addEventListener('click',()=>active?exit():enter());
  document.addEventListener('fullscreenchange',()=>{
    if(active&&!document.fullscreenElement)restore();
    else if(active)requestAnimationFrame(fit);
  });
  document.addEventListener('keydown',event=>{
    if(active&&event.key==='Escape'){event.preventDefault();exit();}
  });
  // Catch the original wheel event before the sibling laser layer or a PDF
  // control can consume it. Reading mode retains ordinary scroll/pinch behavior.
  surface.addEventListener('wheel',event=>{
    if(!active)return;
    event.preventDefault();event.stopPropagation();
    const delta=Number(event.deltaY);
    if(event.ctrlKey||!Number.isFinite(delta)||!delta||Math.abs(event.deltaX)>Math.abs(delta)){
      wheelDirection=wheelCount=0;return;
    }
    const now=performance.now(),direction=Math.sign(delta);
    // Require three distinct vertical signals, regardless of delta magnitude.
    // Do not retain noise from momentum, a reversal or a separate gesture.
    if(now-lastTurnAt<350){wheelDirection=wheelCount=0;return;}
    if(direction!==wheelDirection||now-lastWheelAt>1000)wheelCount=0;
    wheelDirection=direction;lastWheelAt=now;
    if(++wheelCount<3)return;
    wheelCount=0;
    const viewer=pdf.viewer,page=Math.max(1,Math.min(viewer.pagesCount,viewer.currentPageNumber+direction));
    if(page===viewer.currentPageNumber)return;
    viewer.currentPageNumber=page;lastTurnAt=now;
  },{capture:true,passive:false});
  new ResizeObserver(()=>{if(active)requestAnimationFrame(fit);}).observe(container);
  return {get active(){return active;},get readingZoom(){return previous?.zoom;},exit,resetWheelSignals};
}
const presentation=setupPresentation();
const slideReviewCache=new Map();
const pageLocks=setupPageLocks({container:$('viewerContainer'),viewer:$('viewer'),
  context:()=>!restoring&&selected?.kind==='pdf'&&pdf&&loadedId===selected.id&&revision&&!$('viewerContainer').hidden
    ? {doc:selected,revision,page:pdf.viewer.currentPageNumber,presenting:presentation.active}:null,
  request:getJson,credentials:async()=>{await readCatalog();return catalog.csrf_token;},
  onStatus:reviewMessage,onReview:(data,value)=>cacheSlideReview(`${value.doc.id}:${value.revision}:${data.page}`,data)
});
const cacheKey = id => `document-reader-document-view:${id}`;
const versionMemory = new Map();
function documentVersion(id, meta) {
  const key=`document-reader-document-version:${id}`;
  let previous=versionMemory.get(id);
  if(!previous){try{previous=JSON.parse(localStorage.getItem(key));}catch{}}
  const same=previous?.revision===meta.revision;
  const counter=Number.isSafeInteger(previous?.counter)&&previous.counter>0?previous.counter:0;
  const next={revision:meta.revision,counter:same?Math.max(1,counter):counter+1,
    published:meta.document_version??(same?previous?.published:null)??null};
  versionMemory.set(id,next);
  if(JSON.stringify(previous)!==JSON.stringify(next)){try{localStorage.setItem(key,JSON.stringify(next));}catch{}}
  if(next.published===null)return `update ${next.counter}`;
  const published=String(next.published);return /^v/i.test(published)?published:`v${published}`;
}
const readyMessage = meta => `${documentVersion(selected.id,meta)} · Auto-update on · ${new Date(meta.updated * 1000).toLocaleTimeString('en-GB')}`;
function notify(message, state='ready', detail='') { status.textContent=message; status.dataset.state=state; status.title=detail; }
function savedState(id) {
  try { return JSON.parse(localStorage.getItem(cacheKey(id))) || {}; } catch { return {}; }
}
function currentState() {
  return pdf?.viewer.pdfDocument && selected?.kind==='pdf' && loadedId===selected.id ? {page:pdf.viewer.currentPageNumber,zoom:presentation.readingZoom??pdf.viewer.currentScaleValue} : savedState(selected?.id);
}
function saveState() {
  if (!selected || restoring) return;
  const state=currentState(); localStorage.setItem(cacheKey(selected.id),JSON.stringify(state));
  const url=new URL(location.href);url.searchParams.set('doc',selected.id);
  if(state.page)url.searchParams.set('page',state.page);else url.searchParams.delete('page');
  history.replaceState(null,'',url);
}
const smartBack=setupSmartBack({button:$('back'),
  context:()=>pdf&&!restoring&&selected?.kind==='pdf'&&loadedId===selected.id&&!$('viewerContainer').hidden
    ? {id:selected.id,viewer:pdf.viewer,generation}:null,
  storageKeyPrefix:'document-reader-smart-back:'
});
function syncBackButton(){smartBack.sync();}
function goBack(){smartBack.goBack();}
function show(kind) {
  if(kind!=='image')$('image').removeAttribute('src');
  if(kind!=='html'&&$('html-view').hasAttribute('src'))$('html-view').removeAttribute('src');
  if(kind!=='text')$('text-view').textContent='';
  $('present').disabled=kind!=='pdf';
  laser.clear();laser.setAvailable(['pdf','image','text','html'].includes(kind));
  for(const [id,value] of Object.entries({'viewerContainer':'pdf','image-view':'image','text-view':'text','html-view':'html','message':'message'})) $(id).hidden=value!==kind;
  for(const id of ['previous','next','page','zoom-in','zoom-out','zoom-percent']) $(id).disabled=kind!=='pdf';
  if(kind!=='pdf')$('total').textContent='';
  if(kind!=='pdf')$('review-status').hidden=true;
  positionSlideReview();
  syncBackButton();
}
function showReady(meta) {
  notify(meta.stale ? `${documentVersion(selected.id,meta)} · new version not ready · showing previous version` : readyMessage(meta),meta.stale?'warning':'ready',meta.warning||selected.path);
  refreshSlideReview();
}
async function getJson(url, options={}) {
  const response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(8000),...options});
  const data=await response.json().catch(()=>({error:`HTTP ${response.status}`}));
  if(!response.ok){const error=new Error(data.message||data.error||`HTTP ${response.status}`);error.status=response.status;throw error;}
  return data;
}
async function readCatalog() {
  const sequence=++catalogReadSequence;
  const data=await getJson('/api/documents');if(sequence!==catalogReadSequence)return;
  const previousIndex=catalog?.documents.findIndex(doc=>doc.id===selected?.id)??-1;
  catalog=data;lastCatalogRead=Date.now();
  const wanted=selected?.id || new URL(location.href).searchParams.get('doc') || data.default_document;
  const menuSignature=JSON.stringify(data.documents.map(doc=>[doc.id,doc.title,doc.path,doc.available]));
  if(selector.dataset.signature!==menuSignature){
    selector.replaceChildren(...data.documents.map(doc=>{const option=new Option(doc.title+(doc.available?'':' — file not available yet'),doc.id);option.title=doc.path;return option;}));
    selector.dataset.signature=menuSignature;
  }
  selector.disabled=!data.documents.length;
  if(!data.documents.length){
    if(!selector.options.length)selector.append(new Option('No documents',''));
    await clearSelection();documentRemoval?.sync();documentBindings?.sync();return;
  }
  const doc=data.documents.find(d=>d.id===wanted)||data.documents[Math.max(0,Math.min(previousIndex,data.documents.length-1))];selector.value=doc.id;
  if(!selected || selected.id!==doc.id || selected.path!==doc.path || selected.kind!==doc.kind || selected.pdf_scripting!==doc.pdf_scripting || selected.review_enabled!==doc.review_enabled) switchDocument(doc);
  else selected=doc;
  documentRemoval?.sync();
  documentBindings?.sync();
}
async function clearSelection() {
  if(selected)saveState();
  const token=++generation;selected=null;loadedId=null;revision=null;lastMeta=null;
  previewImageLoad?.cancel();
  show('message');$('message').textContent='Open a PDF or drop one here.';
  $('download').hidden=true;$('download').disabled=true;documentBindings?.sync();
  document.title='PageLock 1.0.0';
  const url=new URL(location.href);url.searchParams.delete('doc');url.searchParams.delete('page');history.replaceState(null,'',url);
  notify('No documents registered');
  if(presentation.active)await presentation.exit();
  if(token!==generation)return;
  if(pdf){pdf.scriptingGate.enabled=false;await pdf.scripts.setDocument(null);}
  if(token===generation)await releasePdfDocument();
}
function switchDocument(doc) {
  previewImageLoad?.cancel();
  saveState(); selected=doc; generation++; revision=null; lastMeta=null;
  selector.value=doc.id; $('download').hidden=false;$('download').disabled=false;
  documentBindings?.sync();
  document.title=`${doc.title} · PageLock 1.0.0`;
  show('message');$('message').textContent='Loading document…';notify('Loading…');
  const state=savedState(doc.id), url=new URL(location.href);url.searchParams.set('doc',doc.id);
  if(state.page)url.searchParams.set('page',state.page);
  else if(loadedId)url.searchParams.delete('page');
  history.replaceState(null,'',url);
  refresh();
}
function positionSlideReview() { pageLocks.sync(); }
function cacheSlideReview(key,data) {
  slideReviewCache.delete(key);slideReviewCache.set(key,data);
  while(slideReviewCache.size>256)slideReviewCache.delete(slideReviewCache.keys().next().value);
}
function syncZoomControls() {
  if(!pdf||loadedId!==selected?.id)return;
  const scale=pdf.viewer.currentScale;
  if(!(scale>0))return;
  if(document.activeElement!==$('zoom-percent'))$('zoom-percent').value=Math.round(scale*100);
  $('zoom-out').disabled=scale<=.25;$('zoom-in').disabled=scale>=5;
}
function applyZoom(value,origin) {
  if(presentation.active)return;
  if(!pdf||loadedId!==selected?.id||$('viewerContainer').hidden)return;
  laser.clear();
  if(value==='page-fit'||value==='page-width')pdf.viewer.currentScaleValue=value;
  else {
    const scale=Number(value);if(!Number.isFinite(scale)||scale<=0){syncZoomControls();return;}
    const target=Math.max(.25,Math.min(5,scale));
    pdf.viewer.updateScale({scaleFactor:target/pdf.viewer.currentScale,origin,drawingDelay:100});
  }
  syncZoomControls();saveState();requestAnimationFrame(positionSlideReview);
}
function changeZoom(direction) {
  if(!pdf)return;
  const percent=Math.round(pdf.viewer.currentScale*100);
  applyZoom((direction>0?Math.floor(percent/10)*10+10:Math.ceil(percent/10)*10-10)/100);
}
function reviewMessage(message,state='warning') {
  const node=$('review-status');node.textContent=message;node.hidden=!message;node.dataset.state=state;
}
function refreshSlideReview(force=false) { return pageLocks.refresh(force); }
// The animate package uses anmN for the image overlay, N.frame for frame
// appearances and N.Action for its controls. Recognize a complete family so
// unrelated PDF fields (including fields named Reset/Plus) are unaffected.
function animationWidgetRoles(annotations) {
  const names=new Set(annotations.map(annotation=>annotation.fieldName));
  const families=new Set();
  for(const name of names){
    const match=/^anm(\d+)$/.exec(name);
    if(match&&[...names].some(other=>other===`${match[1]}.0`||other===`${match[1]}.StepRight`||other===`${match[1]}.PlayPauseRight`))families.add(match[1]);
  }
  const roles=new Map();
  for(const annotation of annotations){
    const name=annotation.fieldName||'',image=/^anm(\d+)$/.exec(name),part=/^(\d+)\.(.+)$/.exec(name);
    if(image&&families.has(image[1]))roles.set(annotation.id,'frame');
    else if(part&&families.has(part[1])){
      if(/^\d+$/.test(part[2]))roles.set(annotation.id,'frame');
      else if(/^(Minus|Reset|Plus)$/.test(part[2]))roles.set(annotation.id,'speed-control');
      else if(/^(End|Step|Play|Pause|PlayPause)(Left|Right)$/.test(part[2]))roles.set(annotation.id,'control');
    }
  }
  return roles;
}
function animationFrameSteps(annotations,roles) {
  const families=new Map(),steps=new Map();
  for(const annotation of annotations){
    const match=/^(\d+)\.(.+)$/.exec(annotation.fieldName||'');if(!match||!roles.has(annotation.id))continue;
    const [,family,name]=match;
    if(!families.has(family))families.set(family,{frames:[],controls:new Map()});
    const group=families.get(family);
    if(/^\d+$/.test(name))group.frames.push({id:annotation.id,index:Number(name)});
    else if(roles.get(annotation.id)==='control')group.controls.set(name,annotation.id);
  }
  for(const group of families.values()){
    group.frames.sort((a,b)=>a.index-b.index);if(!group.frames.length)continue;
    for(const [action,boundary,opposite] of [['StepLeft',group.frames[0].id,'EndRight'],['StepRight',group.frames.at(-1).id,'EndLeft']]){
      const id=group.controls.get(action),destination=group.controls.get(opposite);
      if(id&&destination)steps.set(id,{frames:group.frames,boundary,destination});
    }
  }
  return steps;
}
const animationStepBindings=new WeakMap();
function bindAnimationFrameSteps(layer,steps) {
  const previous=animationStepBindings.get(layer);
  if(previous){previous.steps=steps;return;}
  if(!steps.size)return;
  const binding={steps,pending:null,redirecting:false};animationStepBindings.set(layer,binding);
  function wrap(event) {
    const section=event.target.closest('[data-annotation-id]'),step=binding.steps.get(section?.dataset.annotationId);
    if(!step)return;
    const nodes=new Map([...layer.querySelectorAll('[data-annotation-id]')].map(node=>[node.dataset.annotationId,node]));
    const visible=step.frames.filter(frame=>{const node=nodes.get(frame.id);if(!node)return false;const style=getComputedStyle(node);return style.visibility==='visible'&&style.display!=='none';});
    if(visible.length!==1||visible[0].id!==step.boundary)return;
    const destination=nodes.get(step.destination)?.querySelector('a');if(!destination)return;
    event.preventDefault();event.stopImmediatePropagation();
    binding.pending=section.dataset.annotationId;
    // Reuse the PDF's own endpoint action through PDF.js, including actions
    // attached to mouse-down/up. The document bytes and frame arrays stay intact.
    binding.redirecting=true;
    try {
      for(const type of ['mousedown','mouseup'])destination.dispatchEvent(new MouseEvent(type,{bubbles:true,cancelable:true}));
      destination.click();
    } finally {binding.redirecting=false;}
  }
  // animate normally steps on Mouse Down. Decide at that same point, before
  // the sandbox can change the visible frame; checking only click races it.
  layer.addEventListener('mousedown',event=>{
    if(binding.redirecting)return;
    binding.pending=null;if(event.button===0)wrap(event);
  },true);
  for(const type of ['mouseup','click'])layer.addEventListener(type,event=>{
    if(binding.redirecting)return;
    const id=event.target.closest('[data-annotation-id]')?.dataset.annotationId;
    if(binding.pending===id){
      event.preventDefault();event.stopImmediatePropagation();
      if(type==='click')binding.pending=null;
    } else if(type==='click'&&event.detail===0){
      // Keyboard/synthetic activation has no preceding mouse-down.
      wrap(event);binding.pending=null;
    }
  },true);
}
const animationWidgetCache=new WeakMap();
let pdfCacheTrimFrame=0;
function releasePageCanvases(pageView) {
  pdf?.frames?.release(pageView);
  pageView.cancelRendering();
  // Explicitly drop annotation backing buffers too; PDF.js normally only
  // zeroes its main page canvas, leaving frame buffers to browser GC.
  for(const canvas of pageView.div.querySelectorAll('canvas'))canvas.width=canvas.height=0;
  pageView.destroy();
}
function trimInactivePdfPages() {
  pdfCacheTrimFrame=0;
  if(!pdf?.viewer.pdfDocument||restoring||$('viewerContainer').hidden)return;
  const viewer=pdf.viewer,bounds=viewer.container.getBoundingClientRect();
  for(const view of viewer.getCachedPageViews()){
    if(Math.abs(view.id-viewer.currentPageNumber)<=1)continue;
    const rect=view.div.getBoundingClientRect();
    if(view.div.isConnected&&rect.bottom>bounds.top&&rect.top<bounds.bottom&&rect.right>bounds.left&&rect.left<bounds.right)continue;
    // Keep visible/adjacent pages so the renderer's next-page prefetch cannot
    // get into a destroy/rerender loop. Distant pages also retain decoded source
    // images, so release their resources even if their canvas is small.
    releasePageCanvases(view);
  }
}
function schedulePdfCacheTrim() {
  if(!pdfCacheTrimFrame)pdfCacheTrimFrame=requestAnimationFrame(trimInactivePdfPages);
}
async function configureAnimationWidgets(pageView) {
  const page=pageView.pdfPage,layer=pageView.annotationLayer?.div;
  if(!page||!layer)return;
  if(!animationWidgetCache.has(page))animationWidgetCache.set(page,page.getAnnotations({intent:'display'}).then(annotations=>{const roles=animationWidgetRoles(annotations);return {roles,steps:animationFrameSteps(annotations,roles)};}));
  const {roles,steps}=await animationWidgetCache.get(page);
  if(pageView.pdfPage!==page||pageView.annotationLayer?.div!==layer)return;
  for(const section of layer.querySelectorAll('[data-annotation-id]')){
    const role=roles.get(section.dataset.annotationId);if(!role)continue;
    section.classList.add(`animation-${role}`);
    if(role==='frame'||role==='speed-control'){
      if(section.contains(document.activeElement))document.activeElement.blur();
      section.inert=true;
    }
  }
  bindAnimationFrameSteps(layer,steps);
  bindAnimationHoldSteps(layer,steps);
  pdf?.frames?.attach(pageView);
  schedulePdfCacheTrim();
}
async function ensurePdf() {
  if(pdf)return pdf;
  const lib=await import('/pdfjs/build/pdf.mjs');globalThis.pdfjsLib=lib;
  lib.GlobalWorkerOptions.workerSrc='/pdfjs/build/pdf.worker.mjs';
  const {EventBus,PDFViewer,PDFLinkService,PDFScriptingManager}=await import('/pdfjs/web/pdf_viewer.mjs');
  const {createAnimationFrames}=await import('/animation_frames.mjs');
  const frames=createAnimationFrames({version:lib.version});
  const bus=new EventBus(),links=new PDFLinkService({eventBus:bus});
  const sandboxBundleSrc=new URL('/pdfjs/build/pdf.sandbox.mjs',location.href).href;
  window.addEventListener('updatefromsandbox',event=>bus.dispatch('updatefromsandbox',{source:window,detail:event.detail}));
  const scripts=new PDFScriptingManager({eventBus:bus,externalServices:{createScripting:()=>createPdfScripting(sandboxBundleSrc)}});
  const scriptingGate={enabled:false,setDocument(documentPdf){return scripts.setDocument(this.enabled?documentPdf:null);}};
  // The reader's temporary laser has its own layer. Avoid allocating PDF.js's
  // unused persistent editor, which can race document teardown before init.
  const viewer=new PDFViewer({container:$('viewerContainer'),eventBus:bus,linkService:links,scriptingManager:scriptingGate,annotationMode:lib.AnnotationMode.ENABLE_FORMS,annotationEditorMode:lib.AnnotationEditorType.DISABLE});
  // PDF.js resets DISABLE on replacement documents. This read-only viewer has
  // no annotation tools; initialize the empty registry before an early teardown
  // can iterate it. PDF form widgets and scripting use separate layers.
  bus.on('annotationeditoruimanager',({uiManager})=>uiManager.registerEditorTypes([]));
  links.setViewer(viewer);scripts.setViewer(viewer);smartBack.attach(links);
  bus.on('namedaction',({action})=>{if(action==='GoBack')goBack();});
  bus.on('annotationlayerrendered',({source,error})=>{if(!error)configureAnimationWidgets(source).catch(console.error);});
  bus.on('pagechanging',e=>{schedulePdfCacheTrim();presentation.resetWheelSignals();laser.clear();if(loadedId===selected?.id){$('page').value=e.pageNumber;saveState();if(!restoring){syncBackButton();refreshSlideReview(true);}}});
  bus.on('pagerendered',()=>{positionSlideReview();schedulePdfCacheTrim();});bus.on('scalechanging',()=>{laser.clear();syncZoomControls();saveState();requestAnimationFrame(positionSlideReview);});
  pdf={lib,bus,links,scripts,scriptingGate,viewer,frames};return pdf;
}
async function displayPdf(meta,doc,token) {
  if(presentation.active)return false;
  const p=await ensurePdf();if(token!==generation)return false;
  const replacing=loadedId===doc.id;
  const state=replacing?currentState():savedState(doc.id);
  const queryPage=Number(new URL(location.href).searchParams.get('page'));
  let page=Math.max(1,Number(state.page)||queryPage||1);
  const zoom=state.zoom||'page-fit';
  const task=p.lib.getDocument({url:`/document?doc=${encodeURIComponent(doc.id)}&v=${encodeURIComponent(meta.revision)}`,cMapUrl:'/pdfjs/cmaps/',cMapPacked:true,standardFontDataUrl:'/pdfjs/standard_fonts/',wasmUrl:'/pdfjs/wasm/'});
  let documentPdf;
  try {
    documentPdf=await task.promise;
    await documentPdf.getPage(1);
    await p.frames?.prepare(documentPdf,doc,meta);
    if(presentation.active){await task.destroy();return false;}
    if(token===generation && replacing && doc.review_enabled && doc.review_mode!=='page'){
      // Keep the current PDF visible until the new version has its matching review map.
      const currentPage=p.viewer.currentPageNumber;
      const currentReview=slideReviewCache.get(`${doc.id}:${revision}:${currentPage}`);
      const query=new URLSearchParams({doc:doc.id,page:Math.min(currentPage,documentPdf.numPages),revision:meta.revision});
      if(currentReview?.slide_id)query.set('slide_id',currentReview.slide_id);
      const nextReview=await getJson(`/api/slide-review?${query}`);
      page=p.viewer.currentPageNumber;
      if(nextReview.enabled && page===currentPage){
        page=nextReview.page;
        cacheSlideReview(`${doc.id}:${meta.revision}:${page}`,nextReview);
      }
    }
  } catch(error) {
    await task.destroy().catch(()=>{});
    throw error;
  }
  if(token!==generation||presentation.active){await task.destroy();return false;}
  restoring=true;show('pdf');
  let onInit,timer;
  const initialized=new Promise(resolve=>{onInit=resolve;p.bus.on('pagesinit',onInit);});
  const previous=loadingTask;
  try {
    p.scriptingGate.enabled=!!doc.pdf_scripting;
    p.frames?.activate(documentPdf);
    p.viewer.setDocument(documentPdf);p.links.setDocument(documentPdf);loadingTask=task;loadedId=doc.id;
    const timeout=new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error('PDF initialization timed out')),30000);});
    await Promise.race([initialized,p.viewer.pagesPromise,timeout]);
    if(token!==generation)return false;
    p.viewer.currentScaleValue=zoom;p.viewer.currentPageNumber=Math.min(page,documentPdf.numPages);
    syncZoomControls();$('total').textContent=`/ ${documentPdf.numPages}`;$('page').max=documentPdf.numPages;$('page').value=p.viewer.currentPageNumber;
    restoring=false;saveState();syncBackButton();
    return true;
  } finally {
    clearTimeout(timer);p.bus.off('pagesinit',onInit);restoring=false;
    if(previous)previous.destroy().catch(()=>{});
  }
}
async function releasePdfDocument() {
  if(!pdf||(!loadingTask&&!pdf.viewer.pdfDocument))return;
  const task=loadingTask,documentPdf=pdf.viewer.pdfDocument;loadingTask=null;
  pdf.frames?.clear();
  if(pdfCacheTrimFrame){cancelAnimationFrame(pdfCacheTrimFrame);pdfCacheTrimFrame=0;}
  for(let index=0;index<pdf.viewer.pagesCount;index++)releasePageCanvases(pdf.viewer.getPageView(index));
  pdf.viewer.setDocument(null);pdf.links.setDocument(null);
  if(task)await task.destroy();else await documentPdf?.destroy();
}
async function displayOther(meta,doc,token) {
  if(pdf){pdf.scriptingGate.enabled=false;await pdf.scripts.setDocument(null);}
  // A selection can change while the PDF scripting sandbox is closing. Do not
  // start an obsolete image request after its cancellation opportunity passed.
  if(token!==generation)return false;
  await releasePdfDocument();if(token!==generation)return false;
  const url=`/document?doc=${encodeURIComponent(doc.id)}&v=${encodeURIComponent(meta.revision)}`;
  if(doc.kind==='image') {
    const image=await loadPreviewImage(url);if(token!==generation)return false;
    // Reuse the decoded element rather than issuing a second no-store request.
    image.id='image';image.alt=doc.title;$('image').replaceWith(image);show('image');
  } else if(doc.kind==='text') {
    const data=await getJson(`/api/content?doc=${encodeURIComponent(doc.id)}`);if(token!==generation)return false;
    $('text-view').textContent=data.content;show('text');
  } else if(doc.kind==='html') {$('html-view').src=url;show('html');}
  else {show('message');$('message').textContent='Preview is unavailable for this format. Use Download to open the file in a compatible application.';}
  loadedId=doc.id;return true;
}
async function refresh() {
  if(presentation.active)return;
  if(busy){queued=true;return;}busy=true;
  const token=generation,doc=selected;let phase='connection';
  try {
    if(!catalog || Date.now()-lastCatalogRead>15000)await readCatalog();
    if(token!==generation)return;
    if(!doc)return;
    const meta=await getJson(`/api/version?doc=${encodeURIComponent(doc.id)}`);
    if(token!==generation||presentation.active)return;
    if(meta.revision===revision){lastMeta=meta;showReady(meta);return;}
    phase='document';notify(revision?'Updating document…':'Loading document…');
    const done=doc.kind==='pdf'?await displayPdf(meta,doc,token):await displayOther(meta,doc,token);
    if(!done || token!==generation)return;
    revision=meta.revision;lastMeta=meta;showReady(meta);
  } catch(error) {
    if(token!==generation)return;
    if(error.status===404){lastCatalogRead=0;queued=true;return;}
    const prefix=revision&&lastMeta?`${documentVersion(doc.id,lastMeta)} · `:'';
    if(error.status===503||error.status===409)notify(prefix+(revision?'New version not ready · showing previous version':'File not ready · waiting for an update'),'warning',error.message);
    else if(phase==='connection'&&!error.status)notify(prefix+'Local server unavailable · reconnecting…','warning',error.message);
    else notify(prefix+`Could not ${phase==='connection'?'find':'open'} document · retrying…`,'error',error.message);
    if(!revision){show('message');$('message').textContent=error.message;}
    console.error(error);
  } finally {busy=false;if(queued){queued=false;queueMicrotask(refresh);}}
}
selector.onchange=()=>switchDocument(catalog.documents.find(d=>d.id===selector.value));
$('download').onclick=()=>{
  if(!selected)return;
  const link=document.createElement('a');
  link.href=`/document?doc=${encodeURIComponent(selected.id)}&download=1`;
  link.download=selected.path.split(/[\\/]/).pop();
  link.hidden=true;document.body.append(link);link.click();link.remove();
};
$('previous').onclick=()=>{if(pdf)pdf.viewer.currentPageNumber=Math.max(1,pdf.viewer.currentPageNumber-1);};
$('next').onclick=()=>{if(pdf)pdf.viewer.currentPageNumber=Math.min(pdf.viewer.pagesCount,pdf.viewer.currentPageNumber+1);};
$('page').onchange=()=>{
  if($('page').value.trim())smartBack.jump(Number($('page').value));
  if(pdf)$('page').value=pdf.viewer.currentPageNumber;
};
$('page').onkeydown=event=>{
  if(event.key==='Enter'){event.preventDefault();event.target.blur();}
  if(event.key==='Escape'){if(pdf)event.target.value=pdf.viewer.currentPageNumber;event.target.blur();}
};
$('zoom-in').onclick=()=>changeZoom(1);$('zoom-out').onclick=()=>changeZoom(-1);
$('zoom-percent').onchange=e=>{if(e.target.value.trim())applyZoom(Number(e.target.value)/100);syncZoomControls();};
$('zoom-percent').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();if(e.target.value.trim())applyZoom(Number(e.target.value)/100);e.target.blur();syncZoomControls();}if(e.key==='Escape'){e.target.blur();syncZoomControls();}};
$('fullscreen').onclick=()=>document.fullscreenElement?document.exitFullscreen():document.documentElement.requestFullscreen();
document.addEventListener('keydown',e=>{
  if(/INPUT|SELECT|TEXTAREA|VIDEO|AUDIO/.test(document.activeElement.tagName)||document.activeElement.isContentEditable||$('register').open)return;
  if(['ArrowRight','PageDown'].includes(e.key)||(presentation.active&&e.key==='ArrowDown')){e.preventDefault();$('next').click();}
  if(['ArrowLeft','PageUp'].includes(e.key)||(presentation.active&&e.key==='ArrowUp')){e.preventDefault();$('previous').click();}
});
$('add').onclick=()=>{$('register-error').textContent='';$('register').showModal();$('path').focus();};
documentRemoval=setupDocumentRemoval({button:$('remove-document'),undo:$('undo-remove'),notice:$('library-notice'),message:$('library-message'),
  current:()=>selected,prepare:()=>presentation.active?presentation.exit():Promise.resolve(),
  credentials:async()=>{await readCatalog();return catalog.csrf_token;},
  send:(url,value,token)=>getJson(url,{method:'POST',headers:{'Content-Type':'application/json','X-Document-Token':token},body:JSON.stringify(value)}),
  refresh:()=>readCatalog(),openRestored:id=>{const doc=catalog.documents.find(document=>document.id===id);if(doc&&selected?.id!==id)switchDocument(doc);}
});
setupPdfOpening({button:$('open-pdf'),input:$('pdf-file'),overlay:$('pdf-drop-overlay'),notice:$('pdf-open-notice'),
  prepare:()=>{if($('register').open)$('register').close();return presentation.active?presentation.exit():Promise.resolve();},
  credentials:async()=>{await readCatalog();return {token:catalog.csrf_token,maxBytes:catalog.max_pdf_bytes};},
  onOpen:async(added,isCurrent)=>{await readCatalog();if(isCurrent()&&selected?.id!==added.id)switchDocument(catalog.documents.find(doc=>doc.id===added.id));},
  onStatus:message=>notify(message)
});
documentBindings=setupDocumentBindings({button:$('bind'),notice:$('bind-notice'),message:$('bind-message'),
  current:()=>selected,documents:()=>catalog?.documents??[],
  activate:async(doc,isCurrent)=>{
    if(presentation.active)await presentation.exit();
    if(!isCurrent())return;
    const target=catalog?.documents.find(document=>document.id===doc.id);
    if(target&&selected?.id!==target.id)switchDocument(target);
  }
});
$('cancel').onclick=()=>$('register').close();
$('register-form').onsubmit=async e=>{
  e.preventDefault();const button=e.submitter;button.disabled=true;
  try {
    if(!/\.pdf$/i.test($('path').value.trim()))throw new Error('Only PDF files can be opened.');
    await readCatalog();
    const added=await getJson('/api/documents',{method:'POST',headers:{'Content-Type':'application/json','X-Document-Token':catalog.csrf_token},body:JSON.stringify({path:$('path').value.trim(),title:$('title').value.trim(),pdf_scripting:$('scripting').checked})});
    await readCatalog();$('register').close();$('register-form').reset();switchDocument(catalog.documents.find(d=>d.id===added.id));
  } catch(error){$('register-error').textContent=error.message;}finally{button.disabled=false;}
};
new ResizeObserver(()=>{document.documentElement.style.setProperty('--toolbar-height',`${document.querySelector('header').offsetHeight}px`);requestAnimationFrame(positionSlideReview);}).observe(document.querySelector('header'));
$('viewerContainer').addEventListener('wheel',event=>{
  if(!event.ctrlKey||!pdf||loadedId!==selected?.id||$('viewerContainer').hidden)return;
  event.preventDefault();
  const delta=event.deltaY*(event.deltaMode===1?16:event.deltaMode===2?$('viewerContainer').clientHeight:1);
  applyZoom(pdf.viewer.currentScale*Math.exp(-delta*.01),[event.clientX,event.clientY]);
},{passive:false});
window.addEventListener('resize',positionSlideReview);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
await refresh();setInterval(refresh,1000);
