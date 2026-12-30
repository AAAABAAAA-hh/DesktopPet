/**
 * 3D Analytical 2-Bone Arm IK Solver + Trajectory-Driven Feeding Controller
 *
 * Replaces brittle Euler-angle arm guessing with exact world-space quaternion
 * Inverse Kinematics (Shoulder -> Elbow -> Wrist):
 *   - Works identically on VRM 0.x and VRM 1.0 regardless of arm length or proportions
 *   - Uses the un-rotated modelRoot (or VRM0-corrected forward axis) so forward and
 *     left/right pole vectors are NEVER inverted on VRM 0.x models
 *   - Reuses pre-allocated scratch vectors to avoid per-frame GC churn
 */

import { Quaternion, Vector3 } from 'three';
import { clamp, smoothstep, EASE } from './pose_engine.js';

const _pA = new Vector3();
const _pB = new Vector3();
const _pC = new Vector3();
const _dir = new Vector3();
const _poleDir = new Vector3();
const _bendDir = new Vector3();
const _pBDesired = new Vector3();
const _pCDesired = new Vector3();
const _curDir = new Vector3();
const _desDir = new Vector3();
const _qDelta = new Quaternion();
const _qWorld = new Quaternion();
const _qParentWorld = new Quaternion();
const _qParentInv = new Quaternion();
const _qTargetLocal = new Quaternion();

/**
 * Rotate a single bone so its child direction aligns with `desiredWorldDir`,
 * blended smoothly by `weight` (0..1).
 */
function alignBoneToward(bone, child, desiredWorldDir, weight) {
  if (!bone || !child || !bone.parent) return;
  bone.getWorldPosition(_pA);
  child.getWorldPosition(_pB);
  _curDir.subVectors(_pB, _pA);
  if (_curDir.lengthSq() < 1e-8) return;
  _curDir.normalize();

  _qDelta.setFromUnitVectors(_curDir, desiredWorldDir);
  bone.getWorldQuaternion(_qWorld);
  bone.parent.getWorldQuaternion(_qParentWorld);
  _qParentInv.copy(_qParentWorld).invert();

  // targetLocal = parentWorld^-1 * qDelta * boneWorld
  _qTargetLocal.copy(_qParentInv).multiply(_qDelta).multiply(_qWorld);
  bone.quaternion.slerp(_qTargetLocal, clamp(weight, 0, 1));
  bone.updateMatrixWorld(true);
}

/**
 * Analytical 2-Bone IK for one humanoid arm (upperArm -> lowerArm -> hand).
 */
export function solveTwoBoneArmIK(upperArm, lowerArm, hand, targetWorld, poleWorld, weight = 1.0) {
  if (!upperArm || !lowerArm || !hand || !upperArm.parent || weight <= 0.001) return;

  upperArm.parent.updateMatrixWorld(true);
  upperArm.getWorldPosition(_pA);
  lowerArm.getWorldPosition(_pB);
  hand.getWorldPosition(_pC);

  const L1 = _pA.distanceTo(_pB);
  const L2 = _pB.distanceTo(_pC);
  if (L1 < 1e-4 || L2 < 1e-4) return;

  _dir.subVectors(targetWorld, _pA);
  const rawDist = _dir.length();
  if (rawDist < 1e-5) return;
  _dir.divideScalar(rawDist);

  const minD = Math.abs(L1 - L2) + 0.015;
  const maxD = (L1 + L2) * 0.975;
  const d = clamp(rawDist, minD, maxD);

  // Law of cosines for shoulder angle alpha
  const cosAlpha = clamp((L1 * L1 + d * d - L2 * L2) / (2 * L1 * d), -1, 1);
  const sinAlpha = Math.sqrt(Math.max(0, 1 - cosAlpha * cosAlpha));

  // Project pole vector perpendicular to shoulder->target axis
  _poleDir.subVectors(poleWorld, _pA);
  const proj = _poleDir.dot(_dir);
  _bendDir.copy(_poleDir).addScaledVector(_dir, -proj);
  if (_bendDir.lengthSq() < 1e-6) {
    _bendDir.set(0, -1, -0.3);
  }
  _bendDir.normalize();

  _pBDesired
    .copy(_pA)
    .addScaledVector(_dir, L1 * cosAlpha)
    .addScaledVector(_bendDir, L1 * sinAlpha);
  _pCDesired.copy(_pA).addScaledVector(_dir, d);

  // 1. Align upper arm toward desired elbow
  _desDir.subVectors(_pBDesired, _pA).normalize();
  alignBoneToward(upperArm, lowerArm, _desDir, weight);

  // 2. Align forearm toward desired wrist
  lowerArm.getWorldPosition(_pB);
  _desDir.subVectors(_pCDesired, _pB).normalize();
  alignBoneToward(lowerArm, hand, _desDir, weight);
}

// Pre-allocated scratch vectors for zero-GC per-frame IK
const _headW = new Vector3();
const _chestW = new Vector3();
const _mouthW = new Vector3();
const _rTarget = new Vector3();
const _lTarget = new Vector3();
const _rPole = new Vector3();
const _lPole = new Vector3();
const _fwd = new Vector3();
const _charLeft = new Vector3();
const _charRight = new Vector3();
const _up = new Vector3(0, 1, 0);
const _tmpA = new Vector3();
const _tmpB = new Vector3();
const _pR = new Vector3();
const _pL = new Vector3();
const _foodWorldPos = new Vector3();
const _ikResult = {
  foodWorldPos: _foodWorldPos,
  mouthOpen: 0,
  happy: 0,
  angry: 0,
  surprised: 0,
  biteStep: 0,
};

/**
 * Compute the character's true world-space forward, anatomical left, and
 * anatomical right unit vectors, correctly handling VRM 0.x's 180-deg Y flip.
 */
export function computeCharacterBasis(vrm, modelRoot, outFwd, outCharLeft, outCharRight) {
  if (modelRoot) {
    modelRoot.getWorldQuaternion(_qWorld);
    outFwd.set(0, 0, 1).applyQuaternion(_qWorld).normalize();
  } else {
    vrm.scene.getWorldQuaternion(_qWorld);
    const localForwardZ = vrm.meta?.metaVersion === '0' ? -1 : 1;
    outFwd.set(0, 0, localForwardZ).applyQuaternion(_qWorld).normalize();
  }
  // When facing +Z toward the viewer: up(0,1,0) x fwd(0,0,1) = (+1,0,0) = viewer's right = character's LEFT.
  outCharLeft.crossVectors(_up, outFwd);
  if (outCharLeft.lengthSq() < 1e-6) {
    outCharLeft.set(1, 0, 0);
  } else {
    outCharLeft.normalize();
  }
  outCharRight.copy(outCharLeft).negate();
}

/**
 * Apply IK-driven per-food feeding poses directly onto a VRM's normalized bones.
 * Returns `{ foodWorldPos, mouthOpen, happy, angry, surprised, biteStep }` so the food
 * prop and facial expressions stay 100% locked to the hands.
 */
export function applyFeedingIK(
  vrm,
  { foodId = '', eatProgress = 0, foodSpicy = false, time = 0, modelRoot = null }
) {
  const hum = vrm?.humanoid;
  if (!hum) return null;

  const head = hum.getNormalizedBoneNode('head');
  const chest = hum.getNormalizedBoneNode('chest') || hum.getNormalizedBoneNode('spine');
  const rUpper = hum.getNormalizedBoneNode('rightUpperArm');
  const rLower = hum.getNormalizedBoneNode('rightLowerArm');
  const rHand = hum.getNormalizedBoneNode('rightHand');
  const lUpper = hum.getNormalizedBoneNode('leftUpperArm');
  const lLower = hum.getNormalizedBoneNode('leftLowerArm');
  const lHand = hum.getNormalizedBoneNode('leftHand');
  if (!head || !rUpper || !rLower || !rHand) return null;

  if (modelRoot) {
    modelRoot.updateMatrixWorld(true);
  } else {
    vrm.scene.updateMatrixWorld(true);
  }

  head.getWorldPosition(_headW);
  if (chest) {
    chest.getWorldPosition(_chestW);
  } else {
    _chestW.copy(_headW);
    _chestW.y -= 0.26;
  }

  computeCharacterBasis(vrm, modelRoot, _fwd, _charLeft, _charRight);

  // Measure actual short-limb / big-head Chibi proportions so feeding NEVER clips hand/food into cheeks!
  // Standard 4.5-6.5 head VRMs have armSpan >= 0.38m and eyeHeightAboveHead <= 0.12m (100% untouched path!).
  rUpper.getWorldPosition(_pA);
  rLower.getWorldPosition(_pB);
  rHand.getWorldPosition(_pC);
  const armReach = _pA.distanceTo(_pB) + _pB.distanceTo(_pC);
  const lEye = hum.getNormalizedBoneNode('leftEye');
  const rEye = hum.getNormalizedBoneNode('rightEye');
  let eyeAboveHead = 0.06;
  let eyeFwd = 0.08;
  if (lEye && rEye) {
    lEye.getWorldPosition(_tmpA);
    rEye.getWorldPosition(_tmpB);
    _tmpA.add(_tmpB).multiplyScalar(0.5).sub(_headW);
    eyeAboveHead = _tmpA.y;
    eyeFwd = _tmpA.dot(_fwd);
  }
  const isChibiShortLimb = armReach < 0.34 || eyeAboveHead > 0.13;

  if (isChibiShortLimb) {
    // Place feeding target cleanly IN FRONT of the Chibi's cheeks/mouth with generous forward clearance!
    const mouthFwd = Math.max(0.26, eyeFwd + 0.16);
    _mouthW.copy(_headW).addScaledVector(_fwd, mouthFwd);
    _mouthW.y += Math.max(0.035, eyeAboveHead * 0.42);
    // Outward-forward elbow poles keep plush chibi sleeves clear of torso & cheeks
    _rPole.copy(_chestW).addScaledVector(_charRight, 0.42).addScaledVector(_fwd, 0.06);
    _rPole.y -= 0.18;
    _lPole.copy(_chestW).addScaledVector(_charLeft, 0.42).addScaledVector(_fwd, 0.06);
    _lPole.y -= 0.18;
  } else {
    // Exact mouth world position (slightly below head bone center, forward toward viewer)
    _mouthW.copy(_headW).addScaledVector(_fwd, 0.145);
    _mouthW.y -= 0.055;

    // Natural anatomical elbow pole vectors (outward & downward so elbows never clip chest)
    _rPole.copy(_chestW).addScaledVector(_charRight, 0.45).addScaledVector(_fwd, -0.08);
    _rPole.y -= 0.25;
    _lPole.copy(_chestW).addScaledVector(_charLeft, 0.45).addScaledVector(_fwd, -0.08);
    _lPole.y -= 0.25;
  }

  const p = clamp(eatProgress, 0, 1);
  const kind = String(foodId || '').toLowerCase();
  const enter = smoothstep(0.0, 0.16, p);
  const exit = 1.0 - smoothstep(0.84, 1.0, p);
  const env = EASE.outCubic(enter * exit);

  let mouthOpen = 0;
  let happy = 0.75;
  let angry = 0;
  let surprised = 0;
  let useLeftHand = false;
  let biteStep = 0;

  if (kind === 'milktea') {
    // Two-handed cozy milk tea sipping: 4 distinct sips
    useLeftHand = true;
    const sipIdx = Math.floor(p * 4);
    const localP = (p * 4) % 1.0;
    const sipping = smoothstep(0.05, 0.28, localP) * (1.0 - smoothstep(0.62, 0.88, localP));
    biteStep = clamp(sipIdx + (localP > 0.45 ? 1 : 0), 0, 4);

    _tmpA.copy(_mouthW).addScaledVector(_fwd, 0.055 - sipping * 0.015);
    _tmpA.y += -0.095 + sipping * 0.032;
    _rTarget.copy(_tmpA).addScaledVector(_charRight, 0.055);
    _lTarget.copy(_tmpA).addScaledVector(_charLeft, 0.055);
    mouthOpen = (0.08 + sipping * 0.20) * env;
    happy = 0.90;
  } else if (kind === 'noodles') {
    // 3 distinct chopstick lifts: dip into bowl -> lift high -> bring to mouth & slurp
    useLeftHand = true;
    _tmpA.copy(_chestW).addScaledVector(_fwd, 0.22).addScaledVector(_charLeft, 0.05);
    _tmpA.y += 0.02;
    _lTarget.copy(_tmpA);

    const cycleIdx = Math.floor(p * 3);
    const cycle = (p * 3) % 1.0;
    const toMouth = smoothstep(0.18, 0.48, cycle) * (1.0 - smoothstep(0.72, 0.94, cycle));
    biteStep = clamp(cycleIdx + (cycle > 0.58 ? 1 : 0), 0, 3);
    _tmpB.copy(_mouthW).addScaledVector(_fwd, 0.03);
    _rTarget.copy(_tmpA).lerp(_tmpB, toMouth);
    _rTarget.y += Math.sin(cycle * Math.PI) * 0.055;
    const slurpJaw = Math.max(0, Math.sin(time * 11.0)) * toMouth;
    mouthOpen = (0.10 + toMouth * 0.36 + slurpJaw * 0.16) * env;
    happy = 0.85;
  } else if (kind === 'chili' || foodSpicy) {
    // 0..0.32: bring chili to mouth & take 1 big bite -> 0.32..1.0: frantic fanning
    if (p < 0.32) {
      const biteArc = smoothstep(0.0, 0.20, p);
      biteStep = p > 0.22 ? 2 : 0;
      _tmpB.copy(_mouthW).addScaledVector(_fwd, 0.02);
      _rTarget
        .copy(_chestW)
        .addScaledVector(_fwd, 0.22)
        .addScaledVector(_charRight, 0.08)
        .lerp(_tmpB, biteArc);
      mouthOpen = 0.52 * Math.max(0, Math.sin(p * Math.PI * 3.5));
      happy = 0.2;
      surprised = 0.35;
    } else {
      useLeftHand = true;
      biteStep = 4;
      const fan = Math.sin(time * 16.5);
      const fanY = Math.cos(time * 16.5) * 0.035;
      _rTarget
        .copy(_mouthW)
        .addScaledVector(_charRight, 0.14)
        .addScaledVector(_fwd, 0.06 + fan * 0.045);
      _rTarget.y += -0.02 + fanY;
      _lTarget
        .copy(_mouthW)
        .addScaledVector(_charLeft, 0.14)
        .addScaledVector(_fwd, 0.06 - fan * 0.045);
      _lTarget.y += -0.02 - fanY;
      mouthOpen = 0.78 * env;
      happy = 0.0;
      angry = 0.85;
      surprised = 0.65;
    }
  } else {
    // Drumstick / default: 4 distinct bites
    const biteIdx = Math.floor(p * 4);
    const localP = (p * 4) % 1.0;
    const bringIn = smoothstep(0.0, 0.26, localP) * (1.0 - smoothstep(0.42, 0.65, localP));
    const chompPeak = smoothstep(0.18, 0.30, localP) * (1.0 - smoothstep(0.32, 0.44, localP));
    const chewPhase = smoothstep(0.45, 0.55, localP) * (1.0 - smoothstep(0.90, 1.0, localP));
    biteStep = clamp(biteIdx + (localP > 0.36 ? 1 : 0), 0, 4);

    _tmpA.copy(_chestW).addScaledVector(_fwd, 0.24).addScaledVector(_charRight, 0.10);
    _tmpA.y += 0.06;
    _tmpB.copy(_mouthW).addScaledVector(_fwd, 0.030).addScaledVector(_charRight, 0.025);
    _tmpB.y -= 0.01;
    _rTarget.copy(_tmpA).lerp(_tmpB, bringIn);

    const chewJaw = Math.max(0, Math.sin(localP * Math.PI * 6.0)) * chewPhase;
    mouthOpen = (chompPeak * 0.72 + chewJaw * 0.34) * env;
    happy = 0.88;
  }

  // Solve right arm IK (and left arm IK for two-handed foods / chili fanning)
  solveTwoBoneArmIK(rUpper, rLower, rHand, _rTarget, _rPole, env);
  if (useLeftHand && lUpper && lLower && lHand) {
    solveTwoBoneArmIK(lUpper, lLower, lHand, _lTarget, _lPole, env);
  }

  // Compute exact 3D food world position locked directly to the hand(s)
  if (kind === 'milktea' && lHand) {
    rHand.getWorldPosition(_pR);
    lHand.getWorldPosition(_pL);
    _foodWorldPos.copy(_pR).lerp(_pL, 0.5).addScaledVector(_fwd, 0.04);
  } else if (kind === 'noodles' && lHand) {
    lHand.getWorldPosition(_foodWorldPos);
    _foodWorldPos.addScaledVector(_fwd, 0.04);
    _foodWorldPos.y += 0.03;
  } else {
    rHand.getWorldPosition(_foodWorldPos);
    _foodWorldPos.addScaledVector(_fwd, 0.045);
    _foodWorldPos.y += 0.02;
  }

  _ikResult.mouthOpen = mouthOpen;
  _ikResult.happy = happy;
  _ikResult.angry = angry;
  _ikResult.surprised = surprised;
  _ikResult.biteStep = biteStep;
  return _ikResult;
}
