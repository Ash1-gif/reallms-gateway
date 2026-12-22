"""Policy routing seam: pluggable decision function.

Extension point (policy-based routing): an operator policy REPLACES
THE ORDERING of the selection steps and may SUBSET the candidate list;
it never gates admission - real requests are always honored. The seam
sits AFTER registry selection, so its input candidates are already in
selection order; :func:`default_policy` keeps that order verbatim.

Invariants enforced by :func:`apply_policy` on top of any policy:

a. Never empty while the input is non-empty: an empty policy result
   (or one emptied by dropping invented candidates) falls back to the
   selection-ordered input, so a real request is always honored.
b. Never invent candidates: only objects present in the input list are
   kept (identity check, ``is``); unknown/invented candidates are
   dropped.
c. Deterministic: pure function - no I/O, no clock, no randomness;
   same inputs -> same output.

Capabilities are per-model capability hints (keys like ``"context"``,
``"reasoning"``) as opaque ``Mapping`` objects; the seam does not
interpret them - it only passes them to the policy unmodified.

Strategy menu: :func:`build_selection_policy` constructs the
operator-chosen strategy - ``precedence`` (the default pass-through),
``largest-context`` (deterministic sort by the context hint in the
capability snapshot, descending; hint-less candidates sort last in
selection order - the degradation rule), and ``round-robin`` (stateful
rotation; state lives in the policy instance, constructed per
presented-model group by the wiring). An unknown name raises
:class:`~reallms_gateway.config.ConfigError` AT CONSTRUCTION, so a
bad name fails at config-parse/startup, never at request time.

Health at the seam: :func:`apply_policy` accepts an OPTIONAL
``demoted`` input - a ``frozenset`` of demoted candidate identities
(``base_url``, the candidate identity rule, same keying as the
capability snapshots) - computed by the caller from the registry's
health demotion predicate
(:func:`~reallms_gateway.gateway.registry.is_demoted`; single source
of truth, never reimplemented here). ``None`` = no health information
supplied: health-aware strategies rotate the FULL selection-ordered
set. The parameter is intentionally UNANNOTATED on
:func:`apply_policy`/:func:`default_policy`: their annotation sets are
pinned (contract test). When supplied and non-empty, the input is
forwarded to the policy as a FOURTH argument; health-aware policies
accept it (round-robin rotates WITHIN the non-demoted subset;
all-demoted -> full-set rotation, the fallback; largest-context
ignores it).
"""

from __future__ import annotations

from typing import Callable, Mapping

from reallms_gateway.gateway.registry import Candidate

RoutingPolicy = Callable[
    [str, list[Candidate], Mapping[str, Mapping[str, object]]],
    list[Candidate]]
"""Operator decision function: presented model, selection-ordered
candidates, per-model capability hints -> (possibly reordered/subset)
candidates."""


def default_policy(presented_model: str,
                   candidates: list[Candidate],
                   capabilities: Mapping[str, Mapping[str, object]],
                   demoted=None) -> list[Candidate]:
    """Pass-through: input candidates are already in selection order.

    ``demoted`` (the seam's optional health input; see apply_policy)
    is accepted and ignored - precedence never demotes. Deliberately
    UNANNOTATED: the annotation set of this function is pinned by the
    contract test."""
    return list(candidates)


def apply_policy(policy: RoutingPolicy,
                 presented_model: str,
                 candidates: list[Candidate],
                 capabilities: Mapping[str, Mapping[str, object]],
                 demoted=None) -> list[Candidate]:
    """Run ``policy``, then enforce invariants a-c (module docstring).

    ``demoted`` is the optional health input: demoted candidate
    identities (``base_url``) per the registry's health demotion
    predicate - forwarded to the policy as a fourth argument when
    non-empty; ``None`` = no health information (full-set behavior).
    Deliberately UNANNOTATED: the annotation set of this function is
    pinned by the contract test."""
    if demoted is None:
        ordered = policy(presented_model, candidates, capabilities)
    else:
        ordered = policy(presented_model, candidates, capabilities,
                         demoted)
    kept = [c for c in ordered
            if any(c is known for known in candidates)]
    if candidates and not kept:
        return list(candidates)  # never empty; selection-order fallback
    return kept


SELECTION_POLICIES = ("precedence", "largest-context", "round-robin")
"""The strategy menu. Telemetry-gated strategies (fastest response,
most concurrency) are future additions."""


def _context_hint(candidate: Candidate,
                  capabilities: Mapping[str, Mapping[str, object]],
                  ) -> int | float | None:
    """Numeric context hint for one candidate, or ``None`` when absent /
    non-numeric (degradation rule: hint-less candidates sort last).
    ``bool`` is rejected (repo discipline: bool is not a number); NaN is
    rejected because it would break the sort's determinism."""
    snapshot = capabilities.get(candidate.base_url)
    if not isinstance(snapshot, Mapping):
        return None
    value = snapshot.get("context")
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or value != value):
        return None
    return value


def _largest_context_policy(presented_model: str,
                            candidates: list[Candidate],
                            capabilities: Mapping[str, Mapping[str, object]],
                            demoted: frozenset[str] | None = None,
                            ) -> list[Candidate]:
    """Deterministic sort by context hint DESCENDING (capability
    snapshot keyed by candidate ``base_url``, the candidate identity).
    Ties and hint-less candidates keep the incoming selection order
    (stable sort); the strategy never fails on missing telemetry - it
    degrades to precedence-within-subsets (all hint-less -> selection
    order verbatim). The health input (``demoted``) does NOT affect
    this strategy: context hints are its only ordering signal."""
    hinted = [(candidate, _context_hint(candidate, capabilities))
              for candidate in candidates]
    return [candidate for candidate, _ in sorted(
        hinted, key=lambda pair: (
            pair[1] is None, -(pair[1] or 0)))]


def _build_round_robin() -> RoutingPolicy:
    """Stateful rotation policy: rotation state lives in THIS closure
    (the policy instance the wiring constructs per presented-model
    group); same input + same state -> same output.

    Health at the seam: when the caller supplies the demoted identity
    set (``demoted``, computed from the registry's health demotion
    predicate), rotation runs WITHIN the non-demoted subset; an
    all-demoted input - or no health information at all
    (``None``/empty) - rotates the FULL selection-ordered set, which
    IS the fallback (attempt anyway). Never invents."""
    offset = 0

    def policy(presented_model: str,
               candidates: list[Candidate],
               capabilities: Mapping[str, Mapping[str, object]],
               demoted: frozenset[str] | None = None) -> list[Candidate]:
        nonlocal offset
        if not candidates:
            return []
        pool = candidates
        if demoted:
            healthy = [c for c in candidates if c.base_url not in demoted]
            if healthy:
                pool = healthy  # rotate within the non-demoted subset
        start = offset % len(pool)
        offset += 1
        return pool[start:] + pool[:start]

    return policy


def build_selection_policy(name: str) -> RoutingPolicy:
    """Construct the strategy named ``name`` (one of
    :data:`SELECTION_POLICIES`). ``precedence`` returns
    :func:`default_policy` itself (selection order verbatim - zero new
    machinery). Unknown names raise
    :class:`~reallms_gateway.config.ConfigError` AT CONSTRUCTION
    (fail at config-parse/startup, never at request time)."""
    if name not in SELECTION_POLICIES:
        # Lazy import: config.py imports this module for
        # SELECTION_POLICIES; a module-level import here would cycle.
        from reallms_gateway.config import ConfigError
        raise ConfigError(
            f"selection policy must be one of {SELECTION_POLICIES}, "
            f"got {name!r}")
    if name == "precedence":
        return default_policy
    if name == "largest-context":
        return _largest_context_policy
    return _build_round_robin()
