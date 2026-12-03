from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime, timezone
from uuid import uuid4

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from ..audit import GENESIS_HASH, append_audit, verify_audit_chain
from ..config import settings
from ..models import AuditEvent, AuditExport, ResearchRun


def _paragraph(value: object, style: ParagraphStyle) -> Paragraph:
    from xml.sax.saxutils import escape
    return Paragraph(escape(str(value if value is not None else "—")), style)


def investment_committee_pdf(run: ResearchRun) -> bytes:
    output = io.BytesIO()
    document = SimpleDocTemplate(output, pagesize=A4, rightMargin=16 * mm, leftMargin=16 * mm, topMargin=16 * mm, bottomMargin=16 * mm, title=f"Abutron IC pack · {run.ticker} · {run.id}", author="Abutron Research")
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="Small", parent=styles["BodyText"], fontSize=7.5, leading=10, textColor=colors.HexColor("#465157"), alignment=TA_LEFT))
    story = [
        _paragraph("ABUTRON / INVESTMENT COMMITTEE", styles["Small"]),
        _paragraph(f"{run.ticker} research pack", styles["Title"]),
        _paragraph(run.report.get("summary", "No summary available."), styles["BodyText"]), Spacer(1, 6 * mm),
    ]
    metadata = [["Run", run.id], ["Workspace", run.workspace], ["Analyst", run.created_by], ["Status", run.status], ["Evidence as-of", run.as_of or run.created_at], ["Snapshot", run.data_snapshot], ["Provider / model", f"{run.provider} / {run.model}"], ["Estimated model cost", f"${run.cost_usd:.6f}"], ["Mode", "Research and simulation only · no live trading"]]
    table = Table([[_paragraph(a, styles["Small"]), _paragraph(b, styles["Small"])] for a, b in metadata], colWidths=[42 * mm, 126 * mm])
    table.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#eef1ed")), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#ccd3ce")), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 5)]))
    story.extend([table, Spacer(1, 7 * mm), _paragraph("Key metrics", styles["Heading2"])])
    metrics = [[_paragraph("Metric", styles["Small"]), _paragraph("Value", styles["Small"]), _paragraph("Period / basis", styles["Small"])]] + [[_paragraph(item.get("label"), styles["Small"]), _paragraph(item.get("value"), styles["Small"]), _paragraph(item.get("note"), styles["Small"])] for item in run.report.get("metrics", [])]
    if len(metrics) > 1:
        metric_table = Table(metrics, colWidths=[56 * mm, 36 * mm, 76 * mm], repeatRows=1)
        metric_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#153f35")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#ccd3ce")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story.append(metric_table)
    story.extend([Spacer(1, 7 * mm), _paragraph("Specialist committee", styles["Heading2"])])
    for agent in sorted(run.agent_outputs, key=lambda item: item.id):
        story.extend([_paragraph(f"{agent.display_name} · {agent.stance or agent.status} · {agent.confidence}%", styles["Heading3"]), _paragraph(agent.summary, styles["BodyText"]), _paragraph(f"Citations: {agent.source_ids} · {agent.input_tokens + agent.output_tokens} tokens · {agent.model}", styles["Small"]), Spacer(1, 3 * mm)])
    story.extend([PageBreak(), _paragraph("Evidence register", styles["Heading2"]), _paragraph("Every excerpt is content-hashed. Published/valid time describes when the evidence applied; recorded time describes when this system acquired it. Hashes provide integrity evidence, not source truth or completeness.", styles["BodyText"]), Spacer(1, 4 * mm)])
    for source in sorted(run.sources, key=lambda item: item.source_key):
        story.extend([_paragraph(f"[{source.source_key}] {source.title}", styles["Heading3"]), _paragraph(f"{source.locator} · published {source.published_at} · valid {source.valid_time or 'unknown'} · recorded {source.recorded_at}", styles["Small"]), _paragraph(source.url or "No external URL", styles["Small"]), _paragraph(f"SHA-256 {source.content_hash}", styles["Small"]), _paragraph(source.excerpt[:1800], styles["Small"]), Spacer(1, 4 * mm)])
    if run.approvals:
        story.extend([_paragraph("Review history", styles["Heading2"])])
        for approval in run.approvals:
            story.append(_paragraph(f"{approval.created_at} · {approval.actor} · {approval.decision} · {approval.note}", styles["BodyText"]))
    story.extend([Spacer(1, 6 * mm), _paragraph("Important: generated research support, not an investment recommendation. Deterministic or model-generated statements remain subject to analyst verification. Paper positions and orders are internal simulations; no external order route exists.", styles["Small"])])
    document.build(story)
    return output.getvalue()


def export_audit(db: Session, workspace: str, actor: str) -> dict:
    if not verify_audit_chain(db):
        raise ValueError("Audit export refused: hash-chain verification failed")
    events = db.query(AuditEvent).filter(AuditEvent.workspace == workspace).order_by(AuditEvent.id).all()
    body = json.dumps({"format": "abutron-audit-v1", "workspace": workspace, "exported_at": datetime.now(timezone.utc).isoformat(), "retention_days": settings.audit_export_retention_days, "events": [{"id": event.id, "event_type": event.event_type, "actor": event.actor, "run_id": event.run_id, "payload": event.payload, "previous_hash": event.previous_hash, "event_hash": event.event_hash, "created_at": event.created_at.isoformat()} for event in events]}, sort_keys=True, separators=(",", ":"), default=str).encode()
    digest = hashlib.sha256(body).hexdigest()
    chain_head = events[-1].event_hash if events else GENESIS_HASH
    key = f"{settings.audit_export_s3_prefix}/{workspace}/{datetime.now(timezone.utc).date()}/{uuid4().hex}.json"
    if not settings.audit_export_s3_bucket:
        raise ValueError("Configure AUDIT_EXPORT_S3_BUCKET before exporting; no local-only export is reported as external delivery")
    import boto3
    client = boto3.client("s3", region_name=settings.audit_export_s3_region, endpoint_url=settings.audit_export_s3_endpoint or None)
    client.put_object(Bucket=settings.audit_export_s3_bucket, Key=key, Body=body, ContentType="application/json", Metadata={"sha256": digest, "workspace": workspace, "chain-head": chain_head})
    location = f"s3://{settings.audit_export_s3_bucket}/{key}"
    record = AuditExport(id=f"audit_export_{uuid4().hex[:16]}", workspace=workspace, location=location, sha256=digest, event_count=len(events), chain_head=chain_head, created_by=actor)
    db.add(record)
    append_audit(db, "audit.exported_external", actor, payload={"location": location, "sha256": digest, "event_count": len(events), "chain_head": chain_head}, workspace=workspace)
    db.commit()
    return {"id": record.id, "location": location, "sha256": digest, "eventCount": len(events), "chainHead": chain_head, "createdAt": record.created_at}
