"""Offline regression for transient recovery and exact-video faceless evidence."""
import sys,json,tempfile,pathlib,time
from datetime import date
from unittest.mock import patch
from contextlib import nullcontext
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import format_scan as f,faceless_filter as ff,telegram_alerts as ta,stage3_signals as s

def test_recovery():
    today=date.today()
    state={"date":str(today),"attempts_date":str(today),"attempts_used":1,"queue":[{"id":"testvideo1","old":False}],"stopped_reason":"HTTP 503","pending":False,"rows":[],"history":[],"checked_ids":[],"retry_after":time.time()+1000}
    with tempfile.TemporaryDirectory() as tmp:
        p=pathlib.Path(tmp)/"format_history_local.json"; p.write_text(json.dumps(state),encoding="utf8")
        calls=[]
        def fail(*args,**kwargs):
            calls.append(1); kwargs["record_attempt"](); return {"id":"testvideo1","field":"History","error":"503"},"HTTP 503"
        with patch.object(f.reliability,"file_lock",return_value=nullcontext(True)),patch.object(f,"choose",return_value=[{"id":"testvideo1","age_days":2}]),patch.object(f,"inspect",side_effect=fail):
            r=f.scan({},tmp,today=today,key="mock")
            assert len(calls)==0 and len(r["queue"])==1
            r["retry_after"]=time.time()-1;p.write_text(json.dumps(r),encoding="utf8")
            r=f.scan({},tmp,today=today,key="mock")
            assert len(calls)==1 and r["recovery_used"] and r["attempts_used"]==2 and len(r["queue"])==1,r
            r["retry_after"]=time.time()-1;p.write_text(json.dumps(r),encoding="utf8")
            r=f.scan({},tmp,today=today,key="mock")
            assert len(calls)==1 and r["attempts_used"]==2
    print("503_RECOVERY_PASS")

def test_evidence():
    cache={"ch1":{"status":"CONFIRMED"}}
    assert ff.classify_faceless({"id":"vid1","channel_id":"ch1","title":"Science Explainer"},cache)["status"]=="UNVERIFIED"
    assert ff.classify_faceless({"channel_id":"ch1","name":"Science"},cache)["status"]=="CONFIRMED"
    v={"id":"vid1","channel_id":"ch1","title":"Science Explainer","language":"English","category":"History","duration":720,"age_days":2,"channel_subs":1000,"view_count":9000,"views_per_day":4500,"faceless_status":"CONFIRMED"}
    e=ta.detect_early_signals([v])
    assert len(e)==1 and e[0]["faceless_status"]=="CONFIRMED"
    with tempfile.TemporaryDirectory() as tmp:
        p=pathlib.Path(tmp)/"seen.json";p.write_text(json.dumps({"initialized":True,"tracks":{}}))
        r=s.evaluate_tracks({"early_signals":e},None,None,p,data={"videos":[v]},today=date.today(),persist=False)
        assert len(r["tracks"]["early_baby"]["active"])==1
    print("EVIDENCE_PROPAGATION_PASS")

if __name__=="__main__":
    test_recovery()
    test_evidence()
