// animate widget classification and DOM updates; no PDF bytes are modified.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source=fs.readFileSync(new URL('../app.mjs',import.meta.url),'utf8');
const document={activeElement:null};
const context=vm.createContext({document,pdf:null,bindAnimationHoldSteps(){},requestAnimationFrame:()=>1});
vm.runInContext(source.slice(source.indexOf('function animationWidgetRoles('),source.indexOf('async function ensurePdf()')),context);
const annotations=['anm0','0.0','0.1','0.Minus','0.Reset','0.Plus','0.StepRight','0.PlayPauseRight','0.PlayRight','0.Unknown',
 'Reset','Plus','ZoomIn','9.Reset','anm9','21.0'].map((fieldName,index)=>({fieldName,id:`${index}R`}));
context.annotations=annotations;
const roles=vm.runInContext('animationWidgetRoles(annotations)',context);
assert.deepEqual([...roles.values()],['frame','frame','frame','speed-control','speed-control','speed-control','control','control','control']);
assert.equal(roles.has('12R'),false,'Unrelated zoom and form fields remain unchanged');
assert.equal(roles.has('13R'),false,'Do not hide a similarly named field without an animation family');
function section(id){return {dataset:{annotationId:id},classes:new Set(),classList:{add(name){this.owner.classes.add(name);}},contains(node){return node===this.child;},child:{blur(){document.activeElement=null;}}};}
const sections=annotations.map(({id})=>{const node=section(id);node.classList.owner=node;return node;});
const layer={querySelectorAll:()=>sections};
let reads=0;
const pageView={pdfPage:{async getAnnotations(){reads++;return annotations;}},annotationLayer:{div:layer}};
context.pageView=pageView;
document.activeElement=sections[0].child;
await vm.runInContext('configureAnimationWidgets(pageView)',context);
assert.equal(document.activeElement,null,'A previously focused animation picture loses focus');
assert.equal(sections[0].inert,true);assert.ok(sections[0].classes.has('animation-frame'));
assert.equal(sections[3].inert,true);assert.ok(sections[3].classes.has('animation-speed-control'));
assert.equal(sections[6].inert,undefined);assert.ok(sections[6].classes.has('animation-control'));
assert.equal(sections[12].classes.size,0);
await vm.runInContext('configureAnimationWidgets(pageView)',context);assert.equal(reads,1);
let resolve;
const staleSection=section('0R');staleSection.classList.owner=staleSection;
context.staleView={pdfPage:{getAnnotations:()=>new Promise(r=>{resolve=r;})},annotationLayer:{div:{querySelectorAll:()=>[staleSection]}}};
const pending=vm.runInContext('configureAnimationWidgets(staleView)',context);
context.staleView.annotationLayer.div={};resolve(annotations);await pending;
assert.equal(staleSection.classes.size,0,'A stale annotation response cannot decorate a replaced layer');
console.log('PASS: animate family recognition, inert image layers, hidden speed group, preserved transport/unrelated controls, cached metadata and stale-layer isolation.');
