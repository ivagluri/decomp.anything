# Consolidating decomp.anything on macOS

Review snapshot, 17 December 2026. Keep [giveen](https://github.com/giveen/decomp.anything/commit/a37f31b9d77cfa800963e4fcdb66f4201a2adc37) as the integration base. It already contains the archived [final upstream revision](https://github.com/i12bp8/decomp.wtf/commit/575b4a30ed481ff5497dfb9ce4f599368a95a04a), plus 163 commits including REA, project recovery, Windows and CI work. Preserve the browser UI, Linux and WSL. Make Apple Silicon the first tested Mac host. Track Intel compatibility separately.

## Handoff at the Game Boy port

Resume on the local branch `integration/macos-first` in this checkout. The public giveen base lacks the three commits below. For another machine, transfer the branch with its Git history. The review file alone does not contain the changes. Keep project data, ROMs and endpoint credentials on the original Mac.

| Local commit | What changed | Evidence and limits |
| --- | --- | --- |
| `31b743f` | Apple Silicon tools and selected ports listed below | All 16 compiler outputs matched the Linux references on Apple Silicon when rechecked at `d36dda3`. This covers four synthetic inputs, including assembly only for agbcc. |
| `4410dd6` | Folder controls, recent sources and local helper selection | Chrome demo verified path copying, source display and launcher options with a simulated start. Tests cover automatic claims and saved options. A live helper restart was not tested. |
| `d36dda3` | Saved endpoint connection test | Chrome passed against a temporary local chat server. Automated tests cover authentication failure, timeout, invalid responses and saved address selection. The new button has not been tested against the user's server. |
| `033a3a5` | Game Boy leaf layer from the shared 8-bit history | SDCC compiles to exact SM83 bytes and the mgbdis split rebuilds through RGBDS, natively on Apple Silicon. |
| `af3bf38` + next | Game Boy in the app: import, matching, briefs, set-aside, resplit, export, page drop | A live server on a disposable home imported a synthetic ROM, matched its function in C through the page's Try path, and exported a tree that rebuilt byte for byte. A real 128 KiB MBC1 game (1991, hand-written assembly) also passed; see below. |
| `632ca28`…`16a37ca` | Game Boy assembly track: claim, judge, document, review, helpers, page | On the real game, 682 routines went on the track and one was documented. The judge refused a bare address and accepted the named version, and the export with it rebuilt byte for byte. The page was not checked in a browser. |
| `f821b5c`…`c79e1ff` | NES, CI lanes, Master System / Game Gear, C64, the focused lead fixes, and the shared tip's PS1 work with PS2 compiler overrides | See the sections below. The full suite passes on Apple Silicon: 1,648 passed, 283 skipped for tools or assets this Mac lacks, 8 strict xfails, no failures. That needs the demo builds: `projects/zlib-n64/prepare.py` (pinned zlib download), `projects/demo-gba/build.py`, `projects/demo-ds/build.py`, and the shipped N64 demo copied into `projects/demo-rom/build/` as CI does (its build needs `ld.lld`; GNU ld lays out its data differently). Ruff is clean, Pyright is at the new 30-error baseline. |

### Resume and verify

From the repository root on Apple Silicon, use the locked environment. On a fresh Mac, follow the [tool installation instructions](README.md) after syncing dependencies and before running the compiler check. The last command opens a disposable project workspace. The normal launcher uses `~/Decomp` unless `DECOMP_HOME` overrides it and may resume saved helpers. Use the bundled demo for testing.

```sh
git status -sb
git log -4 --oneline
uv sync --locked --group dev
uv run python tools/ci/check_mac_compilers.py
uv run pytest -q -rs tests/test_{helper_selection,app_server,agents,endpoints,claims,forks,fork_parts,engine_parts,fork_judge,fork_sync,hostenv,app_js,app_engine,fork_link,fork_rooms}.py
DECOMP_HOME="$(mktemp -d)" uv run decomp
```

The test command uses zsh or Bash. At `d36dda3`, 121 passed and 28 skipped due to missing demo ROM or build prerequisites and Ghidra/Java requirements. Ruff and JavaScript syntax checks passed. Pyright stayed at the then 35-error baseline (30 since `adc82d2`). Full CI, Intel Mac, Windows/WSL and PS2 execution under Docker remain unverified for this branch.

### 8-bit comparison (18 December 2026)

Compared in a separate bare review clone, with upstream 575b4a30, shared tip 532ae41f, SynapticDreams c5d3dd39 and talentoscope 529be387.

- **The shared tip carries most of the work.** `upstream..532ae41f` is 114 commits and 250 files (+36.7k lines). It includes the Game Boy, SMS/Game Gear and NES lanes, their assembly tracks and byte-for-byte exports, plus about 20 PS1 commits and helper/room changes. A trial merge into this branch conflicts in 55 files, almost all in app core.
- **The two tails barely overlap.** SynapticDreams adds 39 SMS/GG commits (270 files, +22.6k): resplit retention, annotation evidence, mapper qualification and review queues. talentoscope adds the C64 track and helper timeouts (63 files, +8k), and changes only 12 lines in the GB modules. Its 210c258 merge of an older `synaptic/main` re-adds disassemblers already in the shared tip. They share 14 touched files, all in app core.
- **Game Boy is the foundation.** SMS and NES assembly and export import `gb_build`, `gb_asm` and `export_gb`. C64 imports `gb`, `gb_asm` and `mos6502`. The order is GB, then NES, SMS from the SynapticDreams tail, and C64 from talentoscope. Port talentoscope's helper-timeout changes separately from platform code.
- **Port by hand. Neither cherry-pick nor merge works.** Giveen split the old `engine.py` into smaller modules (815 lines now). The forks grew the monolithic file to 4,000 lines, with about 200 platform references. Wire each platform into giveen's modules.
- **Every 8-bit tool has a macos-arm64 pin.** GBDK-2020 4.5.0 is native arm64, although its banner says "ppc". RGBDS 1.0.4 is a universal binary and mgbdis is a script. WLA-DX and cc65 build from source, which needs `toolchains._build` from the fork.

### Game Boy port (033a3a5 and later)

**Leaf layer.** Ported from 532ae41f: `sm83`, `gb`, `gb_hw`, `gb_mgbdis`, `gb_build`, `gb_asm`, `gb_trace`, `export_gb`, `export_gb_build` and `gbhw/`. Also ported are the SM83 part of `handwritten`, the SM83 decoder hook in `scoring`, `elfobj.function_from_payload`, GB detection in `detect` (keeping giveen's picked filenames) and the GBDK/mgbdis/RGBDS pins. Lint and type fixes leave ruff clean and Pyright at the 35-error baseline. PS1 GTE, Z80 and 6502 code was left out.

**App wiring.** `app/banked.py` (`BankedMixin`) holds import with tool auto-install, the SM83 compile route through `gb_build` with direct byte comparison, re-listing a function from its own bytes, hardware names and SDCC notes in briefs, a `data_regions` table, splitting again without losing matched work, and the RGBDS export. `twins` sets aside SM83 code no compiler writes, trims a function to a leading routine SDCC could write, and repeats both on a room member's copy. The drop zone in `app_home.js` recognises `.gb`/`.gbc` headers. The fork's monolithic engine was reference only: the hooks go through giveen's `_compile`, `_evaluate`, `_target_obj`, `_asm_text` and `_extra_brief`.

**Evidence.** 165 GB tests pass with native tools and none skipped. These cover import, claim, compile and MATCH through the engine, resplit, set-aside and trimming, and export rebuilding byte for byte. Two fork tests were adapted to giveen's views: the set-aside reason stays in the function's `asm_code` meta, and the page counts "N assembly" from the function map. The full suite has no new failures against f623459. Its 25 failures and 34 errors also occur there (missing demo ROM and build prerequisites, local `projects/zlib-n64`). Ruff is clean and Pyright stays at 35.

**Assembly track.** `app/asmtrack.py` (`AsmTrackMixin`) ports the fork's track for the Game Boy. Agents claim by `track="asm"` or by name and get a brief with a draft that already rebuilds the routine. `compile_and_diff`, and the page's Try button, send the text to `rom/gb_asm`'s six checks. An accepted routine is documented under its label's name, its DEFs become project symbols, renames rewrite documented text, and the export puts it in place of its bytes. A fifth of accepted routines are sampled for a person to keep or send back (`/api/documented/review`). Helpers can start on the track with their own prompt. Rooms refuse the track for now. The page shows documented routines, the "To document" and "Look over" filters, the review buttons and the launcher's track choice. Ported fork tests: `test_documented`, `test_asm_track` (`_left` takes `track=` as a keyword in giveen) and the three assembly-track export tests.

**Split fragments.** On the real game, mgbdis started 129 functions inside the previous function's last instruction. Each such split leaves an opcode stranded in one function and its operands read as code in the next. Both halves are now set aside as "split boundary" (`sm83.cut_short` and a neighbour check in `twins`), which the track treats as not code. A leading routine SDCC could write is still trimmed first.

**Not ported yet.** Room support for the track (`/collab/document`, the host judging again), user corrections to the split (the fork's `corrections` table and `_hints`), emulator coverage input, the `fingerprint` build identification, the fork's GB-specific `read_data`, and a set-aside reason in the function list UI.

**Real game (18 December 2026).** A user-owned 128 KiB MBC1 cartridge from 1991 imported in 5 s on Apple Silicon. mgbdis found 1,440 functions and its reassembly was byte-identical. The split marked 972 data regions (72 KiB). Set-aside took 835 functions (22.6 KiB). Their reasons fit hand-written assembly: 493 run into the next function, about 150 `jr` out of themselves, about 90 read `hl`/`h`/`l` first, and 30 pop their return address. No function was trimmed. Six of the 605 open functions matched in C on the first attempt: three `jp` thunks, a serial-port start, a wait loop on an HRAM flag, and an `sdcccall(1)` save/call/return through HRAM. The export with those six rebuilt the ROM with an identical SHA-1, also through the tree's own `build.py`. The game and its workspace stayed out of the repository.

### NES, CI and Master System (f821b5c and later)

**NES (`f821b5c`).** `mos6502`, `nes`, `nes_asm`, `nes_hw`, `export_nes` and `export_nes_build`, the cc65 pin built from source through `toolchains._build`, and the 6502 set-aside rules. `BankedMixin` now serves both lanes (`lane()`, `segments()`, re-import repair) and the assembly track judges ca65. On a user-owned game the track was dominated by "runs on into the next function" pieces, so whole routines are now handed out first, and `brk` padding counts as data.

**CI (`c6d8ed5`).** The macOS job installs GBDK-2020, RGBDS, mgbdis and cc65 and runs the Game Boy and NES tests; the Linux fixture job caches the same tools. An autouse fixture stops tests from installing tools themselves.

**Master System / Game Gear (`5d76a51`).** From SynapticDreams c5d3dd39: the Z80 decoder and set-aside rules, the SMS/GG splitter and its static analysis (mappers, bus state, stack, registers, traces), the WLA-DX judge and export, and the cartridge-profile gate. Source is accepted only after a supported mapping is declared in Settings (`/api/sms/profile`). WLA-DX builds from its pinned source in CI. 606 SMS tests pass here. Not ported: resplit retention and history, symbol-file import, research annotations, split corrections, the evidence and progress views, and the `fingerprint` toolchain identification (two tests are strict xfails). The ZEXALL test clones its source only with `DECOMP_FETCH_FIXTURES=1`. The MAME software-list extract (`smsdb/softlist.json`) holds CC0 hashes and board features, no titles.

**Commodore 64 (`365f82f`).** From talentoscope 529be387: `c64`, `c64_asm`, `c64_basic`, `c64_find`, `c64_hw`, `c64_rommap` (sk6502's ROM labels, ISC, in `licenses/`) and `c64_vice`, plus `py65` as a dependency. `app/c64lane.py` (`C64Mixin`) holds the import of programs, tapes, disks, cartridges and VICE snapshots, `$`-addressed reads and renames, the agent tools `create_function` and `delete_function`, cutting and joining routines, and callees-first ordering on the assembly track, which py65 judges. VICE is pinned for Windows only and is found on PATH elsewhere; it isn't installed here, so the tape-loading test skips. 46 C64 tests pass. Four are strict xfails for talentoscope features not ported (`flag_for_review`, `reset_project_progress`, `Manager._asm_repeat`, the console-specific helper tool list), and five assertions were narrowed to what this branch does. Claiming on a C64 project still needs `track="asm"`.

**Also in that commit.** The work prompt now forbids assembly through context.h macros (gamino), and a workspace opened from another place re-points projects whose stored folder is gone (valenvivaldi 881594df).

**PS1, batch A (`b011a0f`).** The shared tip's #2 and #66–#69, one commit each on `port/ps1`, then merged: mapping profiles with additive region rescans (`/api/mapping`), compiler profiles per source unit and overlay, ASPSX emulation selectable per profile, seven period GCC variants, and bounded linked probes comparing compiler configurations. The fork's docs, README and AGENTS sections and its batch compile memo were not carried (one strict xfail). Tests needing PS1 tools that aren't installed here skip.

**PS1, batch B, and PS2 overrides (`c79e1ff`).** The shared tip's #70–#81 and #85, one commit each: PSY-Q library signatures, GTE functions through trusted C intrinsics, small-data recipes from instruction evidence, PS1 debug symbol import, executable payloads inside archives, BIOS dispatch wrappers, measured matching guidance, instruction evidence in briefs, narrow-parameter variants, translation-unit source groups in exports, indexed CUE tracks and 2336-byte images, fixed-extent disc export, and the synthetic PS1 corpus. Not carried: the fork's docs, its objdiff data-symbol pairing (one strict xfail) and its batch compile memo. valenvivaldi 881594df lands on #66's unit profiles instead of a second profile system: the `mwcc-ps2` pin (through wibo; not installed or run here) and per-function compiler overrides (`compiler.functions`, `POST /api/compiler` with `function`) that the judge, drafts, regression tests, translation units and exports follow. There is no page control for a function override yet.

**Apple Silicon PS1 assembler finding.** The native `gcc-2.7.2-psx`/`gcc-2.8.1-psx` builds record gp0 = 0x4000 in `.reginfo` and bias GP-relative relocations against section symbols by it (immediate 0xC000); Linux builds record 0. Linked code is identical and the judge ignores section-symbol addends, and references to named symbols carry addend 0 on both. The corpus snapshot adds gp0 back, and both native recipes meet the Linux goldens.

**Linux x86 compilers on a Mac.** The registry used to count the host `gcc`/`clang` as "GCC (x86-64 Linux)" and its kin on any non-Windows host; a Mac's `gcc` is clang building Mach-O for arm64. These system compilers now count only on x86-64 Linux, and the tests built on them skip elsewhere instead of failing.

**Toolchain list (`db2d2dc`).** Each tool says what this computer can do with it (installed, no build, via WSL, via Docker) instead of one machine-wide warning.

### Leads, case by case (18 December 2026)

| Lead | Decision |
| --- | --- |
| alexander-james-gamino 93b89118 | Ported (`adc82d2`): header macros that paste in assembly are refused. Their model tiers, weighted claim queue and permuter handoffs are a scheduling design of their own, not ported. |
| bpstuder fcbc2fa1 | Ported (`adc82d2`): luvdis survives a partial `bl`; its patches must apply exactly once. Their Docker data-volume change is deployment-specific, not ported. |
| GuilhermeFaga unity-il2cpp | Two general fixes ported (`adc82d2`): an empty function is never an objdiff match, failed builds keep their errors, and the bridge re-mints its identity after "invalid API token". The IL2CPP platform (Windows x64 Unity through Ghidra, 2.5k lines) is not ported: no Mac target and no test asset here. |
| OMGitsMatt45 9095ba9f, db51687e | WSL path and explorer fixes ported (`adc82d2`). Their installer script changes target a website this repository doesn't carry. |
| SatyaSujitPasupuleti xbox360-import | Not ported: an experimental XEX import around Microsoft's proprietary XDK compiler. |
| ianderse 7c50de8f (maspsx) | Superseded by the shared tip's per-profile ASPSX selection (#67, being ported with the PS1 work). Its worker-process responsiveness change is an architecture change of its own, not ported. |
| mmatviyiv macho.py | Not ported: REA already reads Mach-O targets, and the app itself runs natively on the Mac. |
| Nexhas28 Swift app | Not wanted: it is a wrapper (it runs `uv run decomp` and shows the web UI in a WKWebView, with a native sidebar and overview), and assumes Docker and Rosetta for compilers this branch runs natively. A fully native client would be worth revisiting. |
| LeonardoLimaMH f3afca86 | The repository is no longer available. |
| talentoscope helper timeouts (529be387) | Not ported: they extend talentoscope's per-routine time budget for API helpers (05779db, 99a4e94), which this branch doesn't have. Port that helper loop as one piece of work if wanted. |

Forks to check for new work, with the commit each was reviewed up to: [FORK_WATCH.md](FORK_WATCH.md).

### Still open

- SynapticDreams' SMS app layer: resplit retention and history, symbol-file import, research annotations, split corrections and the evidence views.
- talentoscope's helper loop (per-routine time budget, timeouts, `flag_for_review`, `reset_project_progress`) and room support for the assembly track.
- A page control for per-function compiler overrides; running `mwcc-ps2` under wibo; the objdiff data-symbol pairing from #85.
- Real-game checks for the NES, Master System and C64 lanes in a browser, and a CI run of this branch.

## Integration branch

The `integration/macos-first` branch implements a first set of ports. The rest of the review below records the original assessment and remaining opportunities.

| Included here | Source |
| --- | --- |
| Apple Silicon N64 and PS1 compiler pins with Intel and Linux entries preserved | ianderse 589de11e, e87d34b7, 72718661 |
| Native agbcc archive and Mac data directory override | Nexhas28 88435261 and Shane McGovern's bbb8fef5 via talentoscope |
| OS certificate handling, shared WSL staging, PS2 overlays and Thumb boundaries | Valentin Vivaldi 85f20532, 04310cca, fb337957, f35fa4d2 |
| DS unit boundaries, instruction modes and optional local BIOS | OMGitsMatt45 2e09e466 |
| Firmware and DOS investigation guidance | eparadis 85356146 |
| Compiler startup errors reported to the caller | Adapted from talentoscope 96192bb2 |

The Mac compiler container is disposable per invocation. It uses the pinned Debian runtime already used by WSL and mounts the selected tools read-only. Only EE-GCC and its runtime take this route. Docker execution on Apple Silicon is still experimental.

The Linux reference hashes in `tools/ci/linux_compilers.sha256` came from the registry's x86-64 Linux compilers. Run `uv run python tools/ci/check_mac_compilers.py` with all four native compilers installed to repeat the comparison. Each source has three object hashes and one agbcc assembly hash. A changed digest needs investigation before updating these references.

The separate Swift app, PS1 and PS2 port runtimes, new 8-bit platform engines, and Mach-O tracker remain outside this branch. Current app updates still point at giveen. Until the integration branch is published, use this checkout's launcher to retain its changes.

## Integration plan

1. **Where work lives (implemented).** Show the project path and a labeled Open in Finder control in the header. List recent source files with modification times on the overview for projects that build from source. Use actual file timestamps, because an agent may try and revert several edits before a match. The match history remains the record of verified work.
2. **Local model scheduling (implemented).** Adapt LeonardoLimaMH d0dcff91 and f3afca86 for independent helper priorities and size limits. Preserve the existing queue by default, named requests and room coordination. Keep settings on restart.
3. **Connection feedback (implemented).** Agents & models shows the saved host and port. Test connection sends a short chat request for the saved model and displays the result inline. It sends no project data. This checks chat access only. Tool support and context capacity still depend on the server.
4. **Platform integrations.** Compare the common 8-bit history first, then test each platform's import and rebuild before enabling it. Keep the Swift client and console port runtimes separate from the cross-platform backend.

## Historical merge trials against giveen

Each row compares the indicated head independently against giveen. Commits count all commits after the archived tip for the five requested decomp.wtf forks. Files are changes since the merge base. Conflicts count Git conflict reports from a trial merge, which can miss incompatible behavior even when text merges cleanly.

| Source | Commits | Files | Conflicts | Recommended scope |
| --- | ---: | ---: | ---: | --- |
| [valenvivaldi](https://github.com/valenvivaldi/decomp.wtf/commit/f35fa4d2b2114d391f7a1d93d2e1110283c10e84) | 27 | 48 | 18 | Mac certificates and compiler container, then GBA boundaries, PS2 overlays and per-function profiles. Reconcile review and scheduling features separately. |
| [ianderse](https://github.com/ianderse/decomp.wtf/commit/88dad752060bc77abaf52729c7b6a0ab67ba3b91) | 141 | 148 | 20 | Native PS1 and N64 tools first. Then PS1 assembly fidelity, compiler diagnostics and local permuter. Keep port runtime optional. |
| [talentoscope](https://github.com/talentoscope/decomp.wtf/commit/529be387ce879b7ebb9e8dcf88a342bedef5a96a) | 153 | 276 | 57 | Game Boy, SMS/Game Gear, NES and C64 support. Preserve separate measures of documented assembly, successful reassembly and matched C. Separate helper timeouts from platform code. |
| [OMGitsMatt45](https://github.com/OMGitsMatt45/decomp.wtf/commit/b4cc422738341b14e542b7fa0b225c05a5927d26) | 848 | 1,130 | 66 | Review [DS import and ARM/Thumb handling](https://github.com/OMGitsMatt45/decomp.wtf/commit/2e09e46609c3ec701dedb0035fbb0e5206def432) and WSL fixes independently. Isolate native Windows tooling and the large PS2 C++/graphics runtime from the Python app. |
| [eparadis](https://github.com/eparadis/decomp.wtf/commit/85356146dd1cc3eb4189c204963ac45dbd45ce2e) | 3 | 5 | 1 | Only README conflicts. Adapt embedded firmware and DOS reconstruction notes for the existing analysis workflow. Preserve attribution and skip the replacement front page. |

## Original porting proposals and remaining checks

1. **Mac startup and analysis.** The current [host detection](src/decompnet/hostenv.py), [launcher](src/decompnet/app/launcher.py) and [service](src/decompnet/app/service.py) already have Mac paths. Run from a checkout first. Replace the blanket x86 warning in [setup](src/decompnet/app/cli.py) and [toolchain status](src/decompnet/toolchains.py) with per-tool availability. An arm64 registry entry alone doesn't prove a binary runs natively. Adapt [system certificate support](https://github.com/valenvivaldi/decomp.wtf/commit/85f205327bda02dd664c1c925e83af31f6549c03) and regenerate the lock. Its isolated trial conflicted only in uv.lock. Test a clean start, browser open, import, MCP connection and shutdown with Docker absent. Check launcher and updater destinations before distributing an app.
2. **Native matching.** Compare ianderse's [PS1 GCC](https://github.com/ianderse/decomp.wtf/commit/72718661ed534975dc10da29f42c093e4ac6169b), [binutils](https://github.com/ianderse/decomp.wtf/commit/e87d34b768ad211bb1994ddbfe2b7812cd467c89) and [KMC GCC](https://github.com/ianderse/decomp.wtf/commit/589de11ea07c60c6da5cfb79e2009abd17bf9a2e) against [Nexhas28's source builds and verification scripts](https://github.com/Nexhas28/decomp.wtf/tree/884352616c12f9b86bd86c71f166d62ccbb54bdf/macos/toolchains), especially its GBA agbcc. Choose one verified build per tool and host in [toolchains.toml](src/decompnet/toolchains.toml). Preserve existing pins for other hosts. Verify source, checksums and redistribution terms before shipping binaries. Compare objects from the same source, flags and paths against Linux, covering floating constants, diagnostics, and representative functions. Fail on one-sided crashes as well as byte differences. Keep [PS1 maspsx changes](https://github.com/ianderse/decomp.wtf/commit/7c50de8fd362ceb13e59dd7c71127227601b9c00) separate so a change of assembler cannot conceal a compiler regression.
3. **Optional Linux compilers.** Adapt [valenvivaldi's compiler container](https://github.com/valenvivaldi/decomp.wtf/commit/04310ccaf1f98c01ef30c6d0f111db7bb086801b). The isolated trial conflicted in compiler.py, project.py and toolchains.py. Reuse WSL staging, preserve existing Windows routing and restrict fallback to approved compiler families and their dependencies. The donor's parts-based predicate could also route unrelated Linux utilities. Test the i386 runtime archive path on Mac, including the existing Debian alternative. Keep compiler mounts read-only, bound writable work areas, disable container networking and enforce resource limits. Verify real EE-GCC execution under emulation before claiming PS2 support. Report unavailable tools individually. Native execution also needs explicit isolation review because auto mode can fall back to no sandbox.
4. **Expand by target.** [PS2 overlay filtering](https://github.com/valenvivaldi/decomp.wtf/commit/fb337957a98c0ad501d0534bc71c4fbf0d6abf4e) and [GBA Thumb BL boundaries](https://github.com/valenvivaldi/decomp.wtf/commit/f35fa4d2b2114d391f7a1d93d2e1110283c10e84) applied independently without text conflicts. Test both with small fixtures first. The PS2 compiler profile commit 881594df alone produced seven conflicts. Carry profiles through judging and exported rebuilds together. For each new platform require import, round-trip export and an independent byte comparison. Run the existing Linux and Windows checks alongside a Mac job.

## Other repositories worth tracking

- [Nexhas28](https://github.com/Nexhas28/decomp.wtf/tree/884352616c12f9b86bd86c71f166d62ccbb54bdf/macos) is the strongest additional Mac find. Its Swift app is a useful optional client later. Its branch removed Linux and Windows support and disabled PS2. A whole merge yielded 93 conflicts and diverges back at 8e2642a6. Check the actual registry and source because some Docker instructions remain in the README.
- [mmatviyiv's macos branch](https://github.com/mmatviyiv/decomp.wtf/blob/5c8d923ca1a43ea9d25bb1815c0962ff5f2b77fd/src/pet/macho.py) reads Mach-O function starts. Evaluate that reader against REA for Mac **targets** separately from running the app on a Mac. The fork adds a separate tracker.
- [SynapticDreams](https://github.com/SynapticDreams/decomp.wtf/commit/c5d3dd39b3d26edeb2af6ca24813664e3ebafc2e) and talentoscope share 114 commits beyond upstream through 532ae41f, with 39 unique commits each. Integrate the shared history once, then compare SMS mapping and resplit recovery against the C64 work. brbselling points at the same tip as SynapticDreams.
- [LeonardoLimaMH](https://github.com/LeonardoLimaMH/decomp.anything/commit/f3afca86e4154293916c25f6db554e052149265a) adds claim ordering, size filters and progress scopes on the giveen line. Compare its queue semantics with valenvivaldi's before changing how helpers acquire work. [alexander-james-gamino](https://github.com/alexander-james-gamino/decomp.wtf/commit/93b8911861130b411094a602909c33cc6e42226a) adds checks for assembly hidden in header macros. Review these independently of scheduling.
- Other focused leads include [GBA partial calls](https://github.com/bpstuder/decomp.wtf/commit/fcbc2fa18958a9c99ec69dccf4db8adabda12a75), [Unity IL2CPP](https://github.com/GuilhermeFaga/decomp.wtf/tree/unity-il2cpp) and [Xbox 360 import](https://github.com/SatyaSujitPasupuleti/decomp.wtf/tree/xbox360-import). Check existing coverage before importing overlapping features.

For ongoing maintenance, record donor SHA, local commit, tests and deliberate omissions for each port. Preserve authorship where possible. Compare subsequent donor changes from the recorded SHA and check equivalent patches before replaying them. Avoid automatic merges across the forks.

## Initial review evidence and limits

GitHub returned 331 direct fork records for the original and 25 for giveen. The quick scan used push dates later than fork creation to prioritize branch inspection, including non-default branches. This can miss nested forks, independent copies and changes outside that filter. Merge trials used a temporary bare repository and Git merge-tree. Individual commit trials used giveen's tree with the donor commit's parent as the synthetic base.

On macos-arm64, an isolated archive of a37f31b9 with locked dev dependencies passed 18 tests across test_hostenv.py, test_toolchains.py and test_wsl.py. Six skipped for missing KMC GCC, zstandard, or Linux with a cached EE-GCC archive. The registry listed runtime-i386, ee-gcc-2.96, agbcc, upx, wabt, kuna and adb as unsupported on this host. No donor binaries were executed during the initial assessment. At that baseline, app startup, compiler parity, container execution and full CI were unverified. See the handoff above for subsequent results.
