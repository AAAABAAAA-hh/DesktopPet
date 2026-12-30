/**
 * Deskling Modular Pose & Keyframe Animation Engine
 *
 * Design principles:
 *   1. Single source of truth: VRM 3D, GLB, and 2.5D characters share one
 *      anatomical pose schema and animation library.
 *   2. Composable & maintainable: every state (idle/walk/drag/fall/sit/sleep/
 *      eat/rage) and every performance action (wave/dance/stretch/jump/shy/bow)
 *      is a self-contained module that can be tweaked or blended freely via
 *      `blendPose` / `addPose` / `sampleTrack`.
 *   3. Cinema-grade silkiness: multi-keyframe tracks with anticipation,
 *      overshoot easing, secondary follow-through lag, and per-channel
 *      2nd-order spring smoothing.
 */

export function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

export function lerp(a, b, t) {
  return a + (b - a) * t;
}

export function damp(current, target, lambda, dt) {
  return lerp(current, target, 1 - Math.exp(-lambda * dt));
}

export function smoothstep(edge0, edge1, x) {
  const t = clamp((x - edge0) / Math.max(1e-5, edge1 - edge0), 0, 1);
  return t * t * (3 - 2 * t);
}

/** Easing functions for natural anime anticipation & overshoot */
export const EASE = {
  linear: (t) => t,
  inOutCubic: (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2),
  outCubic: (t) => 1 - Math.pow(1 - t, 3),
  inCubic: (t) => t * t * t,
  outBack: (t) => {
    const c1 = 1.45;
    const c3 = c1 + 1;
    return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2);
  },
  inOutSine: (t) => -(Math.cos(Math.PI * t) - 1) / 2,
};

/** Neutral relaxed standing pose template (all channels have positive anatomical meaning) */
export const BASE_POSE = Object.freeze({
  facingYaw: 0,
  bodyTiltZ: 0,
  hipX: 0,
  hipY: 0,
  rootY: 0,
  spineFwd: 0.028,
  spineYaw: 0,
  spineRoll: 0,
  headYaw: 0,
  headPitch: 0,
  headRoll: 0,
  lShoulderUp: -0.055,
  rShoulderUp: -0.065,
  lArmDown: 1.30,
  rArmDown: 1.32,
  lArmFwd: 0.09,
  rArmFwd: 0.07,
  lArmHoriz: 0.11,
  rArmHoriz: 0.10,
  lElbowIn: 0.34,
  rElbowIn: 0.30,
  lElbowUp: 0.04,
  rElbowUp: 0.03,
  lWristZ: 0.10,
  rWristZ: 0.10,
  lWristY: 0.06,
  rWristY: 0.06,
  lThighFwd: 0.03,
  rThighFwd: -0.025,
  lThighOut: 0.038,
  rThighOut: 0.028,
  lKneeBack: 0.06,
  rKneeBack: 0.035,
  lFootDown: 0,
  rFootDown: 0,
  mouthOpen: 0,
});

export const POSE_CHANNELS = Object.keys(BASE_POSE);

export function createPose(overrides = null) {
  const out = { ...BASE_POSE };
  if (overrides) Object.assign(out, overrides);
  return out;
}

/** Blend `src` partial pose into `dst` by `weight` (0..1) */
export function blendPose(dst, src, weight = 1.0) {
  if (!src || weight <= 0) return dst;
  const w = clamp(weight, 0, 1);
  for (const key of Object.keys(src)) {
    if (key in dst && typeof src[key] === 'number') {
      dst[key] = lerp(dst[key], src[key], w);
    }
  }
  return dst;
}

/** Additively layer a delta pose onto `dst` (for breathing, patting, crouch, follow-through) */
export function addPose(dst, delta, scale = 1.0) {
  if (!delta || scale === 0) return dst;
  for (const key of Object.keys(delta)) {
    if (key in dst && typeof delta[key] === 'number') {
      dst[key] += delta[key] * scale;
    }
  }
  return dst;
}

/**
 * Sample a multi-keyframe track [{ t: 0..1, pose: {...}, ease?: fn }, ...].
 * Channels omitted from a keyframe inherit from `fallbackPose` (usually current pose).
 */
export function sampleTrack(keyframes, progress, fallbackPose = BASE_POSE, out = null) {
  const p = clamp(progress, 0, 1);
  const result = out || {};
  if (out) {
    for (const k in result) delete result[k];
  }
  if (!keyframes || keyframes.length === 0) return result;
  if (p <= keyframes[0].t) {
    Object.assign(result, keyframes[0].pose);
    return result;
  }
  const last = keyframes[keyframes.length - 1];
  if (p >= last.t) {
    Object.assign(result, last.pose);
    return result;
  }

  let i = 0;
  while (i < keyframes.length - 1 && keyframes[i + 1].t < p) i++;
  const k0 = keyframes[i];
  const k1 = keyframes[i + 1];
  const span = Math.max(1e-5, k1.t - k0.t);
  const raw = clamp((p - k0.t) / span, 0, 1);
  const easeFn = k1.ease || EASE.inOutCubic;
  const u = easeFn(raw);

  const p0 = k0.pose;
  const p1 = k1.pose;
  for (const k in p0) {
    const v0 = p0[k];
    const v1 = p1[k] !== undefined ? p1[k] : (fallbackPose[k] ?? 0);
    result[k] = lerp(v0, v1, u);
  }
  for (const k in p1) {
    if (p0[k] !== undefined) continue;
    const v0 = fallbackPose[k] ?? 0;
    result[k] = lerp(v0, p1[k], u);
  }
  return result;
}

const _sampleOut = {};
const _framePose = createPose();
const _frameResult = { pose: _framePose, performExpr: '' };

// Pre-allocated static keyframe tracks (avoid per-frame array/object GC churn)
const RAGE_CYCLE_TRACK = [
  {
    t: 0.0,
    pose: {
      hipX: -0.032, hipY: 0.036, spineFwd: 0.10, spineYaw: -0.14, spineRoll: 0.07,
      headYaw: 0.14, headPitch: -0.04, headRoll: -0.08,
      lShoulderUp: 0.18, rShoulderUp: 0.04, lArmDown: 0.56, rArmDown: 1.06,
      lArmFwd: 0.62, rArmFwd: 0.14, lArmHoriz: 0.22, rArmHoriz: 0.12,
      lElbowIn: 1.48, rElbowIn: 1.18, lElbowUp: 0.08, rElbowUp: 0.06,
      lThighFwd: 0.44, rThighFwd: 0.02, lKneeBack: 0.70, rKneeBack: 0.10,
      mouthOpen: 0.65,
    },
  },
  {
    t: 0.24,
    ease: EASE.inCubic,
    pose: {
      hipX: -0.022, hipY: -0.050, spineFwd: 0.15, spineYaw: -0.09, spineRoll: 0.05,
      headYaw: -0.10, headPitch: 0.09, headRoll: 0.07,
      lShoulderUp: 0.08, rShoulderUp: 0.12, lArmDown: 0.98, rArmDown: 0.78,
      lArmFwd: 0.24, rArmFwd: 0.52, lArmHoriz: 0.16, rArmHoriz: 0.20,
      lElbowIn: 1.24, rElbowIn: 1.38, lElbowUp: 0.06, rElbowUp: 0.08,
      lThighFwd: 0.12, rThighFwd: 0.10, lKneeBack: 0.26, rKneeBack: 0.24,
      mouthOpen: 0.40,
    },
  },
  {
    t: 0.50,
    ease: EASE.outBack,
    pose: {
      hipX: 0.032, hipY: 0.036, spineFwd: 0.10, spineYaw: 0.14, spineRoll: -0.07,
      headYaw: -0.14, headPitch: -0.04, headRoll: 0.08,
      lShoulderUp: 0.04, rShoulderUp: 0.18, lArmDown: 1.06, rArmDown: 0.56,
      lArmFwd: 0.14, rArmFwd: 0.62, lArmHoriz: 0.12, rArmHoriz: 0.22,
      lElbowIn: 1.18, rElbowIn: 1.48, lElbowUp: 0.06, rElbowUp: 0.08,
      lThighFwd: 0.02, rThighFwd: 0.44, lKneeBack: 0.10, rKneeBack: 0.70,
      mouthOpen: 0.72,
    },
  },
  {
    t: 0.74,
    ease: EASE.inCubic,
    pose: {
      hipX: 0.022, hipY: -0.050, spineFwd: 0.15, spineYaw: 0.09, spineRoll: -0.05,
      headYaw: 0.10, headPitch: 0.09, headRoll: -0.07,
      lShoulderUp: 0.12, rShoulderUp: 0.08, lArmDown: 0.78, rArmDown: 0.98,
      lArmFwd: 0.52, rArmFwd: 0.24, lArmHoriz: 0.20, rArmHoriz: 0.16,
      lElbowIn: 1.38, rElbowIn: 1.24, lElbowUp: 0.08, rElbowUp: 0.06,
      lThighFwd: 0.10, rThighFwd: 0.12, lKneeBack: 0.24, rKneeBack: 0.26,
      mouthOpen: 0.45,
    },
  },
  {
    t: 1.0,
    ease: EASE.outBack,
    pose: {
      hipX: -0.032, hipY: 0.036, spineFwd: 0.10, spineYaw: -0.14, spineRoll: 0.07,
      headYaw: 0.14, headPitch: -0.04, headRoll: -0.08,
      lShoulderUp: 0.18, rShoulderUp: 0.04, lArmDown: 0.56, rArmDown: 1.06,
      lArmFwd: 0.62, rArmFwd: 0.14, lArmHoriz: 0.22, rArmHoriz: 0.12,
      lElbowIn: 1.48, rElbowIn: 1.18, lElbowUp: 0.08, rElbowUp: 0.06,
      lThighFwd: 0.44, rThighFwd: 0.02, lKneeBack: 0.70, rKneeBack: 0.10,
      mouthOpen: 0.65,
    },
  },
];

const STRETCH_TRACK = [
  { t: 0.0, pose: BASE_POSE },
  {
    t: 0.14,
    ease: EASE.inOutCubic,
    pose: {
      hipY: -0.04, spineFwd: 0.08, lShoulderUp: -0.02, rShoulderUp: -0.02,
      lArmDown: 1.20, rArmDown: 1.20, lElbowIn: 0.45, rElbowIn: 0.45,
      lKneeBack: 0.14, rKneeBack: 0.14,
    },
  },
  {
    t: 0.42,
    ease: EASE.outBack,
    pose: {
      hipY: 0.036, spineFwd: -0.14, headPitch: -0.18, headRoll: 0.06,
      lShoulderUp: 0.22, rShoulderUp: 0.22, lArmDown: -1.04, rArmDown: -1.04,
      lArmHoriz: 0.18, rArmHoriz: 0.18, lElbowIn: 0.36, rElbowIn: 0.36,
      lElbowUp: 0.06, rElbowUp: 0.06, mouthOpen: 0.48,
    },
  },
  {
    t: 0.72,
    ease: EASE.inOutSine,
    pose: {
      hipY: 0.030, spineFwd: -0.12, headPitch: -0.14, headRoll: -0.06,
      lShoulderUp: 0.20, rShoulderUp: 0.20, lArmDown: -0.98, rArmDown: -0.98,
      lArmHoriz: 0.16, rArmHoriz: 0.16, lElbowIn: 0.38, rElbowIn: 0.38,
      lElbowUp: 0.06, rElbowUp: 0.06, mouthOpen: 0.28,
    },
  },
  { t: 1.0, ease: EASE.outCubic, pose: BASE_POSE },
];

const JUMP_TRACK = [
  { t: 0.0, pose: BASE_POSE },
  {
    t: 0.20,
    ease: EASE.inOutCubic,
    pose: {
      hipY: -0.14, spineFwd: 0.18, headPitch: 0.08,
      lArmDown: 1.24, rArmDown: 1.24, lArmFwd: -0.38, rArmFwd: -0.38,
      lElbowIn: 0.50, rElbowIn: 0.50, lThighFwd: 0.50, rThighFwd: 0.50,
      lKneeBack: 0.84, rKneeBack: 0.84,
    },
  },
  {
    t: 0.50,
    ease: EASE.outCubic,
    pose: {
      rootY: 0.34, hipY: 0.02, spineFwd: -0.05, headPitch: -0.08, headRoll: 0.06,
      lShoulderUp: 0.18, rShoulderUp: 0.18, lArmDown: -0.68, rArmDown: -0.68,
      lArmFwd: 0.16, rArmFwd: 0.16, lArmHoriz: 0.16, rArmHoriz: 0.16,
      lElbowIn: 0.52, rElbowIn: 0.52, lElbowUp: 0.06, rElbowUp: 0.06,
      lThighFwd: 0.16, rThighFwd: -0.04, lKneeBack: 0.78, rKneeBack: 0.64,
      lFootDown: 0.48, rFootDown: 0.48,
    },
  },
  {
    t: 0.80,
    ease: EASE.inCubic,
    pose: {
      rootY: 0.0, hipY: -0.11, spineFwd: 0.14,
      lArmDown: 1.16, rArmDown: 1.16, lArmFwd: 0.22, rArmFwd: 0.22,
      lThighFwd: 0.36, rThighFwd: 0.36, lKneeBack: 0.62, rKneeBack: 0.62,
    },
  },
  { t: 1.0, ease: EASE.outBack, pose: BASE_POSE },
];

const BOW_TRACK = [
  { t: 0.0, pose: BASE_POSE },
  {
    t: 0.18,
    ease: EASE.outCubic,
    pose: {
      spineFwd: 0.05, lArmDown: 1.28, rArmDown: 1.28,
      lArmFwd: 0.26, rArmFwd: 0.26, lArmHoriz: 0.24, rArmHoriz: 0.24,
      lElbowIn: 0.56, rElbowIn: 0.56,
    },
  },
  {
    t: 0.44,
    ease: EASE.inOutCubic,
    pose: {
      spineFwd: 0.66, headPitch: 0.26, lArmDown: 1.32, rArmDown: 1.32,
      lArmFwd: 0.22, rArmFwd: 0.22, lArmHoriz: 0.22, rArmHoriz: 0.22,
      lElbowIn: 0.44, rElbowIn: 0.44,
    },
  },
  {
    t: 0.68,
    ease: EASE.linear,
    pose: {
      spineFwd: 0.66, headPitch: 0.26, lArmDown: 1.32, rArmDown: 1.32,
      lArmFwd: 0.22, rArmFwd: 0.22, lArmHoriz: 0.22, rArmHoriz: 0.22,
      lElbowIn: 0.44, rElbowIn: 0.44,
    },
  },
  { t: 1.0, ease: EASE.outBack, pose: BASE_POSE },
];

// ---------------------------------------------------------------------------
// 1. State Pose Modules (idle, walk, drag, fall, sit, sleep, eat, rage)
// ---------------------------------------------------------------------------

export const IDLE_MICRO_ACTIONS = {
  curiousTilt(pose, p) {
    const env = smoothstep(0.0, 0.22, p) * (1 - smoothstep(0.76, 1.0, p));
    blendPose(pose, {
      hipX: -0.020,
      spineRoll: 0.04,
      spineYaw: -0.05,
      headRoll: 0.14,
      headPitch: -0.04,
      rShoulderUp: 0.04,
      rArmDown: 0.78,
      rArmFwd: 0.50,
      rArmHoriz: 0.30,
      rElbowIn: 1.44,
      rElbowUp: 0.08,
      rWristZ: 0.14,
    }, env * 0.85);
  },

  fidgetSway(pose, p, t) {
    const env = smoothstep(0.0, 0.18, p) * (1 - smoothstep(0.80, 1.0, p));
    const sw = Math.sin(t * 2.8);
    blendPose(pose, {
      hipX: sw * 0.026,
      hipY: Math.abs(Math.cos(t * 2.8)) * 0.012,
      spineYaw: sw * 0.11,
      spineRoll: -sw * 0.045,
      headRoll: Math.sin(t * 2.8 - 0.5) * 0.10,
      lArmDown: 1.24,
      rArmDown: 1.24,
      lArmFwd: 0.34,
      rArmFwd: 0.34,
      lArmHoriz: 0.34,
      rArmHoriz: 0.34,
      lElbowIn: 0.88,
      rElbowIn: 0.88,
      lWristY: 0.18,
      rWristY: 0.18,
    }, env * 0.90);
  },

  miniStretch(pose, p) {
    const env = smoothstep(0.0, 0.25, p) * (1 - smoothstep(0.72, 1.0, p));
    blendPose(pose, {
      hipY: 0.018,
      spineFwd: -0.06,
      headPitch: -0.10,
      headRoll: 0.05,
      lShoulderUp: 0.10,
      rShoulderUp: 0.10,
      lArmDown: 1.06,
      rArmDown: 1.06,
      lArmFwd: -0.14,
      rArmFwd: -0.14,
      lElbowIn: 0.55,
      rElbowIn: 0.55,
      mouthOpen: 0.22,
    }, env * 0.85);
  },

  lookAround(pose, p) {
    const env = smoothstep(0.0, 0.18, p) * (1 - smoothstep(0.82, 1.0, p));
    const scan = Math.sin(p * Math.PI * 2.0);
    blendPose(pose, {
      spineYaw: scan * 0.08,
      headYaw: scan * 0.20,
      headRoll: -scan * 0.05,
      headPitch: -0.03,
      lShoulderUp: scan * 0.02,
      rShoulderUp: -scan * 0.02,
    }, env * 0.88);
  },

  heelBounce(pose, p) {
    const env = smoothstep(0.0, 0.14, p) * (1 - smoothstep(0.84, 1.0, p));
    const b = Math.abs(Math.sin(p * Math.PI * 3.0));
    blendPose(pose, {
      hipY: b * 0.032 - 0.008,
      spineFwd: 0.02 + (1 - b) * 0.03,
      headRoll: Math.sin(p * Math.PI * 3.0) * 0.07,
      lArmDown: 1.24 - b * 0.10,
      rArmDown: 1.24 - b * 0.10,
      lElbowIn: 0.42 + b * 0.14,
      rElbowIn: 0.42 + b * 0.14,
      lKneeBack: 0.05 + (1 - b) * 0.14,
      rKneeBack: 0.05 + (1 - b) * 0.14,
    }, env * 0.90);
  },
};

export const IDLE_MICRO_NAMES = Object.keys(IDLE_MICRO_ACTIONS);

export const STATE_POSES = {
  idle(pose, ctx) {
    const { t } = ctx;
    const lookX = Number(ctx.lookX) || 0;
    // Classic anime contrapposto weight shift (~15s cycle) + soft breathing
    const shift = Math.sin(t * 0.42);
    const breath = Math.sin(t * 1.95);
    const armBreath = Math.sin(t * 1.95 - 0.45);
    const sway = Math.sin(t * 0.85);

    pose.hipX = 0.016 + shift * 0.018;
    pose.hipY = breath * 0.009 - Math.abs(shift) * 0.005;
    pose.spineFwd = 0.030 + breath * 0.010;
    pose.spineYaw = sway * 0.048 + lookX * 0.08;
    // Counter-tilt upper torso gently against hip shift for a natural S-curve
    pose.spineRoll = -0.022 - shift * 0.030 + Math.sin(t * 1.1) * 0.014;

    pose.headYaw = Math.sin(t * 0.55) * 0.03;
    pose.headPitch = breath * 0.016;
    pose.headRoll = 0.028 + shift * 0.038 + Math.sin(t * 1.05 + 0.6) * 0.035;

    // Asymmetric relaxed shoulders & soft bent elbows (never stiff mannequin arms)
    pose.lShoulderUp = -0.055 - shift * 0.018 + breath * 0.012;
    pose.rShoulderUp = -0.065 + shift * 0.018 + breath * 0.012;
    pose.lArmDown = 1.29 + armBreath * 0.022 - Math.max(0, shift) * 0.03;
    pose.rArmDown = 1.31 + armBreath * 0.022 - Math.max(0, -shift) * 0.03;
    pose.lArmFwd = 0.10 + Math.sin(t * 1.25) * 0.025 + Math.max(0, shift) * 0.04;
    pose.rArmFwd = 0.08 - Math.sin(t * 1.25) * 0.025 + Math.max(0, -shift) * 0.04;
    pose.lArmHoriz = 0.11 + Math.max(0, shift) * 0.03;
    pose.rArmHoriz = 0.10 + Math.max(0, -shift) * 0.03;
    pose.lElbowIn = 0.36 + armBreath * 0.035;
    pose.rElbowIn = 0.31 - armBreath * 0.030;
    pose.lElbowUp = 0.05 + Math.max(0, shift) * 0.04;
    pose.rElbowUp = 0.03 + Math.max(0, -shift) * 0.04;
    pose.lWristZ = 0.11 + armBreath * 0.025;
    pose.rWristZ = 0.10 - armBreath * 0.025;
    pose.lWristY = 0.08;
    pose.rWristY = 0.06;

    // Supporting leg straighter, relaxed leg slightly forward & bent
    const relaxL = clamp(0.5 + shift * 0.5, 0, 1);
    const relaxR = 1.0 - relaxL;
    pose.lThighFwd = -0.02 + relaxL * 0.08;
    pose.rThighFwd = -0.02 + relaxR * 0.08;
    pose.lThighOut = 0.025 + relaxL * 0.026;
    pose.rThighOut = 0.025 + relaxR * 0.026;
    pose.lKneeBack = 0.025 + relaxL * 0.075;
    pose.rKneeBack = 0.025 + relaxR * 0.075;

    // Layer occasional subtle idle micro-action when active
    if (ctx.idleMicroName && ctx.idleMicroDuration > 0) {
      const microFn = IDLE_MICRO_ACTIONS[ctx.idleMicroName];
      if (microFn) {
        const mp = clamp((ctx.idleMicroTime || 0) / ctx.idleMicroDuration, 0, 1);
        microFn(pose, mp, t);
      }
    }
  },

  walk(pose, ctx) {
    const { t, direction } = ctx;
    const gait = Number.isFinite(ctx.walkPhase) ? ctx.walkPhase : t * 6.4;
    const amp = Number.isFinite(ctx.walkAmp) ? clamp(ctx.walkAmp, 0, 1.25) : 1.0;
    const dir = direction >= 0 ? 1 : -1;
    const ls = Math.sin(gait) * amp;
    const lc = Math.cos(gait) * amp;
    // Slight wrist/elbow phase lag makes arm swing look genuinely organic
    const armLag = Math.sin(gait - 0.35) * amp;
    const turnWeight = 0.25 + 0.75 * smoothstep(0.0, 0.30, amp);

    // Natural 3/4 anime stroll profile (~49 deg) so walking direction reads clearly
    pose.facingYaw = dir * 0.86 * turnWeight;
    pose.hipX = lc * 0.018;
    pose.hipY = Math.abs(ls) * 0.026 - 0.014 * amp;
    pose.spineFwd = 0.035 + 0.045 * amp;
    pose.spineYaw = ls * 0.095;
    pose.spineRoll = lc * 0.034;

    pose.lThighFwd = ls * 0.38;
    pose.rThighFwd = -ls * 0.38;
    pose.lThighOut = 0.025;
    pose.rThighOut = 0.025;
    pose.lKneeBack = 0.06 + Math.max(0, lc) * 0.52;
    pose.rKneeBack = 0.06 + Math.max(0, -lc) * 0.52;
    pose.lFootDown = Math.max(0, -ls) * 0.22;
    pose.rFootDown = Math.max(0, ls) * 0.22;

    pose.lShoulderUp = -0.05;
    pose.rShoulderUp = -0.05;
    pose.lArmDown = 1.32;
    pose.rArmDown = 1.32;
    pose.lArmFwd = -ls * 0.44;
    pose.rArmFwd = ls * 0.44;
    pose.lArmHoriz = 0.06;
    pose.rArmHoriz = 0.06;
    pose.lElbowIn = 0.28 + Math.max(0, -armLag) * 0.30;
    pose.rElbowIn = 0.28 + Math.max(0, armLag) * 0.30;
    pose.lWristZ = 0.10 + armLag * 0.08;
    pose.rWristZ = 0.10 - armLag * 0.08;
  },

  drag(pose, ctx) {
    const { t, hangAngle } = ctx;
    // Anime collar-lift pose: shrugged shoulders, flustered curled hands near chest,
    // softly tucked knees & pointed toes with gentle sway.
    pose.hipX = 0;
    pose.spineFwd = 0.08;
    pose.spineRoll = -hangAngle * 0.42;
    pose.lShoulderUp = 0.15;
    pose.rShoulderUp = 0.15;
    pose.lArmDown = 0.90 + Math.sin(t * 3.2) * 0.04;
    pose.rArmDown = 0.90 - Math.sin(t * 3.2) * 0.04;
    pose.lArmFwd = 0.48 + Math.sin(t * 3.6) * 0.04;
    pose.rArmFwd = 0.48 - Math.sin(t * 3.6) * 0.04;
    pose.lArmHoriz = 0.20;
    pose.rArmHoriz = 0.20;
    pose.lElbowIn = 1.14 + Math.sin(t * 3.2) * 0.05;
    pose.rElbowIn = 1.14 - Math.sin(t * 3.2) * 0.05;
    pose.lElbowUp = 0.08;
    pose.rElbowUp = 0.08;
    pose.lWristZ = 0.28;
    pose.rWristZ = 0.28;
    pose.lWristY = 0.14;
    pose.rWristY = 0.14;
    pose.lThighFwd = 0.18 + Math.sin(t * 2.8) * 0.045;
    pose.rThighFwd = 0.16 - Math.sin(t * 2.8) * 0.045;
    pose.lThighOut = -0.02;
    pose.rThighOut = -0.02;
    pose.lKneeBack = 0.48 + Math.sin(t * 2.8 + 0.4) * 0.06;
    pose.rKneeBack = 0.44 - Math.sin(t * 2.8 + 0.4) * 0.06;
    pose.lFootDown = 0.42;
    pose.rFootDown = 0.42;
    pose.headPitch = 0.08;
    pose.headRoll = -hangAngle * 0.36 + Math.sin(t * 2.6) * 0.04;
  },

  fall(pose, ctx) {
    const { vx } = ctx;
    pose.bodyTiltZ = clamp((vx || 0) * 0.0002, -0.15, 0.15);
    pose.lShoulderUp = 0.12;
    pose.rShoulderUp = 0.12;
    pose.lArmDown = 0.62;
    pose.rArmDown = 0.62;
    pose.lArmFwd = 0.28;
    pose.rArmFwd = 0.28;
    pose.lArmHoriz = 0.18;
    pose.rArmHoriz = 0.18;
    pose.lElbowIn = 0.72;
    pose.rElbowIn = 0.72;
    pose.lElbowUp = 0.06;
    pose.rElbowUp = 0.06;
    pose.lThighFwd = 0.24;
    pose.rThighFwd = 0.12;
    pose.lKneeBack = 0.50;
    pose.rKneeBack = 0.34;
    pose.lFootDown = 0.32;
    pose.rFootDown = 0.32;
  },

  sit(pose, ctx) {
    const { t, perched } = ctx;
    if (perched) {
      // Dedicated window-ledge perch: dangling alternating leg kicks + cozy chin/cheek prop
      const kick = Math.sin(t * 2.45);
      const toeLag = Math.sin(t * 2.45 - 0.55);
      const sway = Math.sin(t * 1.05);
      pose.facingYaw = 0.16;
      pose.hipX = sway * 0.012;
      pose.hipY = -0.22 + Math.sin(t * 1.9) * 0.006;
      pose.spineFwd = 0.09;
      pose.spineRoll = -0.05 + sway * 0.022;
      pose.headPitch = 0.06 + Math.sin(t * 1.4) * 0.02;
      pose.headRoll = 0.13 + sway * 0.04;

      // Thighs forward over the title-bar edge, calves dangling & swaying playfully
      pose.lThighFwd = 1.38 + kick * 0.05;
      pose.rThighFwd = 1.36 - kick * 0.05;
      pose.lThighOut = 0.025;
      pose.rThighOut = 0.025;
      pose.lKneeBack = 1.24 + kick * 0.28;
      pose.rKneeBack = 1.24 - kick * 0.28;
      pose.lFootDown = 0.30 + toeLag * 0.14;
      pose.rFootDown = 0.30 - toeLag * 0.14;

      // Left hand lightly bracing on the ledge; right hand propping cheek/chin
      pose.lShoulderUp = -0.05;
      pose.lArmDown = 1.24;
      pose.lArmFwd = 0.20;
      pose.lArmHoriz = 0.10;
      pose.lElbowIn = 0.30;
      pose.lElbowUp = 0.04;
      pose.lWristZ = -0.22;

      pose.rShoulderUp = 0.06;
      pose.rArmDown = 0.72;
      pose.rArmFwd = 0.66;
      pose.rArmHoriz = 0.34;
      pose.rElbowIn = 1.62;
      pose.rElbowUp = 0.08;
      pose.rWristZ = 0.14;
      pose.rWristY = 0.12;
      return;
    }

    pose.facingYaw = 0.28;
    pose.hipX = 0;
    pose.hipY = -0.26;
    pose.spineFwd = 0.06;
    pose.lThighFwd = 1.10;
    pose.rThighFwd = 1.10;
    pose.lThighOut = 0.06;
    pose.rThighOut = 0.06;
    pose.lKneeBack = 1.18 + Math.sin(t * 2.2) * 0.07;
    pose.rKneeBack = 1.18 - Math.sin(t * 2.2) * 0.07;
    pose.lFootDown = 0.22;
    pose.rFootDown = 0.22;
    pose.lArmDown = 1.28;
    pose.rArmDown = 1.28;
    pose.lArmFwd = 0.40;
    pose.rArmFwd = 0.40;
    pose.lArmHoriz = 0.14;
    pose.rArmHoriz = 0.14;
    pose.lElbowIn = 0.56;
    pose.rElbowIn = 0.56;
    pose.lWristZ = 0.14;
    pose.rWristZ = 0.14;
  },

  study(pose, ctx) {
    const { t, perched } = ctx;
    const breath = Math.sin(t * 1.85);
    const readScan = Math.sin(t * 1.25);
    const nod = Math.max(0, Math.sin(t * 0.85)) * 0.035;
    // Sync right-hand page turn sweep with BookPropController (4.6s period)
    const period = 4.6;
    const cycle = ((t || 0) % period + period) % period;
    const turnWindow = smoothstep(period - 1.15, period - 0.72, cycle) *
      (1.0 - smoothstep(period - 0.45, period - 0.08, cycle));

    if (perched) {
      pose.hipY = -0.22;
      pose.lThighFwd = 1.36;
      pose.rThighFwd = 1.36;
      pose.lKneeBack = 1.26 + Math.sin(t * 1.6) * 0.08;
      pose.rKneeBack = 1.26 - Math.sin(t * 1.6) * 0.08;
      pose.lFootDown = 0.26;
      pose.rFootDown = 0.26;
    } else {
      pose.hipX = 0.012;
      pose.hipY = breath * 0.007;
      pose.lThighFwd = 0.03;
      pose.rThighFwd = -0.02;
      pose.lThighOut = 0.035;
      pose.rThighOut = 0.035;
      pose.lKneeBack = 0.06;
      pose.rKneeBack = 0.04;
    }

    pose.facingYaw = 0.12;
    pose.spineFwd = 0.11 + breath * 0.010;
    pose.spineYaw = readScan * 0.03;
    pose.spineRoll = -0.018;
    pose.headPitch = 0.27 + nod + breath * 0.012;
    pose.headYaw = readScan * 0.085 - turnWindow * 0.06;
    pose.headRoll = 0.04 + readScan * 0.025;

    // Both hands comfortably cradling open book at chest level (pure hinge elbows)
    pose.lShoulderUp = -0.03;
    pose.rShoulderUp = -0.03 + turnWindow * 0.06;
    pose.lArmDown = 1.04;
    pose.rArmDown = 1.04 - turnWindow * 0.22;
    pose.lArmFwd = 0.52;
    pose.rArmFwd = 0.52 + turnWindow * 0.12;
    pose.lArmHoriz = 0.22;
    pose.rArmHoriz = 0.22 + turnWindow * 0.20;
    pose.lElbowIn = 1.16;
    pose.rElbowIn = 1.16 + turnWindow * 0.18;
    pose.lElbowUp = 0.06;
    pose.rElbowUp = 0.06;
    pose.lWristZ = 0.12;
    pose.rWristZ = 0.12 - turnWindow * 0.20;
    pose.lWristY = 0.20;
    pose.rWristY = 0.20 + turnWindow * 0.16;
  },

  sleep(pose, ctx) {
    const { t } = ctx;
    STATE_POSES.sit(pose, ctx);
    pose.facingYaw = 0.22;
    pose.hipY = -0.25 + Math.sin(t * 1.1) * 0.01;
    pose.spineFwd = 0.11;
    pose.headPitch = 0.26 + Math.sin(t * 1.1) * 0.04;
    pose.headRoll = 0.14;
    pose.lKneeBack = 1.14;
    pose.rKneeBack = 1.14;
    pose.lShoulderUp = -0.07;
    pose.rShoulderUp = -0.07;
  },

  /**
   * Body & head reactions during feeding (arms are solved in 3D world space by
   * `applyFeedingIK` in `arm_ik.js` so hands always align cleanly with the mouth!).
   */
  eat(pose, ctx) {
    const { t, eatProgress, foodSpicy, foodId } = ctx;
    const p = clamp(eatProgress || 0, 0, 1);
    const kind = String(foodId || '').toLowerCase();
    const env = smoothstep(0.0, 0.16, p) * (1 - smoothstep(0.84, 1.0, p));

    if (kind === 'milktea') {
      const sway = Math.sin(t * 2.5);
      blendPose(pose, {
        headPitch: 0.06,
        headRoll: sway * 0.10,
        spineRoll: sway * 0.035,
        hipY: Math.abs(sway) * 0.010,
      }, env);
    } else if (kind === 'noodles') {
      const cycle = (t * 0.85) % 1.0;
      const lean = smoothstep(0.20, 0.52, cycle) * (1 - smoothstep(0.70, 0.95, cycle));
      blendPose(pose, {
        spineFwd: 0.06 + lean * 0.08,
        headPitch: 0.10 + lean * 0.08,
        headRoll: Math.sin(t * 2.6) * 0.05,
      }, env);
    } else if (kind === 'chili' || foodSpicy) {
      if (p < 0.32) {
        blendPose(pose, { headPitch: 0.08, spineFwd: 0.04 }, smoothstep(0.0, 0.2, p));
      } else {
        const panicEnv = smoothstep(0.32, 0.40, p) * (1 - smoothstep(0.88, 1.0, p));
        const hop = Math.abs(Math.sin(t * 9.5));
        blendPose(pose, {
          hipY: hop * 0.050 - 0.014,
          spineFwd: 0.05,
          spineRoll: Math.sin(t * 14.0) * 0.06,
          headYaw: Math.sin(t * 14.5) * 0.24,
          headPitch: -0.08,
          headRoll: Math.sin(t * 14.5) * 0.10,
          lKneeBack: 0.12 + (1 - hop) * 0.20,
          rKneeBack: 0.12 + (1 - hop) * 0.20,
        }, panicEnv);
      }
    } else {
      const sway = Math.sin(t * 3.2);
      const nod = Math.sin(t * 6.4);
      blendPose(pose, {
        spineFwd: 0.04,
        headPitch: 0.07 + Math.max(0, nod) * 0.04,
        headRoll: sway * 0.08,
        hipY: Math.abs(sway) * 0.012,
      }, env);
    }
  },

  /**
   * Redesigned expressive anime RAGE / TANTRUM model:
   *   Phase 1 (0.0-0.28s): Deep inhale crouch & puff-up anticipation
   *   Phase 2 (loop 1.10s): Alternating heavy anime foot stomps + fist pumps
   *                         + torso twist + furious head shake + shouting mouth
   */
  rage(pose, ctx) {
    const { modeElapsed, t } = ctx;
    const elapsed = Math.max(0, modeElapsed || 0);

    // Anticipation puff-up on entry
    if (elapsed < 0.28) {
      const a = EASE.outCubic(elapsed / 0.28);
      blendPose(pose, {
        hipY: -0.08 * a,
        spineFwd: 0.16 * a,
        headPitch: 0.14 * a,
        lShoulderUp: 0.22 * a,
        rShoulderUp: 0.22 * a,
        lArmDown: lerp(1.34, 0.98, a),
        rArmDown: lerp(1.34, 0.98, a),
        lArmFwd: 0.36 * a,
        rArmFwd: 0.36 * a,
        lElbowIn: 1.32 * a,
        rElbowIn: 1.32 * a,
        lElbowUp: 0.08 * a,
        rElbowUp: 0.08 * a,
        lThighFwd: 0.26 * a,
        rThighFwd: 0.26 * a,
        lKneeBack: 0.46 * a,
        rKneeBack: 0.46 * a,
      }, 1.0);
      return;
    }

    // Rhythmic 2-beat anime stomp & fist-pump cycle (reuses module-level track)
    const cycle = ((elapsed - 0.28) % 1.05) / 1.05;
    const sampled = sampleTrack(RAGE_CYCLE_TRACK, cycle, pose, _sampleOut);
    blendPose(pose, sampled, 1.0);
    pose.headYaw += Math.sin(t * 24.0) * 0.035;
    pose.spineRoll += Math.cos(t * 22.0) * 0.018;
  },
};

// ---------------------------------------------------------------------------
// 2. Performance Action Modules (wave, dance, stretch, jump, shy, bow)
//    All composable, keyframe-driven with anticipation + follow-through!
// ---------------------------------------------------------------------------

export const ACTION_LIBRARY = {
  wave: {
    expression: 'happy',
    evaluate(pose, pt, dur) {
      const p = clamp(pt / Math.max(0.1, dur), 0, 1);
      const lift = smoothstep(0.0, 0.18, p) * (1 - smoothstep(0.80, 1.0, p));
      const waveEnv = smoothstep(0.14, 0.24, p) * (1 - smoothstep(0.76, 0.90, p));
      // Forearm leads, wrist follows with 0.55 rad phase lag for real organic feel!
      const forearmWave = Math.sin(pt * 10.8) * waveEnv;
      const wristLag = Math.sin(pt * 10.8 - 0.55) * waveEnv;

      blendPose(
        pose,
        {
          hipX: -0.024,
          hipY: Math.abs(Math.sin(pt * 5.4)) * 0.014,
          spineYaw: 0.07,
          spineRoll: -0.065,
          headRoll: 0.10 + Math.sin(pt * 5.4 - 0.4) * 0.045,
          headPitch: -0.04,
          rShoulderUp: 0.14,
          rArmDown: -0.44 + forearmWave * 0.12,
          rArmFwd: 0.18,
          rArmHoriz: 0.16,
          rElbowIn: 1.28 + forearmWave * 0.32,
          rElbowUp: 0.08,
          rWristZ: -0.10 - wristLag * 0.26,
          rWristY: 0.16 + wristLag * 0.12,
          lShoulderUp: -0.07,
          lArmDown: 1.32,
          lArmFwd: 0.10,
          lElbowIn: 0.36,
          lThighOut: 0.045,
          rThighOut: 0.03,
          lKneeBack: 0.07,
        },
        EASE.outCubic(lift)
      );
    },
  },

  dance: {
    expression: 'happy',
    evaluate(pose, pt, dur, variant = 0) {
      const p = clamp(pt / Math.max(0.1, dur), 0, 1);
      const env = smoothstep(0.0, 0.12, p) * (1 - smoothstep(0.84, 1.0, p));
      const style = ((Number(variant) || 0) % 3 + 3) % 3;

      if (style === 1) {
        // Style 1: upbeat two-hand pop bounce with lively side step
        const beat = pt * 9.0;
        const bs = Math.sin(beat);
        const bc = Math.cos(beat);
        const half = Math.sin(beat * 0.5);
        blendPose(
          pose,
          {
            facingYaw: half * 0.28,
            hipX: half * 0.052,
            hipY: Math.abs(bs) * 0.068 - 0.024,
            spineRoll: -half * 0.12,
            spineYaw: half * 0.18,
            spineFwd: 0.06 + Math.max(0, bc) * 0.04,
            headRoll: -half * 0.14,
            headPitch: Math.abs(bs) * 0.08 - 0.03,
            lShoulderUp: 0.12,
            rShoulderUp: 0.12,
            lArmDown: -0.18 + Math.max(0, bs) * 0.34,
            rArmDown: -0.18 + Math.max(0, -bs) * 0.34,
            lArmFwd: 0.34,
            rArmFwd: 0.34,
            lArmHoriz: 0.16,
            rArmHoriz: 0.16,
            lElbowIn: 1.15 + Math.max(0, -bc) * 0.24,
            rElbowIn: 1.15 + Math.max(0, bc) * 0.24,
            lElbowUp: 0.05,
            rElbowUp: 0.05,
            lWristZ: -0.12 + bs * 0.22,
            rWristZ: -0.12 - bs * 0.22,
            lThighFwd: Math.max(0, half) * 0.32,
            rThighFwd: Math.max(0, -half) * 0.32,
            lKneeBack: 0.14 + Math.max(0, half) * 0.52,
            rKneeBack: 0.14 + Math.max(0, -half) * 0.52,
            lFootDown: Math.max(0, half) * 0.28,
            rFootDown: Math.max(0, -half) * 0.28,
          },
          env
        );
        return;
      }

      if (style === 2) {
        // Style 2: graceful waltz twirl & sweeping arms
        const spin = smoothstep(0.08, 0.88, p) * Math.PI * 2.0;
        const sway = Math.sin(pt * 5.2);
        const rise = Math.sin(pt * 5.2 + 0.6);
        blendPose(
          pose,
          {
            facingYaw: spin,
            hipX: sway * 0.03,
            hipY: rise * 0.034,
            spineRoll: sway * 0.09,
            spineYaw: Math.cos(pt * 5.2) * 0.14,
            spineFwd: -0.02 + Math.max(0, rise) * 0.04,
            headRoll: -sway * 0.11,
            headPitch: -0.04,
            lShoulderUp: 0.10,
            rShoulderUp: 0.10,
            lArmDown: 0.12 - rise * 0.32,
            rArmDown: 0.12 + rise * 0.32,
            lArmFwd: 0.26,
            rArmFwd: 0.26,
            lArmHoriz: 0.24,
            rArmHoriz: 0.24,
            lElbowIn: 0.78 + Math.max(0, sway) * 0.28,
            rElbowIn: 0.78 + Math.max(0, -sway) * 0.28,
            lElbowUp: 0.04,
            rElbowUp: 0.04,
            lWristZ: -0.14 * sway,
            rWristZ: 0.14 * sway,
            lThighFwd: Math.max(0, sway) * 0.22,
            rThighFwd: Math.max(0, -sway) * 0.22,
            lKneeBack: 0.12 + Math.max(0, sway) * 0.32,
            rKneeBack: 0.12 + Math.max(0, -sway) * 0.32,
          },
          env
        );
        return;
      }

      // Style 0: classic cheerful groove sway
      const beat = pt * 7.8;
      const bs = Math.sin(beat);
      const bc = Math.cos(beat);
      const lag = Math.sin(beat - 0.45);

      blendPose(
        pose,
        {
          facingYaw: Math.sin(pt * 2.4) * 0.38,
          hipX: bs * 0.044,
          hipY: Math.abs(bc) * 0.056 - 0.020,
          spineRoll: -bs * 0.10,
          spineYaw: bs * 0.16,
          spineFwd: 0.04 + Math.max(0, -bc) * 0.04,
          headRoll: lag * 0.12,
          headYaw: -bs * 0.09,
          lShoulderUp: 0.08 + bs * 0.09,
          rShoulderUp: 0.08 - bs * 0.09,
          lArmDown: 0.14 - bs * 0.56,
          rArmDown: 0.14 + bs * 0.56,
          lArmFwd: 0.30 + Math.max(0, bs) * 0.16,
          rArmFwd: 0.30 + Math.max(0, -bs) * 0.16,
          lArmHoriz: 0.20,
          rArmHoriz: 0.20,
          lElbowIn: 1.04 + Math.max(0, lag) * 0.28,
          rElbowIn: 1.04 + Math.max(0, -lag) * 0.28,
          lElbowUp: 0.06,
          rElbowUp: 0.06,
          lWristZ: -0.08 - lag * 0.20,
          rWristZ: -0.08 + lag * 0.20,
          lThighFwd: Math.max(0, bs) * 0.28,
          rThighFwd: Math.max(0, -bs) * 0.28,
          lKneeBack: 0.10 + Math.max(0, bs) * 0.46,
          rKneeBack: 0.10 + Math.max(0, -bs) * 0.46,
          lFootDown: Math.max(0, bs) * 0.24,
          rFootDown: Math.max(0, -bs) * 0.24,
        },
        env
      );
    },
  },

  stretch: {
    expression: 'sleep',
    evaluate(pose, pt, dur) {
      const p = clamp(pt / Math.max(0.1, dur), 0, 1);
      blendPose(pose, sampleTrack(STRETCH_TRACK, p, pose, _sampleOut), 1.0);
    },
  },

  jump: {
    expression: 'happy',
    evaluate(pose, pt, dur) {
      const p = clamp(pt / Math.max(0.1, dur), 0, 1);
      blendPose(pose, sampleTrack(JUMP_TRACK, p, pose, _sampleOut), 1.0);
    },
  },

  shy: {
    expression: 'happy',
    evaluate(pose, pt, dur) {
      const p = clamp(pt / Math.max(0.1, dur), 0, 1);
      const env = smoothstep(0.0, 0.16, p) * (1 - smoothstep(0.82, 1.0, p));
      const sw = Math.sin(pt * 3.4);
      const swLag = Math.sin(pt * 3.4 - 0.5);

      blendPose(
        pose,
        {
          lShoulderUp: 0.06,
          rShoulderUp: 0.06,
          lArmDown: 1.14,
          rArmDown: 1.14,
          lArmFwd: 0.56,
          rArmFwd: 0.56,
          lArmHoriz: 0.42,
          rArmHoriz: 0.42,
          lElbowIn: 1.36,
          rElbowIn: 1.36,
          lElbowUp: 0.08,
          rElbowUp: 0.08,
          lWristY: 0.32,
          rWristY: 0.32,
          hipX: sw * 0.024,
          spineYaw: sw * 0.16,
          spineRoll: -sw * 0.05,
          headRoll: swLag * 0.16,
          headPitch: 0.14,
          lThighOut: -0.045,
          rThighOut: -0.045,
          lKneeBack: 0.09,
          rKneeBack: 0.09,
        },
        env
      );
    },
  },

  bow: {
    expression: 'happy',
    evaluate(pose, pt, dur) {
      const p = clamp(pt / Math.max(0.1, dur), 0, 1);
      blendPose(pose, sampleTrack(BOW_TRACK, p, pose, _sampleOut), 1.0);
    },
  },

  // --- Dress-Up / Equip Animations (procedural fallback for GLB/2.5D/Live2D & non-VRMA) ---

  equip_headwear: {
    expression: 'happy',
    evaluate(pose, pt, dur) {
      const p = clamp(pt / Math.max(0.1, dur), 0, 1);
      const lift = smoothstep(0.02, 0.28, p) * (1 - smoothstep(0.50, 0.66, p));
      const settle = smoothstep(0.28, 0.44, p) * (1 - smoothstep(0.46, 0.56, p));
      const showOff = smoothstep(0.50, 0.66, p) * (1 - smoothstep(0.80, 0.98, p));
      blendPose(
        pose,
        {
          hipX: 0.024 * showOff,
          hipY: Math.sin(smoothstep(0.50, 0.80, p) * Math.PI) * 0.024,
          spineRoll: -0.05 * showOff,
          headPitch: 0.14 * settle - 0.07 * showOff,
          headRoll: 0.16 * showOff,
          headYaw: -0.09 * showOff,
          lShoulderUp: 0.18 * lift + 0.06 * showOff,
          rShoulderUp: 0.18 * lift + 0.06 * showOff,
          lArmDown: lerp(1.24, -0.42, lift),
          rArmDown: lerp(1.24, -0.42, lift),
          lArmFwd: 0.22 * lift + 0.14 * showOff,
          rArmFwd: 0.22 * lift + 0.14 * showOff,
          lArmHoriz: 0.26 * lift,
          rArmHoriz: 0.26 * lift,
          lElbowIn: lerp(0.32, 1.48, lift) + 0.28 * showOff,
          rElbowIn: lerp(0.32, 1.48, lift) + 0.28 * showOff,
        },
        Math.max(lift, showOff)
      );
    },
  },

  equip_eyewear: {
    expression: 'happy',
    evaluate(pose, pt, dur) {
      const p = clamp(pt / Math.max(0.1, dur), 0, 1);
      const raiseR = smoothstep(0.02, 0.30, p) * (1 - smoothstep(0.68, 0.96, p));
      const cool = smoothstep(0.16, 0.40, p) * (1 - smoothstep(0.76, 0.98, p));
      blendPose(
        pose,
        {
          facingYaw: 0.18 * cool,
          spineRoll: -0.05 * cool,
          headPitch: -0.08 * cool,
          headYaw: -0.14 * cool,
          headRoll: 0.08 * cool,
          rShoulderUp: 0.14 * raiseR,
          rArmDown: lerp(1.24, -0.12, raiseR),
          rArmFwd: 0.38 * raiseR,
          rArmHoriz: 0.22 * raiseR,
          rElbowIn: lerp(0.32, 1.62, raiseR),
          lArmDown: 1.15,
          lElbowIn: 0.72 * cool,
        },
        Math.max(raiseR, cool)
      );
    },
  },

  equip_aura: {
    expression: 'happy',
    evaluate(pose, pt, dur) {
      const p = clamp(pt / Math.max(0.1, dur), 0, 1);
      const rise = smoothstep(0.04, 0.34, p) * (1 - smoothstep(0.72, 0.98, p));
      const bloom = smoothstep(0.30, 0.56, p) * (1 - smoothstep(0.72, 0.96, p));
      blendPose(
        pose,
        {
          rootY: 0.045 * bloom,
          spineFwd: -0.09 * bloom,
          headPitch: -0.16 * bloom,
          headRoll: Math.sin(pt * 3.0) * 0.08 * bloom,
          lShoulderUp: 0.20 * rise,
          rShoulderUp: 0.20 * rise,
          lArmDown: lerp(1.24, -0.46, rise),
          rArmDown: lerp(1.24, -0.46, rise),
          lArmFwd: 0.22 * rise,
          rArmFwd: 0.22 * rise,
          lElbowIn: 0.48 * rise,
          rElbowIn: 0.48 * rise,
        },
        rise
      );
    },
  },

  // --- Lv.2 ~ Lv.5 Affection Unlocked Hidden Actions ---

  heart_pose: {
    expression: 'happy',
    evaluate(pose, pt, dur) {
      const p = clamp(pt / Math.max(0.1, dur), 0, 1);
      const env = smoothstep(0.0, 0.18, p) * (1 - smoothstep(0.80, 1.0, p));
      const pulse = Math.sin(pt * 5.2);
      blendPose(
        pose,
        {
          hipY: 0.014 + Math.abs(pulse) * 0.018,
          spineFwd: -0.05,
          spineRoll: pulse * 0.06,
          headRoll: -0.14 + pulse * 0.05,
          headPitch: -0.04,
          lShoulderUp: 0.16,
          rShoulderUp: 0.16,
          lArmDown: -0.58,
          rArmDown: -0.58,
          lArmFwd: 0.24,
          rArmFwd: 0.24,
          lArmHoriz: 0.32,
          rArmHoriz: 0.32,
          lElbowIn: 1.56,
          rElbowIn: 1.56,
          lWristZ: -0.24,
          rWristZ: 0.24,
        },
        env
      );
    },
  },

  spin_twirl: {
    expression: 'happy',
    evaluate(pose, pt, dur) {
      const p = clamp(pt / Math.max(0.1, dur), 0, 1);
      const env = smoothstep(0.0, 0.14, p) * (1 - smoothstep(0.84, 1.0, p));
      const spinAngle = EASE.inOutCubic(clamp((p - 0.08) / 0.78, 0, 1)) * Math.PI * 2.0;
      const hop = Math.sin(clamp((p - 0.10) / 0.75, 0, 1) * Math.PI);
      blendPose(
        pose,
        {
          facingYaw: spinAngle,
          rootY: hop * 0.09,
          hipY: hop * 0.025,
          spineFwd: -0.05,
          headRoll: Math.sin(pt * 4.5) * 0.10,
          lShoulderUp: 0.12,
          rShoulderUp: 0.12,
          lArmDown: 0.28,
          rArmDown: 0.28,
          lArmFwd: 0.12,
          rArmFwd: 0.12,
          lElbowIn: 0.42,
          rElbowIn: 0.42,
          lThighFwd: -0.12 * hop,
          rThighFwd: 0.18 * hop,
          lKneeBack: 0.24 * hop,
          rKneeBack: 0.32 * hop,
        },
        env
      );
    },
  },

  cheer_victory: {
    expression: 'happy',
    evaluate(pose, pt, dur) {
      const p = clamp(pt / Math.max(0.1, dur), 0, 1);
      const env = smoothstep(0.0, 0.14, p) * (1 - smoothstep(0.84, 1.0, p));
      const bounce = Math.abs(Math.sin(pt * 7.2));
      const pump = Math.sin(pt * 7.2);
      blendPose(
        pose,
        {
          rootY: bounce * 0.11,
          hipY: bounce * 0.02,
          spineFwd: -0.08,
          spineRoll: pump * 0.06,
          headPitch: -0.10,
          headRoll: -pump * 0.08,
          lShoulderUp: 0.22,
          rShoulderUp: 0.22,
          lArmDown: -0.68 + pump * 0.14,
          rArmDown: -0.68 - pump * 0.14,
          lArmFwd: 0.18,
          rArmFwd: 0.18,
          lElbowIn: 0.52 + Math.max(0, pump) * 0.34,
          rElbowIn: 0.52 + Math.max(0, -pump) * 0.34,
          lKneeBack: (1 - bounce) * 0.22,
          rKneeBack: (1 - bounce) * 0.22,
        },
        env
      );
    },
  },

  starlight_encore: {
    expression: 'happy',
    evaluate(pose, pt, dur) {
      const p = clamp(pt / Math.max(0.1, dur), 0, 1);
      const env = smoothstep(0.0, 0.16, p) * (1 - smoothstep(0.82, 1.0, p));
      const hover = 0.08 + Math.sin(pt * 3.0) * 0.035;
      const sway = Math.sin(pt * 3.4);
      const halfTurn = Math.sin(p * Math.PI) * 0.42;
      blendPose(
        pose,
        {
          facingYaw: sway * 0.36 + halfTurn * 0.25,
          rootY: hover,
          hipY: 0.02,
          spineFwd: -0.09,
          spineRoll: -sway * 0.10,
          spineYaw: sway * 0.18,
          headPitch: -0.08,
          headRoll: sway * 0.12,
          lShoulderUp: 0.16,
          rShoulderUp: 0.18,
          lArmDown: 0.14 + sway * 0.32,
          rArmDown: -0.54 - sway * 0.18,
          lArmFwd: 0.22,
          rArmFwd: 0.26,
          lElbowIn: 0.65,
          rElbowIn: 0.72 + Math.cos(pt * 4.2) * 0.18,
          lThighFwd: 0.14,
          rThighFwd: -0.08,
          lKneeBack: 0.28,
          rKneeBack: 0.18,
        },
        env
      );
    },
  },

  change_outfit: {
    expression: 'happy',
    evaluate(pose, pt, dur) {
      const p = clamp(pt / Math.max(0.1, dur), 0, 1);
      const env = smoothstep(0.0, 0.12, p) * (1 - smoothstep(0.86, 1.0, p));
      // Magical-girl 360° transformation spin -> triumphant ta-da reveal!
      const spinPhase = clamp((p - 0.12) / 0.56, 0, 1);
      const spinYaw = EASE.inOutCubic(spinPhase) * Math.PI * 2.0;
      const crouch = p < 0.14 ? -0.08 * Math.sin((p / 0.14) * Math.PI) : 0;
      const leap = Math.sin(spinPhase * Math.PI) * 0.09;
      const reveal = smoothstep(0.62, 0.80, p);
      blendPose(
        pose,
        {
          facingYaw: spinYaw,
          rootY: leap,
          hipY: crouch,
          spineFwd: -0.06 * reveal,
          spineRoll: 0.08 * reveal,
          headPitch: -0.06 * reveal,
          headRoll: -0.10 * reveal,
          lShoulderUp: 0.16,
          rShoulderUp: 0.18,
          lArmDown: lerp(0.18, 0.92, reveal),
          rArmDown: lerp(0.18, -0.32, reveal),
          lArmFwd: 0.20,
          rArmFwd: 0.26,
          lElbowIn: lerp(0.32, 0.88, reveal),
          rElbowIn: lerp(0.32, 0.64, reveal),
          lKneeBack: crouch < 0 ? 0.36 : 0.14 * Math.sin(spinPhase * Math.PI),
          rKneeBack: crouch < 0 ? 0.36 : 0.22 * Math.sin(spinPhase * Math.PI),
        },
        env
      );
    },
  },
};

// ---------------------------------------------------------------------------
// 3. Per-Channel 2nd-Order Spring + Damping Smoother (Silky Douyin-Pet Feel!)
// ---------------------------------------------------------------------------

const SPRING_CHANNELS = new Set([
  'lArmDown', 'rArmDown', 'lElbowUp', 'rElbowUp',
  'lWristZ', 'rWristZ', 'headRoll', 'spineRoll', 'hipY',
]);

export class PoseSmoother {
  constructor() {
    this.values = createPose();
    this.vel = {};
    for (const k of POSE_CHANNELS) this.vel[k] = 0;
  }

  reset() {
    Object.assign(this.values, BASE_POSE);
    for (const k of POSE_CHANNELS) this.vel[k] = 0;
  }

  step(target, dt) {
    const out = this.values;
    for (const k of POSE_CHANNELS) {
      const tgt = target[k] ?? 0;
      if (SPRING_CHANNELS.has(k)) {
        // Under-damped spring gives soft organic overshoot & follow-through
        const stiffness = k.includes('Wrist') ? 160 : 125;
        const damping = k.includes('Wrist') ? 19 : 17.5;
        const acc = (tgt - out[k]) * stiffness - this.vel[k] * damping;
        this.vel[k] += acc * dt;
        out[k] += this.vel[k] * dt;
      } else {
        const lambda = k === 'facingYaw' ? 9.5 : k.startsWith('head') ? 13 : 11.5;
        out[k] = damp(out[k], tgt, lambda, dt);
      }
    }
    return out;
  }
}

/**
 * Evaluate the complete composed target pose for a single frame.
 * Returns `{ pose, performExpr }` cleanly separated from renderer internals.
 */
export function evaluateFramePose(ctx) {
  const pose = _framePose;
  Object.assign(pose, BASE_POSE);
  const stateFn = STATE_POSES[ctx.mode] || STATE_POSES.idle;
  stateFn(pose, ctx);

  // Additive landing crouch layer
  const landSquash = clamp(ctx.landSquash || 0, 0, 0.2);
  if (landSquash > 0.005 && ctx.mode === 'idle') {
    const k = clamp(landSquash * 5.0, 0, 1);
    pose.hipY += -0.12 * k;
    pose.spineFwd += 0.14 * k;
    pose.lThighFwd += 0.42 * k;
    pose.rThighFwd += 0.42 * k;
    pose.lKneeBack += 0.72 * k;
    pose.rKneeBack += 0.72 * k;
    pose.lArmDown += -0.18 * k;
    pose.rArmDown += -0.18 * k;
    pose.lArmFwd += 0.22 * k;
    pose.rArmFwd += 0.22 * k;
  }

  // Additive speaking head-nod & expressiveness layer
  if (ctx.speaking && ctx.mode === 'idle') {
    const sp = ctx.t * 4.8 + (ctx.speakSeed || 0) * 0.13;
    pose.headPitch += Math.sin(sp) * 0.032;
    pose.headRoll += Math.cos(sp * 0.55) * 0.035;
    pose.spineFwd += Math.max(0, Math.sin(sp * 0.5)) * 0.014;
  }

  // Additive head-pat response layer
  if ((ctx.patIntensity || 0) > 0.05) {
    const p = ctx.patIntensity;
    pose.headRoll += Math.sin(ctx.t * 5.0) * 0.15 * p;
    pose.headPitch += -0.08 * p;
    pose.lShoulderUp += 0.04 * p;
    pose.rShoulderUp += 0.04 * p;
    pose.hipY += Math.abs(Math.sin(ctx.t * 5.0)) * 0.016 * p;
  }

  // Additive body-zone interaction layer (cheek poke / belly tickle / head top pat)
  const zonePulse = clamp(ctx.interactionPulse || 0, 0, 1);
  const zone = ctx.interactionZone || '';
  if (zonePulse > 0.02 && ctx.mode !== 'sleep' && ctx.mode !== 'drag') {
    const side = (ctx.interactionSide || 1) >= 0 ? 1 : -1;
    if (zone === 'cheek') {
      pose.headRoll += side * 0.20 * zonePulse;
      pose.headYaw += -side * 0.18 * zonePulse;
      pose.headPitch += 0.06 * zonePulse;
      pose.lShoulderUp += 0.08 * zonePulse;
      pose.rShoulderUp += 0.08 * zonePulse;
      pose.spineRoll += side * 0.05 * zonePulse;
    } else if (zone === 'belly') {
      const giggle = Math.sin(ctx.t * 14.0);
      pose.spineFwd += 0.14 * zonePulse;
      pose.spineRoll += giggle * 0.07 * zonePulse;
      pose.headPitch += 0.10 * zonePulse;
      pose.headRoll += giggle * 0.12 * zonePulse;
      pose.lShoulderUp += 0.12 * zonePulse;
      pose.rShoulderUp += 0.12 * zonePulse;
      pose.lArmHoriz += 0.24 * zonePulse;
      pose.rArmHoriz += 0.24 * zonePulse;
      pose.lElbowIn += 0.45 * zonePulse;
      pose.rElbowIn += 0.45 * zonePulse;
      pose.hipY += -0.025 * zonePulse;
    } else if (zone === 'head_top') {
      pose.headPitch += -0.09 * zonePulse;
      pose.headRoll += Math.sin(ctx.t * 4.6) * 0.12 * zonePulse;
      pose.hipY += 0.014 * zonePulse;
    } else if (zone === 'dizzy') {
      const spin = ctx.t * 10.5;
      pose.headRoll += Math.sin(spin) * 0.24 * zonePulse;
      pose.headYaw += Math.cos(spin) * 0.18 * zonePulse;
      pose.spineRoll += Math.sin(spin - 0.5) * 0.08 * zonePulse;
      pose.lArmDown = lerp(pose.lArmDown, 0.72, zonePulse * 0.75);
      pose.rArmDown = lerp(pose.rArmDown, 0.72, zonePulse * 0.75);
      pose.lArmFwd += 0.26 * zonePulse;
      pose.rArmFwd += 0.26 * zonePulse;
      pose.lElbowIn = lerp(pose.lElbowIn, 1.38, zonePulse * 0.75);
      pose.rElbowIn = lerp(pose.rElbowIn, 1.38, zonePulse * 0.75);
    }
  }

  // System audio music-rhythm groove layer (gentle beat-synced bob & sway)
  const musicE = clamp(ctx.musicEnergy || 0, 0, 1);
  const musicBeat = clamp(ctx.musicBeat || 0, 0, 1);
  if (
    ctx.musicActive &&
    musicE > 0.04 &&
    (ctx.mode === 'idle' || ctx.mode === 'sit') &&
    !ctx.performName
  ) {
    const g = Math.min(1.0, musicE * 1.15);
    const groove = Math.sin(ctx.t * 5.6);
    const grooveLag = Math.sin(ctx.t * 5.6 - 0.55);
    pose.hipX += groove * 0.032 * g;
    pose.hipY += (-musicBeat * 0.032 + Math.abs(Math.cos(ctx.t * 5.6)) * 0.016) * g;
    pose.spineRoll += -groove * 0.075 * g;
    pose.spineYaw += groove * 0.11 * g;
    pose.spineFwd += musicBeat * 0.045 * g;
    pose.headPitch += (musicBeat * 0.12 - 0.02) * g;
    pose.headRoll += grooveLag * 0.11 * g;
    pose.lShoulderUp += (0.04 + groove * 0.06) * g;
    pose.rShoulderUp += (0.04 - groove * 0.06) * g;
    pose.lArmDown = lerp(pose.lArmDown, 0.96 - Math.max(0, groove) * 0.34, g * 0.75);
    pose.rArmDown = lerp(pose.rArmDown, 0.96 - Math.max(0, -groove) * 0.34, g * 0.75);
    pose.lArmFwd += (0.24 + musicBeat * 0.10) * g;
    pose.rArmFwd += (0.24 + musicBeat * 0.10) * g;
    pose.lElbowIn = lerp(pose.lElbowIn, 0.92 + Math.max(0, grooveLag) * 0.28, g * 0.75);
    pose.rElbowIn = lerp(pose.rElbowIn, 0.92 + Math.max(0, -grooveLag) * 0.28, g * 0.75);
    pose.lWristZ += -grooveLag * 0.16 * g;
    pose.rWristZ += grooveLag * 0.16 * g;
    if (ctx.mode === 'idle') {
      pose.lKneeBack += musicBeat * 0.18 * g;
      pose.rKneeBack += musicBeat * 0.18 * g;
    }
  }

  // Additive typing-companion tap rhythm (when user is coding/typing at the keyboard)
  const typeCad = clamp(ctx.typingCadence || 0, 0, 1);
  const typePulse = clamp(ctx.typingPulse || 0, 0, 1);
  if (
    ctx.typingActive &&
    (typeCad > 0.04 || typePulse > 0.04) &&
    (ctx.mode === 'idle' || ctx.mode === 'sit' || ctx.mode === 'study') &&
    !ctx.performName &&
    !ctx.edgePeek
  ) {
    const k = Math.min(1.0, Math.max(typeCad * 1.15, typePulse * 0.85));
    const tapOsc = Math.sin(ctx.t * (10.0 + typeCad * 7.5));
    const tapL = Math.max(0, tapOsc);
    const tapR = Math.max(0, -tapOsc);
    pose.spineFwd += (0.08 + typePulse * 0.03) * k;
    pose.headPitch += (0.09 + typePulse * 0.05) * k;
    pose.headRoll += Math.sin(ctx.t * 3.4) * 0.055 * k;
    pose.lArmDown = lerp(pose.lArmDown, 0.96 - tapL * 0.14, k * 0.78);
    pose.rArmDown = lerp(pose.rArmDown, 0.96 - tapR * 0.14, k * 0.78);
    pose.lArmFwd = lerp(pose.lArmFwd, 0.42 + tapL * 0.08, k * 0.82);
    pose.rArmFwd = lerp(pose.rArmFwd, 0.42 + tapR * 0.08, k * 0.82);
    pose.lElbowIn = lerp(pose.lElbowIn, 1.08 + tapL * 0.16, k * 0.80);
    pose.rElbowIn = lerp(pose.rElbowIn, 1.08 + tapR * 0.16, k * 0.80);
    pose.lWristZ += -tapL * 0.22 * k;
    pose.rWristZ += tapR * 0.22 * k;
  }

  // Screen-edge peek posture: leaning curiously out from the left (-1) or right (+1) screen border
  const peekSide = Number(ctx.edgePeek) || 0;
  if (peekSide !== 0 && ctx.mode !== 'drag' && ctx.mode !== 'fall' && !ctx.performName) {
    const s = peekSide > 0 ? 1 : -1;
    const sway = Math.sin(ctx.t * 2.1) * 0.04;
    blendPose(
      pose,
      {
        facingYaw: -s * 0.44,
        spineRoll: -s * 0.22 + sway,
        spineYaw: -s * 0.18,
        spineFwd: 0.07,
        headRoll: -s * 0.18 - sway * 0.6,
        headYaw: -s * 0.22,
        headPitch: -0.04,
        lArmDown: s < 0 ? 0.56 : 1.18,
        rArmDown: s > 0 ? 0.56 : 1.18,
        lArmFwd: s < 0 ? 0.42 : 0.12,
        rArmFwd: s > 0 ? 0.42 : 0.12,
        lElbowIn: s < 0 ? 0.95 : 0.34,
        rElbowIn: s > 0 ? 0.95 : 0.34,
      },
      0.86
    );
  }

  // Performance action layer (overrides/blends cleanly over idle)
  let performExpr = '';
  const action = ctx.performName ? ACTION_LIBRARY[ctx.performName] : null;
  if (action && ctx.performDuration > 0) {
    action.evaluate(pose, ctx.performTime, ctx.performDuration, ctx.performVariant || 0);
    performExpr = action.expression || '';
  }

  _frameResult.performExpr = performExpr;
  return _frameResult;
}
