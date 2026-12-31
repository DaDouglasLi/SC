// Read-only diagnostics for original rigs with different bone/slot names.
// No animation, attachment, track, bone, scene or protected method is modified.
export function inspectNative({ids,timeline,frame}){
  const actors=ids.map(id=>window.scvideo.inspectActor(id));
  if(actors.every(a=>a.sprite.skeleton.findBone('hip')&&a.sprite.skeleton.findSlot('mouth')))
    return window.scvideo.diagnostics();
  const canvas=document.querySelector('#native-layer canvas');
  if(!canvas)throw Error('Missing original native canvas');
  const ratio=timeline.render_options?.pixel_ratio||1;
  return {frame,errors:[],backend:'official-live-enza',PIXI:PIXI.VERSION,
    diagnosticsMode:'rig-aware-read-only-v1',
    diagnosticScope:'Canvas and native actor tracks; legacy dialog/music inspector is not used for these rig layouts.',
    renderer:{width:canvas.width,height:canvas.height,logicalWidth:1136,logicalHeight:640,resolution:ratio},
    actors:actors.map(a=>{
      const skeleton=a.sprite.skeleton;
      const mouthSlots=[...new Set(Object.keys(a.raw.animations[a.control.lipBase]?.slots||{}))];
      return {id:a.id,backend:'official-live-enza/Pixi4.7',shown:{...a.control.shown},
        tracks:a.sprite.state.tracks.map(e=>e?{name:e.animation.name,time:e.getAnimationTime(),trackTime:e.trackTime,alpha:e.alpha,loop:e.loop}:null),
        mouthSlots:mouthSlots.map(name=>({name,attachment:skeleton.findSlot(name)?.getAttachment()?.name??null})),
        bones:skeleton.bones.map(b=>({name:b.data.name,x:b.x,y:b.y,worldY:b.worldY})),
        boneOverrides:0,proceduralBreathing:false,events:a.control.log};
    })};
}
