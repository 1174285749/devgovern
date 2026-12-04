# devgovern

devgovern is an alpha, technology-neutral governance kernel for long-running,
high-intensity AI-assisted software development. It treats repository rules as
machine-checkable contracts rather than as prose that AI agents may forget under
pressure.

The project is being extracted from AuditCore's development machinery. It is
not a stable 1.0 framework yet: the current milestone is a reproducible kernel,
self-governance in this repository, and a pinned shadow run in AuditCore.

## What it is

- a small command-line kernel: `init`, `adopt`, `check`, `gate`, `health`,
  `status`, `doctor`, and `upgrade`;
- fifteen governance rules (`docs/rules/R01` through `R15`), each with a
  machine contract and a destructive drill requirement;
- a project configuration contract in `devkit.toml` that keeps language- and
  product-specific commands outside the kernel;
- fixed-version tooling recommendations that projects may adopt without
  changing their implementation language.

## What it is not

- an application scaffold or business framework;
- a plugin for one AI tool;
- a SaaS service or telemetry system;
- a replacement for project-specific red lines, domain rules or human review.

## Install the current development snapshot

Python 3.11 or newer is required. The runtime uses only the Python standard
library; packaging and tests use normal Python development tooling.

```bash
python3.11 -m venv .venv
.venv/bin/pip install -e '.[test]'
```

Both `devgovern` and the transitional `devkit` console command point at the
same kernel. The Python import package is still named `devkit` during the
extraction phase so AuditCore can shadow the external kernel without a risky
rename; it will be reconsidered when the final framework name is fixed.

## Use in a project

```bash
devgovern init        # write a devkit.toml skeleton
devgovern doctor      # diagnose required commands and kernel boundary
devgovern status      # summarize governance wiring
```

A project declares its own commands in `devkit.toml`. For example, `check`,
`redline`, `full`, and `arch` are shell commands chosen by that project. The
kernel only requires command/exit-code contracts, JUnit XML when test failures
must be rerunsplit, and git diffs for baseline ratchets.

## Boundary against adjacent tools

The December 2026 market scan found useful partial overlaps, not a replacement
for the full contract:

- `rulesync` distributes rule files across AI tools; devgovern uses it for R1
  but does not treat file distribution itself as governance.
- `spec-kit` and OpenSpec help structure specifications and implementation
  flow; they do not provide devgovern's destructive drills, clean push gate,
  baseline ratchets, write registry, heartbeat/budget health checks or backlog
  ageing contract.
- SpecGov, architecture-guard and Specstride cover parts of specification
  traceability, architecture workflow or stage review. They are closer
  neighbours, but still do not bundle the complete R1-R15 machine contract in
  a language-neutral command-line kernel.

Those projects may be better choices when specification structure or tool
synchronisation is the only requirement. devgovern's narrower claim is that
its rules must be executable and must prove that they still catch deliberate
breakage.

## Repository status

This repository currently contains the extracted kernel and its initial
packaging/self-governance skeleton. It has not passed the maturity acceptance
criteria in the originating Spec 181: no one-week AuditCore shadow run, new
project validation, legacy adoption pilot, multi-tool evidence, team pilot or
stranger usability test has completed yet.

## License

Apache-2.0. See [LICENSE](LICENSE).
