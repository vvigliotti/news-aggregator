"""Reviewed award-level classification overlay. Does not change discovery or original matching."""
from pathlib import Path
import json

_RULES = json.loads(Path(__file__).with_name('classification_v3.json').read_text(encoding='utf-8'))
VERSION = _RULES['version']
VALID_MISSIONS = frozenset(('sda','satcom','missile-warning-tracking','pnt','isr','space-access','space-mobility-logistics','space-control-protection','space-c2','ground-infrastructure','space-systems-manufacturing','civil-space-exploration','space-cybersecurity','emerging-technologies','enterprise-support'))
AWARDS = {}
for row in _RULES['reviewed_awards']:
    key = row['award_id']
    if not key or key in AWARDS:
        raise ValueError('Blank or duplicate reviewed award ID')
    if row['status'] == 'proposed_map' and row['mission_id'] not in VALID_MISSIONS:
        raise ValueError(f'Unknown mission ID for {key}')
    if row['status'] not in ('proposed_map','hold','scope_review'):
        raise ValueError(f'Invalid decision for {key}')
    AWARDS[key] = row


def refine_categories(row, existing):
    """Only rescue old unclassified AR transactions. Never override or add to a known mission."""
    if list(existing) != ['unclassified']:
        return existing
    if not str(row.get('product_or_service_code', '')).upper().startswith('AR'):
        return existing
    rule = AWARDS.get(row.get('contract_award_unique_key'))
    if not rule or rule['status'] != 'proposed_map':
        return existing
    if row.get('awarding_agency_name') != rule['agency']:
        return existing
    return [rule['mission_id']]


def program_groups(mission_id):
    """Display actual mapping labels separately from automated keyword search terms."""
    labels = sorted({f"{row['program']} — {row['capability']}" for row in AWARDS.values()
                     if row['status'] == 'proposed_map' and row['mission_id'] == mission_id})
    if not labels:
        return []
    return [{'name':'Reviewed award mappings (named programs; not keyword rules)', 'terms':labels}]
