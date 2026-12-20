"""USAspending transaction downloads, auditable mission search rules, and deduplicated static snapshot."""
from __future__ import annotations
import argparse
from collections import defaultdict, Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import io
import json
import os
from pathlib import Path
import random
import re
import time
import threading
import urllib.error
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
DOWNLOADS = "https://api.usaspending.gov/api/v2/download/search/"
COLUMNS = ["contract_transaction_unique_key","contract_award_unique_key","federal_action_obligation","action_date",
           "awarding_agency_code","awarding_agency_name","awarding_sub_agency_code","awarding_sub_agency_name",
           "recipient_uei","recipient_name","transaction_description","prime_award_base_transaction_description",
           "last_modified_date","naics_code","product_or_service_code"]
TAXONOMY = [
    ("sda", "Space Domain Awareness", [
        ("Mission terminology", ["space domain awareness","space situational awareness","space situation awareness","space surveillance","space surveillance network","space traffic management","space traffic coordination"]),
        ("Orbital tracking & safety", ["space object tracking","orbital debris tracking","conjunction assessment","satellite collision avoidance","resident space objects"]),
        ("Public programs & sensors", ["deep space advanced radar","space fence","geosynchronous space situational awareness","space based space surveillance","geosynchronous space surveillance","traffic coordination system for space"]),
    ]),
    ("satcom", "Satellite Communications", [
        ("Communications services", ["satellite communications","satellite communication","satellite telecommunications","satellite broadband","commercial satellite communications"]),
        ("Links & terminals", ["satellite communications terminal","satellite ground terminal","satellite communications gateway","optical satellite communications","laser satellite communications"]),
        ("Public programs", ["advanced extremely high frequency","wideband global satcom","mobile user objective system","protected tactical satcom","protected tactical waveform","evolved strategic satcom"]),
    ]),
    ("missile-warning-tracking", "Missile Warning & Tracking", [
        ("Space-based warning & tracking", ["space based missile warning","space based missile tracking","satellite missile warning","overhead persistent infrared","missile warning satellite","missile tracking satellite"]),
        ("Public programs", ["space based infrared system","next generation overhead persistent infrared","proliferated warfighter space architecture tracking layer","hypersonic and ballistic tracking space sensor"]),
    ]),
    ("pnt", "Positioning, Navigation & Timing", [
        ("PNT mission", ["positioning navigation and timing","positioning navigation timing","satellite navigation","resilient pnt","alternative pnt","navigation warfare","global positioning system"]),
        ("Public GPS programs", ["gps iii","gps iiif","gps operational control segment","military gps user equipment","gps next generation operational control system"]),
    ]),
    ("isr", "Space-based Sensing & Earth Observation", [
        ("Space-based sensing", ["space based sensing","space based reconnaissance","space based intelligence","satellite imagery","satellite imaging","commercial satellite imagery"]),
        ("Civil observation", ["earth observation","earth observing satellite","remote sensing satellite","weather satellite","ocean observation satellite"]),
        ("Public programs", ["landsat","geostationary operational environmental satellite","joint polar satellite system","polar operational environmental satellite"]),
    ]),
    ("space-access", "Space Access", [
        ("Launch & access", ["space launch","space launch vehicle","launch vehicle","responsive space launch","space launch services","space transportation","rocket launch"]),
        ("Public programs", ["national security space launch","space launch system","commercial crew program","commercial resupply services","tactically responsive space"]),
        ("Supporting infrastructure", ["launch range control","space launch range","spaceport infrastructure"]),
    ]),
    ("space-mobility-logistics", "Space Mobility & Logistics", [
        ("Orbital movement & servicing", ["space mobility and logistics","space mobility logistics","in space servicing","on orbit servicing","on-orbit servicing","spacecraft servicing","satellite servicing","orbital transfer vehicle","space tug"]),
        ("Refueling & resilience", ["orbital refueling","spacecraft refueling","satellite refueling","orbital debris removal","active debris removal","rendezvous and proximity operations"]),
        ("Public programs", ["on orbit servicing assembly and manufacturing","in space servicing assembly and manufacturing","robotic servicing of geosynchronous satellites"]),
    ]),
    ("space-control-protection", "Space Control & Protection", [
        ("Mission terminology", ["space superiority","space control","space security","space protection","spacecraft protection","satellite protection","space mission assurance"]),
        ("Resilience", ["space asset resilience","spacecraft resilience","satellite resilience","space systems survivability","space system resilience"]),
    ]),
    ("space-c2", "Space Command & Control", [
        ("Mission terminology", ["space command and control","space battle management","space operations command and control","space mission planning","space tasking","space operational planning"]),
        ("Satellite control & planning", ["satellite command and control","spacecraft command and control","space mission management","satellite mission planning","space mission data fusion"]),
    ]),
    ("ground-infrastructure", "Ground Infrastructure & Operations", [
        ("Satellite ground infrastructure", ["satellite ground segment","spacecraft ground segment","satellite ground station","spacecraft ground station","satellite control network","space ground systems"]),
        ("Operations & public programs", ["satellite operations center","space operations center","spacecraft mission operations","deep space network","space network ground segment","spacecraft telemetry tracking and command"]),
    ]),
    ("space-systems-manufacturing", "Space Systems & Manufacturing", [
        ("Spacecraft development", ["spacecraft development","spacecraft manufacturing","satellite manufacturing","space systems engineering","satellite system development","spacecraft systems"]),
        ("Platforms & subsystems", ["satellite bus","spacecraft bus","satellite payload","spacecraft payload","satellite integration","spacecraft integration","space qualified components","spacecraft propulsion"]),
    ]),
    ("civil-space-exploration", "Civil Space & Exploration", [
        ("Human spaceflight & exploration", ["human spaceflight","human space flight","space exploration","international space station","lunar exploration","planetary exploration","deep space exploration","space habitat"]),
        ("Public exploration programs", ["artemis program","orion spacecraft","lunar gateway","human landing system","commercial lunar payload services","mars sample return"]),
        ("Space science", ["space telescope","space observatory","planetary science mission","heliophysics mission","astrophysics mission"]),
    ]),
    ("space-cybersecurity", "Space Cybersecurity", [
        ("Space system security", ["space cybersecurity","space cyber security","satellite cybersecurity","satellite cyber security","spacecraft cybersecurity","space system cybersecurity","space systems cybersecurity","satellite network security","space ground system security"]),
    ]),
    ("emerging-technologies", "Enabling & Emerging Technologies", [
        ("In-space technology", ["in space manufacturing","on orbit manufacturing","in space assembly","space based solar power","space nuclear propulsion","space nuclear power","space technology development"]),
        ("Advanced communications & autonomy", ["space quantum communications","satellite quantum communications","spacecraft autonomy","autonomous spacecraft","space robotics","space technology demonstration"]),
    ]),
    ("enterprise-support", "Space Enterprise Support", [
        ("Engineering & integration", ["space systems integration","space program support","space acquisition support","space systems acquisition","space program management","space systems support"]),
        ("Workforce & infrastructure support", ["space operations training","space workforce development","space mission support","space systems test and evaluation","space systems modeling and simulation"]),
    ]),
]

def terms(groups):
    return list(dict.fromkeys(t for _,ts in groups for t in ts))

ALL_TERMS = list(dict.fromkeys(t for _,_,groups in TAXONOMY for t in terms(groups)))
INDICATORS = [("all","All tracked space spending","Market total",{"keywords":ALL_TERMS})] + [
    (i,n,"Mission area",{"keywords":terms(g)}) for i,n,g in TAXONOMY
]

# Code-based discovery is separate from keyword discovery, then deduplicated by transaction ID.
# NAICS 517410 is specifically satellite telecommunications. PSC AR is space R&D, not a mission.
EXTRA_SEARCHES = [("satellite-naics",{"naics_codes":{"require":["517410"]}}),
                  ("space-rd-psc",{"psc_codes":["AR"]})]
import classification_v3 as overlay

TAX_VERSION = overlay.VERSION
STOP=threading.Event()

def request(url,payload=None,timeout=90,binary=False):
    headers={"Accept":"application/zip" if binary else "application/json","User-Agent":"SpaceHeadlines-Market/2.0"}
    if payload is not None: headers["Content-Type"]="application/json"
    for attempt in range(5):
        if STOP.is_set():raise RuntimeError("Collection halted after a source failure")
        req=urllib.request.Request(url,data=json.dumps(payload).encode() if payload is not None else None,headers=headers)
        try:
            with urllib.request.urlopen(req,timeout=timeout) as r:
                return r.read() if binary else json.load(r,parse_float=Decimal)
        except urllib.error.HTTPError as exc:
            body=exc.read().decode(errors="replace")[:500]
            if exc.code not in (429,500,502,503,504) or attempt==4:
                raise RuntimeError(f"HTTP {exc.code}: {body}") from exc
            retry=exc.headers.get("Retry-After","")
            delay=max(float(retry) if retry.isdigit() else 0, min(50,3*2**attempt)+random.random())
        except (urllib.error.URLError,TimeoutError):
            if attempt==4:raise
            delay=min(50,3*2**attempt)+random.random()
        time.sleep(delay)

def fetch_source(name,filters,start,end,cache):
    payload={"filters":{"award_type_codes":["A","B","C","D"],"time_period":[{"start_date":start,"end_date":end,"date_type":"action_date"}],**filters},
             "file_format":"csv","spending_level":["transactions"],"columns":COLUMNS}
    key=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()[:16]
    target=cache/(name+"-"+key+".zip")
    metadata=target.with_suffix(".json")
    if target.exists() and metadata.exists():
        print(f"{name}: cached download",flush=True)
        return name,target,json.loads(metadata.read_text())
    if STOP.is_set():raise RuntimeError("Collection halted after a source failure")
    print(f"{name}: requesting {start} to {end}",flush=True)
    job_path=target.with_suffix(".job.json")
    if job_path.exists() and datetime.fromtimestamp(job_path.stat().st_mtime,timezone.utc).date()==datetime.now(timezone.utc).date():
        job=json.loads(job_path.read_text())
    else:
        job=request(DOWNLOADS,payload)
        job_path.write_text(json.dumps(job,default=str))
    status_url=job["status_url"]
    # URLs are supplied by the US government endpoint, not by site visitors.
    if not status_url.startswith("https://api.usaspending.gov/"):
        raise ValueError("Unexpected download status host")
    for _ in range(180):
        if STOP.is_set():raise RuntimeError("Collection halted after a source failure")
        status=request(status_url)
        if status["status"]=="finished":break
        if status["status"] in ("failed","error","cancelled"):raise RuntimeError(f"{name}: {status}")
        time.sleep(10)
    else:raise TimeoutError(f"{name}: download timed out")
    reported=int(status["total_rows"])
    # Search downloads are capped at 500,000 records. Fail rather than publish a truncated snapshot.
    if reported>=500000:raise RuntimeError(f"{name}: possible download cap; split the date range")
    url=status.get("file_url") or job["file_url"]
    if not url.startswith("https://files.usaspending.gov/"):raise ValueError("Unexpected download host")
    content=request(url,timeout=180,binary=True)
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        if z.testzip() is not None:raise ValueError("Corrupt ZIP")
    temp=target.with_suffix(".tmp");temp.write_bytes(content);os.replace(temp,target)
    metadata.write_text(json.dumps({"reported_rows":reported,"start":start,"end":end,"filters":filters}))
    print(f"{name}: {reported:,} records downloaded ({len(content):,} bytes)",flush=True)
    return name,target,json.loads(metadata.read_text())

def get_records(source):
    name,path,meta=source
    count=0
    with zipfile.ZipFile(path) as z:
        for entry in z.namelist():
            if not entry.lower().endswith(".csv"):continue
            with z.open(entry) as f:
                reader=csv.DictReader(io.TextIOWrapper(f,encoding="utf-8-sig",newline=""))
                if not set(COLUMNS)<=set(reader.fieldnames or []):
                    raise ValueError(f"{name}: missing required fields in {entry}")
                for row in reader:
                    count+=1
                    yield row
    if count!=meta["reported_rows"]:raise ValueError(f"{name}: expected {meta['reported_rows']} CSV rows, got {count}")

def normalize(s):
    # Normalize punctuation, whitespace and casing; do not accept partial tokens.
    return " "+re.sub(r"[^a-z0-9]+"," ",str(s or "").lower()).strip()+" "

RULES={i: [(label,tuple(dict.fromkeys(normalize(t) for t in ts))) for label,ts in groups] for i,_,groups in TAXONOMY}

def categories(row):
    text=normalize(row["transaction_description"])+" | "+normalize(row["prime_award_base_transaction_description"])
    found={i for i,groups in RULES.items() if any(t in text for _,terms_ in groups for t in terms_)}
    if row["naics_code"]=="517410":found.add("satcom")
    # Cross-cutting R&D is only assigned to the unspecified group when no mission rule matches.
    if row["product_or_service_code"].upper().startswith("AR") and not found:found.add("unclassified")
    return overlay.refine_categories(row, sorted(found))
           
def cents(value):
    if value is None or value=="":raise ValueError("Missing obligation amount")
    d=Decimal(value)*100
    if not d.is_finite():raise ValueError("Invalid obligation amount")
    return int(d.quantize(Decimal("1"),rounding=ROUND_HALF_UP))

def fiscal(d):
    return d.year+(d.month>=10),((d.month-10)%12)//3+1

def prepare_snapshot(sources,start_fy,end_fy,preview=False):
    expected_sources={i for i,_,_ in TAXONOMY}|{i for i,_ in EXTRA_SEARCHES}
    if not preview and {r[0] for r in sources}!=expected_sources:raise ValueError("Incomplete source coverage; refusing to publish")
    def matched(r):
        found=categories(r)
        return ([i for i in found if i=="sda"] if preview else found)
    raw={};source_records={};duplicate_rows=0;revisions=0
    start=date(start_fy-1,10,1);end=date(end_fy,9,30)
    for source in sorted(sources):
        source_records.setdefault(source[0],0)               
        for r in get_records(source):
            source_records[source[0]]+=1
            tx=r["contract_transaction_unique_key"]
            if not tx:raise ValueError("Missing unique transaction ID")
            d=date.fromisoformat(r["action_date"])
            if not start<=d<=end:raise ValueError("Transaction outside selected period")
            cents(r["federal_action_obligation"])
            existing=raw.get(tx)
            if existing:
                duplicate_rows+=1
                if existing!=r:
                    # Reports can be corrected between asynchronous data exports.
                    older,newer=sorted((existing,r),key=lambda x:x["last_modified_date"])
                    if older["last_modified_date"]==newer["last_modified_date"]:
                        raise ValueError(f"Conflicting records for {tx}")
                    raw[tx]=newer;revisions+=1
            else:raw[tx]=r
    rows=defaultdict(lambda:[0,0])
    recipient_rows=defaultdict(int)
    agencies={};subagencies={};recipients={};recipient_names={}
    stats=Counter();unique_awards=set()
    for r in raw.values():
        matches=matched(r)
        if not matches:
            stats["excluded_unmatched"]+=1;continue
        stats["included_transactions"]+=1
        if len(matches)>1:stats["multi_mission_transactions"]+=1
        if r["contract_award_unique_key"]:unique_awards.add(r["contract_award_unique_key"])
        y,q=fiscal(date.fromisoformat(r["action_date"]));amount=cents(r["federal_action_obligation"])
        a=r["awarding_agency_code"] or "name:"+r["awarding_agency_name"]
        s=a+":"+(r["awarding_sub_agency_code"] or "name:"+r["awarding_sub_agency_name"])
        agencies[a]=r["awarding_agency_name"] or "Unreported department"
        subagencies[s]={"name":r["awarding_sub_agency_name"] or "Unreported subagency","agency":a}
        uei=r["recipient_uei"].strip().upper()
        name=r["recipient_name"].strip() or "Unreported recipient"
        # Do not infer parent relationships or merge similarly named companies.
        key="uei:"+uei if uei else "name:"+name.upper()
        if key not in recipients:recipients[key]=len(recipients)
        rid=recipients[key]
        if rid not in recipient_names or r["last_modified_date"]>recipient_names[rid][2]:recipient_names[rid]=[name,uei,r["last_modified_date"]]
        for i in ["all",*matches]:
            dim=(y,q,i,a,s)
            rows[dim][0]+=amount;rows[dim][1]+=1
            recipient_rows[(*dim,rid)]+=amount
    if not stats["included_transactions"]:raise ValueError("No qualifying transactions")
    # Exact conservation check: every included transaction contributes to 'all' exactly once.
    expected=sum(cents(r["federal_action_obligation"]) for r in raw.values() if matched(r))
    stored=sum(v[0] for k,v in rows.items() if k[2]=="all")
    if expected!=stored:raise ValueError("All-spending reconciliation failed")
    if sum(v[1] for k,v in rows.items() if k[2]=="all")!=stats["included_transactions"]:raise ValueError("Transaction count reconciliation failed")
    if sum(v for k,v in recipient_rows.items() if k[2]=="all")!=stored:raise ValueError("Recipient reconciliation failed")
    indicators=[{"id":"all","name":"All tracked space spending","kind":"Market total","groups":[]}]
    for i,n,g in TAXONOMY:
        entry={"id":i,"name":n,"kind":"Mission area","groups":[{"name":a,"terms":b} for a,b in g]}
        if i=="satcom":entry["codes"]=["NAICS 517410 — Satellite Telecommunications"]
        entry["groups"].extend(overlay.program_groups(i))
        indicators.append(entry)
    indicators.append({"id":"unclassified","name":"Space R&D · Mission Unclassified","kind":"Unclassified","groups":[],
                       "codes":["PSC AR — Space R&D Services (when no mission keyword matches)"]})
    # Recipient cube: numeric IDs preserve small snapshot size and support exact cross-filtered rankings.
    # Eliminate zero-value rows for the recipient ranking only; agency data retains zero transactions.
    snapshot={"version":2,"taxonomy_version":TAX_VERSION,"generated_at":datetime.now(timezone.utc).isoformat(),
              "source":"USAspending.gov","start_fy":start_fy,"end_fy":end_fy,
              "preview_only":preview,"covered_indicators":["all","sda"] if preview else [i["id"] for i in indicators],
              "indicators":indicators,"agencies":agencies,"subagencies":subagencies,
              "rows":[[*k,*v] for k,v in sorted(rows.items())],
              "recipient_directory":[recipient_names[n][:2] for n in range(len(recipient_names))],
              "recipient_rows":[[*k,v] for k,v in sorted(recipient_rows.items()) if v],
              "coverage":[[y,q,i["id"]] for y in range(start_fy,end_fy+1) for q in range(1,5) for i in indicators if not preview or i["id"] in ("all","sda")],
              "validation":{"source_records":source_records,"candidate_transactions":len(raw),"duplicate_source_rows":duplicate_rows,
                  "source_revisions":revisions,"included_transactions":stats["included_transactions"],"excluded_unmatched":stats["excluded_unmatched"],
                  "multi_mission_transactions":stats["multi_mission_transactions"],"matched_awards":len(unique_awards),
                  "all_net_obligation_cents":stored,"term_count":len(ALL_TERMS)}}
    return snapshot

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start-fy",type=int,default=2022)
    p.add_argument("--end-fy",type=int,default=2026)
    p.add_argument("--workers",type=int,choices=range(1,5),default=2)
    p.add_argument("--cache",type=Path,default=Path(".market-snapshot-cache-v2"))
    p.add_argument("--output",type=Path,default=HERE/"snapshot.js")
    args=p.parse_args()
    today=date.today();last_complete=today.year-(today.month<10)
    if not 2008<=args.start_fy<=args.end_fy<=last_complete:p.error(f"Choose complete fiscal years, 2008–{last_complete}")
    start=str(date(args.start_fy-1,10,1));end=str(date(args.end_fy,9,30))
    args.cache.mkdir(parents=True,exist_ok=True)
    searches=[(i,{"keywords":terms(g)}) for i,_,g in TAXONOMY]+EXTRA_SEARCHES
    sources=[]
    periods=[(str(date(fy-1,10,1)),str(date(min(fy+4,args.end_fy),9,30)))
             for fy in range(args.start_fy,args.end_fy+1,5)]

    jobs=[(i,f,first,last) for first,last in periods for i,f in searches]

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures={pool.submit(fetch_source,i,f,first,last,args.cache):(i,first,last)
                 for i,f,first,last in jobs}
        try:
            for future in as_completed(futures):
                source=future.result()
                expected=futures[future]
                actual=(source[0],source[2]["start"],source[2]["end"])

                if actual!=expected:
                    raise ValueError(f"Unexpected source coverage: {actual} != {expected}")

                sources.append(source)
                print(f"Completed {len(sources)}/{len(jobs)} sources",flush=True)

        except BaseException:
            STOP.set()
            for future in futures:future.cancel()
            raise

    if len(sources)!=len(jobs):
        raise ValueError("Incomplete source coverage; refusing to publish")
    snapshot=prepare_snapshot(sources,args.start_fy,args.end_fy)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    temp=args.output.with_suffix(".tmp")
    serialized=json.dumps(snapshot,ensure_ascii=True,separators=(",",":"))
    if args.output.suffix==".js":serialized="window.SPACEHEADLINES_MARKET_SNAPSHOT = "+serialized+";"
    temp.write_text(serialized+"\n");os.replace(temp,args.output)
    print(json.dumps(snapshot["validation"],indent=2),flush=True)
    print(f"Snapshot complete: {len(snapshot['rows']):,} agency rows; {len(snapshot['recipient_rows']):,} recipient rows; {args.output.stat().st_size:,} bytes",flush=True)
if __name__=="__main__":main()
