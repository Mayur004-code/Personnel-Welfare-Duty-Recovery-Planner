"""Permission-checked welfare calculations, persistent lifecycle and append-only reviews."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta

from authentication.permissions import Permission
from core import validation
from core.errors import NotFound, ValidationError
from modules.base import Service, now_stored
from modules.filters import ReportFilter
from modules.welfare_rules import HIGH, LEVELS, STATUSES, evaluate

SETTING_KEYS = ('welfare_lookback_days', 'welfare_high_stress_rating', 'welfare_poor_sleep_rating',
                'welfare_min_duties', 'welfare_min_response_days', 'long_duty_threshold_hours',
                'min_rest_threshold_hours', 'repeat_indicator_count', 'high_fatigue_rating',
                'concern_higher_from')


class WelfareReviewService(Service):
    def __init__(self, db, audit, settings, duty, wellbeing):
        super().__init__(db, audit)
        self.settings, self.duty, self.wellbeing = settings, duty, wellbeing
        self._cache_key = None
        self._cache = None

    def revision(self, session):
        self._require(session, Permission.WELFARE_VIEW)
        return self.db.scalar('SELECT revision FROM welfare_data_revision WHERE id=1')

    def thresholds(self, session):
        self._require(session, Permission.WELFARE_VIEW)
        values = self.settings.get_many(SETTING_KEYS)
        # Existing configured thresholds always win; blank values retain their
        # original meaning for Rest Analysis, while this module uses requested defaults.
        values['long_duty_threshold_hours'] = values['long_duty_threshold_hours'] or 12.0
        values['min_rest_threshold_hours'] = values['min_rest_threshold_hours'] or 8.0
        return values

    def _history_event(self, case, old, new, session, notes, kind, snapshot, stamp):
        self.db.execute('''INSERT INTO welfare_review_history
            (case_id,personnel_id,previous_status,new_status,reviewer_user_id,reviewer_username,
             notes,occurred_at,event_type,evidence_json) VALUES(?,?,?,?,?,?,?,?,?,?)''',
            (case['id'], case['personnel_id'], old, new, session.user_id if session else None,
             session.username if session else 'system', notes, stamp, kind, json.dumps(snapshot)))

    def refresh(self, session, *, now=None, force=False):
        """Reconcile one case per person. Cache only until input revision/day changes.

        One transaction locks the consistent input snapshot and lifecycle changes.
        Run on a worker-owned connection when called by the UI.
        """
        self._require(session, Permission.WELFARE_VIEW)
        now = now or datetime.now()
        stamp = validation.to_stored(now)
        revision = self.revision(session)
        key = (revision, now.date(), session.user_id, session.unit_scope, session.permissions,
               self.db.scalar('SELECT COALESCE(SUM(version),0) FROM welfare_review_cases'),
               self.db.scalar('PRAGMA data_version'))
        if not force and self._cache_key == key:
            return self._cache
        with self.db.transaction(immediate=True):
            thresholds = self.thresholds(session)
            start = now.date() - timedelta(days=thresholds['welfare_lookback_days'] - 1)
            filt = ReportFilter(start=start, end=now.date())
            scope, params = self._scope_sql(session)
            people = [dict(p) for p in self.db.query(f'SELECT p.* FROM personnel p WHERE p.is_active=1{scope}', params)]
            duties, responses = defaultdict(list), defaultdict(list)
            for d in self.duty.list_records(session, filt, limit=None):
                if d['end_at'] <= stamp:
                    duties[d['personnel_id']].append(d)
            for r in self.wellbeing.list(session, filt, limit=None):
                if r['submitted_at'] <= stamp:
                    responses[r['personnel_id']].append(r)
            cases = {c['personnel_id']: dict(c) for c in self.db.query('SELECT * FROM welfare_review_cases')}
            rows = []
            for person in people:
                pid = person['id']
                snapshot = evaluate(duties[pid], responses[pid], thresholds)
                snapshot.update(period_start=start.isoformat(), period_end=now.date().isoformat())
                case = cases.get(pid)
                if case is None and snapshot['active_indicators']:
                    cursor = self.db.execute('''INSERT INTO welfare_review_cases
                        (personnel_id,attention_level,active_indicators,period_start,period_end,created_at,updated_at)
                        VALUES(?,?,?,?,?,?,?)''', (pid, snapshot['attention_level'], 1,
                        start.isoformat(), now.date().isoformat(), stamp, stamp))
                    case = dict(self.db.query_one('SELECT * FROM welfare_review_cases WHERE id=?', (cursor.lastrowid,)))
                    self._history_event(case, None, 'Pending', None, 'Review indicators first detected.',
                                        'Detected', snapshot, stamp)
                if case:
                    new_tokens = set(snapshot['tokens']) - set(json.loads(case['resolved_indicators_json']))
                    if case['status'] == 'Resolved' and new_tokens:
                        self._history_event(case, 'Resolved', 'Pending', None,
                                            'New or changed concerning evidence; case reopened.', 'Reopened', snapshot, stamp)
                        case['status'] = 'Pending'
                        self.audit.record(None, 'WELFARE_CASE_REOPENED', 'welfare_case', case['id'])
                    stored_snapshot = json.dumps(snapshot, sort_keys=True)
                    changed = (case['snapshot_json'] != stored_snapshot or
                               case['status'] != cases.get(pid, {}).get('status', case['status']))
                    if changed:
                        self.db.execute('''UPDATE welfare_review_cases SET status=?,attention_level=?,active_indicators=?,
                            indicators_json=?,snapshot_json=?,last_indicator_at=?,period_start=?,period_end=?,
                            updated_at=?,version=version+1 WHERE id=?''',
                            (case['status'], snapshot['attention_level'], int(snapshot['active_indicators']),
                             json.dumps(snapshot['tokens']), stored_snapshot, snapshot['last_indicator_at'],
                             start.isoformat(), now.date().isoformat(), stamp, case['id']))
                    case = dict(self.db.query_one('SELECT * FROM welfare_review_cases WHERE id=?', (case['id'],)))
                rows.append(dict(personnel_id=pid, personnel_code=person['personnel_code'],
                                 display_name=person['display_name'] if session.has(Permission.PERSONNEL_VIEW_NAMES) else '',
                                 rank=person['rank'], unit=person['unit'], **snapshot,
                                 case_id=case['id'] if case else None, status=case['status'] if case else '—',
                                 last_reviewed_at=case['last_reviewed_at'] if case else None,
                                 version=case['version'] if case else None,
                                 assigned_reviewer_id=case['assigned_reviewer_id'] if case else None,
                                 action='Review' if case else 'Details'))
            # Active indicators lead even when reviewed; unresolved aged-out cases
            # remain visible. Resolved never suppresses a current high concern.
            rows.sort(key=lambda r: (bool(r['active_indicators']),
                      -LEVELS.index(r['attention_level']), r['last_indicator_at'] or '',
                      r['case_id'] is not None and r['status'] != 'Resolved', r['personnel_code']), reverse=True)
            result = dict(rows=rows, thresholds=thresholds, period_start=start.isoformat(), period_end=now.date().isoformat(),
                          input_revision=self.revision(session),
                          case_revision=self.db.scalar('SELECT COALESCE(SUM(version),0) FROM welfare_review_cases'),
                          counts=dict(total=len(rows), attention=sum(r['active_indicators'] for r in rows),
                                      high=sum(r['attention_level'] == HIGH for r in rows),
                                      pending=sum(r['case_id'] is not None and r['status'] in ('Pending','In Review') for r in rows),
                                      resolved=sum(r['status'] == 'Resolved' for r in rows)))
        self._cache_key, self._cache = key, result
        return result

    @staticmethod
    def filter_rows(rows, search='', level='', status='', unit='', show_all=False):
        text = search.strip().casefold()
        return [r for r in rows
                if (show_all or r['active_indicators'] or (r['case_id'] and r['status'] != 'Resolved')
                    or (status == 'Resolved' and r['status'] == 'Resolved'))
                and (not text or text in r['personnel_code'].casefold() or text in r['display_name'].casefold())
                and (not level or r['attention_level'] == level)
                and (not status or r['status'] == status)
                and (not unit or r['unit'] == unit)]

    def details(self, session, code):
        self._require(session, Permission.WELFARE_VIEW)
        self._person_in_scope(session, code, require_active=True)
        return next(r for r in self.refresh(session)['rows'] if r['personnel_code'] == code)

    def history(self, session, case_id):
        self._require(session, Permission.WELFARE_VIEW)
        self._case(session, case_id)
        return [dict(r) for r in self.db.query('SELECT * FROM welfare_review_history WHERE case_id=? ORDER BY id DESC', (case_id,))]

    def _case(self, session, case_id):
        scope, params = self._scope_sql(session)
        row = self.db.query_one('SELECT c.* FROM welfare_review_cases c JOIN personnel p ON p.id=c.personnel_id '
                                f'WHERE c.id=?{scope}', [case_id, *params])
        if row is None:
            raise NotFound('This welfare review case was not found in your permitted records.')
        return dict(row)

    def reviewers(self, session):
        self._require(session, Permission.WELFARE_REVIEW)
        return [dict(r) for r in self.db.query("SELECT id,username FROM users WHERE role='Administrator' AND is_active=1 ORDER BY username")]

    def update_status(self, session, case_id, status, notes, *, expected_version, assigned_reviewer_id=None):
        self._require(session, Permission.WELFARE_REVIEW)
        self._require(session, Permission.WELFARE_VIEW)
        if status not in STATUSES:
            raise ValidationError('Choose Pending, In Review or Resolved.')
        notes = validation.clean_free_text(notes, 'Review notes', 4000)
        if not notes:
            raise ValidationError('Enter review notes describing this update.')
        if status == 'Resolved' and (len(notes) < 15 or sum(c.isalpha() for c in notes) < 10 or len(notes.split()) < 3):
            raise ValidationError('Resolution needs meaningful notes (at least 15 characters and three words).')
        # Preserve detection/reopening even when a subsequent stale review fails.
        self.refresh(session, force=True)
        with self.db.transaction(immediate=True):
            # Detect new evidence before allowing a stale window to resolve a case.
            self.refresh(session, force=True)
            case = self._case(session, case_id)
            if expected_version != case['version']:
                raise ValidationError('This case or its evidence changed. Refresh the review details before saving.')
            account = self.db.query_one("SELECT role,is_active FROM users WHERE id=?", (session.user_id,))
            if not account or not account['is_active'] or account['role'] != 'Administrator':
                from core.errors import PermissionDenied
                raise PermissionDenied('An active authorized Administrator account is required.')
            if assigned_reviewer_id is not None and assigned_reviewer_id not in {r['id'] for r in self.reviewers(session)}:
                raise ValidationError('Choose an active authorized reviewer.')
            stamp = now_stored()
            self.db.execute('''UPDATE welfare_review_cases SET status=?,assigned_reviewer_id=?,last_reviewed_at=?,
                updated_at=?,resolved_indicators_json=?,version=version+1 WHERE id=?''',
                (status, assigned_reviewer_id, stamp, stamp,
                 case['indicators_json'] if status == 'Resolved' else case['resolved_indicators_json'], case_id))
            self._history_event(case, case['status'], status, session, notes, 'Review',
                                json.loads(case['snapshot_json']), stamp)
            self.audit.record(session, 'WELFARE_REVIEW_UPDATED', 'welfare_case', case_id,
                              details=f"{case['status']} -> {status}")
        self._cache_key = None
