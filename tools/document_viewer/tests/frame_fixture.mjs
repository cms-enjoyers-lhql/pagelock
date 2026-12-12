// Lossless test fixture prepared from the explicitly supplied local PDF.
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
const execute=promisify(execFile);
export async function createFrameFixture(pdfPath){
  if(!process.env.FRAME_FIXTURE_PYTHON)return null;
  const directory=await fs.mkdtemp(path.join(os.tmpdir(),'reader-frames-'));
  try{
    const script=`
import sys,json,hashlib
from pathlib import Path
from types import SimpleNamespace
from dataclasses import dataclass
sys.path.insert(0,sys.argv[1])
from animation_cache import AnimationCache
data=Path(sys.argv[2]).read_bytes()
@dataclass(frozen=True)
class Snapshot:
 data: bytes
 sha256: str
snapshot=Snapshot(data,hashlib.sha256(data).hexdigest())
document=SimpleNamespace(id='fixture',kind='pdf',pdf_scripting=True)
cache=AnimationCache(Path(sys.argv[3]))
manifest=cache.manifest(document,snapshot)
for page in manifest['pages']:
 for frame in page['frames']:
  Path(sys.argv[3],frame['id']+'.jpg').write_bytes(cache.frame(document,snapshot,frame['id']))
Path(sys.argv[3],'manifest.json').write_text(json.dumps(manifest))
`;
    await execute(process.env.FRAME_FIXTURE_PYTHON,['-c',script,path.resolve(new URL('..',import.meta.url).pathname),pdfPath,directory],{maxBuffer:1024*1024});
    const manifest=JSON.parse(await fs.readFile(path.join(directory,'manifest.json'),'utf8'));
    return {manifest,async serve(url){
      if(url.pathname==='/api/animation-frames')return {body:JSON.stringify(manifest),type:'application/json'};
      if(url.pathname==='/animation-frame'){
        const id=url.searchParams.get('id');if(!manifest.pages.some(page=>page.frames.some(frame=>frame.id===id)))throw Error('Unknown frame');
        const body=await fs.readFile(path.join(directory,id+'.jpg'));
        return {body,type:body[0]===0x89?'image/png':'image/jpeg'};
      }
      return null;
    },async close(){await fs.rm(directory,{recursive:true,force:true});}};
  }catch(error){await fs.rm(directory,{recursive:true,force:true});throw error;}
}
