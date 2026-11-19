"""Run copied fail-closed plan policy before model-neutral BIM packet validation."""
from __future__ import annotations
import argparse, json
from pathlib import Path
from typing import Any
import harness_policy
import validate_bim_packet

ROOT=Path(__file__).resolve().parents[1]
LIMITATIONS=[
    "local synthetic/public/code workflow gate only; it is not institutional approval",
    "policy diagnostic paths and rejected input values are withheld from this output",
    "a Git warning does not establish commit approval or publication readiness",
]
def failure(message:str)->dict[str,Any]: return {"valid":False,"errors":[message],"packet":None,"limitations":LIMITATIONS}
def plan_schema_errors(plan:Any)->list[str]:
    if not isinstance(plan,dict): return ["plan must be an object"]
    errors=[]
    reads=plan.get("reads",[])
    if not isinstance(reads,list): errors.append("reads must be an array")
    else:
        for item in reads:
            if not isinstance(item,dict): errors.append("reads entries must be objects"); continue
            if not isinstance(item.get("path"),str) or not item["path"].strip(): errors.append("reads path must be a non-blank string")
            if "mode" in item and not isinstance(item["mode"],str): errors.append("reads mode must be a string")
    if not isinstance(plan.get("steps"),list): errors.append("steps must be an array")
    failures=plan.get("consecutive_failures",0)
    if isinstance(failures,bool) or not isinstance(failures,int) or failures<0: errors.append("consecutive_failures must be a non-negative integer")
    if plan.get("source_policy_ack") is not True: errors.append("source_policy_ack must be true")
    return errors
def policy_summary(policy:dict[str,Any])->dict[str,Any]:
    return {"passed":bool(policy.get("passed")),"error_count":len(policy.get("errors",[])),"warning_count":len(policy.get("warnings",[])),"git_state":policy.get("git_state"),"checked_tracked_files":policy.get("checked_tracked_files")}
def build_result(root:Path,plan_path:Path,packet_path:Path)->dict[str,Any]:
    try: plan=json.loads(plan_path.read_text(encoding='utf-8'))
    except (OSError,UnicodeDecodeError,json.JSONDecodeError): return failure("plan is not valid JSON")
    if plan_schema_errors(plan): return failure("plan schema validation failed")
    try: policy=harness_policy.check(root,plan)
    except (OSError,RuntimeError,TypeError,ValueError): return failure("plan security gate could not complete")
    summary=policy_summary(policy)
    if not policy['passed']: return {"valid":False,"errors":["plan security gate failed"],"policy":summary,"packet":None,"limitations":LIMITATIONS}
    packet=validate_bim_packet.build_result(packet_path)
    return {"valid":bool(packet['valid']),"errors":[] if packet['valid'] else ["BIM packet validation failed"],"policy":summary,"packet":packet,"limitations":LIMITATIONS}
def main()->int:
    parser=argparse.ArgumentParser(); parser.add_argument('--plan',type=Path,required=True); parser.add_argument('--packet',type=Path,required=True); parser.add_argument('--output',type=Path,required=True); parser.add_argument('--root',type=Path,default=ROOT); args=parser.parse_args()
    if args.output.exists(): parser.error(f"refusing to overwrite existing output: {args.output}")
    result=build_result(args.root.resolve(),args.plan,args.packet); args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x',encoding='utf-8') as stream: json.dump(result,stream,ensure_ascii=False,indent=2); stream.write('\n')
    print(json.dumps({"valid":result['valid'],"errors":result['errors']},ensure_ascii=False)); return 0 if result['valid'] else 1
if __name__=='__main__': raise SystemExit(main())
