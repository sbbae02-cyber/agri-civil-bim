"""Local CLI/MCP smoke tests using only synthetic/public documents."""
import argparse, json, subprocess, threading, queue, time
from pathlib import Path
from scripts.manifest_paths import ensure_new_directory, resolve_manifest_source
ROOT=Path(__file__).resolve().parents[1]
WORKSPACE_ROOT=ROOT.parents[1]
def cli(args,timeout=120):
    p=subprocess.run(['cmd','/c','npx','-y','kordoc',*map(str,args)],capture_output=True,encoding='utf8',errors='replace',timeout=timeout,cwd=ROOT)
    return {'command':['kordoc',*map(str,args)],'exit_code':p.returncode,'stdout':p.stdout,'stderr':p.stderr}
def generate_args(markdown,output):
    """Keep source table-row order instead of moving total rows to the top."""
    return ['generate',markdown,'--preset','보고서','--total-row','keep','-o',output]
def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',type=Path,default=WORKSPACE_ROOT/'manifest.json')
    parser.add_argument('--public-root',type=Path,default=WORKSPACE_ROOT/'data/public')
    parser.add_argument('--output-dir',type=Path,default=ROOT/'_work/T01/kordoc')
    args=parser.parse_args(argv)
    manifest_path=args.manifest.resolve(strict=True); public_root=args.public_root.resolve(strict=True); out=args.output_dir
    m=json.loads(manifest_path.read_text(encoding='utf8'))
    src=next(f for f in m['files'] if f['code']=='KDS 67 45 20' and f['role']=='전문')
    source=resolve_manifest_source(manifest_path.parent,public_root,src.get('path'),expected_sha256=src.get('sha256'),require_sha256=True)
    ensure_new_directory(out,'kordoc probe output directory')
    results={'version':cli(['--version'])}
    md=out/'sample.md'; md.write_text('# 로컬 변환 시험\n\n공개 도구의 문서 변환 기능을 확인하는 가상 문서입니다.\n\n| 항목 | 상태 |\n|---|---|\n| 외부 전송 | 없음 |\n',encoding='utf8')
    hwpx=out/'sample.hwpx'
    results['generate']=cli(generate_args(md,hwpx))
    if hwpx.exists():
        results['lint']=cli(['lint',hwpx,'--json'])
        results['roundtrip']=cli([hwpx,'-o',out/'sample_roundtrip.md'])
        results['chunks']=cli([hwpx,'--format','chunks','-o',out/'sample_chunks.json'])
    results['public_hwp']=cli([source,'-o',out/'KDS_67_45_20.md'])
    results['public_chunks']=cli([source,'--format','chunks','-o',out/'KDS_67_45_20.chunks.json'])
    proc=subprocess.Popen(['cmd','/c','npx','-y','kordoc','mcp'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8',errors='replace',cwd=ROOT)
    q=queue.Queue()
    threading.Thread(target=lambda:[q.put(line) for line in proc.stdout],daemon=True).start()
    def send(obj): proc.stdin.write(json.dumps(obj)+'\n');proc.stdin.flush()
    def receive(wanted):
        until=time.monotonic()+45
        while time.monotonic()<until:
            line=q.get(timeout=max(0.01,until-time.monotonic()))
            try: msg=json.loads(line)
            except ValueError: continue
            if msg.get('id')==wanted:return msg
        raise TimeoutError('MCP response timeout')
    try:
        send({'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2024-11-05','capabilities':{},'clientInfo':{'name':'local-probe','version':'1'}}})
        results['mcp_initialize']=receive(1)
        send({'jsonrpc':'2.0','method':'notifications/initialized'})
        send({'jsonrpc':'2.0','id':2,'method':'tools/list','params':{}})
        response=receive(2); results['mcp_tools']=response
        results['mcp_tool_count']=len(response.get('result',{}).get('tools',[]))
    except Exception as e:results['mcp_error']=f'{type(e).__name__}: {e}'
    finally:
        proc.stdin.close()
        try:proc.wait(timeout=10)
        except subprocess.TimeoutExpired:proc.terminate()
    with (out/'results.json').open('x',encoding='utf8') as stream: json.dump(results,stream,ensure_ascii=False,indent=2)
    print(json.dumps({k:v.get('exit_code') if isinstance(v,dict) and 'exit_code' in v else v for k,v in results.items() if not k.startswith('mcp_') or k in ['mcp_tool_count','mcp_error']},ensure_ascii=False))
if __name__=='__main__':main()
