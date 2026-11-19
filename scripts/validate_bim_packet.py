"""Validate model-neutral BIM packet metadata without opening model files."""
from __future__ import annotations
import argparse, json, math
from pathlib import Path
from typing import Any

SAFE_CLASSIFICATIONS={"synthetic","public","code"}

def nonblank_string(value:Any)->bool:
    return isinstance(value,str) and bool(value.strip())

def finite_number(value:Any)->bool:
    if isinstance(value,bool): return False
    if isinstance(value,int): return True
    return isinstance(value,float) and math.isfinite(value)

def valid_crs_id(value:Any)->bool:
    if not nonblank_string(value): return False
    upper=value.upper()
    return (upper.startswith("EPSG:") and bool(value[5:].strip())) or (upper.startswith("LOCAL:") and bool(value[6:].strip()))

def validate_packet(packet:Any)->list[str]:
    if not isinstance(packet,dict): return ["packet must be an object"]
    errors:list[str]=[]
    if not nonblank_string(packet.get("packet_id")): errors.append("packet_id must be a non-blank string")
    classification=packet.get("data_classification")
    if not isinstance(classification,str) or classification not in SAFE_CLASSIFICATIONS:
        errors.append("data_classification must be synthetic, public, or code; real/internal data is not accepted")
    inputs=packet.get("inputs")
    if not isinstance(inputs,list) or not inputs: return errors+["inputs must be a non-empty array"]
    declared_units=packet.get("declared_units")
    if not isinstance(declared_units,list) or not declared_units or not all(nonblank_string(unit) for unit in declared_units):
        errors.append("declared_units must be a non-empty array of non-blank strings"); declared_units=[]
    input_ids:set[str]=set()
    for index,item in enumerate(inputs):
        label=f"inputs[{index}]"
        if not isinstance(item,dict): errors.append(f"{label} must be an object"); continue
        for field in ("input_id","unit","evidence_id"):
            if not nonblank_string(item.get(field)): errors.append(f"{label} {field} must be a non-blank string")
        if not finite_number(item.get("value")): errors.append(f"{label} value must be a finite number")
        if not valid_crs_id(item.get("crs_id")): errors.append(f"{label} crs_id must be a non-blank EPSG: or LOCAL: identifier")
        input_id=item.get("input_id")
        if nonblank_string(input_id):
            if input_id in input_ids: errors.append(f"{label} duplicate input_id")
            input_ids.add(input_id)
        unit=item.get("unit")
        if nonblank_string(unit) and unit not in declared_units: errors.append(f"{label} unit is not in declared_units")
    return errors

def failure_result(message:str)->dict[str,Any]:
    return {"tool":"bim_packet_validate","network_used":False,"packet_id":None,"valid":False,"errors":[message],"limitations":["local metadata validation only","input values are not echoed on failure"]}

def build_result(packet_path:Path)->dict[str,Any]:
    try: packet=json.loads(packet_path.read_text(encoding="utf-8"))
    except (OSError,UnicodeDecodeError,json.JSONDecodeError): return failure_result("input is not valid JSON")
    errors=validate_packet(packet); valid=not errors
    return {"tool":"bim_packet_validate","network_used":False,"packet_id":packet.get("packet_id") if valid and isinstance(packet,dict) else None,"valid":valid,"errors":errors,"limitations":["does not validate engineering units or CRS coordinates against an authority","does not open BIM, GIS, CAD, spreadsheet, or evidence source files","does not establish Git isolation, product support, or institutional approval"]}

def main()->int:
    parser=argparse.ArgumentParser(); parser.add_argument("--input",type=Path,required=True); parser.add_argument("--output",type=Path,required=True); args=parser.parse_args()
    if args.output.exists(): parser.error(f"refusing to overwrite existing output: {args.output}")
    result=build_result(args.input); args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x",encoding="utf-8") as stream: json.dump(result,stream,ensure_ascii=False,indent=2); stream.write("\n")
    print(json.dumps(result,ensure_ascii=False)); return 0 if result["valid"] else 1
if __name__=="__main__": raise SystemExit(main())
