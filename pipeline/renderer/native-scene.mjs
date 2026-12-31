import {NativeActor} from './native-actor.mjs';
import {cueAtFrame} from './music.mjs';
const timeline=await (await fetch('/api/timeline')).json();
const fps=String(timeline.fps).split('/').map(Number).reduce((a,b)=>a/b);
const exporting=new URLSearchParams(location.search).has('export');document.body.classList.toggle('export',exporting);
const stageElement=document.querySelector('#stage'),errors=[];
window.addEventListener('error',e=>errors.push(e.message));
// Keep the game's logical stage; physical pixels are an independent setting.
const pixelRatio=timeline.render_options?.pixel_ratio||1;
const renderer=new PIXI.WebGLRenderer(1136,640,{preserveDrawingBuffer:true,resolution:pixelRatio});
document.querySelector('#native-layer').append(renderer.view);
const stage=new PIXI.Container(),characterLayer=new PIXI.Container();
const loader=PIXI.loader;
const urls=[timeline.theme.background,timeline.theme.ui_frame,...Object.values(timeline.actors).map(a=>a.asset_dir+'/data.json')];
const raws=await Promise.all(Object.values(timeline.actors).map(async a=>await (await fetch('/asset/'+a.asset_dir+'/data.json')).json()));
await new Promise((resolve,reject)=>{loader.onError.add(e=>reject(Error(e.message||e)));for(const p of urls)loader.add('/asset/'+p);loader.load(resolve);});
const background=new PIXI.Sprite(loader.resources['/asset/'+timeline.theme.background].texture);
background.anchor.set(.5);background.position.set(568,320);
background.rotation=(timeline.theme.background_rotation_deg||0)*Math.PI/180;
const quarter=Math.abs(timeline.theme.background_rotation_deg||0)%180===90;
const bw=quarter?background.texture.height:background.texture.width,bh=quarter?background.texture.width:background.texture.height;
background.scale.set(Math.max(1136/bw,640/bh));stage.addChild(background,characterLayer);
await document.fonts.ready;
const dialogue=new ScenarioPlayer();dialogue.speed=250;dialogue.controlFrame('/asset/'+timeline.theme.ui_frame);stage.addChild(dialogue.stageObj);
const recIndicator=new PIXI.Container();
const recDot=new PIXI.Graphics();recDot.beginFill(0xed748a).drawCircle(0,0,3.5).endFill();recDot.position.set(1055,41);
const recText=new PIXI.Text('REC',{fontFamily:'Yu Gothic',fontSize:13,fontWeight:'600',letterSpacing:2,fill:0xa6717d});recText.position.set(1065,32);
recIndicator.addChild(recDot,recText);stage.addChild(recIndicator);
document.querySelector('#rec').style.display='none';
let actors=new Map(),current=-1,dialogLine=null;
function reset(){
  for(const a of actors.values()){characterLayer.removeChild(a.element);a.element.destroy({children:true});}
  actors=new Map();Object.entries(timeline.actors).forEach(([id,c],i)=>actors.set(id,new NativeActor(id,c,raws[i],loader.resources['/asset/'+c.asset_dir+'/data.json'].spineData,characterLayer)));
  dialogue.reset();dialogLine=null;current=-1;
}
reset();
function lineAt(frame){return timeline.lines.find(l=>l.start<=frame&&frame<l.end);}
function positionAt(frame,event){
  const u=Math.max(0,Math.min(1,(frame-event.frame)/(event.transition_frames||1)));
  const t=event.easing==='linear'?u:u*u*(3-2*u);
  return (event.from_x||0)+((event.shift_x||0)-(event.from_x||0))*t;
}
function renderOne(frame,dt){
  const line=lineAt(frame),status={},positions={},gestures={};let rec=false;
  for(const e of timeline.events){
    if(e.frame>frame)break;
    if(e.type==='rec')rec=e.value;
    if(e.type==='position')positions[e.actor]=e;
    if(e.type==='gesture'&&frame<e.frame+(e.duration_frames||fps*3))gestures[e.actor]=e;
    if(e.type==='pose'&&(!e.duration_frames||frame<e.frame+e.duration_frames))status[e.actor]={...(status[e.actor]||{}),...e};
  }
  for(const [id,a] of actors){
    const speaking=line?.speaker===id;
    const d=line?.direction,ev=status[id];
    const pose=ev?.pose||(speaking?d?.face_semantic:d?.listener?.[id])||a.config.initial_pose;
    const bodyPose=ev?.body_pose||(speaking?d?.body_pose:d?.listener_body?.[id])||a.config.initial_body;
    const gesture=gestures[id];
    a.step(dt,pose,bodyPose,{voiceActive:speaking&&frame<line.voice_end,voiceId:line?.id,
      shiftX:positions[id]?positionAt(frame,positions[id]):0,
      gesture:gesture?.animation,gestureToken:gesture?.id});
  }
  recIndicator.visible=rec&&timeline.theme.show_rec!==false;
  dialogue.stageObj.visible=!!line;
  if(line&&line.id!==dialogLine){dialogue.reset();dialogue.controlSpeaker(timeline.actors[line.speaker].name);dialogue.play(line.text_zh);dialogLine=line.id;}
  dialogue.update(dt*60);
  if(line&&frame<line.voice_end)dialogue._arrowObj.visible=false;
  if(line&&frame>=line.voice_end&&!dialogue._textPlayer.playing)dialogue._showArrow();
  renderer.render(stage);
}
const seek=document.querySelector('#seek');seek.max=timeline.total_frames-1;
function setFrame(frame){
  if(!Number.isInteger(frame)||frame<0||frame>=timeline.total_frames)throw Error('Invalid frame');
  if(frame<current)reset();
  while(current<frame){current++;renderOne(current,current?1/fps:0);}
  seek.value=frame;document.querySelector('#position').textContent=`${(frame/fps).toFixed(2)}s · ${lineAt(frame)?.id||'入场'}`;
}
function resize(){if(!exporting){const b=document.querySelector('#viewport');stageElement.style.transform=`scale(${Math.min(b.clientWidth/1920,b.clientHeight/1080)})`;}}
window.addEventListener('resize',resize);resize();setFrame(0);
const masterGain=10**((timeline.audio_master_db||0)/20);
const audios=new Map(timeline.lines.filter(l=>l.audio).map(l=>{const a=new Audio('/asset/'+l.audio);a.volume=masterGain;return [l.id,a];}));
const music=(timeline.music||[]).map(cue=>({cue,audio:new Audio('/asset/'+cue.path),running:false}));
let playing=false,epoch=0,active=null,audioId=null;
function stop(){active?.pause();active=null;audioId=null;for(const m of music){m.audio.pause();m.running=false;}}
function syncMusic(frame){
  for(const m of music){const s=cueAtFrame(m.cue,frame,fps);
    m.audio.volume=Math.min(1,s.gain*masterGain);
    if(s.active){if(!m.running||Math.abs(m.audio.currentTime-s.sourceSeconds)>.25){m.audio.currentTime=s.sourceSeconds;m.audio.play().catch(()=>{});m.running=true;}}
    else if(m.running){m.audio.pause();m.audio.currentTime=0;m.running=false;}
  }
}
function tick(now){
  if(!playing)return;
  const frame=Math.min(timeline.total_frames-1,Math.floor((now-epoch)*fps/1000));setFrame(frame);
  const line=lineAt(frame);
  if(line?.id!==audioId){active?.pause();active=null;audioId=null;if(line?.audio&&frame<line.voice_end){active=audios.get(line.id);audioId=line.id;active.currentTime=(frame-line.start)/fps;active.play().catch(()=>{});}}
  syncMusic(frame);
  if(frame<timeline.total_frames-1)requestAnimationFrame(tick);else{playing=false;stop();}
}
document.querySelector('#play').onclick=()=>{playing=!playing;if(playing){if(current>=timeline.total_frames-1)setFrame(0);epoch=performance.now()-current/fps*1000;requestAnimationFrame(tick);}else stop();};
seek.oninput=()=>{playing=false;stop();setFrame(Number(seek.value));};
const jump=document.querySelector('#line-jump');for(const l of timeline.lines){const o=document.createElement('option');o.value=l.start;o.textContent=l.id+' · '+l.text_zh.slice(0,18);jump.append(o);}jump.onchange=()=>{playing=false;stop();setFrame(Number(jump.value));};
document.querySelector('#status').textContent='官网 Pixi4.7 / Spine 后端 · 原生动作';
window.scvideo={ready:true,setFrame,capturePng:()=>renderer.view.toDataURL('image/png').split(',')[1],inspectActor:id=>actors.get(id),diagnostics:()=>({frame:current,errors:[...new Set(errors)],backend:'official-live-enza',PIXI:PIXI.VERSION,
  rec_visible:recIndicator.visible,music:music.map(m=>({id:m.cue.id,...cueAtFrame(m.cue,current,fps)})),
  renderer:{type:renderer.type,width:renderer.view.width,height:renderer.view.height,logicalWidth:1136,logicalHeight:640,resolution:renderer.resolution,antialias:renderer.options?.antialias,roundPixels:PIXI.settings.ROUND_PIXELS},
  dialog:{implementation:'ShinyScenarioViewer/ScenarioPlayer+TextPlayer',speaker:dialogue._speakerObj?.text,text:dialogue._textObj.text,
    textResolution:dialogue._textObj.resolution,speakerResolution:dialogue._speakerObj?.resolution,
    overflow:dialogue._textObj.height>96||dialogue._textObj.width>665},actors:[...actors.values()].map(a=>a.diagnostics())})};
