// Repeat native PDF frame actions while a step arrow is held. A short click
// still belongs entirely to PDF.js; only the later repeats are synthesized.
const bindings=new WeakMap();
let active=null,listening=false;
function stop() {
  if(active)clearTimeout(active.timer);
  active=null;
}
function inside(control,x,y) {
  const rect=control.getBoundingClientRect();
  return x>=rect.left&&x<=rect.right&&y>=rect.top&&y<=rect.bottom;
}
function repeat() {
  const hold=active;if(!hold)return;
  const {control}=hold;
  if(!control.isConnected||document.hidden||!inside(control,hold.x,hold.y)||getComputedStyle(control).visibility==='hidden')return stop();
  // Mouse events reuse the document's actions and cyclic-boundary handler.
  // They deliberately do not emit pointer events, which start/end the hold.
  for(const type of ['mousedown','mouseup','click'])control.dispatchEvent(new MouseEvent(type,{
    bubbles:true,cancelable:true,button:0,buttons:type==='mousedown'?1:0,
    detail:1,clientX:hold.x,clientY:hold.y,
  }));
  if(active===hold)hold.timer=setTimeout(repeat,140);
}
export function bindAnimationHoldSteps(layer,steps) {
  const previous=bindings.get(layer);
  if(previous){previous.steps=steps;return;}
  if(!steps.size)return;
  const binding={steps};bindings.set(layer,binding);
  if(!listening){
    listening=true;
    for(const type of ['pointerup','pointercancel'])window.addEventListener(type,event=>{
      if(active?.pointer===event.pointerId)stop();
    },true);
    window.addEventListener('pointermove',event=>{
      if(active?.pointer!==event.pointerId)return;
      active.x=event.clientX;active.y=event.clientY;
      if(!(event.buttons&1)||!inside(active.control,active.x,active.y))stop();
    },true);
    for(const type of ['blur','pagehide','scroll','wheel'])window.addEventListener(type,stop,true);
    document.addEventListener('visibilitychange',()=>{if(document.hidden)stop();});
  }
  layer.addEventListener('pointerdown',event=>{
    stop();
    if(event.button!==0||event.isPrimary===false)return;
    const section=event.target.closest('[data-annotation-id]');
    if(!binding.steps.has(section?.dataset.annotationId))return;
    const control=section.querySelector('a');if(!control)return;
    active={control,pointer:event.pointerId,x:event.clientX,y:event.clientY,timer:setTimeout(repeat,350)};
  },true);
}
