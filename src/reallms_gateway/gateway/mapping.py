r"""Model-group mapping.

Config declares ``presented-name = pattern`` pairs. The default is a
GLOB: regex metacharacters are escaped except ``*``, which becomes
``.*``, anchored to the full string (exact end via ``\Z``), matched
case-insensitively. A ``regex:``
prefix switches to the raw operator-controlled pattern (no
re-anchoring; matched with ``search``). First match wins in declaration
order; unmapped destination model IDs pass through under their own ID.

Pinned example: glob ``qwen4*`` matches ``Qwen4-35B-A3B``
but NOT ``qwe`` — ``4*`` is a literal 4 then anything, not the
naive-regex misreading "zero-or-more 4s".
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Iterable, Mapping

_REGEX_PREFIX = "regex:"


@lru_cache(maxsize=None)
def _compile(pattern: str) -> re.Pattern:
    if pattern.startswith(_REGEX_PREFIX):
        return re.compile(pattern[len(_REGEX_PREFIX):], re.IGNORECASE)
    glob = re.escape(pattern).replace("\\*", ".*")
    # `\Z`, not `$`: `$` would also match just before a trailing newline
    return re.compile(f"{glob}\\Z", re.IGNORECASE)


def map_model(model_id: str, groups: Mapping[str, str]) -> str:
    """Presented name for ``model_id``: first matching group wins,
    else the ID passes through unchanged."""
    for name, pattern in groups.items():
        compiled = _compile(pattern)
        if pattern.startswith(_REGEX_PREFIX):
            matched = compiled.search(model_id)
        else:
            matched = compiled.match(model_id)
        if matched:
            return name
    return model_id


def append_presented(order: list[str], model_ids: Iterable[str],
                     groups: Mapping[str, str]) -> None:
    """Append each ``model_ids`` entry's presented name to ``order``,
    skipping names already present: first-appearance order (stable).
    Shared by the CLI disclosure inputs and the gateway presented view
    so enumeration order stays a single source."""
    for model_id in model_ids:
        presented = map_model(model_id, groups)
        if presented not in order:
            order.append(presented)
