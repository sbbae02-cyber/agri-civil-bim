"""Index downloaded public HWP standards locally; candidates require human validation."""
import concurrent.futures, csv, json, os, re, sqlite3, subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'data/derived/standards'
def main():
    candidates=list((Path(os.environ['LOCALAPPDATA'])/'npm-cache/_npx').glob('*/node_modules/kordoc/package.json'))
    packages=[(p,json.loads(p.read_text(encoding='utf8'))) for p in candidates]
    package,meta=next((p,m) for p,m in packages if m['version']=='4.25.2')
    binary=meta['bin']; binary=binary['kordoc'] if isinstance(binary,dict) else binary
    cli=package.parent/binary
    manifest=json.loads((ROOT/'manifest.json').read_text(encoding='utf8'))
    files=[f for f in manifest['files'] if f.get('status')=='downloaded' and f.get('role')=='전문' and f.get('family') in ('KDS','KCS','KRCCS') and not f.get('abolished')]
    if (OUT/'conversion_manifest.json').exists():
        raise FileExistsError('Existing conversion output: preserve it; choose a new OUT directory for another run')
    OUT.mkdir(parents=True,exist_ok=True)
    def convert(f):
        stem=f['code'].replace(' ','_'); folder=OUT/stem;folder.mkdir(exist_ok=True)
        record={'code':f['code'],'source_sha256':f['sha256'],'source_url':f['download_url'],'version':f['version'],'certified':False}
        for fmt,suffix in [('markdown','.md'),('chunks','.chunks.json')]:
            dest=folder/(stem+suffix)
            p=subprocess.run(['node',str(cli),str(ROOT/f['path']),'--format',fmt,'-o',str(dest)],capture_output=True,text=True,encoding='utf8',errors='replace',timeout=90)
            record[fmt]={'exit_code':p.returncode,'path':dest.relative_to(ROOT).as_posix(),'stderr':p.stderr}
        return record
    results=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        pending={pool.submit(convert,f):f for f in files}
        for fut in concurrent.futures.as_completed(pending):
            try: results.append(fut.result())
            except Exception as exc:results.append({'code':pending[fut]['code'],'error':f'{type(exc).__name__}: {exc}'})
            if len(results)%25==0:print('Converted',len(results),'/',len(files),flush=True)
            (OUT/'conversion_manifest.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')
    db=sqlite3.connect(OUT/'clauses.sqlite');db.execute('CREATE TABLE IF NOT EXISTS candidates(code TEXT, version TEXT, clause TEXT, title TEXT, number TEXT, unit TEXT, line INTEGER, source_sha256 TEXT, source_url TEXT, certified INTEGER)')
    if db.execute('SELECT count(*) FROM candidates').fetchone()[0]:raise RuntimeError('Existing nonempty DB: preserve and select new output directory')
    rows=[]
    heading=re.compile(r'^\s*(?:#+\s*)?(\d+(?:\.\d+)+)\s+(.{2,150})$')
    number=re.compile(r'(?<![\w.])([+-]?\d+(?:\.\d+)?)\s*(mm|cm|km|m³/s|m3/s|m³|m3|m²|m2|m/s|kg|MPa|kPa|%|년|시간|m)(?!\w)')
    for result in results:
        entry=result.get('markdown',{})
        if entry.get('exit_code')!=0:continue
        clause=title=''
        for line_no,line in enumerate((ROOT/entry['path']).read_text(encoding='utf8').splitlines(),1):
            match=heading.match(line)
            if match:clause,title=match.groups()
            values=number.findall(line)
            for value,unit in values or ([('','')] if match else []):
                rows.append((result['code'],result['version'],clause,title,value,unit,line_no,result['source_sha256'],result['source_url'],0))
    db.executemany('INSERT INTO candidates VALUES(?,?,?,?,?,?,?,?,?,?)',rows);db.commit();db.close()
    with (OUT/'clause_candidates.csv').open('w',encoding='utf-8-sig',newline='') as fp:
        writer=csv.writer(fp);writer.writerow(['code','version','clause_candidate','title_candidate','number_candidate','unit_candidate','line','source_sha256','source_url','certified']);writer.writerows(rows)
    print(json.dumps({'documents':len(results),'successful':sum(r.get('markdown',{}).get('exit_code')==0 and r.get('chunks',{}).get('exit_code')==0 for r in results),'candidate_rows':len(rows)}))
if __name__=='__main__':main()
