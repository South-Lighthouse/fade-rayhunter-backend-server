"""AM-03 v0.1 -> frontend v0.5 sanitized aggregates, candidate adapter.

Run inside the authorized server worker on a complete AM-03 result. This
does not query the database, authorize scope, establish snapshots, or implement
the operational monitoring interval. Reject inconsistent complete results.
"""
from collections import Counter, defaultdict

METRICS = ("commands", "eea0", "affected_captures", "missing_cipher", "missing_integrity", "affected_sessions")
COMP = ("independent_eea0", "rayhunter_rh_c03", "union_positive_sessions",
        "shared_sessions", "shared_equal_counts", "shared_unequal_counts",
        "independent_only_sessions", "rayhunter_only_sessions", "discrepant_sessions")
TIMES = {"Pre-cutoff - both sources", "Pre-cutoff - one source",
         "Post-cutoff - both sources", "Post-cutoff - one source",
         "Before start - both sources", "Before start - one source",
         "Temporal eligibility uncertain", "Conflicting cutoff evidence", "Conflicting period evidence"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def count(n):
    require(type(n) is int and n >= 0, "Invalid count")
    return n


def comparison(rows):
    c = Counter({k: 0 for k in COMP})
    for r in rows:
        a, b = count(r["independent_commands"]), count(r["rayhunter_detections"])
        require(a or b, "Empty comparison row")
        status = "Both sources" if a and b else "Independent only" if a else "RayHunter only"
        require(r["evidence_status"] == status and r["count_difference"] == b-a, "Comparison row mismatch")
        c["independent_eea0"] += a
        c["rayhunter_rh_c03"] += b
        c["union_positive_sessions"] += 1
        if a and b:
            c["shared_sessions"] += 1
            c["shared_equal_counts" if a == b else "shared_unequal_counts"] += 1
        else:
            c["independent_only_sessions" if a else "rayhunter_only_sessions"] += 1
        c["discrepant_sessions"] += int(a != b)
    return dict(c)


def sanitize(result):
    require(result["module_version"] == "0.1" and result["am02_version"] == "0.1", "Unsupported engine version")
    s = result["summary"]
    require(s["packet_inventory_reconciled"] is True and s["rayhunter_inventory_reconciled"] is True,
            "Source reconciliation failed; retain failed run separately")
    scope = result["scope"]
    ids = set(scope["sensor_ids"])
    require(ids and all(type(i) is int and i > 0 for i in ids), "Invalid sensor scope")
    mapping = {i: scope["sensor_countries"].get(i, scope["sensor_countries"].get(str(i))) for i in ids}
    require(all(isinstance(x, str) and x.strip() for x in mapping.values()), "Missing country")
    countries = set(mapping.values())
    def scoped(row):
        require(row["sensor_id"] in ids and mapping[row["sensor_id"]] == row["country"], "Row outside resolved scope")
    def population(row):
        d = {k: count(row[k]) for k in METRICS}
        require(row["population"] in ("A","B") and d["eea0"] + d["missing_cipher"] <= d["commands"]
                and d["missing_integrity"] <= d["commands"] and d["affected_sessions"] <= d["affected_captures"] <= d["commands"],
                "Invalid population")
        return d
    ss = {}
    for r in result["sensor_summary"]:
        scoped(r); k = (r["sensor_id"],r["population"])
        require(k not in ss,"Duplicate sensor population")
        ss[k] = {"sensor_id":r["sensor_id"],"country":r["country"],"population":r["population"],**population(r)}
    require(set(ss)=={(i,p) for i in ids for p in ("A","B")},"Incomplete sensor populations")
    for i in ids:
        require(all(ss[i,"B"][k] <= ss[i,"A"][k] for k in METRICS),"Invalid B subset")
    cs = {}
    for r in result["country_summary"]:
        k=(r["country"],r["population"])
        require(r["country"] in countries and k not in cs,"Duplicate or invalid country population")
        cs[k]={"country":r["country"],"population":r["population"],**population(r)}
    require(set(cs)=={(c,p) for c in countries for p in ("A","B")},"Incomplete country populations")
    for (c,p),r in cs.items():
        require(all(r[k] == sum(ss[i,p][k] for i in ids if mapping[i]==c) for k in METRICS),"Country totals mismatch")
    summary={k+"_"+p.lower():count(s[k+"_"+p.lower()]) for p in ("A","B") for k in METRICS}
    for p in ("A","B"):
        require(all(summary[k+"_"+p.lower()]==sum(ss[i,p][k] for i in ids) for k in METRICS),"Global population mismatch")
    alg=[]
    for r in result["algorithm_distribution"]:
        scoped(r); require(r["population"] in ("A","B"),"Invalid algorithm population")
        for field in ("ciphering_algorithm","integrity_prot_algorithm"):
            require(r[field] is None or type(r[field]) in (int,str),"Invalid algorithm value")
        alg.append({k:r[k] for k in ("sensor_id","country","population","ciphering_algorithm","integrity_prot_algorithm","commands")})
        count(r["commands"])
    alg_sums=defaultdict(Counter)
    for r in alg:
        d=alg_sums[r["sensor_id"],r["population"]]; n=r["commands"]
        d["commands"]+=n
        if r["ciphering_algorithm"]==0:d["eea0"]+=n
        if r["ciphering_algorithm"] is None:d["missing_cipher"]+=n
        if r["integrity_prot_algorithm"] is None:d["missing_integrity"]+=n
    for sk,r in ss.items():
        require(all(alg_sums[sk][k]==r[k] for k in ("commands","eea0","missing_cipher","missing_integrity")),"Algorithm totals mismatch")
    comp_by=defaultdict(list); seen=set()
    for r in result["session_comparison"]:
        scoped(r); key=(r["sensor_id"],r["session_id"])
        require(key not in seen and key[1] is not None,"Duplicate or missing session")
        seen.add(key);comp_by[r["sensor_id"]].append(r)
    p_by=defaultdict(Counter); a_by=defaultdict(Counter)
    for field,dest in (("packet_inventory",p_by),("rayhunter_inventory",a_by)):
        for r in result[field]:
            scoped(r); require(r["temporal_status"] in TIMES,"Unsupported date classification")
            dest[r["sensor_id"]][r["temporal_status"]]+=1
    sensor_cmp=[]
    for i in sorted(ids):
        c=comparison(comp_by[i])
        require(c["independent_eea0"]==ss[i,"A"]["eea0"]==sum(p_by[i].values()),"Scoped packet totals mismatch")
        require(c["rayhunter_rh_c03"]==sum(a_by[i].values()),"Scoped alert totals mismatch")
        sensor_cmp.append({"sensor_id":i,"country":mapping[i],**c,
                           "packet_temporal_counts":dict(p_by[i]),"alert_temporal_counts":dict(a_by[i])})
    def combine(rows):
        cols={k:sum(r[k] for r in rows) for k in COMP}
        for field in ("packet_temporal_counts","alert_temporal_counts"):
            counts=Counter()
            for r in rows: counts.update(r[field])
            cols[field]=dict(counts)
        return cols
    country_cmp=[{"country":c,**combine([r for r in sensor_cmp if r["country"]==c])} for c in sorted(countries)]
    totals=combine(sensor_cmp)
    require(all(totals[k]==s[k] for k in totals),"Global comparison or date totals mismatch")
    country_eea0={c:cs[c,"B"]["eea0"] for c in sorted(countries)}
    require(country_eea0==s["country_eea0_b"],"Country EEA0 summary mismatch")
    summary.update(totals,country_eea0_b=country_eea0,packet_inventory_reconciled=True,rayhunter_inventory_reconciled=True)
    return {"module_version":"0.1","am02_version":"0.1","summary":summary,
            "sensor_summary":list(ss.values()),"country_summary":list(cs.values()),
            "algorithm_distribution":alg,"country_comparison":country_cmp,"sensor_comparison":sensor_cmp}
