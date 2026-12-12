// Synchronous native Mouse Down actions deliberately expose click-time races.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../app.mjs',import.meta.url),'utf8');
const handlers=new Map(),actions=[];
let current=0;
const annotations=['anm0','0.0','0.1','0.2','0.10','0.StepLeft','0.StepRight','0.EndLeft','0.EndRight',
  'Unrelated','1.StepLeft'].map((fieldName,index)=>({id:String(index),fieldName}));
const frameIds=annotations.slice(1,5).map(a=>a.id),nodes=new Map();
const layer={addEventListener(type,handler){assert.equal(handlers.has(type),false,'Bind each capture listener once');handlers.set(type,handler);},querySelectorAll:()=>[...nodes.values()]};
function dispatch(type,id,detail=1){
  const section=nodes.get(id),event={type,button:0,detail,target:{closest:()=>section},preventDefault(){this.prevented=true;},stopImmediatePropagation(){this.stopped=true;}};
  handlers.get(type)?.(event);
  if(!event.stopped&&type==='mousedown'){
    const name=annotations.find(a=>a.id===id).fieldName.split('.')[1];actions.push(name);
    if(name==='StepLeft')current=Math.max(0,current-1);
    if(name==='StepRight')current=Math.min(frameIds.length-1,current+1);
    if(name==='EndLeft')current=0;
    if(name==='EndRight')current=frameIds.length-1;
  }
  return event;
}
for(const annotation of annotations){
  const node={dataset:{annotationId:annotation.id},querySelector:()=>({dispatchEvent:event=>dispatch(event.type,annotation.id,0),click:()=>dispatch('click',annotation.id,0)})};
  nodes.set(annotation.id,node);
}
const context=vm.createContext({layer,annotations,getComputedStyle:node=>({visibility:node.dataset.annotationId===frameIds[current]?'visible':'hidden',display:'block'}),
  MouseEvent:class{constructor(type){this.type=type;}}});
vm.runInContext(source.slice(source.indexOf('function animationWidgetRoles('),source.indexOf('const animationWidgetCache=')),context);
vm.runInContext('const roles=animationWidgetRoles(annotations);const steps=animationFrameSteps(annotations,roles);bindAnimationFrameSteps(layer,steps);bindAnimationFrameSteps(layer,steps);',context);
function click(name){
  const id=annotations.find(a=>a.fieldName===`0.${name}`).id;
  for(const type of ['mousedown','mouseup','click'])dispatch(type,id);
}
click('StepLeft');assert.equal(current,3,'Previous at first wraps to last');assert.deepEqual(actions,['EndRight']);
click('StepRight');assert.equal(current,0,'Next at last wraps to first');assert.deepEqual(actions,['EndRight','EndLeft']);
click('StepRight');assert.equal(current,1,'Ordinary next remains native');
click('StepLeft');assert.equal(current,0,'Returning to first must not wrap a second time on click');
click('EndRight');click('StepLeft');assert.equal(current,2);
click('StepRight');assert.equal(current,3,'Arriving at last must not wrap a second time on click');
click('StepRight');assert.equal(current,0);
const left=annotations.find(a=>a.fieldName==='0.StepLeft').id;
dispatch('click',left,0);assert.equal(current,3,'Keyboard activation also wraps at the boundary');
assert.deepEqual(vm.runInContext('[...steps.values()][0].frames.map(frame=>frame.index)',context),vm.runInContext('[0,1,2,10]',context),'Sort frames numerically');
console.log('PASS: wrap before native Mouse Down, ordinary and near-boundary steps, no duplicate actions/listeners, keyboard boundary activation, numeric frame order.');
