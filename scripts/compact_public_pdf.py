"""Create lossless derived copies; preserve downloaded originals and compare every page."""
import argparse, hashlib, json
from pathlib import Path
import pymupdf
from scripts.manifest_paths import ensure_new_directory, resolve_manifest_source
ROOT=Path(__file__).resolve().parents[1]
WORKSPACE_ROOT=ROOT.parents[1]
def digest(page):
    return hashlib.sha256(page.get_pixmap(matrix=pymupdf.Matrix(1,1),alpha=False).samples).hexdigest()
def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',type=Path,default=WORKSPACE_ROOT/'manifest.json')
    parser.add_argument('--public-root',type=Path,default=WORKSPACE_ROOT/'data/public')
    parser.add_argument('--output-dir',type=Path,default=ROOT/'data/derived/compact')
    args=parser.parse_args(argv)
    manifest_path=args.manifest.resolve(strict=True); public_root=args.public_root.resolve(strict=True); out=args.output_dir
    ensure_new_directory(out,'compact PDF output directory')
    records=[]
    for f in json.loads(manifest_path.read_text(encoding='utf8'))['files']:
        if f.get('status')!='downloaded' or f.get('format')!='pdf' or f['bytes']<=10_000_000:continue
        source=resolve_manifest_source(manifest_path.parent,public_root,f.get('path'),expected_sha256=f.get('sha256'),require_sha256=True);dest=out/(source.stem+'_lossless.pdf')
        if dest.exists():raise FileExistsError(dest)
        with pymupdf.open(source) as doc:
            doc.save(dest,garbage=4,deflate=True,clean=True)
            with pymupdf.open(dest) as check:
                assert len(doc)==len(check)
                for a,b in zip(doc,check):
                    assert a.get_text()==b.get_text()
                    assert digest(a)==digest(b),f'Render mismatch page {a.number+1}'
            records.append({'source':f['path'],'derived':dest.relative_to(out).as_posix(),'source_sha256':f['sha256'],'before_bytes':source.stat().st_size,'after_bytes':dest.stat().st_size,'pages':len(doc),'text_and_render_equal':True,'sha256':hashlib.sha256(dest.read_bytes()).hexdigest()})
    with (out/'manifest.json').open('x',encoding='utf8') as stream: json.dump(records,stream,ensure_ascii=False,indent=2)
    print(json.dumps(records,ensure_ascii=False))
if __name__=='__main__':main()
