"""Offline visual big-data subject & fine-grained breed/species classifier.

Uses OpenCV's built-in ``cv2.dnn`` with an Apache-2.0 ImageNet-1K MobileNetV2
ONNX model (~13 MB, trained on 1.28M images) for ~8 ms offline CPU inference
with zero PyTorch / onnxruntime dependency.

Detects BOTH the broad species (``kind``) AND the fine-grained breed/subtype
(``subtype``) so every animal gets its own distinct 3D anatomy — not just a
recolor of one shared shape:
- ``cat``     -> ``tabby`` | ``persian`` | ``siamese`` | ``egyptian``
- ``dog``     -> ``shiba`` | ``husky`` | ``corgi`` | ``fluffy_dog`` | ``floppy_dog``
- ``fox``     -> ``red_fox`` | ``arctic_fox`` | ``fennec``
- ``bird``    -> ``parrot`` | ``duck`` | ``owl`` | ``chick`` | ``songbird``
- ``rabbit``  -> ``rabbit`` | ``hare`` | ``angora`` | ``hamster``
- ``bear``    -> ``brown_bear`` | ``polar_bear`` | ``red_panda``
- ``panda``   -> ``giant_panda``
- ``penguin`` -> ``king_penguin``
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
from PyQt6.QtGui import QImage

from . import paths
from .vision import qimage_to_rgba_numpy

log = logging.getLogger(__name__)

SubjectKind = Literal["human", "cat", "dog", "fox", "penguin", "rabbit", "panda", "bear", "bird", "animal"]

MODEL_PATH = paths.ASSETS_DIR / "models" / "mobilenetv2-12.onnx"
LABELS_PATH = paths.ASSETS_DIR / "models" / "imagenet1k_labels.json"
_IMAGENET_LABELS_CACHE: list[str] | None = None


def _get_imagenet_labels() -> list[str]:
    global _IMAGENET_LABELS_CACHE
    if _IMAGENET_LABELS_CACHE is not None:
        return _IMAGENET_LABELS_CACHE
    if LABELS_PATH.is_file():
        try:
            data = json.loads(LABELS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list) and len(data) == 1000:
                _IMAGENET_LABELS_CACHE = [str(x) for x in data]
                return _IMAGENET_LABELS_CACHE
        except Exception:
            log.debug("Failed reading imagenet1k_labels.json", exc_info=True)
    _IMAGENET_LABELS_CACHE = []
    return _IMAGENET_LABELS_CACHE

# ImageNet-1K class ID ranges for broad species
_CLASS_RANGES: dict[SubjectKind, tuple[range, ...]] = {
    "dog": (range(151, 277),),
    "fox": (range(277, 281),),
    "cat": (range(281, 294),),
    "penguin": (range(145, 146),),
    "rabbit": (range(330, 339),),
    "panda": (range(388, 389),),
    "bear": (range(294, 298), range(387, 388)),
    "bird": (range(7, 25), range(80, 101), range(127, 145), range(146, 147)),
}

# Fine-grained ImageNet-1K subtype buckets within each broad species
_SUBTYPE_IDS: dict[SubjectKind, tuple[tuple[str, frozenset[int]], ...]] = {
    "dog": (
        ("corgi", frozenset({263, 264})),
        ("husky", frozenset({248, 249, 250, 269, 270, 271, 272})),
        (
            "fluffy_dog",
            frozenset({153, 154, 155, 200, 204, 257, 258, 259, 260, 265, 266, 267}),
        ),
        (
            "floppy_dog",
            frozenset({161, 162, 163, 164, 165, 166, 167, 207, 208, 215, 216, 217, 218, 219, 220, 221, 222}),
        ),
    ),
    "cat": (
        ("persian", frozenset({283})),
        ("siamese", frozenset({284})),
        ("egyptian", frozenset({285})),
    ),
    "fox": (
        ("arctic_fox", frozenset({279})),
        ("fennec", frozenset({278})),
    ),
    "bird": (
        ("parrot", frozenset({87, 88, 89, 90})),
        ("owl", frozenset({24})),
        ("duck", frozenset({97, 98, 99, 100})),
        ("chick", frozenset({7, 8})),
    ),
    "rabbit": (
        ("hamster", frozenset({333, 334, 335, 336, 337, 338})),
        ("angora", frozenset({332})),
        ("hare", frozenset({331})),
    ),
    "bear": (
        ("red_panda", frozenset({387})),
        ("polar_bear", frozenset({296})),
    ),
}

_DEFAULT_SUBTYPE: dict[SubjectKind, str] = {
    "human": "human",
    "cat": "tabby",
    "dog": "shiba",
    "fox": "red_fox",
    "penguin": "king_penguin",
    "rabbit": "rabbit",
    "panda": "giant_panda",
    "bear": "brown_bear",
    "bird": "songbird",
}

_IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)

_KIND_KEYWORDS: tuple[tuple[SubjectKind, str, tuple[str, ...]], ...] = (
    ("cat", "persian", ("persian", "波斯猫", "布偶", "ragdoll", "加菲")),
    ("cat", "siamese", ("siamese", "暹罗")),
    ("cat", "tabby", ("cat", "kitty", "kitten", "neko", "tabby", "猫", "喵", "狸花", "三花", "橘猫", "美短", "英短")),
    ("fox", "arctic_fox", ("arctic fox", "白狐", "雪狐")),
    ("fox", "red_fox", ("fox", "狐", "狐狸", "赤狐")),
    ("penguin", "king_penguin", ("penguin", "企鹅", "帝企鹅")),
    ("rabbit", "hamster", ("hamster", "guinea pig", "仓鼠", "豚鼠", "松鼠")),
    ("rabbit", "rabbit", ("rabbit", "bunny", "hare", "兔", "兔子", "垂耳兔")),
    ("panda", "giant_panda", ("panda", "大熊猫", "熊猫", "滚滚")),
    ("bear", "red_panda", ("red panda", "小熊猫")),
    ("bear", "polar_bear", ("polar bear", "北极熊", "白熊")),
    ("bear", "brown_bear", ("bear", "teddy", "熊", "棕熊", "泰迪熊")),
    ("bird", "parrot", ("parrot", "macaw", "cockatoo", "鹦鹉", "金刚鹦鹉")),
    ("bird", "owl", ("owl", "猫头鹰")),
    ("bird", "duck", ("duck", "goose", "swan", "鸭", "小鸭", "天鹅", "大鹅")),
    ("bird", "chick", ("chick", "rooster", "hen", "小鸡", "公鸡")),
    ("bird", "songbird", ("bird", "鸟", "小鸟", "麻雀", "画眉")),
    ("dog", "corgi", ("corgi", "柯基")),
    ("dog", "husky", ("husky", "malamute", "wolf", "哈士奇", "二哈", "阿拉斯加", "萨摩")),
    ("dog", "fluffy_dog", ("poodle", "bichon", "samoyed", "pomeranian", "泰迪", "比熊", "博美", "萨摩耶")),
    ("dog", "floppy_dog", ("golden", "retriever", "labrador", "beagle", "金毛", "拉布拉多", "比格")),
    ("dog", "shiba", ("dog", "shiba", "puppy", "狗", "犬", "柴", "修勾", "汪")),
)

_SUBTYPE_LABELS_ZH: dict[str, str] = {
    "human": "人物 / 二次元角色",
    "tabby": "萌猫",
    "persian": "蓬松长毛猫",
    "siamese": "暹罗重点色猫",
    "egyptian": "矫健短毛猫",
    "shiba": "柴犬 / 尖耳萌犬",
    "husky": "哈士奇 / 雪橇犬",
    "corgi": "短腿柯基犬",
    "fluffy_dog": "蓬松云朵萌犬",
    "floppy_dog": "垂耳温顺萌犬",
    "red_fox": "赤狐",
    "arctic_fox": "雪白北极狐",
    "fennec": "大耳耳廓狐",
    "king_penguin": "帝企鹅",
    "rabbit": "长耳萌兔",
    "hare": "矫健长耳兔",
    "angora": "蓬松安哥拉兔",
    "hamster": "圆滚滚仓鼠",
    "giant_panda": "国宝大熊猫",
    "red_panda": "环尾小熊猫",
    "polar_bear": "北极熊",
    "brown_bear": "憨萌棕熊",
    "parrot": "弯喙长尾鹦鹉",
    "owl": "圆脸猫头鹰",
    "duck": "扁嘴萌鸭",
    "chick": "冠羽小鸡",
    "songbird": "灵动小鸟",
}

_KIND_EMOJIS: dict[SubjectKind, str] = {
    "human": "🧍",
    "cat": "🐱",
    "dog": "🐶",
    "fox": "🦊",
    "penguin": "🐧",
    "rabbit": "🐰",
    "panda": "🐼",
    "bear": "🐻",
    "bird": "🐥",
    "animal": "🐾",
}

_NET_LOCK = threading.Lock()
_CACHED_NET: cv2.dnn.Net | None = None
_NET_LOAD_ATTEMPTED = False


@dataclass(frozen=True)
class SubjectClassification:
    """Result of offline human-vs-animal subject & fine-grained semantic classification."""

    kind: SubjectKind
    confidence: float
    dog_prob: float = 0.0
    cat_prob: float = 0.0
    breed_variant: str = ""
    source: str = "mobilenetv2"
    semantic_label: str = ""

    @property
    def subtype(self) -> str:
        return self.breed_variant or _DEFAULT_SUBTYPE.get(self.kind, self.kind)

    @property
    def label_zh(self) -> str:
        if self.kind == "animal" and self.semantic_label:
            return f"野生萌宠 ({self.semantic_label})"
        return _SUBTYPE_LABELS_ZH.get(self.subtype, _SUBTYPE_LABELS_ZH.get(self.kind, "人物 / 二次元角色"))

    @property
    def emoji(self) -> str:
        if self.subtype == "parrot":
            return "🦜"
        if self.subtype == "owl":
            return "🦉"
        if self.subtype == "duck":
            return "🦆"
        if self.subtype == "hamster":
            return "🐹"
        return _KIND_EMOJIS.get(self.kind, "🧍")

    @property
    def recommended_mode(self) -> str:
        if self.kind == "human":
            return "reconstruct_vrm"
        if self.kind == "animal":
            return "reconstruct_pet3d"
        return f"reconstruct_{self.kind}3d"


def infer_kind_and_subtype_from_text(*texts: str) -> tuple[SubjectKind, str] | None:
    """Return ``(kind, subtype)`` when explicit animal keywords appear in text."""

    joined = " ".join(str(t or "").lower() for t in texts)
    for kind, subtype, words in _KIND_KEYWORDS:
        if any(w in joined for w in words):
            return kind, subtype
    return None


def infer_kind_from_text(*texts: str) -> SubjectKind | None:
    """Return an animal kind when explicit animal keywords appear in text."""

    hit = infer_kind_and_subtype_from_text(*texts)
    return hit[0] if hit is not None else None


def _get_mobilenet_net() -> cv2.dnn.Net | None:
    global _CACHED_NET, _NET_LOAD_ATTEMPTED
    with _NET_LOCK:
        if _NET_LOAD_ATTEMPTED:
            return _CACHED_NET
        _NET_LOAD_ATTEMPTED = True
        if not MODEL_PATH.is_file():
            log.info("未找到离线图像分类模型 %s，将使用轻量级启发式识别。", MODEL_PATH)
            return None
        try:
            _CACHED_NET = cv2.dnn.readNetFromONNX(str(MODEL_PATH))
        except Exception:
            log.warning("加载 MobileNetV2 分类模型失败，将回退轻量级识别。", exc_info=True)
            _CACHED_NET = None
        return _CACHED_NET


def _load_rgba_array(source: QImage | Path | str | None) -> np.ndarray | None:
    if source is None:
        return None
    if isinstance(source, QImage):
        if source.isNull():
            return None
        return qimage_to_rgba_numpy(source)
    path = Path(source)
    if not path.is_file():
        return None
    try:
        raw = np.fromfile(str(path), dtype=np.uint8)
        bgr = cv2.imdecode(raw, cv2.IMREAD_UNCHANGED)
        if bgr is None or bgr.size == 0:
            return None
        if bgr.ndim == 2:
            rgb = cv2.cvtColor(bgr, cv2.COLOR_GRAY2RGB)
            alpha = np.full((rgb.shape[0], rgb.shape[1], 1), 255, dtype=np.uint8)
            return np.concatenate([rgb, alpha], axis=2)
        if bgr.shape[2] == 4:
            return cv2.cvtColor(bgr, cv2.COLOR_BGRA2RGBA)
        rgb = cv2.cvtColor(bgr[:, :, :3], cv2.COLOR_BGR2RGB)
        alpha = np.full((rgb.shape[0], rgb.shape[1], 1), 255, dtype=np.uint8)
        return np.concatenate([rgb, alpha], axis=2)
    except Exception:
        log.debug("读取待分类图片失败: %s", path, exc_info=True)
        return None


def _prepare_imagenet_blob(rgba: np.ndarray) -> np.ndarray:
    """Composite transparent cutouts on neutral backdrop & square-pad to 224x224."""

    alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
    rgb = rgba[:, :, :3].astype(np.float32) * alpha + 240.0 * (1.0 - alpha)

    fg = rgba[:, :, 3] > 24
    if int(np.count_nonzero(fg)) >= 64 and int(rgba[:, :, 3].min()) < 220:
        ys, xs = np.nonzero(fg)
        y0, y1 = int(ys.min()), int(ys.max()) + 1
        x0, x1 = int(xs.min()), int(xs.max()) + 1
        pad_y = max(4, int((y1 - y0) * 0.08))
        pad_x = max(4, int((x1 - x0) * 0.08))
        y0 = max(0, y0 - pad_y)
        x0 = max(0, x0 - pad_x)
        y1 = min(rgb.shape[0], y1 + pad_y)
        x1 = min(rgb.shape[1], x1 + pad_x)
        rgb = rgb[y0:y1, x0:x1]

    h, w = rgb.shape[:2]
    side = max(1, h, w)
    canvas = np.full((side, side, 3), 240.0, dtype=np.float32)
    cy = (side - h) // 2
    cx = (side - w) // 2
    canvas[cy : cy + h, cx : cx + w] = rgb

    resized = cv2.resize(canvas, (224, 224), interpolation=cv2.INTER_AREA) / 255.0
    norm = (resized - _IMAGENET_MEAN) / _IMAGENET_STD
    return np.ascontiguousarray(np.transpose(norm, (2, 0, 1))[None, :, :, :], dtype=np.float32)


def _pick_subtype(kind: SubjectKind, probs: np.ndarray, kind_prob: float) -> str:
    buckets = _SUBTYPE_IDS.get(kind)
    if not buckets:
        return _DEFAULT_SUBTYPE.get(kind, kind)
    best_sub = _DEFAULT_SUBTYPE.get(kind, kind)
    best_score = 0.0
    for sub_name, id_set in buckets:
        sc = float(sum(float(probs[i]) for i in id_set))
        if sc > best_score:
            best_score = sc
            best_sub = sub_name
    if best_score >= max(0.14, kind_prob * 0.36):
        return best_sub
    return _DEFAULT_SUBTYPE.get(kind, kind)


def _haar_fallback(rgba: np.ndarray) -> SubjectKind | None:
    try:
        cv2_data = getattr(cv2, "data", None)
        hc_root = getattr(cv2_data, "haarcascades", "") if cv2_data is not None else ""
        if not hc_root:
            return None
        hc_dir = Path(hc_root)
        h, w = rgba.shape[:2]
        scale = min(1.0, 320.0 / max(1, h, w))
        small = (
            cv2.resize(rgba[:, :, :3], (max(24, int(w * scale)), max(24, int(h * scale))), interpolation=cv2.INTER_AREA)
            if scale < 0.99
            else rgba[:, :, :3]
        )
        gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)

        cat_hits = 0
        for xml_name in ("haarcascade_frontalcatface_extended.xml", "haarcascade_frontalcatface.xml"):
            xml_p = hc_dir / xml_name
            if xml_p.is_file():
                clf = cv2.CascadeClassifier(str(xml_p))
                if not clf.empty():
                    cat_hits += len(clf.detectMultiScale(gray, scaleFactor=1.08, minNeighbors=3, minSize=(28, 28)))
        human_hits = 0
        h_xml = hc_dir / "haarcascade_frontalface_default.xml"
        if h_xml.is_file():
            hclf = cv2.CascadeClassifier(str(h_xml))
            if not hclf.empty():
                human_hits += len(hclf.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(28, 28)))
        if cat_hits > 0 and human_hits == 0:
            return "cat"
    except Exception:
        log.debug("Haar fallback classification error", exc_info=True)
    return None


def classify_subject(
    image: QImage | Path | str | None = None,
    *,
    source_path: str | Path | None = None,
    name: str = "",
) -> SubjectClassification:
    """Classify an uploaded photo into ``human`` or a fine-grained 3D animal subtype."""

    rgba = _load_rgba_array(image if image is not None else source_path)
    text_hit = infer_kind_and_subtype_from_text(
        Path(source_path).stem if source_path is not None else "",
        name,
    )

    if rgba is not None and rgba.shape[0] >= 16 and rgba.shape[1] >= 16:
        net = _get_mobilenet_net()
        if net is not None:
            try:
                blob = _prepare_imagenet_blob(rgba)
                with _NET_LOCK:
                    net.setInput(blob)
                    logits = np.asarray(net.forward(), dtype=np.float32).reshape(-1)
                shifted = logits - float(logits.max())
                ex = np.exp(shifted)
                probs = ex / max(1e-9, float(ex.sum()))

                labels_1k = _get_imagenet_labels()
                top_animal_idx = int(np.argmax(probs[:398]))
                top_animal_label = labels_1k[top_animal_idx] if top_animal_idx < len(labels_1k) else ""
                all_398_animal_p = float(probs[:398].sum())

                scores: dict[SubjectKind, float] = {}
                for kind, ranges in _CLASS_RANGES.items():
                    total = 0.0
                    for rng in ranges:
                        total += float(probs[rng.start : rng.stop].sum())
                    scores[kind] = total

                dog_p = scores["dog"]
                cat_p = scores["cat"]
                best_kind = max(scores, key=lambda k: scores[k])
                best_p = scores[best_kind]
                total_animal_p = sum(scores.values())

                if best_p >= 0.24 or total_animal_p >= 0.34:
                    variant = _pick_subtype(best_kind, probs, best_p)
                    best_kind_idx = top_animal_idx
                    best_kind_p = -1.0
                    for rng in _CLASS_RANGES.get(best_kind, ()):
                        seg = probs[rng.start : rng.stop]
                        if seg.size > 0:
                            local_i = int(np.argmax(seg))
                            if float(seg[local_i]) > best_kind_p:
                                best_kind_p = float(seg[local_i])
                                best_kind_idx = rng.start + local_i
                    best_kind_label = labels_1k[best_kind_idx] if best_kind_idx < len(labels_1k) else top_animal_label
                    return SubjectClassification(
                        best_kind,
                        min(0.999, max(best_p, total_animal_p)),
                        dog_p,
                        cat_p,
                        variant,
                        "mobilenetv2",
                        semantic_label=best_kind_label,
                    )

                # Any of the other ~200 ImageNet animal species (koala, tiger, deer, capybara, otter, elephant, turtle...)!
                if all_398_animal_p >= 0.45 and top_animal_label:
                    return SubjectClassification(
                        "animal",
                        min(0.999, all_398_animal_p),
                        dog_p,
                        cat_p,
                        top_animal_label.lower().replace(" ", "_"),
                        "mobilenetv2",
                        semantic_label=top_animal_label,
                    )

                if total_animal_p >= 0.10:
                    if text_hit is not None:
                        return SubjectClassification(
                            text_hit[0],
                            max(total_animal_p, 0.72),
                            dog_p,
                            cat_p,
                            text_hit[1],
                            "mobilenetv2+hint",
                        )
                    haar_kind = _haar_fallback(rgba)
                    if haar_kind is not None:
                        return SubjectClassification(
                            haar_kind,
                            0.75,
                            dog_p,
                            cat_p,
                            _DEFAULT_SUBTYPE[haar_kind],
                            "mobilenetv2+haar",
                        )

                return SubjectClassification(
                    "human",
                    max(0.55, 1.0 - total_animal_p),
                    dog_p,
                    cat_p,
                    "human",
                    "mobilenetv2",
                )
            except Exception:
                log.warning("MobileNetV2 推理失败，回退轻量识别。", exc_info=True)

        haar_kind = _haar_fallback(rgba)
        if haar_kind is not None:
            return SubjectClassification(haar_kind, 0.75, breed_variant=_DEFAULT_SUBTYPE[haar_kind], source="haar")

    if text_hit is not None:
        return SubjectClassification(text_hit[0], 0.80, breed_variant=text_hit[1], source="keyword")
    return SubjectClassification("human", 0.65, breed_variant="human", source="default")
