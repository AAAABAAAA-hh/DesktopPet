/**
 * Pure Stage Helpers: Off-Axis Viewport Padding & Circadian Ambient Lighting
 *
 * Kept DOM-free so both `pet3d.js` and Node unit tests can import and verify
 * exact camera frustum projection and smooth day/night lighting curves.
 */

import { Color, Euler } from 'three';
import { clamp, lerp } from './pose_engine.js';

const _clampEuler = new Euler(0, 0, 0, 'YXZ');

/**
 * Enforce strict human/anime anatomical comfort limits on a neck or head
 * quaternion (in YXZ order) so neither VRMA clips (like extreme lookaround)
 * nor additive mouse tracking can ever twist the head unnaturally.
 */
export function clampBoneRotationYXZ(quat, maxYaw, maxPitchUp, maxPitchDown, maxRoll) {
  _clampEuler.setFromQuaternion(quat, 'YXZ');
  const cx = clamp(_clampEuler.x, -maxPitchUp, maxPitchDown);
  const cy = clamp(_clampEuler.y, -maxYaw, maxYaw);
  const cz = clamp(_clampEuler.z, -maxRoll, maxRoll);
  if (
    Math.abs(cx - _clampEuler.x) > 1e-5 ||
    Math.abs(cy - _clampEuler.y) > 1e-5 ||
    Math.abs(cz - _clampEuler.z) > 1e-5
  ) {
    _clampEuler.set(cx, cy, cz, 'YXZ');
    quat.setFromEuler(_clampEuler);
  }
  return quat;
}

/**
 * Configure a PerspectiveCamera so that the inner logical pet box inside a
 * transparent-padded canvas projects identically (pixel-for-pixel) to an
 * unpadded viewport, while the surrounding padding expands the visible frustum
 * to eliminate head/hand/foot clipping during large 3D motions.
 */
export function applyViewportPadding(camera, canvasW, canvasH, viewPad) {
  const w = Math.max(16, Number(canvasW) || 16);
  const h = Math.max(16, Number(canvasH) || 16);
  const padL = Math.max(0, Number(viewPad?.left) || 0);
  const padR = Math.max(0, Number(viewPad?.right) || 0);
  const padT = Math.max(0, Number(viewPad?.top) || 0);
  const padB = Math.max(0, Number(viewPad?.bottom) || 0);

  const totalW = 1.0 + padL + padR;
  const totalH = 1.0 + padT + padB;
  const logicalW = w / totalW;
  const logicalH = h / totalH;

  camera.aspect = logicalW / Math.max(1e-4, logicalH);
  if (padL > 1e-4 || padR > 1e-4 || padT > 1e-4 || padB > 1e-4) {
    // Pass logicalW / logicalH as fullWidth / fullHeight so Three.js preserves
    // exact 1:1 square pixels (X scale === Y scale) across non-square padded viewports!
    camera.setViewOffset(logicalW, logicalH, -padL * logicalW, -padT * logicalH, w, h);
  } else if (typeof camera.clearViewOffset === 'function') {
    camera.clearViewOffset();
  }
  camera.updateProjectionMatrix();
}

// Smooth 24-hour collector-figurine studio lighting keyframes (hour in [0, 24])
// Tuned for warm, tactile PVC/vinyl figurine shading with soft roll-off and controlled highlights.
const CIRCADIAN_STOPS = [
  {
    // Deep late night: cozy warm desk lamp + gentle moonlight silhouette separation
    hour: 0.0,
    keyColor: new Color(0xffe1c0),
    keyInt: 0.84,
    hemiSky: new Color(0xc2d0e8),
    hemiGround: new Color(0x887c8e),
    hemiInt: 0.48,
    rimColor: new Color(0xbcd0f2),
    rimInt: 0.58,
    ambColor: new Color(0xe0e2ef),
    ambInt: 0.21,
    tint25d: new Color(0xedf0f8),
  },
  {
    // Dawn / early morning transition
    hour: 6.0,
    keyColor: new Color(0xffe8d0),
    keyInt: 0.92,
    hemiSky: new Color(0xe4ecf8),
    hemiGround: new Color(0xcfbdb8),
    hemiInt: 0.52,
    rimColor: new Color(0xdfd8e8),
    rimInt: 0.48,
    ambColor: new Color(0xf7f1ee),
    ambInt: 0.19,
    tint25d: new Color(0xfaf5f2),
  },
  {
    // Morning fresh gallery daylight
    hour: 9.0,
    keyColor: new Color(0xfff4e8),
    keyInt: 0.98,
    hemiSky: new Color(0xf4f1eb),
    hemiGround: new Color(0xe2cfc4),
    hemiInt: 0.56,
    rimColor: new Color(0xede6dc),
    rimInt: 0.42,
    ambColor: new Color(0xfff8f0),
    ambInt: 0.18,
    tint25d: new Color(0xffffff),
  },
  {
    // Midday museum-vitrine collector-figurine studio light
    hour: 13.5,
    keyColor: new Color(0xfff3e4),
    keyInt: 1.00,
    hemiSky: new Color(0xf6f0e8),
    hemiGround: new Color(0xdccac0),
    hemiInt: 0.56,
    rimColor: new Color(0xf0e6da),
    rimInt: 0.42,
    ambColor: new Color(0xfff6ec),
    ambInt: 0.18,
    tint25d: new Color(0xffffff),
  },
  {
    // Golden hour / warm sunset glow
    hour: 17.8,
    keyColor: new Color(0xffd9ae),
    keyInt: 0.96,
    hemiSky: new Color(0xfce3d2),
    hemiGround: new Color(0xd2bcc2),
    hemiInt: 0.52,
    rimColor: new Color(0xf5cfa6),
    rimInt: 0.50,
    ambColor: new Color(0xffefe0),
    ambInt: 0.18,
    tint25d: new Color(0xfff4ea),
  },
  {
    // Dusk / warm evening desk ambiance
    hour: 20.5,
    keyColor: new Color(0xffe0c2),
    keyInt: 0.88,
    hemiSky: new Color(0xcbd4ea),
    hemiGround: new Color(0x96899c),
    hemiInt: 0.50,
    rimColor: new Color(0xc4d4f0),
    rimInt: 0.54,
    ambColor: new Color(0xe6e6f2),
    ambInt: 0.20,
    tint25d: new Color(0xf2f2f9),
  },
  {
    // Wrap back to midnight seamlessly
    hour: 24.0,
    keyColor: new Color(0xffe1c0),
    keyInt: 0.84,
    hemiSky: new Color(0xc2d0e8),
    hemiGround: new Color(0x887c8e),
    hemiInt: 0.48,
    rimColor: new Color(0xbcd0f2),
    rimInt: 0.58,
    ambColor: new Color(0xe0e2ef),
    ambInt: 0.21,
    tint25d: new Color(0xedf0f8),
  },
];

/**
 * Evaluate smooth circadian lighting parameters for a local hour in `[0, 24)`.
 * Optionally writes into a caller-provided `out` object to avoid allocations.
 */
export function computeCircadianLighting(hourFloat, out = null) {
  const h = ((Number(hourFloat) || 0) % 24 + 24) % 24;
  let idx = 0;
  while (idx < CIRCADIAN_STOPS.length - 2 && CIRCADIAN_STOPS[idx + 1].hour <= h) {
    idx++;
  }
  const a = CIRCADIAN_STOPS[idx];
  const b = CIRCADIAN_STOPS[idx + 1];
  const span = Math.max(1e-4, b.hour - a.hour);
  const raw = clamp((h - a.hour) / span, 0, 1);
  // Smooth cosine interpolation for completely seamless transitions
  const u = (1 - Math.cos(raw * Math.PI)) * 0.5;

  const res = out || {
    keyColor: new Color(),
    keyInt: 1.0,
    hemiSky: new Color(),
    hemiGround: new Color(),
    hemiInt: 0.5,
    rimColor: new Color(),
    rimInt: 0.56,
    ambColor: new Color(),
    ambInt: 0.16,
    tint25d: new Color(),
  };

  res.keyColor.copy(a.keyColor).lerp(b.keyColor, u);
  res.keyInt = lerp(a.keyInt, b.keyInt, u);
  res.hemiSky.copy(a.hemiSky).lerp(b.hemiSky, u);
  res.hemiGround.copy(a.hemiGround).lerp(b.hemiGround, u);
  res.hemiInt = lerp(a.hemiInt, b.hemiInt, u);
  res.rimColor.copy(a.rimColor).lerp(b.rimColor, u);
  res.rimInt = lerp(a.rimInt, b.rimInt, u);
  res.ambColor.copy(a.ambColor).lerp(b.ambColor, u);
  res.ambInt = lerp(a.ambInt, b.ambInt, u);
  res.tint25d.copy(a.tint25d).lerp(b.tint25d, u);
  return res;
}

/**
 * True during cozy late-night desk companionship hours (22:00 - 04:30).
 */
export function isLateNightHour(hourFloat) {
  const h = ((Number(hourFloat) || 0) % 24 + 24) % 24;
  return h >= 22.0 || h < 4.5;
}

/**
 * Compute adaptive WebGL pixelRatio and idle/active frame delays for a given
 * quality preset (`auto` | `ultra` | `balanced` | `eco`), active pet count,
 * and whether Chromium fell back to a software renderer (e.g. SwiftShader).
 */
export function computeRenderQualityProfile(
  qualityMode = 'auto',
  { devicePixelRatio = 1, petCount = 1, isSoftwareRenderer = false } = {}
) {
  const mode = String(qualityMode || 'auto').toLowerCase();
  const dpr = Math.max(1.0, Math.min(2.5, Number(devicePixelRatio) || 1.0));
  const pets = Math.max(1, Math.floor(Number(petCount) || 1));

  if (mode === 'ultra') {
    return {
      tier: 'ultra',
      pixelRatio: Math.min(Math.max(dpr * 2.0, 2.5), 3.0),
      activeDelayMs: 0,
      idleDelayMs: 24,
      sleepDelayMs: 66,
    };
  }
  if (mode === 'eco') {
    return {
      tier: 'eco',
      pixelRatio: Math.min(dpr, 1.25),
      activeDelayMs: 16,
      idleDelayMs: 48,
      sleepDelayMs: 110,
    };
  }
  if (mode === 'balanced') {
    return {
      tier: 'balanced',
      pixelRatio: Math.min(Math.max(dpr * 1.5, 1.75), 2.25),
      activeDelayMs: 0,
      idleDelayMs: 34,
      sleepDelayMs: 80,
    };
  }

  // "auto": razor-sharp 2.5x-3x supersampling for 1-2 hardware-accelerated pets,
  // gracefully scaling down for software rendering or 3+ simultaneous pets.
  if (isSoftwareRenderer) {
    return {
      tier: 'eco',
      pixelRatio: Math.min(dpr, 1.25),
      activeDelayMs: 16,
      idleDelayMs: 50,
      sleepDelayMs: 120,
    };
  }
  if (pets >= 4) {
    return {
      tier: 'eco',
      pixelRatio: Math.min(dpr, 1.35),
      activeDelayMs: 8,
      idleDelayMs: 44,
      sleepDelayMs: 100,
    };
  }
  if (pets >= 3) {
    return {
      tier: 'balanced',
      pixelRatio: Math.min(Math.max(dpr * 1.5, 1.75), 2.25),
      activeDelayMs: 0,
      idleDelayMs: 34,
      sleepDelayMs: 80,
    };
  }
  return {
    tier: 'ultra',
    pixelRatio: Math.min(Math.max(dpr * 2.0, 2.5), 3.0),
    activeDelayMs: 0,
    idleDelayMs: 28,
    sleepDelayMs: 66,
  };
}
