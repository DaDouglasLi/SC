// Episode-only parallel export. Each segment replays the same deterministic
// timeline from zero; concatenation copies H264 packets without recompression.
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {spawn} from 'node:child_process';
const ep=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..'),root=path.resolve(ep,'../..');
const tools=JSON.parse(fs.readFileSync(path.join(root,'.local/toolchain.json'),'utf8'));
const timeline=JSON.parse(fs.readFileSync(path.join(ep,'.build/timeline.json'),'utf8'));
const cfg=JSON.parse(fs.readFileSync(path.join(ep,'project.json'),'utf8'));
process.env.TEMP=process.env.TMP=path.join(root,'.local/tmp');
const first=Math.ceil(timeline.total_frames/2);
const fps=String(timeline.fps).split('/').map(Number).reduce((a,b)=>a/b);
const parts=[{start:0,frames:first},{start:first,frames:timeline.total_frames-first}];
function run(exe,args,label){return new Promise((resolve,reject)=>{
 const child=spawn(exe,args,{cwd:root,env:process.env,stdio:['ignore','pipe','pipe']});
 child.stdout.on('data',b=>process.stdout.write(`[${label}] ${b}`));child.stderr.on('data',b=>process.stderr.write(`[${label}] ${b}`));
 child.on('error',reject);child.on('close',code=>code===0?resolve():reject(Error(label+' exited '+code)));
});}
await Promise.all(parts.map((p,i)=>run(tools.node,[path.join(root,'pipeline/renderer/render.mjs'),ep,'--start',String(p.start),'--frames',String(p.frames),'--capture-format','png','--out',`render/segments/sharp-${i+1}.mp4`],`part ${i+1}`)));
const manifests=parts.map((p,i)=>JSON.parse(fs.readFileSync(path.join(ep,`render/segments/sharp-${i+1}.mp4.json`),'utf8')));
for(let i=0;i<parts.length;i++)if(manifests[i].start!==parts[i].start||manifests[i].frames!==parts[i].frames)throw Error('Segment coverage mismatch');
const list=path.join(ep,'render/segments/sharp-concat.txt');
fs.writeFileSync(list,parts.map((p,i)=>`file '${path.join(ep,`render/segments/sharp-${i+1}.mp4`).replaceAll('\\','/')}'\nduration ${(p.frames/fps).toFixed(12)}`).join('\n')+'\n');
const output=path.join(ep,`render/${cfg.output_name}.visual.mp4`);
await run(tools.ffmpeg,['-hide_banner','-loglevel','error','-y','-f','concat','-safe','0','-i',list,'-map','0:v:0','-c','copy','-movflags','+faststart',output],'concat');
const manifest={...manifests.at(-1),output,start:0,frames:timeline.total_frames,segments:parts,concatenated_without_reencoding:true};
fs.writeFileSync(output+'.json',JSON.stringify(manifest,null,2)+'\n');
console.log(JSON.stringify({output,frames:manifest.frames,segments:parts}));
