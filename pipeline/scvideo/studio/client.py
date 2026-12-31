"""Fixed agent CLI over the local JSON API. Never executes model-supplied code."""
from __future__ import annotations
import argparse
import json
import urllib.error
import urllib.request
from .store import scoped,read_json,atomic,identifier,init_secrets,safe_json

# action -> method, relative endpoint, required identifier, body, reviewer role
COMMANDS={
    'catalog':('GET','/v1/catalog',None,False,False),
    'runs':('GET','/v1/runs',None,False,False),
    'create':('POST','/v1/runs',None,True,False),
    'show':('GET','/v1/runs/{run}','run',False,False),
    'fork':('POST','/v1/runs/{run}/fork','run',True,False),
    'context':('GET','/v1/runs/{run}/context','run',False,False),
    'review-packet':('GET','/v1/runs/{run}/review-packet','run',False,False),
    'draft':('POST','/v1/runs/{run}/draft','run',True,False),
    'ai-write':('POST','/v1/runs/{run}/ai-write','run',True,False),
    'ai-check':('POST','/v1/runs/{run}/ai-check','run',True,False),
    'ai-stage':('POST','/v1/runs/{run}/ai-stage','run',True,False),
    'script-review':('POST','/v1/runs/{run}/script-review','run',True,True),
    'staging':('POST','/v1/runs/{run}/staging','run',True,False),
    'staging-review':('POST','/v1/runs/{run}/staging-review','run',True,True),
    'submit':('POST','/v1/runs/{run}/tasks','run',True,False),
    'tasks':('GET','/v1/runs/{run}/tasks','run',False,False),
    'task':('GET','/v1/tasks/{task}','task',False,False),
    'candidates':('GET','/v1/runs/{run}/candidates','run',False,False),
    'voice-review':('POST','/v1/runs/{run}/voice-review','run',True,True),
    'voice-reject':('POST','/v1/runs/{run}/voice-reject','run',True,True),
    'video-review':('POST','/v1/runs/{run}/video-review','run',True,True),
    'history':('GET','/v1/runs/{run}/history','run',False,False),
    'flow':('GET','/v1/runs/{run}/flow','run',False,False),
    'flow-start':('POST','/v1/runs/{run}/flow/start','run',True,True),
    'flow-command':('POST','/v1/runs/{run}/flow/command','run',True,True),
}
REVIEWS={'script-review','staging-review','voice-review','voice-reject','video-review'}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


def execute(action,*,run=None,task=None,request_path=None,reviewer=False,decision_reference=None,port=8766):
    if action not in COMMANDS:raise ValueError('Unknown fixed operation')
    if type(port) is not int or not 1<=port<=65535:raise ValueError('Invalid local API port')
    method,route,required,body_required,review_required=COMMANDS[action]
    if required=='run':identifier(run)
    if required=='task':identifier(task)
    if review_required and not reviewer:raise ValueError('This operation requires explicit --reviewer authorization')
    body=None
    if body_required:
        if not request_path:raise ValueError('A request JSON file inside sc is required')
        path=scoped(request_path)
        if path.stat().st_size>2*1024*1024:raise ValueError('Request exceeds 2 MiB')
        body=safe_json(read_json(path))
        if not isinstance(body,dict):raise ValueError('Request must be a JSON object')
    elif request_path:raise ValueError('This read operation takes no request body')
    if action in REVIEWS:
        if decision_reference is not None:body['decision_reference']=decision_reference
        ref=body.get('decision_reference')
        if not isinstance(ref,str) or not 1<=len(ref.strip())<=2000:
            raise ValueError('Provide the actual user decision reference; no automatic human approval')
    elif decision_reference is not None:raise ValueError('Decision references apply only to review operations')
    route=route.format(run=run,task=task)
    credentials=init_secrets();key=credentials['review_token' if reviewer else 'workflow_token']
    req=urllib.request.Request('http://127.0.0.1:'+str(port)+route,
        data=json.dumps(body,ensure_ascii=False).encode('utf8') if body is not None else None,
        headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'},method=method)
    try:
        with urllib.request.build_opener(NoRedirect).open(req,timeout=300) as response:return json.load(response)
    except urllib.error.HTTPError as error:
        raw=error.read(4096).decode('utf8','replace')
        try:message=json.loads(raw).get('error') or json.loads(raw).get('detail') or 'API refused request'
        except ValueError:message='API refused request'
        raise ValueError(f'Local API HTTP {error.code}: {message}') from None
    except urllib.error.URLError:
        raise ValueError('Local API unavailable/result unknown; inspect task/request records before retrying a paid operation') from None
    except TimeoutError:
        raise ValueError('Local API result unknown after timeout; inspect recorded requests before retrying') from None


def main(argv=None):
    parser=argparse.ArgumentParser(description='Fixed JSON commands for an agent; no web UI or arbitrary execution')
    parser.add_argument('action',choices=COMMANDS)
    parser.add_argument('--run',help='32-character run ID')
    parser.add_argument('--task',help='32-character task ID')
    parser.add_argument('--request',help='Request JSON file inside sc')
    parser.add_argument('--reviewer',action='store_true',help='Explicit use of the separate reviewer credential')
    parser.add_argument('--decision-reference',help='Reference to the actual user decision; does not prove human identity')
    parser.add_argument('--port',type=int,default=8766)
    parser.add_argument('--output',help='Optionally save returned JSON inside sc')
    args=parser.parse_args(argv)
    try:
        output=scoped(args.output) if args.output else None
        result=execute(args.action,run=args.run,task=args.task,request_path=args.request,
                       reviewer=args.reviewer,decision_reference=args.decision_reference,port=args.port)
        if output:atomic(output,result)
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (ValueError,FileNotFoundError,PermissionError) as error:parser.exit(1,str(error)+'\n')
