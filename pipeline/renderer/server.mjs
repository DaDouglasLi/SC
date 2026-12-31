// GET-only internal resource server for native frame rendering and QA.
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {verifyNativePolicy} from './native-policy.mjs';

export const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../..');
const here=path.dirname(fileURLToPath(import.meta.url));
export function within(base,value){const result=path.resolve(base,value);if(result!==base&&!result.startsWith(base+path.sep))throw Error('Path outside allowed directory');return result;}
const mime={'.html':'text/html; charset=utf-8','.css':'text/css','.mjs':'text/javascript','.js':'text/javascript','.json':'application/json','.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.svg':'image/svg+xml','.wav':'audio/wav','.mp3':'audio/mpeg','.mp4':'video/mp4'};
export async function serve(project,port=0){
  verifyNativePolicy(root);
  const folder=within(root,project), timelinePath=within(folder,'.build/timeline.json');
  if(JSON.parse(fs.readFileSync(timelinePath,'utf8')).render_backend!=='enza-native')throw Error('Only the verified native backend is active; historical backend is archived');
  const server=http.createServer(async(req,res)=>{
    try{
      const host=`127.0.0.1:${server.address().port}`;
      if(req.headers.host!==host){res.writeHead(403);res.end();return;}
      const url=new URL(req.url,'http://127.0.0.1');let file;
      if(req.method!=='GET'){res.writeHead(405);res.end();return;}
      if(url.pathname==='/api/timeline')file=timelinePath;
      else if(url.pathname==='/runtime/enza-game.js')file=within(here,'vendor/enza-native/live-engine.js');
      else if(url.pathname.startsWith('/vendor/')){
        const name=url.pathname.slice(8);
        if(!new Set(['shiny-scenario/TextPlayer.js','shiny-scenario/ScenarioPlayer.js']).has(name))throw Error('Not found');
        file=within(here,'vendor/'+name);
      }
      else if(url.pathname.startsWith('/asset/'))file=within(folder,decodeURIComponent(url.pathname.slice(7)));
      else{const allowed=new Set(['index-native.html','native-scene.mjs','native-actor.mjs','native-control.mjs','music.mjs','scene.css','shiny-globals.js']);const name=url.pathname==='/'?'index-native.html':url.pathname.slice(1);if(!allowed.has(name))throw Error('Not found');file=path.join(here,name);}
      const real=fs.realpathSync(file);
      if(!real.startsWith(root+path.sep))throw Error('Symlink outside project');
      res.writeHead(200,{'Content-Type':mime[path.extname(file)]||'application/octet-stream','Cache-Control':'no-store','X-Content-Type-Options':'nosniff'});
      fs.createReadStream(real).pipe(res);
    }catch(error){res.writeHead(404,{'Content-Type':'application/json'});res.end(JSON.stringify({error:String(error.message)}));}
  });
  await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(port,'127.0.0.1',resolve);});
  return {server,url:`http://127.0.0.1:${server.address().port}`,folder};
}
