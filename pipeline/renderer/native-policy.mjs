import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';

export function verifyNativePolicy(root){
  const policy=JSON.parse(fs.readFileSync(path.join(root,'contracts/native-policy.v1.json'),'utf8'));
  for(const item of policy.protected_files){
    const file=path.resolve(root,item.path);
    if(!file.startsWith(root+path.sep))throw Error('Policy path outside sc');
    const real=fs.realpathSync(file);
    if(!real.startsWith(root+path.sep))throw Error('Policy symlink outside sc');
    const hash=crypto.createHash('sha256').update(fs.readFileSync(real)).digest('hex');
    if(hash!==item.sha256)throw Error('Protected native implementation changed: '+item.path);
  }
  return policy;
}
