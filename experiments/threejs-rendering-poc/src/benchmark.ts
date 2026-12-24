import {chromium, type Browser, type Page} from 'playwright';
import {mkdir,writeFile,stat,readFile,readdir,open,unlink} from 'node:fs/promises';
import {resolve,join} from 'node:path';
import {performance} from 'node:perf_hooks';
import {createHash} from 'node:crypto';

const argv=process.argv.slice(2),arg=(key:string,fallback='')=>{const i=argv.indexOf(key);return i<0?fallback:argv[i+1]};
const glb=resolve(arg('--glb')),out=resolve(arg('--out','threejs-results')),mode=arg('--mode','headless'),base=arg('--url','http://127.0.0.1:5173');
const metadataDir=arg('--metadata-dir'),frames=arg('--frames',metadataDir?'8,11,16,20':'free').split(',').map(x=>x.trim()).filter(Boolean),reps=Math.max(1,Number(arg('--reps','30')));
const resolutions=arg('--resolutions','240x180,480x360,640x480,960x720,1920x1440').split(',').map(x=>x.split('x').map(Number) as [number,number]);
if(!arg('--glb'))throw Error('Use --glb <path> --out <directory> [--metadata-dir <capture-dir>] [--frames 8,11,16,20] [--mode headed|headless|software]');
if(mode!=='headed'&&mode!=='headless'&&mode!=='software')throw Error('Mode must be headed, headless, or software');
if(frames.some(x=>x!=='free')&&!metadataDir)throw Error('Capture frame IDs require --metadata-dir');
await mkdir(out,{recursive:true});
const lockPath=arg('--lock','C:\\Users\\Jonas\\code-repos\\room-twin-render-benchmarks\\benchmark.lock');
const lock=await open(lockPath,'wx').catch(e=>{if((e as NodeJS.ErrnoException).code==='EEXIST')throw Error(`Benchmark lock is already held: ${lockPath}`);throw e});
const launch=()=>chromium.launch({headless:mode!=='headed',args:['--enable-webgl','--ignore-gpu-blocklist',...(mode==='software'?['--use-angle=swiftshader']:['--use-angle=d3d11'])]});
const csv=['kind,frame,resolution,rep,latency_ms,png_bytes,png_width,png_height,valid_png'];
const errors:string[]=[],cold:number[]=[],warmByResolution:Record<string,number[]>={},batch:number[]=[];
let browser:Browser|undefined;
async function attachFiles(page:Page){if(!metadataDir)return;const names=(await readdir(metadataDir)).filter(n=>/^frame_\d+\.json$/i.test(n));const files=names.map(n=>join(metadataDir,n));if(files.length)await page.locator('#metadata').setInputFiles(files)}
async function load(page:Page){await page.goto(base,{waitUntil:'domcontentloaded'});await attachFiles(page);const started=performance.now();await page.locator('#file').setInputFiles(glb);await page.waitForFunction(()=>{const s=document.querySelector('#scene')?.textContent??'';return s.includes('MiB')&&s.includes('roots')},{},{timeout:120000});await page.waitForTimeout(300);return performance.now()-started}
async function exportPng(page:Page,path:string,w:number,h:number,frame:string,kind:string,rep:number){await page.locator('#resolution').selectOption(`${w}x${h}`);if(frame!=='free')await page.locator('#frame').selectOption(frame);const t=performance.now(),pending=page.waitForEvent('download');await page.locator('#export').click();const dl=await pending;await dl.saveAs(path);const ms=performance.now()-t,b=await readFile(path),valid=b.length>100&&b.subarray(0,8).equals(Buffer.from([137,80,78,71,13,10,26,10])),pw=valid?b.readUInt32BE(16):0,ph=valid?b.readUInt32BE(20):0;csv.push(`${kind},${frame},${w}x${h},${rep},${ms.toFixed(3)},${b.length},${pw},${ph},${valid&&pw===w&&ph===h}`);return{ms,valid,pngBytes:b.length,pngWidth:pw,pngHeight:ph}}
try{
  for(let i=1;i<=5;i++){const coldBrowser=await launch();try{const p=await coldBrowser.newPage({viewport:{width:960,height:720},acceptDownloads:true});p.on('pageerror',e=>errors.push(e.message));const start=performance.now();await load(p);const first=await exportPng(p,resolve(out,`cold-${i}.png`),640,480,frames[0]??'free','cold',i);cold.push(performance.now()-start);if(!first.valid)errors.push(`invalid cold PNG ${i}`)}finally{await coldBrowser.close()}}
  browser=await launch();const page=await browser.newPage({viewport:{width:960,height:720},acceptDownloads:true});page.on('pageerror',e=>errors.push(e.message));const loadMs=await load(page),diagnostics=JSON.parse(await page.locator('#stats').innerText());
  const sceneReloadStart=performance.now();await page.locator('#file').setInputFiles(glb);await page.waitForFunction(()=>{const s=document.querySelector('#scene')?.textContent??'';return s.includes('MiB')&&s.includes('roots')});const cachedDuplicateReloadMs=performance.now()-sceneReloadStart;
  if(metadataDir&&frames.length>1){const b0=performance.now();for(const id of frames)await exportPng(page,resolve(out,`four-view-${id}-640x480.png`),640,480,id,'four-view',0);batch.push(performance.now()-b0)}
  for(const [w,h] of resolutions){const key=`${w}x${h}`,values:number[]=[];warmByResolution[key]=values;for(const frame of frames){for(let i=1;i<=reps;i++){const p=resolve(out,`${key}-frame-${frame}-${String(i).padStart(2,'0')}.png`),r=await exportPng(page,p,w,h,frame,'warm',i);values.push(r.ms);if(!r.valid)errors.push(`invalid PNG ${p}`)}}}
  const summarize=(v:number[])=>{const s=[...v].sort((a,b)=>a-b);return{count:v.length,min:Math.min(...v),max:Math.max(...v),mean:v.reduce((a,b)=>a+b,0)/v.length,median:s[Math.floor(s.length/2)],p95:s[Math.ceil(s.length*.95)-1]}};
  const glbSha256=createHash('sha256').update(await readFile(glb)).digest('hex');const result={glb,glbSha256,glbBytes:(await stat(glb)).size,mode,metadataDir:metadataDir||null,frames,repetitionsPerFrameResolution:reps,sceneLoadMs:loadMs,firstColdPreviewEndToEndMs:cold[0],coldStartMs:cold,coldSummary:summarize(cold),warmByResolution:Object.fromEntries(Object.entries(warmByResolution).map(([k,v])=>[k,summarize(v)])),fourViewBatchMs:batch,cachedDuplicateReloadMs,diagnostics,errors,generatedAt:new Date().toISOString()};
  await writeFile(resolve(out,'metrics.json'),JSON.stringify(result,null,2));await writeFile(resolve(out,'timings.csv'),csv.join('\n')+'\n');console.log(JSON.stringify(result,null,2));
}finally{await browser?.close();await lock.close();await unlink(lockPath).catch(()=>{})}
