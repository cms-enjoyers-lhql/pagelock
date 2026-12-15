/* Optional single-key document shortcuts. Only runtime document IDs and keys persist. */
const DEFAULT_STORAGE_KEY='presenter-document-bindings';
const MAX_BINDINGS=512,MAX_STORAGE_BYTES=131072;
const IDENTIFIER=/^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/;
const nonPrinting=/[\s\p{Cc}\p{Cf}\p{Cs}]/u;
const segmenter=typeof Intl.Segmenter==='function'?new Intl.Segmenter(undefined,{granularity:'grapheme'}):null;
function normalizedKey(value) {
  if(typeof value!=='string'||!value||value.length>16||nonPrinting.test(value))return null;
  const key=value.normalize('NFC');
  if(segmenter?[...segmenter.segment(key)].length!==1:[...key].length!==1)return null;
  return key.toLowerCase();
}
function displayKey(key) {
  const upper=key.toUpperCase();return [...upper].length===1?upper:key;
}
function decode(value) {
  if(value===null)return new Map();
  if(typeof value!=='string'||value.length>MAX_STORAGE_BYTES)throw Error('Invalid shortcut storage');
  const parsed=JSON.parse(value);
  if(!parsed||parsed.version!==1||!Array.isArray(parsed.bindings)||parsed.bindings.length>MAX_BINDINGS)throw Error('Invalid shortcut storage');
  const result=new Map(),keys=new Set();
  for(const entry of parsed.bindings){
    if(!entry||typeof entry.documentId!=='string'||!IDENTIFIER.test(entry.documentId)||
       Object.keys(entry).some(key=>key!=='documentId'&&key!=='key'))throw Error('Invalid shortcut record');
    const key=normalizedKey(entry.key);
    if(!key||result.has(entry.documentId)||keys.has(key))throw Error('Duplicate or invalid shortcut');
    result.set(entry.documentId,key);keys.add(key);
  }
  return result;
}
function encode(bindings) {
  return JSON.stringify({version:1,bindings:[...bindings].sort(([a],[b])=>a.localeCompare(b)).map(([documentId,key])=>({documentId,key}))});
}

export function setupDocumentBindings({button,notice,message=notice,current,documents,activate,storage,
  storageKey=DEFAULT_STORAGE_KEY}) {
  const document=button.ownerDocument,window=document.defaultView;
  let bindings=new Map(),capture=null,seenDocumentKey=null,activationEpoch=0,destroyed=false,timer=0;
  let focused=typeof document.hasFocus==='function'?document.hasFocus():true,persistent=true;
  if(storage===undefined){try{storage=window.localStorage;}catch{storage=null;}}
  if(!storage)persistent=false;
  else try{bindings=decode(storage.getItem(storageKey));}catch{persistent=false;}
  const title=doc=>doc?.title||'this document';
  const focusedReader=()=>!destroyed&&focused&&!document.hidden&&
    (typeof document.hasFocus!=='function'||document.hasFocus());
  function show(text,sticky=false) {
    clearTimeout(timer);message.textContent=text;notice.hidden=!text;
    if(text&&!sticky)timer=setTimeout(()=>{notice.hidden=true;},6500);
  }
  function sessionSuffix(){return persistent?'':' Shortcuts will work for this session only.';}
  function paint() {
    const selected=current(),key=bindings.get(selected?.id);
    button.disabled=destroyed||!selected;
    button.textContent=key?`Bind · ${displayKey(key)}`:'Bind';
    button.dataset.binding=key||'';button.dataset.capturing=String(!!capture);
    button.setAttribute('aria-pressed',String(!!capture));
    button.title=key?`${displayKey(key)} opens “${title(selected)}”. Click to change or remove its shortcut.`:'Bind one key to the current document.';
  }
  function cancel(announce=true) {
    if(!capture)return;capture=null;paint();
    if(announce)show('Binding canceled.');else{clearTimeout(timer);notice.hidden=true;}
  }
  function sync() {
    const selected=current(),key=selected?`${selected.id}\0${selected.path||''}`:null;
    if(key!==seenDocumentKey){seenDocumentKey=key;activationEpoch++;cancel(false);}
    paint();
  }
  function readLatest() {
    if(!persistent)return;
    try{bindings=decode(storage.getItem(storageKey));}catch{persistent=false;}
  }
  function save(next) {
    bindings=next;
    if(persistent){try{storage.setItem(storageKey,encode(bindings));}catch{persistent=false;}}
    paint();
  }
  function assign(key) {
    const selected=current();if(!capture||selected?.id!==capture.id){cancel(false);return;}
    readLatest();
    const previousOwner=[...bindings].find(([id,value])=>value===key&&id!==selected.id)?.[0];
    const previousTitle=documents().find(doc=>doc.id===previousOwner)?.title;
    const next=new Map(bindings);if(previousOwner)next.delete(previousOwner);next.set(selected.id,key);
    if(next.size>MAX_BINDINGS){capture=null;paint();show('Shortcut limit reached. Remove an existing shortcut before adding another.');return;}
    capture=null;save(next);
    const conflict=previousOwner?previousTitle?` It was removed from “${previousTitle}”.`:' It was removed from its previous document.':'';
    show(`${displayKey(key)} now opens “${title(selected)}”.${conflict}${sessionSuffix()}`);
  }
  function unbind() {
    const selected=current();if(!capture||selected?.id!==capture.id){cancel(false);return;}
    readLatest();const key=bindings.get(selected.id),next=new Map(bindings);next.delete(selected.id);
    capture=null;save(next);
    show((key?`${displayKey(key)} was removed from “${title(selected)}”.`:`“${title(selected)}” has no shortcut.`)+sessionSuffix());
  }
  function begin() {
    sync();if(!current()||destroyed)return;
    activationEpoch++;
    if(capture){cancel();return;}
    capture={id:current().id};paint();
    show(`Press one letter, digit or symbol for “${title(current())}”. Escape cancels; Backspace or Delete removes its shortcut.${sessionSuffix()}`,true);
  }
  function blockedTarget(target) {
    return !!(target?.isContentEditable||target?.closest?.('input,textarea,select,video,audio,[contenteditable]:not([contenteditable="false"])'));
  }
  function dialogOpen() {
    return !!document.querySelector('dialog[open],[role="dialog"][aria-modal="true"]:not([hidden]):not([aria-hidden="true"])');
  }
  function consume(event) {event.preventDefault();event.stopImmediatePropagation();}
  async function open(doc,epoch) {
    const isCurrent=()=>epoch===activationEpoch&&focusedReader()&&documents().some(candidate=>candidate.id===doc.id);
    try{await activate(doc,isCurrent);}
    catch{if(isCurrent())show(`Could not open “${title(doc)}”.`);}
    finally{if(!destroyed)sync();}
  }
  function keydown(event) {
    sync();
    if(!focusedReader()||event.defaultPrevented||event.repeat||event.isComposing||event.keyCode===229||event.ctrlKey||event.metaKey||event.altKey)return;
    if(dialogOpen()||blockedTarget(event.target)||blockedTarget(document.activeElement)){cancel(false);return;}
    if(capture){
      if(event.key==='Escape'){consume(event);cancel();return;}
      if(event.key==='Backspace'||event.key==='Delete'){consume(event);unbind();return;}
      const key=normalizedKey(event.key);if(!key)return;
      consume(event);assign(key);return;
    }
    const key=normalizedKey(event.key);if(!key)return;
    const owner=[...bindings].find(([,value])=>value===key)?.[0];if(!owner)return;
    const doc=documents().find(candidate=>candidate.id===owner);if(!doc)return;
    consume(event);const epoch=++activationEpoch;
    // Even a key for the current document cancels an older queued switch.
    if(current()?.id!==doc.id)open(doc,epoch);
  }
  function outside(event) {if(capture&&!button.contains(event.target))cancel();}
  function blur() {focused=false;activationEpoch++;cancel(false);}
  function focus() {focused=true;sync();}
  function visibility() {if(document.hidden)blur();else focus();}
  function changed(event) {
    if((event.key!==storageKey&&event.key!==null)||(event.storageArea&&storage&&event.storageArea!==storage))return;
    try{bindings=decode(event.key===null?null:event.newValue);persistent=!!storage;sync();}
    catch{persistent=false;show('Saved shortcuts could not be read. Shortcuts will work for this session only.');}
  }
  button.addEventListener('click',begin);
  document.addEventListener('keydown',keydown,true);
  document.addEventListener('pointerdown',outside,true);document.addEventListener('focusin',outside,true);
  document.addEventListener('visibilitychange',visibility);
  window.addEventListener('blur',blur);window.addEventListener('focus',focus);window.addEventListener('pagehide',blur);
  window.addEventListener('storage',changed);
  sync();if(!persistent)show('Saved shortcuts are unavailable. Shortcuts will work for this session only.');
  return {sync,cancel,destroy(){
    if(destroyed)return;destroyed=true;activationEpoch++;cancel(false);clearTimeout(timer);notice.hidden=true;paint();
    button.removeEventListener('click',begin);
    document.removeEventListener('keydown',keydown,true);
    document.removeEventListener('pointerdown',outside,true);document.removeEventListener('focusin',outside,true);
    document.removeEventListener('visibilitychange',visibility);
    window.removeEventListener('blur',blur);window.removeEventListener('focus',focus);window.removeEventListener('pagehide',blur);
    window.removeEventListener('storage',changed);
  }};
}
