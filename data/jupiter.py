"""Read-only Jupiter v2 Tokens / v3 Price snapshots; NO order execution."""
from __future__ import annotations
import json
import os
import time
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlencode
from urllib.request import Request,urlopen

class JupiterReader:
    BASE='https://api.jup.ag'
    def __init__(self,api_key=None,log='state/jupiter_observations.jsonl',transport=None):
        self.api_key=api_key or os.getenv('JUPITER_API_KEY')
        self.log=Path(log)
        self.transport=transport
    def request(self,path,params=None):
        if path not in ('/tokens/v2/recent','/tokens/v2/search','/price/v3'):
            raise PermissionError('Jupiter adapter is read-only')
        q=urlencode(params or {});url=self.BASE+path+('?' + q if q else '')
        headers={'accept':'application/json'}
        if self.api_key:headers['x-api-key']=self.api_key
        if self.transport is not None:
            body=self.transport(url,headers)
        else:
            with urlopen(Request(url,headers=headers),timeout=15) as response:
                body=json.load(response)
        observed=time.time()
        self.log.parent.mkdir(parents=True,exist_ok=True)
        record={'source':'jupiter','endpoint':path,'params':params or {},'observed_at':observed,'response':body}
        with self.log.open('a',encoding='utf-8') as file:
            file.write(json.dumps(record,allow_nan=False)+'\n')
            file.flush();os.fsync(file.fileno())
        return record
    def recent(self):return self.request('/tokens/v2/recent')
    def search(self,mint):
        if not mint or not isinstance(mint,str):raise ValueError('Token mint required')
        return self.request('/tokens/v2/search',{'query':mint})
    def prices(self,mints):
        if not isinstance(mints,list) or not 1<=len(mints)<=50 or any(not isinstance(x,str) or not x for x in mints):
            raise ValueError('1–50 token mint IDs required')
        return self.request('/price/v3',{'ids':','.join(mints)})
    def snapshot(self,mint):
        tokens=self.search(mint);prices=self.prices([mint]);ts=max(tokens['observed_at'],prices['observed_at'])
        payload=tokens['response'];price=prices['response'].get(mint) if isinstance(prices['response'],dict) else None
        if not isinstance(payload,list) or not isinstance(price,dict):raise ValueError('HOLD: missing token/price evidence')
        tok=next((x for x in payload if x.get('id')==mint),None)
        if tok is None:raise ValueError('HOLD: mint not returned')
        value=price.get('usdPrice')
        if not isinstance(value,(int,float)) or isinstance(value,bool) or value<=0:raise ValueError('HOLD: invalid price')
        stamp=price.get('createdAt')
        if not isinstance(stamp,str):
            raise ValueError('HOLD: Jupiter price missing source timestamp')
        try:
            market_at=datetime.fromisoformat(stamp.replace('Z','+00:00')).timestamp()
        except ValueError as exc:
            raise ValueError('HOLD: invalid Jupiter price timestamp') from exc
        if market_at>ts+30 or ts-market_at>120:
            raise ValueError('HOLD: stale or future-dated Jupiter price')
        return {'mint':mint,'observed_at':ts,'market_at':market_at,'price_usd':value,'price_block':price.get('blockId'),
                'liquidity_usd':tok.get('liquidity'),'holder_count':tok.get('holderCount'),
                'audit':tok.get('audit'),'source':'jupiter','historical':False,
                'ohlcv_complete':False}
