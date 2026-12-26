# Controlled-fixture seccomp profile

`default.json` is an unchanged copy of `seccomp/default.json` from
[moby/profiles at a0fa70805f742f7da15b367770d802ea2a86c68b](https://github.com/moby/profiles/blob/a0fa70805f742f7da15b367770d802ea2a86c68b/seccomp/default.json).
SHA-256: `3320527d4568265ac97a077609b1bfd4cfd0d789eeb9239b7e094b1526675406`.

The upstream Apache-2.0 `LICENSE` from the same commit is included unchanged.
Authorship and copyright remain with the upstream contributors. No root NOTICE
file is present at that pinned commit.

The dedicated CI fixture verifies this checksum before copying the profile into
its temporary configuration. These bytes match the application-profile digest
recorded by the earlier passing packaged-container acceptance. The existing
runner-profile derivation and AppArmor loading are unchanged. This copy removes
an avoidable live HTTP dependency during fixture setup; it is not a blanket
profile approval for arbitrary production workloads.

Updating the upstream revision or expected bytes requires a reviewed source,
license/provenance update and a new controlled execution/recovery acceptance run.
