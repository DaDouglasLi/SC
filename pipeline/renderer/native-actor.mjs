import {NativeControl} from './native-control.mjs';
export class NativeActor {
  constructor(id,config,raw,data,parent){
    this.id=id;this.config=config;this.raw=raw;
    this.element=new PIXI.Container();parent.addChild(this.element);
    // This is the same wrapper used by the live game, including ms -> s update.
    this.sprite=new ezg.spine.Spine(data);this.sprite.autoUpdate=false;
    this.element.addChild(this.sprite);
    this.sprite.position.set(config.stage_x,config.stage_y);
    this.sprite.scale.set(config.stage_scale);
    this.sprite.skeleton.setToSetupPose();this.sprite.skeleton.updateWorldTransform();
    this.control=new NativeControl(this.sprite,raw);
  }
  step(dt,pose,bodyPose,context){
    const face=this.config.poses[pose];const body=this.config.poses[bodyPose||pose];
    if(!face||!body)throw Error(`Undefined native pose ${this.id}: ${pose}/${bodyPose}`);
    this.control.pose(body.body,face.face,context.eye??face.eye??null);
    this.control.gesture(context.gesture,context.gestureToken);
    this.control.mouth(face.mouth,context.voiceActive,context.voiceId,face.mouth_closed);
    this.element.position.set(context.shiftX||0,0);
    this.sprite.update(dt*1000);
  }
  diagnostics(){
    const s=this.sprite.skeleton,c=this.control;
    return {id:this.id,backend:'official-live-enza/Pixi4.7',shown:c.shown,
      tracks:this.sprite.state.tracks.map(e=>e?{name:e.animation.name,time:e.getAnimationTime(),trackTime:e.trackTime,alpha:e.alpha,loop:e.loop}:null),
      hip:{x:s.findBone('hip').x,y:s.findBone('hip').y,worldY:s.findBone('hip').worldY},
      mouth:s.findSlot('mouth').getAttachment()?.name,
      boneOverrides:0,proceduralBreathing:false,events:c.log};
  }
}
