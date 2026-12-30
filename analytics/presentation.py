"""Country-level HTML presentation for analysis results shown in the admin.

AM-01's raw result (see analytics/modules/dataset_integrity.py) is a single
flat JSON blob: one summary for every requested sensor, plus a `by_sensor`
list and a flat `issues` list. That's correct and complete, but not what a
reader wants to look at -- the data scientist specifically asked for a
country-level overview instead of a long JSON dump, and supplied a v0.2
frontend prototype (Overview / Data quality / Technical results tabs) as the
target shape. This module regroups the engine's own already-computed
per-sensor numbers by country and renders them as HTML, mirroring that
prototype's own status-banner, metric-grid, bar-chart, guidance-paragraph
and issues-table logic (ported from its render() function) rather than
inventing new wording -- so what shows up here should look and read like
what the data scientist already reviewed and approved.
"""
from django.utils.html import format_html, format_html_join

from sensors.models import Sensor

from .modules.am03_aggregate import sanitize as _am03_sanitize

# Fields in a dataset_integrity by_sensor entry that are plain additive
# counts. The two percentage fields (capture_coverage_pct,
# packet_reconciliation_pct) are NOT in this list -- percentages don't sum
# across sensors, they have to be recomputed from the summed counts.
_AM01_COUNT_FIELDS = [
    "monitoring_sessions",
    "linked_captures",
    "missing_captures",
    "missing_captures_without_qmdl",
    "completed_captures",
    "failed_captures",
    "other_status_captures",
    "empty_captures",
    "nonempty_captures",
    "reported_packets_known_sum",
    "stored_packets",
    "matching_captures",
    "packet_count_mismatches",
    "missing_reported_counts",
    "net_packet_difference_known",
    "absolute_packet_difference_known",
    "sensor_consistency_assessed",
    "sensor_relationship_inconsistencies",
]

_AM01_METRIC_LABELS = {
    "monitoring_sessions": "Monitoring sessions",
    "linked_captures": "Linked captures",
    "missing_captures": "Missing captures",
    "missing_captures_without_qmdl": "Missing captures (no QMDL file at all)",
    "completed_captures": "Completed captures",
    "failed_captures": "Failed captures",
    "other_status_captures": "Captures still processing / other status",
    "empty_captures": "Empty captures (0 packets)",
    "nonempty_captures": "Non-empty captures",
    "reported_packets_known_sum": "Packets reported by sensor (known sum)",
    "stored_packets": "Packets actually stored",
    "matching_captures": "Captures where stored == reported",
    "packet_count_mismatches": "Captures where stored != reported",
    "missing_reported_counts": "Captures with no reported count to check",
    "net_packet_difference_known": "Net packet difference (stored - reported)",
    "absolute_packet_difference_known": "Absolute packet difference",
    "sensor_consistency_assessed": "Non-empty captures checked for sensor consistency",
    "sensor_relationship_inconsistencies": "Sensor consistency failures",
    "capture_coverage_pct": "Capture coverage % (derived)",
    "packet_reconciliation_pct": "Packet reconciliation % (derived)",
}

AM01_METHODOLOGICAL_LIMITATIONS = [
    "AM-01 checks database-level integrity, not the accuracy of timestamps, "
    "location, or decoded cellular protocols.",
    "Packet audits exclude failed and unfinished captures.",
    "Empty captures offer no evidence of sensor relationship consistency.",
    "This version scopes all sessions of the selected sensors -- it cannot "
    "isolate a specific monitoring period if a sensor was reused across "
    "more than one.",
]


def _country_label(sensor):
    return sensor.country.name if sensor.country else "Unassigned"


def _recompute_percentages(totals):
    totals = dict(totals)
    n = totals.get("monitoring_sessions") or 0
    completed = totals.get("completed_captures") or 0
    totals["capture_coverage_pct"] = (
        round(100 * totals["linked_captures"] / n, 6) if n else None
    )
    totals["packet_reconciliation_pct"] = (
        round(100 * totals["matching_captures"] / completed, 6) if completed else None
    )
    return totals


def _group_by_country(by_sensor, issues, sensor_countries):
    """Returns {country_label: {"totals": {...}}}."""
    groups = {}
    for row in by_sensor:
        label = sensor_countries.get(row["sensor_id"], "Unassigned")
        bucket = groups.setdefault(label, {"totals": dict.fromkeys(_AM01_COUNT_FIELDS, 0)})
        for field in _AM01_COUNT_FIELDS:
            bucket["totals"][field] += row.get(field, 0) or 0
    for row in issues:
        label = sensor_countries.get(row.get("sensor_id"), "Unassigned")
        groups.setdefault(label, {"totals": dict.fromkeys(_AM01_COUNT_FIELDS, 0)})
    for bucket in groups.values():
        bucket["totals"] = _recompute_percentages(bucket["totals"])
    return groups


def _fmt(value):
    return "—" if value is None else f"{value:,}" if isinstance(value, int) else value


def _pct(value):
    return "—" if value is None else f"{value:.1f}%"


def _status_banner(s):
    """Port of the prototype's status-banner logic (render(), lines computing
    statusTitle/statusText/statusClass) -- we always have full per-sensor
    data (never the "partial country reference" case the prototype also
    handles), so that branch is dropped."""
    adverse = s["packet_count_mismatches"] or s["sensor_relationship_inconsistencies"] or s["missing_reported_counts"]
    if not s["completed_captures"] or not s["nonempty_captures"]:
        return (
            "Insufficient usable recording evidence",
            "No completed non-empty captures support this assessment. Do not "
            "interpret absence of detected issues as evidence of integrity.",
            "#888",
        )
    if adverse:
        return (
            "Integrity review required",
            "The result contains count discrepancies, unavailable reported "
            "counts or sensor inconsistencies. Review affected records "
            "before interpreting dependent analyses.",
            "#b45309",
        )
    return (
        "Packet count checks reconcile",
        "All completed capture counts match expected counts; this confirms "
        "internal database consistency only.",
        "#15803d",
    )


def _guidance_paragraphs(s):
    """Port of the prototype's guidance-paragraph logic -- these are the
    data-driven "What should I know before continuing?" sentences, not the
    static methodological-limitations list (a separate section below)."""
    adverse = s["packet_count_mismatches"] or s["sensor_relationship_inconsistencies"] or s["missing_reported_counts"]
    guidance = []
    if not s["monitoring_sessions"]:
        guidance.append("No monitoring sessions are available. Confirm that the selected sensors actually contributed data.")
    elif not s["nonempty_captures"]:
        guidance.append("No completed non-empty captures are available. Obtain usable recordings before packet-based analyses.")
    else:
        guidance.append("Usable recordings exist. Check the specific input and coverage requirements of each downstream module before proceeding.")
    if s["missing_captures"] or s["empty_captures"] or s["failed_captures"] or s["other_status_captures"]:
        guidance.append("Missing, empty or unfinished captures limit coverage. Retain these exclusions in subsequent analyses.")
    if adverse:
        guidance.append("Investigate recorded integrity issues and missing counts before relying on affected data.")
    guidance.append("This result cannot establish timestamp accuracy or deployment membership; historical scope is sensor-based.")
    return guidance


def _status_html(s):
    title, text, color = _status_banner(s)
    return format_html(
        '<div style="border-left:4px solid {}; background:#f6f6f6; padding:0.75em 1em; margin-bottom:1em;">'
        "<strong>{}</strong><div>{}</div></div>",
        color, title, text,
    )


def _metrics_grid(totals):
    cov, rec = totals["capture_coverage_pct"], totals["packet_reconciliation_pct"]
    cells = [
        ("Monitoring sessions", _fmt(totals["monitoring_sessions"]), "Selected-sensor history"),
        ("Stored packets", _fmt(totals["stored_packets"]), "Completed captures only"),
        ("Capture completeness", _pct(cov), f'{_fmt(totals["linked_captures"])} linked / {_fmt(totals["monitoring_sessions"])} sessions'),
        ("Packet reconciliation", _pct(rec), f'{_fmt(totals["matching_captures"])} matching / {_fmt(totals["completed_captures"])} completed'),
    ]
    return format_html_join(
        "",
        '<div style="display:inline-block; min-width:170px; margin:0 1.5em 1em 0; vertical-align:top;">'
        '<div class="help">{}</div>'
        '<div style="font-size:1.6em; font-weight:600;">{}</div>'
        '<div class="help">{}</div></div>',
        ((label, value, sub) for label, value, sub in cells),
    )


def _availability_bar(totals):
    n = totals["monitoring_sessions"]
    if not n:
        return format_html('<p class="help">No monitoring sessions in scope.</p>')
    cats = [
        ("Non-empty captures", totals["nonempty_captures"], "#15803d"),
        ("Empty captures", totals["empty_captures"], "#d97706"),
        ("Missing captures", totals["missing_captures"], "#dc2626"),
        ("Failed or other", totals["failed_captures"] + totals["other_status_captures"], "#64748b"),
    ]
    segments = format_html_join(
        "",
        '<div style="background:{}; height:100%; width:{}%; display:inline-block;"></div>',
        ((color, round(100 * value / n, 2)) for _, value, color in cats),
    )
    legend = format_html_join(
        "",
        '<div><span style="display:inline-block; width:10px; height:10px; background:{}; margin-right:0.4em;"></span>{}: {}</div>',
        ((color, name, _fmt(value)) for name, value, color in cats),
    )
    return format_html(
        '<div style="height:16px; width:100%; max-width:320px; border-radius:3px; overflow:hidden;">{}</div>'
        '<div style="margin-top:0.5em;">{}</div>',
        segments, legend,
    )


def _integrity_table(totals):
    rows = [
        ("Reported packets (known)", totals["reported_packets_known_sum"]),
        ("Stored packets", totals["stored_packets"]),
        ("Capture count discrepancies", totals["packet_count_mismatches"]),
        ("Missing reported counts", totals["missing_reported_counts"]),
    ]
    return format_html(
        '<table class="table"><tbody>{}</tbody></table>',
        format_html_join("", "<tr><td>{}</td><td>{}</td></tr>", ((label, _fmt(value)) for label, value in rows)),
    )


def _guidance_html(totals):
    return format_html(
        "<div>{}</div>",
        format_html_join("", "<p>{}</p>", ((text,) for text in _guidance_paragraphs(totals))),
    )


def _issue_descriptions(totals):
    """Port of the prototype's issues table -- name, count, description."""
    completed = totals["completed_captures"]
    assessed = totals["sensor_consistency_assessed"]
    return [
        ("Missing captures", totals["missing_captures"], "Sessions without a linked recording; review acquisition completeness."),
        ("Empty captures", totals["empty_captures"], "Completed recordings with zero stored packets."),
        ("Failed captures", totals["failed_captures"], "Captures marked error; review processing status."),
        ("Other capture statuses", totals["other_status_captures"], "Linked captures not completed or failed."),
        ("Count discrepancies", totals["packet_count_mismatches"],
         "Completed captures with known reported counts that differ from stored counts." if completed
         else "No completed captures to assess."),
        ("Missing reported counts", totals["missing_reported_counts"], "Completed captures without a reported packet count."),
        ("Sensor inconsistencies", totals["sensor_relationship_inconsistencies"],
         "Assessed non-empty captures with inconsistent sensor IDs." if assessed
         else "No non-empty captures to assess; zero reported does not establish consistency."),
    ]


def _issue_table(totals):
    rows = _issue_descriptions(totals)
    return format_html(
        '<table class="table"><thead><tr><th>Issue</th><th>Count</th><th>Notes</th></tr></thead><tbody>{}</tbody></table>',
        format_html_join(
            "",
            "<tr><td>{}</td><td>{}</td><td>{}</td></tr>",
            ((name, _fmt(count), note) for name, count, note in rows),
        ),
    )


def _technical_table(totals):
    rows = [(field, totals.get(field)) for field in _AM01_COUNT_FIELDS]
    rows += [
        ("capture_coverage_pct", totals.get("capture_coverage_pct")),
        ("packet_reconciliation_pct", totals.get("packet_reconciliation_pct")),
    ]
    return format_html(
        '<table class="table"><thead><tr><th>Metric</th><th>Value</th></tr></thead><tbody>{}</tbody></table>',
        format_html_join(
            "",
            "<tr><td>{}</td><td>{}</td></tr>",
            ((_AM01_METRIC_LABELS.get(field, field), ("—" if value is None else value)) for field, value in rows),
        ),
    )


def _limitations_list():
    return format_html(
        "<ul>{}</ul>",
        format_html_join("", "<li>{}</li>", ((text,) for text in AM01_METHODOLOGICAL_LIMITATIONS)),
    )


def am01_country_overview_html(result):
    """Build the country-grouped Overview/Data quality/Technical HTML block
    for a finished dataset_integrity AnalysisRun.result dict."""
    if not result or "by_sensor" not in result:
        return format_html('<p class="help">No result yet.</p>')

    sensor_ids = [row["sensor_id"] for row in result["by_sensor"]]
    sensor_countries = {
        s.pk: _country_label(s)
        for s in Sensor.objects.filter(pk__in=sensor_ids).select_related("country")
    }
    groups = _group_by_country(result["by_sensor"], result.get("issues", []), sensor_countries)

    if not groups:
        return format_html('<p class="help">No sensors in scope for this run.</p>')

    sections = []
    for country in sorted(groups):
        totals = groups[country]["totals"]
        sections.append(
            format_html(
                '<div style="border:1px solid #ccc; border-radius:4px; padding:1em; margin-bottom:1.5em;">'
                "<h3 style=\"margin-top:0;\">{}</h3>"
                "{}"
                "<h4>Overview</h4>{}"
                "<div style=\"display:flex; gap:2em; flex-wrap:wrap; margin-top:1em;\">"
                '<div><h5 style="margin-bottom:0.3em;">Recording availability</h5>{}</div>'
                '<div><h5 style="margin-bottom:0.3em;">Packet ingestion integrity</h5>{}</div>'
                "</div>"
                "<h4>What should I know before continuing?</h4>{}"
                "<h4>Data quality</h4>{}"
                '<details><summary>Technical results</summary>{}</details>'
                "</div>",
                country,
                _status_html(totals),
                _metrics_grid(totals),
                _availability_bar(totals),
                _integrity_table(totals),
                _guidance_html(totals),
                _issue_table(totals),
                _technical_table(totals),
            )
        )

    return format_html(
        "<div>{}"
        "<h4>Methodological limitations</h4>{}"
        "</div>",
        format_html_join("", "{}", ((s,) for s in sections)),
        _limitations_list(),
    )


# --- AM-02 (alert_analysis) -------------------------------------------------
# Unlike AM-01, the engine itself already returns country-grouped aggregates
# (`country_summary`, `country_detection_counts`, `country_detection_summary`,
# `diagnostic_summary`) -- no re-aggregation from sensor-level rows is needed
# here, we just read the engine's own groupings and render them per the v0.1
# frontend prototype's Overview/Detections/Data quality/Technical results
# layout (ported from its render() function, including its category labels
# and investigation-guidance text, which come from the data scientist's own
# taxonomy, not invented copy).

AM02_CATEGORY_GUIDANCE = {
    "RH-C01": ("Identity request without authentication acceptance",
               "Review recorded procedure and authentication context; interruptions may explain incomplete sequences."),
    "RH-C02": ("Identity requested after authentication request",
               "Review the message sequence and device/network procedure context."),
    "RH-C03": ("Cell-suggested null ciphering",
               "Compare with AM-03 RRC security results; check whether the command actually selected the algorithm."),
    "RH-C04": ("NAS null ciphering",
               "Compare with AM-04 NAS security results and verify algorithm selection and subscription context."),
    "RH-C05": ("Legacy cell reselection priority",
               "Review advertised priorities and ordinary coverage or network configuration explanations."),
    "RH-C06": ("2G downgrade",
               "Verify the recorded transition and legitimate fallback or coverage alternatives; compare with AM-05 when available."),
}
_AM02_UNKNOWN_GUIDANCE = ("Unrecognized detection", "Check firmware, taxonomy and authorized source evidence before interpretation.")

AM02_DIAGNOSTIC_LABELS = {
    "DIAG-01": "Attach reject: no suitable cells",
    "DIAG-02": "Identity request (IMEI)",
    "DIAG-03": "Tracking area update reject",
}
_AM02_UNKNOWN_DIAGNOSTIC = "Unrecognized diagnostic"

AM02_METHODOLOGICAL_LIMITATIONS = [
    "RayHunter detections are indicators from a monitoring device; they do "
    "not establish surveillance, intentional interference or unauthorized "
    "transmitters.",
    "Temporal labels describe timestamp plausibility and boundary evidence, "
    "not verified event time.",
    "The current engine counts all selected-sensor logs for exposure; "
    "temporal classification is separate. Deployment/session isolation "
    "requires integration work.",
    "Firmware, device capabilities, exposure and local deployment context "
    "influence observed counts.",
]


def _am02_status_banner(exposure, detections):
    total = exposure.get("total_log_entries")
    if not total:
        return ("No usable log exposure", "No logs in this selection. Absence of detections does not establish safety.", "#888")
    if detections:
        return ("Recorded detections warrant technical context", "Counts describe RayHunter observations, not confirmed incidents or surveillance.", "#b45309")
    return ("No detection events recorded", "Recorded logs exist. This does not establish absence of network threats or adequate detection coverage.", "#15803d")


def _am02_metrics_grid(exposure, detections, diagnostics_total):
    cells = [
        ("Log entries", _fmt(exposure.get("total_log_entries")), "All selected-sensor logs"),
        ("Alert records", _fmt(exposure.get("alert_entries")), "One record may contain multiple events"),
        ("Detection events", _fmt(detections), "Recorded indicator objects"),
        ("Diagnostic events", _fmt(diagnostics_total), "Operational context, separate from detections"),
    ]
    return format_html_join(
        "",
        '<div style="display:inline-block; min-width:170px; margin:0 1.5em 1em 0; vertical-align:top;">'
        '<div class="help">{}</div>'
        '<div style="font-size:1.6em; font-weight:600;">{}</div>'
        '<div class="help">{}</div></div>',
        ((label, value, sub) for label, value, sub in cells),
    )


def _am02_distribution(cats):
    keys = sorted(set(AM02_CATEGORY_GUIDANCE) | set(cats))
    peak = max([1] + [cats.get(k, 0) for k in keys])
    return format_html_join(
        "",
        '<div style="margin:0.6em 0;"><span class="help">{}</span> -- {}<br>'
        '<strong>{}</strong>'
        '<div style="background:#e7edf1; border-radius:10px; height:8px; overflow:hidden; max-width:320px; margin-top:0.3em;">'
        '<div style="background:#087e70; height:100%; width:{}%;"></div></div></div>',
        (
            (code, AM02_CATEGORY_GUIDANCE.get(code, _AM02_UNKNOWN_GUIDANCE)[0], _fmt(cats.get(code, 0)),
             round(100 * cats.get(code, 0) / peak, 1))
            for code in keys
        ),
    )


def _am02_exposure_table(exposure):
    total_log_entries = exposure.get("total_log_entries")
    sessions_with_logs = exposure.get("sessions_with_logs")
    alert_entries = exposure.get("alert_entries")
    sessions_with_alerts = exposure.get("sessions_with_alerts")
    rows = [
        ("Sessions with logs", _fmt(sessions_with_logs)),
        ("Sessions with alerts", _fmt(sessions_with_alerts)),
        ("Alert records / logs", _pct(100 * alert_entries / total_log_entries) if total_log_entries else "N/A"),
        ("Sessions with alerts / sessions with logs", _pct(100 * sessions_with_alerts / sessions_with_logs) if sessions_with_logs else "N/A"),
    ]
    return format_html(
        '<table class="table"><tbody>{}</tbody></table>',
        format_html_join("", "<tr><td>{}</td><td>{}</td></tr>", ((label, value) for label, value in rows)),
    )


def _am02_temporal_table(temporal):
    if not temporal:
        return format_html("<p class=\"help\">No detection events in this scope.</p>")
    return format_html(
        '<table class="table"><tbody>{}</tbody></table>',
        format_html_join("", "<tr><td>{}</td><td>{}</td></tr>", ((label, _fmt(count)) for label, count in sorted(temporal.items()))),
    )


def _am02_guidance_html():
    guidance = [
        "Use categories and exposure to decide which technical analyses to consult. Do not rank country risk by raw detection totals.",
        "Retain uncertain, conflicting and out-of-period detections separately. A year-plausible timestamp does not establish accuracy.",
        "Confirm applicable protocol context and alternative explanations before escalating for secondary verification.",
    ]
    return format_html("<div>{}</div>", format_html_join("", "<p>{}</p>", ((text,) for text in guidance)))


def _am02_categories(cats):
    keys = sorted(set(AM02_CATEGORY_GUIDANCE) | set(cats))
    return format_html(
        '<table class="table"><thead><tr><th>Category</th><th>Count</th><th>Guidance</th></tr></thead><tbody>{}</tbody></table>',
        format_html_join(
            "",
            "<tr><td>{} -- {}</td><td>{}</td><td>{}</td></tr>",
            (
                (code, AM02_CATEGORY_GUIDANCE.get(code, _AM02_UNKNOWN_GUIDANCE)[0], _fmt(cats.get(code, 0)),
                 AM02_CATEGORY_GUIDANCE.get(code, _AM02_UNKNOWN_GUIDANCE)[1])
                for code in keys
            ),
        ),
    )


def _am02_diagnostics(diag, roaming):
    rows = [(f"{code} -- {AM02_DIAGNOSTIC_LABELS.get(code, _AM02_UNKNOWN_DIAGNOSTIC)}", count) for code, count in sorted(diag.items())]
    rows.append(("Potential roaming warnings", roaming))
    return format_html(
        '<table class="table"><tbody>{}</tbody></table>',
        format_html_join("", "<tr><td>{}</td><td>{}</td></tr>", ((label, _fmt(count)) for label, count in rows)),
    )


def _am02_quality_table(summary):
    rows = [
        ("Unknown event types", summary.get("unknown_type_events")),
        ("Unclassified events", summary.get("unclassified_events")),
        ("Invalid slots", summary.get("invalid_slots")),
        ("Empty slots (expected)", summary.get("empty_slots")),
        ("Alert count reconciliation", "Passed" if summary.get("alert_count_reconciled") else "Failed"),
        ("Event count reconciliation", "Passed" if summary.get("event_count_reconciled") else "Failed"),
    ]
    return format_html(
        '<table class="table"><tbody>{}</tbody></table>',
        format_html_join("", "<tr><td>{}</td><td>{}</td></tr>", ((label, (_fmt(v) if isinstance(v, int) else v)) for label, v in rows)),
    )


def _am02_technical(exposure, detections, diagnostics_total, roaming, module_version, taxonomy_version):
    rows = [
        ("Log entries", exposure.get("total_log_entries")),
        ("Alert records", exposure.get("alert_entries")),
        ("Sessions with logs", exposure.get("sessions_with_logs")),
        ("Sessions with alerts", exposure.get("sessions_with_alerts")),
        ("Detection events", detections),
        ("Diagnostic events", diagnostics_total),
        ("Potential roaming warnings", roaming),
        ("Module version", module_version or "Unverified"),
        ("Taxonomy version", taxonomy_version or "Unverified"),
    ]
    return format_html(
        '<table class="table"><tbody>{}</tbody></table>',
        format_html_join("", "<tr><td>{}</td><td>{}</td></tr>", ((label, _fmt(v) if isinstance(v, int) else v) for label, v in rows)),
    )


def _am02_limitations_list():
    return format_html(
        "<ul>{}</ul>",
        format_html_join("", "<li>{}</li>", ((text,) for text in AM02_METHODOLOGICAL_LIMITATIONS)),
    )


def _am02_section(country, exposure, cats, temporal, diag, roaming, quality, module_version, taxonomy_version):
    detections = sum(cats.values())
    title, text, color = _am02_status_banner(exposure, detections)
    quality_block = (
        _am02_quality_table(quality) if quality is not None
        else format_html('<p class="help">Country-specific payload-quality and reconciliation results are not broken out by country. Review overall data quality separately; unavailable is not zero.</p>')
    )
    return format_html(
        '<div style="border:1px solid #ccc; border-radius:4px; padding:1em; margin-bottom:1.5em;">'
        "<h3 style=\"margin-top:0;\">{}</h3>"
        '<div style="border-left:4px solid {}; background:#f6f6f6; padding:0.75em 1em; margin-bottom:1em;">'
        "<strong>{}</strong><div>{}</div></div>"
        "<h4>Overview</h4>{}"
        "<div style=\"display:flex; gap:2em; flex-wrap:wrap; margin-top:1em;\">"
        '<div><h5 style="margin-bottom:0.3em;">Detection distribution</h5>{}</div>'
        '<div><h5 style="margin-bottom:0.3em;">Monitoring exposure</h5>{}'
        '<h5 style="margin-bottom:0.3em;">Temporal eligibility</h5>{}</div>'
        "</div>"
        "<h4>What should I know before continuing?</h4>{}"
        "<h4>Detections -- categories &amp; investigation guidance</h4>{}"
        "<h4>Diagnostic observations</h4>{}"
        "<h4>Data quality</h4>{}"
        '<details><summary>Technical results</summary>{}</details>'
        "</div>",
        country, color, title, text,
        _am02_metrics_grid(exposure, detections, sum(diag.values())),
        _am02_distribution(cats),
        _am02_exposure_table(exposure),
        _am02_temporal_table(temporal),
        _am02_guidance_html(),
        _am02_categories(cats),
        _am02_diagnostics(diag, roaming),
        quality_block,
        _am02_technical(exposure, detections, sum(diag.values()), roaming, module_version, taxonomy_version),
    )


def am02_country_overview_html(result):
    """Build the country-grouped Overview/Detections/Data quality/Technical
    HTML block for a finished alert_analysis AnalysisRun.result dict."""
    if not result or "summary" not in result:
        return format_html('<p class="help">No result yet.</p>')

    summary = result["summary"]
    module_version = result.get("module_version")
    taxonomy_version = result.get("taxonomy_version")

    # Per-country temporal/roaming/diagnostic totals aren't returned
    # pre-aggregated by the engine -- they come as per-category/per-sensor
    # rows (country_detection_summary, diagnostic_summary) that we sum here,
    # without recomputing anything the engine itself didn't already count.
    temporal_by_country = {}
    roaming_by_country = {}
    for row in result.get("country_detection_summary", []):
        country = row["country"]
        temporal_by_country.setdefault(country, {})
        temporal_by_country[country][row["temporal_status"]] = (
            temporal_by_country[country].get(row["temporal_status"], 0) + row["event_objects"]
        )
        roaming_by_country[country] = roaming_by_country.get(country, 0) + row["roaming_warnings"]

    diag_by_country = {}
    for row in result.get("diagnostic_summary", []):
        country = row["country"]
        diag_by_country.setdefault(country, {})
        diag_by_country[country][row["category_id"]] = (
            diag_by_country[country].get(row["category_id"], 0) + row["event_objects"]
        )

    sections = [
        _am02_section(
            "All countries",
            summary,
            summary.get("detection_category_counts", {}),
            summary.get("detection_temporal_counts", {}),
            summary.get("diagnostic_category_counts", {}),
            summary.get("roaming_warnings", 0),
            summary,
            module_version,
            taxonomy_version,
        )
    ]
    for row in sorted(result.get("country_summary", []), key=lambda r: r["country"]):
        country = row["country"]
        sections.append(
            _am02_section(
                country,
                row,
                summary.get("country_detection_counts", {}).get(country, {}),
                temporal_by_country.get(country, {}),
                diag_by_country.get(country, {}),
                roaming_by_country.get(country, 0),
                None,
                module_version,
                taxonomy_version,
            )
        )

    return format_html(
        "<div>{}"
        "<h4>Methodological limitations</h4>{}"
        "</div>",
        format_html_join("", "{}", ((s,) for s in sections)),
        _am02_limitations_list(),
    )


# ---------------------------------------------------------------------------
# AM-03 (rrc_security_analysis) -- country-level overview.
#
# Unlike AM-01/AM-02, the data scientist's v0.5 package shipped a tested
# Python adapter (analytics/modules/am03_aggregate.py, vendored unmodified)
# that validates the engine's raw result for internal consistency and
# reshapes it into per-country aggregates. We call that adapter here rather
# than re-deriving country sums by hand -- it already caught the class of bug
# (wrong-level dict lookups) that slipped into the AM-02 version of this file
# before being caught in testing. A sanitize() failure means the underlying
# result itself is inconsistent (should not happen for a successfully
# completed run), so it's surfaced as a visible message rather than crashing
# the admin page, with the raw JSON still available below for inspection.
# ---------------------------------------------------------------------------

_AM03_DATE_LABELS = {
    "Pre-cutoff - both sources": "Within analysis dates (both time sources)",
    "Pre-cutoff - one source": "Within analysis dates (one time source)",
    "Post-cutoff - both sources": "After analysis dates (both time sources)",
    "Post-cutoff - one source": "After analysis dates (one time source)",
    "Before start - both sources": "Before analysis dates (both time sources)",
    "Before start - one source": "Before analysis dates (one time source)",
    "Temporal eligibility uncertain": "Recording date uncertain",
    "Conflicting cutoff evidence": "Time sources disagree about the analysis end date",
    "Conflicting period evidence": "Time sources disagree about the analysis dates",
}

_AM03_POP_FIELDS = ("commands", "eea0", "missing_cipher", "missing_integrity", "affected_captures", "affected_sessions")
_AM03_COMP_FIELDS = (
    "independent_eea0", "rayhunter_rh_c03", "union_positive_sessions", "shared_sessions",
    "shared_equal_counts", "shared_unequal_counts", "independent_only_sessions",
    "rayhunter_only_sessions", "discrepant_sessions",
)

AM03_METHODOLOGICAL_LIMITATIONS = [
    "A command selecting no encryption (EEA0) does not prove that communications subsequently "
    "proceeded unencrypted, that interception occurred, or that an IMSI catcher was present.",
    "Session-level matching between independently extracted commands and RayHunter RH-C03 alerts "
    "shows agreement at the recording-session level only -- it does not prove both methods detected "
    "the exact same network message.",
    "Profile B (the default screening reference below) is a legacy upper-bound rule: it excludes "
    "commands with a known QMDL timestamp at or after the configured end date, but is not GPS-verified "
    "and is not a lower-bound filter. It is not an agreed operational monitoring-period definition.",
    "Incomplete recordings, normal network behaviour, device settings, or interpretation errors can "
    "also explain a recorded no-encryption selection. A zero count does not guarantee network safety.",
]


def _am03_known(pop):
    return pop["commands"] - pop["missing_cipher"]


def _am03_status_banner(pop):
    n, eea = pop["commands"], pop["eea0"]
    if not n:
        return ("No eligible recorded commands", "Without recorded commands, no meaningful percentage or encryption assessment is possible.", "#888")
    if eea:
        return ("Commands selecting no encryption were recorded", "Review the relevant security procedure. The selection alone does not establish that communications subsequently proceeded without encryption, or that interception occurred.", "#b45309")
    return ("No commands selecting no encryption were recorded", "Recorded commands exist. This does not establish network safety or complete monitoring coverage.", "#15803d")


def _am03_metrics_grid(pop):
    n, eea = pop["commands"], pop["eea0"]
    cells = [
        ("Security commands examined", _fmt(n), "Recorded radio security commands (screening reference profile)"),
        ("Commands selecting no encryption", _fmt(eea), "Commands that specify no encryption (EEA0)"),
        ("Share selecting no encryption", _pct(100 * eea / n) if n else "N/A", "Of all examined commands"),
        ("Recordings containing commands", _fmt(pop["affected_captures"]), "Includes all security commands"),
    ]
    return format_html_join(
        "",
        '<div style="display:inline-block; min-width:170px; margin:0 1.5em 1em 0; vertical-align:top;">'
        '<div class="help">{}</div>'
        '<div style="font-size:1.6em; font-weight:600;">{}</div>'
        '<div class="help">{}</div></div>',
        ((label, value, sub) for label, value, sub in cells),
    )


def _am03_distribution(pop):
    n, eea, missing = pop["commands"], pop["eea0"], pop["missing_cipher"]
    other = n - eea - missing
    known = _am03_known(pop)
    note = format_html(
        "Of commands with a known encryption setting: {} ({} known commands).",
        _pct(100 * eea / known) if known else "N/A", _fmt(known),
    )
    rows = [("No encryption selected", eea), ("Other recorded encryption algorithms", other), ("Encryption setting missing", missing)]
    table = format_html(
        '<table class="table"><tbody>{}</tbody></table>',
        format_html_join("", "<tr><td>{}</td><td>{}</td></tr>", ((label, _fmt(v)) for label, v in rows)),
    )
    return format_html('<p class="help">{}</p>{}', note, table)


def _am03_coverage_table(pop_a, pop_b):
    rows = [
        ("All recorded commands (profile A)", pop_a["commands"]),
        ("Commands included in date-limited analysis (profile B)", pop_b["commands"]),
        ("Commands excluded because of the recorded time", pop_a["commands"] - pop_b["commands"]),
    ]
    return format_html(
        '<table class="table"><tbody>{}</tbody></table>',
        format_html_join("", "<tr><td>{}</td><td>{}</td></tr>", ((label, _fmt(v)) for label, v in rows)),
    )


def _am03_guidance_html():
    guidance = [
        "A command selecting no encryption instructs the device to use a setting without encryption "
        "for the relevant radio connection. The command alone cannot confirm what happened in "
        "subsequent communications.",
        "Use the RayHunter cross-check below to identify sessions for technical review. Ask a "
        "technical reviewer to check the original network messages, whether the recording is "
        "complete, and whether normal network behaviour could explain the observation. These counts "
        "do not represent surveillance incidents.",
    ]
    return format_html("<div>{}</div>", format_html_join("", "<p>{}</p>", ((text,) for text in guidance)))


def _am03_comparison_cards(comp):
    cells = [
        ("Recorded no-encryption selections", comp["independent_eea0"], "All recorded commands (profile A)"),
        ("RayHunter related detections", comp["rayhunter_rh_c03"], "Related RH-C03 alerts in available recordings"),
        ("Sessions identified by both methods", comp["shared_sessions"], "Both methods reported observations"),
        ("Sessions to review", comp["discrepant_sessions"], "Methods reported different results"),
    ]
    return format_html_join(
        "",
        '<div style="display:inline-block; min-width:170px; margin:0 1.5em 1em 0; vertical-align:top;">'
        '<div class="help">{}</div>'
        '<div style="font-size:1.6em; font-weight:600;">{}</div>'
        '<div class="help">{}</div></div>',
        ((label, _fmt(value), sub) for label, value, sub in cells),
    )


def _am03_session_table(comp):
    union, shared = comp["union_positive_sessions"], comp["shared_sessions"]
    rows = [
        ("Both methods", _fmt(comp["shared_sessions"])),
        ("Network commands only", _fmt(comp["independent_only_sessions"])),
        ("RayHunter only", _fmt(comp["rayhunter_only_sessions"])),
        ("Both methods: same number of observations", _fmt(comp["shared_equal_counts"])),
        ("Both methods: different numbers of observations", _fmt(comp["shared_unequal_counts"])),
        ("Share of sessions identified by both methods", _pct(100 * shared / union) if union else "N/A"),
        ("Share of shared sessions with matching counts", _pct(100 * comp["shared_equal_counts"] / shared) if shared else "N/A"),
    ]
    return format_html(
        '<table class="table"><tbody>{}</tbody></table>',
        format_html_join("", "<tr><td>{}</td><td>{}</td></tr>", ((label, value) for label, value in rows)),
    )


def _am03_review_html(comp):
    discrepant = comp["discrepant_sessions"]
    if discrepant:
        return format_html(
            "<p><strong>{} sessions for review.</strong> Check whether both methods examined complete "
            "recordings, whether the original messages support the alerts, and whether normal network "
            "behaviour could explain the differences.</p>",
            _fmt(discrepant),
        )
    return format_html(
        "<p>No discrepancies recorded in this comparison. If neither method reports observations, "
        "agreement cannot be calculated.</p>"
    )


def _am03_date_table(counts, *, raw=False):
    if not counts:
        return format_html('<p class="help">No observations to check in this selection.</p>')
    if raw:
        rows = sorted(counts.items())
    else:
        merged = {}
        for key, n in counts.items():
            label = _AM03_DATE_LABELS.get(key, "Other date-quality classification (see technical details)")
            merged[label] = merged.get(label, 0) + n
        rows = sorted(merged.items())
    return format_html(
        '<table class="table"><tbody>{}</tbody></table>',
        format_html_join("", "<tr><td>{}</td><td>{}</td></tr>", ((label, _fmt(n)) for label, n in rows)),
    )


def _am03_quality_table(pop_b, quality):
    rows = [
        ("Commands missing an encryption setting", _fmt(pop_b["missing_cipher"])),
        ("Commands missing a message-protection setting", _fmt(pop_b["missing_integrity"])),
        ("Network-command counts match source records (whole analysis)", "Passed" if quality.get("packet_inventory_reconciled") else "Failed"),
        ("RayHunter alert counts match source records (whole analysis)", "Passed" if quality.get("rayhunter_inventory_reconciled") else "Failed"),
    ]
    return format_html(
        '<table class="table"><tbody>{}</tbody></table>',
        format_html_join("", "<tr><td>{}</td><td>{}</td></tr>", ((label, v) for label, v in rows)),
    )


def _am03_algorithm_table(rows):
    if not rows:
        return format_html('<p class="help">Detailed algorithm combinations unavailable for this selection.</p>')
    pairs = {}
    for r in rows:
        cipher = r["ciphering_algorithm"] if r["ciphering_algorithm"] is not None else "Unknown"
        integrity = r["integrity_prot_algorithm"] if r["integrity_prot_algorithm"] is not None else "Unknown"
        key = f"Cipher {cipher} / integrity {integrity}"
        pairs[key] = pairs.get(key, 0) + r["commands"]
    ordered = sorted(pairs.items(), key=lambda kv: -kv[1])
    return format_html(
        '<table class="table"><tbody>{}</tbody></table>',
        format_html_join("", "<tr><td>{}</td><td>{}</td></tr>", ((label, _fmt(v)) for label, v in ordered)),
    )


def _am03_technical(pop_a, pop_b, comp, module_version, am02_version, scope):
    rows = [
        ("Module version", module_version or "Unverified"),
        ("AM-02 dependency version", am02_version or "Unverified"),
        ("Analysis window start", scope.get("start", "Unverified")),
        ("Analysis window end (exclusive)", scope.get("end", "Unverified")),
        ("Plausibility window start", scope.get("plausible_start", "Unverified")),
        ("Plausibility window end", scope.get("plausible_end", "Unverified")),
    ]
    for label, pop in (("A", pop_a), ("B", pop_b)):
        rows += [(f"{key} ({label})", _fmt(pop[key])) for key in _AM03_POP_FIELDS]
    rows += [(key, _fmt(comp[key])) for key in _AM03_COMP_FIELDS]
    return format_html(
        '<table class="table"><tbody>{}</tbody></table>',
        format_html_join("", "<tr><td>{}</td><td>{}</td></tr>", ((label, v) for label, v in rows)),
    )


def _am03_limitations_list():
    return format_html(
        "<ul>{}</ul>",
        format_html_join("", "<li>{}</li>", ((text,) for text in AM03_METHODOLOGICAL_LIMITATIONS)),
    )


def _am03_section(country, pop_a, pop_b, comp, alg_rows, quality, module_version, am02_version, scope):
    title, text, color = _am03_status_banner(pop_b)
    overview = format_html(
        "<h4>Overview</h4>{}"
        '<div style="display:flex; gap:2em; flex-wrap:wrap; margin-top:1em;">'
        '<div><h5 style="margin-bottom:0.3em;">Encryption selected by the network</h5>{}</div>'
        '<div><h5 style="margin-bottom:0.3em;">Data coverage (profile A vs. B)</h5>{}</div>'
        "</div>"
        "<h4>How to interpret these results</h4>{}",
        _am03_metrics_grid(pop_b), _am03_distribution(pop_b), _am03_coverage_table(pop_a, pop_b), _am03_guidance_html(),
    )
    compare = format_html(
        "<h4>Compare with RayHunter</h4>{}"
        '<div style="display:flex; gap:2em; flex-wrap:wrap; margin-top:1em;">'
        '<div><h5 style="margin-bottom:0.3em;">Recording sessions with observations</h5>{}</div>'
        '<div><h5 style="margin-bottom:0.3em;">Investigation guidance</h5>{}</div></div>',
        _am03_comparison_cards(comp), _am03_session_table(comp), _am03_review_html(comp),
    )
    quality_block = format_html(
        "<h4>Data quality</h4>"
        '<div style="display:flex; gap:2em; flex-wrap:wrap; margin-top:1em;">'
        '<div><h5 style="margin-bottom:0.3em;">Network commands selecting no encryption</h5>{}</div>'
        '<div><h5 style="margin-bottom:0.3em;">Related RayHunter alerts</h5>{}</div></div>'
        "{}",
        _am03_date_table(comp["packet_temporal_counts"]), _am03_date_table(comp["alert_temporal_counts"]),
        _am03_quality_table(pop_b, quality),
    )
    technical_block = format_html(
        "{}"
        "<h5>Original algorithm identifiers</h5>{}"
        "<h5>Original date classifications -- network commands</h5>{}"
        "<h5>Original date classifications -- RayHunter alerts</h5>{}",
        _am03_technical(pop_a, pop_b, comp, module_version, am02_version, scope),
        _am03_algorithm_table(alg_rows),
        _am03_date_table(comp["packet_temporal_counts"], raw=True),
        _am03_date_table(comp["alert_temporal_counts"], raw=True),
    )
    return format_html(
        '<div style="border:1px solid #ccc; border-radius:4px; padding:1em; margin-bottom:1.5em;">'
        "<h3 style=\"margin-top:0;\">{}</h3>"
        '<div style="border-left:4px solid {}; background:#f6f6f6; padding:0.75em 1em; margin-bottom:1em;">'
        "<strong>{}</strong><div>{}</div></div>"
        "{}{}{}"
        '<details><summary>Technical results</summary>{}</details>'
        "</div>",
        country, color, title, text, overview, compare, quality_block, technical_block,
    )


def am03_country_overview_html(result):
    if not result or "summary" not in result:
        return format_html('<p class="help">No result yet.</p>')
    try:
        sanitized = _am03_sanitize(result)
    except (KeyError, ValueError) as exc:
        return format_html(
            '<p class="help">Could not build a country overview for this run ({}). '
            "This result itself may be inconsistent -- see the raw result below for the full, "
            "unprocessed output.</p>",
            str(exc),
        )

    scope = result.get("scope", {})
    module_version = sanitized.get("module_version")
    am02_version = sanitized.get("am02_version")
    s = sanitized["summary"]
    quality = {
        "packet_inventory_reconciled": s.get("packet_inventory_reconciled"),
        "rayhunter_inventory_reconciled": s.get("rayhunter_inventory_reconciled"),
    }

    pop_by_country = {}
    for row in sanitized["country_summary"]:
        pop_by_country.setdefault(row["country"], {})[row["population"]] = row
    comp_by_country = {row["country"]: row for row in sanitized["country_comparison"]}
    alg_by_country = {}
    for row in sanitized["algorithm_distribution"]:
        if row["population"] != "B":
            continue
        alg_by_country.setdefault(row["country"], []).append(row)

    global_pop_a = {key: s[f"{key}_a"] for key in _AM03_POP_FIELDS}
    global_pop_b = {key: s[f"{key}_b"] for key in _AM03_POP_FIELDS}
    global_comp = {key: s[key] for key in _AM03_COMP_FIELDS}
    global_comp["packet_temporal_counts"] = s.get("packet_temporal_counts", {})
    global_comp["alert_temporal_counts"] = s.get("alert_temporal_counts", {})
    global_alg = [r for r in sanitized["algorithm_distribution"] if r["population"] == "B"]

    sections = [
        _am03_section("All countries", global_pop_a, global_pop_b, global_comp, global_alg, quality, module_version, am02_version, scope)
    ]
    empty_comp = {key: 0 for key in _AM03_COMP_FIELDS}
    empty_comp["packet_temporal_counts"] = {}
    empty_comp["alert_temporal_counts"] = {}
    for country in sorted(pop_by_country):
        pops = pop_by_country[country]
        sections.append(
            _am03_section(
                country, pops["A"], pops["B"], comp_by_country.get(country, empty_comp),
                alg_by_country.get(country, []), quality, module_version, am02_version, scope,
            )
        )

    return format_html(
        "<div>{}"
        "<h4>Methodological limitations</h4>{}"
        "</div>",
        format_html_join("", "{}", ((sec,) for sec in sections)),
        _am03_limitations_list(),
    )
