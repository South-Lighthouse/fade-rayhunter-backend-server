"""FADe AM-04 v0.1.1: NAS security and rejection analysis.

Only change from upstream: ALERT_SQL below drops the `log_entry` column
from its SELECT list. extract_rh_c04() never reads log_entry (only
raw_payload), and this project's fade_analytics account deliberately
excludes log_entry (raw message text) from its grant on
captures_rayhunterlogentry -- the same privacy exclusion AM-02's own
README established and this project's docs/analytics_setup.md documents.
Selecting it here would just fail with a privilege error for no benefit.
"""
import json
import re
import numpy as np
import pandas as pd

__version__ = "0.1.1"

ALERT_SQL = """
    SELECT
        id AS alert_id,
        sensor_id,
        session_id,
        line_number,
        severity,
        qmdl_timestamp,
        gps_timestamp,
        raw_payload
    FROM captures_rayhunterlogentry
    WHERE sensor_id IN :sensor_ids
      AND is_alert = 1
    ORDER BY sensor_id, session_id, line_number
"""

ALGORITHM_SQL = """
    SELECT
        sensor_id,
        JSON_EXTRACT(
            raw_fields, '$."nas.emm_toc"'
        ) AS nas_cipher_algorithm,
        JSON_EXTRACT(
            raw_fields, '$."nas.emm_toi"'
        ) AS nas_integrity_algorithm,
        COUNT(*) AS packet_count,
        COUNT(DISTINCT capture_id) AS affected_captures
    FROM radio_radiopacket
    WHERE packet_type = :packet_type
      AND BINARY packet_type = :packet_type
      AND sensor_id IN :sensor_ids
    GROUP BY
        sensor_id,
        nas_cipher_algorithm,
        nas_integrity_algorithm
    ORDER BY sensor_id, packet_count DESC
"""

EEA0_SQL = """
    SELECT
        p.id AS packet_id,
        p.sensor_id,
        p.capture_id,
        c.session_id,
        c.status AS capture_status,
        p.qmdl_timestamp,
        p.gps_timestamp,
        JSON_UNQUOTE(
            JSON_EXTRACT(
                p.raw_fields, '$."nas.emm_toc"'
            )
        ) AS nas_cipher_algorithm,
        JSON_UNQUOTE(
            JSON_EXTRACT(
                p.raw_fields, '$."nas.emm_toi"'
            )
        ) AS nas_integrity_algorithm
    FROM radio_radiopacket AS p
    INNER JOIN radio_radiocapture AS c
        ON p.capture_id = c.id
    WHERE p.packet_type = :packet_type
      AND BINARY p.packet_type = :packet_type
      AND p.sensor_id IN :sensor_ids
      AND JSON_UNQUOTE(
          JSON_EXTRACT(
              p.raw_fields, '$."nas.emm_toc"'
          )
      ) = '0'
    ORDER BY p.sensor_id, p.capture_id, p.id
"""

REJECT_SQL = """
    SELECT
        p.id AS packet_id,
        p.sensor_id,
        p.capture_id,
        c.session_id,
        c.status AS capture_status,
        p.nas_emm_cause AS emm_cause,
        p.nas_esm_cause AS esm_cause,
        p.qmdl_timestamp,
        p.gps_timestamp
    FROM radio_radiopacket AS p
    INNER JOIN radio_radiocapture AS c
        ON p.capture_id = c.id
    WHERE p.packet_type = :packet_type
      AND BINARY p.packet_type = :packet_type
      AND p.sensor_id IN :sensor_ids
"""

# Explicit, deployment-independent population settings.
W2_SCOPE = {**dict.fromkeys([3,4,5,6,7,8,15], "Brazil"),
            **dict.fromkeys([9,10,11,16], "Paraguay"),
            **dict.fromkeys([12,13,14,17,19], "Serbia")}
W2_CUTOFF = "2026-12-01"
KEYS = ["country", "sensor_id", "session_id"]
PREFIX = "NAS Security mode command requested null cipher"
PRE_BOTH = "Pre-cutoff - both sources"
PRE_ONE = "Pre-cutoff - one source"
UNCERTAIN = "Temporal eligibility uncertain"

def temporal_labels(frame, cutoff, year_start=None, year_end=None):
    """Classify; do not filter. All times use the same naive storage clock."""
    out = frame.copy()
    cutoff = pd.Timestamp(cutoff)
    start = pd.Timestamp(year_start or f"{cutoff.year}-01-01")
    end = pd.Timestamp(year_end or f"{cutoff.year+1}-01-01")
    if any(t.tzinfo is not None for t in (cutoff, start, end)) or not start < cutoff < end:
        raise ValueError("Provide naive boundaries with start < cutoff < end")
    for source in ("qmdl", "gps"):
        t = pd.to_datetime(out[f"{source}_timestamp"], errors="coerce")
        plausible = t.ge(start) & t.lt(end)
        out[f"{source}_temporal_status"] = np.select(
            [plausible & t.lt(cutoff), plausible & t.ge(cutoff), t.isna()],
            ["Pre-cutoff", "Post-cutoff", "Missing"],
            default="Outside research year")
    q, g = (out[f"{s}_temporal_status"] for s in ("qmdl", "gps"))
    qp, gp = q.eq("Pre-cutoff"), g.eq("Pre-cutoff")
    qa, ga = q.eq("Post-cutoff"), g.eq("Post-cutoff")
    out["temporal_status"] = np.select(
        [(qp & ga) | (qa & gp), qp & gp, qa & ga, qp | gp, qa | ga],
        ["Conflicting cutoff evidence", PRE_BOTH, "Post-cutoff - both sources",
         PRE_ONE, "Post-cutoff - one source"], default=UNCERTAIN)
    return out

def scope_rows(frame, scope):
    out = frame.copy()
    out["country"] = out["sensor_id"].map(scope)
    if out["country"].isna().any():
        raise ValueError("Unmapped sensor in input")
    return out

def require_unique(frame, key):
    if frame[key].isna().any() or frame[key].duplicated().any():
        raise ValueError(f"Missing or duplicate {key}")

def extract_rh_c04(alerts):
    """Count High/Low event objects, rather than distinct alert records."""
    require_unique(alerts, "alert_id")
    columns = ["alert_id", "sensor_id", "session_id", "country",
               "event_slot", "event_type", "qmdl_timestamp", "gps_timestamp"]
    rows, audit = [], {"alert_records": len(alerts), "invalid_payloads": 0,
                        "invalid_event_containers": 0, "invalid_event_objects": 0,
                        "empty_event_slots": 0, "populated_event_objects": 0}
    for r in alerts.itertuples(index=False):
        value = r.raw_payload
        try:
            if isinstance(value, (str, bytes, bytearray)):
                value = json.loads(value)
        except (ValueError, UnicodeError, TypeError):
            value = None
        if not isinstance(value, dict):
            audit["invalid_payloads"] += 1
            continue
        events = value.get("events", [])
        if not isinstance(events, list):
            audit["invalid_event_containers"] += 1
            continue
        for slot, event in enumerate(events):
            if event is None:
                audit["empty_event_slots"] += 1
                continue
            if not isinstance(event, dict):
                audit["invalid_event_objects"] += 1
                continue
            audit["populated_event_objects"] += 1
            msg = event.get("message")
            if not isinstance(msg, str):
                continue
            msg = re.sub(r"\(\s*packet\s+\d+\s*\)", "", msg.strip(), flags=re.I)
            msg = re.sub(r"\s+", " ", msg).strip()
            if event.get("event_type") in ("High", "Low") and msg.casefold().startswith(PREFIX.casefold()):
                rows.append([r.alert_id, r.sensor_id, r.session_id, r.country, slot,
                             event["event_type"], r.qmdl_timestamp, r.gps_timestamp])
    return pd.DataFrame(rows, columns=columns), audit

def compare_sessions(eea0, rh):
    for frame in (eea0, rh):
        if frame[KEYS].isna().any().any():
            raise ValueError("Missing session comparison key")
    a = eea0.groupby(KEYS, as_index=False).agg(
        independent_eea0_commands=("packet_id", "size"),
        independent_captures=("capture_id", "nunique"))
    b = rh.groupby(KEYS, as_index=False).agg(rayhunter_detections=("alert_id", "size"))
    c = a.merge(b, on=KEYS, how="outer", validate="one_to_one")
    counts = ["independent_eea0_commands", "independent_captures", "rayhunter_detections"]
    c[counts] = c[counts].fillna(0).astype("int64")
    left, right = c[counts[0]].gt(0), c[counts[2]].gt(0)
    c["evidence_status"] = np.select([left & right, left, right],
                                     ["Both sources", "Independent only", "RayHunter only"],
                                     default="Unexpected")
    c["count_difference"] = c[counts[2]] - c[counts[0]]
    return c

def normalize_algorithm(value):
    # JSON_EXTRACT returns JSON text; JSON_UNQUOTE returns SQL strings.
    if pd.isna(value):
        return None
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    s = str(value)
    try:
        v = json.loads(s)
        return str(v) if v is not None else None
    except (ValueError, TypeError):
        return s

def analyse(algorithms, eea0, rejects, alerts, scope, cutoff,
            year_start=None, year_end=None):
    """Pure analysis; database acquisition is separate. All populations retained."""
    alg, eea, rej, logs = (scope_rows(f, scope) for f in (algorithms, eea0, rejects, alerts))
    require_unique(eea, "packet_id")
    require_unique(rej, "packet_id")
    rh, audit = extract_rh_c04(logs)
    def label(f):
        return temporal_labels(f, cutoff, year_start, year_end)
    eea, rej, rh = (label(f) for f in (eea, rej, rh))
    for f in (alg, eea):
        for col in ("nas_cipher_algorithm", "nas_integrity_algorithm"):
            f[col] = f[col].map(normalize_algorithm)
    if not eea["nas_cipher_algorithm"].eq("0").all():
        raise ValueError("Non-EEA0 row in EEA0 extraction")
    compared = compare_sessions(eea, rh)
    discrep = compared.loc[compared["evidence_status"].ne("Both sources") |
                            compared["count_difference"].ne(0)].copy()
    for cause in ("emm", "esm"):
        rej[cause+"_label"] = rej[cause+"_cause"].astype("Int64").astype("string").fillna("Absent")
    combinations = rej.groupby(["emm_label", "esm_label"], as_index=False).agg(
        packet_count=("packet_id", "size"), affected_captures=("capture_id", "nunique"),
        affected_sessions=("session_id", "nunique"), affected_sensors=("sensor_id", "nunique"),
        affected_countries=("country", "nunique")).sort_values("packet_count", ascending=False)
    combinations["packet_pct"] = (100 * combinations["packet_count"] / len(rej)).round(2)
    nas01 = rej.loc[rej["emm_cause"].eq(19) & rej["esm_cause"].eq(33)].copy()
    exposure = rej.groupby(["country", "sensor_id"], as_index=False).agg(total_rejects=("packet_id","size"))
    matching = nas01.groupby(["country","sensor_id"], as_index=False).agg(matching_packets=("packet_id","size"))
    exposure = exposure.merge(matching, on=["country","sensor_id"], how="left")
    exposure["matching_packets"] = exposure["matching_packets"].fillna(0).astype("int64")
    exposure["combination_pct"] = (100*exposure["matching_packets"]/exposure["total_rejects"]).round(2)
    shared = compared["evidence_status"].eq("Both sources")
    temporal = lambda f, s: int(f["temporal_status"].eq(s).sum())
    metrics = {
        "nas_security_commands": int(alg["packet_count"].sum()),
        "eea0_commands": len(eea),
        "eea0_eia1_commands": int(eea["nas_integrity_algorithm"].eq("1").sum()),
        "rh_c04_events": len(rh),
        "positive_sessions": len(compared),
        "shared_equal_sessions": int((shared & compared["count_difference"].eq(0)).sum()),
        "shared_unequal_sessions": int((shared & compared["count_difference"].ne(0)).sum()),
        "rh_only_sessions": int(compared["evidence_status"].eq("RayHunter only").sum()),
        "independent_only_sessions": int(compared["evidence_status"].eq("Independent only").sum()),
        "discrepant_sessions": len(discrep),
        "attach_rejects": len(rej),
        "emm19_esm33": len(nas01),
        "eea0_pre_both": temporal(eea, PRE_BOTH),
        "eea0_pre_one": temporal(eea, PRE_ONE),
        "eea0_uncertain": temporal(eea, UNCERTAIN),
        "rh_pre_both": temporal(rh, PRE_BOTH),
        "rh_pre_one": temporal(rh, PRE_ONE),
        "rh_uncertain": temporal(rh, UNCERTAIN),
        "emm19_esm33_uncertain": temporal(nas01, UNCERTAIN),
        "alert_records": audit["alert_records"],
        "empty_event_slots": audit["empty_event_slots"],
        "populated_event_objects": audit["populated_event_objects"],
        "invalid_payloads": audit["invalid_payloads"],
        "invalid_event_containers": audit["invalid_event_containers"],
        "invalid_event_objects": audit["invalid_event_objects"],
    }
    invariants = {
        "eea0_session_reconciliation": int(compared["independent_eea0_commands"].sum()) == len(eea),
        "rh_session_reconciliation": int(compared["rayhunter_detections"].sum()) == len(rh),
        "reject_combination_reconciliation": int(combinations["packet_count"].sum()) == len(rej),
        "eea0_inventory_reconciliation": int(alg.loc[alg["nas_cipher_algorithm"].eq("0"),"packet_count"].sum()) == len(eea)
    }
    return dict(metrics=metrics, invariants=invariants, algorithm_inventory=alg,
                eea0=eea, rh_c04=rh, rejects=rej, nas01=nas01, session_comparison=compared,
                discrepancies=discrep, rejection_combinations=combinations, exposure=exposure,
                payload_audit=audit)

def run(engine, scope, cutoff, year_start=None, year_end=None):
    """Read-only SQLAlchemy engine supplied by caller; no credentials or tunnel management."""
    from sqlalchemy import text, bindparam
    if not scope or any(not isinstance(k,int) or isinstance(k,bool) for k in scope):
        raise ValueError("Provide explicit integer sensor mapping")
    ids = sorted(scope)
    def query(conn, statement, packet_type=None):
        params = {"sensor_ids": ids}
        if packet_type is not None:
            params["packet_type"] = packet_type
        sql = text(statement).bindparams(bindparam("sensor_ids", expanding=True))
        return pd.read_sql(sql, conn, params=params)
    with engine.connect() as conn:
        algorithms = query(conn, ALGORITHM_SQL, "SecurityModeCommand")
        eea = query(conn, EEA0_SQL, "SecurityModeCommand")
        rejects = query(conn, REJECT_SQL, "AttachReject")
        alerts = query(conn, ALERT_SQL)
    return analyse(algorithms, eea, rejects, alerts, scope, cutoff, year_start, year_end)

W2_EXPECTED = {
    "nas_security_commands":17730, "eea0_commands":788, "eea0_eia1_commands":788,
    "rh_c04_events":801, "positive_sessions":479, "shared_equal_sessions":471,
    "shared_unequal_sessions":0, "rh_only_sessions":8, "independent_only_sessions":0,
    "discrepant_sessions":8, "attach_rejects":13477, "emm19_esm33":12308,
    "eea0_pre_both":259, "eea0_pre_one":472, "eea0_uncertain":57,
    "rh_pre_both":423, "rh_pre_one":369, "rh_uncertain":9, "emm19_esm33_uncertain":12308,
    "alert_records":1516, "empty_event_slots":8989, "populated_event_objects":1623,
    "invalid_payloads":0, "invalid_event_containers":0, "invalid_event_objects":0
}

def reference_acceptance(result):
    rows = [{"check":key,"expected":v,"actual":result["metrics"].get(key),
             "pass":result["metrics"].get(key)==v} for key,v in W2_EXPECTED.items()]
    rows += [{"check":key,"expected":True,"actual":bool(v),"pass":bool(v)}
             for key,v in result["invariants"].items()]
    return pd.DataFrame(rows)
