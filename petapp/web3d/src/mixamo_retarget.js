/**
 * Mixamo FBX -> VRM (0.x & 1.0) Quaternion Retargeting Engine
 *
 * Allows dropping ANY standard Adobe Mixamo `.fbx` animation (Without Skin)
 * into user/bundled animations and playing it natively on every VRM 0.x and
 * VRM 1.0 character.
 *
 * Fixes hips double-scaling by deriving the VRM hips height from the unscaled
 * `normalizedRestPose.hips.position[1]` (with a scale-compensated fallback).
 */

import {
  AnimationClip,
  Quaternion,
  QuaternionKeyframeTrack,
  Vector3,
  VectorKeyframeTrack,
} from 'three';
import { FBXLoader } from 'three/examples/jsm/loaders/FBXLoader.js';

export const MIXAMO_VRM_RIG_MAP = Object.freeze({
  mixamorigHips: 'hips',
  mixamorigSpine: 'spine',
  mixamorigSpine1: 'chest',
  mixamorigSpine2: 'upperChest',
  mixamorigNeck: 'neck',
  mixamorigHead: 'head',
  mixamorigLeftShoulder: 'leftShoulder',
  mixamorigLeftArm: 'leftUpperArm',
  mixamorigLeftForeArm: 'leftLowerArm',
  mixamorigLeftHand: 'leftHand',
  mixamorigLeftHandThumb1: 'leftThumbMetacarpal',
  mixamorigLeftHandThumb2: 'leftThumbProximal',
  mixamorigLeftHandThumb3: 'leftThumbDistal',
  mixamorigLeftHandIndex1: 'leftIndexProximal',
  mixamorigLeftHandIndex2: 'leftIndexIntermediate',
  mixamorigLeftHandIndex3: 'leftIndexDistal',
  mixamorigLeftHandMiddle1: 'leftMiddleProximal',
  mixamorigLeftHandMiddle2: 'leftMiddleIntermediate',
  mixamorigLeftHandMiddle3: 'leftMiddleDistal',
  mixamorigLeftHandRing1: 'leftRingProximal',
  mixamorigLeftHandRing2: 'leftRingIntermediate',
  mixamorigLeftHandRing3: 'leftRingDistal',
  mixamorigLeftHandPinky1: 'leftLittleProximal',
  mixamorigLeftHandPinky2: 'leftLittleIntermediate',
  mixamorigLeftHandPinky3: 'leftLittleDistal',
  mixamorigRightShoulder: 'rightShoulder',
  mixamorigRightArm: 'rightUpperArm',
  mixamorigRightForeArm: 'rightLowerArm',
  mixamorigRightHand: 'rightHand',
  mixamorigRightHandThumb1: 'rightThumbMetacarpal',
  mixamorigRightHandThumb2: 'rightThumbProximal',
  mixamorigRightHandThumb3: 'rightThumbDistal',
  mixamorigRightHandIndex1: 'rightIndexProximal',
  mixamorigRightHandIndex2: 'rightIndexIntermediate',
  mixamorigRightHandIndex3: 'rightIndexDistal',
  mixamorigRightHandMiddle1: 'rightMiddleProximal',
  mixamorigRightHandMiddle2: 'rightMiddleIntermediate',
  mixamorigRightHandMiddle3: 'rightMiddleDistal',
  mixamorigRightHandRing1: 'rightRingProximal',
  mixamorigRightHandRing2: 'rightRingIntermediate',
  mixamorigRightHandRing3: 'rightRingDistal',
  mixamorigRightHandPinky1: 'rightLittleProximal',
  mixamorigRightHandPinky2: 'rightLittleIntermediate',
  mixamorigRightHandPinky3: 'rightLittleDistal',
  mixamorigLeftUpLeg: 'leftUpperLeg',
  mixamorigLeftLeg: 'leftLowerLeg',
  mixamorigLeftFoot: 'leftFoot',
  mixamorigLeftToeBase: 'leftToes',
  mixamorigRightUpLeg: 'rightUpperLeg',
  mixamorigRightLeg: 'rightLowerLeg',
  mixamorigRightFoot: 'rightFoot',
  mixamorigRightToeBase: 'rightToes',
});

let _fbxLoader = null;
function getFbxLoader() {
  if (!_fbxLoader) {
    _fbxLoader = new FBXLoader();
  }
  return _fbxLoader;
}

function resolveVrmBoneName(rawMixamoName) {
  if (!rawMixamoName) return null;
  const cleaned = rawMixamoName.replace(/^mixamorig\d*:?/i, 'mixamorig');
  if (MIXAMO_VRM_RIG_MAP[cleaned]) return MIXAMO_VRM_RIG_MAP[cleaned];
  const prefixed = cleaned.startsWith('mixamorig') ? cleaned : `mixamorig${cleaned}`;
  return MIXAMO_VRM_RIG_MAP[prefixed] || null;
}

/**
 * Compute the unscaled local-space hips height of a VRM character so Mixamo
 * hips translation tracks are NOT scaled twice by `vrm.scene.scale`.
 */
export function computeUnscaledVrmHipsHeight(vrm) {
  const restPos = vrm?.humanoid?.normalizedRestPose?.hips?.position;
  if (Array.isArray(restPos) && typeof restPos[1] === 'number' && Number.isFinite(restPos[1])) {
    const h = Math.abs(restPos[1]);
    if (h > 1e-3) return h;
  }
  const hipsNode = vrm?.humanoid?.getNormalizedBoneNode?.('hips');
  if (hipsNode && Number.isFinite(hipsNode.position?.y) && Math.abs(hipsNode.position.y) > 1e-3) {
    return Math.abs(hipsNode.position.y);
  }
  const vecA = new Vector3();
  const vecB = new Vector3();
  const scaleY = Math.max(1e-4, Math.abs(vrm?.scene?.scale?.y || 1.0));
  const vrmHipsY = hipsNode ? hipsNode.getWorldPosition(vecA).y : 1.0;
  const vrmRootY = vrm?.scene ? vrm.scene.getWorldPosition(vecB).y : 0.0;
  return Math.max(0.2, Math.abs(vrmHipsY - vrmRootY) / scaleY);
}

/**
 * Load a Mixamo `.fbx` file from `url` and retarget its animation clip onto `vrm`.
 * Returns a `THREE.AnimationClip` ready for `AnimationMixer`, or `null` on failure.
 */
export async function loadMixamoClipForVRM(url, vrm) {
  if (!url || !vrm || !vrm.humanoid) return null;

  const loader = getFbxLoader();
  const asset = await new Promise((resolve) => {
    loader.load(
      url,
      (fbx) => resolve(fbx),
      undefined,
      (err) => {
        console.warn('Mixamo FBX load error:', url, err);
        resolve(null);
      }
    );
  });

  if (!asset || !asset.animations || asset.animations.length === 0) {
    return null;
  }

  const clip =
    AnimationClip.findByName(asset.animations, 'mixamo.com') ||
    asset.animations[0];
  if (!clip) return null;

  asset.updateMatrixWorld(true);

  const tracks = [];
  const restRotationInverse = new Quaternion();
  const parentRestWorldRotation = new Quaternion();
  const _quatA = new Quaternion();

  const motionHipsNode =
    asset.getObjectByName('mixamorigHips') ||
    asset.getObjectByName('mixamorig:Hips') ||
    asset.getObjectByName('Hips');
  const motionHipsHeight = motionHipsNode ? Math.abs(motionHipsNode.position.y) : 100.0;

  const vrmHipsHeight = computeUnscaledVrmHipsHeight(vrm);
  const hipsPositionScale =
    motionHipsHeight > 1e-4 ? vrmHipsHeight / motionHipsHeight : 0.01;

  const isVrm0 = vrm.meta?.metaVersion === '0';

  for (const track of clip.tracks) {
    const split = track.name.split('.');
    const mixamoRigName = split[0];
    const propertyName = split[1];
    const vrmBoneName = resolveVrmBoneName(mixamoRigName);
    if (!vrmBoneName) continue;

    const vrmNodeName = vrm.humanoid.getNormalizedBoneNode(vrmBoneName)?.name;
    const mixamoRigNode = asset.getObjectByName(mixamoRigName);
    if (!vrmNodeName || !mixamoRigNode || !mixamoRigNode.parent) continue;

    mixamoRigNode.getWorldQuaternion(restRotationInverse).invert();
    mixamoRigNode.parent.getWorldQuaternion(parentRestWorldRotation);

    if (track instanceof QuaternionKeyframeTrack) {
      const values = Float32Array.from(track.values);
      for (let i = 0; i < values.length; i += 4) {
        _quatA.fromArray(values, i);
        _quatA
          .premultiply(parentRestWorldRotation)
          .multiply(restRotationInverse);
        _quatA.toArray(values, i);
      }
      if (isVrm0) {
        for (let i = 0; i < values.length; i += 2) {
          values[i] = -values[i];
        }
      }
      tracks.push(
        new QuaternionKeyframeTrack(
          `${vrmNodeName}.${propertyName}`,
          track.times,
          values
        )
      );
    } else if (
      track instanceof VectorKeyframeTrack &&
      vrmBoneName === 'hips' &&
      propertyName === 'position'
    ) {
      const value = new Float32Array(track.values.length);
      for (let i = 0; i < track.values.length; i++) {
        const sign = isVrm0 && i % 3 !== 1 ? -1 : 1;
        value[i] = track.values[i] * sign * hipsPositionScale;
      }
      tracks.push(
        new VectorKeyframeTrack(
          `${vrmNodeName}.${propertyName}`,
          track.times,
          value
        )
      );
    }
  }

  if (tracks.length === 0) return null;
  return new AnimationClip(`mixamo_${clip.name}`, clip.duration, tracks);
}
