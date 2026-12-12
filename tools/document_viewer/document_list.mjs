// Remove only the library reference. File bytes and document metadata stay intact.
export function setupDocumentRemoval({button,undo,notice,message,current,prepare=async()=>{},
  credentials,send,refresh,openRestored}) {
  let busy=false,undoToken=null,timer=0;
  function sync(){button.disabled=busy||!current();undo.disabled=busy;}
  function show(text,canUndo=false){
    clearTimeout(timer);message.textContent=text;notice.hidden=false;undo.hidden=!canUndo;
    timer=setTimeout(()=>{notice.hidden=true;},15000);
  }
  async function remove(){
    const document=current();if(busy||!document)return;
    busy=true;sync();
    try {
      await prepare();
      const token=await credentials();
      const result=await send('/api/remove-document',{id:document.id},token);
      undoToken=result.undo_token;
      await refresh();
      show(`Removed “${document.title}” from the reader. File kept on disk.`,true);
    } catch(error){show(error.message||'Could not remove this document.',!!undoToken);}
    finally{busy=false;sync();}
  }
  async function restore(){
    if(busy||!undoToken)return;busy=true;sync();
    try {
      const token=await credentials();
      const document=await send('/api/restore-document',{undo_token:undoToken},token);
      undoToken=null;await refresh();await openRestored(document.id);
      show('Document restored.');
    } catch(error){if(error.status===404)undoToken=null;show(error.message||'Could not restore this document.',!!undoToken);}
    finally{busy=false;sync();}
  }
  button.addEventListener('click',remove);undo.addEventListener('click',restore);sync();
  return {sync,destroy(){clearTimeout(timer);button.removeEventListener('click',remove);undo.removeEventListener('click',restore);}};
}
