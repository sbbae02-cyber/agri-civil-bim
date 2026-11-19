"""Create a portable public-source index from prior audit evidence without file rehashing."""
from __future__ import annotations
import argparse, hashlib, json
from pathlib import Path, PurePosixPath
from typing import Any
PREFIX=("..","..","data","public")
def portable_relative_path(manifest_path:str)->str:
    if "\\" in manifest_path: raise ValueError("manifest_path must use portable POSIX separators")
    if "//" in manifest_path: raise ValueError("manifest_path must not contain an empty path segment")
    path=PurePosixPath(manifest_path); parts=path.parts
    if parts[:4]!=PREFIX or len(parts)==4: raise ValueError("manifest_path must start exactly with ../../data/public/")
    relative=parts[4:]
    if any(part in {"",".",".."} or ":" in part for part in relative) or path.is_absolute(): raise ValueError("manifest_path escapes the public anchor")
    return PurePosixPath(*relative).as_posix()
def build_index(audit:Any,root_anchor:str)->dict[str,Any]:
    if not isinstance(audit,list): raise ValueError("audit must be an array")
    if not audit: raise ValueError("audit must contain at least one verified public entry")
    if root_anchor!="BIM/data/public": raise ValueError("root_anchor is a logical label and must be BIM/data/public")
    entries=[]
    for index,item in enumerate(audit):
        if not isinstance(item,dict) or not isinstance(item.get("manifest_path"),str): raise ValueError(f"audit entry {index} has no manifest_path")
        if item.get("exists") is not True or item.get("hash_matches") is not True: raise ValueError(f"audit entry {index} is not verified by existing evidence")
        entries.append({"relative_path":portable_relative_path(item["manifest_path"]),"verified":True})
    if len({entry["relative_path"] for entry in entries})!=len(entries): raise ValueError("duplicate public relative path")
    return {"format":"portable-public-source-index-v1","root_anchor":root_anchor,"containment_rule":"relative_path is resolved beneath root_anchor; parent traversal is rejected","source_file_count":len(entries),"evidence":"reuses prior audit exists/hash_matches values; source files were not rehashed","entries":entries}
def main()->int:
    parser=argparse.ArgumentParser(); parser.add_argument("--audit",type=Path,required=True); parser.add_argument("--output",type=Path,required=True); parser.add_argument("--root-anchor",default="BIM/data/public"); args=parser.parse_args()
    if not args.audit.is_file(): parser.error(f"audit does not exist: {args.audit}")
    if args.output.exists(): parser.error(f"refusing to overwrite existing output: {args.output}")
    raw=args.audit.read_bytes(); index=build_index(json.loads(raw),args.root_anchor); index["audit_sha256"]=hashlib.sha256(raw).hexdigest(); args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x",encoding="utf-8") as stream: json.dump(index,stream,ensure_ascii=False,indent=2); stream.write("\n")
    print(json.dumps({"source_file_count":index["source_file_count"],"root_anchor":index["root_anchor"]})); return 0
if __name__=="__main__": raise SystemExit(main())
