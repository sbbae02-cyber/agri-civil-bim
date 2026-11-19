"""Download explicitly reviewed public attachment URLs from JSON. Preserve evidence."""
import argparse, hashlib, json, urllib.parse, urllib.request, datetime
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def main():
    p=argparse.ArgumentParser();p.add_argument('sources',type=Path);a=p.parse_args()
    manifest=json.loads((ROOT/'manifest.json').read_text(encoding='utf8'))
    for source in json.loads(a.sources.read_text(encoding='utf8')):
        record=dict(source,checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
        url=urllib.parse.quote(source['download_url'],safe=':/?=&%+');record['download_url']=url
        try:
            req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'})
            try:
                with urllib.request.urlopen(req,timeout=60) as r:data=r.read();record['content_type']=r.headers.get('Content-Type');record['final_url']=r.url
            except Exception as first:
                record['initial_error']=f'{type(first).__name__}: {first}'
                import requests
                with requests.Session() as session:
                    r=session.get(url,timeout=60);r.raise_for_status();data=r.content
                    record['content_type']=r.headers.get('Content-Type');record['final_url']=r.url
            if not data or data.lstrip().lower().startswith((b'<html',b'<!doctype')):raise ValueError('HTML or empty response instead of attachment')
            sha=hashlib.sha256(data).hexdigest();dest=ROOT/'data/public'/source['family']/(sha[:12]+'_'+source['filename']);dest.parent.mkdir(parents=True,exist_ok=True)
            if not dest.exists():dest.write_bytes(data)
            record.update(status='downloaded',sha256=sha,bytes=len(data),path=dest.relative_to(ROOT).as_posix(),format='pdf' if data.startswith(b'%PDF') else 'other')
        except Exception as exc:record.update(status='failed',error=f'{type(exc).__name__}: {exc}')
        manifest['files'].append(record);print(source['filename'],record['status'],record.get('error',''),flush=True)
        (ROOT/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf8')
if __name__=='__main__':main()
