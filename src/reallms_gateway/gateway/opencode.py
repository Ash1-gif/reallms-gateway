"""--merge-opencode-config ingestion + provider merge.

Parses opencode configuration files (json/jsonc) in launch order and
merges them: later files override earlier ones per provider/model.
The ingested schema is minimal by design: provider base URL
(``settings.baseURL``), model-ID keys (``models``), and the
context/reasoning hints present (``limit.context``,
``capabilities.reasoning.supported``). Unknown keys are ignored -
notably ``settings.apiKey`` is NEVER ingested (secrets stay out of
the ingestion result and logs). Malformed or missing files fail fast
with a :class:`~reallms_gateway.config.ConfigError` naming the file.

:func:`merge_providers` turns the ingestion result into FULLY
FIRST-CLASS destinations - providers whose normalized origin matches
a declared destination are ANCHORED to it (no duplicate); unmatched
providers become new ``Destination`` entries appended in merge order.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping
from urllib.parse import urlsplit

from reallms_gateway.config import ConfigError
from reallms_gateway.gateway import jsonc
from reallms_gateway.gateway.registry import (
    Destination, provider_origin)


def ingest_opencode_configs(paths: list[str] | list[Path]) -> dict:
    """Parse and merge opencode config files in launch order.

    Returns ``{provider: {"base_url": str | None, "models": {model_id:
    hints}}}``. Later files override earlier ones per provider/model
    (per-field: a later file's hint replaces that hint key; absent keys
    are preserved). Raises :class:`ConfigError` naming the offending
    file for missing or malformed input. Every file is read and parsed
    EXACTLY ONCE - no later step re-reads a file, so a file changing or
    vanishing after this pass cannot make a subsequent step fail.
    """
    merged: dict = {}
    for raw in paths:
        path = Path(raw)
        if not path.is_file():
            raise ConfigError(f"opencode config file not found: {path}")
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise ConfigError(
                f"cannot read opencode config {path}: {exc}") from exc
        try:
            data = jsonc.loads(text)
        except (ValueError, RecursionError) as exc:
            # Extreme-depth nesting raises RecursionError (NOT a
            # ValueError subclass) past the scanner's budget - same
            # clean ConfigError naming the file, never a raw traceback
            # at startup.
            raise ConfigError(
                f"malformed JSON in {path}: {exc}") from exc
        _merge_file(merged, data, path)
    return merged


def _require_no_lone_surrogates(value: str, what: str, path: Path) -> None:
    """Refuse a string carrying a lone surrogate (code point
    U+D800..U+DFFF): reachable only via ``\\udXXX`` escapes in the
    JSON input, and no TOML parser can represent one - baking such a
    string would write a config file that cannot load. Same clean
    ConfigError convention as the other ingestion refusals."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ConfigError(
            f"malformed opencode config {path}: {what} contains a lone "
            f"surrogate; refused") from None


def _merge_file(merged: dict, data, path: Path) -> None:
    """Merge one parsed file into ``merged`` (every provider key is
    validated as a named object by the merge loop)."""
    if not isinstance(data, dict):
        raise ConfigError(
            f"malformed JSON in {path}: root must be an object")
    providers = data.get("providers", {})
    if not isinstance(providers, dict):
        raise ConfigError(
            f"malformed opencode config {path}: 'providers' must be an "
            f"object")
    for name, entry in providers.items():
        if not name or not isinstance(entry, dict):
            raise ConfigError(
                f"malformed opencode config {path}: 'providers.{name}' "
                f"must be a named object")
        _require_no_lone_surrogates(name, "provider name", path)
        target = merged.setdefault(name, {"base_url": None, "models": {}})
        base_url = _base_url(entry, name, path)
        if base_url is not None:
            target["base_url"] = base_url
        for model_id, hints in _models(entry, name, path).items():
            target["models"].setdefault(model_id, {}).update(hints)


def _base_url(entry: dict, provider: str, path: Path) -> str | None:
    settings = entry.get("settings")
    if settings is None:
        return None
    if not isinstance(settings, dict):
        raise ConfigError(
            f"malformed opencode config {path}: 'providers.{provider}"
            f".settings' must be an object")
    url = settings.get("baseURL")
    if url is None:
        return None
    if not isinstance(url, str) or not url:
        raise ConfigError(
            f"malformed opencode config {path}: 'providers.{provider}"
            f".settings.baseURL' must be a non-empty string")
    _require_no_lone_surrogates(
        url, "'providers." + provider + ".settings.baseURL'", path)
    return url


def _models(entry: dict, provider: str, path: Path) -> dict:
    models = entry.get("models", {})
    if not isinstance(models, dict):
        raise ConfigError(
            f"malformed opencode config {path}: 'providers.{provider}"
            f".models' must be an object")
    result: dict = {}
    for model_id, spec in models.items():
        if not model_id:
            raise ConfigError(
                f"malformed opencode config {path}: 'providers.{provider}"
                f".models' has an empty model-ID key")
        _require_no_lone_surrogates(
            model_id, f"'providers.{provider}.models' model-ID key", path)
        if not isinstance(spec, dict):
            raise ConfigError(
                f"malformed opencode config {path}: 'providers.{provider}"
                f".models.{model_id}' must be an object")
        hints: dict = {}
        limit = spec.get("limit")
        # context <= 0 means "no hint"
        if (isinstance(limit, dict)
                and isinstance(limit.get("context"), int)
                and not isinstance(limit.get("context"), bool)
                and limit["context"] > 0):
            hints["context"] = limit["context"]
        caps = spec.get("capabilities")
        reasoning = caps.get("reasoning") if isinstance(caps, dict) \
            else None
        if (isinstance(reasoning, dict)
                and isinstance(reasoning.get("supported"), bool)):
            hints["reasoning"] = reasoning["supported"]
        result[model_id] = hints
    return result


@dataclass(frozen=True)
class MergeResult:
    """The merge outcome: ``destinations`` are ONLY the NEW merged
    destinations (appended after the declared ones; the caller folds
    them into the effective config), ``merged_ids`` their ids in merge
    order (the disclosure summary input), ``warnings`` the collision /
    URL-path advisories (names and origins only - sanitized by
    construction), ``dropped`` the provider names the name-collision
    branch discarded (the gateway config wins; the caller excludes
    them from the appended blocks and reports the drop)."""

    destinations: tuple[Destination, ...]
    merged_ids: tuple[str, ...]
    warnings: tuple[str, ...]
    dropped: tuple[str, ...]


def merge_providers(destinations: Iterable[Destination],
                    providers: Mapping[str, dict]) -> MergeResult:
    """Merge ingested opencode providers into FIRST-CLASS destinations.
    For each provider WITH a base URL (dict order = deterministic merge
    order):

    - normalized origin matching a declared destination (or one created
      earlier in this same merge - the candidate-identity rule): NOT a
      new destination; the provider is ANCHORED to it (the caller
      reports the pair);
    - provider name == a declared destination id with a DIFFERENT
      origin: the gateway config WINS - a WARNING in the result, no
      new destination, the name recorded in ``dropped`` (a data
      condition between two config surfaces, not a typo in a safety
      knob: no fail-fast);
    - otherwise: a new ``Destination(id=provider_name,
      base_url=origin, priority=None, api_key_file=None)`` appended in
      merge order AFTER the declared destinations.

    Providers without a base URL stay non-candidates (skipped). A base
    URL carrying a NON-STANDARD path (anything but the observed ``/v1``
    API root) normalizes to the ORIGIN (consistent with declared
    destinations) + a WARNING - the standard ``/v1`` root is lossless
    and warns nothing. A Destination construction failure (invalid id,
    invalid URL) PROPAGATES (fail-fast): at startup it aborts the
    launch; inside a reload the caller's fail-safe keeps the old state.
    Identity is the origin either way."""
    declared = list(destinations)
    declared_origins = {d.base_url for d in declared}
    declared_ids = {d.id for d in declared}
    # origins created BY this merge also count as declared: two
    # providers sharing an unknown origin become ONE destination (the
    # candidate-identity rule survives the merge)
    known_origins = set(declared_origins)
    new_destinations: list[Destination] = []
    merged_ids: list[str] = []
    warnings: list[str] = []
    dropped: list[str] = []
    for name, entry in providers.items():
        url = entry.get("base_url")
        if url is None:
            continue  # non-candidate (skipped)
        origin = provider_origin(name, url)
        path = urlsplit(url).path
        if path not in ("", "/", "/v1", "/v1/"):
            # A NON-STANDARD path (anything other than the observed
            # /v1 API root) is dropped by origin normalization and NOT
            # reconstructed in request_url, so routing could change -
            # warn. The standard /v1 root is lossless (origin + /v1 ==
            # the ingested URL) and does NOT warn.
            warnings.append(
                f"opencode provider {name!r}: base URL carries a path "
                f"({path!r}); normalized to origin {origin!r}")
        if origin in known_origins:
            continue  # anchored to that destination
        if name in declared_ids:
            # Name collision with a declared id at a different origin:
            # the gateway config wins; the provider is dropped (no new
            # destination) and RECORDED, so the caller excludes it from
            # the appended blocks and reports the drop.
            warnings.append(
                f"opencode provider {name!r}: name collides with a "
                f"declared destination id at a different base URL; the "
                f"gateway configuration wins")
            dropped.append(name)
            continue
        # Construction failures (invalid id/URL) PROPAGATE
        dest = Destination(id=name, base_url=origin)
        new_destinations.append(dest)
        known_origins.add(origin)
        merged_ids.append(name)
    return MergeResult(destinations=tuple(new_destinations),
                       merged_ids=tuple(merged_ids),
                       warnings=tuple(warnings),
                       dropped=tuple(dropped))
