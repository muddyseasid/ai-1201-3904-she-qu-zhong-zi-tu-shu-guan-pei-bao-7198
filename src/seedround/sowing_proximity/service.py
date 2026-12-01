from collections import Counter
from dataclasses import replace
import math

from ..model import ContractError
from .contracts import SignalPolicy
from .freshness import configure, pick_route, weight


# Ranking tiers for a clock reading. Numeric weights inside a batch are clamped
# so that a lower tier can never overtake the weakest observation of the tier
# above, regardless of policy parameters or how decayed the honest batch is.
TIER_UPCOMING = 0
TIER_STARTED = 1
TIER_DEGRADED = 2
TIER_SEPARATION = 0.9


def validate(policy):
    return configure(SignalPolicy.parse(policy))


def signal_tier(origin):
    if origin == 'TIME_DECAY':
        return TIER_UPCOMING
    if origin == 'SLOT_ALREADY_STARTED':
        return TIER_STARTED
    # FUTURE_SIGNAL / EXPIRED_SIGNAL / BAD_OBSERVATION_TIME / INVALID_VALUE /
    # MALFORMED_SIGNAL / BAD_CALENDAR_SLOT and unresolved clock clashes.
    return TIER_DEGRADED


def batch_ordering_caps(entries):
    """Return the final signal for each ``(candidate, raw_weight, origin)``.

    The guarantee is relative to the batch actually being scored:

    * already-started slots are clamped below every not-yet-started reading;
    * future/expired/malformed/degraded readings are clamped below every
      valid observation (started or upcoming).

    When a batch contains only one tier (e.g. a station reporting only bad
    clocks) no clamp is applied, so the calibrated baseline keeps the baskets
    supplied instead of dropping the whole station. The cap is a strict
    deterministic ratio and never raises a weight.
    """
    tiers = [signal_tier(origin) for _, _, origin in entries]
    final = [float(value) for _, value, _ in entries]

    upcoming_min = min((value for value, tier in zip(final, tiers)
                         if tier == TIER_UPCOMING), default=None)
    if upcoming_min is not None and upcoming_min > 0:
        ceiling = upcoming_min * TIER_SEPARATION
        for index, tier in enumerate(tiers):
            if tier == TIER_STARTED and final[index] > ceiling:
                final[index] = ceiling

    valid_min = min((value for value, tier in zip(final, tiers)
                      if tier in (TIER_UPCOMING, TIER_STARTED)), default=None)
    if valid_min is not None and valid_min > 0:
        ceiling = valid_min * TIER_SEPARATION
        for index, tier in enumerate(tiers):
            if tier == TIER_DEGRADED and final[index] > ceiling:
                final[index] = ceiling
    return final


def calibrate(snapshot, request, candidates, observations):
    policy = SignalPolicy.parse(snapshot.policy)
    limits = configure(policy)
    cohort = pick_route(request, observations, limits)
    report = Counter()
    raw = []
    for candidate in candidates:
        value, origin = weight(candidate.row, request, cohort, policy, limits)
        if not math.isfinite(value) or value < 0:
            raise ContractError('NON_FINITE_WEIGHT')
        report[origin] += 1
        raw.append((candidate, value, origin))
    signals = batch_ordering_caps(raw)
    adjusted = []
    for (candidate, _value, origin), signal in zip(raw, signals):
        adjusted.append(replace(candidate, signal=signal,
                                evidence=(*candidate.evidence, {'type': 'signal', 'origin': origin})))
    return cohort, adjusted, dict(report)


def distribution(snapshot, request, hits, outcomes):
    from .contracts import WeightSummary
    cohort, scoring, origin = calibrate(snapshot, request, hits, outcomes)
    return cohort, scoring, WeightSummary.result(origin, scoring)


def time_window(policy, at):
    limits = SignalPolicy.parse(policy)
    first = max(0, at-limits.history)
    return {'first_observation': first, 'before':at, 'maximum_age':limits.history,
            'seconds_covered': max(0,at-first)}


def epoch_horizon(snapshot, at):
    options = time_window(snapshot.policy, at)
    options['policy_generation'] = snapshot.version
    return options
