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
