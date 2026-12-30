/**
 * VRMA & Mixamo FBX Motion Clip Controller
 *
 * Centralizes animation clip loading, deduplication, failure caching,
 * hot-reloading (without reloading the VRM mesh), and clean rest-pose
 * restoration so VRMA clips never leave residual bone tilt when blending back
 * to procedural poses.
 */

import { AnimationMixer, Euler, LoopOnce, LoopRepeat, Quaternion } from 'three';
import { createVRMAnimationClip } from '@pixiv/three-vrm-animation';
import { loadMixamoClipForVRM } from './mixamo_retarget.js';

export const STATE_MOCAP_MODES = new Set([
  'walk',
  'drag',
  'fall',
  'sit',
  'sleep',
  'eat',
  'rage',
  'study',
]);

const EXTRA_NON_PROCEDURAL_BONES = [
  'upperChest',
  'leftToes',
  'rightToes',
  'leftThumbMetacarpal', 'leftThumbProximal', 'leftThumbDistal',
  'leftIndexProximal', 'leftIndexIntermediate', 'leftIndexDistal',
  'leftMiddleProximal', 'leftMiddleIntermediate', 'leftMiddleDistal',
  'leftRingProximal', 'leftRingIntermediate', 'leftRingDistal',
  'leftLittleProximal', 'leftLittleIntermediate', 'leftLittleDistal',
  'rightThumbMetacarpal', 'rightThumbProximal', 'rightThumbDistal',
  'rightIndexProximal', 'rightIndexIntermediate', 'rightIndexDistal',
  'rightMiddleProximal', 'rightMiddleIntermediate', 'rightMiddleDistal',
  'rightRingProximal', 'rightRingIntermediate', 'rightRingDistal',
  'rightLittleProximal', 'rightLittleIntermediate', 'rightLittleDistal',
];

const _identityQuat = new Quaternion();
const _tmpEuler = new Euler();
const _tmpQuat = new Quaternion();

export class VRMAController {
  constructor(gltfLoader) {
    this.loader = gltfLoader;
    this.vrm = null;
    this.mixer = null;
    this.idleVrmaUrl = null;
    this.idleAction = null;
    this.oneshotAction = null;
    this.oneshotName = '';
    this.oneshotRemaining = 0;
    this.oneshotWeight = 0;
    this.vrmaWeight = 0;
    this.vrmaLibrary = {};
    this.vrmaClips = new Map();
    this.inFlightClips = new Map();
    this.failedUrls = new Set();
    this._pendingOneshotKey = '';
    this._gen = 0;
    this._restFingerQuats = new Map();
    this._hipsRestPos = { x: 0, y: 0, z: 0 };
    this._idleAnimatedBones = new Set();
    this._oneshotAnimatedBones = new Set();
  }

  _extractAnimatedBones(clip, vrm) {
    const bones = new Set();
    const hum = vrm?.humanoid;
    if (!clip || !hum || !Array.isArray(clip.tracks)) return bones;
    const nodeNameToBone = new Map();
    for (const name of ['hips', 'spine', 'chest', 'upperChest', 'neck', 'head', 'leftIndexProximal', 'rightIndexProximal']) {
      const node = hum.getNormalizedBoneNode(name);
      if (node && node.name) {
        nodeNameToBone.set(node.name, name);
      }
    }
    for (const tr of clip.tracks) {
      const trackName = String(tr?.name || '');
      const dot = trackName.lastIndexOf('.');
      const target = dot >= 0 ? trackName.slice(0, dot) : trackName;
      const bone = nodeNameToBone.get(target);
      if (bone) bones.add(bone);
    }
    return bones;
  }

  hasActiveTrack(boneName) {
    if (this.oneshotAction && this.oneshotWeight > 0.02 && this._oneshotAnimatedBones.has(boneName)) {
      return true;
    }
    if (this.idleAction && this.vrmaWeight > 0.02 && this._idleAnimatedBones.has(boneName)) {
      return true;
    }
    return false;
  }

  attachVRM(vrm) {
    this.detach();
    this.vrm = vrm;
    this.mixer = new AnimationMixer(vrm.scene);
    this._captureRestPose(vrm);
    if (this.idleVrmaUrl) {
      this.setIdleVRMA(this.idleVrmaUrl);
    }
    this.preloadStateClips();
  }

  preloadStateClips() {
    if (!this.vrm || !this.vrmaLibrary) return;
    for (const mode of STATE_MOCAP_MODES) {
      if (this.hasAvailableClip(mode)) {
        this.getClipByName(mode).catch(() => {});
      }
    }
  }

  _captureRestPose(vrm) {
    this._restFingerQuats.clear();
    const hum = vrm?.humanoid;
    if (!hum) return;
    const hips = hum.getNormalizedBoneNode('hips');
    if (hips) {
      this._hipsRestPos = {
        x: hips.position.x,
        y: hips.position.y,
        z: hips.position.z,
      };
    }
    for (const name of EXTRA_NON_PROCEDURAL_BONES) {
      const node = hum.getNormalizedBoneNode(name);
      if (node) {
        this._restFingerQuats.set(name, node.quaternion.clone());
      }
    }
  }

  /** Re-snapshot rest finger curls after natural finger curling is applied. */
  snapshotFingerRestPose(vrm) {
    const hum = vrm?.humanoid;
    if (!hum) return;
    for (const name of EXTRA_NON_PROCEDURAL_BONES) {
      const node = hum.getNormalizedBoneNode(name);
      if (node) {
        this._restFingerQuats.set(name, node.quaternion.clone());
      }
    }
  }

  detach() {
    this._gen++;
    if (this.mixer) {
      this.mixer.stopAllAction();
      if (this.vrm?.scene) {
        this.mixer.uncacheRoot(this.vrm.scene);
      }
      this.mixer = null;
    }
    this.vrm = null;
    this.idleAction = null;
    this.oneshotAction = null;
    this.oneshotName = '';
    this.oneshotRemaining = 0;
    this.oneshotWeight = 0;
    this.vrmaWeight = 0;
    this._pendingOneshotKey = '';
    this.vrmaClips.clear();
    this.inFlightClips.clear();
    this.failedUrls.clear();
    this._restFingerQuats.clear();
    this._idleAnimatedBones.clear();
    this._oneshotAnimatedBones.clear();
  }

  /** Replace the full action clip library (evicting removed or updated URLs). */
  setVRMALibrary(map) {
    const next = map && typeof map === 'object' ? { ...map } : {};
    const prev = this.vrmaLibrary;
    this.vrmaLibrary = next;

    for (const key of Object.keys(prev)) {
      if (next[key] !== prev[key]) {
        const oldUrl = prev[key];
        this.vrmaClips.delete(key);
        if (oldUrl) this.failedUrls.delete(oldUrl);
        if (this.oneshotName === key) {
          this.stopOneshot();
        }
      }
    }
    for (const [key, url] of Object.entries(next)) {
      if (prev[key] !== url) {
        this.vrmaClips.delete(key);
        if (url) this.failedUrls.delete(url);
      }
    }
  }

  /** Hot-reload idle and action clip URLs onto the active VRM without reloading the mesh. */
  async reloadLibrary(idleUrl, map) {
    this.stopOneshot();
    this.setVRMALibrary(map);
    const nextIdle = idleUrl || null;
    if (nextIdle !== this.idleVrmaUrl) {
      this.idleVrmaUrl = nextIdle;
      if (this.idleAction) {
        this.idleAction.stop();
        this.idleAction = null;
      }
      if (nextIdle && this.vrm && this.mixer) {
        this.failedUrls.delete(nextIdle);
        await this.setIdleVRMA(nextIdle);
      }
    } else if (nextIdle && this.vrm && this.mixer && !this.idleAction) {
      this.failedUrls.delete(nextIdle);
      await this.setIdleVRMA(nextIdle);
    }
  }

  async _loadClipFromUrl(url) {
    if (!this.vrm || !url) return null;
    if (this.failedUrls.has(url)) return null;

    if (this.inFlightClips.has(url)) {
      return this.inFlightClips.get(url);
    }

    const gen = this._gen;
    const vrmRef = this.vrm;
    const loadPromise = (async () => {
      try {
        let clip = null;
        if (String(url).toLowerCase().split('?')[0].endsWith('.fbx')) {
          clip = await loadMixamoClipForVRM(url, vrmRef);
        } else {
          clip = await new Promise((resolve) => {
            this.loader.load(
              url,
              (gltf) => {
                const vrmAnims = gltf.userData.vrmAnimations;
                if (!vrmAnims || !vrmAnims.length) {
                  resolve(null);
                  return;
                }
                try {
                  resolve(createVRMAnimationClip(vrmAnims[0], vrmRef));
                } catch (e) {
                  console.warn('VRMA clip build error:', e);
                  resolve(null);
                }
              },
              undefined,
              () => resolve(null)
            );
          });
        }
        if (gen !== this._gen) return null;
        if (clip) {
          this._sanitizeClipRootMotion(clip, vrmRef);
        } else {
          this.failedUrls.add(url);
        }
        return clip;
      } finally {
        this.inFlightClips.delete(url);
      }
    })();

    this.inFlightClips.set(url, loadPromise);
    return loadPromise;
  }

  /**
   * Keep VRMA / FBX root motion centered on the desktop stage:
   * cancels frame-0 horizontal offset (e.g. idle_loop.vrma's -16cm X bias)
   * and softly bounds horizontal drift so characters never slide off-center
   * or snap sideways when transitioning between idle and procedural actions.
   */
  _sanitizeClipRootMotion(clip, vrm) {
    const hum = vrm?.humanoid;
    if (!clip || !hum || !Array.isArray(clip.tracks)) return;
    const hipsNode = hum.getNormalizedBoneNode('hips');
    if (!hipsNode || !hipsNode.name) return;
    const targetPrefix = `${hipsNode.name}.position`;
    const restX = this._hipsRestPos.x || 0;
    const restZ = this._hipsRestPos.z || 0;
    for (const track of clip.tracks) {
      if (track?.name !== targetPrefix || !track.values || track.values.length < 3) continue;
      const vals = track.values;
      const baseX = vals[0];
      const baseZ = vals[2];
      for (let i = 0; i < vals.length; i += 3) {
        const dx = Math.max(-0.14, Math.min(0.14, vals[i] - baseX));
        const dz = Math.max(-0.12, Math.min(0.12, vals[i + 2] - baseZ));
        vals[i] = restX + dx;
        vals[i + 2] = restZ + dz;
      }
    }
  }

  async getClipByName(name) {
    if (!this.vrm || !name) return null;
    const url = this.vrmaLibrary[name];
    if (!url) return null;
    const cached = this.vrmaClips.get(name);
    if (cached && cached.url === url) {
      return cached.clip;
    }
    const clip = await this._loadClipFromUrl(url);
    if (clip && this.vrmaLibrary[name] === url) {
      this.vrmaClips.set(name, { url, clip });
    }
    return clip;
  }

  async setIdleVRMA(url) {
    this.idleVrmaUrl = url || null;
    if (!this.vrm || !this.mixer || !url) return;
    const gen = this._gen;
    const clip = await this._loadClipFromUrl(url);
    if (gen !== this._gen || !clip || !this.mixer || this.idleVrmaUrl !== url) return;
    if (this.idleAction) {
      this.idleAction.stop();
    }
    this.idleAction = this.mixer.clipAction(clip);
    this.idleAction.setLoop(LoopRepeat, Infinity);
    this.idleAction.setEffectiveWeight(1.0);
    this.idleAction.play();
    this._idleAnimatedBones = this._extractAnimatedBones(clip, this.vrm);
  }

  async startClip(name, duration = 2.8, loop = false) {
    if (!this.vrm || !this.mixer || !name) return false;
    const url = this.vrmaLibrary[name];
    if (!url || this.failedUrls.has(url)) return false;

    const gen = this._gen;
    this._pendingOneshotKey = name;
    const clip = await this.getClipByName(name);
    if (this._pendingOneshotKey === name) {
      this._pendingOneshotKey = '';
    }
    if (gen !== this._gen || !clip || !this.mixer) return false;

    if (this.oneshotAction) {
      this.oneshotAction.fadeOut(0.22);
    }
    const action = this.mixer.clipAction(clip);
    action.reset();
    action.setLoop(loop ? LoopRepeat : LoopOnce, loop ? Infinity : 1);
    action.clampWhenFinished = true;
    action.setEffectiveWeight(1.0);
    action.fadeIn(0.22).play();
    this.oneshotAction = action;
    this.oneshotName = name;
    this._oneshotAnimatedBones = this._extractAnimatedBones(clip, this.vrm);
    this.oneshotRemaining = loop
      ? 9999
      : Math.max(clip.duration || 2.2, Number(duration) || 2.6);
    return true;
  }

  async playVRMA(url, loop = false) {
    if (!this.vrm || !this.mixer || !url) return false;
    const gen = this._gen;
    const clip = await this._loadClipFromUrl(url);
    if (gen !== this._gen || !clip || !this.mixer) return false;
    if (this.oneshotAction) {
      this.oneshotAction.fadeOut(0.25);
    }
    const action = this.mixer.clipAction(clip);
    action.reset();
    action.setLoop(loop ? LoopRepeat : LoopOnce, loop ? Infinity : 1);
    action.clampWhenFinished = false;
    action.setEffectiveWeight(1.0);
    action.fadeIn(0.25).play();
    this.oneshotAction = action;
    this.oneshotName = '__direct__';
    this._oneshotAnimatedBones = this._extractAnimatedBones(clip, this.vrm);
    this.oneshotRemaining = loop ? 9999 : Math.max(clip.duration || 2.2, 2.2);
    return true;
  }

  stopOneshot() {
    this._pendingOneshotKey = '';
    if (this.oneshotAction) {
      this.oneshotAction.fadeOut(0.24);
      this.oneshotAction = null;
    }
    this.oneshotName = '';
    this.oneshotRemaining = 0;
    this._oneshotAnimatedBones.clear();
  }

  hasAvailableClip(name) {
    const url = this.vrmaLibrary[name];
    return Boolean(url && !this.failedUrls.has(url));
  }

  isPending(name) {
    return this._pendingOneshotKey === name;
  }

  /**
   * Smoothly slerp bones NOT driven by procedural channels (upperChest, fingers,
   * toes, and hips.position.z) back to their rest pose so VRMA clips never leave
   * permanent tilted residue.
   */
  restoreNonProceduralBones(vrm, procWeight) {
    const hum = vrm?.humanoid;
    if (!hum || procWeight <= 0.02) return;
    const hips = hum.getNormalizedBoneNode('hips');
    if (hips) {
      hips.position.z += (this._hipsRestPos.z - hips.position.z) * procWeight;
    }
    for (const [name, restQuat] of this._restFingerQuats.entries()) {
      const node = hum.getNormalizedBoneNode(name);
      if (node) {
        node.quaternion.slerp(restQuat || _identityQuat, procWeight);
      }
    }
  }

  /**
   * Blend a bone toward target local Euler rotation using quaternion slerp so
   * all 3 rotational axes are cleanly controlled without Euler residual tilt.
   */
  static slerpBoneEuler(bone, rx, ry, rz, procWeight, order = 'XYZ') {
    if (!bone) return;
    _tmpEuler.set(rx, ry, rz, order);
    _tmpQuat.setFromEuler(_tmpEuler);
    if (procWeight >= 0.999) {
      bone.quaternion.copy(_tmpQuat);
    } else {
      bone.quaternion.slerp(_tmpQuat, procWeight);
    }
  }
}
