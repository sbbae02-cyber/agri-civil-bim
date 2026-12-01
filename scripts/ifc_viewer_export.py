"""Export a local, static Canvas IFC mesh viewer; it is visualization only."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any

import ifcopenshell
import ifcopenshell.geom

from scripts import construction_sequence

MAX_OUTPUT_BYTES = 50_000_000  # User-specified decimal-byte mobile delivery threshold.
PROJECT_STATUS_SCHEMA = "agri-civil-bim/project-status/v1"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _finite(value: object, label: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number")
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{label} must be a finite number") from exc
    if not math.isfinite(numeric):
        raise ValueError(f"{label} must be a finite number")
    return numeric


def _project_status(path: Path) -> dict[str, Any]:
    snapshot = path.read_bytes()
    try:
        status = json.loads(snapshot.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("project status must be UTF-8 JSON") from exc
    if not isinstance(status, dict) or status.get("schema") != PROJECT_STATUS_SCHEMA:
        raise ValueError(f"project status schema must be {PROJECT_STATUS_SCHEMA}")
    for key in ("project_name", "data_classification", "source_checked_at", "source_reference", "model_status"):
        if not isinstance(status.get(key), str) or not status[key].strip():
            raise ValueError(f"project status {key} must be a non-empty string")
    if status["data_classification"] not in {"synthetic", "approved_public", "internal_local"}:
        raise ValueError("project status data_classification is not allowed")
    counts = status.get("counts")
    if not isinstance(counts, dict):
        raise ValueError("project status counts must be an object")
    for key in ("waiting", "active", "review", "complete", "blocked"):
        value = counts.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"project status counts.{key} must be a non-negative integer")
    for key in ("current_focus", "attention"):
        values = status.get(key)
        if not isinstance(values, list) or any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError(f"project status {key} must be a list of non-empty strings")
    status["source_sha256"] = sha256_bytes(snapshot)
    return status


def _unit_rows(model: ifcopenshell.file) -> list[dict[str, str]]:
    projects = model.by_type("IfcProject")
    if len(projects) != 1 or not getattr(projects[0], "UnitsInContext", None):
        raise ValueError("exactly one IfcProject with declared UnitsInContext is required")
    rows: list[dict[str, str]] = []
    for unit in projects[0].UnitsInContext.Units or ():
        if not unit.is_a("IfcSIUnit"):
            rows.append({"type": unit.is_a(), "unit_type": str(getattr(unit, "UnitType", "") or ""), "name": str(getattr(unit, "Name", "") or "")})
            continue
        rows.append({
            "type": "IfcSIUnit",
            "unit_type": str(getattr(unit, "UnitType", "") or ""),
            "prefix": str(getattr(unit, "Prefix", "") or ""),
            "name": str(getattr(unit, "Name", "") or ""),
        })
    if not rows:
        raise ValueError("declared UnitsInContext must not be empty")
    return rows


def _placement(product: Any) -> dict[str, Any] | None:
    placement = getattr(product, "ObjectPlacement", None)
    if placement is None:
        return {"source_status": "ObjectPlacement missing", "render_transform": "identity used only for visualization"}
    try:
        import ifcopenshell.util.placement
        matrix = ifcopenshell.util.placement.get_local_placement(placement)
        return {"kind": placement.is_a(), "matrix": [[_finite(value, "placement matrix") for value in row] for row in matrix.tolist()]}
    except Exception as exc:
        raise ValueError(f"cannot serialize placement for {getattr(product, 'GlobalId', '<no-guid>')}") from exc


def _mesh(product: Any, settings: Any) -> dict[str, Any]:
    """Use IfcOpenShell geometry so product/profile/mapped placements are applied."""
    guid = getattr(product, "GlobalId", None)
    if not isinstance(guid, str) or not guid.strip():
        raise ValueError("represented IFC product has no usable GlobalId")
    try:
        shape = ifcopenshell.geom.create_shape(settings, product)
        vertices = [_finite(value, "geometry vertex") for value in shape.geometry.verts]
        faces = [int(value) for value in shape.geometry.faces]
    except Exception as exc:
        raise ValueError(f"geometry extraction failed for IFC GlobalId {guid}") from exc
    if not vertices or len(vertices) % 3 or not faces or len(faces) % 3:
        raise ValueError(f"geometry is empty or not triangle-aligned for IFC GlobalId {guid}")
    points = len(vertices) // 3
    if any(index < 0 or index >= points for index in faces):
        raise ValueError(f"geometry face index is outside vertex bounds for IFC GlobalId {guid}")
    return {"guid": guid, "type": product.is_a(), "name": str(getattr(product, "Name", "") or ""), "placement": _placement(product), "vertices": vertices, "faces": faces}


def extract_view_data(snapshot: bytes) -> dict[str, Any]:
    """Read only a frozen IFC byte snapshot and return serializable render data."""
    if not snapshot:
        raise ValueError("IFC input is empty")
    with tempfile.NamedTemporaryFile(suffix=".ifc", delete=False) as frozen:
        frozen_path = Path(frozen.name)
        frozen.write(snapshot)
    try:
        try:
            model = ifcopenshell.open(str(frozen_path))
        except Exception as exc:
            raise ValueError("IFC input could not be opened from its frozen byte snapshot") from exc
        units = _unit_rows(model)
        settings = ifcopenshell.geom.settings()
        settings.set(settings.USE_WORLD_COORDS, True)
        represented = [item for item in model.by_type("IfcProduct") if getattr(item, "Representation", None)]
        if not represented:
            raise ValueError("IFC input has no represented products to visualize")
        meshes = [_mesh(product, settings) for product in represented]
    finally:
        frozen_path.unlink(missing_ok=True)
    xs = [mesh["vertices"][index] for mesh in meshes for index in range(0, len(mesh["vertices"]), 3)]
    ys = [mesh["vertices"][index] for mesh in meshes for index in range(1, len(mesh["vertices"]), 3)]
    zs = [mesh["vertices"][index] for mesh in meshes for index in range(2, len(mesh["vertices"]), 3)]
    return {
        "source_sha256": sha256_bytes(snapshot),
        "coordinate_mode": "IfcOpenShell geometry with USE_WORLD_COORDS=true; coordinates are visualization vertices, not survey validation",
        "units": units,
        "mesh_coordinate_unit_status": "IfcOpenShell geometry-engine coordinates; conversion to the declared IFC unit was not independently verified",
        "meshes": meshes,
        "bounds": {"min": [min(xs), min(ys), min(zs)], "max": [max(xs), max(ys), max(zs)]},
    }


def _filter_for_schedule(data: dict[str, Any], active_guids: set[str]) -> None:
    """Keep only explicitly active schedule records; never infer a phase."""
    meshes = [mesh for mesh in data["meshes"] if mesh["guid"] in active_guids]
    if not meshes:
        raise ValueError("as_of has no active represented IFC GlobalId; no viewer output was published")
    xs = [mesh["vertices"][index] for mesh in meshes for index in range(0, len(mesh["vertices"]), 3)]
    ys = [mesh["vertices"][index] for mesh in meshes for index in range(1, len(mesh["vertices"]), 3)]
    zs = [mesh["vertices"][index] for mesh in meshes for index in range(2, len(mesh["vertices"]), 3)]
    data["meshes"] = meshes
    data["bounds"] = {"min": [min(xs), min(ys), min(zs)], "max": [max(xs), max(ys), max(zs)]}


def _html_document(data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    title = html.escape("Local IFC mesh viewer — visualization only")
    return f'''<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>
:root{{--bg:#101820;--panel:#15232e;--line:#68b7dc;--text:#edf3f7;--warn:#ffd38a}}*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:16px system-ui,sans-serif}}main{{max-width:1000px;margin:auto;padding:18px}}canvas{{width:100%;height:520px;background:#182b3a;border:1px solid #426477;touch-action:none}}button,select{{min-height:44px;padding:8px;margin:4px}}#meta,#status,#project-status{{white-space:pre-wrap;background:var(--panel);padding:12px;border-left:3px solid var(--line)}}.notice{{color:var(--warn)}}.cards{{display:grid;grid-template-columns:repeat(5,1fr);gap:8px;margin:10px 0}}.card{{background:#203847;padding:10px;border-radius:6px}}.card strong{{display:block;font-size:1.5rem}}ul{{margin:.4rem 0;padding-left:1.3rem}}@media(max-width:600px){{main{{padding:16px}}canvas{{height:360px}}.cards{{grid-template-columns:repeat(2,1fr)}}}}
</style></head><body><main><h1>로컬 IFC 메시 뷰어</h1><p class="notice">시각화 전용입니다. IFC 계산·납품 검증·설계 검토를 수행하지 않으며 외부 통신을 사용하지 않습니다.</p>
<section id="project-status" hidden aria-live="polite"></section>
<label>요소 GUID <select id="element-select"></select></label><button id="rotate">회전 ↺</button><button id="zoom">확대 +</button>
<canvas id="viewport" width="960" height="520" aria-label="IFC mesh viewport"></canvas><h2>선택</h2><div id="status"></div><h2>추적 정보</h2><div id="meta"></div>
<script id="viewer-data" type="application/json">{payload}</script><script>
(()=>{{'use strict';const data=JSON.parse(document.getElementById('viewer-data').textContent),canvas=document.getElementById('viewport'),ctx=canvas.getContext('2d');
if(!ctx){{document.getElementById('status').textContent='Canvas 2D를 사용할 수 없습니다.';throw new Error('Canvas unavailable');}}
const select=document.getElementById('element-select'),status=document.getElementById('status'),meta=document.getElementById('meta'),projectPanel=document.getElementById('project-status');let selected=0,yaw=.55,pitch=-.38,distance=1.8,drag=null;
data.meshes.forEach((m,i)=>{{const o=document.createElement('option');o.value=i;o.textContent=m.guid+' — '+(m.name||m.type);select.append(o);}});
if(data.project_status){{const p=data.project_status,labels={{waiting:'대기',active:'진행',review:'검수대기',complete:'완료',blocked:'막힘'}};projectPanel.hidden=false;const h=document.createElement('h2');h.textContent=p.project_name+' 현재 진행상황';projectPanel.append(h);const note=document.createElement('p');note.textContent=p.model_status;projectPanel.append(note);const cards=document.createElement('div');cards.className='cards';Object.keys(labels).forEach(k=>{{const c=document.createElement('div');c.className='card';const n=document.createElement('strong');n.textContent=p.counts[k];c.append(n,document.createTextNode(labels[k]));cards.append(c);}});projectPanel.append(cards);[['현재 집중',p.current_focus],['확인 필요',p.attention]].forEach(row=>{{const hh=document.createElement('h3');hh.textContent=row[0];const ul=document.createElement('ul');row[1].forEach(v=>{{const li=document.createElement('li');li.textContent=v;ul.append(li);}});projectPanel.append(hh,ul);}});const src=document.createElement('small');src.textContent='상태 확인: '+p.source_checked_at+' / 근거: '+p.source_reference+' / 상태 JSON SHA-256: '+p.source_sha256;projectPanel.append(src);}}
meta.textContent='원본 SHA-256: '+data.source_sha256+'\\nIFC 선언단위: '+data.units.map(u=>u.unit_type+': '+(u.prefix?u.prefix+' ':'')+u.name).join(', ')+'\\n메시 좌표 단위: '+data.mesh_coordinate_unit_status+'\\n좌표: '+data.coordinate_mode+'\\n메시: '+data.meshes.length;
let b=data.bounds,center=[(b.min[0]+b.max[0])/2,(b.min[1]+b.max[1])/2,(b.min[2]+b.max[2])/2],span=Math.max(b.max[0]-b.min[0],b.max[1]-b.min[1],b.max[2]-b.min[2],.001);
function project(v){{let x=v[0]-center[0],y=v[1]-center[1],z=v[2]-center[2],cy=Math.cos(yaw),sy=Math.sin(yaw),cx=Math.cos(pitch),sx=Math.sin(pitch),rx=x*cy-z*sy,rz=x*sy+z*cy,ry=y*cx-rz*sx,scale=Math.min(canvas.width,canvas.height)*.72/span/distance;return[canvas.width/2+rx*scale,canvas.height/2-ry*scale,rz];}}
function draw(){{ctx.fillStyle='#183040';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.lineWidth=1;data.meshes.forEach((m,i)=>{{let color=i===selected?'rgba(255,142,42,.78)':'rgba(54,180,224,.55)',edge=i===selected?'#ffe3ad':'#8ad8f2';ctx.fillStyle=color;ctx.strokeStyle=edge;for(let j=0;j<m.faces.length;j+=3){{let pts=[m.faces[j],m.faces[j+1],m.faces[j+2]].map(k=>project([m.vertices[k*3],m.vertices[k*3+1],m.vertices[k*3+2]]));ctx.beginPath();ctx.moveTo(pts[0][0],pts[0][1]);ctx.lineTo(pts[1][0],pts[1][1]);ctx.lineTo(pts[2][0],pts[2][1]);ctx.closePath();ctx.fill();ctx.stroke();}}}});let m0=data.meshes[selected];status.textContent='선택 GUID: '+m0.guid+'\\n배치: '+JSON.stringify(m0.placement)+'\\n회전: '+Math.round(yaw*180/Math.PI)+'° / 확대: '+distance.toFixed(2);}}
select.onchange=()=>{{selected=Number(select.value);draw();}};document.getElementById('rotate').onclick=()=>{{yaw+=Math.PI/12;draw();}};document.getElementById('zoom').onclick=()=>{{distance=Math.max(.5,distance*.85);draw();}};
canvas.onpointerdown=e=>{{drag=[e.clientX,e.clientY];canvas.setPointerCapture(e.pointerId);}};canvas.onpointermove=e=>{{if(!drag)return;yaw+=(e.clientX-drag[0])*.01;pitch+=(e.clientY-drag[1])*.01;drag=[e.clientX,e.clientY];draw();}};canvas.onpointerup=()=>drag=null;canvas.onwheel=e=>{{e.preventDefault();distance=Math.max(.5,Math.min(12,distance*(e.deltaY>0?1.1:.9)));draw();}};draw();}})();
</script></main></body></html>'''


def export_viewer(source_ifc: Path, output_html: Path, *, schedule_path: Path | None = None, as_of: str | None = None, project_status_path: Path | None = None, max_output_bytes: int = MAX_OUTPUT_BYTES) -> dict[str, Any]:
    if isinstance(max_output_bytes, bool) or not isinstance(max_output_bytes, int) or max_output_bytes <= 0:
        raise ValueError("max_output_bytes must be a positive integer")
    source_ifc = source_ifc.resolve()
    output_html = output_html.resolve()
    if source_ifc == output_html:
        raise ValueError("source IFC and output HTML must use different paths")
    if output_html.exists():
        raise FileExistsError("refusing to overwrite existing HTML output")
    snapshot = source_ifc.read_bytes()
    data = extract_view_data(snapshot)
    if schedule_path is not None:
        if as_of is None:
            raise ValueError("as_of is required when schedule_path is supplied")
        schedule = construction_sequence.read_sidecar(schedule_path, available_guids=[mesh["guid"] for mesh in data["meshes"]])
        active = construction_sequence.active_guids(schedule, as_of)
        all_dates = [item for row in schedule["sequences"] for item in (row["start_date"], row["end_date"])]
        data["schedule"] = {
            "schema": schedule["schema"],
            "source_sha256": schedule["source_sha256"],
            "coordinate_reference": schedule["coordinate_reference"],
            "sequences": schedule["sequences"],
            "initial_date": as_of,
            "min_date": min(all_dates),
            "max_date": max(all_dates),
        }
        data["initial_active_guids"] = active
        _filter_for_schedule(data, set(active))
    elif as_of is not None:
        raise ValueError("as_of requires schedule_path")
    else:
        data["schedule"] = None
        data["initial_active_guids"] = []
    data["project_status"] = _project_status(project_status_path.resolve()) if project_status_path is not None else None
    document = _html_document(data)
    encoded = document.encode("utf-8")
    if len(encoded) > max_output_bytes:
        raise ValueError("viewer output exceeds 50,000,000 bytes; use scripts/ifc_mobile_split.py for an explicitly selected preservation-validated IFC subset")
    output_html.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", suffix=".html", dir=output_html.parent, delete=False) as staged:
        staged_path = Path(staged.name)
        staged.write(document)
    try:
        # A hard link publishes only when the destination does not exist, so a
        # concurrent creator cannot be overwritten and partial HTML is never published.
        os.link(staged_path, output_html)
    finally:
        staged_path.unlink(missing_ok=True)
    return {"output": output_html.name, "output_bytes": len(encoded), "source_sha256": data["source_sha256"], "mesh_count": len(data["meshes"]), "unit_count": len(data["units"]), "schedule_source_sha256": data["schedule"]["source_sha256"] if data["schedule"] else None, "project_status_source_sha256": data["project_status"]["source_sha256"] if data["project_status"] else None, "initial_active_guid_count": len(data["initial_active_guids"])}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="local IFC input; read only")
    parser.add_argument("--output", required=True, type=Path, help="new local HTML output")
    parser.add_argument("--schedule", type=Path, help="validated local construction-sequence sidecar")
    parser.add_argument("--as-of", help="ISO date for active-window filtering; requires --schedule")
    parser.add_argument("--project-status", type=Path, help="validated local project-status JSON sidecar")
    args = parser.parse_args()
    print(json.dumps(export_viewer(args.input, args.output, schedule_path=args.schedule, as_of=args.as_of, project_status_path=args.project_status), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
