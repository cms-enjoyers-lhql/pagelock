import assert from 'node:assert/strict';
import {setupDocumentRemoval} from '../document_list.mjs';
class Target{
  listeners=new Map();hidden=true;disabled=false;textContent='';
  addEventListener(type,callback){this.listeners.set(type,callback);}
  removeEventListener(type){this.listeners.delete(type);}
  async click(){if(!this.disabled)return this.listeners.get('click')?.();}
}
const button=new Target(),undo=new Target(),notice=new Target(),message=new Target();
const original={id:'first',title:'Example'},other={id:'second',title:'Other'};
let active=original,documents=[original,other],removed=null,calls=[],fail=false;
const controller=setupDocumentRemoval({button,undo,notice,message,current:()=>active,credentials:async()=>'test-token',
  send:async(url,value,token)=>{
    calls.push({url,value,token});if(fail)throw Error('Connection unavailable');
    if(url==='/api/remove-document'){removed=documents.find(doc=>doc.id===value.id);documents=documents.filter(doc=>doc.id!==value.id);return {undo_token:'opaque'};}
    assert.equal(value.undo_token,'opaque');documents.unshift(removed);return removed;
  },refresh:async()=>{if(!documents.includes(active))active=documents[0]||null;},openRestored:async id=>{active=documents.find(doc=>doc.id===id);}});
assert.equal(button.disabled,false);await button.click();
assert.equal(calls.length,1);assert.equal(calls[0].token,'test-token');assert.equal(calls[0].value.id,'first');assert.equal(active,other);
assert.equal(undo.hidden,false);assert.match(message.textContent,/File kept on disk/);
await undo.click();assert.equal(active,original);assert.equal(undo.hidden,true);
fail=true;await button.click();assert.equal(active,original);assert.equal(documents.length,2);assert.equal(button.disabled,false);assert.match(message.textContent,/Connection unavailable/);
fail=false;await button.click();await button.click();assert.equal(active,null);assert.equal(button.disabled,true);
await undo.click();assert.equal(active,other);assert.equal(button.disabled,false);
controller.destroy();assert.equal(button.listeners.size,0);assert.equal(undo.listeners.size,0);
console.log('PASS: remove current entry, select remaining document, Undo, empty list, error recovery and listener cleanup.');
