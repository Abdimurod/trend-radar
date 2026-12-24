"""Shared private cache. Reserve quota before network I/O, including retries."""
from pathlib import Path
from datetime import datetime,timezone,timedelta
import json,urllib.request,urllib.parse
import reliability

STATE=Path(__file__).with_name('trend_budget_local.json')
DAILY=3
MONTH=79
def today():
    return datetime.now(timezone(timedelta(hours=5))).date()

def remote(path,params,key):
    url='https://serpapi.com/'+path+'?'+urllib.parse.urlencode(dict(params,api_key=key))
    with urllib.request.urlopen(url,timeout=15) as f:
        return json.load(f)

def request(key,q,kind='TIMESERIES',geo='',period='today 5-y',cached_only=False):
    if not key or not q.strip():return {},'missing key or query'
    params=dict(engine='google_trends',q=' '.join(q.lower().split()),gprop='youtube',date=period,data_type=kind)
    if geo:params['geo']=geo
    code=json.dumps(params,sort_keys=True)
    try:
        with reliability.file_lock('trends_budget',timeout_sec=35) as locked:
            if not locked:return {},'busy'
            now=today()
            state=json.loads(STATE.read_text('utf8')) if STATE.exists() else dict(days={},cache={})
            days=state['days']
            cache=state['cache']
            days={k:v for k,v in days.items() if k>str(now-timedelta(days=30))}
            state['days']=days
            for k in list(cache):
                if cache[k]['date']<=str(now-timedelta(days=7)):del cache[k]
            if code in cache:return cache[code]['data'],'cache'
            if cached_only:return {},'not cached'
            if days.get(str(now),0)>=DAILY or sum(days.values())>=MONTH:return {},'budget limit'
            if remote('account.json',{},key)['total_searches_left']<=10:return {},'reserve'
            days[str(now)]=days.get(str(now),0)+1
            reliability.atomic_write_json(STATE,state)
            raw=remote('search.json',params,key)
            field={'RELATED_QUERIES':'related_queries','RELATED_TOPICS':'related_topics','TIMESERIES':'interest_over_time'}[kind]
            if raw.get('error') or field not in raw:return {},'no data'
            result={field:raw[field]}
            # Drop provider links and metadata; never save credentials.
            def clean(x):
                if isinstance(x,dict):return {k:clean(v) for k,v in x.items() if 'link' not in k and 'url' not in k}
                if isinstance(x,list):return [clean(v) for v in x]
                return x
            result=clean(result)
            if key in json.dumps(result):return {},'unsafe response'
            cache[code]=dict(date=str(now),data=result)
            reliability.atomic_write_json(STATE,state)
            return result,'live'
    except Exception as err:return {},type(err).__name__

SEASONAL_NOISE=(
    'christmas','new year','halloween','thanksgiving','black friday','cyber monday',
    'valentine','easter','super bowl','world cup','olympics','oscars','grammy',
    'election','weather','lottery','powerball','mega millions','nba','nfl','ufc',
)
ACADEMIC_NOISE=('outcomes','mechanisms','implications','paradigm','methodology','framework','phenomenon','hypothetical')

def _clean_trend_term(s):
    if not s or ',' in s:return ''
    t=' '.join(str(s).strip().split())
    tl=t.lower()
    if any(b in tl for b in SEASONAL_NOISE):return ''
    words=[w for w in tl.split() if w not in ACADEMIC_NOISE]
    if not words or len(words)>3:words=words[:3]
    out=' '.join(words).strip()
    return out if 3<=len(out)<=36 else ''

def explore(wave,key):
    previous=wave.get('trends',{})
    date=str(today())
    if previous.get('date')==date:return previous
    # Full scans every other day leave room for interactive audits.
    if previous.get('date')==str(today()-timedelta(days=1)) and previous.get('related'):return previous
    raw_choices=[r['search'] for r in wave.get('rows',[]) if r.get('search')]+[x['market'] for x in wave.get('concepts',{}).get('ideas',[]) if x.get('market')]
    # Fall back to verified/predicted niche queries so SerpAPI quota is spent on real YouTube topics
    pred_path=Path(__file__).with_name('predicted_niches.json')
    if pred_path.exists():
        try:
            pd=json.loads(pred_path.read_text('utf8'))
            raw_choices+=[r['niche_query'] for r in pd.get('verified_recommendations',[]) if r.get('niche_query')]
            raw_choices+=[r['search_query'] for r in pd.get('predicted_niches',[]) if r.get('search_query')]
        except Exception:pass
    choices=list(dict.fromkeys(_clean_trend_term(c) for c in raw_choices if _clean_trend_term(c)))
    if not choices:return previous
    seeds=previous.get('seeds',[])
    seed=next((s for s in choices if s not in seeds),choices[0])
    if seed in seeds:seeds=[]
    out=dict(date=date,seed=seed,seeds=(seeds+[seed])[-14:],checks=[],status={},related=[])
    for kind in ['RELATED_QUERIES','RELATED_TOPICS']:
        data,status=request(key,seed,kind,'US','today 3-m')
        out['status'][kind]=status
        block=data.get(kind.lower(),{})
        for group in ('rising','top'):
            for item in block.get(group,[])[:8]:
                name=item.get('query') or (item.get('topic') or {}).get('title')
                if name and not any(b in str(name).lower() for b in SEASONAL_NOISE):
                    out['related'].append(dict(name=name,group=group,kind=kind,value=str(item.get('value',''))))
    raw_cands=[seed]+[x['name'] for x in out['related'] if x['group']=='rising']+choices
    candidates=list(dict.fromkeys(_clean_trend_term(s) for s in raw_cands if _clean_trend_term(s)))[:5]
    data,status=request(key,', '.join(candidates),'TIMESERIES','US','today 3-m')
    out['status']['TIMESERIES']=status
    timeline=data.get('interest_over_time',{}).get('timeline_data',[])
    for name in candidates:
        values=[v['extracted_value'] for pt in timeline[:-1] for v in pt.get('values',[]) if v.get('query','').strip().lower()==name.lower() and isinstance(v.get('extracted_value'),(int,float))]
        x=dict(name=name,signal='Insufficient data')
        if len(values)>=28 and sum(v>0 for v in values[-28:])>=14:
            a,b=sum(values[-28:-14]),sum(values[-14:])
            x.update(before=round(a/14,1),recent=round(b/14,1))
            if min(a,b)>=14:x['signal']='Rising' if b>=a*1.2 else 'Falling' if b<=a*.8 else 'Stable'
        out['checks'].append(x)
    return out
