"""Shadow estimates for whole parser edits, isolated from the helper policy."""
from collections import Counter
import warnings

import hurdle
import learning
from meta_memory import read


class Stream:
    def __init__(self,folder,parents):
        self.folder=folder
        self.parents=parents
        self.recent=[]
        self.model=learning.Linear()
        self.hurdle=hurdle.Hurdle()
        self.stats=Counter()
        self.last=None

    def features(self,code,parent):
        try:
            features=learning.ast_features(code)
            features.update({'base/'+k:v for k,v in learning.ast_features(parent).items()})
            return learning.vector(features)
        except (SyntaxError,ValueError,RecursionError):
            return {}

    def observe(self,row):
        card=row['solve']
        parent=card.get('parent')
        prior=self.parents.get(parent)
        if not prior or prior[0]!=row['book'] or parent>=row['id']:
            return
        role=row['policy']
        cause=card['title'].split('/')[1]
        model='deterministic' if not row.get('calls') and role.endswith(' mutation') else row['model']
        key=(role,cause,model,str(row['book']))
        forecast=self.hurdle.forecast(*key,seed=row['id'])
        group=self.hurdle.groups[()]
        base=(group['wins']+1)/(group['attempts']+3)
        probability=forecast['q']*forecast['p_gain']
        actual=int(card['exact_gain']>0)
        stats=self.stats
        stats.update(attempts=1,wins=actual)
        if group['attempts']>=50:
            stats.update(test=1,test_wins=actual,brier=(probability-actual)**2,base_brier=(base-actual)**2)
        record=dict(helper=role,cause=cause,model=model,mutation=key[3],
                    seconds=row['seconds'],parent_score=prior[1]/prior[2],error=row.get('error'))
        self.last=dict(id=row['id'],book=row['book'],role=role,probability=probability,base=base,
                       expected_gain=forecast['retained'],gain=card['exact_gain'],reached=not row.get('error'))
        if not row.get('error'):
            record['quality']=row['exact_entries']/row['expected']
            delta=record['quality']-record['parent_score']
            code=read(self.folder/f"{row['id']}.code.txt")
            old=read(self.folder/f"{parent}.code.txt")
            with warnings.catch_warnings(record=True) as notices:
                warnings.simplefilter('always',SyntaxWarning)
                x=self.features(code,old) if code and old else {}
            if notices:
                self.last['syntax_warnings']=[w.lineno for w in notices if w.category is SyntaxWarning]
                stats['syntax_warnings']+=len(self.last['syntax_warnings'])
            if x:
                predicted=self.model.predict(x)
                self.last.update(predicted_delta=predicted,delta=delta)
                prior_mean=stats['sum_delta']/max(1,stats['trained'])
                if stats['trained']>=50:
                    stats.update(ast_test=1,ast_error=abs(predicted-delta),no_change_error=abs(delta),mean_error=abs(prior_mean-delta),zero_recovery_error=record['quality'])
                self.model.update(x,delta)
                stats['sum_delta']+=delta
                stats['trained']+=1
            # The hurdle predicts a retained gain. Preserve signed candidate
            # changes for the AST model, including unpromoted improvements.
            if delta>0 and not actual:
                record['quality']=record['parent_score']
        self.hurdle.observe(record)
        self.recent=(self.recent+[self.last])[-100:]
        return self.last

    def summary(self):
        s=self.stats
        result={k:s[k] for k in ('attempts','wins','test','test_wins','trained','ast_test','retries')}
        for key in ('brier','base_brier','ast_error','no_change_error','mean_error','zero_recovery_error'):
            n=s['test' if 'brier' in key else 'ast_test']
            result[key]=s[key]/n if n else None
        return dict(**result,last=self.last,recent=self.recent)


class Shadow(Stream):
    """Keep auto-selected whole mutations out of the coder comparison."""
    def __init__(self,folder):
        super().__init__(folder,{})
        self.mutations=Stream(folder,self.parents)
        self.outages=set()

    def observe(self,row):
        if row.get('expected') and not row.get('error'):
            self.parents[row['id']]=(row['book'],row.get('exact_entries',0),row['expected'])
        card=row.get('solve')
        if not card or card.get('replay_of'):
            return
        if row['policy'].endswith(' mutation'):
            if row.get('error') in ('timeout','invalid output','worker failure') and row.get('sha256'):
                identity=(row['book'],card.get('parent'),row['sha256'])
                if identity in self.outages:
                    self.mutations.stats['retries']+=1
                    return
                self.outages.add(identity)
            return self.mutations.observe(row)
        if 'coder' in row['policy']:
            return super().observe(row)

    def summary(self):
        return dict(super().summary(),mutations=self.mutations.summary())
