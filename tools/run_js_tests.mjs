// Run dependency-free unit suites; browser suites remain an explicit command.
import {readdir} from 'node:fs/promises';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
const directory=new URL('./document_viewer/tests/',import.meta.url);
const files=(await readdir(directory)).filter(name=>name.startsWith('test_')&&name.endsWith('.mjs')&&!name.endsWith('_browser.mjs')).sort();
for(const name of files){
  const result=spawnSync(process.execPath,[fileURLToPath(new URL(name,directory))],{stdio:'inherit'});
  if(result.error)throw result.error;
  if(result.status!==0)process.exit(result.status??1);
}
console.log(`PASS: ${files.length} unit suites`);
