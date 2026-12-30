"""FADe AM-02 v0.1. Read-only alert inventory, independent of Django."""
from collections import Counter, defaultdict
from datetime import datetime
import json
from sqlalchemy import text, bindparam

VERSION = '0.1'
TAXONOMY_VERSION = '1'
RULES = (
    ('RH-C01', 'Identity request without authentication acceptance', 'Disconnected after Identity Request without Auth Accept'),
    ('RH-C02', 'Identity requested after authentication request', 'Identity requested after auth request'),
    ('RH-C03', 'Cell-suggested null ciphering', 'Cell suggested use of null cipher'),
    ('RH-C04', 'NAS null ciphering', 'NAS Security mode command requested null cipher'),
    ('RH-C05', 'Legacy cell reselection priority', 'LTE cell advertised a legacy'),
    ('RH-C06', '2G downgrade', 'Detected 2G downgrade'),
)
DIAGNOSTICS = (
    ('DIAG-01', 'Diagnostic: EMM Attach Reject (NoSuitableCellsInTrackingArea)'),
    ('DIAG-02', 'Diagnostic: EMM Identity Request (IMEI)'),
    ('DIAG-03', 'Diagnostic: EMM Tracking Area Update Reject (TrackingAreaNotAllowed)'),
)
TEMPORAL = ('Pre-cutoff - both sources', 'Pre-cutoff - one source', 'Post-cutoff - both sources', 'Post-cutoff - one source', 'Temporal eligibility uncertain', 'Conflicting cutoff evidence', 'Before start - both sources', 'Before start - one source', 'Conflicting period evidence')

def _date(value):
    if value is None: return None
    if not isinstance(value, datetime):
        try: value = datetime.fromisoformat(str(value))
        except (ValueError, TypeError): return None
    if value.tzinfo is not None:
        raise ValueError('Use timezone-naive timestamps in the same documented database time basis')
    return value


def _window(start, end, plausible_start, plausible_end):
    values = tuple(_date(v) for v in (start, end, plausible_start, plausible_end))
    if any(v is None for v in values): raise ValueError('All four period boundaries are required')
    a,b,p,q = values
    if not p <= a < b <= q: raise ValueError('Require plausible_start <= start < end <= plausible_end')
    return values


def temporal_status(qmdl, gps, *, start, end, plausible_start, plausible_end):
    """Half-open intervals; preserve unknown and conflicting evidence."""
    a,b,p,q = _window(start,end,plausible_start,plausible_end)
    def source(v):
        v = _date(v)
        if v is None or not p <= v < q: return None
        return 'Before start' if v < a else 'Post-cutoff' if v >= b else 'Pre-cutoff'
    x,y = source(qmdl),source(gps)
    if x is None and y is None: return 'Temporal eligibility uncertain'
    if x is not None and y is not None and x != y:
        return 'Conflicting cutoff evidence' if {x,y} == {'Pre-cutoff','Post-cutoff'} else 'Conflicting period evidence'
    return (x or y) + (' - both sources' if x is not None and y is not None else ' - one source')


def _scope(sensor_ids, sensor_countries):
    if sensor_ids is None: raise ValueError('Explicit nonempty sensor_ids required; no implicit all-sensor scan')
    ids = list(sensor_ids)
    if not ids or any(type(i) is not int or i <= 0 for i in ids): raise ValueError('Positive integer sensor IDs required')
    ids = sorted(set(ids))
    if any(i not in sensor_countries or not isinstance(sensor_countries[i],str) or not sensor_countries[i].strip() for i in ids):
        raise ValueError('Provide a country/deployment label for every selected sensor')
    return ids


def _payload(value):
    if isinstance(value, (str, bytes, bytearray)):
        try: value = json.loads(value)
        except (ValueError, UnicodeError): return None
    return value if isinstance(value,dict) and isinstance(value.get('events'),list) else None


def classify_event(message, event_type, rules=RULES):
    """Prefix classification, never infer category from slot position."""
    msg = message if isinstance(message,str) else ''
    msg = msg.strip().casefold()
    if event_type == 'Informational':
        for code,prefix in DIAGNOSTICS:
            if msg.startswith(prefix.casefold()): return 'diagnostic',code,prefix
        return 'diagnostic','UNKNOWN-DIAGNOSTIC','Unrecognized informational event'
    if event_type in ('High','Low'):
        for code,label,prefix in rules:
            if msg.startswith(prefix.casefold()): return 'detection',code,label
        return 'detection','UNKNOWN','Unrecognized detection'
    return 'unknown','UNKNOWN-TYPE','Unrecognized event type'


def _group(rows, keys, *, event=False):
    groups = defaultdict(list)
    for r in rows: groups[tuple(r[k] for k in keys)].append(r)
    out=[]
    for key, group in sorted(groups.items()):
        row=dict(zip(keys,key)); row.update(alert_records=len({r['alert_id'] for r in group}), affected_sessions=len({(r['sensor_id'],r['session_id']) for r in group}), affected_sensors=len({r['sensor_id'] for r in group}))
        if event: row.update(event_objects=len(group), roaming_warnings=sum(r['roaming_warning'] for r in group))
        out.append(row)
    return out


def analyze_rows(alert_rows, log_counts, *, sensor_ids, sensor_countries, start, end, plausible_start, plausible_end, rules=RULES, taxonomy_version=TAXONOMY_VERSION):
    """Pure analytical core. Input rows use the SQL aliases below. No database or plotting calls."""
    ids = _scope(sensor_ids,sensor_countries)
    window = dict(zip(('start','end','plausible_start','plausible_end'),_window(start,end,plausible_start,plausible_end)))
    rules = tuple(rules)
    if not rules or len({r[0] for r in rules}) != len(rules) or any(len(r)!=3 or not all(isinstance(s,str) and s.strip() for s in r) for r in rules): raise ValueError('Invalid taxonomy rules')
    alerts=[]; events=[]; issues=[]; seen=set(); slots=Counter()
    for r in alert_rows:
        aid=r['alert_id']; sid=r['sensor_id']
        if sid not in ids or aid in seen: raise ValueError('Out-of-scope sensor or duplicate alert ID')
        seen.add(aid)
        status=temporal_status(r['qmdl_timestamp'],r['gps_timestamp'],**window)
        base=dict(alert_id=aid,sensor_id=sid,session_id=r['session_id'],country=sensor_countries[sid],severity=str(r['severity']),temporal_status=status)
        alerts.append(base)
        payload=_payload(r['raw_payload'])
        if payload is None:
            issues.append(dict(alert_id=aid,issue='invalid_payload')); continue
        count=0
        for slot,item in enumerate(payload['events']):
            slots['total']+=1
            if item is None: slots['empty']+=1; continue
            if not isinstance(item,dict):
                slots['invalid']+=1; issues.append(dict(alert_id=aid,event_slot=slot,issue='invalid_event_slot')); continue
            count+=1; slots['populated']+=1
            kind,code,label=classify_event(item.get('message'),item.get('event_type'),rules)
            message=item.get('message'); message=message if isinstance(message,str) else ''
            event=dict(base,event_slot=slot,event_type=str(item.get('event_type')),kind=kind,category_id=code,category=label,roaming_warning='false positive roaming issue' in message.casefold())
            events.append(event)
            if code.startswith('UNKNOWN'): issues.append(dict(alert_id=aid,event_slot=slot,issue=code))
        if not count: issues.append(dict(alert_id=aid,issue='no_event_objects'))
    detections=[e for e in events if e['kind']=='detection']; diagnostics=[e for e in events if e['kind']=='diagnostic']; unknown=[e for e in events if e['kind']=='unknown']
    counts={r['sensor_id']:r for r in log_counts}
    sensor_summary=[]
    for sid in ids:
        rows=[r for r in alerts if r['sensor_id']==sid]; c=counts.get(sid,{})
        n=int(c.get('total_log_entries',0)); s=int(c.get('sessions_with_logs',0)); a=len(rows); affected=len({r['session_id'] for r in rows})
        expected=int(c.get('alert_entries',0)); expected_sessions=int(c.get('sessions_with_alerts',0))
        if a!=expected or affected!=expected_sessions: issues.append(dict(sensor_id=sid,issue='aggregate_alert_mismatch'))
        sensor_summary.append(dict(sensor_id=sid,country=sensor_countries[sid],total_log_entries=n,sessions_with_logs=s,alert_entries=a,sessions_with_alerts=affected,alert_entry_pct=100*a/n if n else None,sessions_with_alerts_pct=100*affected/s if s else None))
    fields=('total_log_entries','sessions_with_logs','alert_entries','sessions_with_alerts')
    country_summary=[]
    for country in sorted({r['country'] for r in sensor_summary}):
        rows=[r for r in sensor_summary if r['country']==country]; c={k:sum(r[k] for r in rows) for k in fields}
        country_summary.append(dict(country=country,**c,alert_entry_pct=100*c['alert_entries']/c['total_log_entries'] if c['total_log_entries'] else None,sessions_with_alerts_pct=100*c['sessions_with_alerts']/c['sessions_with_logs'] if c['sessions_with_logs'] else None))
    summary={k:sum(r[k] for r in sensor_summary) for k in fields}
    summary.update(event_objects=len(events), detection_events=len(detections),diagnostic_events=len(diagnostics),unknown_type_events=len(unknown),unclassified_events=sum(e['category_id'].startswith('UNKNOWN') for e in events),roaming_warnings=sum(e['roaming_warning'] for e in detections),event_slots=slots['total'],empty_slots=slots['empty'],populated_slots=slots['populated'],invalid_slots=slots['invalid'],issues=len(issues),alert_count_reconciled=not any(i['issue']=='aggregate_alert_mismatch' for i in issues),event_count_reconciled=len(events)==slots['populated']==len(detections)+len(diagnostics)+len(unknown))
    summary['alert_temporal_counts']=dict(sorted(Counter(r['temporal_status'] for r in alerts).items()))
    summary['detection_temporal_counts']=dict(sorted(Counter(r['temporal_status'] for r in detections).items()))
    summary['detection_category_counts']=dict(sorted(Counter(r['category_id'] for r in detections).items()))
    summary['diagnostic_category_counts']=dict(sorted(Counter(r['category_id'] for r in diagnostics).items()))
    summary['alert_severity_counts']=dict(sorted(Counter(r['severity'] for r in alerts).items()))
    summary['event_type_counts']=dict(sorted(Counter(r['event_type'] for r in events).items()))
    summary['country_detection_counts']={c:{k:sum(e['country']==c and e['category_id']==k for e in detections) for k in sorted({e['category_id'] for e in detections})} for c in sorted({sensor_countries[i] for i in ids})}
    return dict(module_version=VERSION,taxonomy_version=taxonomy_version,scope=dict(sensor_ids=ids,sensor_countries={i:sensor_countries[i] for i in ids},**{k:v.isoformat() for k,v in window.items()}),summary=summary,sensor_summary=sensor_summary,country_summary=country_summary,alert_severity_summary=_group(alerts,['country','sensor_id','severity']),event_category_summary=_group(events,['kind','category_id','category','event_type'],event=True),country_detection_summary=_group(detections,['country','category_id','category','temporal_status'],event=True),sensor_detection_summary=_group(detections,['country','sensor_id','category_id','category','temporal_status'],event=True),diagnostic_summary=_group(diagnostics,['country','sensor_id','category_id'],event=True),alerts=alerts,events=events,issues=issues)


def assess_alerts(engine, *, sensor_ids, sensor_countries, start, end, plausible_start, plausible_end, rules=RULES, taxonomy_version=TAXONOMY_VERSION, batch_size=1000):
    ids=_scope(sensor_ids,sensor_countries)
    _window(start,end,plausible_start,plausible_end)
    if type(batch_size) is not int or batch_size<1: raise ValueError('Positive batch_size required')
    def query(sql): return text(sql).bindparams(bindparam('ids',expanding=True))
    params={'ids':ids}
    with engine.connect() as conn:
        with conn.begin():
            known=set(conn.execute(query('SELECT id FROM sensors_sensor WHERE id IN :ids'),params).scalars())
            if known!=set(ids): raise ValueError('Unknown sensor IDs: '+str(sorted(set(ids)-known)))
            counts=conn.execute(query('''SELECT sensor_id, COUNT(*) AS total_log_entries,
                SUM(CASE WHEN is_alert=1 THEN 1 ELSE 0 END) AS alert_entries,
                COUNT(DISTINCT session_id) AS sessions_with_logs,
                COUNT(DISTINCT CASE WHEN is_alert=1 THEN session_id END) AS sessions_with_alerts
                FROM captures_rayhunterlogentry WHERE sensor_id IN :ids GROUP BY sensor_id'''),params).mappings().all()
            result=conn.execution_options(stream_results=True).execute(query('''SELECT id AS alert_id, sensor_id, session_id, severity, qmdl_timestamp, gps_timestamp, raw_payload
                FROM captures_rayhunterlogentry WHERE sensor_id IN :ids AND is_alert=1'''),params)
            try:
                rows=(row for batch in result.mappings().partitions(batch_size) for row in batch)
                return analyze_rows(rows,counts,sensor_ids=ids,sensor_countries=sensor_countries,start=start,end=end,plausible_start=plausible_start,plausible_end=plausible_end,rules=rules,taxonomy_version=taxonomy_version)
            finally: result.close()


def validate_reference(result, reference):
    """Compare supplied reference summary keys only; never use benchmarks in production logic."""
    return {k:dict(expected=v,actual=result['summary'].get(k),matches=result['summary'].get(k)==v) for k,v in reference['summary'].items()}
