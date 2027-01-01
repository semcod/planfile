---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "planfile-installed-versions-20270101",
  "kind": "analysis",
  "version": 1,
  "title": "Installed Planfile versions and their consumers (2027-01-01)",
  "status": "proposed",
  "owner": "semcod/planfile",
  "scope": "repository",
  "created": "2027-01-01",
  "updated": "2027-01-01",
  "review_after": "2027-04-01",
  "source_revision": "9992c924e56f96eeb1b826fbbdf61ddcb5ecd13c",
  "affected_repositories": [
    "semcod/planfile",
    "maskservice/c2004"
  ],
  "evidence": [
    "repo://docs/workspace-github.md",
    "github://semcod/planfile/pull/827"
  ]
}
---

# Installed Planfile versions and their consumers (2027-01-01)

<!-- docs:section question -->
## Question

Which Planfile version does each environment and scheduled service of the
development host run (PLF-44587)?

<!-- docs:section scope -->
## Scope

One development host, read on 2027-01-01. Nothing was upgraded. The current
release is 0.1.139 (`bb89982`).

<!-- docs:section method -->
## Method

Each interpreter reported its package metadata, the imported version and the
file path. The systemd user units showed which installation a service starts.

### Repeat the check

Run this from a directory outside the checkout with each interpreter:

```sh
python -I -c "import importlib.metadata as m, planfile; print(m.version('planfile'), planfile.__version__, planfile.__file__)"
```

Different first and second values show an editable installation with old
metadata. A path in the checkout shows that the installation follows it.

<!-- docs:section evidence -->
## Evidence

The revisions come from the Git history of this repository and the start
commands of the units. The release is described in pull request #827.

<!-- docs:section facts -->
## Facts

The host runs five versions of the code. The scheduled GitHub synchronization
and the `planfile` command are current. Three Python environments report a
package version that differs from the code they run.

| Installation | Package metadata | Code that runs | Source |
| --- | --- | --- | --- |
| `planfile` command in `~/.local/bin` | 0.1.139 | 0.1.139 | `bb89982`, PyPI release and runtime snapshot |
| Fleet sync archive | none | 0.1.137 | `bfa57c6`, archive pinned by SHA-256 |
| Repository `.venv` | 0.1.131 | 0.1.134 | Editable, primary checkout at `100b7e7` |
| `~/.venv` | 0.1.123 | 0.1.134 | Editable, primary checkout at `100b7e7` |
| `~/miniconda3` | 0.1.132 | 0.1.134 | Editable, primary checkout at `100b7e7` |
| pyenv 3.12.0 | 0.1.132 | 0.1.132 | Package index |
| Central Planfile container | 0.1.132 | Not compared | Container image |
| c2004 autosync runtime | 0.1.127 | Not compared | Wheel pinned by a lock file in `maskservice/c2004` |
| `/usr/bin/python3` | Not installed | None | None |

The earlier 0.1.123 reading came from `~/.venv`. The system Python has no
Planfile package.

### Scheduled consumers

| Service | Installation | Kind of pin |
| --- | --- | --- |
| `planfile-workspace-github` | Runtime snapshot of `bb89982`, started with the repository `.venv` interpreter | Explicit |
| `onedev-agent-planfile-sync`, `fixos-planfile-sync`, `twinerd-planfile-sync` | `planfile` command | Explicit |
| `planfile-fleet-sync` | Archive of `bfa57c6`, started with the repository `.venv` interpreter | Explicit, verified at start |
| `planfile-platform-github-sync` | Repository `.venv` | None, follows the primary checkout |
| `c2004-planfile-drift` | `~/miniconda3` | None, follows the primary checkout |
| `c2004-planfile-autosync` | c2004 autosync runtime | Explicit lock file |

<!-- docs:section hypotheses -->
## Cause

An editable installation runs the code in the primary checkout. Its metadata
keeps the version from the time of installation. An update of the checkout
therefore changes three environments and two scheduled services at once,
without a new installation. The checkout is behind the main branch because it
holds an uncommitted change and an old Git lock file.

<!-- docs:section limitations -->
## Limitations

The code in the central container and in the c2004 runtime was not compared with
a revision. Other units also mention Planfile. Their use of an installed package
was not examined.

<!-- docs:section recommendations -->
## Recommendations

1. Give `planfile-platform-github-sync` and `c2004-planfile-drift` an explicit
   installation. The `planfile` command already provides one.
2. Replace the editable installations in `~/.venv` and `~/miniconda3` with a
   release, or remove them if nothing uses them.
3. Move the fleet sync archive to 0.1.139 after a comparison run.
4. Keep the c2004 pin until its owner repository changes the lock file.

Each step changes a running service or a shared environment. It needs a
decision by the owner of this host.
