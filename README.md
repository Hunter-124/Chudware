# Chudware

<p align="center">
  <img src="website/public/gallery/rover/hero-rear.webp" alt="Render of the Aries Mk IV two-rider rover, modeled in Chudware" width="820">
</p>

<p align="center">
  <a href="https://chudware.com">Website</a> ·
  <a href="https://chudware.com/gallery">Gallery</a> ·
  <a href="https://github.com/Hunter-124/Chudware/releases/latest">Download</a> ·
  <a href="docs/README.md">Docs</a>
</p>

Chudware is the CAD program I build and use for my own engineering work. It's a native
C++ parametric modeler on the [Open CASCADE](https://www.opencascade.com/) B-rep kernel:
constrained sketches, a real feature history, assemblies, drawings, and simulation, all in
one document. I can come back months later, change a dimension or a relation, and the
model rebuilds the way I meant it to.

It also has an AI copilot built in, plus an MCP server so outside agents (Claude Code,
Codex, opencode, and so on) can drive it. The point isn't to have an agent spit out a dead
mesh. Agents work through the same sketches, relations, and features I do, so whatever they
build is something I can open up and keep editing by hand.

It's open source under MIT. It's still pre-1.0, but I've already taken real projects from
first sketch to finished hardware with it.

## Things I've built with it

These are real projects, not demo parts. Every render, animation, drawing, and stress plot
below came out of the project's native Chudware documents. The photos are of the actual
builds. The [gallery](https://chudware.com/gallery) has the full set, including the
animations.

### Aries Mk IV rover

A two-rider, pedal-powered rover for a NASA HERC senior design project, carried all the way
to the final report in Chudware: welded frame, fold-and-stow hinge, steering, hydraulic
brakes, and a two-rider drivetrain. I did the exploded drawings, motion studies, and stress
checks on the load path in Chudware too. The front half folds 158° over the rear to fit the
5 ft transport cube. A topology study reshaped the suspension bulkheads and cut weld-toe
stress by 17%.

<table>
  <tr>
    <td width="33%"><img src="website/public/gallery/rover/exploded.webp" alt="Exploded view of the rover assembly"></td>
    <td width="33%"><img src="website/public/gallery/rover/fold.webp" alt="Rover front half folded over the rear inside the transport cube"></td>
    <td width="33%"><img src="website/public/gallery/rover/fea-rearbox.webp" alt="Von Mises stress contour on the welded rear suspension box"></td>
  </tr>
  <tr>
    <td>Exploded assembly</td>
    <td>Fold and stow, checked against the 5 ft cube</td>
    <td>Rear suspension box FEA, fillet welds modeled, 3 g corner load</td>
  </tr>
  <tr>
    <td><img src="website/public/gallery/rover/topology.webp" alt="Topology optimization of a suspension bulkhead plate"></td>
    <td><img src="website/public/gallery/rover/front-corner.webp" alt="Exploded drawing of the front corner with balloons and a parts list"></td>
    <td><img src="website/public/gallery/rover/arrangement.webp" alt="General arrangement drawing of the rover"></td>
  </tr>
  <tr>
    <td>Bulkhead topology study</td>
    <td>Front corner drawing, ballooned with a parts list</td>
    <td>General arrangement</td>
  </tr>
</table>

### TrueShot

A vision-assisted clay shooting rig that went from first measurement to a live range day in
23 days. A camera under the barrel finds the clay, a tracker predicts where it'll be when
the shot gets there, and a servo pulls the trigger when the two line up, and only while the
shooter is holding the arming button. I scanned the gun with my phone, registered the scan
into the model as the reference, and designed the front module, trigger set, and wiring
harness around it. Then I printed it, wired it, and took it to the range. The first two
machine-fired shots both broke their clays.

<table>
  <tr>
    <td width="33%"><img src="website/public/gallery/trueshot/trigger-exploded.webp" alt="Labeled exploded render of the trigger set"></td>
    <td width="33%"><img src="website/public/gallery/trueshot/module-open.webp" alt="Front module opened to show the Raspberry Pi and battery pack"></td>
    <td width="33%"><img src="website/public/gallery/trueshot/harness-routing.webp" alt="Routed wiring harness projected to plan and side views"></td>
  </tr>
  <tr>
    <td>Trigger set, exploded</td>
    <td>Inside the front module</td>
    <td>Harness routed in 3D, projected to a drawing</td>
  </tr>
  <tr>
    <td colspan="2"><img src="website/public/gallery/trueshot/build.webp" alt="Photo of the finished shotgun build with the trigger set and front module"></td>
    <td><img src="website/public/gallery/trueshot/scan-vs-body.webp" alt="Phone scan silhouettes compared with the modeled gun body"></td>
  </tr>
  <tr>
    <td colspan="2">The finished build</td>
    <td>Phone scan against the model</td>
  </tr>
</table>

*Range-tested on clay targets only, under range rules, with a person holding the arming
button for every shot.*

### RoboArm6

A six-axis desktop arm with a gear-driven parallel gripper. The whole thing was modeled in
Chudware: 17 unique printed parts, the servo layout, a motion study with all 36 bodies
checked pair by pair for interference, and FDM manufacturability reviews to catch thin
floors and unsupported roofs before printing. Then I printed it, wired it, and got it
running.

<table>
  <tr>
    <td width="25%"><img src="website/public/gallery/robo/final-iso.webp" alt="Render of the finished six-axis arm assembly"></td>
    <td width="25%"><img src="website/public/gallery/robo/build.webp" alt="Photo of the finished robot arm on a desk"></td>
    <td width="25%"><img src="website/public/gallery/robo/dfm-thin-floor.webp" alt="Forearm section views with thin floors highlighted in red"></td>
    <td width="25%"><img src="website/public/gallery/robo/gripper-review.webp" alt="Section views through the gripper assembly"></td>
  </tr>
  <tr>
    <td>Final assembly</td>
    <td>The real one</td>
    <td>Thin-wall DFM check</td>
    <td>Gripper section review</td>
  </tr>
</table>

## What's in it

Here's what I actually use day to day:

- **Parametric modeling.** Sketches with geometric relations and driving dimensions, a
  feature history, multi-body parts, sheet metal, weldments, and surfaces. Files save to a
  native `.step+` document, and STEP, IGES, STL, DWG/DXF and more import and export
  depending on the build.
- **Assemblies and drawings.** Mates, motion studies, interference checks, exploded views,
  BOMs, and drawing sheets with balloons and dimensions.
- **Simulation.** Structural FEA, topology optimization, fluid flow, piping networks, and
  industrial sizing. See the [simulation](docs/manual/guide-simulation.md),
  [piping](docs/manual/guide-piping.md) and [industrial](docs/manual/guide-industrial.md)
  guides for what each one covers and where it stops.
- **Manufacturing.** CAM toolpaths and FDM/DFM reviews.
- **Electronics.** A KiCad 10 project hub. You edit schematics and boards in KiCad, and
  agents edit through Chudware's ECAD operations.
- **Agents.** The built-in Copilot runs on the [Oh My Pi](https://github.com/can1357/oh-my-pi)
  runtime with your own model provider. The MCP server hooks up any compatible agent.
  Several agents can work on the same document at once.

<p align="center">
  <img src="docs/media/modeling.png" alt="The Chudware modeling workspace" width="720">
</p>

What you get depends on the build, the platform, and which external tools you have
installed. The browser version doesn't do everything the desktop app does. One more thing,
since this is engineering software: a command existing, or an example working, doesn't mean
a result is good enough for your design decision. Check the assumptions, mesh convergence,
and boundary conditions the way you would with any other tool. The
[format reference](docs/reference/README.md#how-this-fits-into-chudwares-interop-work)
separates what's implemented from what's planned.

## How it works

At a high level, the desktop app is a thin GUI over a shared engine daemon. Whether a change
comes from me in the GUI, from the built-in Copilot, or from an external agent over MCP, it
goes through the same path: edit the feature history, rebuild it in the kernel, show the
result.

```mermaid
stateDiagram-v2
    direction TB

    [*] --> Connecting : launch the app
    Connecting --> Ready : hostd found or spawned
    Connecting --> Ready : fallback, in-process engine

    state Ready {
        [*] --> Idle
        state "Agent turn" as AgentTurn

        Idle --> Editing : edit in the GUI
        Idle --> AgentTurn : Copilot prompt or MCP call
        AgentTurn --> Editing : agent calls CAD tools
        AgentTurn --> Idle : done

        Editing --> Rebuilding : commit the edit
        Rebuilding --> Idle : model updates
        Rebuilding --> Editing : rebuild error

        Idle --> Analyzing : run a study
        Analyzing --> Idle : results saved
    }

    Ready --> Saving : save
    Saving --> Ready
    Ready --> Lingering : last window closes
    Lingering --> Connecting : app reopens
    Lingering --> [*] : no clients or work left, daemon exits
```

- **GUI** (`host/`): one ImGui/OpenGL codebase, built natively for Linux, Windows and macOS
  and to WebAssembly for the browser.
- **Engine** (`core/`): `libchudware`, the C++ kernel on OCCT, hosted by the
  `chudware-hostd` daemon and reached over local IPC.
- **Services** (`services/`): the Python worker for MCP, the agent host, simulation jobs,
  ECAD helpers and the installer.

[ARCHITECTURE.md](ARCHITECTURE.md) has the full picture, and the frozen interface seams are
in [contracts/](contracts/README.md).

## Getting it

### Installers

Windows and Linux installers are on the
[latest release](https://github.com/Hunter-124/Chudware/releases/latest). There's no macOS
release yet, so on a Mac, build from source.

### Building from source

You'll need a C++20 toolchain, CMake 3.24+, Ninja, OCCT 7.9.x, Python 3.13 (3.12 works),
and Git. On Linux you'll also need the X11/Wayland/OpenGL and libcurl dev packages.
Everything else is fetched at pinned versions, so the first build needs internet. If you
want electronics, install KiCad 10 separately. It isn't bundled.

On Fedora:

```bash
git clone https://github.com/Hunter-124/Chudware.git
cd Chudware
sudo .github/scripts/install-fedora-deps.sh
PYTHON=python3.13 scripts/provision_venv.sh pytest
cmake -S core -B core/build-occt-linux -G Ninja \
    -DCMAKE_BUILD_TYPE=Release -DCHUDWARE_WITH_OCCT=ON
cmake -S host -B host/build-linux -G Ninja \
    -DCMAKE_BUILD_TYPE=Release -DCHUDWARE_ENABLE_CEF=OFF
./build.sh all
```

Then run it:

```bash
CHUDWARE_PYTHON="$PWD/.venv-mcp/bin/python" CHUDWARE_REPO="$PWD" ./host/build-linux/bin/chudware
```

A few notes:

- If you're short on memory, set `CMAKE_BUILD_PARALLEL_LEVEL=1` before `./build.sh all`.
- `provision_venv.sh` creates `.venv-mcp`, installs the pinned `requirements.txt`, and
  audits the runtime dependencies.
- The embedded browser (CEF) is optional. Fetch its SDK with `scripts/fetch_cef_posix.sh`
  if you want it.
- Linux and macOS use the system OCCT. On Windows, CMake pulls a pinned OCCT SDK. See the
  [Windows build guide](docs/reference/BUILD_WINDOWS.md), the
  [CMake presets](CMakePresets.json) and [`build.sh`](build.sh) for other targets.
- The GUI starts the shared `chudware-hostd` engine on its own. The
  [daemon reference](docs/reference/HOSTD.md) explains its lifecycle.

### Setting up the Copilot

The built-in Copilot runs the official [Oh My Pi](https://github.com/can1357/oh-my-pi) (OMP)
runtime as a separate process, with your own provider and model. I don't sell tokens. On
Linux x86-64, fetch and verify the pinned binary, then point Chudware at it:

```bash
OMP_RESULT=$(.venv-mcp/bin/python scripts/pin_omp.py ensure --target linux-x86_64 \
    --cache-dir "$HOME/.cache/chudware/omp") &&
CHUDWARE_OMP_BIN=$(printf '%s\n' "$OMP_RESULT" | .venv-mcp/bin/python -c \
    'import json, sys; print(json.load(sys.stdin)["path"])') &&
export CHUDWARE_OMP_BIN
```

Set it before you start the app. A daemon that's already running keeps its old environment.
The [OMP integration guide](docs/dev/omp-integration.md) covers other platforms and the
session lifecycle.

### Hooking up an external agent (MCP)

In the app, **Settings > AI > Connect** registers Chudware with Claude Code, Codex,
Antigravity or opencode in one click. From a source checkout you can do the same from the
command line. Run the dry run first, because it edits client config files:

```bash
.venv-mcp/bin/python services/installer/setup_mcp_clients.py --python "$PWD/.venv-mcp/bin/python" --dry-run
.venv-mcp/bin/python services/installer/setup_mcp_clients.py --python "$PWD/.venv-mcp/bin/python"
.venv-mcp/bin/python services/installer/setup_mcp_clients.py --detect
```

### Running it in a browser (experimental)

There's a Docker Compose deployment that serves the WebAssembly build. It's meant for
**one trusted person** on a Linux x86-64 host. Anyone who can reach it controls that
workspace, and the online Copilot doesn't work there.

```bash
git clone --depth 1 https://github.com/Hunter-124/Chudware.git
cd Chudware
docker compose -f web/compose.yaml up --pull always --no-build -d --wait
```

Then open <http://127.0.0.1:8300/app/>. You'll need Docker Engine with Compose v2.24.4+,
nested unprivileged user namespaces, and a browser with WebAssembly, WebGL2 and
cross-origin isolation. On Ubuntu 24.04+ you may need the
[AppArmor setup](web/README.md#ubuntu-2404-apparmor-setup) first. The
[web deployment guide](web/README.md) covers source builds, pinning, persistence, backups
and HTTPS.

## Status

Chudware is under active development and hasn't hit 1.0, so file formats and APIs can still
change. I use it for real work anyway, and I fix things as I run into them. If something
breaks for you, open an issue.

I also offer optional paid hosting. It helps fund the project, but it doesn't unlock any
features. Everything in this repo is the whole product.
[Get in touch](https://chudware.com/contact) if you're interested.

## Docs

- [Documentation index](docs/README.md): references, design records and generated guides.
- [Architecture](ARCHITECTURE.md) and [interface contracts](contracts/README.md).
- [Running tests](CONTRIBUTING.md#running-tests) and the [CI workflow map](docs/reference/CI.md).
- [UX quality map](docs/dev/ux-quality.md).
- [FEA verification report](docs/vv/FEA_VV_REPORT.md): measured results, failures included,
  for the build it names. It isn't blanket evidence for every version. The
  [simulation credibility program](docs/simulation/ACCREDITATION_PROGRAM.md) is a plan in
  progress, not an external accreditation.

## Repository layout

| Path | Contents |
|---|---|
| [core/](core) | Native engine and the `chudware-hostd` daemon |
| [host/](host) | Native and WASM GUI and renderer |
| [services/](services) | IPC, worker, MCP, agent host, installer and domain services |
| [contracts/](contracts/README.md) | Interface contracts |
| [corpora/](corpora/README.md), [fixtures/](fixtures), [samples/](samples) | Test fixtures and sample parts |
| [docs/](docs/README.md) | Design docs, references and developer notes |
| [packaging/](packaging) | Installers and release packaging |
| [scripts/](scripts), [tools/](tools) | Build, audit and developer tools |
| [web/](web/README.md) | Experimental self-hosted browser app |
| [website/](website) | chudware.com source |
| [assets/](assets), [vendor/](vendor), [extern/](extern) | Assets and vendored dependencies |
| [benchmarks/](benchmarks) | Performance and validity benchmarks |

Some saved identifiers still use the old `aicad` prefix so existing data keeps loading:
`.aicadvault`, `.aicm`, `refs/aicad/*` and `aicad.<x>/<n>` schema IDs.

## Contributing

Contributions are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md) and the
[Code of Conduct](CODE_OF_CONDUCT.md). Please report security issues privately through
[SECURITY.md](SECURITY.md).

## License

My code is [MIT](LICENSE), subject to third-party terms and the documented exceptions:

- The model classes in [`services/vision/cad_recode.py`](services/vision/cad_recode.py),
  derived from [filaPro/cad-recode](https://github.com/filaPro/cad-recode), and the optional
  CAD-Recode weights are CC-BY-NC-4.0, so they're non-commercial only.
- Optional SuiteSparse CHOLMOD is enabled by default when it's found, and it can link
  GPL-2.0-or-later code in-process. If you distribute a binary built with it, the GPL
  obligations apply, including license and corresponding-source requirements. Configure with
  `-DCHUDWARE_WITH_CHOLMOD=OFF` to leave it out.

See the [third-party notices](THIRD_PARTY_NOTICES.md), the
[dependency license ledger](contracts/licenses.md) and the
[open compliance register](contracts/license_debt.md) for the details.
