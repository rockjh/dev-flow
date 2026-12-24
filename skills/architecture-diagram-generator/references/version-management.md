# Version and asset management

The only project baseline is `docs/architecture-diagram/architecture-diagram-generator-version.json`, owned by the `architecture-diagram-generator` domain. It records `skill`, `skill_version`, `artifact_root`, `generated_root`, the accepted `source_commit`, source/scope fingerprints, revision and generated asset digests.

`init` creates the revision-zero baseline if absent and preserves a valid existing one. It rejects an incompatible baseline (skill, skill_version or artifact_root mismatch). `--out` changes only the generated asset root, never the version file location or other domains' roots.

`accept` requires two consecutive successful verifications of the same candidate (`verification_runs` in the run manifest), then writes generated business assets (`NN-architecture.md`, `matrix.md`, `overview.md`) under the journaled transaction and advances the version file at its fixed project path, independent of `--out`. If a commit is interrupted, retry `accept` explicitly to recover; both ordinary and `--all` cleaning preserve unfinished commit recovery evidence and remove only registered rendering temporary files. Existing user files and manually edited generated assets are never overwritten; the domain refuses and requires a new run. Version 2 manifests require the current skill and protocol versions; old records remain unaccepted and need a new run rather than migration.

This domain must never touch other domains' assets or version files. Other domains likewise never write `docs/architecture-diagram/`.
