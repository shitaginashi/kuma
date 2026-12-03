# Versioning and branch conventions

This document defines versioning for scripts and the release/development branch roles used by this repository. It does not version YAML schemas.

## Script versions

Only scripts use the four-part version format:

```text
major.minor.mark.revision
```

This is a repository-specific scheme, not Semantic Versioning.

- **Major** tracks pipeline-level changes.
- **Minor** tracks workflow-level changes, including subcomponents and FSM behavior.
- **Mark** identifies an iteration bounded by deliverables or requirements.
- **Revision** identifies commits that change that script. Increment the revision once for each commit that modifies the script. When the mark advances, reset the revision to `0`.

A script's version describes that script; do not apply this format to every file or to YAML data/schema documents. Keep version changes tied to the script changes they identify.

### PoC and maturity gates

- PoC script versions begin in the `0.0.y.x` line.
- A script may move to the `0.1.y.x` line only when it accepts its intended inputs, produces the expected outputs, satisfies all stated requirements, and has all load-bearing features implemented and reachable. The full optional feature set is not required for this gate.
- A script may move to the `1.z.y.x` line only when the pipeline/orchestrator can invoke it and obtain its expected result. This gate is operational: verify that the invocation path works; do not treat planned or merely documented integration as support.

### YAML schema versions

YAML schemas use their own independent version labels (`v1`, `v2`, …). Script version changes do not imply a YAML schema version change, and YAML schema evolution does not use the four-part script version format.

## Branch roles

- **`main`** is the release branch. KUMA is the source of release versions; KURO consumes releases from KUMA.
- **Next-generation/test work** may use an `ng` branch or a repository-qualified name such as `<repo>.ng` (for example, SHIRO's test line).
- **Development work** may use `dev` or numbered variants such as `dev1`; a repository-qualified form such as `<repo>.dev` is also acceptable when it makes the branch's ownership clearer.
- Use `ng` for next-generation or integration testing, and `dev` variants for additional ongoing development. Promote work to the release branch only when it is ready to be released.

Branch names identify the work line; they do not replace script versions or YAML schema versions.
