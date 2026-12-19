"""FADe AM-01 v0.1. Database-level integrity; no writes or raw-file access."""
from datetime import datetime, timezone
from sqlalchemy import text, bindparam

VERSION = '0.1.0'

def _exp(sql, name):
    return text(sql).bindparams(bindparam(name, expanding=True))

SENSORS = _exp('SELECT id FROM sensors_sensor WHERE id IN :ids', 'ids')
SESSIONS = _exp('''SELECT s.id AS session_id, s.sensor_id, s.qmdl_file_id,
 c.id AS capture_id, c.status, c.packet_count AS reported_packets
 FROM captures_monitoringsession s
 LEFT JOIN radio_radiocapture c ON c.session_id = s.id
 WHERE s.sensor_id IN :ids ORDER BY s.id''', 'ids')
PACKETS = _exp('''SELECT capture_id, COUNT(*) AS stored_packets,
 COUNT(sensor_id) AS nonnull_sensor_packets,
 MIN(sensor_id) AS min_sensor_id, MAX(sensor_id) AS max_sensor_id
 FROM radio_radiopacket WHERE capture_id IN :ids GROUP BY capture_id''', 'ids')

def _rows(conn, query, ids):
    return [dict(r) for r in conn.execute(query, {'ids': ids}).mappings()]

def _scope(sensor_ids, batch_size):
    ids = list(sensor_ids)
    if not ids or any(type(i) is not int or i <= 0 for i in ids):
        raise ValueError('sensor_ids must contain positive Python integers')
    if type(batch_size) is not int or not 1 <= batch_size <= 500:
        raise ValueError('batch_size must be an integer from 1 to 500')
    return sorted(set(ids))

def assess_session_completeness(conn, sensor_ids):
    known = {r['id'] for r in _rows(conn, SENSORS, sensor_ids)}
    if known != set(sensor_ids):
        raise ValueError(f'Unknown sensor IDs: {sorted(set(sensor_ids)-known)}')
    sessions = _rows(conn, SESSIONS, sensor_ids)
    if len({r['session_id'] for r in sessions}) != len(sessions):
        raise ValueError('Multiple captures per session; schema assumption violated')
    return sessions

def assess_capture_integrity(conn, sessions, batch_size=50):
    """Audit completed captures only, including metadata-reported empty captures."""
    captures = [dict(r) for r in sessions if r['capture_id'] is not None and r['status'] == 'done']
    ids = [r['capture_id'] for r in captures]
    if len(ids) != len(set(ids)):
        raise ValueError('Duplicate capture IDs')
    for i in range(0, len(ids), batch_size):
        batch = ids[i:i+batch_size]
        grouped = {r['capture_id']: r for r in _rows(conn, PACKETS, batch)}
        if not set(grouped).issubset(batch):
            raise ValueError('Unexpected packet capture IDs')
        for r in captures[i:i+batch_size]:
            p = grouped.get(r['capture_id'], {})
            r.update(stored_packets=int(p.get('stored_packets', 0)),
                     nonnull_sensor_packets=int(p.get('nonnull_sensor_packets', 0)),
                     min_sensor_id=p.get('min_sensor_id'), max_sensor_id=p.get('max_sensor_id'))
            reported = r['reported_packets']
            r['packet_difference'] = None if reported is None else r['stored_packets'] - int(reported)
            r['packet_count_matches'] = None if reported is None else r['packet_difference'] == 0
    return captures

def assess_sensor_integrity(captures):
    """Return copies with sensor consistency; empty captures are not assessable."""
    result = []
    for original in captures:
        r = dict(original)
        n = r['stored_packets']
        r['sensor_consistent'] = None if not n else (
            n == r['nonnull_sensor_packets'] and
            r['min_sensor_id'] == r['max_sensor_id'] == r['sensor_id'])
        result.append(r)
    return result

def generate_integrity_summary(sessions, captures):
    n = len(sessions)
    missing = [r for r in sessions if r['capture_id'] is None]
    linked = n - len(missing)
    completed = len(captures)
    known = [r for r in captures if r['reported_packets'] is not None]
    matches = sum(r['packet_count_matches'] is True for r in captures)
    nonempty = sum(r['stored_packets'] > 0 for r in captures)
    return dict(monitoring_sessions=n, linked_captures=linked,
        missing_captures=len(missing), missing_captures_without_qmdl=sum(r['qmdl_file_id'] is None for r in missing),
        completed_captures=completed,
        failed_captures=sum(r['capture_id'] is not None and r['status']=='error' for r in sessions),
        other_status_captures=linked-completed-sum(r['capture_id'] is not None and r['status']=='error' for r in sessions),
        empty_captures=completed-nonempty, nonempty_captures=nonempty,
        reported_packets_known_sum=sum(int(r['reported_packets']) for r in known),
        stored_packets=sum(r['stored_packets'] for r in captures),
        matching_captures=matches, packet_count_mismatches=len(known)-matches,
        missing_reported_counts=completed-len(known),
        net_packet_difference_known=sum(r['packet_difference'] for r in known),
        absolute_packet_difference_known=sum(abs(r['packet_difference']) for r in known),
        sensor_consistency_assessed=nonempty,
        sensor_relationship_inconsistencies=sum(r['sensor_consistent'] is False for r in captures),
        capture_coverage_pct=round(100*linked/n, 6) if n else None,
        packet_reconciliation_pct=round(100*matches/completed, 6) if completed else None)

def assess_dataset_integrity(engine, sensor_ids, batch_size=50):
    """Run SELECT-only audit in one transaction. MySQL requires InnoDB for snapshot consistency."""
    ids = _scope(sensor_ids, batch_size)
    started = datetime.now(timezone.utc).isoformat()
    with engine.connect() as conn:
        mysql = conn.dialect.name == 'mysql'
        if mysql:
            conn = conn.execution_options(isolation_level='REPEATABLE READ')
        with conn.begin():
            sessions = assess_session_completeness(conn, ids)
            captures = assess_sensor_integrity(assess_capture_integrity(conn, sessions, batch_size))
    summary = generate_integrity_summary(sessions, captures)
    by_sensor = []
    for sid in ids:
        by_sensor.append(dict(sensor_id=sid, **generate_integrity_summary(
            [r for r in sessions if r['sensor_id']==sid], [r for r in captures if r['sensor_id']==sid])))
    issues = []
    for r in sessions:
        if r['capture_id'] is None or r['status'] != 'done':
            issues.append(dict(r, issue='missing_capture' if r['capture_id'] is None else 'capture_not_completed'))
    for r in captures:
        for flag, condition in [('empty_capture',r['stored_packets']==0),
                                ('missing_reported_count',r['packet_count_matches'] is None),
                                ('packet_count_mismatch',r['packet_count_matches'] is False),
                                ('sensor_mismatch',r['sensor_consistent'] is False)]:
            if condition: issues.append(dict(r, issue=flag))
    return dict(module_version=VERSION, sensor_ids=ids, batch_size=batch_size,
                started_at_utc=started, finished_at_utc=datetime.now(timezone.utc).isoformat(),
                snapshot_mode='mysql_repeatable_read' if mysql else 'dialect_default',
                summary=summary, by_sensor=by_sensor, issues=issues, capture_audit=captures)

def validate_reference(result, reference):
    if result['sensor_ids'] != reference['sensor_ids']:
        raise ValueError('Reference scope differs from assessment scope')
    return {k: {'expected': v, 'actual': result['summary'][k], 'matches': result['summary'][k]==v}
            for k,v in reference['summary'].items()}
