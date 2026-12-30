"""FADe AM-03 v0.1: read-only RRC security screening and session comparison.

Only line changed from upstream: the AM-02 import below is relative
(`.alert_analysis`), reusing analytics/modules/alert_analysis.py -- the
same shared AM-02 copy AM-02 itself uses -- instead of vendoring a second
copy, per this package's own README ("In production import a single
shared version of AM-02, with coordinated version/taxonomy changes").
"""
from collections import Counter, defaultdict
from sqlalchemy import text, bindparam
from .alert_analysis import assess_alerts, temporal_status, _scope, _window, VERSION as AM02_VERSION

VERSION = '0.1'
PACKET_TYPE = 'securityModeCommand'


def analyze_rows(groups, packets, am02, *, sensor_ids, sensor_countries, start, end, plausible_start, plausible_end):
    """Pure core: grouped RRC command counts, individual EEA0 rows, AM-02 results.

    Population A = all scoped completed-capture RRC commands.
    Population B = A excluding QMDL timestamps >= end (legacy Week 1 rule).
    Comparison uses A and all scoped RH-C03 events, with separate temporal labels.
    """
    ids = _scope(sensor_ids, sensor_countries)
    window = dict(zip(('start','end','plausible_start','plausible_end'), _window(start,end,plausible_start,plausible_end)))
    scope = dict(sensor_ids=ids, sensor_countries={i:sensor_countries[i] for i in ids}, **{k:v.isoformat() for k,v in window.items()})
    upstream = am02['scope']
    if (am02.get('module_version') != AM02_VERSION or am02.get('taxonomy_version') != '1' or upstream != scope):
        raise ValueError('AM-02 version, taxonomy or scope mismatch; rerun AM-02')
    if not am02['summary']['alert_count_reconciled'] or not am02['summary']['event_count_reconciled']:
        raise ValueError('AM-02 reconciliation failed')
    # Retain algorithm IDs verbatim; do not infer names for unfamiliar values.
    accum = defaultdict(Counter); caps = defaultdict(set); sessions = defaultdict(set)
    algorithms = defaultdict(Counter); counts_by_capture = Counter(); seen_groups = set()
    for r in groups:
        sid,cap,sess = r['sensor_id'],r['capture_id'],r['session_id']
        if sid not in ids or sess is None or cap is None: raise ValueError('Invalid grouped record scope')
        pair = (r['ciphering_algorithm'], r['integrity_prot_algorithm'])
        key = (sid,cap,sess,*pair)
        if key in seen_groups: raise ValueError('Duplicate group')
        seen_groups.add(key)
        a,b = int(r['commands_a']),int(r['commands_b'])
        if not 0 <= b <= a or a < 1: raise ValueError('Invalid population counts')
        for pop,n in [('A',a),('B',b)]:
            if not n: continue
            accum[(sid,pop)]['commands'] += n
            if pair[0] == 0: accum[(sid,pop)]['eea0'] += n
            if pair[0] is None: accum[(sid,pop)]['missing_cipher'] += n
            if pair[1] is None: accum[(sid,pop)]['missing_integrity'] += n
            caps[(sid,pop)].add(cap); sessions[(sid,pop)].add(sess)
            algorithms[(sid,pop)][pair] += n
        if pair[0] == 0: counts_by_capture[(sid,cap,sess)] += a
    sensor_summary=[]; algorithm_distribution=[]
    for sid in ids:
        for pop in ['A','B']:
            c=accum[(sid,pop)]; n=c['commands']; known=n-c['missing_cipher']
            sensor_summary.append(dict(sensor_id=sid,country=sensor_countries[sid],population=pop,commands=n,eea0=c['eea0'],missing_cipher=c['missing_cipher'],missing_integrity=c['missing_integrity'],affected_captures=len(caps[(sid,pop)]),affected_sessions=len(sessions[(sid,pop)]),eea0_pct_known=100*c['eea0']/known if known else None))
            for (cipher,integrity), count in algorithms[(sid,pop)].items():
                algorithm_distribution.append(dict(sensor_id=sid,country=sensor_countries[sid],population=pop,ciphering_algorithm=cipher,integrity_prot_algorithm=integrity,commands=count))
    country_summary=[]
    metrics=('commands','eea0','missing_cipher','missing_integrity','affected_captures','affected_sessions')
    for country in sorted(set(scope['sensor_countries'].values())):
        for pop in ['A','B']:
            subset=[r for r in sensor_summary if r['country']==country and r['population']==pop]
            c={k:sum(r[k] for r in subset) for k in metrics}; known=c['commands']-c['missing_cipher']
            country_summary.append(dict(country=country,population=pop,**c,eea0_pct_known=100*c['eea0']/known if known else None))
    inventory=[]; packet_ids=set(); actual=Counter(); comparison=defaultdict(Counter)
    for r in packets:
        sid,cap,sess,pid=r['sensor_id'],r['capture_id'],r['session_id'],r['packet_id']
        if sid not in ids or pid in packet_ids or sess is None or cap is None or r['ciphering_algorithm']!=0: raise ValueError('Invalid EEA0 packet inventory')
        packet_ids.add(pid); actual[(sid,cap,sess)]+=1
        status=temporal_status(r['qmdl_timestamp'],r['gps_timestamp'],**window)
        inventory.append(dict(packet_id=pid,sensor_id=sid,country=sensor_countries[sid],capture_id=cap,session_id=sess,ciphering_algorithm=0,integrity_prot_algorithm=r['integrity_prot_algorithm'],temporal_status=status))
        comparison[(sid,sess)]['independent_commands']+=1
    rh=[]; seen_events=set()
    for e in am02['events']:
        if e['kind']!='detection' or e['category_id']!='RH-C03': continue
        sid,sess=e['sensor_id'],e['session_id']; key=(e['alert_id'],e['event_slot'])
        if sid not in ids or sess is None or key in seen_events or e['country']!=sensor_countries[sid]: raise ValueError('Invalid AM-02 RH-C03 event')
        seen_events.add(key); rh.append({k:e[k] for k in ('alert_id','event_slot','sensor_id','session_id','country','temporal_status')})
        comparison[(sid,sess)]['rayhunter_detections']+=1
    session_comparison=[]
    for (sid,sess),c in sorted(comparison.items()):
        a,b=c['independent_commands'],c['rayhunter_detections']
        status='Both sources' if a and b else 'Independent only' if a else 'RayHunter only'
        session_comparison.append(dict(sensor_id=sid,country=sensor_countries[sid],session_id=sess,independent_commands=a,rayhunter_detections=b,evidence_status=status,count_difference=b-a))
    discrepancies=[r for r in session_comparison if r['evidence_status']!='Both sources' or r['count_difference']!=0]
    shared=[r for r in session_comparison if r['evidence_status']=='Both sources']
    summary={f'{k}_{pop.lower()}':sum(r[k] for r in sensor_summary if r['population']==pop) for pop in ['A','B'] for k in metrics}
    summary.update(independent_eea0=len(inventory),rayhunter_rh_c03=len(rh),independent_positive_sessions=sum(r['independent_commands']>0 for r in session_comparison),rayhunter_positive_sessions=sum(r['rayhunter_detections']>0 for r in session_comparison),union_positive_sessions=len(session_comparison),shared_sessions=len(shared),shared_equal_counts=sum(r['count_difference']==0 for r in shared),shared_unequal_counts=sum(r['count_difference']!=0 for r in shared),independent_only_sessions=sum(r['evidence_status']=='Independent only' for r in session_comparison),rayhunter_only_sessions=sum(r['evidence_status']=='RayHunter only' for r in session_comparison),discrepant_sessions=len(discrepancies),shared_independent_commands=sum(r['independent_commands'] for r in shared),shared_rayhunter_detections=sum(r['rayhunter_detections'] for r in shared),packet_inventory_reconciled=actual==counts_by_capture,rayhunter_inventory_reconciled=len(rh)==am02['summary']['detection_category_counts'].get('RH-C03',0),packet_temporal_counts=dict(Counter(r['temporal_status'] for r in inventory)),alert_temporal_counts=dict(Counter(r['temporal_status'] for r in rh)))
    summary['discrepancy_counts']={str(r['session_id']):r['count_difference'] for r in discrepancies}
    summary['country_eea0_b']={r['country']:r['eea0'] for r in country_summary if r['population']=='B'}
    summary['session_overlap_pct']=100*len(shared)/len(session_comparison) if session_comparison else None
    summary['shared_count_agreement_pct']=100*summary['shared_equal_counts']/len(shared) if shared else None
    return dict(module_version=VERSION,am02_version=AM02_VERSION,scope=scope,summary=summary,sensor_summary=sensor_summary,country_summary=country_summary,algorithm_distribution=algorithm_distribution,packet_inventory=inventory,rayhunter_inventory=rh,session_comparison=session_comparison,discrepancies=discrepancies,am02_issues=am02['issues'])


def assess_rrc(engine, *, sensor_ids, sensor_countries, start, end, plausible_start, plausible_end, am02_result=None, batch_size=1000):
    ids=_scope(sensor_ids,sensor_countries)
    window=dict(zip(('start','end','plausible_start','plausible_end'),_window(start,end,plausible_start,plausible_end)))
    if type(batch_size) is not int or batch_size<1: raise ValueError('Positive batch_size required')
    # Default reuses AM-02, without duplicating any detection classification.
    if am02_result is None: am02_result=assess_alerts(engine,sensor_ids=ids,sensor_countries=sensor_countries,**window)
    dialect=engine.dialect.name
    if dialect not in ('mysql','sqlite'): raise ValueError('Supported dialects: MySQL and SQLite (tests)')
    exact='BINARY p.packet_type = :packet_type' if dialect=='mysql' else 'p.packet_type COLLATE BINARY = :packet_type'
    where=f'''FROM radio_radiopacket p INNER JOIN radio_radiocapture c ON p.capture_id=c.id
    WHERE p.packet_type=:packet_type AND {exact} AND p.sensor_id IN :ids AND c.status='done' '''
    def query(sql): return text(sql).bindparams(bindparam('ids',expanding=True))
    params=dict(ids=ids,packet_type=PACKET_TYPE,cutoff=window['end'])
    with engine.connect() as conn:
        with conn.begin():
            known=set(conn.execute(query('SELECT id FROM sensors_sensor WHERE id IN :ids'),params).scalars())
            if known!=set(ids): raise ValueError('Unknown sensor IDs: '+str(sorted(set(ids)-known)))
            result=conn.execution_options(stream_results=True).execute(query('''SELECT p.sensor_id,p.capture_id,c.session_id,p.ciphering_algorithm,p.integrity_prot_algorithm,
            COUNT(*) AS commands_a,SUM(CASE WHEN p.qmdl_timestamp IS NULL OR p.qmdl_timestamp < :cutoff THEN 1 ELSE 0 END) AS commands_b '''+where+''' GROUP BY p.sensor_id,p.capture_id,c.session_id,p.ciphering_algorithm,p.integrity_prot_algorithm'''),params)
            try: groups=[dict(r) for batch in result.mappings().partitions(batch_size) for r in batch]
            finally: result.close()
            result=conn.execution_options(stream_results=True).execute(query('''SELECT p.id AS packet_id,p.sensor_id,p.capture_id,c.session_id,p.ciphering_algorithm,p.integrity_prot_algorithm,p.qmdl_timestamp,p.gps_timestamp '''+where+' AND p.ciphering_algorithm=0'),params)
            try: packets=[dict(r) for batch in result.mappings().partitions(batch_size) for r in batch]
            finally: result.close()
    return analyze_rows(groups,packets,am02_result,sensor_ids=ids,sensor_countries=sensor_countries,**window)


def validate_reference(result,reference):
    return {k:dict(expected=v,actual=result['summary'].get(k),matches=result['summary'].get(k)==v) for k,v in reference['summary'].items()}
