# Contributing

Contributions to documentation, telemetry, diagnostics and test coverage are
welcome. Preserve the protocol boundary between the two profiles:

- **HESP** telemetry and recordings are passive. Preserve one receiving TCP
  connection per HESP entry. Setup, opening a connection and recording must
  never initiate a command. The manual clock button and the opt-in checks for
  daylight saving and extended gaps share one journal and calendar command.
  Automatic corrections require consistent fresh observations on a confirmed
  P2 configuration. Keep them mutually exclusive with BDE actions.
- **T300** is a separate Modbus profile with read-only defaults. Setup checks
  the configured endpoint and unit ID. The standard plan reads 17 individual
  registers every 30 seconds. The ESPHome reference strategies use seven fixed
  ranges. Keep manual snapshots separate from this schedule and recordings.
  A read-only strategy must never grant writes. Preserve legacy D04 and Menu B
  grants. Limit individual permissions to H0–H3, H9, H10 and H25. D06 is
  read-only, including reconciliation of outstanding H201 attempts. Automatic
  recovery is read-only. Preserve the existing
  device and entity IDs, exclusive connection, pending command history and
  stop policy. Never retry a write, automatically roll it back or send probes
  to other endpoints. See [T300 setup and boundaries (German)](docs/T300.md).

See the [acceptance checklist for 1.0 (German)](docs/CONTROL_ACCEPTANCE.md)
for the evidence available so far and the remaining device checks.

## Development setup

The integration requires Home Assistant 2026.12.0 or later and Python 3.14.2 or
later. Development dependencies, including
the Home Assistant test harness, are pinned through `uv.lock`. The offline
release tests use Git, Bash and `jq`. They run without a GitHub client or token.

```sh
uv sync --locked --group dev
uv run pytest -q
uv run ruff check custom_components tests tools
uv run ruff format --check custom_components tests tools
git diff --check
```

Tests use minimal fixtures and simulated gateways. They must not access real
hardware. The [CI test workflow](.github/workflows/tests.yml) also runs isolated
Home Assistant 2026.12.0 checks for [P2 controls](tools/check_p2_native.py) and
[T300 Modbus](tools/check_t300_native.py) with local loopback peers. The P2
check loads a temporary copy, calls the select service, reloads the entry and
verifies that both unqualified mode changes send zero bytes. A separate
workflow validates HACS metadata. Run the [offline card checks](docs/CARD_ACCEPTANCE.md)
with Chromium and WebKit for layout, data expiry and recovery. The browser
tools are development dependencies only. Keep personal dashboards in HA.

## Repository structure

| Path | Purpose |
|---|---|
| `custom_components/proxon_hesp/` | Installable Home Assistant integration |
| `custom_components/proxon_hesp/hesp/` | Protocol decoding and transport modules |
| `custom_components/proxon_hesp/t300*.py` | Separate T300 Modbus connection, coordinator, entities and opt-in controls |
| `tests/` | Protocol, Home Assistant and lifecycle regression tests |
| `tests/fixtures/` | Minimal reviewed recorded test vectors |
| `tools/` | Offline analysis, checksum derivation and protocol research helpers |
| `docs/` | Public compatibility, protocol and diagnostic documentation |

Some research helpers model queries or a bounded diagnostic exchange. They are
not connected to the production receiver and are not supported user-facing
controls. Generating a candidate query does not establish safe bus access or
validate a response interpretation.

## Adding or changing a data point

For HESP, provide a minimal independently recorded telegram with complete identity,
selector, length and checksum. For T300, specify the firmware profile, function,
zero-based register address, raw word, scaling and response validation. Explain
the proposed interpretation and its source: display comparison, reference
documentation or an explicitly experimental hypothesis. A valid checksum alone
does not confirm meaning.

For a new entity, specify units, default enabled state, names in English and
German, valid ranges, invalid/missing-data handling and freshness behaviour.
Test fragmentation, wrong identities, corrupt data and relevant edge cases.
Do not turn missing data into zero, off or fault-free. Invalid channels must not
invalidate valid neighbouring channels.

Preserve existing unique IDs and user settings. Avoid assigning statistics classes
until counter/reset behaviour is known. Extend the existing inventory and replay
tools instead of introducing incompatible framing or checksum rules.

## Documentation and privacy

Write user documentation in German and developer references in English. Keep the
README and setup guide focused on current capabilities, setup and compatibility.
Use release notes for version history and the technical references for evidence,
reproduction and limitations. Include the hardware profile, protocol identifiers,
relative timing and counterexamples where they affect the conclusion.

Do not commit personal investigation diaries, service records, full diagnostic
exports, photo/video filenames, private absolute paths, credentials or household
operating histories. Store experiment notes and exact timelines in a separate
private location. Keep original recordings, complete exports, photos and videos
in private storage outside Git. The local `tmp/` and `captures/` directories are
ignored for analysis. Review staged changes, including new fixtures, before
publishing. Ignore rules do not protect already tracked files.

Prefer small sanitized test vectors and reproducible checks over publishing entire
recordings. Keep source attribution in [NOTICE.md](NOTICE.md) when adapting
reference material. Removing a file in a new commit does not remove it from
existing Git history, tags or release assets.

### Check public content before pushing

For a clone using Git's default hooks directory, install the hook and checker
once. The shared hooks directory also covers linked worktrees and older branches.

```sh
hooks_dir="$(git rev-parse --path-format=absolute --git-common-dir)/hooks"
mkdir -p "$hooks_dir"
install -m 644 tools/public_content_check.py "$hooks_dir/public_content_check.py"
install -m 755 .githooks/pre-push "$hooks_dir/pre-push"
```

If a pre-push hook or custom `core.hooksPath` is already configured, integrate the
checker into that hook while preserving its existing checks and the input ref
list. Repeat the installation after updating the checker.

Check staged changes before committing and review commits that are ready to push:

```sh
python3 tools/public_content_check.py --staged
python3 tools/public_content_check.py --base origin/main --head HEAD
```

The hook checks the Git objects being pushed, including files added and then
removed in the same push, commit messages and annotated tags. The pull request
workflow also checks the proposed commits. Findings show the object and category
while redacting the suspected private value. Resolve flagged material in the
outgoing commits before pushing. Also review context
that automation cannot classify, such as household timelines and provenance of
test fixtures.

## Release preparation

Before a functional release:

1. Run the complete test suite, lint/format checks and HACS validation.
2. Verify upgrade behaviour from 0.8.0, including entity identities, user settings,
   availability and diagnostic export. Report simulated checks and live acceptance
   separately.
3. Update the manifest version, project version, lockfile and release notes.
4. Run the public-content check and review the public diff for private data and
   unresolved claims.
5. Record the full ID of the signed commit that passed review. Confirm the
   required device evidence and obtain release approval separately. After
   merging, run **Publish release** on `main` with that ID as `reviewed_commit`.
   If the merge changed the tree, review the new content before proceeding.

The [release workflow](.github/workflows/release.yml) runs the project checks,
HACS and Hassfest against the dispatch revision. It compares the GitHub-verified
reviewed commit's tree to the checkout, checks every tracked file for private
content, and compares GitHub's source ZIP to the same tree. The first release
section must match the packaged version and be unique and nonempty. The six
development series from 0.19.x through 0.24.x always use the pre-release
channel, as do alpha, beta, development and release candidate versions.

The workflow creates a new tag only if `main` still points at the tested commit.
An existing tag stops publication. It verifies the tag, published notes, channel
and tagged source archive. A failure after tag creation may leave the tag or
release in place. Inspect both before taking further action. Never move or
delete an existing tag or overwrite a release. Check the version actually
offered in HACS separately.

To check a local source archive offline, use the reviewed commit's full hash.
The [archive checker](tools/check_release_archive.py) reads the ZIP without
extracting files. The wrapper directory can differ. The complete file list,
contents and executable flags must match the reviewed tree.

```sh
python tools/public_content_check.py --tree "$REVIEWED_COMMIT"
python -m tools.check_release_archive --tree "$(git rev-parse "$REVIEWED_COMMIT^{tree}")" --archive "$SOURCE_ZIP"
```

A development push does not publish a release or update a user's installation.
Users install releases through Home Assistant's built-in Marketplace (formerly
HACS). Integration updates appear under Settings → Updates and still require
user installation and a Home Assistant restart. The existing HACS metadata
format and HACS validation workflow remain in use.
[Marketplace documentation](https://www.home-assistant.io/integrations/marketplace/)

## Documentation language

User documentation and release notes are maintained in German. README.en.md is
an English entry point, not a complete translated manual. Code, code comments,
this contribution guide and protocol/offline-analysis references remain English.
The Home Assistant UI retains both German and English translations.

Keep each document in its assigned language and label links to English technical
references from user guides. Preserve protocol identifiers, CLI arguments and
machine-readable status values literally. Do not translate license texts.
Distinguish released behavior from unreleased changes. Release bodies must contain
only the matching version section; translating the local changelog does not update
previously published GitHub release bodies or files in existing tags.

See [offline analysis](docs/OFFLINE_ANALYSIS.md) for the command-line workflow
and [German documentation](README.md#dokumentation) for user-facing instructions.
