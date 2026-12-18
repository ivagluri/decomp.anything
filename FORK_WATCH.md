# Forks to check from time to time

Projects with work this branch might want. Each row records the last commit reviewed, so the next check only looks
at what came after it. What was taken from each, and why the rest wasn't, is in [FORK_REVIEW.md](FORK_REVIEW.md).
Last full pass: 18 December 2026.

## How to check

New commits on a fork since the reviewed commit, newest first:

```sh
gh api "repos/OWNER/REPO/compare/REVIEWED...main" --jq '.ahead_by, (.commits[] | .sha[0:8] + " " + (.commit.message | split("\n")[0]))'
```

`ahead_by` is 0 when nothing is new. For a branch other than `main`, put its name after the `...`. When a fork has
something worth taking, port it by hand onto this branch's modules (the forks keep the old single `engine.py`), record
it in FORK_REVIEW.md, and move the row's reviewed commit forward.

## Tracked

| Project | Branch | Reviewed up to | Last push seen | Watch for |
| --- | --- | --- | --- | --- |
| [giveen/decomp.anything](https://github.com/giveen/decomp.anything) | main | `a37f31b9` | 2026-11-23 | The integration base itself: merge or port its new commits first. |
| [SynapticDreams/decomp.wtf](https://github.com/SynapticDreams/decomp.wtf) | main | `c5d3dd39` | 2026-10-20 | Master System / Game Gear: resplit history, symbol import, annotations, split corrections (not ported yet). |
| [talentoscope/decomp.wtf](https://github.com/talentoscope/decomp.wtf) | main | `529be387` | 2026-10-25 | C64 lane changes; the API-helper time budget and timeouts (not ported yet). |
| [ianderse/decomp.wtf](https://github.com/ianderse/decomp.wtf) | main | `88dad752` | 2026-11-16 | PS1 matching (maspsx, compiler diagnostics), permuter, native Mac tools. Pushed since review. |
| [OMGitsMatt45/decomp.wtf](https://github.com/OMGitsMatt45/decomp.wtf) | main | `b4cc4227` | 2026-12-01 | DS import, ARM/Thumb, WSL and Windows fixes. Very active and very large: read commit by commit. Pushed since review. |
| [valenvivaldi/decomp.wtf](https://github.com/valenvivaldi/decomp.wtf) | main | `f35fa4d2` (and `881594df`) | 2026-10-17 | Mac certificates and compiler container, GBA, PS2 profiles, scheduling. |
| [eparadis/decomp.wtf](https://github.com/eparadis/decomp.wtf) | main | `85356146` | 2026-11-22 | Firmware and DOS analysis notes. Pushed since review. |
| [bpstuder/decomp.wtf](https://github.com/bpstuder/decomp.wtf) | main | `fcbc2fa1` | 2026-10-31 | GBA import fixes from real games. Pushed since review. |
| [alexander-james-gamino/decomp.wtf](https://github.com/alexander-james-gamino/decomp.wtf) | main | `93b89118` | 2026-10-24 | Match-integrity checks; claim queue and permuter handoffs. |
| [GuilhermeFaga/decomp.wtf](https://github.com/GuilhermeFaga/decomp.wtf) | unity-il2cpp | `eb6ba9a4` | 2026-10-15 | General fixes found while building Unity IL2CPP support. |
| [SatyaSujitPasupuleti/decomp.wtf](https://github.com/SatyaSujitPasupuleti/decomp.wtf) | xbox360-import | `f9a4032f` | 2026-10-16 | Xbox 360 import, if it stops depending on the proprietary XDK. |
| [mmatviyiv/decomp.wtf](https://github.com/mmatviyiv/decomp.wtf) | macos | `5c8d923c` | 2026-10-21 | Mach-O function starts, compared with what REA already reads. |
| [Nexhas28/decomp.wtf](https://github.com/Nexhas28/decomp.wtf) | main | `88435261` | 2026-10-17 | Mac source builds of the compilers. Its Swift app is a web wrapper, not wanted; a fully native client would be. |
| [brbselling/decomp.wtf](https://github.com/brbselling/decomp.wtf) | main | shared tip `532ae41f` | 2026-10-24 | Pointed at the same tip as SynapticDreams when reviewed. |

## Gone or finished

- [i12bp8/decomp.wtf](https://github.com/i12bp8/decomp.wtf): the original upstream, archived at `575b4a30`; giveen contains it.
- LeonardoLimaMH/decomp.anything (claim ordering, size filters, progress scopes at `f3afca86`): the repository no longer exists.
