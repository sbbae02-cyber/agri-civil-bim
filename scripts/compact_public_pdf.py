"""Create lossless derived copies; preserve downloaded originals and compare every page."""
import hashlib, json
from pathlib import Path
import pymupdf
ROOT=Path(__file__).resolve().parents[1]
def digest(page):
    return hashlib.sha256(page.get_pixmap(matrix=pymupdf.Matrix(1,1),alpha=False).samples).hexdigest()
def main():
    out=ROOT/'data/derived/compact';out.mkdir(parents=True,exist_ok=True)
    records=[]
    for f in json.loads((ROOT/'manifest.json').read_text(encoding='utf8'))['files']:
        if f.get('status')!='downloaded' or f.get('format')!='pdf' or f['bytes']<=10_000_000:continue
        source=ROOT/f['path'];dest=out/(source.stem+'_lossless.pdf')
        if dest.exists():raise FileExistsError(dest)
        with pymupdf.open(source) as doc:
            doc.save(dest,garbage=4,deflate=True,clean=True)
            with pymupdf.open(dest) as check:
                assert len(doc)==len(check)
                for a,b in zip(doc,check):
                    assert a.get_text()==b.get_text()
                    assert digest(a)==digest(b),f'Render mismatch page {a.number+1}'
            records.append({'source':f['path'],'derived':dest.relative_to(ROOT).as_posix(),'source_sha256':f['sha256'],'before_bytes':source.stat().st_size,'after_bytes':dest.stat().st_size,'pages':len(doc),'text_and_render_equal':True,'sha256':hashlib.sha256(dest.read_bytes()).hexdigest()})
    (out/'manifest.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(records,ensure_ascii=False))
if __name__=='__main__':main()
