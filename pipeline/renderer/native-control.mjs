// Verified against the Character controller in the official live app snapshot.
// Original assets remain unchanged. No procedural bone motion is applied.
export class NativeControl {
  constructor(sprite, raw) {
    this.sprite=sprite;this.raw=raw;this.log=[];this.bodyName=null;this.shown={};
    this.state=sprite.state;this.stateData=sprite.stateData;
  }
  require(name){if(!this.sprite.spineData.findAnimation(name))throw Error(`Missing native animation: ${name}`);return name;}
  set(track,name,loop=true,overlay=false){
    this.require(name);
    const events=this.raw.animations[name]?.events||[];
    const loopStart=events.find(e=>e.name==='loop_start')?.time;
    const previous=this.state.getCurrent(track)?.animation.name;
    const relay=previous&&this.raw.animations[previous]?.events?.find(e=>e.name==='relay')?.string;
    let entry;
    if(relay){
      this.require(relay);this.stateData.setMix(previous,relay,.3);this.stateData.setMix(relay,name,.3);
      this.state.setAnimation(track,relay,false);
      entry=this.state.addAnimation(track,name,loopStart?false:loop,0);
      this.log.push({type:'relay',track,from:previous,relay,to:name});
    }else{
      if(previous)this.stateData.setMix(previous,name,.3);
      entry=this.state.setAnimation(track,name,loopStart?false:loop);
    }
    if(overlay)entry.alpha=.99;
    if(loopStart){
      const listener={complete:()=>{
        if(this.state.getCurrent(track)?.animation.name!==name)return;
        const next=this.state.setAnimation(track,name,false);next.listener=listener;
        next.trackTime=loopStart;if(overlay)next.alpha=.99;
        this.log.push({type:'loop',track,name,loopStart});
      }};
      entry.listener=listener;
    }
    this.log.push({type:'start',track,name,entryTime:0,loopStart:loopStart??null});
    return entry;
  }
  pose(body,face,eye=null){
    if(body!==this.shown.body){this.set(0,body);this.shown.body=body;}
    if(face!==this.shown.face){this.set(1,face,true,true);this.shown.face=face;}
    if(eye!==this.shown.eye){
      if(eye)this.set(3,eye,true,true);
      else if(this.shown.eye)this.state.setEmptyAnimation(3,.3);
      this.shown.eye=eye;
    }
  }
  gesture(name,token){
    if(!name||this.gestureToken===token)return;
    this.gestureToken=token;
    const entry=this.set(2,name,false,true);
    entry.listener={complete:()=>{
      if(this.state.getCurrent(2)===entry)this.state.setEmptyAnimation(2,.3);
    }};
  }
  mouth(name,voiceActive,voiceId,closedName){
    if(voiceActive){
      if(this.shown.mouth!==name||this.voiceId!==voiceId||!this.wasSpeaking){
        this.lip=this.set(5,name,true,true);this.voiceId=voiceId;this.shown.mouth=name;this.lipBase=name;this.lipKind='dynamic';
      }
      this.lip.timeScale=1;
    }else if(!this.lip||this.lipBase!==name){
      // Native *_s clips provide the matching closed attachment. Their zero
      // duration is intentional; keep timeScale=1 so the transition can finish.
      this.lip=this.set(5,closedName,false,true);this.lipBase=name;this.lipKind='closed';this.shown.mouth=closedName;
    }else if(this.lipKind==='dynamic'){this.lip.trackTime=0;this.lip.timeScale=0;}
    this.wasSpeaking=voiceActive;
  }
}
