"""Run a safe read-only comparison; writes only audit artifacts, never a production snapshot."""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path
import csv
import json
import collect as base
import classification_v3 as overlay


def totals(snapshot, mission):
    selected = [r for r in snapshot['rows'] if r[2] == mission]
    return sum(r[5] for r in selected), sum(r[6] for r in selected)


def analyze_ar(source, out):
    raw = {}
    for r in base.get_records(source):
        key = r['contract_transaction_unique_key']
        if not key: raise ValueError('Missing transaction ID')
        if key in raw and raw[key] != r: raise ValueError(f'Conflicting AR transaction {key}')
        raw[key] = r
    before = Counter(); after = Counter(); moved_amount = Counter(); moved_count = Counter()
    awards = defaultdict(lambda: [0,0,0,0])
    for row in raw.values():
        old = base.categories(row)
        new = overlay.refine_categories(row, old)
        if old != ['unclassified']:
            if new != old: raise AssertionError('A previously classified row changed')
            continue
        value = base.cents(row['federal_action_obligation'])
        before['cents'] += value; before['transactions'] += 1
        award = awards[row['contract_award_unique_key']]; award[0] += value; award[1] += 1
        if new == old:
            after['cents'] += value; after['transactions'] += 1
        else:
            if len(new) != 1 or new[0] == 'unclassified': raise AssertionError('Invalid rescue classification')
            moved_amount[new[0]] += value; moved_count[new[0]] += 1
            award[2] += value; award[3] += 1
    if before['cents'] != after['cents'] + sum(moved_amount.values()): raise AssertionError('Dollar reconciliation failed')
    if before['transactions'] != after['transactions'] + sum(moved_count.values()): raise AssertionError('Transaction reconciliation failed')
    report = {'classification_version':overlay.VERSION, 'ar_source_rows':len(raw), 'original_unclassified':dict(before), 'remaining_unclassified':dict(after), 'reclassified_cents_by_mission':dict(moved_amount), 'reclassified_transactions_by_mission':dict(moved_count), 'reclassified_awards':sum(v[3]>0 for v in awards.values()), 'reviewed_awards':len(overlay.AWARDS),'scope_exclusions_applied':0}
    with (out/'award-review.csv').open('w',newline='',encoding='utf-8-sig') as f:
        columns=['rank','award_id','agency','recipient','program','mission_id','capability','status','evidence_type','note','award_url','source_url','baseline_unclassified_cents','baseline_unclassified_transactions','reclassified_cents','reclassified_transactions']
        writer=csv.DictWriter(f,fieldnames=columns);writer.writeheader()
        for r in sorted(overlay.AWARDS.values(),key=lambda x:x['rank']):
            v=awards.get(r['award_id'],[0,0,0,0]); item={k:r.get(k) for k in columns};item.update(baseline_unclassified_cents=v[0],baseline_unclassified_transactions=v[1],reclassified_cents=v[2],reclassified_transactions=v[3]);writer.writerow(item)
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--start-fy',type=int,default=2022);p.add_argument('--end-fy',type=int,default=2026)
    p.add_argument('--cache',type=Path,default=Path('.market-audit-cache'))
    p.add_argument('--output',type=Path,default=Path('market-classification-audit'))
    p.add_argument('--ar-only',action='store_true',help='Quick AR audit, no full snapshot')
    args=p.parse_args()
    if getattr(base,'TAX_VERSION',None) != '2.0.0': p.error('This comparison expects the unchanged V2 collector. Do not integrate production before running it.')
    today=date.today();last_complete=today.year-(today.month<10)
    if not 2008<=args.start_fy<=args.end_fy<=last_complete:p.error('Select complete fiscal years')
    if args.output.resolve()==Path(__file__).resolve().parent or args.output.resolve().is_relative_to(Path(__file__).resolve().parent):p.error('Audit output must not be inside market/intelligence')
    args.cache.mkdir(parents=True,exist_ok=True);args.output.mkdir(parents=True,exist_ok=True)
    start=f'{args.start_fy-1}-10-01';end=f'{args.end_fy}-09-30'
    searches=[('space-rd-psc',{'psc_codes':['AR']})] if args.ar_only else [(i,{'keywords':base.terms(g)}) for i,_,g in base.TAXONOMY]+base.EXTRA_SEARCHES
    sources=[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        fs=[pool.submit(base.fetch_source,i,f,start,end,args.cache) for i,f in searches]
        try:
            for x in as_completed(fs):
                sources.append(x.result()); print(f'Completed source {len(sources)}/{len(searches)}',flush=True)
        except BaseException:
            base.STOP.set()
            for f in fs: f.cancel()
            raise
    report=analyze_ar(next(s for s in sources if s[0]=='space-rd-psc'),args.output)
    report.update(start_fy=args.start_fy,end_fy=args.end_fy,full_reconciliation=False)
    if not args.ar_only:
        old=base.prepare_snapshot(sources,args.start_fy,args.end_fy)
        original=base.categories
        base.categories=lambda row: overlay.refine_categories(row,original(row))
        try:new=base.prepare_snapshot(sources,args.start_fy,args.end_fy)
        finally:base.categories=original
        if totals(old,'all')!=totals(new,'all'):raise AssertionError('All-spending totals or transaction counts changed')
        if [r for r in old['rows'] if r[2]=='all'] != [r for r in new['rows'] if r[2]=='all']:raise AssertionError('Agency or quarterly totals changed')
        if [r for r in old['recipient_rows'] if r[2]=='all'] != [r for r in new['recipient_rows'] if r[2]=='all']:raise AssertionError('Recipient totals changed')
        if old['recipient_directory']!=new['recipient_directory']:raise AssertionError('Recipient directory changed')
        for key in ('candidate_transactions','included_transactions','matched_awards','excluded_unmatched','multi_mission_transactions'):
            if old['validation'][key]!=new['validation'][key]:raise AssertionError(f'Coverage changed: {key}')
        if totals(old,'unclassified')!=(report['original_unclassified']['cents'],report['original_unclassified']['transactions']):raise AssertionError('AR audit and full baseline do not agree; inspect source changes')
        if totals(new,'unclassified')!=(report['remaining_unclassified']['cents'],report['remaining_unclassified']['transactions']):raise AssertionError('AR audit and full preview do not agree')
        for mission in overlay.VALID_MISSIONS:
            o,n=totals(old,mission),totals(new,mission)
            if n[0]-o[0]!=report['reclassified_cents_by_mission'].get(mission,0) or n[1]-o[1]!=report['reclassified_transactions_by_mission'].get(mission,0):raise AssertionError(f'Mission reconciliation failed: {mission}')
        new['taxonomy_version']=overlay.VERSION
        for i in new['indicators']:i['groups'].extend(overlay.program_groups(i['id']))
        new['validation']['reviewed_award_mappings']=len([r for r in overlay.AWARDS.values() if r['status']=='proposed_map'])
        (args.output/'preview-snapshot.js').write_text('window.SPACEHEADLINES_MARKET_SNAPSHOT = '+json.dumps(new,ensure_ascii=True,separators=(',',':'))+';\n',encoding='utf-8')
        report.update(full_reconciliation=True,all_obligation_cents=totals(new,'all')[0],all_transactions=totals(new,'all')[1],matched_awards=new['validation']['matched_awards'])
    (args.output/'validation-report.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,indent=2));print('AUDIT PASSED — no production files or D1 records modified.',flush=True)

if __name__=='__main__':main()
