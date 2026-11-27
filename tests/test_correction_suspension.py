from types import SimpleNamespace

import pytest

from permitdesk.calendar_intervals.business_time import balance
from permitdesk.correction_suspension.adjudication import APPLIED, DENIED, FROZEN, NO_CASE, PENDING
from permitdesk.correction_suspension.service import correction_review


OFFICE = ((100, 200), (300, 400))
DISTRICT_OFFICE = {'东区': OFFICE}
REQUIRED = {'开挖': ('围挡图', '承诺书')}


def case(permit='X', opened=90, files=('围挡图',), version=1, work='开挖', district='东区'):
    return SimpleNamespace(permit=permit, opened=opened, files=files, version=version,
                           work=work, district=district)


def record(**changes):
    row = {'permit': 'X', 'notice_issued': 150, 'notice_deadline': 195, 'delivered': 190,
           'materials': ['承诺书'], 'intake_version': 1, 'recorded': 500}
    row.update(changes)
    return row


def clocks(cases, pauses=None):
    pauses = pauses or {}
    return {row.permit: balance(row.permit, row.opened, 500, 150, OFFICE, tuple(pauses.get(row.permit, ())))
            for row in cases}


def adjudicate(cases, records, published=None, pauses=None):
    return correction_review(cases, clocks(cases, pauses), DISTRICT_OFFICE, pauses or {},
                             records, published or [], REQUIRED, 500)


def test_timely_notice_and_delivery_suspend_the_clock():
    cases = [case()]
    result = adjudicate(cases, [record()])
    [decision] = result['decisions']
    [permit] = result['permits']
    assert decision['state'] == APPLIED and decision['applied']
    assert decision['pause_span'] == (150, 190) and decision['pause_minutes'] == 40
    base = clocks(cases)['X']
    assert permit['base_due'] == base.due and permit['current_due'] == base.due + 40
    assert permit['overdue_changed']


def test_late_correction_cannot_rewrite_published_overdue_conclusion():
    cases = [case()]
    published = [{'permit': 'X', 'published': 400, 'overdue': True, 'deadline': 350}]
    result = adjudicate(cases, [record(recorded=450)], published)
    [decision] = result['decisions']
    [permit] = result['permits']
    assert decision['state'] == FROZEN and decision['backdatable'] and not decision['applied']
    assert decision['published_overdue'] is True
    # 对外结论冻结在原截止；影子复算才会顺延。
    assert permit['current_due'] == permit['base_due'] and permit['current_overdue']
    assert permit['shadow_due'] == permit['base_due'] + 40 and permit['shadow_differs']
    assert result['effective_pauses']['X'] == ()


def test_late_correction_may_still_backdate_when_conclusion_was_not_overdue():
    cases = [case()]
    published = [{'permit': 'X', 'published': 400, 'overdue': False, 'deadline': 350}]
    result = adjudicate(cases, [record(recorded=450)], published)
    assert result['decisions'][0]['state'] == APPLIED
    assert result['permits'][0]['current_due'] == result['permits'][0]['base_due'] + 40


def test_incomplete_materials_stay_pending_and_keep_original_due():
    cases = [case(files=())]
    result = adjudicate(cases, [record(materials=[])])
    [decision] = result['decisions']
    [permit] = result['permits']
    assert decision['state'] == PENDING and not decision['applied']
    assert '材料不齐' in decision['findings'][0]
    assert permit['current_due'] == permit['base_due'] and not permit['overdue_changed']
    assert result['effective_pauses']['X'] == ()


def test_revision_mismatch_stays_pending():
    cases = [case(version=1)]
    result = adjudicate(cases, [record(intake_version=2)])
    [decision] = result['decisions']
    assert decision['state'] == PENDING and decision['revision_match'] is False
    assert '受理修订' in decision['findings'][0]
    assert result['permits'][0]['current_due'] == result['permits'][0]['base_due']


def test_notice_after_statutory_deadline_is_denied():
    cases = [case()]
    # 原法定截止为 350；告知晚于截止。
    result = adjudicate(cases, [record(notice_issued=360, notice_deadline=390, delivered=380)])
    [decision] = result['decisions']
    assert decision['state'] == DENIED and '晚于法定时限' in decision['findings'][0]
    assert result['effective_pauses']['X'] == ()


def test_delivery_later_than_deadline_is_denied():
    cases = [case()]
    result = adjudicate(cases, [record(notice_deadline=180, delivered=190)])
    [decision] = result['decisions']
    assert decision['state'] == DENIED and '逾期送达' in decision['findings'][0]


def test_rerunning_same_batch_does_not_double_count_pause_minutes():
    cases = [case()]
    one = adjudicate(cases, [record(recorded=480)])
    twice = adjudicate(cases, [record(recorded=480), record(recorded=495)])
    assert len(twice['decisions']) == 1  # 同签名去重
    assert twice['permits'][0]['applied_pause_minutes'] == one['permits'][0]['applied_pause_minutes'] == 40
    assert twice['permits'][0]['current_due'] == one['permits'][0]['current_due']


def test_overlapping_distinct_batches_union_without_double_count():
    cases = [case()]
    records = [record(notice_issued=150, delivered=180, recorded=480),
               record(notice_issued=160, delivered=200, notice_deadline=205, recorded=490)]
    result = adjudicate(cases, records)
    [permit] = result['permits']
    # 150–200 的并集是 50 分钟，不是 30+40。
    assert permit['applied_pause'] == ((150, 200),)
    assert permit['applied_pause_minutes'] == 50


def test_future_and_missing_records_are_isolated():
    cases = [case()]
    result = adjudicate(cases, [record(recorded=900), record(permit='无此单')])
    assert result['decisions'][0]['state'] == NO_CASE
    assert any(row['state'] == '迟到更新' for row in result['errors'])


def test_malformed_record_is_isolated_not_fatal():
    cases = [case()]
    good = record()
    bad = {'permit': 'X', 'notice_issued': 190, 'notice_deadline': 180, 'delivered': 185,
           'materials': [], 'intake_version': 1, 'recorded': 500}
    result = adjudicate(cases, [good, bad])
    assert [row['state'] for row in result['decisions']] == [APPLIED]
    assert any(row['state'] == '隔离' for row in result['errors'])


def test_missing_calendar_blocks_notice_check():
    cases = [case(district='偏远新区')]
    result = correction_review(cases, clocks(cases), {}, {}, [record()], [], REQUIRED, 500)
    [decision] = result['decisions']
    assert decision['state'] == PENDING and '日历覆盖不足' in decision['findings'][0]


def test_frozen_permit_anchors_to_published_deadline_not_base():
    cases = [case()]
    published = [{'permit': 'X', 'published': 400, 'overdue': True, 'deadline': 345}]
    result = adjudicate(cases, [record(recorded=450)], published)
    [permit] = result['permits']
    # 对外结论冻结在已发布的 345，而非基础复算的 350。
    assert permit['current_due'] == 345 and permit['current_overdue']


def test_record_order_and_cases_order_do_not_change_result():
    cases = [case('A'), case('B', opened=95)]
    records = [record(permit='B', notice_issued=150, delivered=175, recorded=480),
               record(permit='A', notice_issued=150, delivered=175, recorded=480)]
    forward = adjudicate(cases, records)
    backward = adjudicate(cases[::-1], records[::-1])
    assert forward['permits'] == backward['permits']
    assert forward['effective_pauses'] == backward['effective_pauses']
