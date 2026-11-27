import json
import pytest
from permitdesk.pipeline import run

def test_permit_full_result():
    packet=run()
    assert packet==run()
    assert len(packet["rows"])>=15 and len(packet["series"])==5 and len(packet["stages"])==6
    assert packet["stages"][-1]["records"][0]["passed"]
    json.dumps(packet,allow_nan=False)

def test_queue_capacity_and_material_decisions():
    smallest=run(1)
    ample=run(15)
    assert smallest["metrics"]["已安排复核"]==1
    assert ample["metrics"]["已安排复核"]>1
    assert smallest["stages"][-1]["records"][0]["digest"]!=ample["stages"][-1]["records"][0]["digest"]
    assert any(row["state"]=="通知补件" for row in ample["rows"])

def test_invalid_form_disposition_visible():
    entries=run()["stages"][0]["records"]
    assert {"同版冲突","已撤回","隔离","迟到更新"}<={record.get("state") for record in entries}

def test_bucket_sizes_match_observed_closure_volume():
    packet=run()
    audit=packet["stages"][-1]["records"][0]
    assert sum(point["value"] for point in packet["series"])==audit["observed"]
    assert audit["observed"]>0

def test_invalid_capacity_never_enters_scoring():
    for option in (0,101,False,"2"):
        with pytest.raises(ValueError,match="配额"): run(option)


def test_correction_suspension_recomputes_deadline_and_overdue():
    packet=run()
    records=packet["stages"][1]["records"]
    summary=next(row for row in records if row.get("record")=="补正暂停汇总")
    assert summary["暂停生效"]>=1 and summary["待核"]>=1 and summary["结论已发布·不回溯"]>=1
    recompute={row["permit"]:row for row in records if row.get("record")=="法定时钟复算"}
    # 按期送达且未被冻结点：复算后截止顺延、逾期状态可改判。
    applied=recompute["SC-215"]
    assert applied["applied_pause_minutes"]>0 and applied["current_due"]>applied["base_due"]
    assert applied["base_overdue"] and not applied["current_overdue"] and applied["overdue_changed"]
    # 已发布逾期结论 + 迟到补正：对外结论冻结，只有影子复算会改判。
    frozen=recompute["SC-222"]
    assert frozen["frozen"] and frozen["current_due"]==frozen["base_due"]
    assert frozen["current_overdue"] and frozen["shadow_differs"]
    assert frozen["shadow_overdue"] is False


def test_pending_and_missing_correction_rows_stay_quarantined():
    packet=run()
    records=packet["stages"][1]["records"]
    states={row.get("permit"):row.get("state") for row in records if row.get("record")=="补正暂停认定"}
    assert states["SC-209"]=="待核" and states["SC-218"]=="待核"
    assert states["SC-999"]=="无对应工单"
    assert any(row.get("state")=="迟到更新" for row in records)

