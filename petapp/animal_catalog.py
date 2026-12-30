"""Data-driven CC0 3D animal catalog & semantic matcher (zero species if/elif!).

Matches any ImageNet-1K animal semantic label (all 398 animal species!) against:
1. Locally bundled CC0 40-bone animated Quaternius templates (``assets/templates/*.glb``)
2. Locally bundled high-detail 20k-triangle PBR CC0 models (``assets/templates/cc0/*.glb``)
3. Full searchable index of 946 high-detail CC0 PBR animals
   (``assets/templates/cc0_animals_index.json``), downloaded on-demand over HTTPS
   and cached permanently under ``%APPDATA%\\Deskling\\cache\\cc0_animals\\``.

Adding support for hundreds of new animals requires ZERO new Python code — just
data entries in the JSON catalog or dropping a ``.glb`` into ``assets/templates/cc0/``.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import net, paths

log = logging.getLogger(__name__)

TEMPLATES_DIR = paths.ASSETS_DIR / "templates"
LOCAL_CC0_DIR = TEMPLATES_DIR / "cc0"
INDEX_FILE = TEMPLATES_DIR / "cc0_animals_index.json"
CACHE_DIR = paths.CACHE_DIR / "cc0_animals"

_STOP_WORDS = frozenset(
    {
        "the",
        "and",
        "with",
        "of",
        "in",
        "on",
        "a",
        "an",
        "common",
        "domestic",
        "wild",
        "little",
        "great",
        "giant",
        "american",
        "european",
        "african",
        "asian",
        "eastern",
        "western",
        "northern",
        "southern",
        "standing",
        "sitting",
        "walking",
        "cartoon",
        "stylized",
        "realistic",
        "low",
        "poly",
    }
)
_PENALTY_TOKENS = frozenset(
    {"statue", "skull", "skeleton", "plush", "toy", "mask", "hat", "head", "paw", "nest", "egg", "fossil", "cage", "house"}
)

# Native 40-bone 12-animation Quaternius CC0 templates (token sets -> filename)
_NATIVE_ANIMATED_TEMPLATES: tuple[tuple[str, frozenset[str], str], ...] = (
    ("shibainu.glb", frozenset({"shiba", "akita", "spitz", "chow", "dingo", "basenji", "inu"}), "quadruped"),
    ("husky.glb", frozenset({"husky", "malamute", "eskimo", "wolf", "samoyed"}), "quadruped"),
    ("fox.glb", frozenset({"fox", "vulpes", "fennec", "coyote", "jackal"}), "quadruped"),
)

# Synonym expansion for ImageNet labels -> natural CC0 catalog tokens
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "bird": ("bird", "macaw", "parrot"),
    "parrot": ("parrot", "macaw"),
    "macaw": ("macaw", "parrot"),
    "lorikeet": ("parrot", "macaw", "budgie"),
    "cockatoo": ("cockatoo", "parrot"),
    "drake": ("duck", "mallard"),
    "merganser": ("duck", "mallard"),
    "cock": ("rooster", "chicken", "hen"),
    "hare": ("rabbit", "hare"),
    "cottontail": ("rabbit",),
    "angora": ("rabbit",),
    "pembroke": ("corgi", "dog"),
    "cardigan": ("corgi", "dog"),
    "pomeranian": ("pomeranian", "dog"),
    "tabby": ("tabby", "cat"),
    "persian": ("persian", "cat"),
    "siamese": ("siamese", "cat"),
    "egyptian": ("cat",),
    "lesser": ("red", "panda"),
    "ice": ("polar", "bear"),
    "sloth": ("bear",),
    "penguin": ("penguin", "king", "emperor"),
    "hamster": ("hamster",),
    "guinea": ("guinea", "pig", "hamster"),
}

_INDEX_CACHE: list[dict[str, Any]] | None = None


@dataclass(frozen=True)
class ResolvedAnimalModel:
    """Resolved 3D animal template ready for rigging / customization."""

    path: Path
    slug: str
    name: str
    is_native_animated: bool
    is_biped: bool
    source: str  # "native_cc0" | "bundled_cc0" | "cached_cc0" | "downloaded_cc0"


def _tokenize(text: str) -> set[str]:
    raw = re.findall(r"[a-z0-9]+", str(text or "").lower())
    out: set[str] = set()
    for tok in raw:
        if len(tok) <= 1:
            continue
        out.add(tok)
        if tok.endswith("s") and len(tok) > 3:
            out.add(tok[:-1])
        for syn in _SYNONYMS.get(tok, ()):
            out.add(syn)
    return out


def _load_index() -> list[dict[str, Any]]:
    global _INDEX_CACHE
    if _INDEX_CACHE is not None:
        return _INDEX_CACHE
    if not INDEX_FILE.is_file():
        _INDEX_CACHE = []
        return _INDEX_CACHE
    try:
        data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        _INDEX_CACHE = data if isinstance(data, list) else []
    except Exception:
        log.warning("读取 CC0 动物索引失败：%s", INDEX_FILE, exc_info=True)
        _INDEX_CACHE = []
    return _INDEX_CACHE


def _score_entry(query_tokens: set[str], core_tokens: set[str], entry: dict[str, Any], prefer_local: bool) -> float:
    slug = str(entry.get("slug") or "").lower()
    name = str(entry.get("name") or "").lower()
    cat = str(entry.get("category") or "").lower()
    entry_tokens = set(re.findall(r"[a-z0-9]+", f"{slug} {name}"))
    if entry_tokens & _PENALTY_TOKENS:
        return -10.0

    # Whole-word overlap only (prevents "cat" matching "cattle" or "owl" matching "howler"!)
    core_overlap = len(core_tokens & entry_tokens)
    all_overlap = len(query_tokens & entry_tokens)
    if core_overlap == 0 and all_overlap == 0:
        return 0.0

    score = core_overlap * 4.5 + all_overlap * 1.6
    # Exact phrase bonus
    q_slug = "-".join(sorted(core_tokens))
    if slug == q_slug or all(t in entry_tokens for t in core_tokens) and core_tokens:
        score += 3.5
    # Slight preference for stylized / compact clean models and locally bundled models
    if prefer_local and (LOCAL_CC0_DIR / f"{slug}.glb").is_file():
        score += 1.4
    if (CACHE_DIR / f"{slug}.glb").is_file():
        score += 0.6
    # Prefer birds category when query mentions bird/parrot/owl/duck/penguin
    if cat == "birds" and (query_tokens & {"bird", "parrot", "macaw", "owl", "duck", "penguin", "chick", "eagle", "swan"}):
        score += 1.5
    if cat == "pets" and (query_tokens & {"cat", "dog", "rabbit", "hamster", "corgi", "kitten", "puppy"}):
        score += 1.2
    # Prefer high-detail sculpted models over low-poly variants
    if "low" in entry_tokens and "poly" in entry_tokens:
        score -= 1.2
    # Penalize overly noisy/unrelated extra tokens so exact animal wins over compound scenes
    extra = len(entry_tokens - query_tokens - _STOP_WORDS)
    score -= extra * 0.25
    return score


def _download_cc0_glb(entry: dict[str, Any], dest: Path) -> bool:
    url = str(entry.get("glbUrl") or "").strip()
    if not url:
        return False
    try:
        net.validate_url(url)
        req = urllib.request.Request(url, headers={"User-Agent": "Deskling/4.0"})
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = resp.read(25 * 1024 * 1024)
        if len(data) < 1024 or data[:4] != b"glTF":
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".glb.tmp")
        tmp.write_bytes(data)
        tmp.replace(dest)
        return True
    except Exception:
        log.warning("按需下载 CC0 3D 动物模型失败 (%s): %s", entry.get("slug"), url, exc_info=True)
        return False


def resolve_animal_model(
    semantic_label: str,
    *,
    kind: str = "",
    breed_variant: str = "",
    allow_download: bool = True,
) -> ResolvedAnimalModel | None:
    """Resolve the best high-detail CC0 3D ``.glb`` model for any animal query."""

    combined = f"{semantic_label} {breed_variant} {kind}".strip()
    query_tokens = _tokenize(combined)
    core_tokens = {t for t in _tokenize(f"{semantic_label} {breed_variant}") if t not in _STOP_WORDS}
    if not core_tokens:
        core_tokens = {t for t in query_tokens if t not in _STOP_WORDS}

    is_biped_hint = bool(
        kind in {"penguin", "bird"}
        or (query_tokens & {"penguin", "bird", "parrot", "macaw", "owl", "duck", "chick", "flamingo", "eagle", "cockatoo"})
    )

    # 1. Check natively animated 40-bone Quaternius CC0 templates first when exact breed matches
    for tpl_name, match_tokens, _posture in _NATIVE_ANIMATED_TEMPLATES:
        tpl_path = TEMPLATES_DIR / tpl_name
        if tpl_path.is_file() and (core_tokens & match_tokens):
            # Let Corgi/Golden/Poodle use their own high-detail Mint CC0 models instead of Shiba!
            if tpl_name == "shibainu.glb" and (core_tokens & {"corgi", "golden", "retriever", "poodle", "bulldog", "beagle", "pug", "dachshund"}):
                continue
            return ResolvedAnimalModel(
                path=tpl_path,
                slug=tpl_path.stem,
                name=tpl_path.stem,
                is_native_animated=True,
                is_biped=False,
                source="native_cc0",
            )

    # 2. Rank all 946 high-detail 20k-triangle CC0 models semantically!
    index = _load_index()
    scored: list[tuple[float, dict[str, Any]]] = []
    for entry in index:
        sc = _score_entry(query_tokens, core_tokens, entry, prefer_local=True)
        if sc > 0.5:
            scored.append((sc, entry))
    scored.sort(key=lambda pair: pair[0], reverse=True)

    for _sc, entry in scored[:5]:
        slug = str(entry["slug"])
        local_bundled = LOCAL_CC0_DIR / f"{slug}.glb"
        if local_bundled.is_file():
            return ResolvedAnimalModel(
                path=local_bundled,
                slug=slug,
                name=str(entry.get("name") or slug),
                is_native_animated=False,
                is_biped=is_biped_hint or str(entry.get("category") or "") == "birds",
                source="bundled_cc0",
            )
        cached = CACHE_DIR / f"{slug}.glb"
        if cached.is_file():
            return ResolvedAnimalModel(
                path=cached,
                slug=slug,
                name=str(entry.get("name") or slug),
                is_native_animated=False,
                is_biped=is_biped_hint or str(entry.get("category") or "") == "birds",
                source="cached_cc0",
            )
        if allow_download and _download_cc0_glb(entry, cached):
            return ResolvedAnimalModel(
                path=cached,
                slug=slug,
                name=str(entry.get("name") or slug),
                is_native_animated=False,
                is_biped=is_biped_hint or str(entry.get("category") or "") == "birds",
                source="downloaded_cc0",
            )

    # 3. Offline fallback: pick best locally bundled CC0 .glb by category similarity
    if LOCAL_CC0_DIR.is_dir():
        local_files = sorted(LOCAL_CC0_DIR.glob("*.glb"))
        if local_files:
            best_local = max(
                local_files,
                key=lambda p: (
                    len(query_tokens & _tokenize(p.stem))
                    + (2 if ("penguin" in query_tokens and "penguin" in p.stem) else 0)
                    + (1 if (is_biped_hint and "penguin" not in query_tokens and "macaw" in p.stem) else 0)
                ),
            )
            return ResolvedAnimalModel(
                path=best_local,
                slug=best_local.stem,
                name=best_local.stem,
                is_native_animated=False,
                is_biped=is_biped_hint or ("penguin" in best_local.stem or "macaw" in best_local.stem),
                source="bundled_cc0",
            )
    return None


# ---------------------------------------------------------------------------
# Online CC0 Model Store Catalog & Bilingual (Chinese <-> English) Search
# ---------------------------------------------------------------------------

_MINT_CATALOG_URL = "https://raw.githubusercontent.com/mintdotgg/free-3d-models/main/catalog.json"
_MINT_CHARS_CACHE: list[dict[str, str]] | None = None

_CATEGORY_ZH: dict[str, str] = {
    "pets": "🐾 萌宠",
    "wild-animals": "🦁 野生动物",
    "birds": "🦜 飞鸟/企鹅",
    "farm-animals": "🐑 农场动物",
    "sea-life": "🐬 海洋生物",
    "dinosaurs": "🦖 恐龙",
    "characters": "🎭 3D 角色",
}

_ZH_TO_EN_TERMS: dict[str, tuple[str, ...]] = {
    "猫": ("cat", "kitten", "tabby"),
    "橘猫": ("orange", "tabby", "cat"),
    "狸花": ("tabby", "cat"),
    "布偶": ("ragdoll", "cat"),
    "黑猫": ("black", "cat"),
    "白猫": ("white", "cat"),
    "狗": ("dog", "puppy"),
    "小狗": ("puppy", "dog"),
    "柴犬": ("shiba", "corgi", "dog"),
    "柯基": ("corgi", "dog"),
    "哈士奇": ("husky", "wolf", "dog"),
    "金毛": ("golden", "retriever", "dog"),
    "萨摩耶": ("samoyed", "dog"),
    "博美": ("pomeranian", "dog"),
    "泰迪": ("poodle", "dog"),
    "斗牛犬": ("bulldog", "pug"),
    "腊肠": ("dachshund", "dog"),
    "狐狸": ("fox",),
    "企鹅": ("penguin",),
    "帝企鹅": ("king", "emperor", "penguin"),
    "鹦鹉": ("macaw", "parrot", "cockatoo"),
    "猫头鹰": ("owl",),
    "鸭": ("duck", "mallard"),
    "鸭子": ("duck", "mallard"),
    "天鹅": ("swan",),
    "老鹰": ("eagle", "hawk", "falcon"),
    "鸡": ("chicken", "rooster", "chick", "hen"),
    "小鸡": ("chick", "chicken"),
    "鸟": ("bird", "macaw", "parrot", "owl", "robin"),
    "熊猫": ("panda",),
    "大熊猫": ("giant", "panda"),
    "小熊猫": ("red", "panda"),
    "熊": ("bear",),
    "棕熊": ("brown", "grizzly", "bear"),
    "北极熊": ("polar", "bear"),
    "兔": ("rabbit", "bunny", "hare"),
    "兔子": ("rabbit", "bunny", "hare"),
    "仓鼠": ("hamster",),
    "豚鼠": ("guinea", "pig"),
    "水豚": ("capybara",),
    "卡皮巴拉": ("capybara",),
    "考拉": ("koala",),
    "水獭": ("otter",),
    "老虎": ("tiger",),
    "狮子": ("lion",),
    "豹": ("leopard", "cheetah", "panther", "jaguar"),
    "狼": ("wolf",),
    "大象": ("elephant",),
    "长颈鹿": ("giraffe",),
    "斑马": ("zebra",),
    "猴": ("monkey", "chimp", "gorilla"),
    "海豚": ("dolphin",),
    "鲸": ("whale", "orca"),
    "鲨鱼": ("shark",),
    "海龟": ("turtle", "tortoise"),
    "乌龟": ("turtle", "tortoise"),
    "章鱼": ("octopus", "squid"),
    "水母": ("jellyfish",),
    "鱼": ("fish", "clownfish", "goldfish", "koi", "shark"),
    "海豹": ("seal", "sea-lion"),
    "恐龙": ("dinosaur", "rex", "triceratops", "stegosaurus", "velociraptor"),
    "霸王龙": ("tyrannosaurus", "t-rex", "rex"),
    "三角龙": ("triceratops",),
    "翼龙": ("pterodactyl", "pteranodon"),
    "龙": ("dragon", "dinosaur"),
    "独角兽": ("unicorn",),
    "鹿": ("deer", "fawn", "reindeer", "elk", "moose"),
    "羊": ("sheep", "lamb", "goat", "alpaca"),
    "羊驼": ("alpaca", "llama"),
    "猪": ("pig", "piglet", "boar"),
    "牛": ("cow", "bull", "calf", "cattle"),
    "马": ("horse", "pony", "foal"),
    "松鼠": ("squirrel", "chipmunk"),
    "刺猬": ("hedgehog",),
    "浣熊": ("raccoon",),
    "树懒": ("sloth",),
    "青蛙": ("frog", "toad"),
    "蛇": ("snake", "cobra", "python"),
    "蝴蝶": ("butterfly",),
    "蜜蜂": ("bee",),
    "少女": ("girl", "woman", "anime", "princess", "maid"),
    "女孩": ("girl", "woman"),
    "男孩": ("boy", "man"),
    "骑士": ("knight", "warrior", "paladin"),
    "机器人": ("robot", "mech", "android", "cyborg"),
    "巫师": ("wizard", "witch", "mage"),
    "魔女": ("witch", "mage"),
    "精灵": ("elf", "fairy"),
    "天使": ("angel",),
    "武士": ("samurai", "ninja"),
    "宇航员": ("astronaut",),
}


def expand_bilingual_query(query: str) -> list[str]:
    """Expand a Chinese or English search query into lowercase match terms."""

    raw = str(query or "").strip().lower()
    if not raw:
        return []
    terms: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        t = tok.strip().lower()
        if t and t not in seen:
            seen.add(t)
            terms.append(t)

    # Raw whitespace-separated tokens first
    for part in re.split(r"[\s,，/]+", raw):
        _add(part)

    # Bilingual dictionary lookup (longest Chinese phrase first)
    for zh, en_list in sorted(_ZH_TO_EN_TERMS.items(), key=lambda pair: len(pair[0]), reverse=True):
        if zh in raw:
            for en in en_list:
                _add(en)
    return terms


def _format_size_mb(byte_count: int, *, bundled: bool = False) -> str:
    if bundled:
        return "内置秒开"
    if byte_count <= 0:
        return "约 1.5 MB"
    return f"{byte_count / (1024 * 1024):.1f} MB"


def list_cc0_animal_store_entries() -> list[dict[str, str]]:
    """Return all 1,118+ CC0 3D animals formatted for ``CC0ModelStoreDialog``."""

    entries: list[dict[str, str]] = []
    bundled_entries: list[dict[str, str]] = []
    for raw in _load_index():
        slug = str(raw.get("slug") or "").strip()
        url = str(raw.get("glbUrl") or "").strip()
        if not slug or not url:
            continue
        toks = set(re.findall(r"[a-z0-9]+", slug.lower()))
        if toks & _PENALTY_TOKENS:
            continue
        name = str(raw.get("name") or slug).strip()
        cat = str(raw.get("category") or "wild-animals").lower()
        cat_zh = _CATEGORY_ZH.get(cat, "🐾 3D 动物")
        tris = int(raw.get("triangles") or 0)
        tri_text = f"{tris / 1000:.1f}k 面" if tris >= 1000 else "高精网格"
        local_glb = LOCAL_CC0_DIR / f"{slug}.glb"
        is_bundled = local_glb.is_file()
        is_biped = cat == "birds" or bool(toks & {"penguin", "parrot", "macaw", "owl", "duck", "bird", "chick", "eagle"})
        item: dict[str, str] = {
            "id": f"mint_{slug}",
            "slug": slug,
            "name": name,
            "subtitle": f"{cat_zh} · {tri_text} CC0 3D",
            "style": f"{cat_zh} · {tri_text} · 自动 8 骨骨骼蒙皮",
            "license": "CC0 1.0 公有领域（完全免费·不侵权）",
            "size": _format_size_mb(int(raw.get("glbBytes") or 0), bundled=is_bundled),
            "url": url,
            "thumbnail_url": str(raw.get("imageUrl") or "").strip(),
            "format": "glb",
            "category": "animal",
            "is_biped": "1" if is_biped else "0",
            "local_path": str(local_glb) if is_bundled else "",
            "search_tags": f"{slug} {name} {cat} {cat_zh}".lower(),
        }
        if is_bundled:
            bundled_entries.append(item)
        else:
            entries.append(item)
    return bundled_entries + entries


def fetch_online_cc0_characters_catalog(*, timeout: float = 20.0) -> list[dict[str, str]]:
    """Fetch 1,550+ CC0 1.0 3D character models on demand from Mint's open catalog."""

    global _MINT_CHARS_CACHE
    if _MINT_CHARS_CACHE is not None:
        return list(_MINT_CHARS_CACHE)
    data = net.fetch_json(_MINT_CATALOG_URL, timeout=timeout, max_bytes=12 * 1024 * 1024)
    raw_items = data if isinstance(data, list) else (data.get("models") or data.get("items") or [])
    result: list[dict[str, str]] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        if str(raw.get("category") or "").lower() != "characters":
            continue
        slug = str(raw.get("slug") or "").strip()
        url = str(raw.get("glbUrl") or "").strip()
        if not slug or not url:
            continue
        toks = set(re.findall(r"[a-z0-9]+", slug.lower()))
        if toks & _PENALTY_TOKENS:
            continue
        name = str(raw.get("name") or slug).strip()
        tris = int(raw.get("triangles") or 0)
        tri_text = f"{tris / 1000:.1f}k 面" if tris >= 1000 else "高精网格"
        result.append(
            {
                "id": f"mint_char_{slug}",
                "slug": slug,
                "name": name,
                "subtitle": f"🎭 CC0 3D 角色 · {tri_text}",
                "style": f"🎭 CC0 3D 角色 · {tri_text} · 自动骨骼蒙皮",
                "license": "CC0 1.0 公有领域（完全免费·不侵权）",
                "size": _format_size_mb(int(raw.get("glbBytes") or 0)),
                "url": url,
                "thumbnail_url": str(raw.get("frontImageUrl") or raw.get("imageUrl") or "").strip(),
                "format": "glb",
                "category": "human",
                "is_biped": "1",
                "local_path": "",
                "search_tags": f"{slug} {name} character 角色".lower(),
            }
        )
    _MINT_CHARS_CACHE = result
    return list(result)
