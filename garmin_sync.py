"""Read-only sync using documented Garmin Personal API; never log key/token."""
import os, json, getpass, argparse
from pathlib import Path
import requests
from mechanics import store

BASE='https://personal.connectapi.garmin.com'
TOKEN='/personalapitoken-service/personal-api/personal-api-key/token'

def authenticate(s, key):
    r=s.post(BASE+TOKEN,headers={'Authorization':'ApiKey '+key,'Accept':'*/*'},timeout=30)
    r.raise_for_status(); token=r.text.strip()
    if token.startswith('{'):
        payload=r.json(); token=payload.get('access_token') or payload.get('accessToken')
    if not token: raise ValueError('No token received')
    return {'Authorization':'Bearer '+token,'Accept':'application/json'}


def sync(key, directory, start_date, end_date, max_runs=100, progress=lambda x:None):
    directory=Path(directory); directory.mkdir(parents=True,exist_ok=True)
    index=directory/'synced.json'
    seen=set(json.loads(index.read_text())) if index.exists() else set()
    count=0; failures=[]; inspected=0; offset=0
    with requests.Session() as s:
        headers = authenticate(s, key)
        while inspected<max_runs:
            limit=min(50,max_runs-inspected)
            r=s.get(BASE+'/activitylist-service/activities/search/activities',headers=headers,params={'start':offset,'limit':limit,'activityType':'running','startDate':str(start_date),'endDate':str(end_date)},timeout=45)
            r.raise_for_status(); items=r.json()
            if isinstance(items,dict): items=items.get('activities',items.get('data'))
            if not isinstance(items,list): raise ValueError('Unexpected activity-list response')
            if not items: break
            for a in items[:limit]:
                aid=str(a.get('activityId','')); inspected+=1
                if not aid.isascii() or not aid.isdecimal() or aid in seen: continue
                try:
                    r=s.get(BASE+'/download-service/files/activity/'+aid,headers={**headers,'Accept':'application/zip, application/x-zip-compressed, application/octet-stream'},timeout=60)
                    r.raise_for_status(); store(r.content,directory)
                    seen.add(aid); count+=1
                    tmp=index.with_suffix('.tmp'); tmp.write_text(json.dumps(sorted(seen))); tmp.replace(index)
                except (requests.RequestException, ValueError, OSError) as e:
                    failures.append(f'Activity {aid}: {type(e).__name__}')
                progress(f'Inspected {inspected} activities; downloaded {count}')
            offset+=len(items)
            if len(items)<limit: break
    return count,failures

if __name__=='__main__':
    from datetime import date,timedelta
    parser=argparse.ArgumentParser(); parser.add_argument('--days',type=int,default=90); parser.add_argument('--max-runs',type=int,default=100); parser.add_argument('--data',default='data')
    args=parser.parse_args(); key=os.environ.get('GARMIN_API_KEY') or getpass.getpass('Garmin Personal API key: ')
    print(sync(key,args.data,date.today()-timedelta(days=args.days),date.today(),args.max_runs,print))
