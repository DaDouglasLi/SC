"""Admit source-normalized profiles after fixed native smoke checks.

Technical admission does not approve new dialogue, voice performance, every
animation, every outfit, or scene composition. Never calls paid services.
"""
from pathlib import Path
import hashlib
import json
import sys
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'pipeline'))
from scvideo.project import read_json, write_json, scoped
from scvideo.contracts import file_ref, verify_policy, validate_document


def main():
    verify_policy()
    prepared=read_json(ROOT/'characters/onboarding/prepared.json')
    qa=read_json(ROOT/'characters/onboarding/native-qa.json')
    if qa['passed']!=29 or qa['total']!=29:raise ValueError('All 29 native smoke checks are required')
    exports=read_json(ROOT/'characters/onboarding/export-qa.json')
    if not exports['pass'] or len(exports['cases'])!=3:raise ValueError('Six special rigs require actual export checks')
    baseline=read_json(ROOT/'characters/onboarding/baseline.json')
    for item in baseline['files']:
        if item['path']=='characters/registry.json':continue
        if file_ref(scoped(item['path']))['sha256']!=item['sha256']:raise ValueError('Preserved input changed: '+item['path'])
    registry=read_json(ROOT/'characters/registry.json');old_entries={cid:registry['characters'][cid] for cid in ('amana','tenka')}
    statuses={}
    for cid,item in prepared['characters'].items():
        case=qa['characters'][cid]
        if not case['pass']:raise ValueError('Native test failed: '+cid)
        cap=read_json(scoped(item['capabilities']));validate_document('character-capabilities.v1',cap)
        for f in cap['files']:
            if file_ref(scoped(f['name'],scoped(item['asset_dir'])))['sha256']!=f['sha256']:
                raise ValueError('Tested asset changed: '+cid)
        record={k:item[k] for k in ('profile','speech','voice','capabilities')}
        if cid in old_entries and record!=old_entries[cid]:raise ValueError('Existing character registry entry changed')
        registry['characters'][cid]=record
        preset_path=ROOT/'characters'/cid/'visuals'/f"{cap['outfit_id']}.preset.json"
        voice_source=read_json(ROOT/'characters'/cid/'voice.source.json')
        voice=read_json(scoped(item['voice']))
        if voice['reference_id']!=voice_source['reference_id']:raise ValueError('Voice source mismatch')
        # Native stage preset is deliberately small, not the test harness fields.
        config=case['config']
        template={k:config[k] for k in ('name','asset_dir','poses','initial_pose','initial_body')}
        # Static stage placement, based on sampled original motion bounds; never
        # modifies bones or adds motion. New scenes must check their own framing.
        import math
        template.update(stage_x=568,stage_y=max(430,math.ceil(24-.7*case['motionBounds']['minY'])),stage_scale=.7)
        write_json(preset_path,{'schema':'scvideo.character-stage-template.v1','actor':template,
                              'scope':'Explicit smoke-tested action subset; stage composition must be checked in each scene.',
                              'builtin_diagnostics_compatible':case['builtinDiagnosticsCompatible']})
        statuses[cid]={
            'name':item['display_name'],'admission':'source_normalized_and_native_smoke_tested',
            'writing_context_ready':True,'original_asset_version':item['spine_version'],
            'capabilities':item['capabilities'],'stage_template':preset_path.relative_to(ROOT).as_posix(),
            'tested_scope':case['scope'],'native_checks':len(case['checks']),
            'builtin_diagnostics_compatible':case['builtinDiagnosticsCompatible'],
            'diagnostic_limitation':case['diagnosticLimitation'],
            'export_diagnostics':'unchanged_legacy' if case['builtinDiagnosticsCompatible'] else 'independent_read_only_rig_aware_adapter_tested',
            'voice_metadata':{'reference_id':voice['reference_id'],'state':voice_source['state'],
                              'visibility':voice_source['visibility'],'sample_source':f'characters/{cid}/voice.source.json'},
            'new_voice_performance_review':'pending; no new TTS generated',
            'historical_completed_video':'episodes/halloween-twins-native/FINAL.json' if cid in old_entries else None,
            'canon_fact_review':'Upstream citations preserved; not independently verified against every original story.',
            'files':[file_ref(ROOT/'characters'/cid/f) for f in ('profile.json','speech.json','voice.json','writing.json','knowledge.json','voice.source.json')]+[file_ref(scoped(item['capabilities'])),file_ref(preset_path)]}
    if {cid:registry['characters'][cid] for cid in old_entries}!=old_entries:raise ValueError('Existing entries changed')
    write_json(ROOT/'characters/registry.json',registry)
    write_json(ROOT/'characters/production-status.json',{
        'schema':'scvideo.character-production-status.v1','characters':statuses,
        'source_commit':prepared['source_commit'],'native_qa':file_ref(ROOT/'characters/onboarding/native-qa.json'),
        'export_qa':file_ref(ROOT/'characters/onboarding/export-qa.json'),
        'diagnostic_adapter':file_ref(ROOT/'pipeline/renderer/inspect-native.mjs'),
        'limits':['All 29 have working writing data and tested original native action subsets.',
                  'Registration does not certify new dialogue, voice performance, all animations or other outfits.',
                  'Six rigs need the separately tested read-only export inspector. Direct calls to the old per-actor diagnostic method remain unsupported for those layouts.',
                  'Stage coordinates are a template, not approved scene composition.'],
        'preserved_baseline_files':len(baseline['files'])-1,'tts_calls':0})
    lines=['# 29人生产资料与准入状态','',
           '29人均已登记生产registry：人物资料与出处已结构化，默认原作Spine3.6资源已保存，基础动作／口型子集已实际运行检查。'
           '这表示可进入新片制作，不表示新台词、配音演技、所有动作、所有衣装或场景布局均已获认可。','',
           '[使用说明](README.md) · [机器状态](production-status.json) · [逐人原生检查](onboarding/native-qa.json) · [特殊骨骼导出检查](onboarding/export-qa.json)','',
           '| 角色 | 写作资料 | 默认衣装与模板 | 音色来源 | 准入与待审 |',
           '|---|---|---|---|---|']
    for cid,s in statuses.items():
        cap=read_json(scoped(s['capabilities']));outfit=cap['outfit_id']
        links=f'[{cid}/profile]({cid}/profile.json) · [完整分区]({cid}/writing.json) · [口语]({cid}/speech.json) · [事实索引]({cid}/knowledge.json)'
        visual=f'[{outfit}]({cid}/visuals/{outfit}.json) · [模板]({cid}/visuals/{outfit}.preset.json) · [检查图](onboarding/previews/{cid}.png)'
        voice=f'[元数据及公开试听]({cid}/voice.source.json)'
        lines.append(f'| {s["name"]} (`{cid}`) | {links} | {visual} | {voice} | {s["native_checks"]}项原生检查；新配音待试听 |')
    lines.extend(['','默认衣装合计约27.2MiB，原始字节不转换。原作文件已在Git忽略中，迁移时需要连同数据备份；Git提交本身不包含这些纹理／骨骼文件。','',
                  '六种不同骨骼命名：mano、hinana、nichika、mikoto、hana、haruki。导出已经接入并测试独立只读检查器；直接调用旧诊断方法仍不支持这些布局。新检查器不包含旧对话框／音乐诊断。原生控制器及模型保持不变。','',
                  '站位模板按测试动作范围预留头顶空间，角色横坐标可按场景设置；新增动作仍须重新检查边界。模板的asset_dir是仓库来源位置，materialize_actor会复制到新集并转换为集内相对路径。','',
                  '离线核验：`D:\\miniconda\\python.exe -X utf8 -B pipeline/tools/verify_roster.py`。本次未调用TTS或付费模型。',''])
    (ROOT/'characters/production-status.md').write_text('\n'.join(lines),encoding='utf8')
    print(json.dumps({'registered':len(statuses),'native_passed':qa['passed'],'preserved_existing_entries':True,
                      'builtin_diagnostics_exceptions':[cid for cid,s in statuses.items() if not s['builtin_diagnostics_compatible']],
                      'tts_calls':0},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
