# What Counts as a Production Part

The spec every generator, verifier, and data source answers to. A production
part is a shape where **every dimension has a cause**. Seven tests separate
it from a 3D toy:

1. **It has a job.** Every feature mounts, locates, seals, clears, or carries
   something. A feature you can't justify is decoration.
2. **Every dimension has an owner.** Interface dims are dictated by a mating
   part or a standard (bolt circle = the flange it bolts to; bore = the
   bearing's OD; gland = the O-ring section). Structural dims are dictated by
   load and stiffness. The rest are declared don't-cares under a general
   tolerance.
3. **Tolerances graded by function.** Tight where it fits (H7 on the bearing
   bore), deliberately loose everywhere else (ISO 2768-m). Tight everywhere
   is unmanufacturable cost; loose everywhere doesn't assemble.
4. **Material, condition, finish are chosen, not defaulted** — and consistent
   with the job, including the callout (6061-T6, black anodize; 4140 HT).
5. **A real process makes it economically.** Corner radii match cutters,
   thread depths are tappable, features reachable in minimal setups, stock
   sizes exist.
6. **It's mostly interfaces to standard content.** Fasteners, bearings,
   dowels, inserts, keys, seals. Production design is largely arranging
   catalog parts and giving them correct homes.
7. **It survives its load case with stated margin, and it can be inspected.**
   Datums match fixturing; critical dims are flagged.

## Consequences for data

- **Generation is function-first.** Roll the situation (what mounts to what,
  carrying what load), derive the part: interfaces from standards tables,
  structural dims from the FEA tier, callouts from the fit tables. The
  training target shows the causation chain, not a recital of dimensions.
- **Mating sets beat lone parts.** A shaft + housing + bearing triple forces
  every interface dimension to be caused. Single parts can fake it.
- **The verification ladder is the grade**: valid → dimensioned →
  manufacturable → toleranced → survives. Production training data reaches
  rung 5 when loads are stated, rung 4 otherwise.
- **Real released drawings are the calibration set.** Reverse-engineered
  submittal packages (drawing + model + analysis) define what rung-5 output
  looks like; synthetic volume imitates them, never the other way around.
- **A dataset of clean shapes with arbitrary numbers is negative training
  data** for this mission, regardless of size.
