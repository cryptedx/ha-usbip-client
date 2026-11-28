# Publishing checklist (Home Assistant App Repository)

This project is distributed as a Home Assistant App repository.

## Scope

- Distribution target: Home Assistant App Store (custom repository)

## Pre-release checks

Run all checks from repository root using the project virtual environment:

```bash
.venv/bin/pre-commit run --all-files
PYTHONPATH=./rootfs/usr/local/lib .venv/bin/python -m pytest -q
.venv/bin/python scripts/check_version_consistency.py
```

## Versioning and metadata

- Keep versions aligned across:
  - `config.yaml`
  - `repository.yaml`
  - `CHANGELOG.md`
- Keep the Home Assistant base image declaration in `Dockerfile`;
  local Supervisor builds now use the Dockerfile as the source of truth and
  `build.yaml` is deprecated.
- Verify release automation assumptions in `scripts/release.py`. The GitHub
  release is created by the maintainer's publish workflow, see
  [DEVELOPER.md](../DEVELOPER.md#release-automation-local--github).

## Runtime validation in Home Assistant

A new version is installed with `update`; `rebuild` refuses a version change:

```bash
ha store reload
ha apps update local_ha_usbip_client
ha apps logs local_ha_usbip_client --follow
```

Validate:

- App starts and stays running
- WebUI is reachable
- Attach/detach flow works
- Monitor re-attach flow works

## Release

- Tag the target version with `scripts/release.py <version> --push`. The
  publish workflow then creates the GitHub release.
- Make sure the `CHANGELOG.md` section of the target version lists user-facing
  changes and migration notes (if any). It becomes the release notes; changes
  of an earlier version that never got its own tag do not appear there.
