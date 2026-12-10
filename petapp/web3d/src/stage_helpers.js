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
    camera.setViewOffset(1.0, 1.0, -padL, -padT, totalW, totalH);
  } else if (typeof camera.clearViewOffset === 'function') {
    camera.clearViewOffset();
  }
  camera.updateProjectionMatrix();
}

// Smooth 24-hour anime lighting keyframes (hour in [0, 24])
const CIRCADIAN_STOPS = [
  {
    // Deep late night: cozy warm desk lamp + cool moonlight/monitor rim
    hour: 0.0,
    keyColor: new Color(0xffe6cc),
    keyInt: 0.88,
    hemiSky: new Color(0xb8cdf2),
    hemiGround: new Color(0x7c7494),
    hemiInt: 0.44,
    rimColor: new Color(0x9ec4ff),
    rimInt: 0.72,
    ambColor: new Color(0xd6def5),
    ambInt: 0.22,
    tint25d: new Color(0xe8edfa),
  },
  {
    // Dawn / early morning transition
    hour: 6.0,
    keyColor: new Color(0xffebd6),
    keyInt: 0.98,
    hemiSky: new Color(0xdcebff),
    hemiGround: new Color(0xcab9c4),
    hemiInt: 0.48,
    rimColor: new Color(0xcce0ff),
    rimInt: 0.60,
    ambColor: new Color(0xf4eff5),
    ambInt: 0.18,
    tint25d: new Color(0xf9f5f8),
  },
  {
    // Morning fresh daylight
    hour: 9.0,
    keyColor: new Color(0xfff8f0),
    keyInt: 1.06,
    hemiSky: new Color(0xeef6ff),
    hemiGround: new Color(0xefe0d5),
    hemiInt: 0.52,
    rimColor: new Color(0xd8e8ff),
    rimInt: 0.54,
    ambColor: new Color(0xfffbf7),
    ambInt: 0.16,
    tint25d: new Color(0xffffff),
  },
  {
    // Midday studio anime light
    hour: 13.5,
    keyColor: new Color(0xfff6ec),
    keyInt: 1.08,
    hemiSky: new Color(0xf3f7ff),
    hemiGround: new Color(0xeadcd4),
    hemiInt: 0.50,
    rimColor: new Color(0xdce8ff),
    rimInt: 0.56,
    ambColor: new Color(0xfffaf6),
    ambInt: 0.16,
    tint25d: new Color(0xffffff),
  },
  {
    // Golden hour / sunset warmth
    hour: 17.8,
    keyColor: new Color(0xffdcb2),
    keyInt: 1.04,
    hemiSky: new Color(0xffe0cf),
    hemiGround: new Color(0xd4bfd0),
    hemiInt: 0.48,
    rimColor: new Color(0xffcfa8),
    rimInt: 0.64,
    ambColor: new Color(0xffefe2),
    ambInt: 0.17,
    tint25d: new Color(0xfff4ea),
  },
  {
    // Dusk / early evening blue-warm blend
    hour: 20.5,
    keyColor: new Color(0xffe3c8),
    keyInt: 0.92,
    hemiSky: new Color(0xc4d4f2),
    hemiGround: new Color(0x8e84a4),
    hemiInt: 0.45,
    rimColor: new Color(0xaecbff),
    rimInt: 0.68,
    ambColor: new Color(0xe0e4f5),
    ambInt: 0.20,
    tint25d: new Color(0xf0f2fb),
  },
  {
    // Wrap back to midnight seamlessly
    hour: 24.0,
    keyColor: new Color(0xffe6cc),
    keyInt: 0.88,
    hemiSky: new Color(0xb8cdf2),
    hemiGround: new Color(0x7c7494),
    hemiInt: 0.44,
    rimColor: new Color(0x9ec4ff),
    rimInt: 0.72,
    ambColor: new Color(0xd6def5),
    ambInt: 0.22,
    tint25d: new Color(0xe8edfa),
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
