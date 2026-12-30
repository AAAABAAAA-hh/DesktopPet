/**
 * Sculpted Blender PBR 3D Accessories Controller (Universal + Character-Exclusive)
 *
 * Dynamically loads genuine Blender 5.3.1 sculpted PBR `.glb` models from BOTH:
 *   - Universal `assets/accessories/`:
 *       `cat_ears` (headwear), `sunglasses` (eyewear), `crown` (headwear), `star_halo` (aura)
 *   - Character-specific `<character>/accessories/`:
 *       e.g. `witch_monocle` (eyewear), `silver_butterfly` (headwear),
 *            `cyber_headphones` (headwear), `angel_wings` (back),
 *            `lucky_cap` (headwear), `fish_scarf` (neck), `tuxedo_bowtie` (neck outfit prop),
 *            `tianyi_hairpin` (headwear), `idol_wings` (back)
 *
 * Key guarantees:
 *   1. Exact VRM 0.x / 1.0 forward-axis calibration (`+Z` ALWAYS faces forward!) for head,
 *      upperChest (`back` wings), and neck (`neck` scarves/bowties), plus dual hat/hatless
 *      crown calibration so removing Elaina's witch hat automatically lowers headwear onto hair!
 *   2. Exact GLB head & neck/collar calibration for 3D animals (such as `moli`) so caps,
 *      sunglasses, scarves, and tuxedo bowties hug their anatomy snugly!
 *   3. Animated Blender sub-nodes: flapping `WingPivot_L/R` (angel/idol wings & butterfly),
 *      twitching `CatEarPivot_L/R` (cat ears & cyber headphones), beat-reactive `NeonTrim`,
 *      and orbiting `HaloOrbitGroup` crystals!
 */

import {
  Box3,
  ConeGeometry,
  CylinderGeometry,
  Group,
  Mesh,
  MeshBasicMaterial,
  MeshStandardMaterial,
  OctahedronGeometry,
  Quaternion,
  TorusGeometry,
  Vector3,
} from 'three';
import { clamp, damp, EASE } from './pose_engine.js';

const _headWorldPos = new Vector3();
const _headWorldQuat = new Quaternion();
const _headFaceQuat = new Quaternion();
const _backWorldPos = new Vector3();
const _backWorldQuat = new Quaternion();
const _backFaceQuat = new Quaternion();
const _neckWorldPos = new Vector3();
const _neckWorldQuat = new Quaternion();
const _neckFaceQuat = new Quaternion();
const _eyeLPos = new Vector3();
const _eyeRPos = new Vector3();
const _eyeMid = new Vector3();
const _localVec = new Vector3();
const _rootWorldPos = new Vector3();
const _rootWorldQuat = new Quaternion();
const _upAxis = new Vector3(0, 1, 0);
const _zAxis = new Vector3(0, 0, 1);
const _boxTmp = new Box3();
const _sizeTmp = new Vector3();
const _centerTmp = new Vector3();

function disposeGroup(group) {
  if (!group) return;
  group.traverse((obj) => {
    if (obj.geometry && typeof obj.geometry.dispose === 'function') {
      obj.geometry.dispose();
    }
    if (obj.material) {
      const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
      for (const m of mats) {
        if (!m) continue;
        for (const k of ['map', 'emissiveMap', 'normalMap', 'roughnessMap', 'metalnessMap']) {
          if (m[k] && typeof m[k].dispose === 'function') m[k].dispose();
        }
        if (typeof m.dispose === 'function') m.dispose();
      }
    }
  });
}

function easeOutBack(x) {
  const c1 = 1.70158;
  const c3 = c1 + 1;
  const t = clamp(x, 0, 1);
  return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2);
}

export const AFFECTION_ACCESSORY_IDS = Object.freeze([
  'cat_ears',
  'sunglasses',
  'crown',
  'star_halo',
]);

const DEFAULT_SLOT_BY_ID = {
  cat_ears: 'headwear',
  sunglasses: 'eyewear',
  crown: 'headwear',
  star_halo: 'aura',
  witch_monocle: 'eyewear',
  silver_butterfly: 'headwear',
  cyber_headphones: 'headwear',
  angel_wings: 'back',
  lucky_cap: 'headwear',
  fish_scarf: 'neck',
  tuxedo_bowtie: 'neck',
  tianyi_hairpin: 'headwear',
  idol_wings: 'back',
  rice_bowl_hat: 'headwear',
  whale_plushie: 'aura',
};

export class AffectionAccessoriesController {
  constructor(scene, loader = null) {
    this.scene = scene;
    this.loader = loader;
    this.assetUrls = {};
    this._loadGen = 0;

    // 3 anatomically anchored roots: head (headwear/eyewear/aura), back (wings), neck (scarf/bowtie)
    this.root = new Group();
    this.root.visible = false;
    this.backRoot = new Group();
    this.backRoot.visible = false;
    this.neckRoot = new Group();
    this.neckRoot.visible = false;
    if (scene) {
      scene.add(this.root);
      scene.add(this.backRoot);
      scene.add(this.neckRoot);
    }

    // Per-model calibrated anchor metrics (in face-forward local space: +Y up, +Z forward)
    this.calib = {
      basisCorr: new Quaternion(),
      backBasisCorr: new Quaternion(),
      neckBasisCorr: new Quaternion(),
      headScale: 1.0,
      backScale: 1.0,
      neckScale: 0.78,
      eyeY: 0.06,
      eyeZ: 0.004,
      earBandY: 0.085,
      crownY: 0.21,
      haloY: 0.30,
      noHatEarBandY: 0.085,
      noHatCrownY: 0.21,
      noHatHaloY: 0.30,
      hasHat: false,
      hatHidden: false,
      backOffset: new Vector3(0, 0.055, -0.078),
      neckOffset: new Vector3(0, -0.03, 0.01),
      neckTiltX: 0.0,
      glbHeadBone: null,
      glbNeckBone: null,
      glbBackBone: null,
      isAnimal: false,
    };

    this._items = {};
    this._outfitPropId = '';
    this._outfitPropSlot = 'neck';

    for (const key of AFFECTION_ACCESSORY_IDS) {
      this._registerItem(key, { slot: DEFAULT_SLOT_BY_ID[key] || 'headwear' });
    }

    this._prevRequested = new Set();

    // Magical golden dress-up sparkle ring VFX around the head
    this._vfxGroup = new Group();
    this._vfxGroup.visible = false;
    this._vfxRingMat = new MeshBasicMaterial({
      color: 0xffe07d,
      transparent: true,
      opacity: 0,
      depthWrite: false,
    });
    this._vfxRing = new Mesh(new TorusGeometry(0.16, 0.008, 10, 36), this._vfxRingMat);
    this._vfxRing.rotation.x = Math.PI * 0.5;
    this._vfxGroup.add(this._vfxRing);
    this._vfxSparks = [];
    const sparkGeo = new OctahedronGeometry(0.014, 0);
    for (let i = 0; i < 8; i++) {
      const mat = new MeshBasicMaterial({
        color: i % 2 === 0 ? 0xfff0a6 : 0xff9ad0,
        transparent: true,
        opacity: 0,
        depthWrite: false,
      });
      const m = new Mesh(sparkGeo, mat);
      this._vfxGroup.add(m);
      this._vfxSparks.push({ mesh: m, mat, angle: (i / 8) * Math.PI * 2 });
    }
    this.root.add(this._vfxGroup);
    this._vfxTimer = -1;
    this._vfxY = 0.16;
  }

  _parentForSlot(slot) {
    if (slot === 'back') return this.backRoot;
    if (slot === 'neck') return this.neckRoot;
    return this.root;
  }

  _registerItem(key, meta = {}) {
    const slot = String(meta.slot || DEFAULT_SLOT_BY_ID[key] || 'headwear').toLowerCase();
    const parent = this._parentForSlot(slot);
    let entry = this._items[key];
    if (!entry) {
      const mount = new Group();
      mount.visible = false;
      const inner = new Group();
      mount.add(inner);
      parent.add(mount);
      entry = {
        id: key,
        slot,
        offset: [0, 0, 0],
        scale: 1.0,
        mount,
        inner,
        alpha: 0,
        loaded: false,
        loading: false,
        hasRealGlb: false,
        equipTimer: -1,
        subNodes: {},
      };
      this._items[key] = entry;
    } else if (entry.slot !== slot) {
      entry.slot = slot;
      if (entry.mount.parent) entry.mount.parent.remove(entry.mount);
      parent.add(entry.mount);
    }

    if (Array.isArray(meta.offset) && meta.offset.length === 3) {
      entry.offset = [
        Number(meta.offset[0]) || 0,
        Number(meta.offset[1]) || 0,
        Number(meta.offset[2]) || 0,
      ];
    }
    if (Number.isFinite(Number(meta.scale)) && Number(meta.scale) > 0) {
      entry.scale = clamp(Number(meta.scale), 0.25, 2.5);
    }
    if (meta.url && typeof meta.url === 'string') {
      const prevUrl = this.assetUrls[key];
      this.assetUrls[key] = meta.url;
      if (prevUrl && prevUrl !== meta.url) {
        // Switching character with same accessory id? Reload cleanly from new URL
        entry.hasRealGlb = false;
        entry.loaded = false;
        entry.loading = false;
      }
    }
    return entry;
  }

  get activeIds() {
    return Object.keys(this._items).filter((k) => this._items[k].mount.visible);
  }

  get loadedGlbIds() {
    return Object.keys(this._items).filter((k) => this._items[k].hasRealGlb);
  }

  setHatHidden(hidden) {
    this.calib.hatHidden = Boolean(hidden);
  }

  setOutfitProp(propId = '', slot = 'neck') {
    this._outfitPropId = String(propId || '').trim();
    this._outfitPropSlot = String(slot || 'neck').trim().toLowerCase();
    if (this._outfitPropId && this._items[this._outfitPropId]) {
      this._ensureLoaded(this._outfitPropId);
    }
  }

  setAccessoryCatalog(items) {
    if (!Array.isArray(items)) return;
    for (const item of items) {
      if (!item || !item.id) continue;
      const key = String(item.id).trim();
      if (!key) continue;
      const entry = this._registerItem(key, item);
      if (this.assetUrls[key] && !entry.hasRealGlb && !entry.loading) {
        this._ensureLoaded(key);
      }
    }
  }

  setAccessoryUrls(map) {
    if (!map || typeof map !== 'object') return;
    for (const [key, val] of Object.entries(map)) {
      if (!key) continue;
      if (typeof val === 'string') {
        const entry = this._registerItem(key, { url: val, slot: DEFAULT_SLOT_BY_ID[key] || 'headwear' });
        if (this.assetUrls[key] && !entry.hasRealGlb && !entry.loading) {
          this._ensureLoaded(key);
        }
      } else if (val && typeof val === 'object') {
        const entry = this._registerItem(key, val);
        if (this.assetUrls[key] && !entry.hasRealGlb && !entry.loading) {
          this._ensureLoaded(key);
        }
      }
    }
  }

  resetCalibration() {
    this.calib.basisCorr.identity();
    this.calib.backBasisCorr.identity();
    this.calib.neckBasisCorr.identity();
    this.calib.headScale = 1.0;
    this.calib.backScale = 1.0;
    this.calib.neckScale = 0.78;
    this.calib.eyeY = 0.06;
    this.calib.eyeZ = 0.004;
    this.calib.earBandY = 0.085;
    this.calib.crownY = 0.21;
    this.calib.haloY = 0.30;
    this.calib.noHatEarBandY = 0.085;
    this.calib.noHatCrownY = 0.21;
    this.calib.noHatHaloY = 0.30;
    this.calib.hasHat = false;
    this.calib.hatHidden = false;
    this.calib.backOffset.set(0, 0.055, -0.078);
    this.calib.neckOffset.set(0, -0.03, 0.01);
    this.calib.neckTiltX = 0.0;
    this.calib.glbHeadBone = null;
    this.calib.glbNeckBone = null;
    this.calib.glbBackBone = null;
    this.calib.isAnimal = false;
    this._outfitPropId = '';
  }

  /**
   * Calibrate head, upperChest (`back`), and neck orientation (+Z ALWAYS forward)
   * plus both with-hat and hatless heights on any VRM 0.x or VRM 1.0 model.
   */
  calibrateForVRM(vrm) {
    this.resetCalibration();
    if (!vrm?.humanoid) return;
    vrm.scene.updateMatrixWorld(true);
    const headNode = vrm.humanoid.getNormalizedBoneNode('head');
    if (!headNode) return;

    headNode.getWorldPosition(_headWorldPos);
    headNode.getWorldQuaternion(_headWorldQuat);

    // Crucial VRM 0.x fix: VRM0 normalized bones have +Z pointing backward (-Z world)!
    _localVec.copy(_zAxis).applyQuaternion(_headWorldQuat);
    if (_localVec.z < 0) {
      this.calib.basisCorr.setFromAxisAngle(_upAxis, Math.PI);
    } else {
      this.calib.basisCorr.identity();
    }

    // Calibrate upperChest/chest forward axis for `back` wings
    const backBone =
      vrm.humanoid.getNormalizedBoneNode('upperChest') ||
      vrm.humanoid.getNormalizedBoneNode('chest') ||
      vrm.humanoid.getNormalizedBoneNode('spine');
    if (backBone) {
      backBone.getWorldQuaternion(_backWorldQuat);
      _localVec.copy(_zAxis).applyQuaternion(_backWorldQuat);
      if (_localVec.z < 0) {
        this.calib.backBasisCorr.setFromAxisAngle(_upAxis, Math.PI);
      } else {
        this.calib.backBasisCorr.identity();
      }
    }

    // Calibrate neck bone forward axis for `neck` accessories
    const neckBone = vrm.humanoid.getNormalizedBoneNode('neck') || backBone;
    if (neckBone) {
      neckBone.getWorldQuaternion(_neckWorldQuat);
      _localVec.copy(_zAxis).applyQuaternion(_neckWorldQuat);
      if (_localVec.z < 0) {
        this.calib.neckBasisCorr.setFromAxisAngle(_upAxis, Math.PI);
      } else {
        this.calib.neckBasisCorr.identity();
      }
    }
    this.calib.backScale = 1.0;
    this.calib.backOffset.set(0, 0.055, -0.075);
    this.calib.neckScale = 0.56;
    this.calib.neckOffset.set(0, -0.015, 0.01);

    _headFaceQuat.copy(_headWorldQuat).multiply(this.calib.basisCorr);
    const invHeadFace = _headFaceQuat.clone().invert();

    // Measure full top Y AND non-hat hair crown Y so hatless outfits drop accessories neatly!
    _boxTmp.setFromObject(vrm.scene);
    const fullTopAbove = Math.max(0.16, _boxTmp.max.y - _headWorldPos.y);

    let hatMinAbove = null;
    let hatMaxAbove = null;
    let nonHatMaxAbove = 0.21;
    let headMeshMaxAbove = 0.0;
    let headMeshWidth = 0.0;
    let headMeshFrontZ = 0.0;
    vrm.scene.traverse((obj) => {
      if (!obj.isMesh) return;
      const hb = new Box3().setFromObject(obj);
      if (hb.isEmpty()) return;
      const mn = hb.min.y - _headWorldPos.y;
      const mx = hb.max.y - _headWorldPos.y;
      const mName = String(obj.name || '');
      if (/hat|beret|cap|hood/i.test(mName)) {
        if (hatMinAbove === null || mn < hatMinAbove) hatMinAbove = mn;
        if (hatMaxAbove === null || mx > hatMaxAbove) hatMaxAbove = mx;
      } else if (/ahoge/i.test(mName)) {
        // Ahoge is excluded from scalp crown height (counted in fullTopAbove for halo clearance)
      } else {
        if (/head|face|hairdome/i.test(mName) && mx > headMeshMaxAbove) {
          headMeshMaxAbove = mx;
          const sz = hb.getSize(_sizeTmp);
          if (/head/i.test(mName) && sz.x > headMeshWidth) {
            headMeshWidth = sz.x;
            headMeshFrontZ = Math.max(headMeshFrontZ, hb.max.z - _headWorldPos.z);
          }
        }
        if (mx > nonHatMaxAbove && mx < 0.72) {
          nonHatMaxAbove = mx;
        }
      }
    });

    // Measure eye center & inter-eye distance
    const lEye = vrm.humanoid.getNormalizedBoneNode('leftEye');
    const rEye = vrm.humanoid.getNormalizedBoneNode('rightEye');
    let rawEyeLocalY = 0.062;
    let rawEyeLocalZ = 0.0;
    let ipd = 0.0;
    if (lEye && rEye) {
      lEye.getWorldPosition(_eyeLPos);
      rEye.getWorldPosition(_eyeRPos);
      _eyeMid.copy(_eyeLPos).add(_eyeRPos).multiplyScalar(0.5);
      _localVec.copy(_eyeMid).sub(_headWorldPos).applyQuaternion(invHeadFace);
      rawEyeLocalY = _localVec.y;
      rawEyeLocalZ = _localVec.z;
      ipd = _eyeLPos.distanceTo(_eyeRPos);
    }

    // Chibi / big-head VRM branch (e.g. 2.4-head Chibi where scaled head crown extends > 0.34m above head bone).
    // Standard 4.5-6.5 head VRMs stay 100% on the untouched legacy branch below!
    const isBigHeadChibi = headMeshMaxAbove > 0.34 || (headMeshWidth > 0.36 && nonHatMaxAbove > 0.34);
    if (isBigHeadChibi) {
      const scalpTop = clamp(headMeshMaxAbove > 0.34 ? headMeshMaxAbove : nonHatMaxAbove, 0.36, 0.68);
      const widthScale = headMeshWidth > 0.20 ? headMeshWidth / 0.255 : scalpTop / 0.245;
      const headScale = clamp(widthScale, 1.45, 2.25);
      this.calib.headScale = headScale;
      // Convert world-space head offsets into root-local coordinates (root is scaled by headScale!)
      this.calib.eyeY = clamp(rawEyeLocalY / headScale, 0.055, 0.14);
      // Place eyewear lenses cleanly in front of big Chibi nose/cheeks with generous zero-clip clearance
      const faceFront = headMeshFrontZ > 0.14 ? headMeshFrontZ : Math.max(0.20, rawEyeLocalZ + 0.06);
      this.calib.eyeZ = clamp((faceFront - 0.102 * headScale + 0.068) / headScale, 0.02, 0.14);
      this.calib.hasHat = false;
      this.calib.noHatEarBandY = clamp((scalpTop - 0.135 * headScale) / headScale, 0.06, 0.18);
      this.calib.noHatCrownY = clamp((scalpTop - 0.015) / headScale, 0.18, 0.32);
      // Float aura/whale plushie cleanly ABOVE full top (including ahoge!)
      const auraTop = Math.max(fullTopAbove, scalpTop + 0.08);
      this.calib.noHatHaloY = clamp((auraTop + 0.055) / headScale, 0.26, 0.42);
      this.calib.earBandY = this.calib.noHatEarBandY;
      this.calib.crownY = this.calib.noHatCrownY;
      this.calib.haloY = this.calib.noHatHaloY;
      return;
    }

    let eyeY = clamp(rawEyeLocalY, 0.035, 0.11);
    let headScale = 1.02;
    if (ipd > 0.015 && ipd < 0.18) {
      headScale = clamp(ipd / 0.038, 0.86, 1.24);
    }

    this.calib.headScale = headScale;
    this.calib.eyeY = eyeY;
    this.calib.eyeZ = 0.004;

    // Store hatless baseline heights (used by standard VRM models AND hatless outfits like casual_tea)
    const hairTop = hatMaxAbove !== null ? clamp(nonHatMaxAbove, 0.19, 0.26) : fullTopAbove;
    this.calib.noHatEarBandY = clamp(hairTop - 0.146, 0.058, 0.132);
    this.calib.noHatCrownY = clamp(hairTop - 0.028, 0.175, 0.255);
    this.calib.noHatHaloY = clamp(hairTop + 0.062, 0.260, 0.350);

    if (hatMaxAbove !== null && hatMaxAbove > 0.28) {
      this.calib.hasHat = true;
      this.calib.earBandY = clamp((hatMinAbove ?? 0.16) - 0.02, 0.09, 0.18);
      this.calib.crownY = clamp(hatMaxAbove - 0.05, 0.24, 0.36);
      this.calib.haloY = clamp(hatMaxAbove + 0.055, 0.34, 0.46);
    } else {
      this.calib.hasHat = false;
      this.calib.earBandY = this.calib.noHatEarBandY;
      this.calib.crownY = this.calib.noHatCrownY;
      this.calib.haloY = this.calib.noHatHaloY;
    }
  }

  /**
   * Calibrate exact head bone, neck/collar anchor, and back spine anchor for
   * GLB characters & 3D animals (such as Moli the furry tabby cat or auto-rigged CC0 pets).
   */
  calibrateForGLB(glbRoot, { isAnimal = false, fallbackHeadBone = null } = {}) {
    this.resetCalibration();
    this.calib.isAnimal = Boolean(isAnimal);
    if (!glbRoot) return;
    glbRoot.updateMatrixWorld(true);

    // 1. Discover real Head, Neck, and Back/Spine bones inside the GLB hierarchy
    let headBone = fallbackHeadBone || null;
    let neckBone = null;
    let backBone = null;
    glbRoot.traverse((obj) => {
      if (!(obj.isBone || obj.type === 'Bone')) return;
      const n = String(obj.name || '');
      if (!headBone && /^head$/i.test(n)) headBone = obj;
      if (!neckBone && /^neck$/i.test(n)) neckBone = obj;
      if (!backBone && /^(spine2|upperchest|chest)$/i.test(n)) backBone = obj;
    });
    glbRoot.traverse((obj) => {
      if (!(obj.isBone || obj.type === 'Bone')) return;
      const n = String(obj.name || '');
      if (!headBone && /head/i.test(n)) headBone = obj;
      if (!neckBone && /neck|spine2/i.test(n)) neckBone = obj;
      if (!backBone && /spine/i.test(n)) backBone = obj;
    });
    this.calib.glbHeadBone = headBone;
    this.calib.glbNeckBone = neckBone || headBone;
    this.calib.glbBackBone = backBone || neckBone || headBone;

    _boxTmp.setFromObject(glbRoot);
    _boxTmp.getSize(_sizeTmp);
    _boxTmp.getCenter(_centerTmp);
    glbRoot.getWorldQuaternion(_rootWorldQuat);

    // Calibrate neck anchor against collar mesh (e.g. Moli_Collar) when present!
    if (this.calib.glbNeckBone) {
      this.calib.glbNeckBone.getWorldPosition(_neckWorldPos);
      this.calib.glbNeckBone.getWorldQuaternion(_neckWorldQuat);
      this.calib.neckBasisCorr.copy(_neckWorldQuat).invert().multiply(_rootWorldQuat);

      let collarMesh = null;
      glbRoot.traverse((obj) => {
        if (!collarMesh && obj.isMesh && /collar/i.test(String(obj.name || ''))) {
          collarMesh = obj;
        }
      });
      if (collarMesh) {
        const cb = new Box3().setFromObject(collarMesh);
        if (!cb.isEmpty()) {
          const cCenter = new Vector3();
          const cSize = new Vector3();
          cb.getCenter(cCenter);
          cb.getSize(cSize);
          // Convert world-space delta from Neck bone to Collar center into face-forward neck space
          _neckFaceQuat.copy(_neckWorldQuat).multiply(this.calib.neckBasisCorr);
          const invNeckFace = _neckFaceQuat.clone().invert();
          this.calib.neckOffset.copy(cCenter).sub(_neckWorldPos).applyQuaternion(invNeckFace);
          // Match collar diagonal angle down onto cat chest (~32 deg forward tilt) & snug collar width!
          this.calib.neckOffset.y -= 0.018;
          this.calib.neckOffset.z -= 0.016;
          this.calib.neckTiltX = 0.56;
          const collarW = Math.max(0.14, cSize.x);
          this.calib.neckScale = clamp((collarW / 0.255) * 0.86, 0.52, 1.32);
        }
      } else {
        this.calib.neckScale = clamp(_sizeTmp.y / 1.45, 0.55, 1.25);
        this.calib.neckOffset.set(0, -0.02, 0.02);
        this.calib.neckTiltX = 0.32;
      }
    }

    if (this.calib.glbBackBone) {
      this.calib.glbBackBone.getWorldQuaternion(_backWorldQuat);
      this.calib.backBasisCorr.copy(_backWorldQuat).invert().multiply(_rootWorldQuat);
      this.calib.backScale = clamp(_sizeTmp.y / 1.45, 0.55, 1.15);
      this.calib.backOffset.set(0, 0.08, -0.06);
    }

    if (headBone) {
      headBone.getWorldPosition(_headWorldPos);
      headBone.getWorldQuaternion(_headWorldQuat);
      this.calib.basisCorr.copy(_headWorldQuat).invert().multiply(_rootWorldQuat);

      // Measure explicit eye meshes (e.g. Moli_Eye_L / Moli_Eye_R) for pinpoint eyewear & headwear!
      let eyeLObj = null;
      let eyeRObj = null;
      glbRoot.traverse((obj) => {
        const n = String(obj.name || '');
        if (!eyeLObj && /eye[_.-]?l$/i.test(n)) eyeLObj = obj;
        if (!eyeRObj && /eye[_.-]?r$/i.test(n)) eyeRObj = obj;
      });
      const topAbove = Math.max(0.14, _boxTmp.max.y - _headWorldPos.y);
      if (eyeLObj && eyeRObj) {
        const bL = new Box3().setFromObject(eyeLObj);
        const bR = new Box3().setFromObject(eyeRObj);
        if (!bL.isEmpty() && !bR.isEmpty()) {
          bL.getCenter(_eyeLPos);
          bR.getCenter(_eyeRPos);
          _eyeMid.copy(_eyeLPos).add(_eyeRPos).multiplyScalar(0.5);
          const ipd = _eyeLPos.distanceTo(_eyeRPos);
          const eyeDiffY = _eyeMid.y - _headWorldPos.y;
          const eyeDiffZ = _eyeMid.z - _headWorldPos.z;
          this.calib.headScale = clamp(ipd / 0.094, 0.82, 1.38);
          this.calib.eyeY = clamp(eyeDiffY - 0.044, -0.08, 0.18);
          this.calib.eyeZ = clamp(eyeDiffZ - 0.090 * this.calib.headScale + 0.022, -0.05, 0.22);
          this.calib.earBandY = clamp(eyeDiffY + 0.015, 0.0, 0.14);
          this.calib.crownY = clamp(eyeDiffY + 0.084, 0.06, 0.20);
          this.calib.haloY = clamp(topAbove + 0.022, 0.18, 0.34);
          this.calib.noHatEarBandY = this.calib.earBandY;
          this.calib.noHatCrownY = this.calib.crownY;
          this.calib.noHatHaloY = this.calib.haloY;
          return;
        }
      }

      const sc = clamp(_sizeTmp.y / 1.40, 0.72, 1.35);
      this.calib.headScale = sc;
      this.calib.eyeY = 0.04 * sc;
      this.calib.eyeZ = 0.02 * sc;
      this.calib.earBandY = clamp(topAbove - 0.13 * sc, 0.04, 0.15);
      this.calib.crownY = clamp(topAbove - 0.02, 0.14, 0.26);
      this.calib.haloY = clamp(topAbove + 0.07, 0.24, 0.38);
      this.calib.noHatEarBandY = this.calib.earBandY;
      this.calib.noHatCrownY = this.calib.crownY;
      this.calib.noHatHaloY = this.calib.haloY;
    } else {
      const sc = clamp(_sizeTmp.y / 1.45, 0.75, 1.25);
      this.calib.headScale = sc;
      this.calib.eyeY = 0.0;
      this.calib.eyeZ = 0.0;
      this.calib.earBandY = 0.06 * sc;
      this.calib.crownY = 0.16 * sc;
      this.calib.haloY = 0.26 * sc;
      this.calib.noHatEarBandY = this.calib.earBandY;
      this.calib.noHatCrownY = this.calib.crownY;
      this.calib.noHatHaloY = this.calib.haloY;
    }
  }

  _ensureLoaded(key) {
    const entry = this._items[key];
    if (!entry || entry.loading || entry.hasRealGlb) return;
    const url = this.assetUrls[key];
    if (this.loader && url) {
      entry.loading = true;
      const gen = this._loadGen;
      this.loader.load(
        url,
        (gltf) => {
          entry.loading = false;
          if (gen !== this._loadGen || !gltf?.scene) return;
          while (entry.inner.children.length > 0) {
            const c = entry.inner.children[0];
            entry.inner.remove(c);
            disposeGroup(c);
          }
          const model = gltf.scene;
          model.traverse((obj) => {
            if (obj.isMesh) obj.frustumCulled = false;
          });
          this._indexSubNodes(key, model, entry.subNodes);
          entry.inner.add(model);
          entry.loaded = true;
          entry.hasRealGlb = true;
        },
        undefined,
        (err) => {
          entry.loading = false;
          console.warn(`Accessory GLB load failed (${key}):`, err);
          if (!entry.loaded) {
            this._mountFallbackMesh(key, entry);
          }
        }
      );
      return;
    }

    if (!entry.loaded) {
      this._mountFallbackMesh(key, entry);
    }
  }

  _indexSubNodes(key, model, subNodes) {
    subNodes.earPivots = [];
    subNodes.wingPivots = [];
    subNodes.neonMats = [];
    subNodes.orbitGroup = null;
    model.traverse((obj) => {
      const n = String(obj.name || '');
      if (/^CatEarPivot_/i.test(n)) {
        const side = /_L$/i.test(n) ? 1 : -1;
        subNodes.earPivots.push({
          node: obj,
          side,
          baseRotZ: obj.rotation.z,
          baseRotX: obj.rotation.x,
        });
      }
      if (/^WingPivot_/i.test(n)) {
        const side = /_L$/i.test(n) ? 1 : -1;
        subNodes.wingPivots.push({
          node: obj,
          side,
          baseRotY: obj.rotation.y,
          baseRotZ: obj.rotation.z,
        });
      }
      if (/NeonTrim/i.test(n) && obj.isMesh && obj.material) {
        subNodes.neonMats.push(obj.material);
      }
      if (/HaloOrbitGroup/i.test(n)) {
        subNodes.orbitGroup = obj;
      }
    });
  }

  _mountFallbackMesh(key, entry) {
    const g = new Group();
    if (key === 'cat_ears') {
      const band = new Mesh(
        new TorusGeometry(0.11, 0.009, 8, 24, Math.PI),
        new MeshStandardMaterial({ color: 0x2a2438, roughness: 0.5 })
      );
      g.add(band);
      for (const s of [-1, 1]) {
        const ear = new Mesh(
          new ConeGeometry(0.04, 0.09, 4),
          new MeshStandardMaterial({ color: 0x241f31, roughness: 0.6 })
        );
        ear.position.set(s * 0.072, 0.145, 0);
        ear.rotation.z = -s * 0.25;
        g.add(ear);
      }
    } else if (key === 'sunglasses' || entry.slot === 'eyewear') {
      const mat = new MeshStandardMaterial({ color: 0x161a28, roughness: 0.15, metalness: 0.7 });
      for (const s of [-1, 1]) {
        const lens = new Mesh(new CylinderGeometry(0.028, 0.028, 0.008, 12), mat);
        lens.rotation.x = Math.PI * 0.5;
        lens.position.set(s * 0.044, 0, 0.106);
        g.add(lens);
      }
    } else if (key === 'crown') {
      const gold = new MeshStandardMaterial({ color: 0xffcf56, roughness: 0.2, metalness: 0.85 });
      const base = new Mesh(new CylinderGeometry(0.068, 0.056, 0.05, 16, 1, true), gold);
      base.position.y = 0.028;
      g.add(base);
    } else if (key === 'star_halo' || entry.slot === 'aura') {
      const ring = new Mesh(
        new TorusGeometry(0.12, 0.008, 10, 32),
        new MeshBasicMaterial({ color: 0xffe482 })
      );
      ring.rotation.x = Math.PI * 0.5;
      g.add(ring);
    } else {
      const gem = new Mesh(
        new OctahedronGeometry(0.04, 0),
        new MeshStandardMaterial({ color: 0xd9a8ff, roughness: 0.25, metalness: 0.5 })
      );
      g.add(gem);
    }
    entry.inner.add(g);
    entry.loaded = true;
  }

  _triggerVfx(yOffset) {
    this._vfxTimer = 0.0;
    this._vfxY = yOffset;
    this._vfxGroup.visible = true;
  }

  _activeHatMetrics() {
    const useHat = this.calib.hasHat && !this.calib.hatHidden;
    return {
      earBandY: useHat ? this.calib.earBandY : this.calib.noHatEarBandY,
      crownY: useHat ? this.calib.crownY : this.calib.noHatCrownY,
      haloY: useHat ? this.calib.haloY : this.calib.noHatHaloY,
      useHat,
    };
  }

  _computeItemTransform(key, entry) {
    const hm = this._activeHatMetrics();
    const ox = entry.offset?.[0] || 0;
    const oy = entry.offset?.[1] || 0;
    const oz = entry.offset?.[2] || 0;
    const sc = entry.scale || 1.0;

    if (entry.slot === 'back') {
      return {
        x: this.calib.backOffset.x + ox,
        y: this.calib.backOffset.y + oy,
        z: this.calib.backOffset.z + oz,
        rotX: 0.04,
        rotY: 0,
        rotZ: 0,
        scale: sc,
      };
    }
    if (entry.slot === 'neck') {
      const isTux = key === 'tuxedo_bowtie';
      return {
        x: this.calib.neckOffset.x + ox,
        y: this.calib.neckOffset.y + (isTux ? 0.004 : 0) + oy,
        z: this.calib.neckOffset.z + (isTux ? 0.024 : 0) + oz,
        rotX: (this.calib.neckTiltX || 0) * (isTux ? 0.72 : 1.0),
        rotY: 0,
        rotZ: 0,
        scale: sc * (isTux ? 1.12 : 1.0),
      };
    }
    if (entry.slot === 'eyewear') {
      return {
        x: ox,
        y: this.calib.eyeY + oy,
        z: this.calib.eyeZ + oz,
        rotX: 0,
        rotY: 0,
        rotZ: 0,
        scale: sc,
      };
    }
    if (entry.slot === 'aura') {
      const auraLift = Number(this._activeAuraLift || 0);
      return {
        x: ox,
        y: hm.haloY + auraLift + oy,
        z: oz,
        rotX: -0.14,
        rotY: 0,
        rotZ: 0,
        scale: sc,
      };
    }

    // Headwear slot: tailored natural placement per sculpted model
    if (key === 'cat_ears') {
      return { x: ox, y: hm.earBandY + oy, z: oz, rotX: 0, rotY: 0, rotZ: 0, scale: sc };
    }
    if (key === 'cyber_headphones') {
      // Headband arch sits snugly over hair crown while earcups hug the ears!
      return {
        x: ox,
        y: (hm.useHat ? hm.earBandY : this.calib.eyeY + 0.015) + oy,
        z: 0.0 + oz,
        rotX: 0,
        rotY: 0,
        rotZ: 0,
        scale: 0.96 * sc,
      };
    }
    if (key === 'silver_butterfly') {
      // Perches visibly above the upper-right witch hat brim or hair temple with wings angled forward!
      return {
        x: 0.118 + ox,
        y: (hm.useHat ? hm.earBandY + 0.132 : hm.crownY - 0.008) + oy,
        z: (hm.useHat ? 0.092 : 0.058) + oz,
        rotX: 0.76,
        rotY: 0.24,
        rotZ: -0.26,
        scale: 1.32 * sc,
      };
    }
    if (key === 'tianyi_hairpin') {
      return {
        x: ox,
        y: hm.crownY + oy,
        z: oz,
        rotX: 0.12,
        rotY: 0.22,
        rotZ: -0.18,
        scale: sc,
      };
    }
    if (key === 'rice_bowl_hat') {
      return {
        x: ox,
        y: hm.crownY - 0.012 + oy,
        z: 0.008 + oz,
        rotX: 0.05,
        rotY: 0.14,
        rotZ: -0.06,
        scale: 1.06 * sc,
      };
    }
    if (key === 'lucky_cap') {
      return {
        x: ox,
        y: (this.calib.isAnimal ? hm.crownY - 0.032 : hm.crownY) + oy,
        z: (this.calib.isAnimal ? 0.012 : 0.0) + oz,
        rotX: -0.05,
        rotY: 0,
        rotZ: 0,
        scale: (this.calib.isAnimal ? 0.94 : 1.0) * sc,
      };
    }
    // Default headwear (crown & custom headwear)
    return {
      x: ox,
      y: hm.crownY + oy,
      z: oz,
      rotX: key === 'crown' ? 0.06 : 0,
      rotY: 0,
      rotZ: key === 'crown' ? -0.05 : 0,
      scale: sc,
    };
  }

  update(
    dt,
    anim,
    { vrm = null, glbHeadBone = null, anime25d = null, live2dActive = false, modelRoot = null } = {}
  ) {
    const requested = new Set(Array.isArray(anim?.affectionAccessories) ? anim.affectionAccessories : []);

    // Merge outfit-bundled 3D prop (e.g. Moli tuxedo bowtie) unless user equipped another item in that slot!
    if (this._outfitPropId && this._items[this._outfitPropId]) {
      const slotTakenByUser = [...requested].some(
        (id) => id !== this._outfitPropId && this._items[id]?.slot === this._outfitPropSlot
      );
      if (!slotTakenByUser) {
        requested.add(this._outfitPropId);
      }
    }

    const suppressed = anim?.mode === 'sleep' && requested.size === 0;
    const t = anim?.time || 0;
    const beat = clamp(anim?.musicBeat || 0, 0, 1);
    const pat = clamp(anim?.patIntensity || 0, 0, 1);

    // Dynamic vertical layering tier: when a tall headwear item (cat_ears, crown, rice_bowl_hat,
    // lucky_cap) is equipped simultaneously with an aura (star_halo, whale_plushie), smoothly
    // elevate Tier-3 aura cleanly ABOVE the Tier-2 headwear peak so they NEVER intersect!
    let activeTallHeadwear = false;
    for (const id of requested) {
      const it = this._items[id];
      if (it && it.slot === 'headwear') {
        activeTallHeadwear = true;
        break;
      }
    }
    const targetAuraLift = activeTallHeadwear ? (this.calib.headScale > 1.35 ? 0.095 : 0.072) : 0.0;
    this._activeAuraLift = damp(Number(this._activeAuraLift || 0), targetAuraLift, 10.0, dt);

    let anyHeadVisible = false;
    let anyBackVisible = false;
    let anyNeckVisible = false;

    for (const [key, entry] of Object.entries(this._items)) {
      const want = !suppressed && requested.has(key);
      if (want) {
        this._ensureLoaded(key);
        if (!this._prevRequested.has(key)) {
          entry.equipTimer = 0.0;
          if (entry.slot !== 'back' && entry.slot !== 'neck') {
            const tf = this._computeItemTransform(key, entry);
            this._triggerVfx(tf.y);
          }
        }
      }

      entry.alpha = damp(entry.alpha, want ? 1.0 : 0.0, want ? 11.0 : 14.0, dt);
      if (entry.alpha < 0.02) {
        entry.mount.visible = false;
        entry.equipTimer = -1;
        continue;
      }

      entry.mount.visible = true;
      if (entry.slot === 'back') anyBackVisible = true;
      else if (entry.slot === 'neck') anyNeckVisible = true;
      else anyHeadVisible = true;

      let flyY = 0;
      let flyZ = 0;
      let flySpin = 0;
      let popScale = entry.alpha;
      if (entry.equipTimer >= 0) {
        entry.equipTimer += dt / 0.88;
        if (entry.equipTimer >= 1.0) {
          entry.equipTimer = -1;
        } else {
          const p = clamp((entry.equipTimer - 0.10) / 0.90, 0, 1);
          const settled = easeOutBack(p);
          const rem = 1.0 - EASE.outCubic(p);
          popScale = clamp(settled, 0.05, 1.18);
          if (entry.slot === 'eyewear') {
            flyZ = rem * 0.13;
            flyY = rem * 0.02;
          } else if (entry.slot === 'aura') {
            flyY = rem * 0.22;
            flySpin = rem * Math.PI * 1.5;
          } else if (entry.slot === 'back') {
            flyZ = -rem * 0.18;
          } else if (entry.slot === 'neck') {
            flyY = -rem * 0.08;
            flyZ = rem * 0.08;
          } else {
            flyY = rem * 0.15;
          }
        }
      }

      const tf = this._computeItemTransform(key, entry);
      const floatY = entry.slot === 'aura' ? Math.sin(t * 2.4) * 0.012 : 0;
      entry.mount.position.set(tf.x, tf.y + floatY + flyY, tf.z + flyZ);
      entry.mount.scale.setScalar(popScale * tf.scale);
      entry.inner.rotation.set(
        tf.rotX,
        tf.rotY + flySpin,
        tf.rotZ + (entry.slot === 'aura' ? Math.sin(t * 1.4) * 0.04 : 0)
      );

      // Animate sculpted Blender sub-nodes!
      if (entry.subNodes.earPivots?.length) {
        const twitch = Math.pow(Math.max(0, Math.sin(t * 2.1)), 12) * 0.13;
        const patWiggle = pat * Math.sin(t * 14.0) * 0.15;
        const musicBob = beat * 0.11;
        for (const ep of entry.subNodes.earPivots) {
          ep.node.rotation.z = ep.baseRotZ - ep.side * (twitch + musicBob) + patWiggle * ep.side;
        }
      }
      if (entry.subNodes.wingPivots?.length) {
        const isButterfly = key === 'silver_butterfly';
        const freq = isButterfly ? 6.2 + beat * 3.5 : 2.3 + beat * 2.2 + pat * 1.6;
        const amp = isButterfly ? 0.34 + pat * 0.22 : 0.20 + beat * 0.14 + pat * 0.12;
        const flap = Math.sin(t * freq) * amp;
        for (const wp of entry.subNodes.wingPivots) {
          if (isButterfly) {
            wp.node.rotation.z = wp.baseRotZ + wp.side * (0.14 + flap);
          } else {
            wp.node.rotation.y = wp.baseRotY + wp.side * flap;
          }
        }
      }
      if (entry.subNodes.neonMats?.length) {
        for (const mat of entry.subNodes.neonMats) {
          if (mat.emissive) {
            if (anim?.musicActive) {
              const hue = (0.52 + Math.sin(t * 2.2) * 0.26 + beat * 0.1) % 1.0;
              mat.emissive.setHSL(hue, 0.95, 0.58 + beat * 0.2);
              mat.emissiveIntensity = 1.4 + beat * 1.6;
            } else {
              mat.emissiveIntensity = 1.15 + Math.sin(t * 1.8) * 0.25;
            }
          }
        }
      }
      if (entry.subNodes.orbitGroup) {
        const spinRate = entry.equipTimer >= 0 ? 3.2 : 1.05;
        entry.subNodes.orbitGroup.rotation.y += dt * spinRate;
      }
    }

    this._prevRequested.clear();
    for (const k of requested) this._prevRequested.add(k);

    // Update magical golden dress-up sparkle ring burst
    if (this._vfxTimer >= 0) {
      this._vfxTimer += dt / 0.85;
      if (this._vfxTimer >= 1.0) {
        this._vfxTimer = -1;
        this._vfxGroup.visible = false;
      } else {
        anyHeadVisible = true;
        this._vfxGroup.visible = true;
        const u = this._vfxTimer;
        const ringScale = 0.65 + EASE.outCubic(u) * 1.15;
        const fade = Math.sin(u * Math.PI);
        this._vfxGroup.position.set(0, this._vfxY + u * 0.05, 0);
        this._vfxRing.scale.setScalar(ringScale);
        this._vfxRingMat.opacity = fade * 0.88;
        for (let i = 0; i < this._vfxSparks.length; i++) {
          const sp = this._vfxSparks[i];
          const a = sp.angle + u * 1.8;
          const r = 0.13 + EASE.outCubic(u) * 0.14;
          sp.mesh.position.set(
            Math.cos(a) * r,
            Math.sin(u * Math.PI) * 0.06 + (i % 2 ? 0.02 : -0.02),
            Math.sin(a) * r
          );
          sp.mesh.rotation.y = a * 2;
          sp.mesh.scale.setScalar(0.5 + fade * 0.9);
          sp.mat.opacity = fade * 0.95;
        }
      }
    }

    // 1. Position HEAD root
    this.root.visible = anyHeadVisible;
    if (anyHeadVisible) {
      const headNode = vrm?.humanoid?.getNormalizedBoneNode?.('head');
      const activeGlbHead = this.calib.glbHeadBone || glbHeadBone;
      if (headNode) {
        headNode.getWorldPosition(_headWorldPos);
        headNode.getWorldQuaternion(_headWorldQuat);
        _headFaceQuat.copy(_headWorldQuat).multiply(this.calib.basisCorr);
        this.root.position.copy(_headWorldPos);
        this.root.quaternion.copy(_headFaceQuat);
        this.root.scale.setScalar(this.calib.headScale);
      } else if (activeGlbHead) {
        activeGlbHead.getWorldPosition(_headWorldPos);
        activeGlbHead.getWorldQuaternion(_headWorldQuat);
        _headFaceQuat.copy(_headWorldQuat).multiply(this.calib.basisCorr);
        this.root.position.copy(_headWorldPos);
        this.root.quaternion.copy(_headFaceQuat);
        this.root.scale.setScalar(this.calib.headScale);
      } else if (live2dActive) {
        const lookX = clamp(anim?.lookX || 0, -1, 1);
        const lookY = clamp(anim?.lookY || 0, -1, 1);
        this.root.position.set(
          lookX * 0.045 + Math.sin(t * 1.6) * 0.012,
          1.12 + lookY * 0.025 + Math.sin(t * 2.1) * 0.010,
          0.16
        );
        this.root.rotation.set(-lookY * 0.12, lookX * 0.22, anim?.bodyTiltZ || 0);
        this.root.scale.setScalar(1.12);
      } else if (anime25d && modelRoot) {
        modelRoot.getWorldPosition(_rootWorldPos);
        this.root.position.set(
          _rootWorldPos.x + Math.sin(t * 2.0) * 0.015 + (anim?.lookX || 0) * 0.025,
          _rootWorldPos.y + 1.12,
          _rootWorldPos.z + 0.14
        );
        this.root.rotation.set(0, (anim?.lookX || 0) * 0.18, anim?.bodyTiltZ || 0);
        this.root.scale.setScalar(1.10);
      } else if (modelRoot) {
        modelRoot.getWorldPosition(_rootWorldPos);
        this.root.position.set(_rootWorldPos.x, _rootWorldPos.y + 1.10, _rootWorldPos.z + 0.04);
        this.root.rotation.set(0, anim?.facingYaw || 0, 0);
        this.root.scale.setScalar(this.calib.headScale);
      }
    }

    // 2. Position BACK root (wings on upperChest / chest)
    this.backRoot.visible = anyBackVisible;
    if (anyBackVisible) {
      const backNode =
        vrm?.humanoid?.getNormalizedBoneNode?.('upperChest') ||
        vrm?.humanoid?.getNormalizedBoneNode?.('chest') ||
        vrm?.humanoid?.getNormalizedBoneNode?.('spine') ||
        this.calib.glbBackBone;
      if (backNode) {
        backNode.getWorldPosition(_backWorldPos);
        backNode.getWorldQuaternion(_backWorldQuat);
        _backFaceQuat.copy(_backWorldQuat).multiply(this.calib.backBasisCorr);
        this.backRoot.position.copy(_backWorldPos);
        this.backRoot.quaternion.copy(_backFaceQuat);
        this.backRoot.scale.setScalar(this.calib.backScale);
      } else if (modelRoot) {
        modelRoot.getWorldPosition(_rootWorldPos);
        this.backRoot.position.set(_rootWorldPos.x, _rootWorldPos.y + 0.96, _rootWorldPos.z - 0.08);
        this.backRoot.rotation.set(0, anim?.facingYaw || 0, anim?.bodyTiltZ || 0);
        this.backRoot.scale.setScalar(0.95);
      }
    }

    // 3. Position NECK root (scarf & tuxedo bowtie on GLB Neck/collar or VRM neck)
    this.neckRoot.visible = anyNeckVisible;
    if (anyNeckVisible) {
      const neckNode =
        vrm?.humanoid?.getNormalizedBoneNode?.('neck') ||
        this.calib.glbNeckBone ||
        glbHeadBone;
      if (neckNode) {
        neckNode.getWorldPosition(_neckWorldPos);
        neckNode.getWorldQuaternion(_neckWorldQuat);
        _neckFaceQuat.copy(_neckWorldQuat).multiply(this.calib.neckBasisCorr);
        this.neckRoot.position.copy(_neckWorldPos);
        this.neckRoot.quaternion.copy(_neckFaceQuat);
        this.neckRoot.scale.setScalar(this.calib.neckScale);
      } else if (modelRoot) {
        modelRoot.getWorldPosition(_rootWorldPos);
        this.neckRoot.position.set(_rootWorldPos.x, _rootWorldPos.y + 0.85, _rootWorldPos.z + 0.04);
        this.neckRoot.rotation.set(0, anim?.facingYaw || 0, 0);
        this.neckRoot.scale.setScalar(this.calib.neckScale);
      }
    }
  }

  dispose() {
    this._loadGen++;
    if (this.scene) {
      if (this.root) this.scene.remove(this.root);
      if (this.backRoot) this.scene.remove(this.backRoot);
      if (this.neckRoot) this.scene.remove(this.neckRoot);
    }
    for (const entry of Object.values(this._items)) {
      disposeGroup(entry.mount);
    }
    disposeGroup(this._vfxGroup);
    this._vfxSparks = [];
  }
}
