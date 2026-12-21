"""Bridge structural strategy genomes into the ORIGINAL hybrid GA/PSO engine.

All numeric PSO/local search remains supplied original source. Structural
crossovers/mutations are additions, not a competing independent GA loop.
"""
from __future__ import annotations
import copy
import itertools
import json
import math
from genetic_algorithm_reviewed import AlgorithmSpec, Hyperparameter, MachineLearningAlgorithm
from genetic_algorithm_evolutionary_memory import EvolvingGeneticAlgorithm, RecordingProblem
from strategies import RULES,SLOTS,required_params,validate
from memory import digest,atomic_json
from pathlib import Path
from security.loader import package_strategy

INTEGER_FIELDS={'signal.wallets','signal.minutes','signal.trend_bars',
                'signal.range_bars','signal.bars','signal.lookback','filter.bars'}

def family_name(selection):
    return '|'.join(selection[s] for s in SLOTS)

def family_structure(name):
    values=name.split('|')
    if len(values)!=len(SLOTS):raise ValueError('Invalid family')
    selection=dict(zip(SLOTS,values))
    if any(selection[s] not in RULES[s] for s in SLOTS):
        raise ValueError('Unknown structure')
    return selection

def from_candidate(candidate):
    return validate({**family_structure(candidate.algorithm),'params':copy.deepcopy(candidate.hyperparameters)})

def make_registry(context):
    specs=[]
    for combo in itertools.product(*(RULES[slot].keys() for slot in SLOTS)):
        selection=dict(zip(SLOTS,combo));name=family_name(selection)
        args=[]
        for key,(lo,hi) in required_params(selection).items():
            integer=key in INTEGER_FIELDS
            args.append(Hyperparameter(key,'int' if integer else 'float',int(lo) if integer else float(lo),int(hi) if integer else float(hi)))
        def evaluate(ctx,parameters,family=name):
            return ctx.loss(validate({**family_structure(family),'params':dict(parameters)}))
        specs.append(AlgorithmSpec(name,tuple(args),evaluate))
    return specs

class StructuralHybrid(EvolvingGeneticAlgorithm):
    def adaptive_crossover(self,a,b):
        # Unlike the original family-only crossover, recombine full structures.
        aa=family_structure(a.algorithm);bb=family_structure(b.algorithm)
        structure={s:self.rng.choice((aa[s],bb[s])) for s in SLOTS}
        name=family_name(structure)
        hp={}
        for p in self.algorithms[name].hyperparameters:
            old=[src.hyperparameters[p.name] for src in (a,b) if p.name in src.hyperparameters]
            hp[p.name]=p.repair(self.rng.choice(old)) if old else p.sample(self.rng)
        return MachineLearningAlgorithm(name,hp)

    def mutate_algorithm(self,candidate):
        super().mutate_algorithm(candidate)  # numerical mutation in original
        if self.rng.random()>=self.mutation_rate*.4: return
        selection=family_structure(candidate.algorithm)
        slot=self.rng.choice(SLOTS)
        options=[v for v in RULES[slot] if v!=selection[slot]]
        if not options:return
        selection[slot]=self.rng.choice(options)
        name=family_name(selection)
        old=candidate.hyperparameters
        candidate.algorithm=name
        candidate.hyperparameters={p.name:(p.repair(old[p.name]) if p.name in old else p.sample(self.rng)) for p in self.algorithms[name].hyperparameters}
        candidate.fitness=None

    def create_next_generation(self,winners):
        new=[p.copy() for p in winners]
        while len(new)<self.population_size:
            if self.rng.random()<self.immigration_rate:
                child=self.randomly_generate_algorithm()
            else:
                a=self.rng.choice(winners);b=self.rng.choice(winners)
                child=self.adaptive_crossover(a,b) if self.rng.random()<self.crossover_probability else a.copy()
                self.mutate_algorithm(child)
            new.append(child)
        self.population=new

    def save_version(self,path):
        super().save_version(path)
        val=json.loads(Path(path).read_text(encoding='utf-8'))
        val['structural_hybrid']=True;val['rng_state']=self.rng.getstate()
        atomic_json(path,val)

    @classmethod
    def load_version(cls,path,algorithms):
        payload=json.loads(Path(path).read_text(encoding='utf-8'))
        if not payload.get('structural_hybrid') or 'rng_state' not in payload:
            raise ValueError('Incomplete structural optimizer snapshot')
        inst=super().load_version(path,algorithms)
        def tup(x): return tuple(map(tup,x)) if isinstance(x,list) else x
        inst.rng.setstate(tup(payload['rng_state']))
        return inst

    def upgraded(self,problem):
        # create_upgraded_version mutates its parent RNG to get a seed; work
        # on a copy so the original's reproducibility is unaffected.
        parent=copy.deepcopy(self)
        child=parent.create_upgraded_version(problem,budget_multiplier=1)
        return StructuralHybrid(
            list(self.algorithms.values()),version=child.version,
            warm_start=child.warm_start,prior_improvements=child.prior_improvements,
            search_windows=child.search_windows,full_range_probability=child.full_range_probability,
            population_size=child.population_size,top_units=child.top_units,
            mutation_rate=child.mutation_rate,generations=child.generations,
            target_fitness=child.target_fitness,local_search_top_k=child.local_search_top_k,
            pso_iterations=child.pso_iterations,immigration_rate=child.immigration_rate,
            patience=child.patience,tolerance=child.tolerance,
            random_seed=child.rng.getrandbits(63),
        )

class FitnessContext:
    def __init__(self,evaluator,bars,train_end,fees,slippage,min_trades=100):
        self.evaluator=evaluator;self.bars=bars;self.train_end=train_end
        self.fees=fees;self.slippage=slippage;self.min_trades=min_trades
        self.cache={}
    def result(self,spec):
        key=digest(spec)
        if key not in self.cache:
            self.cache[key]=self.evaluator(spec,self.bars,50,self.train_end,self.fees,self.slippage)
        return self.cache[key]
    def loss(self,spec):
        r=self.result(spec)
        if r['trade_count']<self.min_trades or r['rug_exposure']>0 or r['max_drawdown']>.25:
            return 1e6
        utility=r['net_return']-1.5*r['max_drawdown'] + .05*r['win_rate']
        # Minimize a strictly positive monotone LOSS, never abs(return).
        return math.exp(-max(-25,min(25,utility)))


def run_hybrid(context,path,population=60,generations=40,seed=42):
    specs=make_registry(context)
    if path.exists():
        optimizer=StructuralHybrid.load_version(path,specs)
        # Persisted model uses the newly loaded context and re-scores all seeds.
    else:
        optimizer=StructuralHybrid(specs,population_size=population,top_units=min(6,population),
              mutation_rate=.25,generations=generations,pso_iterations=4,local_search_top_k=4,
              immigration_rate=.10,random_seed=seed,target_fitness=0)
    problem=RecordingProblem(specs,context,target_fitness=0.0)
    champion=optimizer.generate_new_algorithm(problem)
    successor=optimizer.upgraded(problem)
    successor.save_version(path)
    pool=[];seen=set()
    for c in [champion,*problem.archive()]:
        try: s=from_candidate(c)
        except (ValueError,KeyError): continue
        key=digest(s)
        if key not in seen: pool.append(s);seen.add(key)
    return {'champion':from_candidate(champion),'candidates':pool,
            'unique_evaluations':problem.unique_evaluations,
            'generations_completed':len(optimizer.history)-1,
            'successor_version':successor.version}
