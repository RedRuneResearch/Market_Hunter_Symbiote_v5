"""Birdeye historical token OHLCV V3. Missing fields stay missing; fail closed."""
from __future__ import annotations
import json
import os
from urllib.parse import urlencode
from urllib.request import Request,urlopen

SECONDS={'1m':60,'5m':300,'15m':900,'1H':3600,'4H':14400,'1D':86400}
class BirdeyeHistory:
    BASE='https://public-api.birdeye.so/defi/v3/ohlcv'
    def __init__(self,api_key=None,transport=None):
        self.api_key=api_key or os.getenv('BIRDEYE_API_KEY')
        self.transport=transport
        if not self.api_key:raise ValueError('BIRDEYE_API_KEY required')
    def get(self,mint,start,end,interval='1H'):
        if interval not in SECONDS or not isinstance(start,int) or not isinstance(end,int) or start>=end or not mint:
            raise ValueError('Invalid OHLCV request')
        step=SECONDS[interval];cursor=start;seen={}
        while cursor<end:
            # Under 5,000 bars per Birdeye response.
            stop=min(end,cursor+step*4000)
            params={'address':mint,'type':interval,'currency':'usd',
                    'time_from':cursor,'time_to':stop,'mode':'range','padding':'false'}
            url=self.BASE+'?'+urlencode(params)
            headers={'X-API-KEY':self.api_key,'x-chain':'solana','accept':'application/json'}
            if self.transport is not None:payload=self.transport(url,headers)
            else:
                with urlopen(Request(url,headers=headers),timeout=30) as response:payload=json.load(response)
            if payload.get('success') is not True or not isinstance(payload.get('data',{}).get('items'),list):
                raise ValueError('Birdeye request failed or returned malformed data')
            for row in payload['data']['items']:
                ts=row.get('unix_time')
                if not isinstance(ts,int):raise ValueError('Missing candle timestamp')
                if start<=ts<end:
                    bar={'ts':ts,'o':float(row['o']),'h':float(row['h']),'l':float(row['l']),
                         'c':float(row['c']),'v':float(row['v']),'mint':mint,'source':'birdeye'}
                    if not (0<bar['l']<=min(bar['o'],bar['c'])<=max(bar['o'],bar['c'])<=bar['h'] and bar['v']>=0):
                        raise ValueError('Invalid candle')
                    seen[ts]=bar
            cursor=stop
        actual=sorted(seen)
        expect=range((start+step-1)//step*step,end,step)
        expected_count=len(expect)
        expected_set=set(expect)
        return {'source':'birdeye','mint':mint,'interval':interval,
                'bars':[seen[t] for t in actual],
                'coverage':len(expected_set.intersection(seen))/expected_count if expected_count else 0,
                'missing_timestamps':sorted(expected_set-set(seen)),
                'unavailable_fields':['liquidity_sol','spread_bps','wallet_buys',
                                      'bid_ask_ratio','ask_depletion','rug'],
                'usable_for_complete_strategy_backtest':False}
