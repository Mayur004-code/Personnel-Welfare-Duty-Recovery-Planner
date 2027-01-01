"""Explainable review indicators; see docs/WELFARE_REVIEW.md for the policy.

These rules summarize records and voluntary ratings, never diagnoses or fitness.
Duty inclusion follows Rest Analysis: a duty counts on the date it started.
"""
from __future__ import annotations

import json
from datetime import datetime

from modules import calculations as calc

HIGH = 'High Attention'
MODERATE = 'Moderate Attention'
LOW = 'Low Attention'
INSUFFICIENT = 'Insufficient Data'
LEVELS = (HIGH, MODERATE, LOW, INSUFFICIENT)
STATUSES = ('Pending', 'In Review', 'Resolved')
NOTICE = ('Rule-based welfare review indicators, not a medical diagnosis or fitness-for-duty assessment. '
          'Review notes document administrative follow-up and must not automatically determine duty allocation.')


def evaluate(duties: list[dict], responses: list[dict], settings: dict) -> dict:
    long_hours = settings['long_duty_threshold_hours']
    rest_hours = settings['min_rest_threshold_hours']
    repeat = settings['repeat_indicator_count']
    evidence = []

    def add(kind, record_id, when, measurement, reason):
        # Stable content identifiers ignore import run IDs, wall clock and window
        # movement. Corrections to measurements create new evidence.
        token = json.dumps([kind, record_id, when, measurement], separators=(',', ':'))
        evidence.append(dict(kind=kind, record_id=record_id, date=when,
                             measurement=measurement, reason=reason, token=token))

    long_count = short_count = 0
    rests = []
    for duty in duties:
        minutes = duty['minutes']
        if calc.is_long_duty(minutes, long_hours):
            long_count += 1
            add('long_duty', duty['id'], duty['start_at'], minutes,
                f"Duty #{duty['id']} on {duty['start_at'][:16].replace('T', ' ')}: "
                f"{calc.format_minutes(minutes)} (threshold >= {long_hours:g}h)")
        rest = duty['rest_before_minutes']
        if rest is not None:
            rests.append(rest)
            if calc.is_short_rest(rest, rest_hours):
                short_count += 1
                add('short_rest', duty['id'], duty['start_at'], rest,
                    f"Rest before duty #{duty['id']} on {duty['start_at'][:16].replace('T', ' ')}: "
                    f"{calc.format_minutes(rest)} (threshold < {rest_hours:g}h)")

    concerning_days = set()
    responses = sorted(responses, key=lambda r: (r['submitted_at'], r['id']))
    for response in responses:
        concerning = []
        for key, cutoff, higher in (
            ('fatigue', settings['high_fatigue_rating'], True),
            ('stress', settings['welfare_high_stress_rating'], True),
            ('sleep', settings['welfare_poor_sleep_rating'], False),
        ):
            value = response[key]
            flagged = value >= cutoff if higher else value <= cutoff
            if flagged:
                concerning.append(f"{'Poor sleep' if key == 'sleep' else 'High self-reported ' + key}: "
                                  f"{value}/5 ({'>=' if higher else '<='} {cutoff})")
        score = calc.concern_score(response)
        if score >= settings['concern_higher_from']:
            concerning.append(f"Overall reported concern {score:.2f}/4 "
                              f"(threshold >= {settings['concern_higher_from']:g})")
        if concerning:
            concerning_days.add(response['submitted_at'][:10])
            add('wellbeing', response['id'], response['submitted_at'],
                [response[key] for key in calc.QUESTION_KEYS],
                f"Response #{response['id']} ({response['source']}) on "
                f"{response['submitted_at'][:16].replace('T', ' ')}: " + '; '.join(concerning))

    duty_any = bool(long_count or short_count)
    repeated_wellbeing = len(concerning_days) >= repeat
    high = ((long_count > 0 and short_count > 0) or long_count >= repeat or short_count >= repeat
            or (repeated_wellbeing and duty_any))
    sufficient_duty = len(duties) >= settings['welfare_min_duties'] and bool(rests)
    sufficient_responses = len({r['submitted_at'][:10] for r in responses}) >= settings['welfare_min_response_days']
    level = (HIGH if high else MODERATE if evidence else LOW
             if sufficient_duty or sufficient_responses else INSUFFICIENT)
    reasons = []
    if long_count:
        reasons.append(f"{long_count} long {'duties' if long_count != 1 else 'duty'}" +
                       (' (repeated)' if long_count >= repeat else ''))
    if short_count:
        reasons.append(f'{short_count} short-rest intervals' + (' (repeated)' if short_count >= repeat else ''))
    if concerning_days:
        reasons.append(f'Concerning voluntary ratings on {len(concerning_days)} distinct date(s)' +
                       (' (repeated)' if repeated_wellbeing else ''))
    if not reasons:
        reasons.append('No configured indicators in sufficient recent records' if level == LOW else
                       'Insufficient recent duty/rest or voluntary response dates')
    explanation = (
        f'High: both duty/rest categories, or >= {repeat} long duties or short rests, '
        f'or concerning ratings on >= {repeat} distinct dates plus a duty/rest indicator. '
        'Moderate: any indicator below High criteria. '
        f'Low: no indicators and >= {settings["welfare_min_duties"]} duties with calculable rest '
        f'OR >= {settings["welfare_min_response_days"]} response dates. Otherwise Insufficient Data. '
        f'Duty threshold {long_hours:g}h; minimum rest {rest_hours:g}h. '
        'Absence of voluntary responses is not evidence of distress.'
    )
    return dict(attention_level=level, active_indicators=bool(evidence), reason='; '.join(reasons),
                indicators=evidence, tokens=sorted(e['token'] for e in evidence),
                last_indicator_at=max((e['date'] for e in evidence), default=None),
                total_duty_minutes=sum(d['minutes'] for d in duties), duty_count=len(duties),
                long_duties=long_count, short_rests=short_count,
                average_rest_minutes=sum(rests)/len(rests) if rests else None,
                responses=responses, latest_response=responses[-1] if responses else None,
                trends={key: calc.trend_change([r[key] for r in responses]) for key in calc.QUESTION_KEYS},
                explanation=explanation)
