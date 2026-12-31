"""Offline production-roster/source/asset/protected-baseline verification."""
from pathlib import Path
import sys,json
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'pipeline'))
from scvideo.project import scoped,read_json
from scvideo.contracts import file_ref,verify_policy,validate_document


def main():
    policy=verify_policy();registry=read_json(ROOT/'characters/registry.json')['characters']
    status=read_json(ROOT/'characters/production-status.json')
    if set(registry)!=set(status['characters']) or len(registry)!=29:raise ValueError('Incomplete production roster')
    for key in ('native_qa','export_qa','diagnostic_adapter'):
        expected=status[key]
        if file_ref(scoped(expected['path']))['sha256']!=expected['sha256']:raise ValueError('Admission evidence changed: '+key)
    qa=read_json(scoped(status['native_qa']['path']))
    files=0
    for cid,entry in registry.items():
        s=status['characters'][cid]
        for f in s['files']:
            if file_ref(scoped(f['path']))['sha256']!=f['sha256']:raise ValueError('Production data changed: '+f['path'])
            files+=1
        cap=read_json(scoped(entry['capabilities']));validate_document('character-capabilities.v1',cap)
        actor=read_json(scoped(s['stage_template']))['actor']
        for f in cap['files']:
            if file_ref(scoped(f['name'],scoped(actor['asset_dir'])))['sha256']!=f['sha256']:raise ValueError('Original asset changed: '+cid)
            files+=1
        writing=read_json(ROOT/'characters'/cid/'writing.json')
        for key in ('source','facts','fact_sources'):
            f=writing[key]
            if file_ref(scoped(f['path']))['sha256']!=f['sha256']:raise ValueError('Attributed reference changed: '+cid)
        if not qa['characters'][cid]['pass']:raise ValueError('Character did not pass native test')
    baseline=read_json(ROOT/'characters/onboarding/baseline.json')
    for f in baseline['files']:
        if f['path']=='characters/registry.json':continue
        if file_ref(scoped(f['path']))['sha256']!=f['sha256']:raise ValueError('Preserved baseline changed: '+f['path'])
    result={'pass':True,'registered_characters':len(registry),'production_files_and_assets_verified':files,
            'native_checks':sum(len(r['checks']) for r in qa['characters'].values()),
            'max_sampled_bone_error':max(r['boneError'] for r in qa['characters'].values()),
            'protected_native_files':len(policy['protected_files']),
            'preserved_baseline_files':len(baseline['files'])-1,'tts_calls':0}
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return result


if __name__=='__main__':main()
