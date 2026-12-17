"""Map Agent Analytics MCP tool payloads onto the Hermes dashboard summary shape."""

from __future__ import annotations

from typing import Any, Dict, Optional

INSIGHT_PERIODS = (1, 7, 14, 30, 90)


def insight_period(days: int) -> str:
    """analytics_insights accepts a fixed period enum. Pick the nearest one."""
    allowed = min(INSIGHT_PERIODS, key=lambda item: (abs(item - days), item))
    return f'{allowed}d'


def overview_to_stats(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    source = data or {}
    sessions = dict(source.get('sessions') or {})
    if 'total_sessions' in sessions and 'totalSessions' not in sessions:
        sessions['totalSessions'] = sessions['total_sessions']
    return {
        'totals': source.get('totals') or {},
        'events': source.get('events') or [],
        'sessions': sessions,
        'timeSeries': source.get('timeSeries') or [],
        'countries': source.get('countries') or [],
    }


def today_event_count(data: Optional[Dict[str, Any]], today: str) -> int:
    for bucket in (data or {}).get('timeSeries') or []:
        if str(bucket.get('bucket') or '') == today:
            try:
                return int(bucket.get('total_events') or 0)
            except (TypeError, ValueError):
                return 0
    return 0


def project_shell(project: Dict[str, Any], today_events: int) -> Dict[str, Any]:
    return {
        'project': {
            'id': project.get('id'),
            'name': project.get('name'),
            'allowed_origins': project.get('allowed_origins'),
        },
        'usage_today': {
            'event_count': today_events,
            'read_count': None,
        },
    }


def pages_payload(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    source = data or {}
    rows = source.get('entry_pages') or source.get('pages') or source.get('rows') or []
    if not isinstance(rows, list):
        rows = []
    return {
        'entry_pages': rows,
        'rows': rows,
        'pages': rows,
    }


def events_payload(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    source = data or {}
    events = source.get('events') or []
    return {'events': events if isinstance(events, list) else []}


def insights_payload(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    source = data or {}
    return {
        'metrics': source.get('metrics') or {},
        'trend': source.get('trend'),
        'current_period': source.get('current_period'),
        'previous_period': source.get('previous_period'),
    }


def usage_payload(account_usage: Optional[Dict[str, Any]], usage_today: Dict[str, Any]) -> Dict[str, Any]:
    return {
        'usage_today': usage_today,
        'account': account_usage or {},
    }
