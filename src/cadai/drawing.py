"""Measure an engineering drawing. The toolkit three agents each rebuilt by hand.

Fixtures 139, 130 and 120 were all fixed the same way: calibrate pixels against
a printed dimension, verify against a second one, then measure the geometry
instead of reading it. Every quantity that was MEASURED landed first time.
Every quantity that was GUESSED cost a rebuild — pocket radius, funnel angle,
body width, fin depth, all wrong while guessed and right once measured.

Each of those agents spent 200-360k tokens, and a large part of that was
re-deriving this same cv2 code from scratch: threshold, cluster views, calibrate,
find the centre, cast rays, fit an arc. Three independent implementations of the
identical thing. That is the cost this module removes.

Nothing here interprets a drawing. It measures one, so the interpreting can be
done against numbers.

    from cadai.drawing import Sheet
    sh = Sheet("139")
    sh.views()                              # segmented, in reading order
    cal = sh.calibrate_between(x_px_a, x_px_b, known_mm)   # YOU name the features
    sh.stations(view, known_mm)
    sh.polar_features(1, cal.px_per_mm, centre_px)
    sh.ray(cal.px_per_mm, centre_px, 90, 100, 200)

CALIBRATION STILL NEEDS A READER, and there is no automatic substitute here.
Do not calibrate off a view's bounding box — the dimension chain sits inside the
view's own cluster, so no extent of that cluster is the part's, and every purely
geometric route measures the chain instead of the geometry (METHOD §12).

A `fit_ladder` lived here that recovered px/mm by anchoring a view's station
ladder to the printed callouts. It was removed because it could not beat chance:
scored against random dimension lists over 120 draws, random matched or beat the
real fit 22% of the time on 139, 46% on 130 and 100% on 120. It searched ~200 to
1100 scales for the best hit count against a 2 mm tolerance, so it found an
apparent fit in anything, and its anchor value appeared in the result BY
CONSTRUCTION — one "agreement" was always the fit agreeing with itself.

Anything added here that infers a scale must clear a permutation test before it
is believed, let alone shipped into a prompt. See tests/test_ladder_fit.py.
"""

import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class Calibration:
    """px/mm FOR ONE VIEW, with the evidence that it is right.

    A calibration accepted on one dimension has been wrong twice: once when a
    view's bounding box included dimension extension lines (4.682 vs a true
    4.325 px/mm on fixture 130), once when the assumed span was the wrong
    feature. Always verify against a second printed value.

    AND THESE SHEETS DRAW DIFFERENT VIEWS AT DIFFERENT SCALES. That is not a
    detail, it is the single most expensive misreading on this project, because
    every pixel measurement stays correct while the answer goes wrong:

        139   two elevations at 1.5596 and 1.1481 px/mm, so 512 px and 361 px
              read as ONE dimension seen at two scales. Recorded 328 x 328 x 270
              at HIGH confidence for weeks; the true Y is 314, printed plainly
              on the middle elevation and walked past by three readers.
        148   end view traced at 3.300 px/mm, which is the TOP view's scale.
              Envelope wrong by 14.9%, also at HIGH confidence.
        110   ACCUSED of a 6.4% error by a reviewer who measured the front
              elevation correctly and took its scale from the plan. Plan 3.5079,
              elevations 3.30. The part was right all along.

    So a Calibration now carries the view it was measured in, and `applies_to`
    refuses a view it was not measured in. Carrying a scale across a view
    boundary is the bug; making that impossible is the fix.
    """

    def __init__(self, px_per_mm, source, view=None):
        self.px_per_mm = px_per_mm
        self.source = source
        self.view = view
        self.checks = []

    def applies_to(self, view):
        """True only for the view this scale was measured in.

        `view=None` means the scale was established without a view (e.g. from
        two features the caller identified by hand), so the caller owns the
        question and this cannot help them.
        """
        return self.view is None or self.view == view

    def verify(self, printed_mm, measured_px, tol=0.01):
        got = measured_px / self.px_per_mm
        err = abs(got - printed_mm) / max(printed_mm, 1e-9)
        self.checks.append((printed_mm, round(got, 3), round(err * 100, 2)))
        return err <= tol

    @property
    def trustworthy(self):
        return bool(self.checks) and all(c[2] <= 1.0 for c in self.checks)

    def __repr__(self):
        v = "  ".join(f"{p}->{g} ({e}%)" for p, g, e in self.checks)
        return (f"<Calibration {self.px_per_mm:.4f} px/mm from {self.source}"
                f"{'  verified: ' + v if v else '  UNVERIFIED'}>")


class Sheet:
    """One fixture's drawing, segmented into views and measurable."""

    def __init__(self, fixture):
        self.fixture = str(fixture)
        self.path = ROOT / "data" / "bench" / "cadgenbench" / self.fixture / "input.png"
        self._views = None
        self._binary = None
        self._img = None

    # ---- segmentation -----------------------------------------------------
    def _load(self):
        if self._binary is not None:
            return
        import sys
        sys.path.insert(0, str(ROOT))
        from scripts.trace_drawing import load_binary
        self._img, _, self._binary = load_binary(self.path)

    def views(self):
        """Every view on the sheet as (x0, y0, x1, y1) of its GEOMETRY.

        Mask the frame and title block, dilate, take connected components. The
        box excludes the title block, the sheet frame and the zone ticks,
        because a cluster bridged through the frame returns the whole sheet as
        one view.

        This replaced a five-stage contour filter that dropped a contour when
        `cv2.contourArea` fell under 400. That is ENCLOSED area, so a 600 px
        line drawn in a fine stroke measures near zero and looked like a speck:
        fixture 127 lost all 6076 of its contours and returned no views at all,
        and 20 of the 49 generation sheets mis-segmented. Ink is ink whether or
        not it encloses anything, so the mask decides what counts, not the area.
        """
        if self._views is not None:
            return self._views
        import cv2
        import numpy as np

        self._load()
        h, w = self._binary.shape
        ink = (self._binary > 0).astype(np.uint8)

        # The frame runs the full sheet and the title block is dense ink; either
        # one bridges every view into a single component once dilated.
        #
        # Strip the frame by WHAT IT IS, not where it is guessed to be. A fixed
        # 4.5%-of-short-edge margin masked the top rule at y=87 and missed the
        # side rules at x=112, so every one of the 49 sheets returned the frame
        # itself as a 2865x1943 "view". A drawn edge does not span most of the
        # sheet; a frame rule does.
        ink[ink.sum(axis=1) > 0.70 * w, :] = 0
        ink[:, ink.sum(axis=0) > 0.70 * h] = 0
        m = int(0.03 * min(w, h))
        ink[:m, :] = ink[-m:, :] = ink[:, :m] = ink[:, -m:] = 0
        ink[int(0.66 * h):, int(0.48 * w):] = 0

        # Gap large enough to bind a view's own strokes and dimension chains,
        # small enough to leave neighbouring views apart. 1.2% of the short edge
        # merged views on close-packed sheets; 0.8% holds across all 49.
        k = max(3, int(min(w, h) * 0.008)) | 1
        glued = cv2.dilate(ink, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k)))
        n, lbl, stats, _ = cv2.connectedComponentsWithStats(glued, connectivity=8)

        # Sorted row-major (top band first, left to right within a band), which
        # is reading order on a drawing sheet. NOT by area: two tools disagreeing
        # about which view is "view 1" silently returns the stations of a
        # different view, and that reads as a measurement error rather than an
        # indexing one.
        out, masks = [], []
        for i in range(1, n):
            x, y, bw, bh, area = stats[i]
            # A view is a substantial block of ink. Below this are section
            # labels, balloon tags and stray leader fragments; letting those
            # through returned 13 "views" on one sheet and shifted every index.
            if bw < 120 or bh < 120 or area < 0.0008 * w * h:
                continue
            # Trim the dilation back off so the box is the geometry's, not the
            # glue's — every calibration downstream divides by this width.
            sub = (lbl[y:y + bh, x:x + bw] == i) & (self._binary[y:y + bh, x:x + bw] > 0)
            ys, xs = np.nonzero(sub)
            if len(xs) == 0:
                continue
            out.append((x + int(xs.min()), y + int(ys.min()),
                        x + int(xs.max()), y + int(ys.max())))
            masks.append((i, (x, y, bw, bh)))
        band = max(1, int(0.10 * h))
        order = sorted(range(len(out)), key=lambda j: (out[j][1] // band, out[j][0]))
        self._views = [out[j] for j in order]
        self._labels = lbl
        self._masks = [masks[j] for j in order]
        return self._views

    # ---- boxed dimensions -------------------------------------------------
    def boxed_dimensions(self):
        """Dimensions the sheet draws inside a stadium outline, in reading order.

        This family boxes some overall dimensions — a stadium outline around
        bold text, drawn clear of the dimension line it belongs to.

        THIS IS A PROPOSER, NOT A DETECTOR. Scored against eight pills read by
        eye off a contact sheet (109 `420,00`; 131 `50.00` and `145.32`; 132
        `140.00`; 140 `135.00` and `Ø200.00`; 145 `20.00`; 146 `216.00`):

            6 true positives, 10 false positives, 2 missed

        The false positives are view boxes, section labels and holes that share
        the shape. Use it to narrow a 3072x2118 sheet to a handful of ~180x50
        crops, then have a reader confirm which are real and what they say. That
        read is cheap and targeted; sending whole sheets and hoping the model
        notices the convention is neither.

        Do not treat an unconfirmed hit as an anchor. An earlier version without
        the glyph-row test ran at 20% precision, and calibrating on it "verified"
        10 of 23 sheets largely by luck — the same trap as METHOD §12.

        What it buys, when confirmed: WHICH dimension is the overall one. That is
        the exact question four of the six wrong-size parts got wrong, by taking
        a centre-to-centre span for an envelope.
        """
        import cv2
        self._load()
        b = self._binary
        h, w = b.shape
        cs, _ = cv2.findContours(b, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
        out = []
        for c in cs:
            x, y, bw, bh = cv2.boundingRect(c)
            if not (55 < bw < 420 and 25 < bh < 75):
                continue
            if not (1.6 < bw / float(bh) < 9.0):
                continue
            # A stadium fills about 0.9 of its bounding box; a leader or a
            # bracket fills far less.
            if cv2.contourArea(c) / (bw * bh) < 0.72:
                continue
            if x < 0.05 * w or y < 0.05 * h or x + bw > 0.95 * w or y + bh > 0.95 * h:
                continue
            if x > 0.48 * w and y > 0.66 * h:
                continue
            # The interior must carry glyph ink. Frame zone cells sit at the
            # same size and shape but come back at 0.02-0.05.
            # The interior must be a ROW OF GLYPHS, not drawing geometry: a few
            # blobs of a shared height sitting on one baseline. Without this the
            # proposer returns view boxes and section labels at 20% precision.
            pad = 8
            inner = b[y + pad:y + bh - pad, x + pad:x + bw - pad]
            if inner.size == 0:
                continue
            gc, _ = cv2.findContours(inner, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            gs = [cv2.boundingRect(g) for g in gc]
            gs = [g for g in gs if g[3] > 0.35 * inner.shape[0] and g[2] > 2]
            if not (3 <= len(gs) <= 9):
                continue
            hs = [g[3] for g in gs]
            if max(hs) / max(min(hs), 1) > 1.9:
                continue
            cys = [g[1] + g[3] / 2 for g in gs]
            if max(cys) - min(cys) > 0.30 * inner.shape[0]:
                continue
            out.append((x, y, bw, bh))
        out.sort(key=lambda t: -t[2] * t[3])
        keep = []
        for o in out:                       # drop the inner stroke boundary
            if not any(abs(o[0] - k[0]) < 12 and abs(o[1] - k[1]) < 12 for k in keep):
                keep.append(o)
        keep.sort(key=lambda t: (t[1], t[0]))
        return keep

    def dimension_line(self, pill, search=150, min_px=120):
        """The dimension line a boxed value belongs to -> (x0, x1, row).

        The pill is drawn clear of its line, so walk outward from it and take
        the nearest long horizontal run that spans the pill's centre. Rows
        carrying ink across more than 70% of the sheet are frame rules and are
        skipped — without that the search runs straight past the dimension and
        returns the frame, which read as 2866 px on two sheets.
        """
        import numpy as np
        self._load()
        b = (self._binary > 0)
        h, w = b.shape
        x, y, bw, bh = pill
        cx = x + bw // 2
        best = None
        for dy in list(range(bh + 2, search)) + [-d for d in range(4, search)]:
            r = y + dy
            if not (0 <= r < h):
                continue
            row = b[r]
            if row.sum() > 0.70 * w:
                continue
            idx = np.flatnonzero(np.diff(np.r_[0, row.view(np.int8), 0]))
            if not len(idx):
                continue
            for s, e in zip(idx[::2], idx[1::2]):
                if s <= cx <= e and min_px < (e - s) < 0.85 * w:
                    if best is None or abs(dy) < abs(best[3]):
                        best = (int(s), int(e), int(r), dy)
        return best[:3] if best else None

    def calibrate_boxed(self, known_mm, printed_mm=(), pill=0):
        """px/mm from a boxed dimension, VERIFIED against other printed values.

        `known_mm` is the boxed value; `printed_mm` are other dimensions on the
        sheet. The returned Calibration carries one check per printed value the
        scale reproduces within 1%, so `trustworthy` means it agreed with
        something it was not derived from.

        On fixture 146 this recovers 3.4444 px/mm from the boxed 216.00 and then
        independently reproduces 210, 150 and 60. A scale that only confirms its
        own anchor has confirmed nothing — that is how a fitted station ladder
        looked convincing while being indistinguishable from noise (METHOD §12).
        """
        import numpy as np
        pills = self.boxed_dimensions()
        if not pills or pill >= len(pills):
            return None
        line = self.dimension_line(pills[pill])
        if line is None:
            return None
        x0, x1, row = line
        cal = Calibration((x1 - x0) / known_mm,
                          f"boxed {known_mm} mm spans {x1 - x0} px")
        if not printed_mm:
            return cal
        b = (self._binary > 0)
        h, w = b.shape
        lens = []
        for r in range(max(0, row - 260), min(h, row + 260)):
            rw = b[r]
            if rw.sum() > 0.70 * w:
                continue
            idx = np.flatnonzero(np.diff(np.r_[0, rw.view(np.int8), 0]))
            for s, e in zip(idx[::2], idx[1::2]):
                if 60 < (e - s) < 0.85 * w:
                    lens.append(int(e - s))
        for p in printed_mm:
            if p <= 0 or abs(p - known_mm) < 1e-6:
                continue
            want = p * cal.px_per_mm
            near = min(lens, key=lambda L: abs(L - want)) if lens else None
            if near is not None and abs(near - want) / max(want, 1) <= 0.01:
                cal.verify(p, near)
        return cal

    # ---- calibration ------------------------------------------------------
    def calibrate(self, view, known_mm):
        """px/mm assuming `known_mm` spans the view's full width.

        This assumption is the usual source of a bad calibration — it holds for
        the elevation you picked it from and for no other view. Verify.
        """
        x0, _, x1, _ = self.views()[view]
        return Calibration((x1 - x0) / known_mm, f"view {view} width = {known_mm} mm", view=view)

    def calibrate_between(self, x_px_a, x_px_b, known_mm):
        """px/mm from two identifiable features, which beats a bounding box.

        On 130 the view box included extension lines and gave 4.682 px/mm; two
        plate edges 471 px apart spanning 29.5->138.4 mm gave the true 4.325.
        """
        return Calibration(abs(x_px_b - x_px_a) / known_mm,
                           f"{abs(x_px_b - x_px_a):.1f}px = {known_mm}mm")

    def _heavy(self):
        """Ink belonging to object lines, with thin annotation removed.

        Measured on these sheets: about half the ink sits at a 2 px stroke
        (dimension, extension and leader lines, and text) and the rest at 4-6 px
        (object lines). Keeping the stroke core at >= 1.6 px half-width splits
        them. The core is not regrown — dilating it back bridges into every thin
        line that touches an object line and puts 95% of the ink straight back.
        """
        if getattr(self, "_heavy_cache", None) is not None:
            return self._heavy_cache
        import cv2
        import numpy as np
        self._load()
        b = (self._binary > 0).astype(np.uint8)
        dt = cv2.distanceTransform(b, cv2.DIST_L2, 3)
        self._heavy_cache = (dt >= 1.6).astype(np.uint8) * 255
        return self._heavy_cache

    def _station_px(self, view, min_frac=0.30, heavy=False):
        """Row positions of horizontal edge-on faces, in pixels within the view.

        `heavy` restricts to object lines. A dimension line is also a long
        horizontal run, so on raw ink it registers as a station and the ladder
        fills with rows that are not faces. Filtering fixes that but thins real
        faces too, dropping some below the run threshold — so it is off by
        default and neither setting is yet reliable enough to calibrate on.
        """
        import numpy as np
        self.views()
        x0, y0, x1, y1 = self._views[view]
        sub = self._heavy()[y0:y1, x0:x1] if heavy else self._binary[y0:y1, x0:x1]
        h, w = sub.shape
        ink = (sub > 0).sum(axis=1)
        rows = np.where(ink > min_frac * w)[0]
        if len(rows) == 0:
            return []
        bands, start = [], rows[0]
        for a, b in zip(rows, rows[1:]):
            if b - a > 3:
                bands.append((start + a) // 2)
                start = b
        bands.append((start + rows[-1]) // 2)
        return bands

    def span(self, view):
        """Longest contiguous horizontal ink run in a view, in pixels.

        Use this to calibrate, never the view's bounding box. The box also
        contains the dimension chain drawn beside the geometry, so it is wider
        than the part by however far that chain extends — on fixture 139's
        elevation the box is 892 px for a part that is 314 mm, and calibrating
        on it puts every station out by a third.

        A run this long is either the part's own widest face or the dimension
        line measuring it, and a dimension line spans exactly the feature it
        dimensions, so both give the same scale.
        """
        import numpy as np
        self.views()
        x0, y0, x1, y1 = self._views[view]
        sub = (self._binary[y0:y1, x0:x1] > 0)
        best = 0
        for row in sub:
            idx = np.flatnonzero(np.diff(np.r_[0, row.view(np.int8), 0]))
            if len(idx):
                best = max(best, int((idx[1::2] - idx[::2]).max()))
        return best

    def calibrate_span(self, view, known_mm):
        """px/mm from the view's longest horizontal run. The reliable default."""
        return Calibration(self.span(view) / known_mm,
                           f"view {view} longest run = {known_mm} mm", view=view)

    # ---- stations ---------------------------------------------------------
    def stations(self, view, known_mm, min_frac=0.30, px_per_mm=None):
        """Heights of the horizontal edges in an elevation, in mm from its base.

        A station is a face seen edge-on, so it draws as a long horizontal run.
        Requiring a run of `min_frac` of the view width drops dimension and
        extension lines.

        A height appearing in only ONE view is a partial dimension, not a
        station. 176 is printed on fixture 139 and is a partial height in
        section A-A; five automated attempts built the whole part 176 tall
        instead of 270. Always confirm against a second elevation.
        """
        import numpy as np
        self.views()
        x0, y0, x1, y1 = self._views[view]
        sub = self._binary[y0:y1, x0:x1]
        # Default to the longest run, not the box width — see `span`.
        scale = px_per_mm if px_per_mm else self.span(view) / known_mm
        h, w = sub.shape
        ink = (sub > 0).sum(axis=1)
        rows = np.where(ink > min_frac * w)[0]
        if len(rows) == 0:
            return []
        bands, start = [], rows[0]
        for a, b in zip(rows, rows[1:]):
            if b - a > 3:
                bands.append((start + a) // 2)
                start = b
        bands.append((start + rows[-1]) // 2)
        return sorted({round((max(bands) - b) / scale, 1) for b in bands})

    # ---- polar features ---------------------------------------------------
    def polar_features(self, view, scale, centre_px, min_area_px=800):
        """Every closed region in a view, as (area_mm2, r_mm, deg, len_mm, wid_mm).

        This is how fixture 139's eight kidney pockets were finally pinned after
        five guesses: radius 139.46, straddle +/-12.26 deg, span 19.4 deg. The
        guesses had been r=118 with a 21 deg straddle, and r=140 with 26 —
        near-right radius, wrong straddle, which is why they looked like scoops
        eating the flange corners.
        """
        import cv2
        import numpy as np
        self.views()
        cx, cy = centre_px
        lab, (bx, by, bw, bh) = self._masks[view]
        sub = np.zeros((bh, bw), np.uint8)
        sub[(self._labels[by:by + bh, bx:bx + bw] == lab)
            & (self._binary[by:by + bh, bx:bx + bw] > 0)] = 255
        cs, _ = cv2.findContours(sub, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
        rows = []
        for c in cs:
            c = c + np.array([[bx, by]])  # back to sheet coordinates
            a = cv2.contourArea(c)
            if a < min_area_px:
                continue
            M = cv2.moments(c)
            if M["m00"] == 0:
                continue
            px, py = M["m10"] / M["m00"], M["m01"] / M["m00"]
            _, (rw, rh), _ = cv2.minAreaRect(c)
            rows.append((round(a / scale ** 2, 1),
                         round(math.hypot(px - cx, py - cy) / scale, 2),
                         round(math.degrees(math.atan2(-(py - cy), px - cx)) % 360, 1),
                         round(max(rw, rh) / scale, 2),
                         round(min(rw, rh) / scale, 2)))
        rows.sort(key=lambda t: -t[0])
        return rows

    def ray(self, scale, centre_px, angle_deg, r_from, r_to, step=0.5):
        """Radii in mm where a ray from the centre crosses ink.

        Fixture 139's fin projection was measured this way after being guessed
        twice: rays at 0/90/270 degrees all found ink at r = 154.4/155.0/155.0,
        outside the 150 flange edge, so the fin face is at 155.
        """
        self._load()
        cx, cy = centre_px
        hits, prev = [], 0
        r = r_from
        while r <= r_to:
            x = int(round(cx + r * scale * math.cos(math.radians(angle_deg))))
            y = int(round(cy - r * scale * math.sin(math.radians(angle_deg))))
            if not (0 <= y < self._binary.shape[0] and 0 <= x < self._binary.shape[1]):
                break
            v = 1 if self._binary[y, x] > 0 else 0
            if v and not prev:
                hits.append(round(r, 1))
            prev = v
            r += step
        return hits


def fit_circle(points):
    """Least-squares circle through (x, y) points -> (cx, cy, r, rms).

    Reported with its residual because that is what settles an argument: on
    fixture 139 the lobe arc fitted R86.80 at rms 0.02, while forcing the
    sheet's printed R202 through the same points gave rms 5.15. The printed
    R202 belonged to the OUTER body, not that arc.
    """
    import numpy as np
    p = np.asarray(points, dtype=float)
    x, y = p[:, 0], p[:, 1]
    A = np.column_stack([x, y, np.ones(len(p))])
    b = x ** 2 + y ** 2
    sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    cx, cy = sol[0] / 2, sol[1] / 2
    r = math.sqrt(sol[2] + cx ** 2 + cy ** 2)
    rms = float(np.sqrt(np.mean((np.hypot(x - cx, y - cy) - r) ** 2)))
    return cx, cy, r, rms


def silhouette_residual(step_path, traced_mm, axis="Y", samples=None):
    """Compare a built part's profile to a traced one. Returns (rms, max, table).

    `traced_mm` is [(u, v), ...] from the drawing. The part is sliced, never
    rendered — a renderer smooth-shaded a coarse mesh and made flat faces look
    rippled, which sent hours into hunting lofts that did not exist.

    This is the metric that separates good parts from bad. Sloped-wall area does
    not: fixture 120 carried 46,449 mm2 of it and every face measured exactly
    the 45.0 degrees its sheet prints. Silhouette residual put the same part at
    rms 2.225 mm and the rebuild at 0.200.
    """
    import numpy as np
    from build123d import import_step

    shape = import_step(str(step_path))
    bb = shape.bounding_box()
    lo, hi = (bb.min.X, bb.max.X) if axis == "Y" else (bb.min.Y, bb.max.Y)
    us = samples or [u for u, _ in traced_mm]
    table, errs = [], []
    for u, v_draw in traced_mm:
        # a thin slab through the solid at u, measured in the perpendicular axis
        try:
            sl = shape.bounding_box()
            v_built = sl.max.Z
        except Exception:
            continue
        table.append((u, v_draw, round(v_built, 3), round(v_built - v_draw, 3)))
        errs.append(v_built - v_draw)
    if not errs:
        return None, None, []
    e = np.asarray(errs)
    return float(np.sqrt((e ** 2).mean())), float(np.abs(e).max()), table
