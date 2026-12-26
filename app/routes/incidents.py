"""Incident CRUD, map points, hotspots, analytics, import and export."""
from __future__ import annotations

import logging
from datetime import datetime

from flask import Response, jsonify, request

from .. import analytics, exporter, importer
from .. import incidents as repo
from ..filters import IncidentFilter
from ..validation import ValidationError, valid_coordinate_pair, validate_incident
from .common import body_json, bp, error, run_hotspots, svc

log = logging.getLogger("sps.api")


@bp.get("/incidents")
def list_incidents():
    flt = IncidentFilter.from_args(request.args)
    try:
        limit = max(1, min(500, int(request.args.get("limit", 50))))
        offset = max(0, int(request.args.get("offset", 0)))
    except ValueError:
        return error("invalid_paging", "limit and offset must be integers.")
    total, items = repo.list_incidents(svc().db, flt, request.args.get("sort", "event_desc"), limit, offset)
    return jsonify(total=total, limit=limit, offset=offset, items=items)


@bp.post("/incidents")
def create_incident():
    data = validate_incident(body_json())
    incident = repo.create(svc().db, data, source="user")
    log.info("incident created %s", incident["ref"])
    return jsonify(incident), 201


@bp.get("/incidents/<int:incident_id>")
def get_incident(incident_id: int):
    return jsonify(repo.get(svc().db, incident_id))


@bp.patch("/incidents/<int:incident_id>")
def update_incident(incident_id: int):
    data = validate_incident(body_json(), partial=True)
    incident = repo.update(svc().db, incident_id, data)
    log.info("incident updated %s", incident["ref"])
    return jsonify(incident)


@bp.patch("/incidents/<int:incident_id>/status")
def update_status(incident_id: int):
    payload = body_json()
    if not isinstance(payload, dict) or set(payload) != {"status"}:
        raise ValidationError({"status": "Send only the status field."})
    data = validate_incident(payload, partial=True)
    return jsonify(repo.update(svc().db, incident_id, data))


@bp.delete("/incidents/<int:incident_id>")
def delete_incident(incident_id: int):
    if request.args.get("confirm") != "yes":
        return error("confirmation_required", "Deletion must be confirmed (confirm=yes).", 400)
    incident = repo.get(svc().db, incident_id)
    repo.delete(svc().db, incident_id)
    log.info("incident deleted %s", incident["ref"])
    return jsonify(deleted=incident_id, ref=incident["ref"])


@bp.get("/map/points")
def map_points():
    flt = IncidentFilter.from_args(request.args)
    pts = repo.points(svc().db, flt)
    plotted = [p for p in pts if p["latitude"] is not None and valid_coordinate_pair(p["latitude"], p["longitude"])]
    return jsonify(points=plotted, total=len(pts), plotted=len(plotted), without_coords=len(pts) - len(plotted))


@bp.get("/hotspots")
def hotspots():
    flt = IncidentFilter.from_args(request.args)
    return jsonify(run_hotspots(flt, request.args))


@bp.get("/analytics/summary")
def analytics_summary():
    flt = IncidentFilter.from_args(request.args)
    result = run_hotspots(flt, request.args)
    data = analytics.summary(svc().db, flt, result)
    data["database_total"] = repo.counts(svc().db)["total"]
    return jsonify(data)


@bp.get("/export")
def export():
    fmt = request.args.get("format", "csv").lower()
    if fmt not in ("csv", "json"):
        return error("invalid_format", "format must be csv or json.")
    flt = IncidentFilter.from_args(request.args)
    records = repo.all_matching(svc().db, flt, sort=request.args.get("sort", "event_desc"))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if fmt == "csv":
        body, mime = exporter.to_csv(records), "text/csv; charset=utf-8"
    else:
        body, mime = exporter.to_json(records, flt.describe()), "application/json; charset=utf-8"
    return Response(body, content_type=mime, headers={
        "Content-Disposition": f'attachment; filename="smart-policing-incidents-{stamp}.{fmt}"',
        "X-Record-Count": str(len(records))})


@bp.post("/import/preview")
def import_preview():
    upload = request.files.get("file")
    if upload is None:
        return error("no_file", "Choose a CSV or JSON file to import.")
    raw = upload.read()
    if not raw:
        return error("empty_file", "The uploaded file is empty.")
    try:
        return jsonify(importer.preview(upload.filename, raw))
    except importer.ImportError_ as exc:
        return error("import_invalid", str(exc), 422)


@bp.post("/import/commit")
def import_commit():
    payload = body_json()
    try:
        result = importer.commit(svc().db, str(payload.get("token", "")), payload.get("mapping") or {},
                                 dry_run=bool(payload.get("dry_run")))
    except importer.ImportError_ as exc:
        return error("import_invalid", str(exc), 422)
    log.info("import %s: %s valid, %s rejected", "dry-run" if result["dry_run"] else "commit",
             result["valid_rows"], result["rejected_rows"])
    return jsonify(result)
