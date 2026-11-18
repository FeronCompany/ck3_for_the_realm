#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
For The Realm (朝野纷争) —— P 语言语法快速校验脚本

功能：
  1. 编码校验：.txt / .yml 必须为 UTF-8 with BOM
  2. 括号配对：{} 配对（跳过字符串 "..." 与行注释 # ... 内的花括号）
  3. 本地化格式：.yml 语言头(l_english/l_simp_chinese)、key:0 "value" 键值
  4. 缩进规范：common/*.txt 用 Tab；localization/*.yml 用空格
  5. 命名规范：新增对象须带 ftr_ 前缀（启发式，仅提示）
     * on_action 挂载点豁免：common/on_action/ 里沿用原版挂载点名（追加合并语义，
       既不加 ftr_ 前缀也不需要 OVERRIDE 标记），见 VANILLA_ON_ACTION_HOOKS
  6. 覆盖标记：覆盖原版对象处须有 ###### OVERRIDE ######（启发式，仅提示）
  7. 事件文件须声明 namespace
  8. 决议须写 ai_check_interval 或 ai_goal
  9. 双语本地化键名一致性（english 与 simp_chinese 成对）
  10. 引用一致性（--game-path 时启用，语义级）：
      * scripted_effect / scripted_trigger / script value / trait / law 引用白名单检查
      * scripted_effect / scripted_trigger 定义收集覆盖**整个 mod 任意 .txt 顶层**
        （CK3 允许用 scripted_effect/trigger 关键词在 events 等任意文件顶层定义，
        原版 birth_events.txt 等有先例 —— 不是只能放在 common/scripted_effects/）
      * save_scope_value_as 的动态作用域值名不算 script value，读取豁免误报
      * 引擎预置触发豁免：is_valid_agent_standard_trigger（原版无定义文件）
  11. 非法写法启发式：
      * scop:（应写 scope:，曾致死亡杀手/好感作用域丢失）
      * change_gold 非有效效果（应为 add_gold / transfer_gold）
      * scripted_effect / trigger 定义顶格检查
  12. 引擎语义陷阱（error.log 实证，见 9D / 9E）：
      * random_list 权重必须是数值字面量（用脚本值 → 加载期 PostValidate 失败、列表静默失效）
      * 事件块 trigger 只能一份；非 hidden 事件必须有 desc
      * on_action 块 trigger / effect 各只能一份
      * custom_tooltip / custom_description 内不得写 trigger = { }
      * var:X ?= { }（weak scope）内不得做变量操作（is_target_in_variable_list 等）
      * 孤儿事件（定义了但全 mod 无人触发）→ 警告；预留/调试入口可在 ORPHAN_EVENT_ALLOW 登记
  13. 1.20 写法约束（见 9C-bis）：
     * government_allows = administrative → Error（枚举已移除，改用 government_has_mechanic）
     * faith 读教义（has_doctrine / trait_is_sin）→ 警告（改用 rite 的 rite_has_doctrine /
       trait_is_sin_rite）
     * 法律与法律组须为扁平条目：laws 带 law_group_type、law_groups 带 default → 警告
     * succession_election 的 electors / candidates 须包 character_sets → Error
     * destroy_title 须在角色域执行（不得 destroy_title = this）→ 警告
     * 扣金用 remove_gold，不用 add_gold 的 subtract / 负值 → 警告
     * 金钱转移用 pay_short_term_gold / pay_long_term_gold（付款者作用域 + target），
       不用「扣一方 + 加另一方」的手写配对 → 警告
     * add_opinion 的 target 不得为 this → 警告
  14. 1.21 改写约束（见 9F）：
     * development_level / development_growth_factor / change_development_level /
       affected_by_development → 一律改 prosperity_* → Error（旧名静默失效）
     * county_opinion_add / different_faith_county_opinion_mult /
       monthly_county_control_growth_factor / tax_mult / monthly_income_per_piety_level
       → 1.21 已重命名 → Error
     * county_modifier_development_negative 贴图、add_clan_unity_interaction_effect、
       has_ongoing_construction → Error（改名/拆分，对照表见 AGENTS.md §1.2）

用法：
    python tools/validate_scripts.py --game-path "…/game"   # 全量 + 引用白名单
    python tools/validate_scripts.py                        # 仅基础检查
    python tools/validate_scripts.py common/events          # 校验指定目录/文件
    python tools/validate_scripts.py --fix-bom              # 自动为缺失 BOM 的文件补上 BOM

退出码：0 = 通过，1 = 有错误（Error 级），2 = 仅有警告（Warning 级）
"""

import os
import re
import sys
import argparse

# 强制 stdout/stderr 用 UTF-8，避免 Windows 控制台 GBK 乱码
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

# 项目根目录（本脚本位于 <根>/tools/validate_scripts.py）
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 需要 BOM 的文件扩展名
BOM_REQUIRED_EXT = {".txt", ".yml"}

# 应使用 Tab 缩进的脚本目录（common 下的 .txt）
# 应使用空格缩进的本地化 .yml
TXT_EXT = {".txt"}

# 覆盖标记（必须出现的注释）
OVERRIDE_BLOCK_MARK = "###### OVERRIDE ######"
OVERRIDE_LINE_MARK = "### OVERRIDE"

# 事件文件 namespace 声明
NS_RE = re.compile(r"^\s*namespace\s*=\s*([\w]+)\s*$")

# 对象定义行：`some_id = {`（顶格或缩进）
#   排除：脚本效果/触发器调用 `xxx = { PARAM = 1 }`、块内普通键值
#   用于覆盖标记启发式时只取"看起来像顶层对象定义"的行
TOP_OBJ_RE = re.compile(r"^(?P<indent>\t*)(?P<name>[\w.]+)\s*=\s*\{\s*$")

# 允许不加 ftr_ 前缀的顶层对象（原版系统专用块 / 定义键）
ALLOW_NO_PREFIX_KEYS = {
    "namespace", "l_english", "l_simp_chinese", "header",
}

# CK3 原版 on_action 挂载点（追加合并语义）。
# 在 common/on_action/ 里重复定义这些同名挂载点只是向 on_actions 列表追加回调，
# 并非"覆盖重定义原版对象"，因此既不必加 ftr_ 前缀，也不需要 OVERRIDE 标记。
# 若遇到新增的挂载点，追加到此处即可。
VANILLA_ON_ACTION_HOOKS = {
    # 通用脉冲 / 生命周期
    "on_birth", "on_birth_child", "on_death", "on_marriage",
    "on_creation", "on_landed", "on_unlanded", "on_title_gain",
    "on_title_lost", "on_vassal_accept", "on_vassal_decline",
    "on_faith_convert", "on_culture_convert",
    # 共治 / 头衔变动（追加式挂载点）
    "on_diarch_change",
    # 战争 / 战斗
    "on_war_declared", "on_war_ended", "on_war_won", "on_war_lost",
    "on_war_won_attacker", "on_war_won_defender",
    "on_war_white_peace", "on_war_invalidated",
    "on_combat_start", "on_combat_end_winner", "on_combat_end_loser",
    # 阴谋 / 计谋
    "on_scheme_start", "on_scheme_success", "on_scheme_failure",
    "on_scheme_complete", "on_scheme_invalidated",
    # 年度 / 季度 / 月度脉冲
    "random_yearly_everyone_pulse", "random_yearly_playable_pulse",
    "yearly_playable_pulse", "yearly_child_pulse", "yearly_pregnancy_pulse",
    "quarterly_playable_pulse", "quarterly_everyone_pulse",
    "monthly_playable_pulse", "monthly_everyone_pulse",
    "monthly_character_playable_pulse", "monthly_character_everyone_pulse",
    "weekly_playable_pulse", "weekly_everyone_pulse",
    # 界面 / 数据同步
    "on_game_start", "on_character_screen_open", "on_character_screen_close",
    "on_ai_monthly_playable_pulse", "on_ai_yearly_playable_pulse",
}

# 本地化键格式：`key:0 "text"` 或 ` key:0 "text"`
LOC_KEY_RE = re.compile(r"^\s*([\w_.\-\u4e00-\u9fff]+):(\d+)\s+\"(.*)\"\s*$")
LOC_LANG_RE = re.compile(r"^l_([a-z_]+):\s*$")

# ---- 结果收集 ----
errors = []      # 错误（建议修复，通常是加载会失败的硬伤）
warnings = []    # 警告（规范性问题）


def err(file, line, msg):
    errors.append(f"{rel(file)}:{line}  [错误] {msg}")


def warn(file, line, msg):
    warnings.append(f"{rel(file)}:{line}  [警告] {msg}")


def rel(p):
    return os.path.relpath(p, ROOT)


# ---------- 原版游戏对象白名单（用于引用一致性检查） ----------
# 加载游戏目录里定义的对象名（trait / law / effect / trigger / value 等），
# 供后续检查 mod 脚本是否引用了不存在的对象。游戏路径由 --game-path 指定。

GAME_PATH = ""          # 由 main() 解析 --game-path 设置
_game_objects = None    # { "trait": {...}, "law": {...}, ... } 缓存

# 引擎预置 / 上下文内建触发器（原版无 scripted_triggers 定义文件，但引擎接受）。
# 实证：is_valid_agent_standard_trigger 在原版全部 scheme 的 valid_agent 中大量使用，
# 全 game 检索其 scripted_triggers 定义 = 0 命中 —— 属引擎为 scheme 提供的内建触发。
# 若再发现同类内建名字，追加到此集合。
ENGINE_BUILTIN_TRIGGERS = {
    "is_valid_agent_standard_trigger",
}

# 引擎内建效果（原版 scripted_effects 无定义，但属于引擎关键字），极少需要追加。
ENGINE_BUILTIN_EFFECTS = set()

# 引擎内建脚本值（save_scope_value_as 动态作用域值名等，无需预定义 script value）。
# 实证：原版 981 个不同 save_scope_value_as name 均未在 script_values 定义，属合法用法。
ENGINE_BUILTIN_VALUES = set()


def load_game_objects():
    """加载游戏目录中的对象白名单。返回 { 类别: {对象名} }。失败则返回 None。"""
    global _game_objects
    if _game_objects is not None:
        return _game_objects
    if not GAME_PATH:
        return None
    common = os.path.join(GAME_PATH, "common")
    if not os.path.isdir(common):
        return None
    _game_objects = {"trait": set(), "law": set(), "effect": set(),
                     "trigger": set(), "value": set()}

    # 扫描所有 .txt 的顶层 `name = {`，按目录归类
    dir_map = {
        "traits": "trait",
        "laws": "law",
        "scripted_effects": "effect",
        "scripted_triggers": "trigger",
        "script_values": "value",
    }
    for subdir, cat in dir_map.items():
        d = os.path.join(common, subdir)
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if not fn.endswith(".txt"):
                continue
            p = os.path.join(d, fn)
            try:
                with open(p, encoding="utf-8-sig", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            # script_values 多为标量（name = 数字/公式），需额外匹配 `name =` 形式
            if cat == "value":
                for m in re.finditer(r"^([\w.]+)\s*=\s*[^\{]", text, re.M):
                    _game_objects[cat].add(m.group(1))
            # trait/law 常嵌套在分组块内（任意缩进），用宽松匹配捕获
            if cat in ("trait", "law"):
                for m in re.finditer(r"^(\s*)([\w.]+)\s*=\s*\{", text, re.M):
                    _game_objects[cat].add(m.group(2))
            else:
                for m in re.finditer(r"^([\w.]+)\s*=\s*\{", text, re.M):
                    _game_objects[cat].add(m.group(1))
    # 额外收录：
    #   a) 全 game（common + events）中"关键词式"定义的 scripted_effect/trigger——
    #      CK3 允许 scripted_effect / scripted_trigger 定义在任意 .txt 顶层
    #      （原版 birth_events.txt 等大量先例），故只扫 common/scripted_effects 会漏。
    #   b) has_trait = X 实际使用（trait 别名，见上）。
    for sub in ("common", "events"):
        d = os.path.join(GAME_PATH, sub)
        if not os.path.isdir(d):
            continue
        for dirpath, _, fns in os.walk(d):
            for fn in fns:
                if not fn.endswith(".txt"):
                    continue
                p = os.path.join(dirpath, fn)
                try:
                    with open(p, encoding="utf-8-sig", errors="replace") as f:
                        t = f.read()
                except OSError:
                    continue
                for m in re.finditer(r"has_trait\s*=\s*([\w]+)", t):
                    _game_objects["trait"].add(m.group(1))
                for m in re.finditer(r"scripted_effect\s+([\w.]+)\s*=\s*\{", t):
                    _game_objects["effect"].add(m.group(1))
                for m in re.finditer(r"scripted_trigger\s+([\w.]+)\s*=\s*\{", t):
                    _game_objects["trigger"].add(m.group(1))
    # c) 引擎内建名字（无定义文件，但引擎接受）
    _game_objects["trigger"] |= ENGINE_BUILTIN_TRIGGERS
    _game_objects["effect"] |= ENGINE_BUILTIN_EFFECTS
    return _game_objects


# ---------- 1. 编码 / BOM ----------
def check_bom(path):
    """校验文件头是否为 EF BB BF。"""
    try:
        with open(path, "rb") as f:
            head = f.read(3)
    except OSError as e:
        err(path, 1, f"无法读取文件: {e}")
        return False
    if head == b"\xef\xbb\xbf":
        return True
    err(path, 1, "缺少 UTF-8 BOM（应包含 EF BB BF 头）。中文会乱码、本地化不加载。")
    return False


def fix_bom(path):
    """为缺失 BOM 的文件补上 BOM。"""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        err(path, 1, f"无法读取文件: {e}")
        return
    if data[:3] == b"\xef\xbb\xbf":
        return  # 已有
    with open(path, "wb") as f:
        f.write(b"\xef\xbb\xbf")
        f.write(data)
    # 修复后重新校验编码
    warnings.append(f"{rel(path)}:1  [已自动补 BOM]")


# ---------- 2. 括号配对 ----------
def check_braces(path, text):
    """检查 {} 配对。跳过字符串 "..." 与 # 注释。"""
    # 预处理：去除行注释（# 到行尾），但要保留字符串内部的 # 不受影响。
    lines = text.splitlines()
    stack = []  # 存 (行号, 括号类型)
    for i, raw in enumerate(lines, start=1):
        line = raw
        # 去除行内注释：找到未被引号包围的 #
        in_str = False
        cleaned = []
        j = 0
        while j < len(line):
            ch = line[j]
            if in_str:
                cleaned.append(ch)
                if ch == "\\":
                    cleaned.append(line[j + 1]) if j + 1 < len(line) else None
                    j += 2
                    continue
                if ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                    cleaned.append(ch)
                elif ch == "#":
                    break  # 注释，截断
                else:
                    cleaned.append(ch)
            j += 1
        line = "".join(cleaned)

        for ch in line:
            if ch == "{":
                stack.append((i, "{"))
            elif ch == "}":
                if not stack:
                    err(path, i, "多余的右花括号 }")
                    continue
                stack.pop()
    for ln, brace in stack:
        err(path, ln, f"未闭合的 {{（缺少对应 }}）")


# ---------- 3. 本地化格式 ----------
def check_localization(path, text):
    lines = text.splitlines()
    lang_header_found = False
    for i, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if LOC_LANG_RE.match(line):
            lang_header_found = True
            continue
        # 键值行
        m = LOC_KEY_RE.match(raw)
        if m:
            key, _idx, val = m.groups()
            # 检查左引号开头的翻译是否配对（跳过转义）
            # 这里已通过正则捕获，基本格式正确
            continue
        # 非注释、非键值、非语言头 → 格式可疑
        # 可能是空行或括号，不做过度报错
        if line in ("{", "}", "} {"):
            continue
        # 否则提示（本地化通常每行一个键值）
        # 仅当看起来像"key: idx"却缺引号时报警
        if re.match(r"^\s*[\w_.\-\u4e00-\u9fff]+:\d+\s+[^\"]", raw):
            err(path, i, f"本地化键值缺少双引号包裹: {line}")
        elif ":" in line and '"' not in line and not line.startswith("("):
            # 可能是遗漏格式，给警告
            pass
    if not lang_header_found:
        err(path, 1, "本地化文件缺少语言头（l_english: / l_simp_chinese:）")


# ---------- 4. 缩进规范 ----------
# 这些目录有原版特定格式，跳过缩进规范检查
INDENT_SKIP_DIRS = {"dna_data"}


def check_indent(path, text, is_txt):
    if any(f"/{d}/" in path.replace("\\", "/") for d in INDENT_SKIP_DIRS):
        return
    lines = text.splitlines()
    for i, raw in enumerate(lines, start=1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        lead = raw[: len(raw) - len(raw.lstrip())]
        if is_txt:
            # common 脚本用 Tab；缩进不能出现空格
            if " " in lead:
                warn(path, i, "脚本文件缩进使用了空格（应使用 Tab）")
        else:
            # 本地化 .yml 用空格（1 空格缩进）；出现 Tab 则警告
            if "\t" in lead:
                warn(path, i, "本地化文件缩进使用了 Tab（应使用空格）")


# ---------- 5/6. 命名规范 & 覆盖标记（启发式） ----------
# 这些目录的顶层键名有原版约定，不做 ftr_ 前缀强制检查
NAMING_SKIP_DIRS = {
    "defines",                      # 大写常量块，如 NCharacterOpinion
    "customizable_localization",    # 键名与 custom loc 块名对应
    "trigger_localization",         # 键名须与 trigger 名一致
    "effect_localization",          # 键名须与 effect 名一致
    "dna_data", "dynasties", "dynasty_houses", "culture", "lifestyle_perks",
}


def check_naming_and_override(path, text):
    """对 common 脚本做启发式检查：顶层对象是否 ftr_ 前缀，覆盖块是否有 OVERRIDE 标记。"""
    rel_path = path.replace("\\", "/")
    # 跳过有原版键约定的目录
    if any(f"/{d}/" in rel_path for d in NAMING_SKIP_DIRS):
        return
    # on_action 挂载点文件：其顶层键名遵循原版挂载点，走追加合并语义，单独豁免
    is_on_action_file = "/on_action/" in rel_path

    # 收集所有顶层对象定义行
    top_objs = []
    for i, raw in enumerate(text.splitlines(), start=1):
        m = TOP_OBJ_RE.match(raw)
        if m and m.group("indent") == "":
            name = m.group("name")
            top_objs.append((i, name))

    # 文件内任意位置有 OVERRIDE 标记 → 视为覆盖文件，整体跳过命名检查
    is_override_file = (
        OVERRIDE_BLOCK_MARK in text or OVERRIDE_LINE_MARK in text
    )
    # 事件文件（含 namespace 声明）跳过命名前缀检查
    is_events_file = bool(NS_RE.match(text.splitlines()[0])) if text.splitlines() else False

    for ln, name in top_objs:
        if name in ALLOW_NO_PREFIX_KEYS:
            continue
        if is_override_file or is_events_file:
            continue
        # on_action 挂载点：沿用原版名（追加合并语义），豁免前缀与 override
        if is_on_action_file and name in VANILLA_ON_ACTION_HOOKS:
            continue
        # 大写 FTR_ 前缀视为合法；小写 ftr_ 前缀合法
        if name.lower().startswith("ftr_"):
            continue
        # 无前缀 → 提示
        warn(
            path, ln,
            f"顶层对象 '{name}' 无 ftr_ 前缀。新增内容应加 ftr_ 前缀；"
            "覆盖原版请用 ###### OVERRIDE ###### 标记包裹。",
        )


# ---------- 7. 事件 namespace ----------
def check_namespace(path, text):
    if not path.endswith("_events.txt"):
        return
    first = text.splitlines()
    # namespace 必须在文件较前位置（前 20 行内）
    for i, raw in enumerate(first[:20], start=1):
        m = NS_RE.match(raw)
        if m:
            return
    # 找不到 namespace → 检查是否定义了事件
    if re.search(r"^\s*[\w]+\.\d+\s*=\s*\{", text, re.M):
        err(path, 1, "事件文件未声明 namespace（应在文件顶部写 namespace = xxx）")


# ---------- 8. 决议 ai_check_interval / ai_goal ----------
def check_decision(path, text):
    if not path.endswith(".txt") or "decisions" not in path.replace("\\", "/"):
        return
    # 解析顶层决议块，检查每个块是否含 ai_check_interval 或 ai_goal
    lines = text.splitlines()
    in_block = None       # 当前块名
    block_start = 0
    depth = 0
    has_ai = False
    for i, raw in enumerate(lines, start=1):
        stripped = raw.lstrip()
        m = TOP_OBJ_RE.match(raw)
        if m and m.group("indent") == "":
            if depth == 0:
                # 新顶层对象开始
                if in_block and not has_ai:
                    warn(path, block_start, f"决议/对象 '{in_block}' 未写 ai_check_interval 或 ai_goal")
                in_block = m.group("name")
                block_start = i
                depth = 1
                has_ai = False
                continue
            else:
                # 顶层对象嵌套：前一个决议缺 }，后面的决议被吞进上一对象块内。
                # 实证：ease/investigate/use_leverage 三个决议互相嵌套致全部失效。
                err(path, i,
                    f"顶层决议 '{m.group('name')}' 出现在上一决议块内"
                    f"（上一决议 '{in_block}' 缺对应 }}）—— 对象互相嵌套会导致后续决议失效")
                in_block = m.group("name")
                block_start = i
                depth = 1
                has_ai = False
                continue
        if depth > 0:
            depth += raw.count("{") - raw.count("}")
            if "ai_check_interval" in raw or "ai_goal" in raw:
                has_ai = True
            if depth == 0:
                if in_block and not has_ai:
                    warn(path, block_start, f"决议/对象 '{in_block}' 未写 ai_check_interval 或 ai_goal")
                in_block = None
                depth = 0


# ---------- 9A. 引用一致性检查（语义级） ----------
# 检查 mod 脚本是否引用了不存在的对象名（trait / law / effect / trigger / value）。
# 需要 --game-path 提供原版游戏目录；未提供则跳过。

# 已知不存在的 trait（历史踩坑记录）
KNOWN_BAD_TRAITS = {"indecisive", "merciful", "loyal_1", "loyal_2", "loyal_3"}

# 已知非法/不存在的关键字（历史踩坑记录）
KNOWN_BAD_KEYS = {
    "has_army",            # 不存在，应使用 max_military_strength > 0
    "start_story",         # 不存在，应使用 create_story
    "inline_script",       # 不存在
    "xor",                 # 不存在（区分大小写，脚本里多为大写 XOR）
}


# 收集整个 mod 的关键词式 scripted_effect/trigger 定义（缓存一次，供每文件检查复用）
_mod_defined = None     # {"effect": set, "trigger": set, ...}
_mod_scope_values = None  # save_scope_value_as 的动态作用域值名集合


def collect_mod_definitions():
    """扫描整个 mod（common + events + gui 目录）中所有可复用定义。

    注意：CK3 允许 scripted_effect / scripted_trigger 以关键词形式
    （`scripted_effect NAME = {`）定义在**任意** .txt 顶层 —— 原版
    birth_events.txt / kurultai_task_events.txt 等都有先例。因此收集定义
    不能只看 common/scripted_effects 与 common/scripted_triggers。
    本函数同时收集 save_scope_value_as 的动态作用域值名（见 ENGINE_BUILTIN_VALUES）。
    """
    global _mod_defined, _mod_scope_values
    if _mod_defined is not None:
        return _mod_defined
    defined = {"effect": set(), "trigger": set(), "value": set(),
               "trait": set(), "law": set()}
    scope_values = set()
    for sub in ("common", "events"):
        base = os.path.join(ROOT, sub)
        if not os.path.isdir(base):
            continue
        for dirpath, _, fns in os.walk(base):
            for fn in fns:
                if not fn.endswith(".txt"):
                    continue
                try:
                    with open(os.path.join(dirpath, fn), encoding="utf-8-sig",
                              errors="replace") as f:
                        t = f.read()
                except OSError:
                    continue
                # 关键词式定义（可出现在任意 txt 顶层）
                for m in re.finditer(r"scripted_effect\s+([\w.]+)\s*=\s*\{", t):
                    defined["effect"].add(m.group(1))
                for m in re.finditer(r"scripted_trigger\s+([\w.]+)\s*=\s*\{", t):
                    defined["trigger"].add(m.group(1))
                # 目录式定义（common/traits、common/laws、common/scripted_effects、
                # common/scripted_triggers 等分组块）
                rel = os.path.relpath(dirpath, ROOT).replace("\\", "/")
                if "common/traits" in rel:
                    for m in re.finditer(r"^(\s*)([\w.]+)\s*=\s*\{", t, re.M):
                        defined["trait"].add(m.group(2))
                if "common/laws" in rel:
                    for m in re.finditer(r"^(\s*)([\w.]+)\s*=\s*\{", t, re.M):
                        defined["law"].add(m.group(2))
                if "common/scripted_effects" in rel:
                    for m in re.finditer(r"^(\s*)([\w.]+)\s*=\s*\{", t, re.M):
                        defined["effect"].add(m.group(2))
                if "common/scripted_triggers" in rel:
                    for m in re.finditer(r"^(\s*)([\w.]+)\s*=\s*\{", t, re.M):
                        defined["trigger"].add(m.group(2))
                # save_scope_value_as 动态作用域值名
                for m in re.finditer(r"save_scope_value_as\s*=\s*\{[^}]*name\s*=\s*([\w.]+)",
                                     t, re.S):
                    scope_values.add(m.group(1))
    # 目录式 script_values 值（NAME = 数字/公式，无花括号）
    sv_dir = os.path.join(ROOT, "common", "script_values")
    if os.path.isdir(sv_dir):
        for fn in os.listdir(sv_dir):
            if not fn.endswith(".txt"):
                continue
            try:
                with open(os.path.join(sv_dir, fn), encoding="utf-8-sig",
                          errors="replace") as f:
                    t = f.read()
            except OSError:
                continue
            for m in re.finditer(r"^([\w.]+)\s*=\s*[^\{]", t, re.M):
                defined["value"].add(m.group(1))
    _mod_defined = defined
    _mod_scope_values = scope_values
    return defined


def check_reference(path, text):
    """检查 mod 脚本中的对象引用是否在游戏/本 mod 白名单内。"""
    if not GAME_PATH:
        return
    objs = load_game_objects()
    if objs is None:
        return
    mod_defined = collect_mod_definitions()

    # 本文件内 save_scope_value_as 名（读入文本中 `name = X` 行）——
    # 这些是动态作用域值，不是 script value，绝不能当"未定义 script value"报错。
    file_scope_values = set(_mod_scope_values or ())
    lines = text.splitlines()
    for i, raw in enumerate(lines, start=1):
        # has_trait = X
        for m in re.finditer(r"has_trait\s*=\s*([\w]+)", raw):
            name = m.group(1)
            if name in KNOWN_BAD_TRAITS:
                err(path, i, f"引用了不存在的特质 '{name}'")
            elif name not in objs["trait"] and name not in mod_defined["trait"]:
                err(path, i, f"特质 '{name}' 不在游戏/本 mod traits 白名单中（疑似拼写错误）")
        # has_realm_law / has_title_law = X
        for m in re.finditer(r"has_realm_law\s*=\s*([\w]+)", raw):
            name = m.group(1)
            if name not in objs["law"] and name not in mod_defined["law"]:
                err(path, i, f"王国法律 '{name}' 不在游戏/本 mod laws 白名单中")
        for m in re.finditer(r"has_title_law\s*=\s*([\w]+)", raw):
            name = m.group(1)
            if name not in objs["law"] and name not in mod_defined["law"]:
                err(path, i, f"头衔法律 '{name}' 不在游戏/本 mod laws 白名单中")
        # 引用 scripted effect：xxx_effect（keyword 定义 / 目录定义 / 引擎内建）
        for m in re.finditer(r"\b([\w]+_effect)\s*=\s*yes", raw):
            name = m.group(1)
            if name not in objs["effect"] and name not in mod_defined["effect"]:
                err(path, i, f"脚本效果 '{name}' 未定义（不在游戏/本 mod scripted_effects 中）")
        # 引用 scripted trigger：xxx_trigger
        for m in re.finditer(r"\b([\w]+_trigger)\s*=\s*yes", raw):
            name = m.group(1)
            if name not in objs["trigger"] and name not in mod_defined["trigger"]:
                err(path, i, f"脚本条件 '{name}' 未定义（不在游戏/本 mod scripted_triggers 中）")
        # script value 引用（var: 除外）
        for m in re.finditer(r"\b(ftr_[a-z0-9_]+_value)\b", raw):
            name = m.group(1)
            # save_scope_value_as 动态作用域值名不是 script value
            if name in file_scope_values:
                continue
            if name not in objs["value"] and name not in mod_defined["value"]:
                err(path, i, f"脚本值 '{name}' 未定义（不在游戏/本 mod script_values 中）")
        # 已知非法关键字
        low = raw.lower()
        for bad in KNOWN_BAD_KEYS:
            if re.search(r"\b" + re.escape(bad) + r"\b", low):
                if bad == "start_story" or bad == "has_army" or bad == "inline_script":
                    err(path, i, f"使用了不存在的关键字 '{bad}'")


# ---------- 9B. 已知非法模式检查（语义级） ----------
def check_bad_patterns(path, text):
    """检查历史踩坑的非法写法，即使括号/命名校验通过也报错。"""
    lines = text.splitlines()
    for i, raw in enumerate(lines, start=1):
        # 1) send_option 的 starts_enabled 必须是块或省略，不能是 yes
        if re.search(r"starts_enabled\s*=\s*yes\b", raw):
            err(path, i, "send_option 的 starts_enabled 不接受 yes，应省略或用块/条件")
        # 2) send_interface_message 的 type 用 msg_generic 非法
        if re.search(r"type\s*=\s*msg_generic\b", raw):
            err(path, i, "send_interface_message 的 type 'msg_generic' 不存在，应使用事件消息类型")
        # 3) start_scheme 的 target 应改为 target_character
        if re.search(r"start_scheme\s*=\s*\{", raw):
            for m in re.finditer(r"\btarget\s*=\s*(scope:[\w.]+)", raw):
                err(path, i, "start_scheme 应使用 target_character = scope:X（target 无效）")
        # 4) modifier 里的 years 非法（持续时间由 add_character_modifier 提供）
        if re.search(r"^\s*(monthly_gold|monthly_prestige|monthly_piety|health)\s*=\s*\d+", raw) and \
           re.search(r"years\s*=", raw):
            # 仅当同文件出现 modifier 属性 + years 混排时才提示（粗粒度）
            pass
        # 以下为本次排错新增的启发式检测：先剔除行注释后再匹配，避免注释内文字误报。
        #   CK3 无块注释；`#` 出现即注释到行尾。带引号的字符串内不出现这些词即可。
        code = raw.split("#", 1)[0]
        # 5) 常见拼写：scop: / rooot 等（应写 scope:）
        for m in re.finditer(r"\bscop:\s*[\w.]+", code):
            err(path, i, f"疑似拼写错误 'scop:'（应写 'scope:'）: {m.group(0)}")
        # 6) 无效资金效果 change_gold（引擎无此效果；实证 councillor/decision 曾误用报错）
        if re.search(r"\bchange_gold\s*=", code):
            err(path, i, "change_gold 不是有效效果（应为 add_gold / transfer_gold）")
        # 7) scripted_effect / scripted_trigger 定义必须顶格；缩进内出现意味着被引擎忽略
        if re.match(r"^\t+scripted_(effect|trigger)\s+", raw):
            warn(path, i, "scripted_effect/trigger 定义应顶格写在文件顶层（缩进内定义会被引擎忽略）")


# ---------- 9D. 引擎语义陷阱（error.log 实证，9C 之前先跑） ----------
# 以下写法都能过括号/命名检查，但引擎会报错或功能静默失效，故在此专项拦截。
# 依据：2026-09 一次完整 error.log 排错（4.6 万条 ftr_ 相关报错）的根因归纳。

EVENT_DEF_RE = re.compile(r"^(?P<name>[\w]+\.[\d]+)\s*=\s*\{\s*$")
RL_WEIGHT_RE = re.compile(r"^(?P<key>[^\s{}=]+)\s*=\s*\{")
NUMERIC_RE = re.compile(r"^\d+(?:\.\d+)?$")

# 允许保留的孤儿事件（预留 / 手动调试入口，需在源码注释里写明用途）。
# 现为空集：原先登记的手动调试入口 ftr_court_struggle.0510（共治反击）已于 2026-09 彻底移除，
# 其职能由 03 的 ftr_diarchy_backer_lobby_pk_effect（党羽游说对垒）承接。
ORPHAN_EVENT_ALLOW = set()

# weak scope（var:X ?= { }）内不被支持的变量操作
WEAK_SCOPE_VAR_OPS = (
    "is_target_in_variable_list",
    "add_to_variable_list",
    "remove_from_variable_list",
    "variable_list_size",
    "has_variable_list",
)


def _code(line):
    """去掉行注释与字符串内容，只留可解析的花括号/关键字骨架。"""
    out = []
    in_str = False
    for ch in line:
        if ch == '"':
            in_str = not in_str
            continue
        if ch == "#" and not in_str:
            break
        if not in_str:
            out.append(ch)
    return "".join(out)


def _block_span(lines, start):
    """从 start 行（含 '{'）起找到配对 '}' 所在行号（0-based）。"""
    depth = 0
    opened = False
    for i in range(start, len(lines)):
        for ch in _code(lines[i]):
            if ch == "{":
                depth += 1
                opened = True
            elif ch == "}":
                depth -= 1
        if opened and depth <= 0:
            return i
    return len(lines) - 1


# ---------- 9C-bis. 1.20 生效的写法约束 ----------
# 1.20 移除了若干枚举值、把教义承载体由 faith 改为 rite、并给法律引入强制字段。
# 这些旧写法能过括号与命名检查，但会被引擎忽略或行为异常，故专项拦截。

_LAW_TOP_RE = re.compile(r"^([a-zA-Z_][\w]*)\s*=\s*\{\s*$")

_FAITH_DOCTRINE_MIGRATION = (
    (r"\bfaith\s*=\s*\{[^{}]*\bhas_doctrine\s*=",
     "faith = { has_doctrine = ... }", "rite = { rite_has_doctrine = ... }"),
    (r"\bfaith\s*=\s*\{[^{}]*\btrait_is_sin\s*=",
     "faith = { trait_is_sin = ... }", "rite = { trait_is_sin_rite = ... }"),
)


def check_120_rules(path, text):
    """1.20 起生效的写法约束（旧写法已失效）。"""
    rp = rel(path).replace("\\", "/")
    lines = text.splitlines()

    # 1) government_allows = administrative：该枚举值已被移除，判定恒为假
    for i, raw in enumerate(lines, start=1):
        if re.search(r"government_allows\s*=\s*administrative\b", raw.split("#", 1)[0]):
            err(path, i,
                "government_allows = administrative 已失效"
                "（1.20 已从 government_rules 枚举移除），"
                "应改用 government_has_mechanic = administrative")

    # 2) faith 作用域读教义：1.20 起教义由 rite 承载
    for pat, old, new in _FAITH_DOCTRINE_MIGRATION:
        for m in re.finditer(pat, text, re.S):
            ln = text.count("\n", 0, m.start()) + 1
            warn(path, ln, f"{old} 已不推荐（1.20 教义改由 rite 承载），应改用 {new}")

    # 3) 法律：扁平顶层条目 + 强制 law_group_type
    if rp.startswith("common/laws/") and not rp.endswith(".info"):
        for i, raw in enumerate(lines, start=1):
            m = _LAW_TOP_RE.match(raw)
            if not m:
                continue
            body = "\n".join(lines[i - 1:_block_span(lines, i - 1) + 1])
            if not re.search(r"^\s*law_group_type\s*=", body, re.M):
                warn(path, i,
                      f"法律 '{m.group(1)}' 缺 law_group_type（1.20 强制字段；"
                      f"旧式「组内嵌套」写法已失效，应改为扁平定义并补 index）")

    # 4) 法律组：common/law_groups/，组定义应提供 default
    if rp.startswith("common/law_groups/") and not rp.endswith(".info"):
        for i, raw in enumerate(lines, start=1):
            m = _LAW_TOP_RE.match(raw)
            if not m:
                continue
            body = "\n".join(lines[i - 1:_block_span(lines, i - 1) + 1])
            if not re.search(r"^\s*default\s*=", body, re.M):
                warn(path, i, f"法律组 '{m.group(1)}' 未提供 default = <law>")

    # 5) 选举：electors / candidates 须包 character_sets
    #    旧的 add = { } 会被引擎判为 Unknown token，整段静默失效（无选民 / 无候选人）
    if rp.startswith("common/succession_election/") and not rp.endswith(".info"):
        for i, raw in enumerate(lines, start=1):
            m = re.match(r"^\s*(electors|candidates)\s*=\s*\{\s*$", raw)
            if not m:
                continue
            body = "\n".join(lines[i - 1:_block_span(lines, i - 1) + 1])
            if "character_sets" not in body:
                err(path, i,
                    f"{m.group(1)} 缺 character_sets —— 1.20 起须写 "
                    f"{m.group(1)} = {{ character_sets = {{ <具名键> = {{ type = ... }} }} }}")

    # 6) destroy_title 须在角色域执行，标题作参数
    for i, raw in enumerate(lines, start=1):
        if re.search(r"\bdestroy_title\s*=\s*this\b", _code(raw)):
            warn(path, i, "destroy_title = this 在标题域无效（须在角色域执行），"
                          "应改为 <角色> = { destroy_title = <标题> }")

    # 7) add_gold 以 subtract / 负值扣金 → 引擎报错，应改用 remove_gold
    for i, raw in enumerate(lines, start=1):
        c = _code(raw)
        if not re.search(r"\badd_gold\s*=", c):
            continue
        body = ("\n".join(lines[i - 1:_block_span(lines, i - 1) + 1])
                if c.rstrip().endswith("{") else c)
        if re.search(r"\bsubtract\s*=", body) or re.search(r"add_gold\s*=\s*-\s*\d", body):
            warn(path, i, "add_gold 以 subtract / 负值扣金会触发引擎报错："
                          "纯扣减改用 remove_gold，转给他人改用 pay_short_term_gold / pay_long_term_gold")

    # 8) add_opinion 的 target 不能是自己
    for i, raw in enumerate(lines, start=1):
        if not re.search(r"\badd_opinion\s*=\s*\{", _code(raw)):
            continue
        body = "\n".join(lines[i - 1:_block_span(lines, i - 1) + 1])
        if re.search(r"^\s*target\s*=\s*this\b", body, re.M):
            warn(path, i, "add_opinion 的 target = this 是自我加好感，会被引擎拒绝")

    # 9) 手写的「扣一方 + 加另一方」配对 → 应改用原版转账接口
    for i, raw in enumerate(lines):
        m = re.search(r"\bremove_gold\s*=\s*([A-Za-z_][\w.]*|\d+(?:\.\d+)?)\s*\}?\s*$", _code(raw))
        if not m:
            continue
        window = "\n".join(_code(x) for x in lines[i + 1:i + 4])
        if re.search(r"\badd_gold\s*=\s*" + re.escape(m.group(1)) + r"\s*\}?\s*$", window, re.M):
            warn(path, i + 1,
                 "手写「扣金 + 付金」配对应改用 pay_short_term_gold / pay_long_term_gold"
                 "（在付款者作用域执行，target 为收款者）")


def check_engine_traps(path, text):
    """引擎语义陷阱：random_list 动态权重 / 事件块结构 / 域规则 / weak scope。"""
    p = path.replace("\\", "/")
    lines = text.splitlines()

    # 1) random_list 的权重槽必须是数值字面量
    for i, raw in enumerate(lines):
        if not re.search(r"\brandom_list\s*=\s*\{", _code(raw)):
            continue
        end = _block_span(lines, i)
        depth = 0
        for j in range(i, end + 1):
            if j > i and depth == 1:
                m = RL_WEIGHT_RE.match(lines[j].lstrip())
                if m and not NUMERIC_RE.match(m.group("key")):
                    err(path, j + 1,
                        f"random_list 权重 '{m.group('key')}' 不是数值字面量 —— 引擎会在加载期 "
                        "PostValidate 失败并判该列表无有效选项，整个分支静默失效；"
                        "动态概率请改 random = { chance = … } + if 互补 guard（见 03 §13.3）")
            depth += _code(lines[j]).count("{") - _code(lines[j]).count("}")

    # 2) 事件块：trigger 只能一份；非 hidden 事件必须有 desc
    if p.endswith("_events.txt"):
        for i, raw in enumerate(lines):
            m = EVENT_DEF_RE.match(raw)
            if not m:
                continue
            end = _block_span(lines, i)
            depth = 0
            trigger_count = 0
            has_desc = False
            is_hidden = False
            for j in range(i, end + 1):
                code = _code(lines[j]).strip()
                if j > i and depth == 1:
                    if re.match(r"^trigger\s*=\s*\{", code):
                        trigger_count += 1
                    if re.match(r"^desc\s*=", code):
                        has_desc = True
                    if re.match(r"^hidden\s*=\s*yes", code):
                        is_hidden = True
                depth += _code(lines[j]).count("{") - _code(lines[j]).count("}")
            if trigger_count > 1:
                err(path, i + 1,
                    f"事件 '{m.group('name')}' 定义了 {trigger_count} 份 trigger 块 —— 引擎只认第一份并报 "
                    "\"There is more than one '_Trigger' defined\"，第二份的条件会被静默丢弃")
            if not has_desc and not is_hidden:
                err(path, i + 1,
                    f"事件 '{m.group('name')}' 缺少 desc（引擎报 \"is missing a desc\"；hidden = yes 的事件除外）")

    # 3) on_action 块：trigger / effect 各只能一份
    if "/on_action/" in p:
        for i, raw in enumerate(lines):
            m = TOP_OBJ_RE.match(raw)
            if not m or m.group("indent") != "":
                continue
            end = _block_span(lines, i)
            depth = 0
            counts = {"trigger": 0, "effect": 0}
            for j in range(i, end + 1):
                code = _code(lines[j]).strip()
                if j > i and depth == 1:
                    for key in counts:
                        if re.match(r"^" + key + r"\s*=\s*\{", code):
                            counts[key] += 1
                depth += _code(lines[j]).count("{") - _code(lines[j]).count("}")
            for key, n in counts.items():
                if n > 1:
                    err(path, i + 1,
                        f"on_action '{m.group('name')}' 定义了 {n} 份 {key} 块 —— 引擎报 "
                        f"\"There is more than one '{key}' defined\"；追加回调请用 on_actions = {{ 子钩子 }}")

    # 4) custom_tooltip / custom_description 内不能写 trigger = { }
    for i, raw in enumerate(lines):
        m = re.search(r"\b(custom_tooltip|custom_description)\s*=\s*\{", _code(raw))
        if not m:
            continue
        end = _block_span(lines, i)
        body = "".join(_code(lines[j]) for j in range(i, end + 1))
        if re.search(r"\btrigger\s*=\s*\{", body):
            err(path, i + 1,
                f"{m.group(1)} 内不能写 trigger = {{ }}：效果域须外套 if = {{ limit = {{ }} }}；"
                "判定域（is_valid / is_shown / limit / send_option.is_valid）直接裸写触发器（见 03 §7.1）")

    # 5) weak scope（var:X ?= { }）内不能做变量操作
    for i, raw in enumerate(lines):
        if not re.search(r"var:[\w.]+\s*\?=\s*\{", _code(raw)):
            continue
        end = _block_span(lines, i)
        body = "".join(_code(lines[j]) for j in range(i, end + 1))
        for op in WEAK_SCOPE_VAR_OPS:
            if re.search(r"\b" + op + r"\b", body):
                warn(path, i + 1,
                     f"var:… ?= {{ }} 拿到的是 weak scope，不能做变量操作（{op}，引擎报 "
                     "\"This scope doesn't support variables\"）；已用 has_variable 守卫时改用强引用 "
                     "var:X = { }（原版通用写法），否则先 ?= { save_scope_as = tmp } 固化再操作")
                break


# ---------- 9F. 1.21 改名/移除的标识符（静默失效，必须拦截） ----------
# 依据：CK3 1.21 把「发展度」整体换成「繁荣」，并重命名/移除了若干县域与税类修正。
# 旧名不会报错，只是效果归零或条件恒假，因此必须在提交前静态拦截。
# 完整对照表见 AGENTS.md §1.2、document/04、document/03 §5.5。
_121_RENAMED = [
    # (旧名, 匹配正则, 新名说明)
    ("development_level", r"\bdevelopment_level\b", "prosperity_level"),
    ("development_growth_factor", r"\bdevelopment_growth_factor\b", "prosperity_growth_factor"),
    ("change_development_level", r"\bchange_development_level\b", "change_prosperity_level"),
    ("affected_by_development", r"\baffected_by_development\b", "affected_by_prosperity"),
    ("county_opinion_add", r"(?<![A-Za-z0-9_])county_opinion_add\b", "popular_opinion_add"),
    ("different_faith_county_opinion_mult", r"\bdifferent_faith_county_opinion_mult\b",
     "different_faith_popular_opinion_mult"),
    ("monthly_county_control_growth_factor", r"\bmonthly_county_control_growth_factor\b",
     "monthly_control_change_mult（或 _when_above_baseline_mult / _when_below_baseline_mult）"),
    ("tax_mult", r"(?<![A-Za-z0-9_])tax_mult(?![A-Za-z0-9_])",
     "all_tax_mult（或按税类 *_tax_mult）"),
    ("monthly_income_per_piety_level", r"\bmonthly_income_per_piety_level\b",
     "generic_tax_per_piety_level"),
    ("county_modifier_development_negative", r"\bcounty_modifier_development_negative\b",
     "county_modifier_prosperity_negative"),
    ("add_clan_unity_interaction_effect", r"\badd_clan_unity_interaction_effect\b",
     "add_house_unity_interaction_effect"),
    ("has_ongoing_construction", r"\bhas_ongoing_construction\b",
     "has_ongoing_holding_construction / has_ongoing_trade_post_construction"),
]

_121_RENAMED_RE = [(name, re.compile(pat), new) for name, pat, new in _121_RENAMED]


def check_121_renames(path, text):
    """1.21 已改名/移除的标识符仍被使用 → Error（旧名静默失效）。"""
    for i, raw in enumerate(text.splitlines(), start=1):
        code = _code(raw)
        if not code.strip():
            continue
        for name, rx, new in _121_RENAMED_RE:
            if rx.search(code):
                err(path, i,
                    f"1.21 已改名/移除：{name} —— 旧名静默失效，应改用 {new}")


# ---------- 9E. 孤儿事件（全局，仅在校验整个 mod 时跑） ----------
def check_orphan_events(root):
    """事件定义了但全 mod 无人引用 → 警告（引擎亦会在加载期报 orphaned）。"""
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in (".git", "document", "localization", "tools", "node_modules")]
        for fn in filenames:
            if fn.endswith((".txt", ".gui")):
                files.append(os.path.join(dirpath, fn))

    texts = {}
    for f in files:
        try:
            with open(f, encoding="utf-8-sig", errors="replace") as fh:
                texts[f] = fh.read()
        except OSError:
            continue

    defs = {}
    for f, t in texts.items():
        for i, line in enumerate(t.splitlines(), start=1):
            m = EVENT_DEF_RE.match(line)
            if m:
                defs[m.group("name")] = (f, i)

    refs = set()
    for t in texts.values():
        for line in t.splitlines():
            if EVENT_DEF_RE.match(line):
                continue          # 定义行不算引用
            code = _code(line)
            for m in re.finditer(r"\b([\w]+\.[\d]+)\b", code):
                refs.add(m.group(1))

    for eid, (f, ln) in sorted(defs.items()):
        if eid in refs or eid in ORPHAN_EVENT_ALLOW:
            continue
        warn(f, ln,
             f"事件 '{eid}' 无人触发（孤儿事件）：全 mod 无 trigger_event / on_action / random_events 引用。"
             "确认无用请删除（含其本地化键）；属预留或手动调试入口请加入 ORPHAN_EVENT_ALLOW 并注释说明")


# ---------- 9C. GUI 语义检查 ----------
# 检查 .gui 文件中的常见错误（data function 不存在、非法类型/属性）。
# CK3 GUI 常见坑（历史踩坑记录）：
#   - data function Custom() / CustomDescription() 不存在 → 应 ScriptValue / Var(...).GetValue
#   - ScriptValue('x') 要求 x 是 script value 定义
#   - 角色变量读取用 Var('x').Char（window_situation_list 范式）
#   - GetValue|N 用于列表，返回数值/列表元素（角色需 datamodel+item）
#   - text 是属性不是类型 → 文本块应为 text_single / text_block
#   - gridbox 不支持 datamodel 列表 → 应用 fixedgridbox（datamodel_wrap + addcolumn/addrow）

def check_gui(path, text):
    # 加载 script_values 白名单（game + mod），用于判断 ScriptValue 引用是否合法
    sv_known = set()
    if GAME_PATH:
        gd = os.path.join(GAME_PATH, "common", "script_values")
        if os.path.isdir(gd):
            for fn in os.listdir(gd):
                if fn.endswith(".txt"):
                    try:
                        with open(os.path.join(gd, fn), encoding="utf-8-sig",
                                  errors="replace") as f:
                            t = f.read()
                    except OSError:
                        continue
                    for m in re.finditer(r"^([\w.]+)\s*=", t, re.M):
                        sv_known.add(m.group(1))
    md = os.path.join(ROOT, "common", "script_values")
    if os.path.isdir(md):
        for fn in os.listdir(md):
            if fn.endswith(".txt"):
                try:
                    with open(os.path.join(md, fn), encoding="utf-8-sig",
                              errors="replace") as f:
                        t = f.read()
                except OSError:
                    continue
                for m in re.finditer(r"^([\w.]+)\s*=", t, re.M):
                    sv_known.add(m.group(1))

    lines = text.splitlines()
    for i, raw in enumerate(lines, start=1):
        # 1) 不存在的 data function：Custom / CustomDescription
        if re.search(r"\.Custom\(|CustomDescription\(", raw):
            err(path, i, "GUI 不存在的 data function 'Custom'/'CustomDescription'，应使用 ScriptValue/Var(...).GetValue")
        # 2) 文本块用 text = {（text 是属性不是类型）
        if re.match(r"^\s*text\s*=\s*\{\s*$", raw):
            err(path, i, "文本块类型应为 text_single / text_block，'text' 是属性不是类型")
        # 3) gridbox 直接放 datamodel（gridbox 不支持，应用 fixedgridbox）
        if re.match(r"^\s*gridbox\s*=\s*\{", raw):
            # 仅当块内含 datamodel 时提示（检查后续若干行）
            window = "\n".join(lines[i:i + 6])
            if "datamodel" in window:
                warn(path, i, "gridbox 不支持 datamodel 列表，建议改用 fixedgridbox（datamodel_wrap + addcolumn/addrow）")
        # 4) ScriptValue('x') 的 x 必须是已定义的 script value（否则 GUI 报错）
        for m in re.finditer(r"ScriptValue\(\s*'([\w]+)'\s*\)", raw):
            name = m.group(1)
            if GAME_PATH and name not in sv_known:
                err(path, i, f"ScriptValue('{name}') 不是已定义的 script value，GUI 会报错；读取普通变量请用 Var('...').GetValue")
            elif not GAME_PATH:
                warn(path, i, f"ScriptValue('{name}') 要求该名字是已定义的 script value（用 --game-path 精确校验）")


# ---------- 9. 双语本地化键名一致性 ----------
def _normalize_loc_path(p):
    """把 _l_english / _l_simp_chinese 后缀归一化为公共键。"""
    return p.replace("_l_english", "").replace("_l_simp_chinese", "")


def collect_localization_keys(root):
    """收集每个语言目录下所有 yml 的键集合，返回归一化路径 -> {键}。"""
    eng_dir = os.path.join(root, "localization", "english")
    chi_dir = os.path.join(root, "localization", "simp_chinese")
    eng_files = {}
    chi_files = {}
    for base, store in ((eng_dir, eng_files), (chi_dir, chi_files)):
        if not os.path.isdir(base):
            continue
        for dirpath, _, files in os.walk(base):
            for fn in files:
                if not fn.endswith(".yml"):
                    continue
                full = os.path.join(dirpath, fn)
                keys = set()
                try:
                    with open(full, encoding="utf-8-sig", errors="replace") as f:
                        for line in f:
                            m = LOC_KEY_RE.match(line)
                            if m:
                                keys.add(m.group(1))
                except OSError:
                    continue
                rel_fn = os.path.relpath(full, base)
                store[_normalize_loc_path(rel_fn)] = keys
    return eng_files, chi_files


def check_bilingual(root):
    eng, chi = collect_localization_keys(root)
    all_keys = sorted(set(eng) | set(chi))
    for fn in all_keys:
        if fn not in eng or fn not in chi:
            warn("localization", 1, f"本地化文件不成对: {fn}（english/ 与 simp_chinese/ 应对应存在）")
            continue
        # 键名一致性
        missing = eng[fn] - chi[fn]
        for k in sorted(missing):
            warn(f"localization/{fn}", 1, f"简体中文缺少键: {k}（english 中有）")
        extra = chi[fn] - eng[fn]
        for k in sorted(extra):
            warn(f"localization/{fn}", 1, f"简体中文多出键: {k}（english 中无）")


# ---------- 主流程 ----------
def scan_files(targets):
    """收集待校验文件列表。targets 为空则扫描整个 mod。"""
    files = []
    # .gui 也要收集（用于 GUI 语义检查），但 BOM 不强制
    SCAN_EXT = BOM_REQUIRED_EXT | {".gui"}
    if targets:
        for t in targets:
            p = os.path.join(ROOT, t) if not os.path.isabs(t) else t
            if os.path.isfile(p):
                files.append(p)
            elif os.path.isdir(p):
                for dirpath, _, fns in os.walk(p):
                    for fn in fns:
                        ext = os.path.splitext(fn)[1].lower()
                        if ext in SCAN_EXT:
                            files.append(os.path.join(dirpath, fn))
    else:
        for sub in ("common", "events", "localization", "gui", "descriptor.mod"):
            p = os.path.join(ROOT, sub)
            if os.path.isfile(p):
                files.append(p)
                continue
            if not os.path.isdir(p):
                continue
            for dirpath, _, fns in os.walk(p):
                for fn in fns:
                    ext = os.path.splitext(fn)[1].lower()
                    if ext in SCAN_EXT or ext in {".mod"}:
                        files.append(os.path.join(dirpath, fn))
    # 去重
    return sorted(set(files))


def main():
    parser = argparse.ArgumentParser(description="For The Realm P 语言语法校验")
    parser.add_argument("targets", nargs="*", help="指定目录或文件；默认校验整个 mod")
    parser.add_argument("--fix-bom", action="store_true", help="自动为缺失 BOM 的文件补上 BOM")
    parser.add_argument("--no-naming", action="store_true", help="跳过命名/覆盖标记启发式检查")
    parser.add_argument(
        "--game-path", default="",
        help="原版游戏根目录（含 common/）。提供后启用引用一致性检查。"
             "示例：--game-path \"C:/Program Files (x86)/Steam/steamapps/common/Crusader Kings III/game\"",
    )
    parser.add_argument(
        "--no-ref", action="store_true",
        help="跳过引用一致性检查（traits/laws/effects/triggers/values 校验）",
    )
    args = parser.parse_args()

    global GAME_PATH
    GAME_PATH = args.game_path

    files = scan_files(args.targets)

    for path in files:
        ext = os.path.splitext(path)[1].lower()
        # .mod 清单 / .gui 不强制 BOM（.gui 由引擎按行解析，无需 BOM）；.txt/.yml 必须带
        if ext not in (".mod", ".gui"):
            if args.fix_bom:
                # --fix-bom：缺则补，不当作 error
                if not check_bom(path):
                    # 移除已记录的缺 BOM error，改记 warning
                    prefix = rel(path) + ":1"
                    errors[:] = [e for e in errors if not e.startswith(prefix)]
                    fix_bom(path)
            else:
                check_bom(path)
        # 重新读取（fix 后）
        try:
            with open(path, encoding="utf-8-sig", errors="replace") as f:
                text = f.read()
        except OSError:
            continue

        if ext == ".yml":
            check_localization(path, text)
            check_indent(path, text, is_txt=False)
        elif ext == ".txt":
            check_braces(path, text)
            check_indent(path, text, is_txt=True)
            check_namespace(path, text)
            check_decision(path, text)
            check_bad_patterns(path, text)
            check_engine_traps(path, text)
            check_120_rules(path, text)
            check_121_renames(path, text)
            if not args.no_naming:
                check_naming_and_override(path, text)
            if GAME_PATH and not args.no_ref:
                check_reference(path, text)
        elif ext == ".gui":
            check_braces(path, text)
            check_gui(path, text)
        elif ext == ".mod":
            check_braces(path, text)

    # 双语校验（全局，只在校验整个 mod 时跑）
    if not args.targets:
        check_bilingual(ROOT)
        check_orphan_events(ROOT)

    # 输出
    print("=" * 60)
    print(f"共扫描 {len(files)} 个文件")
    print(f"错误(Error): {len(errors)}    警告(Warning): {len(warnings)}")
    print("=" * 60)
    for e in errors:
        print(e)
    for w in warnings:
        print(w)
    print("=" * 60)

    if errors:
        print("校验未通过：存在 Error 级问题，请修复后再进入游戏验证。")
        return 1
    if warnings:
        print("校验通过（但有 Warning 级规范提示，建议处理）。")
        return 2
    print("校验通过：无语法/规范问题。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
