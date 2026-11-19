"""Index downloaded public HWP standards locally; candidates require human validation."""
import argparse, concurrent.futures, csv, json, os, re, sqlite3, subprocess
from pathlib import Path
from scripts.manifest_paths import ensure_new_directory, output_stem, resolve_manifest_source, unverified_standard_metadata
ROOT=Path(__file__).resolve().parents[1]
WORKSPACE_ROOT=ROOT.parents[1]
def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',type=Path,default=WORKSPACE_ROOT/'manifest.json')
    parser.add_argument('--public-root',type=Path,default=WORKSPACE_ROOT/'data/public')
    parser.add_argument('--output-dir',type=Path,default=ROOT/'data/derived/standards')
    args=parser.parse_args(argv)
    manifest_path=args.manifest.resolve(strict=True); public_root=args.public_root.resolve(strict=True); out=args.output_dir
    if out.exists(): raise FileExistsError(f'existing standards output directory: {out}')
    candidates=list((Path(os.environ['LOCALAPPDATA'])/'npm-cache/_npx').glob('*/node_modules/kordoc/package.json'))
    packages=[(p,json.loads(p.read_text(encoding='utf8'))) for p in candidates]
    package,meta=next((p,m) for p,m in packages if m['version']=='4.25.2')
    binary=meta['bin']; binary=binary['kordoc'] if isinstance(binary,dict) else binary
    cli=package.parent/binary
    manifest=json.loads(manifest_path.read_text(encoding='utf8'))
    files=[f for f in manifest['files'] if f.get('status')=='downloaded' and f.get('role')=='전문' and f.get('family') in ('KDS','KCS','KRCCS') and not f.get('abolished')]
    ensure_new_directory(out,'standards output directory')
    def convert(f):
        stem=output_stem(f.get('code')); folder=out/stem;folder.mkdir(exist_ok=False)
        source=resolve_manifest_source(manifest_path.parent,public_root,f.get('path'),expected_sha256=f.get('sha256'),require_sha256=True)
        record={'code':f['code'],'source_sha256':f['sha256'],'source_url':f.get('download_url'),**unverified_standard_metadata(f,file_hash_verified=True)}
        for fmt,suffix in [('markdown','.md'),('chunks','.chunks.json')]:
            dest=folder/(stem+suffix)
            p=subprocess.run(['node',str(cli),str(source),'--format',fmt,'-o',str(dest)],capture_output=True,text=True,encoding='utf8',errors='replace',timeout=90)
            record[fmt]={'exit_code':p.returncode,'path':dest.relative_to(out).as_posix(),'stderr':p.stderr}
        return record
    results=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        pending={pool.submit(convert,f):f for f in files}
        for fut in concurrent.futures.as_completed(pending):
            try: results.append(fut.result())
            except Exception as exc:results.append({'code':pending[fut]['code'],'error':f'{type(exc).__name__}: {exc}'})
            if len(results)%25==0:print('Converted',len(results),'/',len(files),flush=True)
            (out/'conversion_manifest.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')
    db=sqlite3.connect(out/'clauses.sqlite');db.execute('CREATE TABLE IF NOT EXISTS candidates(code TEXT, version TEXT, version_status TEXT, notice_date TEXT, notice_date_status TEXT, revision_date_kst TEXT, revision_date_kst_status TEXT, effective_date_kst TEXT, effective_date_kst_status TEXT, clause TEXT, title TEXT, number TEXT, unit TEXT, line INTEGER, source_sha256 TEXT, source_url TEXT, file_hash_status TEXT, certified INTEGER)')
    if db.execute('SELECT count(*) FROM candidates').fetchone()[0]:raise RuntimeError('Existing nonempty DB: preserve and select new output directory')
    rows=[]
    heading=re.compile(r'^\s*(?:#+\s*)?(\d+(?:\.\d+)+)\s+(.{2,150})$')
    number=re.compile(r'(?<![\w.])([+-]?\d+(?:\.\d+)?)\s*(mm|cm|km|m³/s|m3/s|m³|m3|m²|m2|m/s|kg|MPa|kPa|%|년|시간|m)(?!\w)')
    for result in results:
        entry=result.get('markdown',{})
        if entry.get('exit_code')!=0:continue
        clause=title=''
        for line_no,line in enumerate((out/entry['path']).read_text(encoding='utf8').splitlines(),1):
            match=heading.match(line)
            if match:clause,title=match.groups()
            values=number.findall(line)
            for value,unit in values or ([('','')] if match else []):
                rows.append((result['code'],result['version'],result['version_status'],result['notice_date'],result['notice_date_status'],result['revision_date_kst'],result['revision_date_kst_status'],result['effective_date_kst'],result['effective_date_kst_status'],clause,title,value,unit,line_no,result['source_sha256'],result['source_url'],result['file_hash_status'],0))
    db.executemany('INSERT INTO candidates VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',rows);db.commit();db.close()
    with (out/'clause_candidates.csv').open('x',encoding='utf-8-sig',newline='') as fp:
        writer=csv.writer(fp);writer.writerow(['code','version','version_status','notice_date','notice_date_status','revision_date_kst','revision_date_kst_status','effective_date_kst','effective_date_kst_status','clause_candidate','title_candidate','number_candidate','unit_candidate','line','source_sha256','source_url','file_hash_status','certified']);writer.writerows(rows)
    print(json.dumps({'documents':len(results),'successful':sum(r.get('markdown',{}).get('exit_code')==0 and r.get('chunks',{}).get('exit_code')==0 for r in results),'candidate_rows':len(rows)}))
if __name__=='__main__':main()
