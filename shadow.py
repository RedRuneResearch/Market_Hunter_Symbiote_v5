"""Paper-only regime selection; accepts authentic forward observations only."""
from __future__ import annotations
import json
from pathlib import Path
from memory import atomic_json
from market_regime_adaptation import RegimeRecognizer,AdaptiveStrategyController,StrategyVersion

FEATURES=('trend','volatility','liquidity','spread','volume')
class ShadowDesk:
    def __init__(self,vault,root='state/shadow'):
        self.vault=vault;self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.regpath=self.root/'regimes.json';self.path=self.root/'state.json'
        if self.regpath.exists():
            self.control=AdaptiveStrategyController.load_snapshot(self.regpath)
        else:
            self.control=AdaptiveStrategyController(RegimeRecognizer(FEATURES,match_radius=.8,confirmations=3),
                min_episodes=20,minimum_win_bound=.50,max_allowed_episode_loss=.04)
        self.state=json.loads(self.path.read_text()) if self.path.exists() else {'last_ts':0,'seen':[]}
    def save(self):
        self.control.save_snapshot(self.regpath);atomic_json(self.path,self.state)
    def register(self):
        for rev in self.vault.index['enrolled']:
            if rev in self.vault.index['quarantined']:continue
            self.vault.verify(rev)
            if rev not in self.control.strategies:self.control.register_strategy(StrategyVersion(rev,1,rev))
    def record_forward(self,episode):
        if episode.get('source')!='forward_paper' or not episode.get('feed_observed'):
            raise ValueError('Historical replay is not forward-paper evidence')
        rev=episode['revision'];eid=episode['id'];reg=episode['regime_id']
        record_id=str(rev)+':'+str(eid)
        if record_id in self.state['seen']:return False
        if rev not in self.vault.index['enrolled'] or rev in self.vault.index['quarantined']:
            raise PermissionError('Unenrolled paper revision')
        enrollment=[x['ts'] for x in self.vault.index['events'] if x.get('event')=='enroll' and x.get('revision')==rev]
        if not enrollment or episode['entry_ts']<min(enrollment) or episode['exit_ts']<=episode['entry_ts']:
            raise ValueError('Historical episode or invalid trade chronology')
        if reg not in self.control.recognizer.regimes:
            raise ValueError('Unknown regime evidence')
        self.control.record_outcome(reg,rev,float(episode['net_return']))
        self.state['seen'].append(record_id);self.save()
        return True
    def step(self,ts,features):
        if not isinstance(ts,(int,float)) or ts<=self.state['last_ts']:
            return {'status':'UNCHANGED'}
        self.register()
        d=self.control.decide(features)
        selected=d.strategy_id
        if d.action=='PAPER_USE' and selected in self.vault.index['enrolled'] and selected not in self.vault.index['quarantined']:
            self.vault.activate_paper(selected)
        else:
            self.vault.hold(d.reason)
            selected=None
        self.state['last_ts']=ts;self.save()
        return {'status':'SHADOW_PAPER' if selected else d.action,'regime':d.regime_id,'strategy':selected,'reason':d.reason}
