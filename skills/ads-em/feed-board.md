# Feed board design in ADS: the process

How to take a feed network (hybrids, splitters or combiners, amplifiers, phase steps) from an idea to
fabrication files that can be ordered, so the board works the first time. Each step ends in a check
that can fail; a failed check sends the design back a step, and a limit is never loosened to pass it.
Look at the pictures at every step (SKILL.md, "Look before you report"). The numerical helpers are in
`scripts/feednet.py`.

## 1. Architecture from a cascade

Decide where the gain goes before drawing anything. Cascade noise figure and loss from the antenna
ports to the output: a combiner ahead of the first amplifier adds its loss straight to the noise
figure, so a lossy network usually wants an amplifier per element and combining after the gain. Write
the targets (noise figure, gain, match, isolation, phase, polarization per band) as numbers with a pass
rule each. Take each band's edges and polarization from its signal specification or a datasheet, and
write the source next to it.

For several bands on one output:
- **Phase steps.** A line gives its phase at one frequency only (a 90° line at L1 is 67° at L5). Use a
  high-pass section on one branch and a low-pass on the other, both centred at the geometric mean of the
  bands: their slopes match, so the difference stays within a few degrees across both.
- **Matching.** Match each element, not the combined port. With quadrature phasing the elements'
  reflections come back in anti-phase and end in the combiner's resistors, so the combined port never
  sees them and a match placed there does nothing.
- **Coupled bands.** Where the antenna couples one group of feeds into another, decide what each
  network presents in the other's band. A network matched there absorbs the other band's power; one
  that reflects it gives it back.
- **Part Q.** Check the loss before committing. A lumped dual-band match on high-Q pins can lose
  several dB in its own inductors while Bode-Fano allows a tenth of a dB: then the limit is part Q, and
  that band is better solved in the antenna than in the network.

## 2. Ideal schematic on the real antenna

Export the antenna's N-port S-parameters from Momentum (an .sNp), or take the sender's, and check it
first: `py scripts/feednet.py health <file>` (reciprocal, passive; see SKILL.md, "Antennas from other
tools"), `feednet.loo_error` to choose the interpolation, both port numberings if the direction is
unknown, and `activez` for what each pin needs. Drive it with ideal parts: ideal hybrids, ideal
splitters, phase steps. This shows the network does its job (polarization, beam steering, isolation)
before any copper exists. Compute the same cascade a second, independent way (your own script or a
second simulator) and require the two to agree; disagreement is a modelling error in one of them.

## 3. Stackup and line types

Fix the stackup from the fab house's standard stack (dielectric, thicknesses, copper weight) and set
it as the MSUB / .subst. Characterize every line type once in ADS (impedance, effective permittivity,
loss per length for each width you will use) and write them to a table. Every line in the design takes
its numbers from that table, so no width is typed twice.

## 4. One description for everything

Describe the board once, in code: part positions, routes, line lengths, pads, holes, and each part's
value group (the four arms of a rotated feed share values, so they stay alike). Generate from that
single description the circuit you simulate, the layout you draw and solve, the fabrication files and
the parts list. Add a check that reads the drawing back and compares it with the design: lengths, but
also positions (pads on feed points, holes where the mechanics need them). A board drawn by hand next
to a circuit typed by hand will drift apart, and the drift is found only at assembly.

## 5. Real parts in the circuit

Replace the ideal parts: microstrip lines from the table, resistors, the amplifier's vendor .s2p
(with its noise data), vendor capacitor and inductor models, and the parasitics the pads, vias and
ground leads add. Inductors: use the vendor's measured L and Q at your frequencies, not the nominal
value (small 0402 inductors can read several percent off it). Rerun the cascade and the targets from
step 1.

Put the pin and ground-return parasitics in the circuit before the first EM of the whole board: solve
one pin with its pad and first part, and one shunt part with its ground strap and via, as coupons. On a
high-Q dual-band board a guessed pin model put the first EM of the whole board far from the circuit's
prediction; with the pin and ground-return parasitics read from coupon solves, the circuit reproduced
the EM and could be tuned.

## 6. EM of the copper as drawn

Solve the drawn copper in Momentum (120 cpw, edge mesh Automatic) with a port at every part pad to
ground, not across part pads, then put the parts across those ports afterwards:
`feednet.close(S, outputs, loads)` with `series_s(part_z(...))` per part and the antenna's N-port on
its pins. It also returns the waves at the antenna, which give the accepted power and the drive's
polarization. Model the antenna's ground plate as it is (SKILL.md, "Ground and references"), and check
mesh convergence on that model. Check passivity and sweep coverage on every solve. For each specific
doubt (a line crossing a rail, a gap, a stub), solve a small coupon with its pass rule written before
the run, in minutes, instead of rerunning the board.

## 7. Tune on values you can order

Tune the parts on the EM closing, not the circuit: `feednet.descend` over each value group's orderable
values (the vendor's grid in the tolerance grade you will buy; check that grade exists at each value),
then pairs that act together. Score the worst case over every band and both port numberings, and put
each floor (XPD, match) in the score as a penalty: without one, the search trades XPD away for a
little accepted power. Score a high-Q, tight-tolerance part (a sub-pF series cap) at its nominal and
both tolerance edges.

## 8. Stability over the whole bandwidth

For boards with amplifiers: check each amplifier's K and mu with its own bias network, then the whole
board: close every loop through every amplifier on the EM solve, over the full range where the
amplifiers have gain (often decades wider than the band), for a set of loads (50 ohm, the antenna, and
each port open and shorted at many phases). A largest loop gain below 1 everywhere, with margin, is
a sufficient test of stability. Fix a failure with part values (coupling capacitors, stabilizing resistors)
before touching the layout.

## 9. Tolerances

Run a Monte Carlo over part values and amplifier gain and phase spread (`feednet.monte_carlo`), and
require the targets to hold across it. First run it with every tolerance zero and require the nominal
result back, then move one part by its tolerance and require a change. Report the median and the 5 %
worst, and the parts that move each target most: on rotated feeds the small matching capacitors set the
XPD spread, and a tighter grade on those few is cheaper than a redesign. Where matching between chains
matters, set a matching limit for bring-up.

## 10. Fabrication files and the checks on them

Write RS-274X Gerbers and Excellon drill files, read the written files back and render them, check the
layer order against the fab house's stack, and generate the BOM, placement and order files from the same
description. Then check the files themselves, not the design they came from:

- outline; copper inside the board; the plate in the Gerbers is the plate the EM solved
  (clearance count and radius)
- plated and non-plated drill lists (antenna pins usually not plated); every drill hit lands in copper;
  annular ring; vias tented
- minimum copper width and spacing; every part pad in copper
- mask open over every pad; a mask web between pads of different parts, including butted 0402s on one
  copper strip, so every part solders to its own land and does not tombstone
- paste inside pads; connector keep-outs clear
- BOM quantities, placement centres, order part numbers against the distributor's listing
- **polarization:** the solved pin phases give the wanted hand in every band and both numberings
  (`feednet.check_sense`)
- **BOM drives the result:** put the values read back from `bom.csv` on the EM closing and require the
  result file's numbers; a swapped value in the BOM passes every other check

Prove the checks with planted faults (`feednet.planted`): a copy of the files with one fault each must
fail at least one check, and a fault nothing catches means a missing check. Faults used on real
boards: a deleted copper region, a via or pin drill moved 0.5 mm, a pin hole made plated, a deleted
clearance, a mask opening across two parts, a placement centre moved 0.2 mm, a BOM quantity one short,
two BOM values swapped, an order line in the wrong tolerance grade, the phasing mirrored. Have someone
else review the Gerbers before ordering.

## 11. The note that goes with the files

Write down what the receiver needs and cannot see in the Gerbers: the exact in-band ranges and the
numbers in each (worst case, and the Monte Carlo 5 % worst); any doubt about the supplied antenna file,
with numbers and what you designed on; how the board mounts to the antenna; DC paths (which output is
shorted to ground through inductors, which needs a DC block if a receiver supplies bias); the assembly
side and anything unusual about it.

## 12. Bring-up plan before the boards arrive

Write the pass rules for the first board now: supply current, then S-parameters of each chain, looking
first where the stability margin was smallest, with the outputs open, shorted and loaded. For a rotated
feed, check the hand by the phase of S21 from the output to each pin. A board that passes these is ready
to join the antenna.
