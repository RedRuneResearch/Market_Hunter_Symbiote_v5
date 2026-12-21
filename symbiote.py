"""Immutable, validated paper-strategy archives; no live signer or code loader."""
from __future__ import annotations
import hashlib
import io
import json
import time
import zipfile
from pathlib import Path
from memory import atomic_json,digest
from security.loader import validate_genome

FILES=('engine.py','hybrid.py','strategies.py','genetic_algorithm_reviewed.py',
       'genetic_algorithm_evolutionary_memory.py','market_regime_adaptation.py',
       'regime_identity.py','routing.py','strategy_registry.py','regime_exclusions.py',
       'desk.py','desk_config.json','memory.py',
       'bt/__init__.py','bt/runner.py','bt/verdict.py','bt/overfit.py','bt/gates.py',
       'bt/costs.py','bt/composite.py',
       'evo/__init__.py','evo/evidence_pool.py','evo/fitness.py','evo/lineage.py',
       'evo/loader.py','evo/loop.py','evo/montecarlo.py','evo/operators.py',
       'evo/regime_search.py','evo/report.py','evo/retired_families.py',
       'evo/universe.py','evo/validate.py',
       'learning/__init__.py','learning/curriculum.py','learning/env_memory.py',
       'learning/loop.py','learning/loss_memory.py','learning/multi_symbol.py',
       'learning/training.py',
       'proposals/__init__.py','proposals/packet.py','proposals/regime_proposal.py',
       'security/__init__.py','security/loader.py','security/policy_constants.py',
       'data/__init__.py','data/bars.py','data/jupiter.py','data/birdeye.py','data/quality.py',
       'hunter/__init__.py','hunter/regime_6label.py','hunter/data_feeds.py','hunter/scanner.py','hunter/run_hunter.py',
       'shadow.py','symbiote.py')

def _validate_gates(gates, required_gates=None):
    if not isinstance(gates, dict) or not gates:
        raise ValueError('Missing or empty gates')
    if not all(v is True for v in gates.values()):
        raise ValueError('Incomplete gates')
    if required_gates is not None:
        missing = [g for g in required_gates if gates.get(g) is not True]
        if missing:
            raise ValueError('Missing required gates: ' + ', '.join(missing))

def sha(b):return hashlib.sha256(b).hexdigest()

class SymbioteVault:
    def __init__(self,root='state/symbiote'):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.idxpath=self.root/'index.json'
        self.index=json.loads(self.idxpath.read_text()) if self.idxpath.exists() else {
            'versions':{},'enrolled':[],'quarantined':[],'active':None,'events':[]}
        for name,initial in [('versions',{}),('enrolled',[]),('quarantined',[]),('events',[]),('active',None)]:
            self.index.setdefault(name,initial)
    def save(self):atomic_json(self.idxpath,self.index)
    def checkpoint(self,result,*,required_gates=None):
        if result.get('status')!='RESEARCH_ELIGIBLE' or 'genome' not in result:
            raise ValueError('Cannot checkpoint unvalidated candidate')
        validate_genome(result['genome'])
        _validate_gates(result.get('gates'), required_gates=required_gates)
        manifest=json.dumps(result,sort_keys=True,allow_nan=False).encode()
        with io.BytesIO() as buf:
            with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
                z.writestr('result.json',manifest)
                hashes={};base=Path(__file__).resolve().parent
                for name in FILES:
                    p=base/name
                    if not p.is_file() or p.is_symlink():raise FileNotFoundError(str(p))
                    data=p.read_bytes();hashes[name]=sha(data);z.writestr('source/'+name,data)
                z.writestr('source_hashes.json',json.dumps(hashes,sort_keys=True))
            data=buf.getvalue()
        rev=sha(data)[:24]; path=self.root/(rev+'.zip')
        if rev not in self.index['versions']:
            with path.open('xb') as f:f.write(data)
            self.index['versions'][rev]={'archive_sha256':sha(data),'created_at':time.time(),
                                         'genome_id':digest(result['genome'])}
            self.index['events'].append({'event':'checkpoint','revision':rev,'ts':time.time()})
            self.save()
        self.verify(rev)
        return rev
    def verify(self,rev):
        item=self.index['versions'].get(rev)
        if item is None:raise ValueError('Unknown revision')
        data=(self.root/(rev+'.zip')).read_bytes()
        if sha(data)!=item['archive_sha256']:raise ValueError('Corrupted vault archive')
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            hashes=json.loads(z.read('source_hashes.json'))
            if set(hashes)!=set(FILES) or set(z.namelist())!=set(['result.json','source_hashes.json']+['source/'+x for x in FILES]):
                raise ValueError('Untrusted archive contents')
            for name,expected in hashes.items():
                if sha(z.read('source/'+name))!=expected:raise ValueError('Corrupt source snapshot')
            result=json.loads(z.read('result.json'))
        validate_genome(result['genome'])
        if result.get('status')!='RESEARCH_ELIGIBLE':
            raise ValueError('Archive is not eligible for shadow enrollment')
        _validate_gates(result.get('gates'))
        return result
    def enroll(self,rev):
        if rev in self.index['quarantined']:raise PermissionError('Quarantined')
        self.verify(rev)
        if rev not in self.index['enrolled']:
            self.index['enrolled'].append(rev)
            self.index['events'].append({'event':'enroll','revision':rev,'ts':time.time()})
            self.save()
    def activate_paper(self,rev):
        if rev not in self.index['enrolled'] or rev in self.index['quarantined']:
            raise PermissionError('Not enrolled or quarantined')
        self.verify(rev)
        self.index['active']=rev;self.save()
    def hold(self,reason):
        self.index['active']=None
        self.index['events'].append({'event':'HOLD','reason':reason,'ts':time.time()})
        self.save()
    def rollback(self,reason):
        current=self.index['active']
        if current and current not in self.index['quarantined']:
            self.index['quarantined'].append(current)
        replacement=None
        for rev in reversed(self.index['enrolled']):
            if rev in self.index['quarantined']:continue
            try:self.verify(rev);replacement=rev;break
            except (OSError,ValueError,KeyError,zipfile.BadZipFile):
                self.index['quarantined'].append(rev)
        self.index['active']=replacement
        self.index['events'].append({'event':'rollback','from':current,'to':replacement,'reason':reason,'ts':time.time()})
        self.save()
        return replacement
    def restore_data(self,rev):
        """Only returns verified JSON data; never unpickle/exec source."""
        return self.verify(rev)
