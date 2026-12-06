# ads-em: a Claude Code skill for antenna EM in Keysight ADS

Lets Claude run Momentum and RFPro simulations of antennas, feeds and RF boards from scripts, with no
GUI, and check each result against physics before it quotes a number.

Scripting ADS is the easy part. The hard part is knowing when a solve is wrong: the mesh preset that
makes non-passive data, port pins that sort as text, point ports that drop the probe inductance, pad
ports that go non-passive on dense boards, adaptive sweeps that stop short, far fields with an unknown
scale factor. This skill writes those lessons down, checks for them, and has Claude look at the
layout, the S-parameters and the pattern before it reports a number.

## What is in it

| File | What it does |
| --- | --- |
| [`SKILL.md`](skills/ads-em/SKILL.md) | The workflow and the failure modes, read by Claude when you ask for ADS EM work |
| [`feed-board.md`](skills/ads-em/feed-board.md) | The feed board process, from architecture to fabrication files and a bring-up plan |
| `scripts/run_ads.ps1` | Runs a script in ADS's Python with the licence variables RFPro needs |
| `scripts/rfpro_run.py` | Headless Momentum through RFPro: view, ports, mesh, adaptive sweep, run, report |
| `scripts/farfield.py` | Far fields per port from a finished run, RHCP/LHCP, axial ratio, XPD, gain normalised to the solver's own value |
| `scripts/look.py` | Renders the layout with pins and stack, the S-parameters with passivity, and RHCP/LHCP/total pattern cuts, to look at before reporting |
| `scripts/feednet.py` | Feed network maths without ADS: health of a supplied N-port (reciprocity, passivity, (S + S^T)/2), interpolation chosen by leave-one-out, closing an EM solve with its parts and antenna, active impedance, RHCP/LHCP check on pin phases, both port numberings, tuning on orderable values, Monte Carlo, planted-fault proof of a set of checks |
| `scripts/checks.py` | Passivity (largest singular value of S), sweep coverage, port order; exits 1 on failure |
| `scripts/rfio.py` | Touchstone and Momentum CITIfile readers and a writer |
| `scripts/ads_show.py` | Opens and captures designs and Data Displays in the running GUI through Keysight's `ads-mcp.exe` |
| `scripts/example_patch.py` | End-to-end example: builds a dual-probe patch, solves it, checks it, then far fields |
| `scripts/ads_api.py` | Builds a local index of every scriptable ADS class, method and AEL function, to grep before deciding something can't be done |

## Install

As a Claude Code plugin:

```
/plugin marketplace add yatroph/ads-em-skill
/plugin install ads-em@ads-em-skill
```

Or copy `skills/ads-em` into `~/.claude/skills/`.

You need Windows, your own licensed Keysight ADS (tested on ADS 2027 with EMPro 2026), and Python with
numpy, scipy and matplotlib for the plain scripts. The scripts find the newest ADS under
`C:\Program Files\Keysight` or `D:\`; set `HPEESOF_DIR` if yours is elsewhere. Nothing from Keysight is
included or redistributed.

## What it runs and what it sends

Everything runs on your machine. The plugin has no hooks, no MCP server of its own, and no network code.

- **Runs:** your ADS install's own Python (through `run_ads.ps1`), Momentum and RFPro solves, and
  Momentum's far-field step (`adsMomWrapper`). `ads_show.py` starts Keysight's `ads-mcp.exe` from your ADS
  install and talks to it over stdio. The plain-Python scripts need numpy, scipy and matplotlib.
- **Reads:** your designs, the results ADS writes, and the S-parameter files you point it at.
  `run_ads.ps1` reads the FlexNet licence server setting from the Windows registry (the
  `FLEXlm License Manager` key that Keysight License Manager writes) when `ADS_LICENSE_FILE` is unset.
  `ads_api.py` reads the installed ADS and EMPro Python packages and help files to build a local API index.
- **Writes:** ADS workspaces, solver runs, pictures and reports in the folders you pass; `ads_api.txt`
  next to where you run it. Keep that file to yourself: it quotes Keysight's documentation.
- **Sends:** nothing. The only network traffic is ADS's own licence checkout to the licence server you
  already use.

## Try it

From a clone of this repo:

```
git clone https://github.com/yatroph/ads-em-skill
cd ads-em-skill\skills\ads-em\scripts
powershell -NoProfile -ExecutionPolicy Bypass -File run_ads.ps1 example_patch.py C:\temp\demo_wrk
powershell -NoProfile -ExecutionPolicy Bypass -File run_ads.ps1 farfield.py C:\temp\demo_wrk lib=demo_lib cell=patch 2 f=2.4194 out=C:\temp\demo_out
py checks.py passive C:\temp\demo_wrk\simulation\demo_lib\patch\rfpro\000001\000002\work\proj.afs
```

On ADS 2027 the patch resonates at 2.419 GHz (S11 -14.4 dB), the probes are isolated by 33 dB, the data
is passive (largest singular value 0.990), and each probe gives 6.3 dB directivity and 2.0 dB gain on FR4.

Or just ask Claude: "simulate a 2.45 GHz probe-fed patch in ADS and give me its gain".

## Tests

`py tests/test_offline.py` (or `python -m pytest tests`) checks the file readers, writers, checks and
feednet without ADS; each physics check is also run on a planted fault it must catch. The live pipeline
is checked by running `example_patch.py` and `farfield.py` as above.

## Status

Version 0.2. Built during antenna and feed board design work in ADS. 0.2 adds what the first feed boards
taught: `feednet.py`, the ground-plate model, multi-band sweeps and the feed board checks. Issues and
pull requests welcome. Not affiliated with or endorsed by Keysight Technologies; ADS, Momentum,
RFPro and EMPro are Keysight trademarks.
