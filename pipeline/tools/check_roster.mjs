// Technical admission checks using the unchanged original engine and NativeActor.
// This is a separate test harness, not a replacement renderer or animation driver.
import fs from 'node:fs';
import path from 'node:path';
import http from 'node:http';
import crypto from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {createRequire} from 'node:module';
import {verifyNativePolicy} from '../renderer/native-policy.mjs';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../..');
verifyNativePolicy(root);
const tools=JSON.parse(fs.readFileSync(path.join(root,'.local/toolchain.json'),'utf8'));
process.env.TEMP=process.env.TMP=path.join(root,'.local/tmp');fs.mkdirSync(process.env.TEMP,{recursive:true});
const require=createRequire(import.meta.url),{chromium}=require(tools.playwright_module);
const prepared=JSON.parse(fs.readFileSync(path.join(root,'characters/onboarding/prepared.json'),'utf8'));
// Each selected pair is explicit and actually present; no automatic replacement.
const special={mano:['friendly','smile1','face_smile','lip_smile'],
 yuika:['friendly','smile1','face_smile','lip_smile'],koito:['friendly','smile1','face_smile','lip_smile'],
 fuyuko:['friendly','smile1','face_smile','lip_smile'],hazuki:['friendly','smile1','face_smile1','lip_smile'],
 amana:['friendly','smile1','face_smile','lip_smile'],
 hinana:['shy','wait','face_shy','lip_shy'],mei:['shy','wait','face_shy','lip_shy'],
 mikoto:['friendly','smile1','face_smile1','lip_smile1']};
const html=`<!doctype html><meta charset="utf-8"><body style="margin:0;background:#dce4ec"><script src="/pipeline/renderer/vendor/enza-native/live-engine.js"></script><script type="module">
import {NativeActor} from '/pipeline/renderer/native-actor.mjs';
window.exercise=async config=>{
 const raw=await(await fetch('/'+config.asset_dir+'/data.json')).json();
 const data=await new Promise((resolve,reject)=>{const l=new PIXI.loaders.Loader();l.onError.add(e=>reject(Error(e.message||e)));l.add('/'+config.asset_dir+'/data.json');l.load((_,r)=>resolve(r['/'+config.asset_dir+'/data.json'].spineData));});
 const renderer=new PIXI.WebGLRenderer(568,640,{preserveDrawingBuffer:true});document.body.append(renderer.view);
 const stage=new PIXI.Container(),parent=new PIXI.Container();stage.addChild(parent);
 const a=new NativeActor(config.id,config,raw,data,parent),c=a.control,s=a.sprite.skeleton;
 const checks=[];const ok=(v,n)=>{if(!v)throw Error(n);checks.push(n);};
 const pose=config.test_pose, motionBounds={minX:Infinity,minY:Infinity,maxX:-Infinity,maxY:-Infinity};
 function step(seconds,body=pose,voice=false,token='line1'){
  const frames=Math.round(seconds*60);for(let f=0;f<frames;f++){
   a.step(1/60,pose,body,{voiceActive:voice,voiceId:token});
   if(f%12===0){const b=a.element.getBounds();motionBounds.minX=Math.min(motionBounds.minX,b.x);motionBounds.minY=Math.min(motionBounds.minY,b.y);motionBounds.maxX=Math.max(motionBounds.maxX,b.x+b.width);motionBounds.maxY=Math.max(motionBounds.maxY,b.y+b.height);}
  }
 }
 a.step(0,pose,pose,{voiceActive:false});
 const closed=config.poses[pose].mouth_closed;
 step(1);
 ok(a.sprite.state.getCurrent(5).animation.name===closed,'Authored closed-mouth clip is used initially');
 const attachments=name=>Object.entries(raw.animations[name].slots||{}).flatMap(([slot,v])=>(v.attachment||[]).filter(f=>!f.time).map(f=>({slot,name:f.name??null})));
 const initialClosed=attachments(closed);
 ok(initialClosed.every(e=>(s.findSlot(e.slot)?.getAttachment()?.name??null)===e.name),'Initial silent attachments match authored static clip');
 step(12);
 const body=a.sprite.state.getCurrent(0);
 const loop=raw.animations[body.animation.name].events?.find(e=>e.name==='loop_start');
 if(loop)ok(c.log.some(e=>e.type==='loop'&&e.name===body.animation.name),'Authored loop_start executes after full intro');
 // Compare every bone against the original runtime evaluating the same tracks.
 const reference=new ezg.spine.Spine(data);reference.autoUpdate=false;
 for(let track=0;track<a.sprite.state.tracks.length;track++){
  const e=a.sprite.state.tracks[track];if(!e?.animation)continue;
  const t=reference.state.setAnimation(track,e.animation.name,false);t.trackTime=e.getAnimationTime();t.alpha=e.alpha;
 }
 reference.update(0);
 const error=Math.max(...s.bones.flatMap((b,i)=>{const r=reference.skeleton.bones[i];return ['x','y','rotation','scaleX','scaleY','shearX','shearY'].map(k=>Math.abs(b[k]-r[k]));}));
 ok(error<1e-4,'Every local bone matches original animation evaluation; no added breathing or offsets');
 reference.destroy({children:true});
 step(.8,pose,true);ok(c.lipKind==='dynamic'&&c.lip.trackTime>0,'Authored speaking mouth advances');
 step(.8,pose,false);ok(c.lipKind==='dynamic'&&c.lip.trackTime===0&&c.lip.timeScale===0,'Speaking mouth returns to authored zero phase and freezes');
 const expected=attachments(config.poses[pose].mouth);
 ok(expected.every(e=>(s.findSlot(e.slot)?.getAttachment()?.name??null)===e.name),'Post-speech attachments match authored speaking zero phase');
 const before=a.sprite.state.getCurrent(0).animation.name;
 step(.1,'neutral',false);
 const relay=raw.animations[before]?.events?.find(e=>e.name==='relay')?.string;
 if(relay)ok(c.log.some(e=>e.type==='relay'&&e.from===before&&e.relay===relay),'Authored relay is used when leaving the tested action');
 else ok(c.log.some(e=>e.type==='start'&&e.track===0&&e.entryTime===0),'Action starts at authored zero time');
 step(2,'neutral');
 if(raw.animations.yes){a.step(1/60,pose,'neutral',{voiceActive:false,gesture:'yes',gestureToken:'nod'});ok(a.sprite.state.getCurrent(2).animation.name==='yes','Authored nod uses independent gesture track');step(3,'neutral');}
 // Exercise another full body action to cover intro/transition without aliases.
 if(config.poses.entrance){step(.1,'entrance');ok(c.log.some(e=>e.type==='start'&&e.name==='hello'&&e.entryTime===0),'Available hello enters from the start');step(9,'entrance');step(2,'neutral');}
 const b=a.element.getBounds();ok([b.x,b.y,b.width,b.height].every(Number.isFinite)&&b.width>30&&b.height>80,'Original mesh has finite populated bounds');
 // Fit the inspection thumbnail by container scale only, without editing bones.
 parent.scale.set(Math.min(480/b.width,590/b.height));parent.position.set(284-(b.x+b.width/2)*parent.scale.x,24-b.y*parent.scale.y);
 renderer.render(stage);
 const png=renderer.view.toDataURL('image/png').split(',')[1];
 const diagnosticCompatible=!!s.findBone('hip')&&!!s.findSlot('mouth');
 let nativeDiagnostics=null;if(diagnosticCompatible)nativeDiagnostics=a.diagnostics();
 ok(PIXI.VERSION==='4.7.0','Existing official Pixi4.7 runtime is used');
 return {checks,boneError:error,initialClosedAttachments:initialClosed,postSpeechAttachments:expected,loopStart:loop?.time??null,relay:relay??null,
         builtinDiagnosticsCompatible:diagnosticCompatible,
         diagnosticLimitation:diagnosticCompatible?null:'Existing optional diagnostics assumes hip/mouth names; use this rig-aware inspection. Production drawing does not call it.',
         nativeDiagnostics,bounds:{x:b.x,y:b.y,width:b.width,height:b.height},motionBounds,png};
};
window.ready=true;</script>`;
const mime={'.mjs':'text/javascript','.js':'text/javascript','.json':'application/json','.png':'image/png','.atlas':'text/plain'};
const server=http.createServer((req,res)=>{try{
 if(req.method!=='GET')throw Error('GET only');
 const pathname=decodeURIComponent(new URL(req.url,'http://127.0.0.1').pathname);
 if(pathname==='/'){res.writeHead(200,{'Content-Type':'text/html; charset=utf-8'});res.end(html);return;}
 const p=fs.realpathSync(path.resolve(root,'.'+pathname));if(!p.startsWith(root+path.sep))throw Error('Outside sc');
 const allowed=p.startsWith(path.join(root,'pipeline/renderer')+path.sep)||p.startsWith(path.join(root,'characters')+path.sep);
 if(!allowed)throw Error('Not a roster/runtime asset');
 res.writeHead(200,{'Content-Type':mime[path.extname(p)]||'application/octet-stream'});fs.createReadStream(p).pipe(res);
}catch(e){res.writeHead(404);res.end(String(e.message));}});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const out=path.join(root,'characters/onboarding');fs.mkdirSync(path.join(out,'previews'),{recursive:true});
const results={};let browser;
try{
 browser=await chromium.launch({executablePath:tools.browser,headless:true,args:['--no-sandbox','--enable-webgl','--ignore-gpu-blocklist']});
 for(const [id,item] of Object.entries(prepared.characters)){
  if(item.visual_status==='blocked'){results[id]={pass:false,error:item.visual_error};continue;}
  const page=await browser.newPage({viewport:{width:568,height:640}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
  try{
   const [label,body,face,mouth]=special[id]||['calm','wait','face_wait','lip_wait'];
   const raw=JSON.parse(fs.readFileSync(path.join(root,item.asset_dir,'data.json'),'utf8'));
   const poses={[label]:{body,face,mouth,mouth_closed:mouth+'_s'},neutral:{body:'wait',face,mouth,mouth_closed:mouth+'_s'}};
   if(raw.animations.hello)poses.entrance={body:'hello',face,mouth,mouth_closed:mouth+'_s'};
   for(const pose of Object.values(poses))for(const action of Object.values(pose))if(!raw.animations[action])throw Error('Missing explicitly mapped animation '+action);
   const config={id,name:item.display_name,asset_dir:item.asset_dir,stage_x:0,stage_y:0,stage_scale:1,test_pose:label,poses,initial_pose:label,initial_body:'neutral'};
   await page.goto('http://127.0.0.1:'+server.address().port);await page.waitForFunction(()=>window.ready);
   const result=await page.evaluate(c=>window.exercise(c),config);
   if(errors.length)throw Error(errors.join('\n'));
   const png=Buffer.from(result.png,'base64');delete result.png;
   const preview='characters/onboarding/previews/'+id+'.png';fs.writeFileSync(path.join(root,preview),png);
   results[id]={pass:true,...result,preview:{path:preview,sha256:crypto.createHash('sha256').update(png).digest('hex')},config,
                scope:'One explicitly mapped pose, wait, supported hello, native mouth/closed pair, loop, transition and supported nod; not all animations or outfits.'};
   fs.writeFileSync(path.join(root,'characters',id,'visuals',path.basename(item.capabilities,'.json')+'.preset.json'),JSON.stringify(config,null,2)+'\n');
   console.log(id+' PASS '+result.checks.length+' checks'+(result.builtinDiagnosticsCompatible?'':' (rig-aware diagnostics required)'));
  }catch(e){results[id]={pass:false,error:String(e.message)};console.log(id+' FAIL '+e.message);}
  finally{await page.close();}
 }
}finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));}
const report={schema:'scvideo.roster-native-qa.v1',at:new Date().toISOString(),protectedPolicyVerified:true,characters:results,
 passed:Object.values(results).filter(r=>r.pass).length,total:Object.keys(results).length,ttsCalls:0};
fs.writeFileSync(path.join(out,'native-qa.json'),JSON.stringify(report,null,2)+'\n');
if(report.passed!==report.total)process.exitCode=1;
