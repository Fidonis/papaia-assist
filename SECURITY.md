# Security policy

## Supported versions

papaia Assist has not been released. No version is supported yet.

## Reporting a vulnerability

**Do not open a public issue for security problems.**

Report vulnerabilities through GitHub's Private Vulnerability Reporting of this
repository. If you cannot use it, write to `security@fidonis.de`.

Please include a description and the impact, steps to reproduce, the affected
commit and, if you have one, a suggested fix.

## What to expect

| Step | Target |
|---|---|
| Acknowledgement | ≤ 3 working days |
| Initial assessment | ≤ 7 days |
| Fix for a critical issue (CVSS ≥ 9.0) | ≤ 7 days |
| Fix for high / medium / low | ≤ 30 days / ≤ 90 days / next regular release |
| Actively exploited issue | mitigation ≤ 72 h, fix ≤ 7 days |

Reporting obligations under the Cyber Resilience Act follow the process in
[`docs/cra/`](docs/cra/README.md).

## Out of scope

- Vulnerabilities in third-party software listed in
  [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md); please report them
  upstream.
- Code under `spikes/`: throw-away experiment code that is never shipped.
- The development environment under `docker/dev/`: it uses synthetic users and
  placeholder passwords on purpose and must never be exposed.
