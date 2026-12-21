"""Price-source agreement and consecutive-poll stale alerting."""
from __future__ import annotations
import math
from statistics import median

def price_ok(observations,now,max_age=120,max_divergence=.03,min_sources=3):
    if not isinstance(observations,list):return {'price_ok':False,'reason':'no observations'}
    usable={}
    for r in observations:
        if not isinstance(r,dict):continue
        p=r.get('price_usd');ts=r.get('observed_at');src=r.get('source')
        if not isinstance(src,str) or not src or isinstance(p,bool) or not isinstance(p,(int,float)) or not math.isfinite(p) or p<=0 or not isinstance(ts,(int,float)) or now-ts>max_age or ts>now or (r.get('market_at') is not None and (now-r['market_at']>max_age or r['market_at']>now)):
            continue
        usable[src]=p
    if len(usable)<min_sources:return {'price_ok':False,'reason':'insufficient fresh independent sources','sources':len(usable)}
    mid=median(usable.values())
    max_deviation=max(abs(price-mid)/mid for price in usable.values())
    return {'price_ok':max_deviation<=max_divergence,'reason':'ok' if max_deviation<=max_divergence else 'divergent prices',
            'median_price_usd':mid,'max_deviation':max_deviation,'sources':len(usable)}

class ConsecutiveDegradationAlert:
    def __init__(self,threshold=3):
        if threshold<1:raise ValueError('threshold must be positive')
        self.threshold=threshold;self.count=0
    def observe(self,ok):
        self.count=0 if ok else self.count+1
        return self.count>=self.threshold
