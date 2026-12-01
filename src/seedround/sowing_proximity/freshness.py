from dataclasses import dataclass
from math import exp2

from ..model import encoded, integer, number
from .contracts import Cohort, observation_value


@dataclass(frozen=True)
class Freshness:
    half_life: int
    minimum: float
    new_weight: float
    anticipation: int

    def decay(self, age):
        return self.minimum + (self.new_weight - self.minimum) * exp2(-age/self.half_life)


def configure(policy):
    source = policy.source
    minimum = number(source.get('minimum_weight', .23), 'minimum_weight', .05, 1)
    return Freshness(integer(source.get('half_life', 7200), 'half_life', 1, 604800),
                     minimum, number(source.get('new_weight', 1.15), 'new_weight', minimum, 2),
                     integer(source.get('lookahead', 14400), 'lookahead', 0, 604800))


def pick_route(request, observations, limits):
    return Cohort()


_SOURCE_ID_FIELDS = ('source', 'origin', 'station', 'site', 'reporter', 'device', 'node', 'id')


def _payload_key(item):
    try:
        return encoded(item)
    except (TypeError, ValueError):
        return repr(item)


def _reading_identity(item):
    """Stable identity of a reporting source, independent of list order."""
    for field in _SOURCE_ID_FIELDS:
        tag = item.get(field)
        if isinstance(tag, str) and tag.strip():
            return f'{field}={tag.strip()}'
        if type(tag) is int:
            return f'{field}={tag}'
    return 'payload=' + _payload_key(item)


def latest_authorized(value, request):
    """Select the authoritative clock stamp for ``request.at``.

    A plain mapping is the single-source shape and is passed through unchanged
    (validation happens in :func:`observation_value`). A list holds readings
    from several community stations: the highest ``(priority, observed_at)``
    wins. When multiple sources share the same level and instant but report
    conflicting payloads, the clash is resolved with a total, order-independent
    tie-break (stable source identity, then canonical payload) instead of
    collapsing every candidate to the degraded baseline. Shuffling the input
    list therefore never changes the returned stamp.
    """
    if not isinstance(value, list):
        return value
    eligible = []
    for item in value:
        if not isinstance(item, dict):
            continue
        when = item.get('observed_at')
        priority = item.get('priority', 0)
        if type(when) is int and type(priority) is int and when <= request.at:
            eligible.append((when, priority, item))
    if not eligible:
        return None
    top_when, top_priority = max((when, priority) for when, priority, _ in eligible)
    tied = [item for when, priority, item in eligible
            if when == top_when and priority == top_priority]
    distinct = []
    for item in tied:
        if item not in distinct:
            distinct.append(item)
    if len(distinct) == 1:
        return distinct[0]
    winner = min(tied, key=lambda item: (_reading_identity(item), _payload_key(item)))
    return winner


def weight(row, request, cohort, policy, limits):
    attributes = row['attributes']
    stamp = latest_authorized(attributes.get('clock'),request)
    strength, problem = observation_value(stamp, at=request.at, history=policy.history)
    if strength is None:
        return policy.baseline, problem
    age = request.at - stamp['observed_at']
    freshness = limits.decay(age)
    planning_time = stamp.get('slot_at')
    if planning_time is not None:
        if type(planning_time) is not int:
            return policy.baseline, 'BAD_CALENDAR_SLOT'
        until = planning_time - request.at
        if until < 0:
            return limits.minimum*strength, 'SLOT_ALREADY_STARTED'
        if limits.anticipation and until < limits.anticipation:
            urgency = (limits.anticipation - until) / limits.anticipation
            freshness = min(limits.new_weight, freshness*(1 + .25*urgency))
    reliability = .5 + strength*.5
    return freshness * reliability, 'TIME_DECAY'


def estimate_many(rows, request, policy):
    limits = configure(policy)
    return {r['key']: weight(r, request, Cohort(), policy, limits) for r in rows}
