import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import {createRequire} from 'node:module';
import {serve,root} from '../../../pipeline/renderer/server.mjs';
const tools=JSON.parse(fs.readFileSync(path.join(root,'.local/toolchain.json'),'utf8'));
process.env.TEMP=process.env.TMP=path.join(root,'.local/tmp');
fs.mkdirSync(process.env.TEMP,{recursive:true});
const require=createRequire(import.meta.url),pw=require(tools.playwright_module);
const {server,url,folder}=await serve(process.argv[2]);
const timeline=JSON.parse(fs.readFileSync(path.join(folder,'.build/timeline.json'),'utf8'));
const fps=Number(timeline.fps),byId=Object.fromEntries(timeline.lines.map(l=>[l.id,l]));
const out=path.join(folder,'.build/native-qa');fs.mkdirSync(out,{recursive:true});
const checks=[],snapshots=[];let browser;
function assert(value,message){if(!value)throw Error(message);checks.push(message);}
try{
 browser=await pw.chromium.launch({executablePath:tools.browser,headless:true,args:['--no-sandbox','--enable-webgl','--ignore-gpu-blocklist']});
 const page=await browser.newPage({viewport:{width:1920,height:1080}});const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(url+'/?export=1');await page.waitForFunction(()=>window.scvideo?.ready,{},{timeout:60000});
 async function sample(frame,name){
  await page.evaluate(f=>window.scvideo.setFrame(f),frame);
  const d=await page.evaluate(()=>window.scvideo.diagnostics());
  assert(!d.errors.length&&!d.dialog.overflow,`No render/subtitle error at ${name}`);
  await page.screenshot({path:path.join(out,name+'.png')});snapshots.push({name,frame,seconds:frame/fps,diagnostics:d});return d;
 }
 let d=await sample(0,'00-before-entrance');
 assert(d.backend==='official-live-enza'&&d.PIXI==='4.7.0','Official live renderer and original Pixi version active');
 const ratio=timeline.render_options?.pixel_ratio||1;
 assert(d.renderer.logicalWidth===1136&&d.renderer.logicalHeight===640&&d.renderer.antialias===false,'Game logical viewport and AA options');
 assert(d.renderer.width===1136*ratio&&d.renderer.height===640*ratio&&d.renderer.resolution===ratio,'Physical canvas matches configured pixel density');
 await sample(60,'01-entering');await sample(240,'02-native-hello');
 d=await sample(byId.A01.start+1,'03-entrance-relay');
 assert(d.actors[0].tracks[0].name==='arm_up_L','hello exits through its authored relay');
 d=await sample(byId.T01.start+25,'04-native-nod');
 assert(d.actors[0].tracks[2]?.name==='yes','Original nod runs on independent track 2');
 d=await sample(byId.R03.start+2,'05-shy-intro');
 assert(d.actors[0].tracks[0].name==='shy1'&&d.actors[0].tracks[0].time<.1,'shy1 starts from zero, not from loop_start');
 await sample(byId.R04.start+245,'06-first-laugh');
 await page.evaluate(f=>window.scvideo.setFrame(f),byId.R05.start+60);
 const listenerMouth=await page.evaluate(()=>window.scvideo.diagnostics().actors.find(a=>a.id==='amana'));
 assert(listenerMouth.tracks[5].name==='lip_surp_s'&&listenerMouth.mouth==='mouth_close4','Silent confused listener uses the matching native closed mouth');
 d=await sample(byId.R05.start+120,'07-native-breath');
 assert(d.dialog.textResolution===ratio&&d.dialog.speakerResolution===ratio,'Body and speaker text are rasterized at the physical pixel density');
 if(timeline.theme.show_rec===false)assert(!d.rec_visible,'REC overlay removed during reading');
 const breath=await page.evaluate(()=>{
  const a=window.scvideo.inspectActor('tenka'),track=a.sprite.state.getCurrent(0);
  const reference=new ezg.spine.Spine(a.sprite.spineData);reference.autoUpdate=false;
  reference.state.setAnimation(0,track.animation.name,false).trackTime=track.getAnimationTime();reference.update(0);
  const actual=a.sprite.skeleton.findBone('hip'),expected=reference.skeleton.findBone('hip');
  const result={name:track.animation.name,time:track.getAnimationTime(),actual:actual.y,expected:expected.y,error:Math.abs(actual.y-expected.y)};
  reference.destroy({children:true});return result;
 });
 assert(breath.error<.00001,'Hip breathing exactly matches unmodified native animation at same phase');
 const png=Buffer.from(await page.evaluate(()=>window.scvideo.capturePng()),'base64');
 assert(png.subarray(0,8).equals(Buffer.from([137,80,78,71,13,10,26,10]))&&png.length>100000,'Native game canvas exports a populated lossless PNG');
 await sample(byId.T_read_end.start+25,'08-native-giggle');
 d=await sample(byId.A02.start+60,'09-question-mouth');
 assert(d.actors[1].tracks[5].name==='lip_trouble','Amana question uses native trouble mouth, no smile fallback');
 d=await sample(byId.T02.start+30,'10-native-denial');
 assert(d.actors[0].tracks[2]?.name==='no','Original denial uses native head animation');
 await sample(byId.T03.start+150,'11-thinking');
 d=await sample(timeline.total_frames-1,'12-final');
 assert(d.actors.every(a=>a.boneOverrides===0&&!a.proceduralBreathing),'No procedural skeleton or breathing overrides');
 assert(d.actors.every(a=>a.events.some(e=>e.type==='loop')),'Both actors enter authored partial loops');
 assert(d.actors.every(a=>a.events.some(e=>e.type==='relay')),'Both actors execute authored relay transitions');
 if(timeline.music?.length){
  const cue=timeline.music[0];
  await page.evaluate(f=>window.scvideo.setFrame(f),cue.start-1);
  assert(!(await page.evaluate(()=>window.scvideo.diagnostics())).music[0].active,'No music before reading');
  await page.evaluate(f=>window.scvideo.setFrame(f),cue.start);
  const start=(await page.evaluate(()=>window.scvideo.diagnostics())).music[0];
  assert(start.active&&start.sourceSeconds===0,'Music starts at source time zero with reading');
  await page.evaluate(f=>window.scvideo.setFrame(f),cue.end);
  assert(!(await page.evaluate(()=>window.scvideo.diagnostics())).music[0].active,'Music stops exactly when reading finishes');
 }
 const f=byId.R05.start+120;
 await page.evaluate(f=>window.scvideo.setFrame(f),f);const h1=crypto.createHash('sha256').update(await page.screenshot()).digest('hex');
 await page.evaluate(f=>window.scvideo.setFrame(f),f+150);
 await page.evaluate(f=>window.scvideo.setFrame(f),f);const h2=crypto.createHash('sha256').update(await page.screenshot()).digest('hex');
 assert(h1===h2,'Backwards seek produces identical pixels');
 const bounds=await page.evaluate(({total})=>{
  const result={tenka:{minY:Infinity,maxY:-Infinity},amana:{minY:Infinity,maxY:-Infinity}};
  for(let f=0;f<total;f+=12){window.scvideo.setFrame(f);for(const id of Object.keys(result)){
    const b=window.scvideo.inspectActor(id).element.getBounds();
    result[id].minY=Math.min(result[id].minY,b.y);result[id].maxY=Math.max(result[id].maxY,b.y+b.height);
  }}return result;
 },{total:timeline.total_frames});
 assert(Object.values(bounds).every(b=>b.minY>=8),'Full-motion bounds retain top headroom throughout the video');
 assert(!errors.length,'No browser errors');
 const result={pass:true,checks,breath,bounds,listenerMouth,snapshots,renderingLimit:'Same official engine/backend and base coordinates; no claim of cross-device pixel equivalence or identical original scene composition.'};
 fs.writeFileSync(path.join(out,'report.json'),JSON.stringify(result,null,2));
 console.log(JSON.stringify({pass:true,checks:checks.length,breath,snapshots:snapshots.length,output:out}));
}finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));}
