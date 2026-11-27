"""按张裁决补正送达证据能否回溯法定计时。

业务口径：

* 补正告知在法定时限内发出、材料按期送达的，告知到送达之间的时间从法定
  计时中扣除（暂停生效）。
* 已经对外发布的逾期结论不能被迟到的补正记录改写：补正记录入账晚于逾期
  结论发布，送达证据虽可回溯，但不改写已发布结论，只留作影子复算。
* 材料不齐或送达凭据与受理修订对不上的，留在待核，暂停不生效并沿用原截止。
* 同一工单补齐同一批材料重跑，按签名去重，暂停分钟只取并集，不重复累计。

同一工单有多条补正记录时按告知时点顺序逐条裁决：前一条生效的暂停会延长
后一条核对告知时限所用的法定截止；影子复算与生效复算分别累计。
"""
from collections import defaultdict

from ..calendar_intervals.business_time import balance, intersect, normalize
from .contracts import CorrectionRecord


# 认定状态
PENDING = '待核'
DENIED = '不予暂停'
FROZEN = '结论已发布·不回溯'
APPLIED = '暂停生效'
NO_CASE = '无对应工单'


def merge(*groups):
    """合并暂停区间取并集；空段跳过，重叠段只计一次。"""
    joined = [tuple(span) for group in groups for span in group]
    joined = [span for span in joined if len(span) == 2 and span[0] < span[1]]
    return normalize(joined) if joined else ()


def _published_index(raw, asof):
    index = {}
    errors = []
    for row in raw:
        try:
            permit = row["permit"]
            permit = permit.strip() if isinstance(permit, str) else permit
            published = row["published"]
            overdue = row["overdue"]
            deadline = row.get("deadline")
        except (KeyError, TypeError, AttributeError) as error:
            errors.append({"record": "补正暂停认定", "state": "隔离", "kind": "结论",
                           "permit": row.get("permit", "未知申请") if isinstance(row, dict) else "未知申请",
                           "reason": f"缺少可用的业务字段 {error}"})
            continue
        if not isinstance(permit, str) or not permit.strip():
            errors.append({"record": "补正暂停认定", "state": "隔离", "kind": "结论",
                           "permit": "未知申请", "reason": "已发布结论的单号缺失"})
            continue
        if type(published) is not int or not 0 <= published <= 50000:
            errors.append({"record": "补正暂停认定", "state": "隔离", "kind": "结论",
                           "permit": permit, "reason": "结论发布分钟越界"})
            continue
        if type(overdue) is not bool:
            errors.append({"record": "补正暂停认定", "state": "隔离", "kind": "结论",
                           "permit": permit, "reason": "已发布结论的逾期标记须为布尔值"})
            continue
        if deadline is not None and (type(deadline) is not int or not 0 <= deadline <= 50000):
            errors.append({"record": "补正暂停认定", "state": "隔离", "kind": "结论",
                           "permit": permit, "reason": "已发布截止分钟越界"})
            continue
        if published > asof:
            continue
        current = index.get(permit)
        if current is None or published > current["published"]:
            index[permit] = {"permit": permit, "published": published, "overdue": overdue, "deadline": deadline}
    return index, errors


def visible_records(raw, asof):
    """只收截面可见的补正记录，按签名去重保留最早入账一条。"""
    errors = []
    dedup = {}
    order = []
    for row in raw:
        try:
            record = CorrectionRecord.parse(row)
        except ValueError as error:
            errors.append({"record": "补正暂停认定", "state": "隔离", "kind": "补正",
                           "permit": row.get("permit", "未知申请") if isinstance(row, dict) else "未知申请",
                           "reason": str(error)})
            continue
        if record.recorded > asof:
            errors.append({"record": "补正暂停认定", "state": "迟到更新", "kind": "补正",
                           "permit": record.permit, "seen": record.recorded})
            continue
        key = record.signature()
        if key not in dedup:
            dedup[key] = record
            order.append(key)
        elif record.recorded < dedup[key].recorded:
            dedup[key] = record
    return [dedup[key] for key in order], errors


def _materials(case, record, required):
    need = set(required.get(case.work, required.get("其他", ())))
    have = set(case.files) | set(record.materials)
    missing = tuple(sorted(need - have))
    return (not missing), missing


def _recompute(case, base, pause, office, asof):
    account = balance(case.permit, case.opened, asof, base.allowed, office, merge(pause, ()))
    return {"due": account.due, "remaining": account.remaining, "overdue": account.overdue}


def _docked_minutes(spans, office):
    """暂停段落在办公时段内的分钟数，即真正扣减法定计时的分钟。"""
    if not spans:
        return 0
    return sum(stop - start for start, stop in intersect(normalize(spans), normalize(office)))


def _decide_one(permit, case, record, base, operative_due, published, required):
    if case is None or base is None:
        return {
            "permit": permit, "state": NO_CASE,
            "notice_issued": record.notice_issued, "notice_deadline": record.notice_deadline,
            "delivered": record.delivered, "recorded": record.recorded,
            "intake_version": record.intake_version, "materials": record.materials,
            "materials_complete": None, "missing_materials": (), "revision_match": None,
            "notice_within_limit": None, "delivered_on_time": None,
            "backdatable": False, "applied": False,
            "published_minute": None, "published_overdue": None,
            "pause_span": None, "pause_minutes": 0,
            "findings": ("截面没有对应的有效工单",),
        }

    complete, missing = _materials(case, record, required)
    revision_match = record.intake_version == case.version
    within = operative_due is not None and record.notice_issued <= operative_due
    on_time = record.delivered <= record.notice_deadline

    findings = []
    if not complete:
        findings.append("材料不齐：" + "、".join(missing))
    if not revision_match:
        findings.append(f"送达凭据修订 {record.intake_version} 与受理修订 {case.version} 不符")
    if record.notice_issued < case.opened:
        findings.append("补正告知早于收件")
    if operative_due is None:
        findings.append("日历覆盖不足，无法核对告知时限")
    elif not within:
        findings.append("补正告知晚于法定时限")
    if not on_time:
        findings.append("材料逾期送达")

    if not complete or not revision_match or record.notice_issued < case.opened or operative_due is None:
        state = PENDING
    elif not within or not on_time:
        state = DENIED
    else:
        pub = published.get(permit)
        if pub is not None and pub["overdue"] and record.recorded > pub["published"]:
            state = FROZEN
            findings.append("补正记录晚于已发布逾期结论，不得改写")
        else:
            state = APPLIED

    pub = published.get(permit)
    backdatable = state in (APPLIED, FROZEN)
    return {
        "permit": permit, "state": state,
        "notice_issued": record.notice_issued, "notice_deadline": record.notice_deadline,
        "delivered": record.delivered, "recorded": record.recorded,
        "intake_version": record.intake_version, "materials": record.materials,
        "materials_complete": complete, "missing_materials": missing,
        "revision_match": revision_match,
        "notice_within_limit": within, "delivered_on_time": on_time,
        "backdatable": backdatable, "applied": state == APPLIED,
        "published_minute": pub["published"] if pub else None,
        "published_overdue": pub["overdue"] if pub else None,
        "pause_span": (record.notice_issued, record.delivered) if backdatable else None,
        "pause_minutes": (record.delivered - record.notice_issued) if backdatable else 0,
        "findings": tuple(findings),
    }


def adjudicate(permits, clocks, offices, base_pauses, records_raw, published_raw, required, asof):
    """逐张裁决，并按认定结果复算法定时钟与逾期状态。

    ``offices`` 是辖区到办公时段的映射，用于复算扣除补正暂停后的法定分钟。
    返回 ``decisions``（逐张）、``permits``（逐单复算比对）与可继续下传的
    生效暂停 ``effective_pauses``。
    """
    cases = {row.permit: row for row in permits}
    published, errors = _published_index(published_raw, asof)
    records, record_errors = visible_records(records_raw, asof)
    errors.extend(record_errors)

    by_permit = defaultdict(list)
    for record in records:
        by_permit[record.permit].append(record)

    decisions = []
    applied_spans = defaultdict(list)
    shadow_spans = defaultdict(list)
    for permit in sorted(set(by_permit) | set(cases)):
        case = cases.get(permit)
        base = clocks.get(permit)
        office = offices.get(case.district, ()) if case else ()
        baseline_pause = tuple(base_pauses.get(permit, ()))
        applied_running = list(baseline_pause)
        shadow_running = list(baseline_pause)
        for record in sorted(by_permit.get(permit, ()),
                             key=lambda item: (item.notice_issued, item.delivered, item.materials, item.recorded)):
            operative_due = _recompute(case, base, applied_running, office, asof)["due"] if case else None
            row = _decide_one(permit, case, record, base, operative_due, published, required)
            row["operative_due_at_notice"] = operative_due
            decisions.append(row)
            span = row["pause_span"]
            if span is not None:
                shadow_spans[permit].append(span)
                if row["applied"]:
                    applied_running.append(span)
                    applied_spans[permit].append(span)

    permit_rows = []
    effective_pauses = {}
    touched = {row["permit"] for row in decisions}
    frozen_permits = {row["permit"] for row in decisions if row["state"] == FROZEN}
    for permit in sorted(cases):
        case = cases[permit]
        base = clocks[permit]
        office = offices.get(case.district, ())
        applied_merge = merge(tuple(base_pauses.get(permit, ())), applied_spans.get(permit, ()))
        shadow_merge = merge(tuple(base_pauses.get(permit, ())), shadow_spans.get(permit, ()))
        effective_pauses[permit] = applied_merge
        if permit not in touched:
            continue  # 无补正证据，不在本节重复列出
        shadow = _recompute(case, base, shadow_merge, office, asof)
        pub_entry = published.get(permit)
        if permit in frozen_permits:
            # 对外逾期结论冻结：生效截止取已发布结论，迟到的补正只进影子复算。
            current_due = pub_entry["deadline"] if pub_entry and pub_entry["deadline"] is not None else base.due
            current_overdue = pub_entry["overdue"] if pub_entry else base.overdue
        else:
            current = _recompute(case, base, applied_merge, office, asof)
            current_due, current_overdue = current["due"], current["overdue"]
        shadow_differs = (shadow["overdue"] != current_overdue) or (shadow["due"] != current_due)
        correction_applied = merge(applied_spans.get(permit, ()), ())
        permit_rows.append({
            "permit": permit,
            "district": case.district,
            "opened": case.opened,
            "allowed": base.allowed,
            "base_due": base.due,
            "base_overdue": base.overdue,
            "applied_pause": correction_applied,
            "effective_pause": applied_merge,
            "applied_pause_minutes": _docked_minutes(correction_applied, office),
            "current_due": current_due,
            "current_overdue": current_overdue,
            "overdue_changed": current_overdue != base.overdue or current_due != base.due,
            "due_retained": current_due == base.due and current_overdue == base.overdue,
            "shadow_due": shadow["due"] if shadow_differs else None,
            "shadow_overdue": shadow["overdue"] if shadow_differs else None,
            "shadow_differs": shadow_differs,
            "frozen": permit in frozen_permits,
        })

    return {
        "asof": asof,
        "decisions": decisions,
        "permits": permit_rows,
        "errors": errors,
        "effective_pauses": effective_pauses,
        "published": {key: value for key, value in sorted(published.items())},
        "counts": _counts(decisions),
    }

def _counts(decisions):
    counts = defaultdict(int)
    for row in decisions:
        counts[row["state"]] += 1
    return dict(sorted(counts.items()))
