"""Public-only KCSC collector. No credentials, uploads, or overwrite of evidence."""
import argparse, concurrent.futures, datetime as dt, hashlib, json, re, time
import urllib.request, urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = 'https://kcsc.re.kr/api'
def now(): return dt.datetime.now(dt.timezone.utc).isoformat()
def request(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent':'KRC-local-toolkit/1.0'}), timeout=45)
def local_date(raw):
    return dt.datetime.fromisoformat(raw).astimezone(dt.timezone(dt.timedelta(hours=9))).date().isoformat() if raw else None
def fetch_file(item):
    record = dict(item, checked_at=now(), status='unverified')
    if not item.get('download_url'):
        return dict(record, error='No file group in official metadata')
    for attempt in range(2):
        try:
            with request(item['download_url']) as r:
                data=r.read(); cd=r.headers.get('Content-Disposition','')
                match=re.search(r"filename\*=UTF-8''([^;]+)",cd,re.I) or re.search(r'filename="([^"]+)"',cd)
                name=urllib.parse.unquote(match.group(1)) if match else 'official.bin'
                name=re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', name)
                content_type=r.headers.get('Content-Type','')
                if not data or data.lstrip().lower().startswith((b'<!doctype html',b'<html')):
                    raise ValueError('Empty file or HTML response instead of attachment')
                digest=hashlib.sha256(data).hexdigest()
                folder=ROOT/'data/public'/item['family']/item['chapter']/item['code'].replace(' ','_')
                folder.mkdir(parents=True,exist_ok=True)
                dest=folder/(digest[:12]+'_'+name)
                if not dest.exists(): dest.write_bytes(data)
                return dict(record,status='downloaded',path=dest.relative_to(ROOT).as_posix(),filename=name,
                            sha256=digest,bytes=len(data),content_type=content_type,final_url=r.url,
                            format='pdf' if data.startswith(b'%PDF') else 'zip/hwpx' if data.startswith(b'PK') else 'hwp' if data.startswith(bytes.fromhex('d0cf11e0')) else Path(name).suffix,
                            pdf_status='original_pdf' if data.startswith(b'%PDF') else 'PDF 미확인; 원문 제공 형식 보존')
        except Exception as e:
            record.setdefault('errors',[]).append(f'{type(e).__name__}: {e}')
            if attempt==0: time.sleep(1)
    return dict(record,status='failed')

def main():
    p=argparse.ArgumentParser(); p.add_argument('--catalog',type=Path); p.add_argument('--limit',type=int); args=p.parse_args()
    url=API+'/standardCode/standard-code-list?page=1&size=10000'
    if args.catalog: raw=args.catalog.read_bytes()
    else:
        with request(url) as r: raw=r.read()
    groups=json.loads(raw)['result']['resultList']
    if not groups: raise ValueError('Official catalog is empty')
    selected=[g for g in groups if (g.get('kcscCd') or '').startswith(('KDS 67','KCS 67','KRCCS 67'))]
    tasks=[]; catalog=[]
    for g in selected:
        histories=g.get('historyList') or []; latest=[h for h in histories if h.get('lastYn')=='Y']
        h=max(latest or histories,key=lambda h:(h.get('rvsnYmd') or '',h.get('docInfoSeq',0)),default={})
        code=g['kcscCd']; family=code.split()[0]; chapter='_'.join(code.split()[:3])
        base={'code':code,'title':g.get('groupNm'),'family':family,'chapter':chapter,
              'version':h.get('docYr'),'revision_timestamp_raw':h.get('rvsnYmd'),
              'revision_date_kst':local_date(h.get('rvsnYmd')),'notice_date':None,
              'effective_date_kst':local_date(h.get('aplcnBgngYmd')),'source_url':url,
              'latest_flag_verified':len(latest)==1,'remark':g.get('rvsnRemark'),
              'abolished':'폐지' in str(g.get('rvsnRemark') or ''),'evidence_class':'A'}
        catalog.append(base)
        for role,key in [('전문','docFileGrpId'),('신구대비표','rvsnFileGrpId')]:
            fid=h.get(key)
            if role=='전문' or fid:
                tasks.append(dict(base,role=role,download_url=API+'/file/download?fileGrpId='+urllib.parse.quote(fid) if fid else None))
    manifest={'schema_version':1,'created_at':now(),'catalog_url':url,'catalog_sha256':hashlib.sha256(raw).hexdigest(),
              'privacy':'public sources only; no upload','code_count':len(catalog),'codes':catalog,'files':[]}
    target=ROOT/'manifest.json'
    if target.exists(): raise FileExistsError('manifest.json exists; preserve it and select a new run folder before collection')
    (ROOT/'data/public').mkdir(parents=True,exist_ok=True)
    snapshot=ROOT/'data/public'/('kcsc_catalog_'+hashlib.sha256(raw).hexdigest()[:12]+'.json')
    if not snapshot.exists(): snapshot.write_bytes(raw)
    manifest['catalog_snapshot']=snapshot.relative_to(ROOT).as_posix()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures=[pool.submit(fetch_file,t) for t in (tasks[:args.limit] if args.limit else tasks)]
        for f in concurrent.futures.as_completed(futures):
            manifest['files'].append(f.result())
            target.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf8')
            n=len(manifest['files'])
            if n%25==0: print('Collected',n,'/',len(futures),flush=True)
    print(json.dumps({'codes':len(catalog),'files':len(manifest['files']),'downloaded':sum(x['status']=='downloaded' for x in manifest['files'])}))
if __name__=='__main__': main()
