# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.2] - 2026-12-22

### Added

- "Try it" quick-start section in the README, paired with a failover demo GIF.
- GitHub issue and pull-request templates; pull requests can auto-close
  issues via the Closes / Fixes / Resolves keywords.
- Platform-support note (a plain Python 3.12+ service; SIGHUP live reload is
  Unix-only).
- CHANGELOG.md.

### Changed

- Package classifier: `Operating System :: OS Independent` ->
  `Operating System :: POSIX :: Linux` to match the tested platform surface.

## [1.0.1] - 2026-12-22

### Added

- `CONTRIBUTING.md`: the fork-and-pull-request flow, dev setup, the checks CI
  runs, and the expectation that behavioral changes ship with tests.

## [1.0.0] - 2026-12-22

### Added

- Initial public release. An OpenAI-compatible gateway in front of multiple
  LLM backends:
  - `POST /v1/chat/completions` (streaming and non-streaming) and
    `GET /v1/models`.
  - Model groups: destination model IDs are matched against glob/regex
    patterns and presented under a group name; unmapped IDs pass through.
  - Policy-based selection (`precedence`, `largest-context`, `round-robin`)
    with per-model overrides, plus connect-level failover across candidates.
  - Two-speed advisory probing (heartbeat + request-driven top-up).
  - Credential surface: an optional global upstream key plus per-model
    override keys, read from files only.
  - Live config reload on SIGHUP (fail-safe: a malformed config keeps the old
    state).
  - `--merge-opencode-config` bake tool: folds an opencode provider set into
    the config as first-class destinations and exits.
  - Docker deployment (Dockerfile + docker-compose).
  - Sanitized startup policy disclosure.
