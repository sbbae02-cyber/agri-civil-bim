"""Copied fail-closed plan policy for the common code repository; no file content is printed."""
from __future__ import annotations
import re, subprocess
from pathlib import Path

ALLOWED={'.py','.md','.json','.toml','.yml','.yaml','.sh','.cmd','.csv','.txt','.m','.bas','.ps1'}
SENSITIVE={'private','internal','원본','설계도서','내역서원본','고객','개인정보','cde','downloaded','cache','logs','node_modules','.venv'}
SECRET_NAMES={'.env','id_rsa','id_ed25519'}
def suspicious(path:Path)->bool:
    return path.name in SECRET_NAMES or (path.name.startswith('.env.') and path.name!='.env.example') or path.suffix.lower() in {'.pem','.key','.pfx','.p12'} or bool(set(p.lower() for p in path.parts)&SENSITIVE)
def git_paths(root:Path)->tuple[list[str],str]:
    result=subprocess.run(['git','-C',str(root),'rev-parse','--show-toplevel'],capture_output=True,text=True)
    if result.returncode:return [],'not_initialized'
    if Path(result.stdout.strip()).resolve()!=root.resolve():return [],'parent_repository_not_project'
    result=subprocess.run(['git','-C',str(root),'ls-files','-z','--cached'],capture_output=True)
    if result.returncode:raise RuntimeError('git index unavailable')
    return [p.decode('utf8') for p in result.stdout.split(b'\0') if p],'project'
def check(root:Path,plan:dict)->dict:
    root=Path(root).resolve()
    errors=[]; warnings=[]; tracked,state=git_paths(root)
    if state=='parent_repository_not_project':errors.append('Project must have an isolated Git repository')
    if state=='not_initialized':warnings.append('Git not initialized; commit gate will require project repository')
    for name in tracked:
        path=Path(name)
        if suspicious(path):errors.append('Prohibited tracked path: '+name);continue
        if path.suffix.lower() not in ALLOWED and path.name not in {'LICENSE','.gitignore','.gitattributes'}:errors.append('Binary or unsupported tracked file: '+name+'; publish generator instead')
    for skill in (root/'skills').glob('*/SKILL.md'):
        if len(skill.read_text(encoding='utf8').splitlines())>500:
            errors.append('SKILL.md exceeds 500 lines: '+str(skill.relative_to(root)))
    for item in plan.get('reads',[]):
        path=(root/item['path']).resolve()
        if not path.is_relative_to(root.resolve()):errors.append('Read escapes project');continue
        if suspicious(path.relative_to(root)):errors.append('Agent reading private/secret/cache paths is not authorized');continue
        if not path.exists():errors.append('Read target missing: '+item['path']);continue
        if path.stat().st_size>10*1024 and item.get('mode') not in ('search','range','metadata'):errors.append('Read >10KB must use search/range/metadata: '+item['path'])
        if item.get('mode')=='range' and not (isinstance(item.get('start'),int) and isinstance(item.get('count'),int) and 0<item['count']<=150):errors.append('Range requires start and count <=150')
    steps=plan.get('steps')
    if not isinstance(steps,list) or not steps:errors.append('Explicit steps required')
    if isinstance(steps,list) and len(steps)>=3:
        if not isinstance(plan.get('estimated_tokens'),int) or plan['estimated_tokens']<=0:errors.append('Work estimate required')
        if not plan.get('delegation_reason'):errors.append('Delegation rationale required; 51000 is user budget assumption, not measured cost')
    if plan.get('data_classification') not in ('public','synthetic','code'):errors.append('Agent workflow accepts public/synthetic/code only; internal data uses offline CLI outside agent context')
    if plan.get('external_upload',False):errors.append('External upload disabled')
    if plan.get('consecutive_failures',0)>=2:errors.append('Two failures: stop and report alternative before another attempt')
    if not plan.get('source_policy_ack'):errors.append('Evidence policy acknowledgement required')
    ignore=root/'.gitignore'
    if not ignore.exists():errors.append('.gitignore missing')
    else:
        text=ignore.read_text(encoding='utf8')
        for rule in ['.env','*.pem','id_rsa','data/downloaded/','data/cache/']:
            if rule not in text:errors.append('Missing ignore rule: '+rule)
    return {'passed':not errors,'errors':errors,'warnings':warnings,'git_state':state,'checked_tracked_files':len(tracked)}
