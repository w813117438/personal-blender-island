# SPDX-License-Identifier: GPL-2.0-or-later
"""Automatic finger bone recognition by bone naming, rig layer scoring, and hierarchy."""

from collections import defaultdict
import re

FINGER_ORDER = ('thumb', 'index', 'middle', 'ring', 'pinky')
_FINGER_INDEX = {name: i for i, name in enumerate(FINGER_ORDER)}

# Full-width ASCII digits/letters (common in MMD/CJK rigs) -> ASCII.
_FULLWIDTH_TRANS = str.maketrans(
    '０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ',
    '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz',
)

_RAW_CHUNK_RE = re.compile(r'[A-Za-z0-9]+|[\u4e00-\u9fff\u3040-\u30ff]+')
_CAMEL_SPLIT_RE = re.compile(
    r'(?<=[a-z])(?=[A-Z])'
    r'|(?<=[A-Z])(?=[A-Z][a-z])'
    r'|(?<=[A-Za-z])(?=[0-9])'
    r'|(?<=[0-9])(?=[A-Za-z])'
)

# Longest-first CJK keyword mapping.
_CJK_KEYWORDS = (
    ('人差し指', 'index'),
    ('人差指', 'index'),
    ('大拇指', 'thumb'),
    ('小拇指', 'pinky'),
    ('无名指', 'ring'),
    ('無名指', 'ring'),
    ('親指', 'thumb'),
    ('亲指', 'thumb'),
    ('拇指', 'thumb'),
    ('食指', 'index'),
    ('示指', 'index'),
    ('人指', 'index'),
    ('中指', 'middle'),
    ('薬指', 'ring'),
    ('药指', 'ring'),
    ('环指', 'ring'),
    ('環指', 'ring'),
    ('小指', 'pinky'),
    ('尾指', 'pinky'),
    ('左手', 'left'),
    ('右手', 'right'),
    ('手指', 'finger'),
    ('掌骨', 'metacarpal'),
    ('手掌', 'palm'),
    ('指尖', 'end'),
    ('指先', 'end'),
    ('末端', 'end'),
    ('末梢', 'end'),
    ('根节', 'proximal'),
    ('根節', 'proximal'),
    ('近节', 'proximal'),
    ('近節', 'proximal'),
    ('中节', 'intermediate'),
    ('中節', 'intermediate'),
    ('末节', 'distal'),
    ('末節', 'distal'),
    ('远节', 'distal'),
    ('遠節', 'distal'),
    ('第一', 'first'),
    ('第二', 'second'),
    ('第三', 'third'),
    ('左', 'left'),
    ('右', 'right'),
    ('掌', 'palm'),
    ('先', 'end'),
    ('指', 'finger'),
    ('一', 'first'),
    ('二', 'second'),
    ('三', 'third'),
)

# Lowercase compound words that commonly appear without separators (e.g. lefthandindex, indexfinger).
_COMPOUND_PREFIXES = ('left', 'right', 'hand', 'finger')
_COMPOUND_SUFFIXES = (
    'metacarpal', 'metacarp', 'intermediate', 'proximal', 'distal',
    'finger', 'hand', 'base', 'root', 'mid', 'tip', 'end', 'nub',
)
_FINGER_STEMS_FOR_SIDE_SPLIT = (
    'thumb', 'index', 'middle', 'ring', 'pinky', 'pinkie', 'little', 'hand', 'finger',
)

_SIDE_LEFT_STRONG = frozenset({'left', 'lft', 'lt', 'le'})
_SIDE_RIGHT_STRONG = frozenset({'right', 'rgt', 'rt', 'ri'})

_EXPLICIT_FINGER_TOKENS = {
    'thumb': 'thumb',
    'thmb': 'thumb',
    'thb': 'thumb',
    'thum': 'thumb',
    'pollex': 'thumb',
    'index': 'index',
    'idx': 'index',
    'ind': 'index',
    'indx': 'index',
    'forefinger': 'index',
    'pointer': 'index',
    'fore': 'index',
    'middle': 'middle',
    'midd': 'middle',
    'mdl': 'middle',
    'ring': 'ring',
    'rng': 'ring',
    'annular': 'ring',
    'pinky': 'pinky',
    'pinkie': 'pinky',
    'pnk': 'pinky',
    'pnky': 'pinky',
    'pky': 'pinky',
    'little': 'pinky',
}

# Context-sensitive finger aliases: only accepted when not paired with non-hand anatomy
# and supported by hand/finger tokens or sibling finger template matching.
_CONTEXT_FINGER_TOKENS = {
    'mid': 'middle',
    'small': 'pinky',
    'baby': 'pinky',
}

_FINGER_WORD_TOKENS = frozenset({'finger', 'fng', 'fgr'})

# Always excluded: toes/feet, rig mechanisms, metacarpals, master curl sliders, end/nub leaves.
_HARD_EXCLUDE_TOKENS = frozenset({
    'toe', 'toes', 'foot', 'feet', 'ankle', 'heel',
    'metacarpal', 'metacarp', 'meta', 'carpal', 'palm', 'cup',
    'org', 'mch', 'mech', 'wgt', 'widget', 'customshape', 'drv', 'driver',
    'tgt', 'target', 'master', 'tweak', 'curl', 'spread', 'splay',
    'twist', 'roll', 'corr', 'corrective',
    'socket', 'attach', 'weapon', 'gun', 'mag', 'prop', 'tag',
    'end', 'nub', 'leaf', 'dummy', 'null',
})

# Non-hand body parts that invalidate ambiguous words like 'mid', 'ring', 'little', 'small', 'fore'.
_NON_HAND_ANATOMY = frozenset({
    'spine', 'chest', 'torso', 'pelvis', 'hip', 'hips', 'waist', 'belly', 'abdomen',
    'neck', 'head', 'jaw', 'chin', 'lip', 'lips', 'mouth', 'tongue', 'nose',
    'eye', 'eyes', 'eyelid', 'lid', 'brow', 'eyebrow', 'ear', 'cheek', 'face', 'hair',
    'tail', 'wing', 'shoulder', 'clavicle', 'collar', 'upperarm', 'forearm', 'elbow',
    'bicep', 'tricep', 'thigh', 'shin', 'calf', 'knee', 'leg', 'breast', 'rib',
    'cloth', 'skirt', 'cape', 'strap', 'belt', 'bag', 'holster', 'ponytail', 'ribbon',
})
_NON_HAND_FOR_AMBIGUOUS = _NON_HAND_ANATOMY | frozenset({'arm', 'arms', 'back'})

_CONTROL_STRONG_TOKENS = frozenset({'fk', 'ctrl', 'ctl', 'con', 'cnt', 'anim'})
_DEFORM_PENALTY_TOKENS = frozenset({
    'def', 'deform', 'skin', 'bind', 'ref', 'orig', 'baked',
    'helper', 'hlp', 'aux', 'sub', 'rot', 'offset', 'off',
    'grp', 'group', 'zero', 'zro', 'sdk', 'spc', 'space',
})
_IK_PENALTY_TOKENS = frozenset({'ik', 'pole'})

_SEGMENT_WORD_ORDER = {
    'proximal': 1.0,
    'prox': 1.0,
    'prx': 1.0,
    'root': 1.0,
    'first': 1.0,
    '1st': 1.0,
    'intermediate': 2.0,
    'inter': 2.0,
    'medial': 2.0,
    'mid': 2.0,
    'second': 2.0,
    '2nd': 2.0,
    'distal': 3.0,
    'dist': 3.0,
    'dst': 3.0,
    'third': 3.0,
    '3rd': 3.0,
}
_LETTER_SEG_ORDER = {'a': 1.0, 'b': 2.0, 'c': 3.0, 'd': 4.0}
_BIP_MARKERS = frozenset({'bip', 'bip01', 'valvebiped', 'biped'})


def _split_cjk_chunk(chunk):
    tokens = []
    i = 0
    n = len(chunk)
    while i < n:
        matched = False
        for word, mapped in _CJK_KEYWORDS:
            if chunk.startswith(word, i):
                tokens.append(mapped)
                i += len(word)
                matched = True
                break
        if not matched:
            i += 1
    return tokens


def _split_compound_ascii(token):
    """Split glued lowercase anatomical compounds like 'lefthandindex' or 'lindex'."""
    low = token.lower()
    if low in _EXPLICIT_FINGER_TOKENS or low in _HARD_EXCLUDE_TOKENS or low in _NON_HAND_ANATOMY:
        return [low]
    if low in _SIDE_LEFT_STRONG or low in _SIDE_RIGHT_STRONG or low in _SEGMENT_WORD_ORDER:
        return [low]

    # Leading single-letter side glued to anatomical stem: 'lthumb', 'rindex', 'lhand'.
    if len(low) >= 5 and low[0] in {'l', 'r'} and low[1:] in _FINGER_STEMS_FOR_SIDE_SPLIT:
        return [low[0], low[1:]]

    # Trailing single-letter side glued to exact finger stem: 'thumbl', 'indexr'.
    for stem in ('thumb', 'index', 'middle', 'ring', 'pinky', 'pinkie'):
        if low == stem + 'l' or low == stem + 'r':
            return [stem, low[-1]]

    # Peel known anatomical prefixes/suffixes iteratively (max 4 steps).
    parts = [low]
    for _ in range(4):
        changed = False
        new_parts = []
        for part in parts:
            if part in _EXPLICIT_FINGER_TOKENS or part in _HARD_EXCLUDE_TOKENS or part in _NON_HAND_ANATOMY:
                new_parts.append(part)
                continue
            split_done = False
            for prefix in _COMPOUND_PREFIXES:
                if part.startswith(prefix) and len(part) > len(prefix) + 2:
                    rest = part[len(prefix):]
                    if (
                        rest in _EXPLICIT_FINGER_TOKENS
                        or rest in _CONTEXT_FINGER_TOKENS
                        or rest in _FINGER_WORD_TOKENS
                        or rest.startswith(('hand', 'thumb', 'index', 'middle', 'ring', 'pinky', 'pinkie', 'little', 'finger'))
                    ):
                        new_parts.extend((prefix, rest))
                        split_done = True
                        changed = True
                        break
            if split_done:
                continue
            for suffix in _COMPOUND_SUFFIXES:
                if part.endswith(suffix) and len(part) > len(suffix) + 2:
                    head = part[:-len(suffix)]
                    if (
                        head in _EXPLICIT_FINGER_TOKENS
                        or head in _CONTEXT_FINGER_TOKENS
                        or head in _SIDE_LEFT_STRONG
                        or head in _SIDE_RIGHT_STRONG
                        or head in {'l', 'r'}
                    ):
                        new_parts.extend((head, suffix))
                        split_done = True
                        changed = True
                        break
            if not split_done:
                new_parts.append(part)
        parts = new_parts
        if not changed:
            break
    return parts


def tokenize_bone_name(name):
    """Return normalized lowercase tokens for a bone name."""
    normalized = name.translate(_FULLWIDTH_TRANS)
    tokens = []
    for chunk in _RAW_CHUNK_RE.findall(normalized):
        if chunk.isascii():
            for sub in _CAMEL_SPLIT_RE.split(chunk):
                if not sub:
                    continue
                if sub.isdigit():
                    tokens.append(sub)
                else:
                    tokens.extend(_split_compound_ascii(sub))
        else:
            tokens.extend(_split_cjk_chunk(chunk))
    return tokens


def detect_side_from_tokens(tokens):
    """Return ('L'|'R'|None, side_token_index)."""
    strong_l = [i for i, t in enumerate(tokens) if t in _SIDE_LEFT_STRONG]
    strong_r = [i for i, t in enumerate(tokens) if t in _SIDE_RIGHT_STRONG]
    if strong_l and not strong_r:
        return 'L', strong_l[-1]
    if strong_r and not strong_l:
        return 'R', strong_r[-1]
    if strong_l and strong_r:
        return None, -1

    weak_l = [i for i, t in enumerate(tokens) if t == 'l']
    weak_r = [i for i, t in enumerate(tokens) if t == 'r']
    if weak_l and not weak_r:
        return 'L', weak_l[-1]
    if weak_r and not weak_l:
        return 'R', weak_r[-1]
    if weak_l and weak_r:
        # Prefer the last side marker (Blender .L/.R suffix convention).
        return ('L', weak_l[-1]) if weak_l[-1] > weak_r[-1] else ('R', weak_r[-1])
    return None, -1


def _detect_side_with_parents(bone, tokens, bone_tokens_cache):
    side, idx = detect_side_from_tokens(tokens)
    if side is not None:
        return side, idx, False
    parent = getattr(bone, 'parent', None)
    depth = 0
    while parent is not None and depth < 8:
        p_tokens = bone_tokens_cache.get(parent.name)
        if p_tokens is None:
            p_tokens = tokenize_bone_name(parent.name)
            bone_tokens_cache[parent.name] = p_tokens
        p_side, _ = detect_side_from_tokens(p_tokens)
        if p_side is not None:
            return p_side, -1, True
        parent = getattr(parent, 'parent', None)
        depth += 1
    return None, -1, False


def _has_trailing_duplicate_number(tokens, side_idx):
    """Detect Blender duplicate suffixes after a side token (e.g. f_index.01.L.001)."""
    if side_idx < 0 or side_idx >= len(tokens) - 1:
        return False
    tail = tokens[side_idx + 1:]
    return len(tail) == 1 and tail[0].isdigit() and len(tail[0]) >= 3


def _parse_segment(tokens, finger_idx, side_idx):
    """Return (raw_seg_order, seg_token_index, is_tip, is_explicit_int, excluded_as_base_helper)."""
    dup_tail_idx = (len(tokens) - 1) if _has_trailing_duplicate_number(tokens, side_idx) else -1

    # 1. Numeric segment after finger token (preferred; ignores rig prefixes like Bip01 / G19X / mixamorig1).
    digit_after = [
        (i, int(t)) for i, t in enumerate(tokens)
        if i > finger_idx and i != dup_tail_idx and t.isdigit() and int(t) <= 9
    ]
    if digit_after:
        seg_idx, seg_val = digit_after[0]
        # ARP pattern: c_index1_base.l has both a digit and 'base' -> metacarpal/base helper.
        if 'base' in tokens:
            return None, -1, False, False, True
        return float(seg_val), seg_idx, False, True, False

    # 2. Explicit segment words (proximal/intermediate/distal/root/mid/first/second/third).
    for i, t in enumerate(tokens):
        if i == finger_idx:
            continue
        if t in _SEGMENT_WORD_ORDER:
            return _SEGMENT_WORD_ORDER[t], i, False, True, False
        if t == 'base':
            return 1.0, i, False, True, False
        if t == 'tip':
            return 3.5, i, True, False, False

    # 3. Lettered segment after finger token (e.g. L_Index_A / B / C).
    for i in range(finger_idx + 1, len(tokens)):
        if i == side_idx:
            continue
        t = tokens[i]
        if t in _LETTER_SEG_ORDER:
            return _LETTER_SEG_ORDER[t], i, False, True, False

    # 4. Fallback: numeric segment before finger token (e.g. 01_index_L), ignoring Bip01/mixamorig1.
    for i in range(finger_idx - 1, -1, -1):
        t = tokens[i]
        if t.isdigit() and int(t) <= 9:
            prev = tokens[i - 1] if i > 0 else ''
            if prev in _BIP_MARKERS or prev.startswith('mixamo') or prev in {'rig', 'arm', 'char', 'v', 'g'}:
                continue
            if 'base' in tokens:
                return None, -1, False, False, True
            return float(int(t)), i, False, True, False

    return None, -1, False, False, False


def _build_family_key(tokens, seg_idx, extra_replace=None):
    parts = []
    for i, t in enumerate(tokens):
        if extra_replace and i in extra_replace:
            parts.append(extra_replace[i])
        elif i == seg_idx:
            continue
        else:
            parts.append(t)
    return '_'.join(parts)


def _build_finger_template(tokens, finger_idx, seg_idx):
    """Template replacing finger name with {F} and segment with # for strict sibling matching."""
    parts = []
    for i, t in enumerate(tokens):
        if i == finger_idx:
            parts.append('{F}')
        elif i == seg_idx:
            parts.append('#')
        else:
            parts.append(t)
    return '_'.join(parts)


def _score_bone_role(bone, tokens, side_idx, is_visible, is_selectable, inherited_side):
    score = 0
    if is_visible and is_selectable:
        score += 120
    elif not is_selectable:
        score -= 100

    token_set = set(tokens)
    if 'fk' in token_set:
        score += 40
    elif token_set & _CONTROL_STRONG_TOKENS:
        score += 35
    elif tokens and tokens[0] == 'c' and len(tokens) >= 3:
        # Auto-Rig Pro control prefix (e.g. c_index1.l).
        score += 30

    if token_set & _IK_PENALTY_TOKENS:
        score -= 45
    if token_set & _DEFORM_PENALTY_TOKENS:
        score -= 80
    if _has_trailing_duplicate_number(tokens, side_idx):
        score -= 90
    if not getattr(bone, 'use_deform', True):
        score += 20
    if inherited_side:
        score -= 5
    return score


def _collect_numbered_finger_candidates(bones, bone_tokens_cache, explicit_fingers_found, visible_set, include_hidden):
    """Parse Biped (Finger0/01/02) and generic numbered (Finger1_1..Finger5_3) finger bones."""
    raw_entries = []
    for bone in bones:
        if not include_hidden and visible_set is not None and bone.name not in visible_set:
            continue
        tokens = bone_tokens_cache[bone.name]
        token_set = set(tokens)
        if token_set & _HARD_EXCLUDE_TOKENS or token_set & _NON_HAND_ANATOMY:
            continue
        # Skip if already has an explicit finger word.
        if any(t in _EXPLICIT_FINGER_TOKENS for t in tokens):
            continue
        fword_indices = [i for i, t in enumerate(tokens) if t in _FINGER_WORD_TOKENS]
        if not fword_indices:
            continue
        fi = fword_indices[-1]
        side, side_idx, inherited = _detect_side_with_parents(bone, tokens, bone_tokens_cache)
        dup_tail_idx = (len(tokens) - 1) if _has_trailing_duplicate_number(tokens, side_idx) else -1
        digits_after = [
            (i, t) for i, t in enumerate(tokens)
            if i > fi and i != dup_tail_idx and t.isdigit()
        ]
        if not digits_after:
            continue
        raw_entries.append((bone, tokens, fi, side, side_idx, inherited, digits_after))

    if not raw_entries:
        return []

    # Detect Biped merged 2-digit format (Finger0 / Finger01 / Finger02 .. Finger42).
    has_bip_marker = any(set(e[1]) & _BIP_MARKERS for e in raw_entries)
    single_digit_roots = {
        int(e[6][0][1]) for e in raw_entries
        if len(e[6]) == 1 and len(e[6][0][1]) == 1 and int(e[6][0][1]) <= 4
    }
    two_digit_tens = {
        int(e[6][0][1][0]) for e in raw_entries
        if len(e[6]) == 1 and len(e[6][0][1]) == 2 and int(e[6][0][1][0]) <= 4 and int(e[6][0][1][1]) <= 3
    }
    is_biped_merged = bool(
        two_digit_tens and (has_bip_marker or single_digit_roots or len(two_digit_tens) >= 2)
    )

    parsed = []
    finger_nums_seen = set()
    for bone, tokens, fi, side, side_idx, inherited, digits_after in raw_entries:
        if len(digits_after) >= 2:
            # Separated format: Finger_1_1, Finger0_2, etc.
            f_idx_tok, f_str = digits_after[0]
            s_idx_tok, s_str = digits_after[1]
            f_num = int(f_str)
            s_num = int(s_str)
            if f_num > 5 or s_num > 9:
                continue
            finger_nums_seen.add(f_num)
            family = _build_family_key(tokens, s_idx_tok, extra_replace={f_idx_tok: f'f{f_num}'})
            parsed.append((bone, tokens, f_num, float(s_num), True, False, side, side_idx, inherited, family))
        elif is_biped_merged:
            tok_i, d_str = digits_after[0]
            if len(d_str) == 1 and int(d_str) <= 4:
                f_num = int(d_str)
                s_val = 0.0
            elif len(d_str) == 2 and int(d_str[0]) <= 4 and int(d_str[1]) <= 3:
                f_num = int(d_str[0])
                # Finger0 -> 0.0, Finger01 -> 1.0, Finger02 -> 2.0 (also handles Finger00/01/02).
                s_val = float(int(d_str[1])) + (0.1 if d_str[1] == '0' else 0.0)
            else:
                continue
            finger_nums_seen.add(f_num)
            family = _build_family_key(tokens, -1, extra_replace={tok_i: f'f{f_num}'})
            parsed.append((bone, tokens, f_num, s_val, False, False, side, side_idx, inherited, family))

    if not parsed:
        return []

    # Map finger number -> canonical finger name.
    if 0 in finger_nums_seen:
        num_to_finger = {0: 'thumb', 1: 'index', 2: 'middle', 3: 'ring', 4: 'pinky'}
    elif 5 in finger_nums_seen:
        num_to_finger = {1: 'thumb', 2: 'index', 3: 'middle', 4: 'ring', 5: 'pinky'}
    elif 'thumb' in explicit_fingers_found and finger_nums_seen <= {1, 2, 3, 4}:
        num_to_finger = {1: 'index', 2: 'middle', 3: 'ring', 4: 'pinky'}
    else:
        return []

    results = []
    for bone, tokens, f_num, s_val, is_exp_int, is_tip, side, side_idx, inherited, family in parsed:
        finger = num_to_finger.get(f_num)
        if finger is None:
            continue
        is_vis = (visible_set is None) or (bone.name in visible_set)
        is_sel = not getattr(bone, 'hide_select', False)
        role_score = _score_bone_role(bone, tokens, side_idx, is_vis, is_sel, inherited)
        results.append({
            'bone': bone,
            'side': side,
            'finger': finger,
            'raw_seg': s_val,
            'is_explicit_int': is_exp_int,
            'is_tip': is_tip,
            'family': family,
            'score': role_score,
            'is_visible': is_vis,
            'is_selectable': is_sel,
        })
    return results


def _assign_family_slots(candidates):
    """Order bones in a winning family proximal->distal and assign slots 1..3."""
    by_name = {c['bone'].name: c for c in candidates}
    family_names = set(by_name.keys())

    # Count how many other bones in this family are ancestors of each bone.
    ancestor_counts = {}
    for name, cand in by_name.items():
        count = 0
        parent = getattr(cand['bone'], 'parent', None)
        visited = set()
        while parent is not None and parent.name not in visited:
            visited.add(parent.name)
            if parent.name in family_names:
                count += 1
            parent = getattr(parent, 'parent', None)
        ancestor_counts[name] = count

    # Deduplicate same exact bone if ever encountered and sort proximal -> distal.
    ordered = sorted(
        by_name.values(),
        key=lambda c: (
            ancestor_counts[c['bone'].name],
            c['raw_seg'] if c['raw_seg'] is not None else 0.0,
            -c['score'],
            c['bone'].name,
        ),
    )

    if len(ordered) > 3:
        # 1. Drop explicit tip/4th+ leaf bones (e.g. Mixamo Index4 or Index_Tip).
        trimmed = [c for c in ordered if not c['is_tip'] and (c['raw_seg'] is None or c['raw_seg'] < 3.5)]
        if len(trimmed) >= 3:
            ordered = trimmed

    if len(ordered) > 3:
        # 2. If 0, 1, 2, 3 all exist (0 is likely metacarpal), drop 0 and keep 1, 2, 3.
        int_segs = {int(c['raw_seg']) for c in ordered if c['is_explicit_int'] and c['raw_seg'] is not None}
        if {0, 1, 2, 3}.issubset(int_segs):
            ordered = [c for c in ordered if not (c['is_explicit_int'] and c['raw_seg'] == 0.0)]

    if len(ordered) >= 3:
        chosen = ordered[:3]
        return {1: chosen[0], 2: chosen[1], 3: chosen[2]}

    if len(ordered) == 2:
        c0, c1 = ordered
        if (
            c0['is_explicit_int'] and c1['is_explicit_int']
            and c0['raw_seg'] is not None and c1['raw_seg'] is not None
        ):
            s0, s1 = int(c0['raw_seg']), int(c1['raw_seg'])
            if s0 in {1, 2, 3} and s1 in {1, 2, 3} and s0 != s1:
                return {s0: c0, s1: c1}
        return {1: c0, 2: c1}

    if len(ordered) == 1:
        c0 = ordered[0]
        if c0['is_explicit_int'] and c0['raw_seg'] is not None:
            s0 = int(c0['raw_seg'])
            if s0 in {1, 2, 3}:
                return {s0: c0}
        return {1: c0}

    return {}


def _family_chain_continuity(candidates):
    """Count direct parent-child links inside the candidate family."""
    names = {c['bone'].name for c in candidates}
    links = 0
    for c in candidates:
        parent = getattr(c['bone'], 'parent', None)
        if parent is not None and parent.name in names:
            links += 1
    return links


def _score_family(candidates):
    """Score a candidate bone family for one (side, finger)."""
    slots = _assign_family_slots(candidates)
    if not slots:
        return -10**9, {}
    chosen = list(slots.values())
    avg_role = sum(c['score'] for c in chosen) / len(chosen)
    # Strongly prefer complete 3-joint chains and connected parent->child hierarchies.
    completeness = len(slots) * 60
    chain_bonus = _family_chain_continuity(chosen) * 25
    # Prefer exact 3-bone families slightly over 4+ bone families with extra clutter.
    clutter_penalty = max(0, len(candidates) - 4) * 15
    total = avg_role + completeness + chain_bonus - clutter_penalty
    return total, slots


def _infer_symmetric_sides(candidates):
    """Fill missing sides from rest-pose +X (Left) / -X (Right) ONLY when symmetric pairs exist."""
    unresolved = [c for c in candidates if c['side'] is None]
    if not unresolved:
        return
    pos_x = [c for c in unresolved if getattr(c['bone'], 'head_local', (0.0, 0.0, 0.0))[0] > 1e-4]
    neg_x = [c for c in unresolved if getattr(c['bone'], 'head_local', (0.0, 0.0, 0.0))[0] < -1e-4]
    if not pos_x or not neg_x:
        return
    pos_fingers = {c['finger'] for c in pos_x}
    neg_fingers = {c['finger'] for c in neg_x}
    shared_fingers = pos_fingers & neg_fingers
    if not shared_fingers:
        return
    for c in unresolved:
        if c['finger'] not in shared_fingers:
            continue
        x = getattr(c['bone'], 'head_local', (0.0, 0.0, 0.0))[0]
        if x > 1e-4:
            c['side'] = 'L'
        elif x < -1e-4:
            c['side'] = 'R'


def detect_finger_bindings(obj, visible_names=None, sides=('L', 'R'), include_hidden=True):
    """Detect finger bone bindings for an armature object.

    Returns a dict mapping ``'{side}:{finger}:{segment}'`` to ``bone.name``.
    Pure read-only analysis: never mutates the armature or scene.
    """
    if obj is None or obj.type != 'ARMATURE' or obj.data is None:
        return {}

    bones = list(obj.data.bones)
    if not bones:
        return {}

    visible_set = set(visible_names) if visible_names is not None else None
    bone_tokens_cache = {bone.name: tokenize_bone_name(bone.name) for bone in bones}

    # Pass 1: Explicit finger-name candidates & sibling template collection.
    explicit_candidates = []
    ambiguous_candidates = []
    explicit_templates_by_side = defaultdict(set)
    explicit_fingers_found = set()

    for bone in bones:
        if not include_hidden and visible_set is not None and bone.name not in visible_set:
            continue
        tokens = bone_tokens_cache[bone.name]
        token_set = set(tokens)
        if token_set & _HARD_EXCLUDE_TOKENS:
            continue

        explicit_hits = [(i, _EXPLICIT_FINGER_TOKENS[t]) for i, t in enumerate(tokens) if t in _EXPLICIT_FINGER_TOKENS]
        ambiguous_hits = [(i, _CONTEXT_FINGER_TOKENS[t]) for i, t in enumerate(tokens) if t in _CONTEXT_FINGER_TOKENS]

        if explicit_hits:
            # Guard against non-hand bones like ear_ring_l / belt_ring_l / little_cloth_l / forearm.
            if token_set & _NON_HAND_ANATOMY:
                continue
            finger_idx, finger = explicit_hits[0]
            side, side_idx, inherited = _detect_side_with_parents(bone, tokens, bone_tokens_cache)
            raw_seg, seg_idx, is_tip, is_exp_int, is_base_helper = _parse_segment(tokens, finger_idx, side_idx)
            if is_base_helper:
                continue
            is_vis = (visible_set is None) or (bone.name in visible_set)
            is_sel = not getattr(bone, 'hide_select', False)
            role_score = _score_bone_role(bone, tokens, side_idx, is_vis, is_sel, inherited)
            family = _build_family_key(tokens, seg_idx)
            tmpl = _build_finger_template(tokens, finger_idx, seg_idx)
            explicit_fingers_found.add(finger)
            explicit_templates_by_side[side].add(tmpl)
            explicit_candidates.append({
                'bone': bone,
                'side': side,
                'finger': finger,
                'raw_seg': raw_seg,
                'is_explicit_int': is_exp_int,
                'is_tip': is_tip,
                'family': family,
                'score': role_score,
                'is_visible': is_vis,
                'is_selectable': is_sel,
            })
        elif ambiguous_hits:
            # Strict guard for 'mid' / 'small' / 'baby': never match non-hand body parts.
            if token_set & _NON_HAND_FOR_AMBIGUOUS:
                continue
            finger_idx, finger = ambiguous_hits[0]
            side, side_idx, inherited = _detect_side_with_parents(bone, tokens, bone_tokens_cache)
            raw_seg, seg_idx, is_tip, is_exp_int, is_base_helper = _parse_segment(tokens, finger_idx, side_idx)
            if is_base_helper:
                continue
            tmpl = _build_finger_template(tokens, finger_idx, seg_idx)
            has_finger_context = bool(token_set & _FINGER_WORD_TOKENS) and raw_seg is not None
            is_vis = (visible_set is None) or (bone.name in visible_set)
            is_sel = not getattr(bone, 'hide_select', False)
            role_score = _score_bone_role(bone, tokens, side_idx, is_vis, is_sel, inherited)
            family = _build_family_key(tokens, seg_idx)
            ambiguous_candidates.append((
                tmpl,
                has_finger_context,
                {
                    'bone': bone,
                    'side': side,
                    'finger': finger,
                    'raw_seg': raw_seg,
                    'is_explicit_int': is_exp_int,
                    'is_tip': is_tip,
                    'family': family,
                    'score': role_score,
                    'is_visible': is_vis,
                    'is_selectable': is_sel,
                },
            ))

    # Accept ambiguous candidates ('mid', 'small', 'baby') only if backed by sibling template or explicit finger+segment.
    all_candidates = list(explicit_candidates)
    for tmpl, has_finger_context, cand in ambiguous_candidates:
        if tmpl in explicit_templates_by_side[cand['side']] or has_finger_context:
            all_candidates.append(cand)

    # Pass 2: Numbered fingers (Biped Finger0..42, Finger1..5, Thumb + Finger1..4).
    all_candidates.extend(
        _collect_numbered_finger_candidates(
            bones, bone_tokens_cache, explicit_fingers_found, visible_set, include_hidden,
        )
    )

    if not all_candidates:
        return {}

    _infer_symmetric_sides(all_candidates)

    target_sides = set(sides)
    grouped = defaultdict(lambda: defaultdict(list))
    for cand in all_candidates:
        if cand['side'] in target_sides:
            grouped[(cand['side'], cand['finger'])][cand['family']].append(cand)

    # Pick highest-scoring family for each (side, finger), guarding against duplicate bone assignments.
    ranked_groups = []
    for (side, finger), families in grouped.items():
        best_score = -10**9
        best_slots = {}
        for fam_cands in families.values():
            fam_score, fam_slots = _score_family(fam_cands)
            if fam_score > best_score:
                best_score = fam_score
                best_slots = fam_slots
        if best_slots:
            ranked_groups.append((best_score, side, finger, best_slots))

    ranked_groups.sort(key=lambda item: (-item[0], item[1], _FINGER_INDEX[item[2]]))

    result = {}
    used_bones = set()
    for _score, side, finger, slots in ranked_groups:
        for segment in (1, 2, 3):
            cand = slots.get(segment)
            if cand is None:
                continue
            bname = cand['bone'].name
            if bname in used_bones:
                continue
            used_bones.add(bname)
            result[f'{side}:{finger}:{segment}'] = bname

    return result
