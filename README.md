# Chudware

Chudware is open-source parametric CAD that I build and use for my own engineering work.
It's a native C++ app on the [OpenCASCADE](https://www.opencascade.com/) B-rep kernel:
constrained sketches, a real feature history, assemblies, drawings, simulation and CAM, all
in one native `.step+` document. It has an AI copilot built in, plus an MCP server so outside
agents (Claude Code, Codex, opencode) can drive it. Agents work through the same sketches,
relations and features you do, so whatever they build stays editable.

<p align="center">
  <img src="docs/media/ui-rover.png" alt="The Aries Mk IV rover top assembly open in Chudware" width="900">
</p>

<p align="center">
  <a href="https://github.com/Hunter-124/Chudware/releases/latest">Download</a> ·
  <a href="https://chudware.com">Website</a> ·
  <a href="https://chudware.com/gallery">Gallery</a> ·
  <a href="docs/README.md">Docs</a>
</p>

## Built with Chudware

These are real projects, designed in Chudware and then built.

<p align="center">
  <img src="docs/media/rover-exploded.gif" alt="Exploded view animation of the rover top assembly" width="540">
  <img src="docs/media/roboarm6-motion.gif" alt="Motion study of the six-axis robot arm" width="300">
</p>

| | |
|---|---|
| <img src="docs/media/ui-trueshot.png" alt="TrueShot assembly in Chudware's exploded view"> | <img src="docs/media/ui-roboarm6.png" alt="RoboArm6 assembly open in Chudware"> |
| **TrueShot**: a vision-assisted clay shooting rig, designed, printed and range-tested in 23 days. [Source CAD](https://github.com/Hunter-124/TrueShot/tree/HEAD/cad) | **RoboArm6**: a six-axis printed desktop arm with a gear-driven gripper. [Source CAD](https://github.com/Hunter-124/roboarm6/tree/HEAD/mechanical) |

The rover at the top is the **Aries Mk IV**, a two-rider NASA HERC rover carried from first
sketch to final report: welded frame, fold-and-stow hinge, drivetrain, brakes, drawings, FEA
and a topology-optimized bulkhead. The [gallery](https://chudware.com/gallery) has more.

## What's in it

- **Modeling:** sketches with relations and driving dimensions, a feature history, sheet
  metal, weldments and surfaces. STEP, IGES, STL, DWG/DXF and more import and export.
- **Assemblies and drawings:** mates, motion studies, interference checks, exploded views,
  BOMs and drawing sheets.
- **Simulation:** structural FEA on [Polyhedral-FEA](https://github.com/Hunter-124/Polyhedral-FEA),
  topology optimization, CFD and piping networks.
- **Manufacturing and electronics:** CAM toolpaths, FDM/DFM checks and a KiCad 10 project hub.
- **Agents:** the built-in Copilot runs on [Oh My Pi](https://github.com/can1357/oh-my-pi) with
  your own model provider, and the MCP server connects any compatible agent.

## How it fits together

```mermaid
flowchart TB
    subgraph clients["You and your agents"]
        direction LR
        GUI["Chudware app<br/>ImGui + OpenGL"]
        WEB["Browser app<br/>WebAssembly"]
        EXT["External agents<br/>Claude Code, Codex, opencode"]
    end

    subgraph hostd["chudware-hostd (shared engine daemon)"]
        direction LR
        CORE["libchudware<br/>sketch solver, features,<br/>assemblies, drawings, CAM"]
        OCCT["OpenCASCADE<br/>B-rep kernel"]
        PFEA["Polyhedral-FEA<br/>meshing + adaptive FEA"]
        SOLVE["Eigen, Spectra, CHOLMOD<br/>linear and modal solvers"]
    end

    subgraph services["Python services"]
        direction LR
        MCP["MCP server"]
        WORKER["Services worker"]
        OMP["Oh My Pi<br/>Copilot runtime"]
    end

    TOOLS["External programs<br/>CalculiX, OpenFOAM, KiCad 10,<br/>PrusaSlicer, Renode / QEMU"]

    GUI -- "local IPC" --> CORE
    WEB -- "WebSocket" --> CORE
    EXT -- "MCP" --> MCP
    MCP --> CORE
    CORE --> OCCT
    CORE --> PFEA
    PFEA --> OCCT
    PFEA --> SOLVE
    CORE <--> WORKER
    WORKER --> OMP
    OMP -. "CAD tools" .-> CORE
    CORE --> TOOLS
    WORKER --> TOOLS
```

The app is a thin client over `chudware-hostd`, which hosts the C++ engine. Copyleft tools
like CalculiX, OpenFOAM and KiCad only ever run as separate processes.
[ARCHITECTURE.md](ARCHITECTURE.md) goes deeper.

## Get it

Windows and Linux installers are on the
[latest release](https://github.com/Hunter-124/Chudware/releases/latest). There's no macOS
release yet.

To build from source on Fedora (for other platforms see the
[Windows guide](docs/reference/BUILD_WINDOWS.md), [`build.sh`](build.sh) and the
[CMake presets](CMakePresets.json)):

```bash
git clone https://github.com/Hunter-124/Chudware.git && cd Chudware
sudo .github/scripts/install-fedora-deps.sh
PYTHON=python3.13 scripts/provision_venv.sh pytest
cmake -S core -B core/build-occt-linux -G Ninja -DCMAKE_BUILD_TYPE=Release -DCHUDWARE_WITH_OCCT=ON
cmake -S host -B host/build-linux -G Ninja -DCMAKE_BUILD_TYPE=Release -DCHUDWARE_ENABLE_CEF=OFF
./build.sh all
CHUDWARE_PYTHON="$PWD/.venv-mcp/bin/python" CHUDWARE_REPO="$PWD" ./host/build-linux/bin/chudware
```

You'll need a C++20 toolchain, CMake 3.24+, Ninja, OCCT 7.9.x and Python 3.13.

To connect an external agent, use **Settings > AI > Connect** in the app, or from a source
checkout (check the dry run first, since it edits client config files):

```bash
.venv-mcp/bin/python services/installer/setup_mcp_clients.py --python "$PWD/.venv-mcp/bin/python" --dry-run
.venv-mcp/bin/python services/installer/setup_mcp_clients.py --python "$PWD/.venv-mcp/bin/python"
```

The [Copilot setup](docs/dev/omp-integration.md) and the experimental
[browser deployment](web/README.md) each have their own guide.

## Status

Chudware is pre-1.0, so file formats and APIs can still change. I use it for real work
anyway and fix things as I hit them. If something breaks for you, open an issue.
Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md), and report security
issues privately through [SECURITY.md](SECURITY.md).

## License

My code is [MIT](LICENSE), with two exceptions:

- The CAD-Recode model classes in [`services/vision/cad_recode.py`](services/vision/cad_recode.py)
  and their optional weights are CC-BY-NC-4.0, so non-commercial use only.
- SuiteSparse CHOLMOD, which is enabled when found, links GPL-2.0-or-later code, so a binary
  distributed with it carries GPL obligations. Build with `-DCHUDWARE_WITH_CHOLMOD=OFF` to
  leave it out.

Details are in the [third-party notices](THIRD_PARTY_NOTICES.md) and the
[license ledger](contracts/licenses.md).
