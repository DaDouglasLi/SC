export function cueAtFrame(cue,frame,fps){
  if(frame<cue.start||frame>=cue.end)return {active:false,gain:0,sourceSeconds:0};
  const elapsed=(frame-cue.start)/fps,left=(cue.end-frame-1)/fps;
  const envelope=Math.max(0,Math.min(1,cue.fade_in_seconds?elapsed/cue.fade_in_seconds:1,cue.fade_out_seconds?left/cue.fade_out_seconds:1));
  return {active:true,gain:10**(cue.gain_db/20)*envelope,sourceSeconds:elapsed};
}
