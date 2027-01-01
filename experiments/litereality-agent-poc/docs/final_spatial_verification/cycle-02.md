# Final cycle 02 independent checks

The starting integration commit `6418ab90922a2d15d75d9f721a67a57ed5bc7a7d` remains blocked. The [prior report](README.md) records the earlier comparisons. Final verdicts belong to the exact announced candidate and coordination session.

| Offline selection | Passed | Failed | Finding |
| --- | ---: | ---: | --- |
| Original suite unchanged | 44 | 1 | Hard-linked lock overwritten. Original UUID and basename order cases fixed. |
| Additional core tests | 17 | 3 | Windows junction overwrite, explicit path mismatch and contradictory primary target missed. |
| Original installed predicate | 4 | 0 | All four inputs invalidate reuse. |
| Additional installed probes | 9 | 1 | Real solve selects the rejected +12 mm proposal as predecessor, measuring 13 mm instead of 4 mm. |

From the experiment directory, install the candidate twice in a private checkout of upstream `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`. Set PYTHONPATH to the experiment and private upstream src. Use separate invocations and fresh temporary roots so explicit probes are collected.

~~~powershell
$t = "tests/final_spatial_verification"
python -B -m pytest -p no:cacheprovider --confcutdir=$t -q $t
python -B -m pytest -p no:cacheprovider --confcutdir=$t -q "$t/adapter_probe.py" "$t/hooks_probe.py"
~~~

The layout probe substitutes the collision oracle, repair and proposal functions. The installed solver selects and records each branch. The first bad proposal measures 9 mm from +3 mm. The author probe runs installed author, acceptance and publication preparation with substitute module calls, negative assessment and interrupted repair. It checks refusal through final compile failure without exporting anything. This tests decision plumbing. The assessment itself and individual provider operations are outside that probe. The manifest test propagates adapter diagnostics into otherwise complete geometry to isolate strict handling.

Read-only history reproduced State B and all 12 downstream measurements from the earlier report. The installed predicate accepted the original Office layout and all four inventoried procedural assets passed cache checks. Synthetic copies reused unchanged content and invalidated altered dependencies, routes and geometry. No live operations were performed.
