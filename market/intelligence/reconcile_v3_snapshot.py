"""Reclassify the existing V2 snapshot using its AR transaction cube.

Read-only preview: downloads one USAspending source, not all 17. If current AR
records do not exactly reconcile with the existing snapshot, fail closed.
Never writes the production snapshot, changes D1, or publishes anything.
"""
from __future__ import annotations
from collections import defaultdict, Counter
from copy import deepcopy
from datetime import date, datetime, timezone
from pathlib import Path
import json
import hashlib
import collect as base
import classification_v3 as overlay
import audit_v3

HERE = Path(__file__).resolve().parent


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_map(rows, length, value):
    result = {}
    for r in rows:
        key = tuple(r[:length])
        require(key not in result, f'Duplicate snapshot cell: {key}')
        result[key] = value(r)
    return result


def reconcile(snapshot, raw_rows):
    require(snapshot['version'] == 2 and snapshot['taxonomy_version'] == '2.0.0'
            and not snapshot['preview_only'], 'Expected an unchanged complete V2 snapshot')
    require(base.TAX_VERSION == '2.0.0', 'Expected unchanged V2 collector')
    start, end = snapshot['start_fy'], snapshot['end_fy']
    first, last = date(start - 1, 10, 1), date(end, 9, 30)
    agencies = unique_map(snapshot['rows'], 5, lambda r: tuple(r[5:]))
    recipients = unique_map(snapshot['recipient_rows'], 6, lambda r: r[6])
    directory = {}
    for i, (name, uei) in enumerate(snapshot['recipient_directory']):
        key = 'uei:' + uei.strip().upper() if uei else 'name:' + name.strip().upper()
        require(key not in directory, f'Duplicate recipient identity: {key}')
        directory[key] = i
    raw = {}
    for r in raw_rows:
        tx = r['contract_transaction_unique_key']
        require(bool(tx), 'Missing AR transaction ID')
        require(first <= date.fromisoformat(r['action_date']) <= last, 'Action outside snapshot period')
        if tx in raw:
            require(raw[tx] == r, f'Conflicting AR transaction: {tx}')
        raw[tx] = r
    require(len(raw) == snapshot['validation']['source_records']['space-rd-psc'],
            'AR transaction count differs from V2; do not publish a mixed-date snapshot')
    old_ar = defaultdict(lambda: [0, 0])
    old_rec = Counter()
    delta = defaultdict(lambda: [0, 0])
    rec_delta = Counter()
    moved = Counter()
    moved_count = Counter()
    moved_awards = set()
    for r in raw.values():
        old = base.categories(r)
        new = overlay.refine_categories(r, old)
        if old != ['unclassified']:
            require(new == old, 'Existing mission classification changed')
            continue
        y, q = base.fiscal(date.fromisoformat(r['action_date']))
        a = r['awarding_agency_code'] or 'name:' + r['awarding_agency_name']
        s = a + ':' + (r['awarding_sub_agency_code'] or 'name:' + r['awarding_sub_agency_name'])
        name = r['recipient_name'].strip() or 'Unreported recipient'
        uei = r['recipient_uei'].strip().upper()
        rid = directory.get('uei:' + uei if uei else 'name:' + name.upper())
        require(rid is not None, 'AR recipient not in original snapshot')
        k = (y, q, 'unclassified', a, s)
        amount = base.cents(r['federal_action_obligation'])
        old_ar[k][0] += amount
        old_ar[k][1] += 1
        old_rec[(*k, rid)] += amount
        if new == old:
            continue
        require(len(new) == 1 and new[0] in overlay.VALID_MISSIONS, 'Unexpected mission mapping')
        target = (y, q, new[0], a, s)
        for cell, sign in ((k, -1), (target, 1)):
            delta[cell][0] += sign * amount
            delta[cell][1] += sign
            rec_delta[(*cell, rid)] += sign * amount
        moved[new[0]] += amount
        moved_count[new[0]] += 1
        moved_awards.add(r['contract_award_unique_key'])
    # Require exact agreement of the complete original AR aggregate cube.
    observed_ar = {k: tuple(v) for k, v in old_ar.items()}
    expected_ar = {k: v for k, v in agencies.items() if k[2] == 'unclassified'}
    require(observed_ar == expected_ar, 'AR quarterly agency/subagency dollars or counts differ from V2')
    require({k: v for k, v in old_rec.items() if v} ==
            {k: v for k, v in recipients.items() if k[2] == 'unclassified'},
            'AR recipient-level obligations differ from V2')
    require(sum(v[0] for v in delta.values()) == 0 and sum(v[1] for v in delta.values()) == 0
            and sum(rec_delta.values()) == 0, 'Classification deltas do not conserve totals')
    # Verify every change is balanced by dimensions, not just the grand total.
    balance = defaultdict(lambda: [0, 0]); rec_balance = Counter()
    for k, (cents, count) in delta.items():
        dim = k[:2] + k[3:]; balance[dim][0] += cents; balance[dim][1] += count
    for k, cents in rec_delta.items(): rec_balance[k[:2] + k[3:]] += cents
    require(all(v == [0, 0] for v in balance.values()) and all(v == 0 for v in rec_balance.values()),
            'Classification deltas do not balance by agency/quarter/recipient')
    updated = deepcopy(snapshot)
    new_agencies = dict(agencies); new_recipients = dict(recipients)
    for k, (amount, count) in delta.items():
        require(k[2] != 'all', 'Attempted change to all-spending rows')
        old_amount, old_count = new_agencies.get(k, (0, 0))
        result = old_amount + amount, old_count + count
        require(result[1] >= 0 and (result[1] or not result[0]), 'Invalid resulting agency cell')
        if result[1]: new_agencies[k] = result
        else: new_agencies.pop(k, None)
    for k, amount in rec_delta.items():
        require(k[2] != 'all', 'Attempted change to all-spending recipient rows')
        value = new_recipients.get(k, 0) + amount
        if value: new_recipients[k] = value
        else: new_recipients.pop(k, None)
    # Validate each resulting recipient sum against its agency cell.
    rec_sums = Counter()
    for k, value in new_recipients.items(): rec_sums[k[:5]] += value
    require(all(rec_sums[k] == v[0] for k, v in new_agencies.items()) and
            all(k in new_agencies for k in rec_sums), 'Resulting recipient/agency totals disagree')
    require({k:v for k,v in new_agencies.items() if k[2]=='all'} ==
            {k:v for k,v in agencies.items() if k[2]=='all'}, 'All-spending data changed')
    require({k:v for k,v in new_recipients.items() if k[2]=='all'} ==
            {k:v for k,v in recipients.items() if k[2]=='all'}, 'All-spending recipients changed')
    all_cents = sum(v[0] for k,v in new_agencies.items() if k[2]=='all')
    all_count = sum(v[1] for k,v in new_agencies.items() if k[2]=='all')
    require(all_cents == snapshot['validation']['all_net_obligation_cents'] and
            all_count == snapshot['validation']['included_transactions'], 'Original all-spending reconciliation failed')
    updated['rows'] = [[*k, *v] for k, v in sorted(new_agencies.items())]
    updated['recipient_rows'] = [[*k, v] for k, v in sorted(new_recipients.items())]
    updated['taxonomy_version'] = overlay.VERSION
    updated['classification_applied_at'] = datetime.now(timezone.utc).isoformat()
    # Keep the original generated_at: this is a reclassification, not a fresh all-source retrieval.
    for i in updated['indicators']:
        i['groups'].extend(overlay.program_groups(i['id']))
    updated['validation']['reviewed_award_mappings'] = len(moved_awards)
    report = {
        'method':'Exact AR cube reconciliation against committed V2 snapshot',
        'source_refresh_performed':False, 'full_17_source_retrieval_performed':False,
        'snapshot_reconciliation_passed':True, 'classification_version':overlay.VERSION,
        'original_snapshot_generated_at':snapshot['generated_at'], 'start_fy':start, 'end_fy':end,
        'matched_ar_source_transactions':len(raw), 'matched_ar_agency_cells':len(expected_ar),
        'matched_ar_recipient_cells':len([k for k in recipients if k[2]=='unclassified']),
        'all_obligation_cents':all_cents, 'all_transactions':all_count,
        'original_unclassified_cents':sum(v[0] for v in expected_ar.values()),
        'remaining_unclassified_cents':sum(v[0] for k,v in new_agencies.items() if k[2]=='unclassified'),
        'original_unclassified_transactions':sum(v[1] for v in expected_ar.values()),
        'remaining_unclassified_transactions':sum(v[1] for k,v in new_agencies.items() if k[2]=='unclassified'),
        'reclassified_cents_by_mission':dict(moved), 'reclassified_transactions_by_mission':dict(moved_count),
        'reclassified_awards':len(moved_awards), 'scope_exclusions_applied':0,
    }
    require(report['original_unclassified_cents']-report['remaining_unclassified_cents']==sum(moved.values()),'Unclassified dollar delta mismatch')
    require(report['original_unclassified_transactions']-report['remaining_unclassified_transactions']==sum(moved_count.values()),'Unclassified count delta mismatch')
    return updated, report


def main():
    snapshot_path = HERE / 'snapshot.js'
    original_bytes = snapshot_path.read_bytes()
    text = original_bytes.decode('utf-8').strip()
    prefix = 'window.SPACEHEADLINES_MARKET_SNAPSHOT = '
    require(text.startswith(prefix) and text.endswith(';'), 'Unexpected V2 snapshot format')
    snapshot = json.loads(text[len(prefix):-1])
    require(snapshot['taxonomy_version']=='2.0.0' and not snapshot['preview_only'], 'Do not run on edited or preview snapshots')
    cache = Path('.market-audit-cache'); out = Path('market-classification-audit')
    cache.mkdir(exist_ok=True); out.mkdir(exist_ok=True)
    source = base.fetch_source('space-rd-psc', {'psc_codes':['AR']},
                               f"{snapshot['start_fy']-1}-10-01",f"{snapshot['end_fy']}-09-30",cache)
    updated, report = reconcile(snapshot, base.get_records(source))
    individual = audit_v3.analyze_ar(source, out)
    require(individual['reclassified_cents_by_mission'] == report['reclassified_cents_by_mission'], 'Award audit differs from snapshot reconciliation')
    require(individual['reclassified_transactions_by_mission'] == report['reclassified_transactions_by_mission'], 'Award-level count reconciliation failed')
    report['original_snapshot_sha256'] = hashlib.sha256(original_bytes).hexdigest()
    require(snapshot_path.read_bytes() == original_bytes, 'Production snapshot changed during audit')
    (out/'preview-snapshot.js').write_text(prefix+json.dumps(updated,ensure_ascii=True,separators=(',',':'))+';\n',encoding='utf-8')
    (out/'validation-report.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,indent=2));print('SNAPSHOT RECONCILIATION PASSED — no production files or D1 records modified.')

if __name__ == '__main__': main()
