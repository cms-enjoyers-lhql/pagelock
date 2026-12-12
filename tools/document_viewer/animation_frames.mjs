// Keep the PDF's scripts, fields and transport actions, but decode only a small
// window of the original embedded JPEGs. No video transcoding or PDF rewriting.
const SUPPORTED_PDFJS='5.6.205',CONCURRENCY=3;

function mountFrames(layer,group,urlFor,onError) {
  const entries=group.frames.map(frame=>({...frame,node:layer.querySelector(`[data-annotation-id="${CSS.escape(frame.id)}"]`)}));
  if(entries.some(frame=>!frame.node))throw Error('Incomplete animation annotation layer');
  const byNode=new Map(entries.map(frame=>[frame.node,frame]));
  const canvas=document.createElement('canvas'),context=canvas.getContext('2d');
  canvas.className='streamed-animation-frame';canvas.setAttribute('aria-hidden','true');
  const cache=new Map(),pending=new Map();let wanted=null,queue=[],closed=false,direction=1;
  const wrap=index=>(index+entries.length)%entries.length;
  const visible=frame=>getComputedStyle(frame.node).visibility==='visible';
  function paint() {
    const bitmap=cache.get(wanted?.index);if(closed||!bitmap)return;
    const {width,height,imageBox=[0,0,1,1]}=wanted;
    if(canvas.width!==width||canvas.height!==height){canvas.width=width;canvas.height=height;}
    context.clearRect(0,0,width,height);
    const [x,y,w,h]=imageBox;context.drawImage(bitmap,x*width,y*height,w*width,h*height);
    wanted.node.append(canvas);
    canvas.dataset.frameIndex=String(wanted.index);
  }
  function pump() {
    while(!closed&&pending.size<CONCURRENCY&&queue.length){
      const frame=queue.shift();if(cache.has(frame.index)||pending.has(frame.index))continue;
      const abort=new AbortController();pending.set(frame.index,abort);
      (async()=>{
        let bitmap;
        try {
          const response=await fetch(urlFor(frame.id),{cache:'no-store',signal:AbortSignal.any([abort.signal,AbortSignal.timeout(8000)])});
          if(!response.ok)throw Error(`Animation frame unavailable (${response.status})`);
          bitmap=await createImageBitmap(await response.blob());
          if(closed||!desired().has(frame.index)){bitmap.close();return;}
          cache.set(frame.index,bitmap);bitmap=null;
          if(wanted?.index===frame.index)paint();
        } catch(error) {
          bitmap?.close();if(!closed&&!abort.signal.aborted){destroy();onError(error);}
        } finally {
          pending.delete(frame.index);
          // A canceled request may become wanted again before its rejection
          // settles (jump away, then immediately back while paused).
          if(!closed&&desired().has(frame.index)&&!cache.has(frame.index))queue.unshift(frame);
          pump();
        }
      })();
    }
  }
  function desired() {
    if(!wanted)return new Set();
    return new Set([0,1,-1,2,-2,3,-3].map(offset=>wrap(wanted.index+offset*direction)));
  }
  function select(frame) {
    if(closed||frame===wanted)return;
    if(wanted){const delta=wrap(frame.index-wanted.index);if(delta===1)direction=1;else if(delta===entries.length-1)direction=-1;}
    wanted=frame;const keep=desired();
    for(const [index,bitmap] of cache)if(!keep.has(index)){bitmap.close();cache.delete(index);}
    // Obsolete HTTP/decode work cannot accumulate during jumps or rapid steps.
    for(const [index,abort] of pending)if(!keep.has(index))abort.abort();
    queue=[0,1,-1,2,-2,3,-3].map(offset=>entries[wrap(frame.index+offset*direction)]);
    paint();pump();
  }
  const observer=new MutationObserver(records=>{
    // animate changes only the departing/arriving fields. Avoid scanning all
    // 864 computed styles at every tick.
    for(const record of records){const frame=byNode.get(record.target);if(frame&&visible(frame))select(frame);}
  });
  observer.observe(layer,{subtree:true,attributes:true,attributeFilter:['style','hidden']});
  select(entries.find(visible)||entries[0]);
  function destroy() {
    if(closed)return;closed=true;observer.disconnect();queue=[];
    for(const abort of pending.values())abort.abort();pending.clear();
    for(const bitmap of cache.values())bitmap.close();cache.clear();
    canvas.remove();canvas.width=canvas.height=0;
  }
  return {layer,canvas,destroy,get decodedFrames(){return cache.size;},get pendingFrames(){return pending.size;}};
}

export function createAnimationFrames({version,onFallback=console.warn}={}) {
  const records=new WeakMap(),players=new Map(),wrappedViews=new WeakSet();let current=null;
  function release(view) {const active=players.get(view);if(active){active.player.destroy();players.delete(view);}}
  function clear(){for(const view of [...players.keys()])release(view);current=null;}
  async function prepare(documentPdf,doc,meta) {
    if(version!==SUPPORTED_PDFJS||!doc.animation_frames)return;
    const transport=documentPdf._transport;
    if(typeof transport?.getRenderingIntent!=='function')return;
    let manifest;
    try {
      const query=new URLSearchParams({doc:doc.id,revision:meta.revision});
      const response=await fetch(`/api/animation-frames?${query}`,{cache:'no-store',signal:AbortSignal.timeout(15000)});
      if(!response.ok)return;manifest=await response.json();
    } catch{return;}
    if(!Array.isArray(manifest.pages)||!manifest.pages.length)return;
    const record={documentPdf,doc,revision:meta.revision,groups:new Map(),skip:new Set(),epoch:0};
    for(const page of manifest.pages){
      const families=page.families?.length?page.families.map(family=>({
        ...page,frames:page.frames.filter(frame=>frame.family===family.family),
        skip_ids:[...page.frames.filter(frame=>frame.family===family.family).map(frame=>frame.id),family.controller_id]
      })):[page];
      for(const group of families){
        if(!group.frames?.length||group.frames.some((frame,index)=>frame.index!==index))continue;
        const groups=record.groups.get(group.page)||[];groups.push(group);record.groups.set(group.page,groups);
        for(const id of group.skip_ids)record.skip.add(id);
      }
    }
    if(!record.skip.size)return;
    const original=transport.getRenderingIntent;
    // PDF.js 5.6.205 already supports omitting modified annotation IDs in its
    // worker. Add only our verified frame IDs, preserving all original forms,
    // control appearances, actions, document bytes and other annotations.
    transport.getRenderingIntent=function(...args){
      const result=original.apply(this,args);
      if((args[0]===undefined||args[0]==='display')&&args[1]!==0){
        result.modifiedIds=new Set([...result.modifiedIds,...record.skip]);
        result.cacheKey+=`:compressed-animation-frames-${record.epoch}`;
      }
      return result;
    };
    records.set(transport,record);
  }
  function activate(documentPdf){clear();current=records.get(documentPdf?._transport)||null;}
  function attach(view) {
    if(!current||view.pdfPage?._transport!==current.documentPdf._transport)return;
    const groups=current.groups.get(view.id),layer=view.annotationLayer?.div;
    if(!groups||!layer)return;
    if(players.get(view)?.layer===layer)return;
    if(!wrappedViews.has(view)){
      const cancel=view.cancelRendering;
      view.cancelRendering=function(options){if(!options?.keepAnnotationLayer)release(view);return cancel.call(this,options);};
      wrappedViews.add(view);
    }
    release(view);const record=current;
    const mounted=[];
    const player={destroy(){for(const item of mounted)item.destroy();},get decodedFrames(){return mounted.reduce((sum,item)=>sum+item.decodedFrames,0);}};
    players.set(view,{layer,player});
    function fallback(error){
      if(current!==record)return;
      // A missing/replaced frame must never leave a permanently frozen blank.
      // Restore native appearances for this page and let PDF.js redraw it.
      onFallback('Falling back to native PDF animation:',error);
      for(const sibling of groups)for(const id of sibling.skip_ids)record.skip.delete(id);
      record.epoch++;record.groups.delete(view.id);release(view);view.reset();
      view.renderingQueue?.renderHighestPriority();
    }
    try {
      for(const group of groups)mounted.push(mountFrames(layer,group,id=>`/animation-frame?${new URLSearchParams({doc:record.doc.id,revision:record.revision,id})}`,fallback));
    } catch(error){fallback(error);}
  }
  return {prepare,activate,attach,release,clear,get decodedFrames(){return [...players.values()].reduce((sum,{player})=>sum+player.decodedFrames,0);}};
}
