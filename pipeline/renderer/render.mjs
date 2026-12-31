import fs from 'node:fs';
import path from 'node:path';
import {createRequire} from 'node:module';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {serve,root,within} from './server.mjs';
import {inspectNative} from './inspect-native.mjs';

process.env.TEMP=process.env.TMP=path.join(root,'.local/tmp');
fs.mkdirSync(process.env.TEMP,{recursive:true});

const require=createRequire(import.meta.url);
const tools=JSON.parse(fs.readFileSync(path.join(root,'.local/toolchain.json'),'utf8'));
let playwright;try{playwright=require('playwright');}catch{playwright=require(tools.playwright_module);}
const args=process.argv.slice(2), project=args[0];
function option(name, fallback){const i=args.indexOf(name);return i<0?fallback:args[i+1];}
const screenshot=args.includes('--screenshot'), scale=Number(option('--scale','1'));
const captureFormat=option('--capture-format','png');
if(!['png','jpeg'].includes(captureFormat))throw Error('Unsupported capture format');
const start=Number(option('--start','0')), count=Number(option('--frames','0'));
if(!(scale>0&&scale<=1))throw Error('Scale must be (0,1]');
const {server,url,folder}=await serve(project);
let browser,encoder;
try{
  const timeline=JSON.parse(fs.readFileSync(path.join(folder,'.build/timeline.json'),'utf8'));
  const fps=timeline.fps.includes('/')?timeline.fps.split('/').map(Number).reduce((a,b)=>a/b):Number(timeline.fps);
  if(!Number.isInteger(start)||start<0||start>=timeline.total_frames)throw Error('Invalid start frame');
  const frames=count||timeline.total_frames-start;
  if(!Number.isInteger(frames)||frames<1||start+frames>timeline.total_frames)throw Error('Invalid frame range');
  fs.mkdirSync(path.join(folder,'output'),{recursive:true});
  browser=await playwright.chromium.launch({executablePath:tools.browser,headless:true,args:['--disable-crash-reporter','--disable-breakpad','--enable-webgl','--ignore-gpu-blocklist','--no-sandbox']});
  const context=await browser.newContext({viewport:{width:1920,height:1080},deviceScaleFactor:scale});
  const page=await context.newPage();const errors=[];page.on('pageerror',error=>errors.push(String(error)));
  const diagnosticsAt=frame=>page.evaluate(inspectNative,{ids:Object.keys(timeline.actors),timeline,frame});
  await page.goto(url+'/?export=1');await page.waitForFunction(()=>window.scvideo?.ready,{},{timeout:60000});
  await page.evaluate(frame=>window.scvideo.setFrame(frame),start);
  const output=within(folder,option('--out',screenshot?'output/preview.png':`output/${timeline.mode}.visual.mp4`));
  const finalFile=path.join(folder,'FINAL.json');
  if(fs.existsSync(finalFile)&&output===within(folder,JSON.parse(fs.readFileSync(finalFile,'utf8')).video))throw Error('Approved final video is protected; choose a separate output');
  fs.mkdirSync(path.dirname(output),{recursive:true});
  if(screenshot){await page.screenshot({path:output});console.log(JSON.stringify({output,diagnostics:await diagnosticsAt(start)}));}
  else{
    const native=timeline.render_backend==='enza-native';
    const outputFilter=timeline.render_options?.output_filter||'bilinear';
    if(!['bilinear','lanczos'].includes(outputFilter))throw Error('Unsupported output scaling filter');
    const resize=native?['-vf',`scale=${timeline.width}:${timeline.height}:flags=${outputFilter}`]:[];
    encoder=spawn(tools.ffmpeg,['-hide_banner','-loglevel','error','-y','-f','image2pipe','-vcodec',native||captureFormat==='png'?'png':'mjpeg','-framerate',String(fps),'-i','pipe:0','-an',...resize,'-c:v','libx264','-preset','fast','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',output],{stdio:['pipe','inherit','inherit']});
    const closed=once(encoder,'close');encoder.stdin.on('error',()=>{});
    for(let frame=start;frame<start+frames;frame++){
      let buffer;
      if(native){
        const png=await page.evaluate(f=>{window.scvideo.setFrame(f);return window.scvideo.capturePng();},frame);
        buffer=Buffer.from(png,'base64');
      }else{
        await page.evaluate(f=>window.scvideo.setFrame(f),frame);
        buffer=await page.screenshot(captureFormat==='jpeg'?{type:'jpeg',quality:100}:{type:'png'});
      }
      if(!encoder.stdin.write(buffer))await once(encoder.stdin,'drain');
      if((frame-start)%150===0)console.log(`frame ${frame-start}/${frames}`);
    }
    encoder.stdin.end();const [code]=await closed;if(code!==0)throw Error(`FFmpeg exited ${code}`);
    const diagnostics=await diagnosticsAt(start+frames-1);
    if(errors.length||diagnostics.errors.length)throw Error(JSON.stringify({errors,diagnostics}));
    const manifest={output,start,frames,fps,mode:timeline.mode,captureFormat:native?'native-canvas-png':captureFormat,nativeCanvas:native?{width:diagnostics.renderer.width,height:diagnostics.renderer.height,logicalWidth:1136,logicalHeight:640,pixelRatio:diagnostics.renderer.resolution,outputScale:outputFilter}:null,audio:false,diagnostics};
    fs.writeFileSync(output+'.json',JSON.stringify(manifest,null,2));console.log(JSON.stringify(manifest));
  }
  if(errors.length)throw Error(errors.join('\n'));
}finally{if(encoder&&!encoder.killed)encoder.kill();if(browser)await browser.close();await new Promise(resolve=>server.close(resolve));}
