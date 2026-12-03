from __future__ import annotations

from uuid import uuid4

from sqlalchemy.orm import Session

from ..audit import append_audit
from ..models import ResearchComment, ResearchRun, ReviewTask, RunComparison
from ..schemas import CommentCreate, ReviewTaskCreate, ReviewTaskUpdate, RunComparisonCreate
from .notifications import notify


def serialize_comment(item: ResearchComment) -> dict:
    return {"id": item.id, "runId": item.run_id, "author": item.author, "body": item.body, "createdAt": item.created_at}


def add_comment(db: Session, run: ResearchRun, payload: CommentCreate, actor: str) -> dict:
    body = payload.body.strip()
    if not body:
        raise ValueError("Comment cannot be blank")
    comment = ResearchComment(run_id=run.id, workspace=run.workspace, author=actor, body=body)
    db.add(comment)
    db.flush()
    append_audit(db, "research.comment_added", actor, run.id, {"comment_id": comment.id}, workspace=run.workspace)
    db.commit()
    return serialize_comment(comment)


def list_comments(db: Session, run: ResearchRun) -> list[dict]:
    return [serialize_comment(item) for item in db.query(ResearchComment).filter(ResearchComment.run_id == run.id, ResearchComment.workspace == run.workspace).order_by(ResearchComment.created_at).all()]


def serialize_task(item: ReviewTask) -> dict:
    return {"id": item.id, "runId": item.run_id, "title": item.title, "description": item.description, "status": item.status, "priority": item.priority, "assignee": item.assignee, "dueDate": item.due_date, "createdBy": item.created_by, "createdAt": item.created_at, "updatedAt": item.updated_at}


def create_task(db: Session, run: ResearchRun, payload: ReviewTaskCreate, actor: str) -> dict:
    task = ReviewTask(id=f"task_{uuid4().hex[:16]}", run_id=run.id, workspace=run.workspace, title=payload.title.strip(), description=payload.description.strip(), assignee=payload.assignee.strip(), priority=payload.priority, due_date=payload.due_date, created_by=actor)
    db.add(task)
    append_audit(db, "review.task_assigned", actor, run.id, {"task_id": task.id, "assignee": task.assignee, "priority": task.priority}, workspace=run.workspace)
    notify(db, run.workspace, "review.assigned", f"Review assigned: {task.title}", f"Assigned to {task.assignee} for {run.ticker}.", run.id, {"task_id": task.id, "assignee": task.assignee})
    db.commit()
    return serialize_task(task)


def list_tasks(db: Session, workspace: str, run_id: str | None = None) -> list[dict]:
    query = db.query(ReviewTask).filter(ReviewTask.workspace == workspace)
    if run_id:
        query = query.filter(ReviewTask.run_id == run_id)
    return [serialize_task(item) for item in query.order_by(ReviewTask.created_at.desc()).all()]


def update_task(db: Session, task: ReviewTask, payload: ReviewTaskUpdate, actor: str) -> dict:
    task.status = payload.status
    append_audit(db, "review.task_updated", actor, task.run_id, {"task_id": task.id, "status": task.status}, workspace=task.workspace)
    db.commit()
    return serialize_task(task)


def serialize_comparison(item: RunComparison) -> dict:
    return {"id": item.id, "name": item.name, "leftRunId": item.left_run_id, "rightRunId": item.right_run_id, "result": item.result, "createdBy": item.created_by, "createdAt": item.created_at}


def save_comparison(db: Session, left: ResearchRun, right: ResearchRun, payload: RunComparisonCreate, actor: str) -> dict:
    if left.id == right.id:
        raise ValueError("Choose two different runs for a saved comparison")
    result = compare_runs(left, right)
    item = RunComparison(id=f"comparison_{uuid4().hex[:16]}", workspace=left.workspace, name=payload.name.strip(), left_run_id=left.id, right_run_id=right.id, result=result, created_by=actor)
    db.add(item)
    append_audit(db, "research.comparison_saved", actor, left.id, {"comparison_id": item.id, "right_run_id": right.id}, workspace=left.workspace)
    db.commit()
    return serialize_comparison(item)


def list_comparisons(db: Session, workspace: str) -> list[dict]:
    return [serialize_comparison(item) for item in db.query(RunComparison).filter(RunComparison.workspace == workspace).order_by(RunComparison.created_at.desc()).all()]


def compare_runs(left: ResearchRun, right: ResearchRun) -> dict:
    if left.workspace != right.workspace:
        raise ValueError("Runs from different workspaces cannot be compared")
    if left.status != "succeeded" or right.status != "succeeded":
        raise ValueError("Only completed runs can be compared")
    left_agents = {agent.role: agent for agent in left.agent_outputs}
    right_agents = {agent.role: agent for agent in right.agent_outputs}
    changes = []
    for role in sorted(left_agents.keys() | right_agents.keys()):
        a, b = left_agents.get(role), right_agents.get(role)
        changes.append({"role": role, "leftStance": a.stance if a else None, "rightStance": b.stance if b else None, "leftConfidence": a.confidence if a else None, "rightConfidence": b.confidence if b else None, "confidenceDelta": (b.confidence - a.confidence) if a and b else None, "summaryChanged": bool(a and b and a.summary != b.summary)})
    left_metrics = {item["label"]: item["value"] for item in left.report.get("metrics", []) if isinstance(item, dict) and "label" in item}
    right_metrics = {item["label"]: item["value"] for item in right.report.get("metrics", []) if isinstance(item, dict) and "label" in item}
    return {"leftRunId": left.id, "rightRunId": right.id, "tickers": [left.ticker, right.ticker], "asOf": [left.as_of, right.as_of], "snapshots": [left.data_snapshot, right.data_snapshot], "costDeltaUsd": right.cost_usd - left.cost_usd, "metricChanges": [{"label": label, "left": left_metrics.get(label), "right": right_metrics.get(label)} for label in sorted(left_metrics.keys() | right_metrics.keys()) if left_metrics.get(label) != right_metrics.get(label)], "agentChanges": changes, "warning": "Metric values are source-formatted strings; compare the sealed evidence, not just displayed deltas."}
