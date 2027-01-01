"""Real service flows in isolated databases; never touches installation data."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from authentication.permissions import Permission, effective_permissions, ROLE_CLERK
from core.errors import NotFound, PermissionDenied, ValidationError
from database.db_manager import Database
from database.schema import SCHEMA_SQL
from modules.filters import ReportFilter
from modules.services import build_services
from modules.welfare_rules import HIGH, MODERATE, LOW, INSUFFICIENT
from tests.conftest import RATINGS, recent
from tests.test_import import FakeClient, HEADER, SPREADSHEET_ID, row as sheet_row


def duty(services, clerk, code, day=3, hour=8, hours=8):
    start = recent(day, hour)
    end = start + timedelta(hours=hours)
    return services.duty.add_record(clerk, code, start.date(), start.strftime('%H:%M'),
                                    end.date(), end.strftime('%H:%M'), 'General Duty')


def response(services, clerk, code, day=3, hour=18, **ratings):
    when = recent(day, hour)
    return services.paper.submit(clerk, code, when.date(), when.strftime('%H:%M'),
                                  {**RATINGS, **ratings}, confirm_same_day=True)


def detail(services, admin, person):
    return services.welfare.details(admin, person)


def update(services, admin, person, status, notes='Follow-up reviewed and documented.', **kwargs):
    current = detail(services, admin, person)
    services.welfare.update_status(admin, current['case_id'], status, notes,
                                   expected_version=current['version'], **kwargs)
    return detail(services, admin, person)


def test_no_records_are_insufficient_and_no_demo_case(services, admin, person):
    result = services.welfare.refresh(admin)
    assert result['counts'] == dict(total=2, attention=0, high=0, pending=0, resolved=0)
    assert all(r['attention_level'] == INSUFFICIENT and r['case_id'] is None for r in result['rows'])
    assert services.welfare.filter_rows(result['rows']) == []
    assert len(services.welfare.filter_rows(result['rows'], show_all=True)) == 2


def test_normal_duties_are_low_without_voluntary_responses(services, admin, clerk, person):
    duty(services, clerk, person, day=4)
    duty(services, clerk, person, day=3)
    result = detail(services, admin, person)
    assert result['attention_level'] == LOW
    assert result['average_rest_minutes'] == 16 * 60
    assert result['latest_response'] is None and result['case_id'] is None


def test_one_normal_record_is_insufficient(services, admin, clerk, person):
    duty(services, clerk, person)
    assert detail(services, admin, person)['attention_level'] == INSUFFICIENT


def test_long_duty_boundary_and_existing_thresholds_win(services, admin, clerk, person):
    duty(services, clerk, person, hours=12)
    result = detail(services, admin, person)
    assert result['attention_level'] == MODERATE and result['long_duties'] == 1
    assert result['status'] == 'Pending' and '12h' in result['indicators'][0]['reason']
    # Welfare defaults must not change the existing Rest Analysis configuration.
    assert services.settings.get('long_duty_threshold_hours') is None
    assert not services.duty.list_records(admin, ReportFilter())[0]['is_long']
    services.settings.update(admin, {'long_duty_threshold_hours': 13})
    assert detail(services, admin, person)['attention_level'] == INSUFFICIENT


def test_short_rest_boundary_and_previous_duty_outside_window(services, admin, clerk, person):
    services.settings.update(admin, {'welfare_lookback_days': 3})
    duty(services, clerk, person, day=3, hour=18, hours=12)  # Outside lookback, ends at 06:00.
    duty(services, clerk, person, day=2, hour=13, hours=4)
    result = detail(services, admin, person)
    assert result['short_rests'] == 1 and result['average_rest_minutes'] == 7 * 60
    assert result['duty_count'] == 1 and result['attention_level'] == MODERATE


def test_exactly_eight_hours_rest_is_not_short(services, admin, clerk, person):
    duty(services, clerk, person, day=3, hour=16, hours=8)
    duty(services, clerk, person, day=2, hour=8, hours=4)
    assert detail(services, admin, person)['short_rests'] == 0


def test_multiple_duty_rest_categories_are_high(services, admin, clerk, person):
    duty(services, clerk, person, day=3, hour=8, hours=12)
    duty(services, clerk, person, day=2, hour=2, hours=4)
    result = detail(services, admin, person)
    assert result['attention_level'] == HIGH
    assert {e['kind'] for e in result['indicators']} == {'long_duty', 'short_rest'}


def test_repeated_long_duties(services, admin, clerk, person):
    for day in (6, 4, 2):
        duty(services, clerk, person, day=day, hours=12)
    result = detail(services, admin, person)
    assert result['attention_level'] == HIGH and 'repeated' in result['reason']


def test_repeated_short_rests(services, admin, clerk, person):
    for day, hour in ((5, 8), (5, 16), (5, 23), (4, 6)):
        duty(services, clerk, person, day=day, hour=hour, hours=3)
    result = detail(services, admin, person)
    assert result['short_rests'] == 3 and result['attention_level'] == HIGH


@pytest.mark.parametrize('ratings,expected', [({'sleep': 5, 'stress': 1}, INSUFFICIENT),
    ({'stress': 5}, MODERATE), ({'sleep': 1}, MODERATE), ({'fatigue': 5}, MODERATE)])
def test_questionnaire_scoring_directions_and_single_response(services, admin, clerk, person, ratings, expected):
    response(services, clerk, person, **ratings)
    assert detail(services, admin, person)['attention_level'] == expected


def test_repeated_fatigue_alone_is_moderate_then_duty_makes_high(services, admin, clerk, person):
    for day in (6, 4, 2):
        response(services, clerk, person, day=day, fatigue=5)
    result = detail(services, admin, person)
    assert result['attention_level'] == MODERATE and 'repeated' in result['reason']
    duty(services, clerk, person, day=3, hours=12)
    assert detail(services, admin, person)['attention_level'] == HIGH


def test_same_day_paper_and_sheets_do_not_inflate_repeat_count(services, admin, clerk, person):
    duty(services, clerk, person, hours=12)
    for hour in (8, 12, 18):
        response(services, clerk, person, day=2, hour=hour, fatigue=5)
    result = detail(services, admin, person)
    assert result['attention_level'] == MODERATE
    assert '1 distinct date' in result['reason']


def test_paper_and_online_sync_update_attention_and_deduplicate(services, admin, clerk, person):
    assert detail(services, admin, person)['attention_level'] == INSUFFICIENT
    response(services, clerk, person, fatigue=5)
    case_id = detail(services, admin, person)['case_id']
    services.settings.update(admin, {'sheets_spreadsheet_id': SPREADSHEET_ID})
    client = FakeClient([HEADER, sheet_row(when=recent(2, 18), ratings=(1, 5, 5, 1, 1))])
    assert services.sheets.sync(clerk, client=client).imported == 1
    result = detail(services, admin, person)
    assert len(result['indicators']) == 2 and result['case_id'] == case_id
    assert services.sheets.sync(clerk, client=client).duplicates == 1
    detail(services, admin, person)
    assert services.db.scalar('SELECT COUNT(*) FROM welfare_review_cases') == 1
    assert services.db.scalar('SELECT COUNT(*) FROM welfare_review_history') == 1


def test_full_workflow_resolved_retains_indicators_and_new_concern_reopens(services, admin, clerk, person):
    duty(services, clerk, person, day=4, hours=12)
    first = detail(services, admin, person)
    assert update(services, admin, person, 'In Review', assigned_reviewer_id=admin.user_id)['status'] == 'In Review'
    resolved = update(services, admin, person, 'Resolved')
    assert resolved['active_indicators'] and resolved['attention_level'] == MODERATE
    assert detail(services, admin, person)['status'] == 'Resolved'
    assert services.welfare.refresh(admin)['counts']['attention'] == 1
    response(services, clerk, person, day=2, fatigue=5)
    reopened = detail(services, admin, person)
    assert reopened['status'] == 'Pending' and reopened['case_id'] == first['case_id']
    events = services.welfare.history(admin, first['case_id'])
    assert [e['event_type'] for e in events] == ['Reopened', 'Review', 'Review', 'Detected']
    assert events[1]['reviewer_user_id'] == admin.user_id
    assert events[1]['previous_status'] == 'In Review' and events[1]['new_status'] == 'Resolved'
    assert json.loads(events[1]['evidence_json'])['indicators']


def test_resolved_high_is_never_filtered_out(services, admin, clerk, person):
    for day in (6, 4, 2):
        duty(services, clerk, person, day=day, hours=12)
    update(services, admin, person, 'Resolved')
    result = services.welfare.refresh(admin)
    visible = services.welfare.filter_rows(result['rows'])
    assert visible[0]['attention_level'] == HIGH and visible[0]['status'] == 'Resolved'
    assert result['counts']['high'] == 1


@pytest.mark.parametrize('notes', ['', 'done', '...............', 'aaaaaaaaaaaaaaaaaaaa', 'ok ok ok'])
def test_resolution_requires_meaningful_notes(services, admin, clerk, person, notes):
    duty(services, clerk, person, hours=12)
    with pytest.raises(ValidationError):
        update(services, admin, person, 'Resolved', notes)
    assert detail(services, admin, person)['status'] == 'Pending'


def test_invalid_status_and_assignment(services, admin, clerk, person):
    duty(services, clerk, person, hours=12)
    with pytest.raises(ValidationError):
        update(services, admin, person, 'Closed')
    with pytest.raises(ValidationError):
        update(services, admin, person, 'In Review', assigned_reviewer_id=clerk.user_id)


def test_clerk_cannot_read_or_update_cases_even_with_override(services, admin, clerk, person):
    duty(services, clerk, person, hours=12)
    current = detail(services, admin, person)
    assert Permission.WELFARE_VIEW not in effective_permissions(ROLE_CLERK, {'welfare.view': True})
    for action in (lambda: services.welfare.refresh(clerk), lambda: services.welfare.details(clerk, person),
                   lambda: services.welfare.history(clerk, current['case_id']),
                   lambda: services.welfare.update_status(clerk, current['case_id'], 'Resolved', 'Review completed and documented.', expected_version=current['version'])):
        with pytest.raises(PermissionDenied):
            action()


def test_scope_and_hidden_names_enforced_in_service(services, admin, clerk, person):
    duty(services, clerk, person, hours=12)
    case = detail(services, admin, person)
    scoped = replace(admin, unit_scope='Bravo Unit', permissions=admin.permissions - {Permission.PERSONNEL_VIEW_NAMES})
    assert all(r['display_name'] == '' for r in services.welfare.refresh(scoped)['rows'])
    hidden = replace(admin, permissions=admin.permissions - {Permission.PERSONNEL_VIEW_NAMES})
    assert all(r['display_name'] == '' for r in services.welfare.refresh(hidden)['rows'])
    with pytest.raises(NotFound):
        services.welfare.history(scoped, case['case_id'])
    with pytest.raises(NotFound):
        services.welfare.details(scoped, person)


def test_stale_version_cannot_resolve_new_evidence(services, admin, clerk, person):
    duty(services, clerk, person, hours=12)
    old = detail(services, admin, person)
    response(services, clerk, person, day=2, fatigue=5)
    with pytest.raises(ValidationError, match='changed'):
        services.welfare.update_status(admin, old['case_id'], 'Resolved', 'Follow-up completed and recorded.', expected_version=old['version'])
    assert detail(services, admin, person)['status'] == 'Pending'


def test_correction_and_deletion_invalidate_without_erasing_history(services, admin, clerk, person):
    record = duty(services, clerk, person, hours=12)
    current = detail(services, admin, person)
    services.duty.delete_record(clerk, record)
    after = detail(services, admin, person)
    assert after['attention_level'] == INSUFFICIENT and after['status'] == 'Pending'
    assert len(services.welfare.history(admin, current['case_id'])) == 1
    rid = response(services, clerk, person, fatigue=5)
    assert detail(services, admin, person)['attention_level'] == MODERATE
    services.db.execute('UPDATE wellbeing_responses SET fatigue=1 WHERE id=?', (rid,))
    assert detail(services, admin, person)['attention_level'] == INSUFFICIENT


def test_time_window_expiration_does_not_delete_case_history(services, admin, clerk, person):
    duty(services, clerk, person, day=2, hours=12)
    resolved = update(services, admin, person, 'Resolved')
    future = services.welfare.refresh(admin, now=datetime.now()+timedelta(days=31))
    assert next(r for r in future['rows'] if r['personnel_code'] == person)['status'] == 'Resolved'
    assert future['counts']['attention'] == 0
    assert len(services.welfare.history(admin, resolved['case_id'])) == 2


def test_status_and_history_rollback_together(services, admin, clerk, person, monkeypatch):
    duty(services, clerk, person, hours=12)
    current = detail(services, admin, person)
    def fail(*args, **kwargs):
        raise RuntimeError('simulated audit failure')
    monkeypatch.setattr(services.welfare, '_history_event', fail)
    with pytest.raises(RuntimeError):
        update(services, admin, person, 'In Review')
    assert services.db.scalar('SELECT status FROM welfare_review_cases WHERE id=?', (current['case_id'],)) == 'Pending'
    assert services.db.scalar('SELECT COUNT(*) FROM welfare_review_history') == 1


def test_history_is_append_only_and_persists_after_restart(services, admin, clerk, person):
    duty(services, clerk, person, hours=12)
    resolved = update(services, admin, person, 'Resolved')
    for sql in ('UPDATE welfare_review_history SET notes=?', 'DELETE FROM welfare_review_history WHERE notes<>?'):
        with pytest.raises(sqlite3.IntegrityError):
            services.db.execute(sql, ('tampered',))
    other = build_services(services.db.path)
    try:
        assert other.welfare.details(admin, person)['status'] == 'Resolved'
        assert len(other.welfare.history(admin, resolved['case_id'])) == 2
    finally:
        other.db.close()


def test_search_unit_priority_filters_and_active_totals(services, admin, clerk, person):
    duty(services, clerk, person, hours=12)
    rows = services.welfare.refresh(admin)['rows']
    assert services.welfare.filter_rows(rows, search='fictional one')[0]['personnel_code'] == person
    assert services.welfare.filter_rows(rows, unit='Bravo Unit') == []
    assert len(services.welfare.filter_rows(rows, level=MODERATE, status='Pending', unit='Alpha Unit')) == 1
    assert services.welfare.filter_rows(rows, search="' OR 1=1 --") == []
    services.personnel.set_active(admin, 'P-1002', False)
    assert services.welfare.refresh(admin)['counts']['total'] == 1


def test_existing_v1_migration_has_verified_backup_and_no_overwrites(tmp_path):
    path = tmp_path / 'legacy.db'
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.execute("INSERT INTO personnel(personnel_code,display_name,created_at,updated_at) VALUES('OLD-1','Keep Me','2020','2020')")
        conn.execute("INSERT INTO settings(key,value,updated_at) VALUES('long_duty_threshold_hours','16','2020')")
        conn.execute('PRAGMA user_version=1')
        conn.commit()
        before = list(conn.iterdump())
    db = Database(path)
    assert db.scalar('PRAGMA user_version') == 2
    assert db.scalar('SELECT display_name FROM personnel') == 'Keep Me'
    assert db.scalar('SELECT value FROM settings') == '16'
    assert not db.query('PRAGMA foreign_key_check')
    db.close()
    backups = list((tmp_path/'backups').glob('before_welfare_v2_*.db'))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as conn:
        assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert list(conn.iterdump()) == before
    db = Database(path)
    db.close()
    assert len(list((tmp_path/'backups').glob('before_welfare_v2_*.db'))) == 1


def test_cache_does_not_recalculate_on_repaint_and_does_invalidate(services, admin, clerk, person, monkeypatch):
    import modules.welfare_review as module
    original = module.evaluate
    calls = []
    def tracked(*args):
        calls.append(True)
        return original(*args)
    monkeypatch.setattr(module, 'evaluate', tracked)
    services.welfare.refresh(admin)
    services.welfare.refresh(admin)  # Warm cache includes case version marker.
    count = len(calls)
    for _ in range(10):
        services.welfare.refresh(admin)
    assert len(calls) == count
    response(services, clerk, person, fatigue=5)
    assert detail(services, admin, person)['attention_level'] == MODERATE
    assert len(calls) > count


def test_resolved_case_does_not_reopen_for_normal_response_or_lost_evidence(services, admin, clerk, person):
    record = duty(services, clerk, person, day=4, hours=12)
    update(services, admin, person, 'Resolved')
    response(services, clerk, person, day=2)
    assert detail(services, admin, person)['status'] == 'Resolved'
    services.duty.delete_record(clerk, record)
    current = detail(services, admin, person)
    assert current['status'] == 'Resolved' and not current['active_indicators']
    assert len(services.welfare.history(admin, current['case_id'])) == 2


def test_newly_corrected_concern_reopens_existing_case(services, admin, clerk, person):
    rid = response(services, clerk, person, fatigue=5)
    update(services, admin, person, 'Resolved')
    moment = recent(3, 18)
    services.wellbeing.correct_paper(clerk, rid, moment.date(), '18:00',
                                     {**RATINGS, 'fatigue': 5, 'stress': 5}, '', 'Correct transcription error')
    current = detail(services, admin, person)
    assert current['status'] == 'Pending'
    assert services.db.scalar('SELECT COUNT(*) FROM welfare_review_cases') == 1


def test_current_high_resolved_priority_leads_moderate_pending(services, admin, clerk, person):
    for day in (6, 4, 2):
        duty(services, clerk, person, day=day, hours=12)
    update(services, admin, person, 'Resolved')
    duty(services, clerk, 'P-1002', day=1, hours=12)
    rows = services.welfare.refresh(admin)['rows']
    assert rows[0]['personnel_code'] == person and rows[0]['attention_level'] == HIGH
    assert rows[1]['status'] == 'Pending'


def test_expired_session_cannot_open_or_modify_review(services, admin, clerk, person):
    from core.errors import SessionExpired
    duty(services, clerk, person, hours=12)
    current = detail(services, admin, person)
    admin.end()
    with pytest.raises(SessionExpired):
        services.welfare.details(admin, person)
    with pytest.raises(SessionExpired):
        services.welfare.update_status(admin, current['case_id'], 'Resolved',
                                       'Review follow-up was completed.', expected_version=current['version'])


def test_migration_aborts_if_backup_cannot_be_verified(tmp_path, monkeypatch):
    from database import welfare_migration
    path = tmp_path/'legacy.db'
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.execute('PRAGMA user_version=1')
    def fail(*args):
        raise OSError('Backup destination unavailable')
    monkeypatch.setattr(welfare_migration, 'backup_before_upgrade', fail)
    with pytest.raises(OSError):
        Database(path)
    with sqlite3.connect(path) as conn:
        assert conn.execute('PRAGMA user_version').fetchone()[0] == 1
        assert conn.execute("SELECT name FROM sqlite_master WHERE name='welfare_review_cases'").fetchone() is None


def test_welfare_history_survives_encrypted_backup_restore(services, admin, clerk, person, tmp_path):
    duty(services, clerk, person, hours=12)
    current = update(services, admin, person, 'Resolved')
    target = tmp_path/'with-welfare.pwpbak'
    services.backup.create(admin, str(target), 'welfare-backup-passphrase')
    services.backup.verify(admin, str(target), 'welfare-backup-passphrase')
    # Existing restore creates its own safety copy and closes/reopens the database.
    services.backup.restore(admin, str(target), 'welfare-backup-passphrase')
    assert detail(services, admin, person)['status'] == 'Resolved'
    assert len(services.welfare.history(admin, current['case_id'])) == 2
