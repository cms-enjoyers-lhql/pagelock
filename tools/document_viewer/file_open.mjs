// Native file selection and OS file drops share the same bounded local import.
export const MAX_PDF_BYTES=128*1024*1024;
export function setupPdfOpening({button,input,overlay,notice,surface=document,
  prepare=async()=>{},credentials,onOpen,onStatus=()=>{},fetchFile=fetch}) {
  let pending=[],busy=false,depth=0,noticeTimer=0,closed=false,upload=null,epoch=0;
  const listeners=[];
  function listen(target,type,callback,options){target.addEventListener(type,callback,options);listeners.push(()=>target.removeEventListener(type,callback,options));}
  function hideDrop(){depth=0;overlay.hidden=true;}
  function error(message){
    clearTimeout(noticeTimer);notice.textContent=message;notice.hidden=false;
    noticeTimer=setTimeout(()=>{notice.hidden=true;},10000);
  }
  function isFileDrag(event){
    const transfer=event.dataTransfer;
    return !!transfer&&(Array.from(transfer.types||[]).includes('Files')||Array.from(transfer.items||[]).some(item=>item.kind==='file'));
  }
  async function run(){
    if(busy||closed)return;busy=true;button.disabled=true;
    try {
      while(pending.length&&!closed){
        const file=pending.shift();
        const started=epoch,isCurrent=()=>!closed&&started===epoch;
        try {
          if(!/\.pdf$/i.test(file.name))throw Error('Only PDF files can be opened.');
          if(!file.size)throw Error('This PDF is empty.');
          if(file.size>MAX_PDF_BYTES)throw Error('This PDF is too large. The limit is 128 MiB.');
          // Check a tiny prefix only; do not materialise a large PDF in JS RAM.
          const prefix=await file.slice(0,5).text();if(!isCurrent())continue;
          if(prefix!=='%PDF-')throw Error('This file does not contain a PDF.');
          await prepare();
          if(!isCurrent())continue;
          const {token,maxBytes=MAX_PDF_BYTES}=await credentials();
          if(!isCurrent())continue;
          if(file.size>maxBytes)throw Error('This PDF exceeds the reader’s size limit.');
          onStatus(`Opening ${file.name}…`);
          upload=new AbortController();
          const response=await fetchFile('/api/open-pdf',{method:'POST',cache:'no-store',
            headers:{'Content-Type':'application/pdf','X-Document-Token':token,'X-PDF-Name':encodeURIComponent(file.name)},
            body:file,signal:AbortSignal.any([upload.signal,AbortSignal.timeout(60000)])});
          const data=await response.json().catch(()=>({message:`Could not open PDF (${response.status}).`}));
          if(!response.ok)throw Error(data.message||'Could not open this PDF.');
          if(isCurrent())await onOpen(data,isCurrent);
        } catch(reason) {
          if(isCurrent())error(reason.message||'Could not open this PDF.');
        } finally {upload=null;}
      }
    } finally {busy=false;button.disabled=false;}
  }
  function enqueue(files){
    if(closed||!files.length)return;
    clearTimeout(noticeTimer);notice.hidden=true;
    pending.push(...files);run();
  }
  listen(button,'click',()=>{input.value='';input.click();});
  listen(input,'change',()=>{const files=Array.from(input.files||[]);input.value='';enqueue(files);});
  listen(surface,'keydown',event=>{
    if((event.metaKey||event.ctrlKey)&&!event.altKey&&!event.shiftKey&&event.key.toLowerCase()==='o'){
      event.preventDefault();if(!busy)button.click();
    }
  },true);
  listen(surface,'dragenter',event=>{
    if(!isFileDrag(event))return;event.preventDefault();depth++;overlay.hidden=false;
  },true);
  listen(surface,'dragover',event=>{
    if(!isFileDrag(event))return;event.preventDefault();event.dataTransfer.dropEffect='copy';
  },true);
  listen(surface,'dragleave',()=>{if(depth>0)depth--;if(!depth)hideDrop();},true);
  listen(surface,'drop',event=>{
    if(!isFileDrag(event))return;
    event.preventDefault();event.stopPropagation();hideDrop();
    const transfer=event.dataTransfer;
    const folder=Array.from(transfer.items||[]).some(item=>item.webkitGetAsEntry?.()?.isDirectory);
    if(folder){error('Drop PDF files, not folders.');return;}
    enqueue(Array.from(transfer.files||[]));
  },true);
  listen(surface,'dragend',hideDrop,true);
  listen(window,'blur',hideDrop);
  listen(window,'pagehide',()=>{epoch++;closed=true;pending=[];upload?.abort();clearTimeout(noticeTimer);hideDrop();});
  listen(window,'pageshow',()=>{closed=false;});
  return {enqueue,get busy(){return busy;},destroy(){epoch++;closed=true;pending=[];upload?.abort();clearTimeout(noticeTimer);hideDrop();for(const remove of listeners)remove();}};
}
