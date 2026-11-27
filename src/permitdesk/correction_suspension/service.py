"""补正暂停认定服务入口。"""
from .adjudication import adjudicate


def correction_review(permits, clocks, offices, pauses, corrections, published, required, asof):
    """按张裁决补正记录并复算法定截止与逾期状态。"""
    return adjudicate(permits, clocks, offices, pauses, corrections, published, required, asof)


def correction_records(result):
    """把逐张裁决与逐单比对整理为可展示的证据行。"""
    records = []
    for row in result["decisions"]:
        records.append({
            "permit": row["permit"],
            "record": "补正暂停认定",
            "state": row["state"],
            "notice_issued": row["notice_issued"],
            "notice_deadline": row["notice_deadline"],
            "delivered": row["delivered"],
            "recorded": row["recorded"],
            "intake_version": row["intake_version"],
            "materials_complete": "是" if row["materials_complete"] else "否" if row["materials_complete"] is not None else "—",
            "revision_match": "是" if row["revision_match"] else "否" if row["revision_match"] is not None else "—",
            "backdatable": row["backdatable"],
            "applied": row["applied"],
            "pause_minutes": row["pause_minutes"],
            "published_minute": row["published_minute"],
            "published_overdue": row["published_overdue"],
            "findings": list(row["findings"]),
        })
    for row in result["permits"]:
        records.append({
            "permit": row["permit"],
            "record": "法定时钟复算",
            "state": "逾期" if row["current_overdue"] else "未逾期",
            "base_due": row["base_due"],
            "base_overdue": row["base_overdue"],
            "applied_pause": [list(span) for span in row["applied_pause"]],
            "applied_pause_minutes": row["applied_pause_minutes"],
            "current_due": row["current_due"],
            "current_overdue": row["current_overdue"],
            "overdue_changed": row["overdue_changed"],
            "due_retained": row["due_retained"],
            "shadow_due": row["shadow_due"],
            "shadow_overdue": row["shadow_overdue"],
            "shadow_differs": row["shadow_differs"],
            "frozen": row["frozen"],
        })
    return [*result["errors"], *records]
