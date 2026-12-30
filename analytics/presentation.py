"""Country-level HTML presentation for analysis results shown in the admin.

AM-01's raw result (see analytics/modules/dataset_integrity.py) is a single
flat JSON blob: one summary for every requested sensor, plus a `by_sensor`
list and a flat `issues` list. That's correct and complete, but not what a
reader wants to look at -- the data scientist specifically asked for a
country-level overview instead of a long JSON dump (see the AM-01 v0.2
frontend prototype under docs/analytics -- "Overview / Data quality /
Technical results" tabs). This module regroups the engine's own already-
computed per-sensor numbers by country and renders them as HTML tables,
without re-running or second-guessing the engine's math.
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
    "capture_coverage_pct": "Capture coverage %",
    "packet_reconciliation_pct": "Packet reconciliation %",
}

_AM01_ISSUE_LABELS = {
    "missing_capture": "Session never produced a capture",
    "capture_not_completed": "Capture exists but isn't marked done",
    "empty_capture": "Capture completed with 0 stored packets",
    "missing_reported_count": "No sensor-reported packet count to check against",
    "packet_count_mismatch": "Stored packet count != sensor-reported count",
    "sensor_mismatch": "Capture's packets reference an unexpected sensor_id",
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
    """Returns {country_label: {"totals": {...}, "issue_counts": {...}}}."""
    groups = {}
    for row in by_sensor:
        label = sensor_countries.get(row["sensor_id"], "Unassigned")
        bucket = groups.setdefault(label, {"totals": dict.fromkeys(_AM01_COUNT_FIELDS, 0), "issue_counts": {}})
        for field in _AM01_COUNT_FIELDS:
            bucket["totals"][field] += row.get(field, 0) or 0
    for row in issues:
        label = sensor_countries.get(row.get("sensor_id"), "Unassigned")
        bucket = groups.setdefault(label, {"totals": dict.fromkeys(_AM01_COUNT_FIELDS, 0), "issue_counts": {}})
        issue = row["issue"]
        bucket["issue_counts"][issue] = bucket["issue_counts"].get(issue, 0) + 1
    for bucket in groups.values():
        bucket["totals"] = _recompute_percentages(bucket["totals"])
    return groups


def _pct_bar(linked_pct):
    if linked_pct is None:
        return format_html('<p class="help">No monitoring sessions in scope.</p>')
    linked_pct = max(0.0, min(100.0, linked_pct))
    return format_html(
        '<div style="background:#e8e8e8; border-radius:3px; overflow:hidden; height:16px; width:100%; max-width:320px;">'
        '<div style="background:#79aec8; height:100%; width:{}%;"></div>'
        "</div>"
        '<p class="help">{}% of monitoring sessions have a linked capture.</p>',
        round(linked_pct, 1),
        round(linked_pct, 1),
    )


def _headline_grid(totals):
    cells = [
        ("Capture coverage", totals["capture_coverage_pct"], "%"),
        ("Packet reconciliation", totals["packet_reconciliation_pct"], "%"),
        ("Monitoring sessions", totals["monitoring_sessions"], ""),
        ("Missing captures", totals["missing_captures"], ""),
    ]
    return format_html_join(
        "",
        '<div style="display:inline-block; min-width:160px; margin:0 1.5em 0.5em 0;">'
        '<div style="font-size:1.6em; font-weight:600;">{}{}</div>'
        '<div class="help">{}</div></div>',
        ((("—" if value is None else value), suffix, label) for label, value, suffix in cells),
    )


def _issue_table(issue_counts):
    if not issue_counts:
        return format_html('<p class="help">No data-quality issues found in this scope.</p>')
    rows = sorted(issue_counts.items(), key=lambda kv: -kv[1])
    return format_html(
        '<table class="table"><thead><tr><th>Issue</th><th>Count</th></tr></thead><tbody>{}</tbody></table>',
        format_html_join(
            "",
            "<tr><td>{}</td><td>{}</td></tr>",
            ((_AM01_ISSUE_LABELS.get(issue, issue), count) for issue, count in rows),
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
        return format_html("<p class=\"help\">No result yet.</p>")

    sensor_ids = [row["sensor_id"] for row in result["by_sensor"]]
    sensor_countries = {
        s.pk: _country_label(s)
        for s in Sensor.objects.filter(pk__in=sensor_ids).select_related("country")
    }
    groups = _group_by_country(result["by_sensor"], result.get("issues", []), sensor_countries)

    sections = []
    for country in sorted(groups):
        bucket = groups[country]
        sections.append(
            format_html(
                '<div style="border:1px solid #ccc; border-radius:4px; padding:1em; margin-bottom:1.5em;">'
                "<h3 style=\"margin-top:0;\">{}</h3>"
                "<h4>Overview</h4>{}{}"
                "<h4>Data quality</h4>{}"
                '<details><summary>Technical results</summary>{}</details>'
                "</div>",
                country,
                _headline_grid(bucket["totals"]),
                _pct_bar(bucket["totals"]["capture_coverage_pct"]),
                _issue_table(bucket["issue_counts"]),
                _technical_table(bucket["totals"]),
            )
        )

    return format_html(
        "<div>{}"
        "<h4>What should I know before continuing?</h4>{}"
        "</div>",
        format_html_join("", "{}", ((s,) for s in sections)),
        _limitations_list(),
    )
