"""Credential-free speculative PR preview for the dedicated Task20 object module."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


def require(ok,message):
    if not ok: raise ValueError(message)


def audit(plan,bucket,commit):
    require(not plan.get('errored') and plan.get('complete',True) and not plan.get('deferred_changes'),'Incomplete preview.')
    rows=plan.get('resource_changes',[])
    require(len(rows)==1 and rows[0]['address']=='google_storage_bucket_object.release','Only the synthetic release object is allowed.')
    change=rows[0]['change']; value=change['after']
    require(change['actions']==['create'] and not change.get('before') and not change.get('importing'),'Preview must be a new-object create only.')
    require(value['bucket']==bucket and value['name']=='releases/task20/release.json' and value['content_type']=='application/json','Unexpected target object.')
    require(json.loads(value['content'])=={'exercise':'task20','environment':'approval-lab','source_commit':commit,'synthetic':True},'Unexpected object payload.')
    require(all(x.get('status')=='pass' for x in plan.get('checks',[])),'Unresolved input validation.')
    return {'create':1,'update':0,'delete':0,'address':rows[0]['address'],'bucket':bucket,'object_name':value['name'],'payload':json.loads(value['content'])}


def preview(source,bucket,commit,output,plugin_dir=None):
    require(re.fullmatch(r'devops-task20-940185739929-[a-f0-9]{8}',bucket),'Invalid dedicated bucket name.')
    require(re.fullmatch(r'[a-f0-9]{40}',commit),'Full source commit required.')
    source=Path(source).resolve(); output=Path(output).resolve(); output.mkdir(parents=True,exist_ok=True)
    environment={k:v for k,v in os.environ.items() if not k.startswith(('GOOGLE_','CLOUDSDK_','TF_CLI_ARGS')) and k not in ('TF_DATA_DIR','TF_WORKSPACE','ACTIONS_ID_TOKEN_REQUEST_TOKEN','ACTIONS_ID_TOKEN_REQUEST_URL')}
    for key in ('TF_LOG','TF_LOG_CORE','TF_LOG_PROVIDER'): environment[key]='OFF'
    environment['TF_IN_AUTOMATION']='true'
    # New empty local workspace: backend.tf and all existing states/inputs are deliberately excluded.
    with tempfile.TemporaryDirectory(prefix='task20-preview-') as temporary:
        work=Path(temporary)
        def tf(args,filename,allowed=(0,),module=work):
            p=subprocess.run(['terraform','-chdir='+str(module),*args],capture_output=True,text=True,encoding='utf-8',errors='replace',env=environment)
            text=p.stdout+p.stderr
            (output/filename).write_bytes(text.encode())
            require(p.returncode in allowed,'Terraform '+args[0]+' failed; see '+filename)
            return p.returncode,p.stdout
        tf(['fmt','-check','-recursive','-no-color'],'format.txt',module=source)
        for name in ('main.tf','versions.tf','.terraform.lock.hcl'): shutil.copy2(source/name,work/name)
        (work/'preview.auto.tfvars.json').write_text(json.dumps({'bucket_name':bucket,'source_commit':commit,'plan_only':True}),encoding='utf-8')
        args=['init','-backend=false','-input=false','-no-color','-lockfile=readonly']
        if plugin_dir: args.append('-plugin-dir='+str(Path(plugin_dir).resolve()))
        tf(args,'init.txt'); _,raw=tf(['validate','-json'],'validate.json'); require(json.loads(raw)['valid'],'Invalid module.')
        binary=work/'preview.tfplan'
        code,_=tf(['plan','-input=false','-no-color','-refresh=false','-detailed-exitcode','-out='+str(binary)],'plan.txt',(0,2))
        p=subprocess.run(['terraform','-chdir='+str(work),'show','-json',str(binary)],capture_output=True,text=True,encoding='utf-8',env=environment)
        require(p.returncode==0,'Cannot decode preview plan.')
        result=audit(json.loads(p.stdout),bucket,commit); require(code==2,'Expected one pending synthetic object create.')
    result.update(mode='speculative-empty-state-preview',live_cloud_refresh=False,cloud_credentials_used=False,cloud_writes=0,source_commit=commit,note='New-object proposal only. Approval job must initialize its dedicated real backend and review a fresh saved plan before apply. No binary/raw JSON/state is published.')
    (output/'summary.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,indent=2))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',default='infra/task20-release'); parser.add_argument('--bucket',required=True)
    parser.add_argument('--commit',required=True); parser.add_argument('--output',required=True); parser.add_argument('--plugin-dir')
    args=parser.parse_args()
    preview(args.source,args.bucket,args.commit,args.output,args.plugin_dir)
