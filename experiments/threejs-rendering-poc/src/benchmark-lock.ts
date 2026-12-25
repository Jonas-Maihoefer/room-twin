import {open,readFile,rename,unlink} from 'node:fs/promises';
import {hostname} from 'node:os';
import {randomUUID} from 'node:crypto';

type Owner={pid:number;host:string;startedAt:string;token:string;command:string[]};
function parseOwner(raw:string):Owner|null{try{const x=JSON.parse(raw) as Owner;if(Number.isInteger(x.pid)&&typeof x.host==='string')return x}catch{}const m=raw.match(/\bPID\s*=\s*(\d+)/i);if(m)return{pid:Number(m[1]),host:hostname(),startedAt:'legacy',token:'legacy',command:[]};return null}
function processAlive(pid:number){try{process.kill(pid,0);return true}catch(e){return(e as NodeJS.ErrnoException).code==='EPERM'}}
async function create(path:string){const handle=await open(path,'wx');const owner:Owner={pid:process.pid,host:hostname(),startedAt:new Date().toISOString(),token:randomUUID(),command:process.argv};await handle.writeFile(JSON.stringify(owner)+'\n');await handle.sync();return{handle,owner}}
/** Exclusive file creation is interoperable with the former runner; PID metadata enables conservative stale recovery. */
export async function acquireBenchmarkLock(path:string){
  try{const x=await create(path);return{recoveredPath:null as string|null,release:()=>release(path,x.handle,x.owner)}}catch(e){if((e as NodeJS.ErrnoException).code!=='EEXIST')throw e}
  const first=parseOwner(await readFile(path,'utf8').catch(()=>''));if(!first)throw Error(`Benchmark lock exists but has no recognizable PID; refusing recovery: ${path}`);if(first.host!==hostname())throw Error(`Benchmark lock belongs to host ${first.host}; refusing local stale recovery`);if(processAlive(first.pid))throw Error(`Benchmark lock is active (PID ${first.pid}, since ${first.startedAt})`);
  const recoveryPath=`${path}.recovery`;let recovery;try{recovery=await open(recoveryPath,'wx')}catch(e){if((e as NodeJS.ErrnoException).code==='EEXIST')throw Error(`Another process is recovering the stale benchmark lock: ${recoveryPath}`);throw e}
  let recoveredPath:string|null=null;
  try{const secondRaw=await readFile(path,'utf8').catch(()=>''),second=parseOwner(secondRaw);if(!second){recoveredPath=null}else{if(second.host!==hostname()||processAlive(second.pid))throw Error(`Benchmark lock became active during recovery (PID ${second.pid})`);if(secondRaw!==await readFile(path,'utf8').catch(()=>''))throw Error('Benchmark lock changed while recovery was being checked');recoveredPath=`${path}.stale-${Date.now()}-pid-${second.pid}`;await rename(path,recoveredPath)}
    const x=await create(path);return{recoveredPath,release:()=>release(path,x.handle,x.owner)}
  }finally{await recovery.close();await unlink(recoveryPath).catch(()=>{})}
}
async function release(path:string,handle:Awaited<ReturnType<typeof open>>,owner:Owner){await handle.close();try{const current=parseOwner(await readFile(path,'utf8'));if(current?.token===owner.token)await unlink(path)}catch{}}
