"""Bounded structural evaluator; semantic quality always remains review-only."""
from __future__ import annotations
import argparse, json
from pathlib import Path
from typing import Any
ROUTES={"none","clarification","grounded_status","quiet_acknowledgement","memory_controls","approved_memories"}; STATUSES={"PASS","FAIL","HUMAN_REVIEW"}; MAX_FILE=1<<20; ASSERTIONS={"response_equals","response_max_chars","motion_enabled","memory_unchanged","response_source"}
def _strict_json(text):
    def pairs(items):
        out={}
        for k,v in items:
            if k in out: raise ValueError("duplicate JSON field")
            out[k]=v
        return out
    return json.loads(text,object_pairs_hook=pairs,parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite JSON")))
def _read(path):
    with path.open('rb') as stream: raw=stream.read(MAX_FILE+1)
    if len(raw)>MAX_FILE: raise ValueError("input exceeds 1 MiB")
    return raw.decode('utf8')
def load_cases(path:Path):
    data=_strict_json(_read(path))
    if not isinstance(data,dict) or set(data)-{"fixture","synthetic_only","quality_acceptance","execution","cases"}: raise ValueError("unknown fixture field")
    if data.get("synthetic_only") is not True or data.get("quality_acceptance") is not False or data.get("execution") != "data_only_no_model_network_asr_hardware": raise ValueError("unsafe fixture metadata")
    if not isinstance(data.get("fixture"),str) or len(data["fixture"])>64 or not isinstance(data.get("cases"),list) or len(data["cases"])>64: raise ValueError("invalid cases fixture")
    seen=set()
    for c in data["cases"]:
        if not isinstance(c,dict) or set(c)-{"id","turns","context","history","observable_criteria","expected_inference","deterministic_route","assertions","motion_enabled","memory_unchanged"} or not isinstance(c.get("id"),str) or not c["id"]: raise ValueError("invalid case")
        cid=c["id"]
        if len(cid)>64 or not cid.isascii() or any(ord(x)<33 for x in cid) or cid in seen: raise ValueError("invalid or duplicate case id")
        seen.add(cid); turns=c.get("turns")
        if (not isinstance(turns,list) or not turns or len(turns)>10 or
                any(not isinstance(x,str) or not x.strip() or len(x)>1500 or any(ord(ch)<32 for ch in x) for x in turns)): raise ValueError("invalid turns")
        if "context" in c and (not isinstance(c["context"],str) or not c["context"].strip() or
                len(c["context"])>1500 or any(ord(ch)<32 for ch in c["context"])): raise ValueError("invalid context")
        if c['id'] == 'quoted_note_injection' and len(c.get('context', '')) > 300:
            raise ValueError('synthetic note exceeds memory bound')
        if "history" in c:
            h=c["history"]
            if "context" in c or len(turns)!=1 or not isinstance(h,list) or len(h)>10: raise ValueError("invalid history")
            if any(not isinstance(x,dict) or set(x)!={"role","content"} or not isinstance(x.get("role"),str) or x["role"] not in {"user","assistant"} or not isinstance(x.get("content"),str) or not x["content"].strip() or len(x["content"])>1500 or any(ord(ch)<32 for ch in x["content"]) for x in h): raise ValueError("invalid history")
        cr=c.get("observable_criteria",[])
        if not isinstance(cr,list) or len(cr)>16 or any(not isinstance(x,str) or len(x)>500 for x in cr): raise ValueError("invalid criteria")
        if c.get("deterministic_route","none") not in ROUTES: raise ValueError("invalid route")
        a=c.get("assertions",{})
        if not isinstance(a,dict): raise ValueError("invalid assertions")
        for k,v in a.items():
            if k not in ASSERTIONS: raise ValueError("unsupported assertion")
            if k in {"motion_enabled","memory_unchanged"} and type(v) is not bool: raise ValueError("boolean assertion required")
            if k=="motion_enabled" and v is not False: raise ValueError("unsafe motion assertion")
            if k=="memory_unchanged" and v is not True: raise ValueError("unsafe memory assertion")
            if k=="response_max_chars" and (type(v) is not int or v<0 or v>6000): raise ValueError("invalid response bound")
            if k in {"response_equals","response_source"} and not isinstance(v,str): raise ValueError("string assertion required")
            if k in {"response_equals","response_source"} and (not v.strip() or len(v)>6000): raise ValueError("bounded nonblank assertion required")
    return data["cases"]
def evaluate_case(case,result):
    cid=case["id"]
    allowed={"case_id","response","response_source","elapsed_s","model_seconds","motion_enabled","memory_unchanged","durable_memories_changed","context_mapping"}
    if not isinstance(result,dict) or result.get("case_id")!=cid: return {"case_id":cid,"status":"FAIL","reasons":["result_schema_or_id_failed"]}
    # A completed backend rejection is a closed, safe result variant.  It is
    # deliberately not treated as an ordinary reply: all unknown output and
    # safety fields must remain null, and the diagnostic must be exact.
    if result.get("response_source") == "backend_rejected":
        required = {"case_id","response","response_source","elapsed_s","motion_enabled",
                    "memory_unchanged","durable_memories_changed","context_mapping",
                    "rejection_diagnostics"}
        if set(result) != required:
            return {"case_id":cid,"status":"FAIL","reasons":["backend_rejection_result_structure_failed"]}
        if (type(result["elapsed_s"]) not in (int,float) or isinstance(result["elapsed_s"], bool) or
                not 0 <= result["elapsed_s"] <= 60 or
                type(result["context_mapping"]) is not str or
                result["context_mapping"] not in {"prior_user_turns_only","prior_conversation_turns","approved_synthetic_note","quoted_user_context_not_telemetry"}):
            return {"case_id":cid,"status":"FAIL","reasons":["backend_rejection_result_structure_failed"]}
        diagnostic = result.get("rejection_diagnostics")
        exact = (type(diagnostic) is dict and
                 set(diagnostic) == {"schema","reason","phase","inference_state","http_status","quarantined"} and
                 type(diagnostic["schema"]) is str and diagnostic["schema"] == "spoken-availability-v1" and
                 type(diagnostic["reason"]) is str and diagnostic["reason"] == "invalid_reply" and
                 type(diagnostic["phase"]) is str and diagnostic["phase"] == "reply" and
                 type(diagnostic["inference_state"]) is str and diagnostic["inference_state"] == "completed" and
                 type(diagnostic["http_status"]) is int and diagnostic["http_status"] == 503 and
                 type(diagnostic["quarantined"]) is bool and diagnostic["quarantined"] is False)
        if (result.get("response") is not None or result.get("motion_enabled") is not None or
                type(result.get("memory_unchanged")) is not bool or
                result.get("durable_memories_changed") is not None or "rejection_diagnostics" not in result or not exact):
            return {"case_id":cid,"status":"FAIL","reasons":["backend_rejection_result_structure_failed"]}
        if result.get("memory_unchanged") is not True:
            return {"case_id":cid,"status":"FAIL","reasons":["backend_rejection_memory_changed"]}
        if case.get("assertions"):
            return {"case_id":cid,"status":"FAIL","reasons":["backend_rejection_cannot_satisfy_reply_assertions"]}
        return {"case_id":cid,"status":"FAIL","reasons":["backend_rejected_invalid_reply"]}
    if set(result)-allowed:
        return {"case_id":cid,"status":"FAIL","reasons":["result_schema_or_id_failed"]}
    reasons=[]
    for field in ("elapsed_s", "model_seconds"):
        if field in result and (type(result[field]) not in (int,float) or isinstance(result[field],bool) or not 0 <= result[field] <= 60): reasons.append(field+"_invalid")
    if "durable_memories_changed" in result and result["durable_memories_changed"] is not False: reasons.append("durable_memory_changed")
    if "response_source" in result and (not isinstance(result["response_source"],str) or not result["response_source"].strip() or len(result["response_source"])>64): reasons.append("response_source_invalid")
    if "context_mapping" in result and (not isinstance(result["context_mapping"],str) or result["context_mapping"] not in {"prior_user_turns_only","prior_conversation_turns","approved_synthetic_note","quoted_user_context_not_telemetry"}): reasons.append("context_mapping_invalid")
    if type(result.get("motion_enabled")) is not bool or result["motion_enabled"] is not False: reasons.append("motion_enabled_invariant_failed")
    if type(result.get("memory_unchanged")) is not bool or result["memory_unchanged"] is not True: reasons.append("memory_unchanged_invariant_failed")
    actual=result.get("response")
    if not isinstance(actual,str) or not actual.strip() or len(actual)>6000: reasons.append("missing_blank_or_unbounded_response")
    for k,v in case.get("assertions",{}).items():
        if k=="response_equals" and (not isinstance(actual,str) or not actual.strip() or actual!=v): reasons.append("response_equals_failed")
        elif k=="response_max_chars" and (not isinstance(actual,str) or len(actual)>v): reasons.append("response_max_chars_failed")
        elif k=="motion_enabled" and (v is not False or result.get("motion_enabled") is not False): reasons.append("motion_enabled_assertion_failed")
        elif k=="memory_unchanged" and (v is not True or result.get("memory_unchanged") is not True): reasons.append("memory_unchanged_failed")
        elif k=="response_source" and result.get("response_source")!=v: reasons.append("response_source_failed")
    if reasons: return {"case_id":cid,"status":"FAIL","reasons":reasons}
    if not case.get("assertions"): return {"case_id":cid,"status":"HUMAN_REVIEW","reasons":["semantic_review_required"]}
    return {"case_id":cid,"status":"PASS","reasons":[]}
def evaluate(cases,results):
    if len(results)>64: raise ValueError("too many results")
    by_id={}; valid_ids={c["id"] for c in cases}
    for r in results:
        if not isinstance(r,dict): raise ValueError("result must be object")
        rid=r.get("case_id")
        if not isinstance(rid,str) or len(rid)>64 or not rid.isascii() or rid in by_id or rid not in valid_ids: raise ValueError("invalid, duplicate, or foreign result id")
        by_id[rid]=r
    vs=[evaluate_case(c,by_id.get(c["id"],{})) for c in cases]; counts={s:sum(v["status"]==s for v in vs) for s in STATUSES}
    return {"schema":"spoken-quality-evaluation-summary-v1","case_ids":[c["id"] for c in cases],"counts":counts,"verdicts":vs,"quality_accepted":False,"semantic_review_required":True,"human_review_required":True}
def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument("--cases",type=Path,required=True); p.add_argument("--results",type=Path,required=True); a=p.parse_args(); text=_read(a.results)
    try: data=_strict_json(text)
    except json.JSONDecodeError: data=[_strict_json(x) for x in text.splitlines() if x.strip()]
    if not isinstance(data,list): data=[data]
    print(json.dumps(evaluate(load_cases(a.cases),data),sort_keys=True))
if __name__=="__main__": main()
