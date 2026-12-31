"""Bearer-authenticated JSON API for agent clients. No production web UI."""
from __future__ import annotations
from contextlib import asynccontextmanager
import hmac
import json
import mimetypes
import threading

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, JSONResponse

from . import production, tasks
from .store import *


def create_app(start_worker=True):
    credentials=init_secrets();stop=threading.Event();threads=[]
    def worker():
        while not stop.is_set():
            try:worked=tasks.worker_once()
            except Exception:worked=False
            if not worked:stop.wait(.5)
    def orchestrate():
        from ..orchestration.runtime import worker_once
        while not stop.is_set():
            try:worked=worker_once()
            except Exception:worked=False
            if not worked:stop.wait(.75)
    @asynccontextmanager
    async def lifespan(app):
        if start_worker:
            for name,callback in (('scvideo-fixed-worker',worker),('scvideo-langgraph',orchestrate)):
                thread=threading.Thread(target=callback,name=name,daemon=True);threads.append(thread);thread.start()
        yield
        stop.set()
        for thread in threads:thread.join(timeout=2)
    app=FastAPI(title='SC Video agent production API',version='2.0.0',lifespan=lifespan,
                docs_url=None,redoc_url=None)

    @app.middleware('http')
    async def boundary(request,call_next):
        if request.headers.get('content-length') and int(request.headers['content-length'])>2*1024*1024:
            return JSONResponse({'error':'Request exceeds 2 MiB'},status_code=413)
        if request.method not in ('GET','HEAD','POST'):return JSONResponse({'error':'Method not allowed'},status_code=405)
        if request.method=='POST':
            raw=await request.body()
            if len(raw)>2*1024*1024:return JSONResponse({'error':'Request exceeds 2 MiB'},status_code=413)
            try:
                if raw:safe_json(json.loads(raw,parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite JSON'))))
            except (ValueError,TypeError):return JSONResponse({'error':'Invalid JSON'},status_code=400)
        response=await call_next(request)
        response.headers['Cache-Control']='no-store';response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        return response

    @app.exception_handler(ValueError)
    async def invalid(request,exc):return JSONResponse({'error':str(exc)},status_code=409)
    @app.exception_handler(FileNotFoundError)
    async def absent(request,exc):return JSONResponse({'error':'Requested registered object was not found'},status_code=404)

    def auth(request,review=False):
        header=request.headers.get('authorization','')
        token=header[7:] if header.startswith('Bearer ') else ''
        if token:
            key='review_token' if review else 'workflow_token'
            if hmac.compare_digest(token,credentials[key]):return 'authenticated_reviewer' if review else 'workflow'
            # Review role can read data, but cannot masquerade as the workflow.
            if not review and hmac.compare_digest(token,credentials['review_token']):return 'reviewer'
        raise HTTPException(401,'Separate workflow/reviewer authorization required')

    def review_auth(request,body):
        source=auth(request,review=True)
        reference=body.get('decision_reference')
        if not isinstance(reference,str) or not 1<=len(reference.strip())<=2000:
            raise ValueError('Explicit decision_reference required; an agent assertion is not proof of human review')
        return source

    @app.get('/health')
    def health():
        verify_policy();return {'ok':True,'service':'scvideo-studio','orchestration':'local_langgraph',
                                'interface':'agent_json_v2','worker':start_worker}

    @app.get('/v1/catalog')
    def catalog_api(request:Request):auth(request);return production.catalog()

    @app.get('/v1/runs')
    def list_runs(request:Request):
        auth(request);return [public_run(read_json(p)) for p in sorted((STATE/'runs').glob('*/run.json'),reverse=True)]

    @app.post('/v1/runs')
    def create(request:Request,body:dict):auth(request);return production.create_run(body)

    @app.get('/v1/runs/{run_id}')
    def get_run(request:Request,run_id:str):
        auth(request);value=load_run(run_id);return public_run(value)|{'document':production.document(value)}

    @app.post('/v1/runs/{run_id}/fork')
    def fork(request:Request,run_id:str,body:dict):auth(request);return production.create_run(body,parent=load_run(run_id))

    @app.get('/v1/runs/{run_id}/context')
    def get_context(request:Request,run_id:str):auth(request);return production.context(run_id)

    @app.get('/v1/runs/{run_id}/review-packet')
    def review_packet(request:Request,run_id:str):
        auth(request)
        from .packets import review_packet
        return review_packet(run_id)

    @app.post('/v1/runs/{run_id}/draft')
    def draft(request:Request,run_id:str,body:dict):auth(request);return production.save_draft(run_id,body)

    @app.post('/v1/runs/{run_id}/ai-review')
    def ai_review(request:Request,run_id:str,body:dict):auth(request);return production.save_ai_review(run_id,body)

    @app.post('/v1/runs/{run_id}/ai-write')
    def ai_write(request:Request,run_id:str,body:dict):
        auth(request)
        from .llm import invoke
        return invoke(run_id,body,'writer')

    @app.post('/v1/runs/{run_id}/ai-check')
    def ai_check(request:Request,run_id:str,body:dict):
        auth(request)
        from .llm import invoke
        return invoke(run_id,body,'reviewer')

    @app.post('/v1/runs/{run_id}/ai-stage')
    def ai_stage(request:Request,run_id:str,body:dict):
        auth(request)
        from .llm import invoke
        return invoke(run_id,body,'director')

    @app.get('/v1/runs/{run_id}/flow')
    def flow_status(request:Request,run_id:str):
        auth(request);load_run(run_id)
        from ..orchestration.runtime import status
        return status(run_id)

    @app.post('/v1/runs/{run_id}/flow/start')
    def flow_start(request:Request,run_id:str,body:dict):
        auth(request,review=True)
        from ..orchestration.runtime import start
        return start(run_id,body)

    @app.post('/v1/runs/{run_id}/flow/command')
    def flow_command(request:Request,run_id:str,body:dict):
        source=auth(request,review=True)
        from ..orchestration.runtime import command
        return command(run_id,body,source)

    @app.post('/v1/runs/{run_id}/script-review')
    def script_review(request:Request,run_id:str,body:dict):
        source=review_auth(request,body);return production.review_script(run_id,body,source)

    @app.post('/v1/runs/{run_id}/staging')
    def stage(request:Request,run_id:str,body:dict):auth(request);return production.staging(run_id,body)

    @app.post('/v1/runs/{run_id}/staging-review')
    def stage_review(request:Request,run_id:str,body:dict):
        source=review_auth(request,body);return production.review_staging(run_id,body,source)

    @app.post('/v1/runs/{run_id}/tasks')
    def queue(request:Request,run_id:str,body:dict):auth(request);return tasks.enqueue(run_id,body)

    @app.get('/v1/runs/{run_id}/tasks')
    def task_list(request:Request,run_id:str):
        auth(request);load_run(run_id)
        return [tasks.public_task(t) for p in sorted((STATE/'tasks').glob('*/task.json'),reverse=True)
                if (t:=read_json(p))['run_id']==run_id]

    @app.get('/v1/tasks/{task_id}')
    def task_status(request:Request,task_id:str):auth(request);return tasks.public_task(read_json(task_dir(task_id)/'task.json'))

    @app.get('/v1/runs/{run_id}/candidates')
    def candidate_list(request:Request,run_id:str):auth(request);return tasks.candidates(run_id)

    @app.post('/v1/runs/{run_id}/voice-review')
    def voice_review(request:Request,run_id:str,body:dict):
        source=review_auth(request,body);return tasks.select_voice(run_id,body,source)

    @app.post('/v1/runs/{run_id}/voice-reject')
    def voice_reject(request:Request,run_id:str,body:dict):
        source=review_auth(request,body);return tasks.reject_voice(run_id,body,source)

    @app.post('/v1/runs/{run_id}/video-review')
    def video_review(request:Request,run_id:str,body:dict):
        source=review_auth(request,body);return tasks.approve_video(run_id,body,source)

    @app.get('/v1/runs/{run_id}/history')
    def history(request:Request,run_id:str):auth(request);load_run(run_id);return [read_json(p) for p in sorted((run_dir(run_id)/'history').glob('*.json'))]

    @app.get('/media/{run_id}/{media_id}')
    def get_media(request:Request,run_id:str,media_id:str):
        auth(request);item=media_record(run_id,media_id);path=scoped(item['file']['path'])
        return FileResponse(path,media_type=mimetypes.guess_type(path.name)[0] or 'application/octet-stream')

    return app


def main():
    import argparse,uvicorn
    parser=argparse.ArgumentParser();parser.add_argument('--host',default='127.0.0.1');parser.add_argument('--port',type=int,default=8766)
    parser.add_argument('--no-worker',action='store_true');args=parser.parse_args()
    print('Agent JSON API: http://127.0.0.1:'+str(args.port)+' ; use scvideo.py agent --help. No web UI.',flush=True)
    uvicorn.run(create_app(not args.no_worker),host=args.host,port=args.port,access_log=False)


if __name__=='__main__':main()
