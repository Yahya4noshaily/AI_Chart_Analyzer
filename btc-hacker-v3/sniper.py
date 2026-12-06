import math
def validate_signal(d):
    if not isinstance(d,dict): return {'actionable':False,'direction':None}
    e,s,t=(d.get(k) for k in ('entry','stop','target'))
    valid=all(type(x) in (int,float) and math.isfinite(x) and x>0 for x in (e,s,t))
    ordered=valid and ((d.get('direction')=='BUY' and s<e<t) or (d.get('direction')=='SELL' and t<e<s))
    rr=abs(t-e)/abs(e-s) if ordered else None
    d['rr']=round(rr,2) if rr is not None else None
    d['actionable']=bool(ordered and rr>=1.2 and d.get('actionable') is True and d.get('confirmed') is True and d.get('confidence') in ('medium','high') and d.get('setup') in ('momentum','breakout','sweep'))
    if not ordered: d.update(entry=None,stop=None,target=None)
    return d
