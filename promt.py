# -*- coding: utf-8 -*-
"""
提示词快速粘贴与长期存储工具(拆分版 · v5)

v5 新特性(在 v4 之上)
────────────────────────────────────────────────────────────
  1. 参数化模板 / 填空式提示词
     - {name}                         → 单行输入
     - {name:opt1|opt2|opt3}          → 下拉选择
     - {name:多行}/{name:multiline}   → 多行输入
     - 内置变量({clipboard}/{date}/...) 不会出现在表单,
       仍按 v4 规则在粘贴时自动展开
     - 粘贴 / 快速粘贴前检测到非内置占位符,会弹一个紧凑
       的「填写参数」对话框,填完再粘贴

  2. 评分 / 备注 / 最近使用时间
     - 表结构新增 rating, note, last_used_at(自动迁移)
     - 列表新增「评分」列,列头可排序
     - 详情面板里 5 个星星可直接点击,单选时一键改库
     - 右键菜单的「设置评分」子菜单,单条/批量都支持
     - 编辑对话框新增星星打分 + 备注多行框
     - 粘贴 / 复制时自动写入 last_used_at

  3. Ditto 风「快速粘贴」小窗
     - 默认快捷键 Ctrl+Alt+Q;紧凑布局
     - 搜索框里直接 ↑↓ 选行;Enter 粘贴;Esc 关闭
     - Ctrl+1~9 一键粘贴前 9 条
     - 自动定位到鼠标附近,自动置顶
     - 模板字段:自动弹「填写参数」对话框,填完再粘贴

  4. 观感协调:所有对话框 padding/字体/按钮宽度统一,
     评分组件 StarRating 复用于主窗 / 编辑 / 详情

  5. 快捷键:新增 quick_paster / rate_up / rate_down,
     全部可在「设置」里改键

依赖:pip install pyperclip pynput pystray pillow
运行:python prompt_paster.py
数据:~/.prompt_paster
"""

import json
import logging
import os
import re
import sqlite3
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

# ========== 依赖检查 ==========
_missing = []
try:
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import ttk, messagebox, filedialog
except Exception:
    _missing.append("tkinter(Linux 用户可执行 sudo apt install python3-tk)")
try:
    import pyperclip
except Exception:
    _missing.append("pyperclip")
try:
    from pynput import keyboard
except Exception:
    _missing.append("pynput")
try:
    import pystray
    from pystray import MenuItem as TrayItem, Menu as TrayMenu
except Exception:
    pystray = None
    TrayItem = None
    TrayMenu = None
try:
    from PIL import Image, ImageDraw
except Exception:
    Image = None
    ImageDraw = None

if _missing:
    msg = ("缺少必要依赖,请执行以下命令安装:\n\n"
           "    pip install pyperclip pynput pystray pillow\n\n"
           "缺失模块:\n - " + "\n - ".join(_missing))
    try:
        import tkinter as _tk
        from tkinter import messagebox as _mb
        _r = _tk.Tk(); _r.withdraw()
        _mb.showerror("依赖缺失", msg); _r.destroy()
    except Exception:
        print(msg)
    sys.exit(1)


# ========== 路径与日志 ==========
BASE_DIR = Path(__file__).resolve().parent
APP_DIR = BASE_DIR / "data"
APP_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = APP_DIR / "prompts.db"
LOG_PATH = APP_DIR / "app.log"
CONFIG_PATH = APP_DIR / "config.json"

logging.basicConfig(
    filename=str(LOG_PATH),
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    encoding="utf-8",
)
logger = logging.getLogger("prompt_paster")


def log_exception(prefix: str = ""):
    logger.error((prefix or "异常") + "\n" + traceback.format_exc())


# ========== 配置 ==========
DEFAULT_CONFIG = {
    "window": {"width": 920, "height": 580, "x": None, "y": None},
    "show_only_favorites": False,
    "category_filter": "全部",
    "sort_by_use_count": True,
    "ui": {
        "font_size": 11,
        "always_on_top": False,
        "expand_variables": True,
    },
    "hotkeys": {
        "toggle":               "<ctrl>+<alt>+p",
        "new_prompt":           "<ctrl>+<alt>+n",
        "quick_paster":         "<ctrl>+<alt>+q",   # v5
        "quick_paste_modifier": "<alt>",
    },
    "local_hotkeys": {
        "favorite":      "<ctrl>+d",
        "edit":          "<f2>",
        "rename":        "<ctrl>+r",
        "copy_only":     "<ctrl>+c",
        "paste":         "<ctrl>+<enter>",
        "delete":        "<delete>",
        "new":           "<ctrl>+n",
        "duplicate":     "<ctrl>+<shift>+d",
        "select_all":    "<ctrl>+a",
        "focus_search":  "<ctrl>+f",
        "quick_paster":  "<ctrl>+q",                 # v5
        "rate_up":       "<ctrl>+<shift>+<up>",      # v5
        "rate_down":     "<ctrl>+<shift>+<down>",    # v5
    },
}


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        if CONFIG_PATH.exists():
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                disk = json.load(f)
            if isinstance(disk, dict):
                for k, v in disk.items():
                    if k in ("window", "ui", "hotkeys", "local_hotkeys") \
                            and isinstance(v, dict) and isinstance(cfg.get(k), dict):
                        merged = cfg[k].copy()
                        merged.update(v)
                        cfg[k] = merged
                    else:
                        cfg[k] = v
    except Exception:
        log_exception("加载配置失败")
    return cfg


def save_config(cfg: dict) -> None:
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        log_exception("保存配置失败")


# ========== 热键字符串工具 ==========
_MOD_DISPLAY = {"<ctrl>": "Ctrl", "<alt>": "Alt", "<shift>": "Shift", "<cmd>": "Cmd"}
_KEY_DISPLAY_SPECIAL = {
    "<space>": "Space", "<enter>": "Enter", "<tab>": "Tab", "<esc>": "Esc",
    "<backspace>": "Backspace", "<delete>": "Delete", "<insert>": "Insert",
    "<home>": "Home", "<end>": "End",
    "<page_up>": "PageUp", "<page_down>": "PageDown",
    "<up>": "↑", "<down>": "↓", "<left>": "←", "<right>": "→",
}
for _i in range(1, 25):
    _KEY_DISPLAY_SPECIAL[f"<f{_i}>"] = f"F{_i}"


def hotkey_to_display(hk: str) -> str:
    if not hk:
        return ""
    parts = []
    for token in hk.split("+"):
        token = token.strip().lower()
        if token in _MOD_DISPLAY:
            parts.append(_MOD_DISPLAY[token])
        elif token in _KEY_DISPLAY_SPECIAL:
            parts.append(_KEY_DISPLAY_SPECIAL[token])
        elif len(token) == 1:
            parts.append(token.upper())
        else:
            t = token.strip("<>")
            parts.append(t.upper() if len(t) == 1 else t.title())
    return "+".join(parts)


_TK_KEY_MAP = {
    "<space>": "space", "<enter>": "Return", "<tab>": "Tab", "<esc>": "Escape",
    "<backspace>": "BackSpace", "<delete>": "Delete", "<insert>": "Insert",
    "<home>": "Home", "<end>": "End", "<page_up>": "Prior", "<page_down>": "Next",
    "<up>": "Up", "<down>": "Down", "<left>": "Left", "<right>": "Right",
}
for _i in range(1, 25):
    _TK_KEY_MAP[f"<f{_i}>"] = f"F{_i}"

_TK_MOD_MAP = {"<ctrl>": "Control", "<alt>": "Alt",
               "<shift>": "Shift", "<cmd>": "Command"}


def pynput_hotkey_to_tk_binding(hk: str) -> str:
    if not hk:
        return ""
    mods = []
    key = None
    for token in hk.split("+"):
        t = token.strip().lower()
        if t in _TK_MOD_MAP:
            mods.append(_TK_MOD_MAP[t])
        elif t in _TK_KEY_MAP:
            key = _TK_KEY_MAP[t]
        elif len(t) == 1 and (t.isalnum() or t in "`-=[]\\;',./"):
            key = t
        else:
            return ""
    if not key:
        return ""
    return "<" + "-".join(mods + [key]) + ">"


def keysym_to_pynput_token(keysym: str):
    if not keysym:
        return None
    k = keysym
    mod_keysyms = {
        "Control_L", "Control_R", "Alt_L", "Alt_R", "Meta_L", "Meta_R",
        "Shift_L", "Shift_R", "Super_L", "Super_R", "Win_L", "Win_R",
        "Caps_Lock", "Num_Lock", "Scroll_Lock", "ISO_Level3_Shift",
    }
    if k in mod_keysyms:
        return None
    if k.startswith("F") and k[1:].isdigit():
        return f"<f{int(k[1:])}>"
    special = {
        "space": "<space>", "Return": "<enter>", "KP_Enter": "<enter>",
        "Tab": "<tab>", "Escape": "<esc>",
        "BackSpace": "<backspace>", "Delete": "<delete>", "Insert": "<insert>",
        "Home": "<home>", "End": "<end>",
        "Prior": "<page_up>", "Next": "<page_down>",
        "Up": "<up>", "Down": "<down>", "Left": "<left>", "Right": "<right>",
    }
    if k in special:
        return special[k]
    if len(k) == 1 and (k.isalnum() or k in "`-=[]\\;',./"):
        return k.lower()
    return None


def event_to_pynput_hotkey(event) -> str:
    state = event.state or 0
    mods = []
    if state & 0x0004:
        mods.append("<ctrl>")
    if sys.platform == "win32":
        alt_pressed = bool(state & 0x20000)
    else:
        alt_pressed = bool(state & 0x0008)
    if alt_pressed:
        mods.append("<alt>")
    if state & 0x0001:
        mods.append("<shift>")
    if sys.platform == "darwin":
        if (state & 0x0010) and "<alt>" not in mods:
            mods.append("<cmd>")
    key_token = keysym_to_pynput_token(event.keysym)
    if key_token is None:
        return ""
    seen = set()
    ordered = []
    for m in mods:
        if m not in seen:
            ordered.append(m)
            seen.add(m)
    ordered.append(key_token)
    return "+".join(ordered)


# ========== 变量替换(内置变量) ==========
_VAR_PATTERN = re.compile(r"\{([a-zA-Z_]+)\}")
_WEEKDAY_CN = ["一", "二", "三", "四", "五", "六", "日"]

RESERVED_VARS = {
    "clipboard", "date", "time", "datetime", "iso_date",
    "year", "month", "day", "hour", "minute", "second",
    "weekday", "weekday_cn",
}


def expand_variables(text: str, enabled: bool = True) -> str:
    if not enabled or not text or "{" not in text:
        return text
    now = datetime.now()

    def replace(m):
        var = m.group(1).lower()
        try:
            if var == "clipboard":
                try:
                    return pyperclip.paste() or ""
                except Exception:
                    return ""
            if var == "date":      return now.strftime("%Y-%m-%d")
            if var == "time":      return now.strftime("%H:%M:%S")
            if var == "datetime":  return now.strftime("%Y-%m-%d %H:%M:%S")
            if var == "iso_date":  return now.strftime("%Y-%m-%dT%H:%M:%S")
            if var == "year":      return now.strftime("%Y")
            if var == "month":     return now.strftime("%m")
            if var == "day":       return now.strftime("%d")
            if var == "hour":      return now.strftime("%H")
            if var == "minute":    return now.strftime("%M")
            if var == "second":    return now.strftime("%S")
            if var == "weekday":   return now.strftime("%A")
            if var == "weekday_cn":
                return f"星期{_WEEKDAY_CN[now.weekday()]}"
        except Exception:
            pass
        return m.group(0)

    return _VAR_PATTERN.sub(replace, text)


# ========== 参数化模板(粘贴时弹窗让用户填写) ==========
_TEMPLATE_PATTERN = re.compile(r"\{([^{}\n]+?)\}")


def parse_template_fields(text: str):
    """从内容中解析出需要用户填写的字段。

    返回列表,每项形如:
        {"name": "主题", "raw": "主题", "type": "text", "default": ""}
        {"name": "风格", "raw": "风格:专业|轻松", "type": "select",
         "options": ["专业", "轻松"], "default": "专业"}
        {"name": "内容", "raw": "内容:多行", "type": "multiline",
         "default": ""}
    """
    if not text:
        return []
    seen = set()
    fields = []
    for m in _TEMPLATE_PATTERN.finditer(text):
        spec = m.group(1).strip()
        if not spec:
            continue
        if ":" in spec:
            name, rest = spec.split(":", 1)
            name, rest = name.strip(), rest.strip()
        else:
            name, rest = spec, ""
        if not name:
            continue
        if name.lower() in RESERVED_VARS and not rest:
            continue
        if spec in seen:
            continue
        seen.add(spec)

        field = {"name": name, "raw": spec}
        if rest in ("multiline", "多行", "long", "长", "textarea"):
            field["type"] = "multiline"
            field["default"] = ""
        elif "|" in rest:
            field["type"] = "select"
            field["options"] = [o.strip() for o in rest.split("|") if o.strip()]
            field["default"] = field["options"][0] if field["options"] else ""
        else:
            field["type"] = "text"
            field["default"] = rest
        fields.append(field)
    return fields


def fill_template(text: str, values: dict) -> str:
    if not text or not values:
        return text

    def replace(m):
        spec = m.group(1).strip()
        if spec in values:
            v = values[spec]
            return v if v is not None else ""
        return m.group(0)

    return _TEMPLATE_PATTERN.sub(replace, text)


def has_template_fields(text: str) -> bool:
    return bool(parse_template_fields(text))


# ========== 数据库 ==========
class PromptDB:
    def __init__(self, path):
        self.path = str(path)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self):
        conn = sqlite3.connect(self.path, check_same_thread=False, timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._lock:
            try:
                conn = self._connect()
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS prompts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT NOT NULL,
                        category TEXT DEFAULT '默认',
                        tags TEXT DEFAULT '',
                        content TEXT NOT NULL,
                        is_favorite INTEGER DEFAULT 0,
                        use_count INTEGER DEFAULT 0,
                        rating INTEGER DEFAULT 0,
                        note TEXT DEFAULT '',
                        last_used_at TEXT,
                        created_at TEXT,
                        updated_at TEXT
                    )
                """)
                conn.commit()

                cols = {row["name"] for row in conn.execute("PRAGMA table_info(prompts)")}
                if "is_favorite" not in cols:
                    conn.execute("ALTER TABLE prompts ADD COLUMN is_favorite INTEGER DEFAULT 0")
                if "use_count" not in cols:
                    conn.execute("ALTER TABLE prompts ADD COLUMN use_count INTEGER DEFAULT 0")
                if "rating" not in cols:
                    conn.execute("ALTER TABLE prompts ADD COLUMN rating INTEGER DEFAULT 0")
                if "note" not in cols:
                    conn.execute("ALTER TABLE prompts ADD COLUMN note TEXT DEFAULT ''")
                if "last_used_at" not in cols:
                    conn.execute("ALTER TABLE prompts ADD COLUMN last_used_at TEXT")
                conn.commit()

                count = conn.execute("SELECT COUNT(*) FROM prompts").fetchone()[0]
                if count == 0:
                    self._insert_samples(conn)
                conn.close()
            except Exception:
                log_exception("初始化数据库失败")
                raise

    @staticmethod
    def _insert_samples(conn):
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        samples = [
            ("中文翻译助手", "翻译", "翻译,英文,中文",
             "请把以下英文准确翻译为中文,保持语义自然、专业、易读:\n\n",
             1, 5, "适合技术 / 一般文档"),
            ("代码解释", "编程", "代码,解释",
             "请用中文详细解释以下代码的功能、关键逻辑和潜在问题:\n\n```\n\n```",
             1, 4, ""),
            ("写作润色", "写作", "润色,中文",
             "请帮我润色下面这段中文,使表达更流畅、专业,但保持原意:\n\n",
             0, 3, ""),
            ("总结要点", "通用", "总结,要点",
             "请把下面内容用要点列表的形式总结,要求简洁、抓住重点:\n\n",
             0, 0, ""),
            ("Bug 排查助手", "编程", "调试,bug",
             "我遇到一个错误,请协助分析原因并给出修复建议。\n"
             "报错信息:\n\n复现步骤:\n\n相关代码:\n", 0, 0, ""),
            ("基于剪贴板讨论", "通用", "变量,剪贴板",
             "请基于下面的内容给出深入分析和建议:\n\n{clipboard}\n\n"
             "({datetime} 提出)",
             0, 0, "{clipboard} 会自动替换为剪贴板内容"),
            ("📝 文章写作(模板)", "写作", "模板,写作",
             "请帮我写一篇关于 {主题} 的文章。\n"
             "目标读者:{读者}\n"
             "风格:{风格:专业|轻松|犀利|温柔|学术}\n"
             "字数:{字数} 字\n"
             "补充要求:{补充:多行}",
             1, 5, "粘贴时会弹窗让你填这几个参数 — TextExpander 风格"),
            ("📝 翻译润色(模板)", "翻译", "模板,翻译",
             "请把以下 {源语言:中文|英文|日文} 文本翻译成 "
             "{目标语言:中文|英文|日文},风格偏 "
             "{风格:正式|口语|文学|技术}:\n\n{内容:多行}",
             1, 4, ""),
        ]
        for title, cat, tags, content, fav, rating, note in samples:
            conn.execute(
                "INSERT INTO prompts (title, category, tags, content, is_favorite, "
                "use_count, rating, note, created_at, updated_at) "
                "VALUES (?,?,?,?,?,0,?,?,?,?)",
                (title, cat, tags, content, fav, rating, note, now, now),
            )
        conn.commit()

    def list_all(self):
        with self._lock:
            try:
                conn = self._connect()
                rows = conn.execute("SELECT * FROM prompts").fetchall()
                conn.close()
                return [dict(r) for r in rows]
            except Exception:
                log_exception("读取全部提示词失败")
                return []

    def get(self, pid):
        with self._lock:
            try:
                conn = self._connect()
                row = conn.execute("SELECT * FROM prompts WHERE id=?", (pid,)).fetchone()
                conn.close()
                return dict(row) if row else None
            except Exception:
                log_exception(f"读取提示词 {pid} 失败")
                return None

    def add(self, title, category, tags, content, is_favorite=0,
            rating=0, note=""):
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            try:
                conn = self._connect()
                cur = conn.execute(
                    "INSERT INTO prompts (title, category, tags, content, is_favorite, "
                    "use_count, rating, note, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,0,?,?,?,?)",
                    (title, category or "默认", tags or "", content,
                     1 if is_favorite else 0,
                     max(0, min(5, int(rating or 0))),
                     note or "", now, now),
                )
                conn.commit()
                pid = cur.lastrowid
                conn.close()
                return pid
            except Exception:
                log_exception("新增提示词失败")
                raise

    def update(self, pid, title, category, tags, content, is_favorite,
               rating=0, note=""):
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            try:
                conn = self._connect()
                conn.execute(
                    "UPDATE prompts SET title=?, category=?, tags=?, content=?, "
                    "is_favorite=?, rating=?, note=?, updated_at=? WHERE id=?",
                    (title, category or "默认", tags or "", content,
                     1 if is_favorite else 0,
                     max(0, min(5, int(rating or 0))),
                     note or "", now, pid),
                )
                conn.commit()
                conn.close()
            except Exception:
                log_exception(f"更新提示词 {pid} 失败")
                raise

    def update_rating(self, pid, rating):
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            try:
                conn = self._connect()
                conn.execute(
                    "UPDATE prompts SET rating=?, updated_at=? WHERE id=?",
                    (max(0, min(5, int(rating or 0))), now, pid),
                )
                conn.commit()
                conn.close()
            except Exception:
                log_exception(f"更新评分失败 {pid}")
                raise

    def delete(self, pid):
        with self._lock:
            try:
                conn = self._connect()
                conn.execute("DELETE FROM prompts WHERE id=?", (pid,))
                conn.commit()
                conn.close()
            except Exception:
                log_exception(f"删除提示词 {pid} 失败")
                raise

    def increment_use(self, pid):
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            try:
                conn = self._connect()
                conn.execute(
                    "UPDATE prompts SET use_count = use_count + 1, "
                    "last_used_at = ? WHERE id=?",
                    (now, pid),
                )
                conn.commit()
                conn.close()
            except Exception:
                log_exception(f"递增使用次数失败 {pid}")

    def categories(self):
        with self._lock:
            try:
                conn = self._connect()
                rows = conn.execute(
                    "SELECT DISTINCT category FROM prompts "
                    "WHERE category IS NOT NULL AND category != ''"
                ).fetchall()
                conn.close()
                return sorted({r["category"] for r in rows})
            except Exception:
                log_exception("查询分类失败")
                return []


# ========== StarRating 评分组件 ==========
class StarRating(ttk.Frame):
    """5 颗可点击的星星。

    - 鼠标悬停预览;点击设值
    - 点击当前已点亮的最高星 → 清空到 0(allow_clear)
    - command(value) 仅在用户点击时触发,程序调 set() 不会触发
    """

    EMPTY = "☆"
    FILLED = "★"

    def __init__(self, parent, value=0, command=None, size=12,
                 allow_clear=True, fg_filled="#e8a13a",
                 fg_hover="#f6c75a", fg_empty="#bbb"):
        super().__init__(parent)
        self.value = max(0, min(5, int(value or 0)))
        self.command = command
        self.allow_clear = allow_clear
        self.fg_filled = fg_filled
        self.fg_hover = fg_hover
        self.fg_empty = fg_empty
        self._enabled = True
        self.stars = []
        font_str = ("", size, "bold")
        for i in range(1, 6):
            lbl = tk.Label(self, text=self.EMPTY, font=font_str,
                           fg=self.fg_empty, cursor="hand2",
                           bd=0, padx=1, pady=0)
            lbl.pack(side="left")
            lbl.bind("<Button-1>", lambda e, n=i: self._click(n))
            lbl.bind("<Enter>",    lambda e, n=i: self._hover(n))
            lbl.bind("<Leave>",    lambda e: self._hover(0))
            self.stars.append(lbl)
        self._render(self.value)

    def _click(self, n):
        if not self._enabled:
            return
        new_val = 0 if (self.allow_clear and n == self.value) else n
        self.value = new_val
        self._render(self.value)
        if self.command:
            try:
                self.command(self.value)
            except Exception:
                log_exception("StarRating 回调失败")

    def _hover(self, n):
        if not self._enabled:
            return
        if n > 0:
            self._render(n, hover=True)
        else:
            self._render(self.value)

    def _render(self, fill_to, hover=False):
        for i, lbl in enumerate(self.stars, start=1):
            if i <= fill_to:
                lbl.configure(text=self.FILLED,
                              fg=self.fg_hover if hover else self.fg_filled)
            else:
                lbl.configure(text=self.EMPTY, fg=self.fg_empty)

    def get(self):
        return self.value

    def set(self, value):
        """程序化设置 — 不会触发 command。"""
        self.value = max(0, min(5, int(value or 0)))
        self._render(self.value)

    def set_enabled(self, enabled: bool):
        self._enabled = bool(enabled)
        cursor = "hand2" if enabled else ""
        for lbl in self.stars:
            lbl.configure(cursor=cursor)


# ========== 编辑/新增对话框 ==========
class EditDialog:
    def __init__(self, parent, title="编辑提示词", initial=None):
        self.result = None
        self.top = tk.Toplevel(parent)
        self.top.title(title)
        self.top.transient(parent)
        self.top.grab_set()
        self.top.geometry("680x640")
        self.top.minsize(560, 560)

        frm = ttk.Frame(self.top, padding=12)
        frm.pack(fill="both", expand=True)

        ttk.Label(frm, text="标题:").grid(row=0, column=0, sticky="w", pady=3)
        self.title_var = tk.StringVar(value=(initial or {}).get("title", ""))
        ttk.Entry(frm, textvariable=self.title_var).grid(
            row=0, column=1, sticky="ew", pady=3)

        ttk.Label(frm, text="分类:").grid(row=1, column=0, sticky="w", pady=3)
        self.cat_var = tk.StringVar(value=(initial or {}).get("category", "默认"))
        ttk.Entry(frm, textvariable=self.cat_var).grid(
            row=1, column=1, sticky="ew", pady=3)

        ttk.Label(frm, text="标签(逗号分隔):").grid(
            row=2, column=0, sticky="w", pady=3)
        self.tags_var = tk.StringVar(value=(initial or {}).get("tags", ""))
        ttk.Entry(frm, textvariable=self.tags_var).grid(
            row=2, column=1, sticky="ew", pady=3)

        meta_box = ttk.Frame(frm)
        meta_box.grid(row=3, column=1, sticky="w", pady=3)
        self.fav_var = tk.BooleanVar(
            value=bool((initial or {}).get("is_favorite", 0)))
        ttk.Checkbutton(meta_box, text="收藏", variable=self.fav_var)\
            .pack(side="left")
        ttk.Label(meta_box, text="    评分:").pack(side="left", padx=(16, 4))
        self.rating_widget = StarRating(
            meta_box, value=(initial or {}).get("rating", 0), size=13)
        self.rating_widget.pack(side="left")

        ttk.Label(frm, text="备注:").grid(row=4, column=0, sticky="nw", pady=3)
        note_box = ttk.Frame(frm)
        note_box.grid(row=4, column=1, sticky="ew", pady=3)
        self.note_txt = tk.Text(note_box, wrap="word", height=3, undo=True)
        self.note_txt.pack(side="left", fill="both", expand=True)
        nsb = ttk.Scrollbar(note_box, orient="vertical",
                            command=self.note_txt.yview)
        self.note_txt.configure(yscrollcommand=nsb.set)
        nsb.pack(side="right", fill="y")
        self.note_txt.insert("1.0", (initial or {}).get("note", "") or "")

        ttk.Label(frm, text="提示词内容:").grid(
            row=5, column=0, sticky="nw", pady=3)
        content_box = ttk.Frame(frm)
        content_box.grid(row=5, column=1, sticky="nsew", pady=3)
        self.content_txt = tk.Text(content_box, wrap="word", height=14, undo=True)
        self.content_txt.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(content_box, orient="vertical",
                           command=self.content_txt.yview)
        self.content_txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.content_txt.insert("1.0", (initial or {}).get("content", ""))

        help_frame = ttk.LabelFrame(frm, text=" 💡 占位符用法 ", padding=8)
        help_frame.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        help_text = (
            "内置变量(粘贴时自动展开):\n"
            "    {clipboard} {date} {time} {datetime} {year} {month} {day} "
            "{hour} {minute} {second} {weekday} {weekday_cn}\n\n"
            "模板字段(粘贴时弹窗让你填写):\n"
            "    {主题}                          单行输入\n"
            "    {风格:专业|轻松|犀利|温柔}      下拉选择\n"
            "    {内容:多行}                     多行文本框"
        )
        ttk.Label(help_frame, text=help_text, foreground="#444",
                  justify="left").pack(anchor="w")

        frm.columnconfigure(1, weight=1)
        frm.rowconfigure(5, weight=1)

        btns = ttk.Frame(frm)
        btns.grid(row=7, column=0, columnspan=3, sticky="e", pady=10)
        ttk.Button(btns, text="保存 (Ctrl+S)", command=self._on_ok, width=14)\
            .pack(side="right", padx=4)
        ttk.Button(btns, text="取消", command=self._on_cancel, width=10)\
            .pack(side="right", padx=4)

        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self.top.bind("<Escape>", lambda e: self._on_cancel())
        self.top.bind("<Control-s>", lambda e: self._on_ok())
        self.top.bind("<Control-S>", lambda e: self._on_ok())
        self.top.bind("<Control-Return>", lambda e: self._on_ok())

        self.top.update_idletasks()
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            tw, th = self.top.winfo_width(), self.top.winfo_height()
            x = max(0, px + (pw - tw) // 2)
            y = max(0, py + (ph - th) // 2)
            self.top.geometry(f"+{x}+{y}")
        except Exception:
            pass

        self.top.after(50, lambda: self.content_txt.focus_set())
        parent.wait_window(self.top)

    def _on_ok(self):
        title = self.title_var.get().strip()
        content = self.content_txt.get("1.0", "end-1c")
        if not title:
            messagebox.showwarning("校验失败", "标题不能为空", parent=self.top)
            return
        if not content.strip():
            messagebox.showwarning("校验失败", "提示词内容不能为空", parent=self.top)
            return
        self.result = {
            "title": title,
            "category": self.cat_var.get().strip() or "默认",
            "tags": self.tags_var.get().strip(),
            "content": content,
            "is_favorite": 1 if self.fav_var.get() else 0,
            "rating": self.rating_widget.get(),
            "note": self.note_txt.get("1.0", "end-1c").strip(),
        }
        self.top.destroy()

    def _on_cancel(self):
        self.result = None
        self.top.destroy()


# ========== 模板填空对话框 ==========
class TemplateFillDialog:
    """根据 parse_template_fields 解析出的字段动态生成的填空表单。"""

    def __init__(self, parent, prompt_title, fields, last_values=None):
        self.result = None
        self.fields = fields
        self._widgets = {}
        last_values = last_values or {}

        self.top = tk.Toplevel(parent)
        self.top.title("填写参数")
        self.top.transient(parent)
        self.top.grab_set()
        self.top.geometry("560x540")
        self.top.minsize(440, 360)

        header = ttk.Frame(self.top, padding=(14, 12, 14, 8))
        header.pack(fill="x")
        ttk.Label(header, text="📝 请填写参数后粘贴",
                  font=("", 12, "bold")).pack(anchor="w")
        if prompt_title:
            ttk.Label(header, text=f"模板:{prompt_title}",
                      foreground="#666").pack(anchor="w", pady=(2, 0))

        ttk.Separator(self.top).pack(fill="x")

        body = ttk.Frame(self.top, padding=(10, 6, 10, 0))
        body.pack(fill="both", expand=True)

        canvas = tk.Canvas(body, borderwidth=0, highlightthickness=0)
        sb = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas, padding=(6, 4))
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        def _on_inner_resize(_):
            canvas.configure(scrollregion=canvas.bbox("all"))
        inner.bind("<Configure>", _on_inner_resize)

        def _on_canvas_resize(e):
            canvas.itemconfigure(win_id, width=e.width)
        canvas.bind("<Configure>", _on_canvas_resize)

        def _on_mwheel(e):
            try:
                canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")
            except Exception:
                pass
        canvas.bind_all("<MouseWheel>", _on_mwheel)
        self._canvas = canvas

        first_widget = None
        for field in self.fields:
            name = field["name"]
            ftype = field["type"]
            raw = field["raw"]
            prev = last_values.get(raw)

            block = ttk.Frame(inner)
            block.pack(fill="x", pady=6)

            head = ttk.Frame(block)
            head.pack(fill="x")
            ttk.Label(head, text=name, font=("", 10, "bold"))\
                .pack(side="left", anchor="w")
            type_hint = {"text": "(单行)", "select": "(下拉)",
                         "multiline": "(多行)"}.get(ftype, "")
            ttk.Label(head, text=type_hint, foreground="#999")\
                .pack(side="left", padx=(4, 0))

            if ftype == "select":
                var = tk.StringVar(
                    value=prev if prev else field.get("default", ""))
                cb = ttk.Combobox(block, textvariable=var, state="readonly",
                                  values=field["options"])
                cb.pack(fill="x", pady=(3, 0))
                self._widgets[raw] = ("select", var)
                widget = cb
            elif ftype == "multiline":
                txt = tk.Text(block, height=4, wrap="word", undo=True)
                txt.pack(fill="both", expand=True, pady=(3, 0))
                if prev:
                    txt.insert("1.0", prev)
                self._widgets[raw] = ("multiline", txt)
                widget = txt
            else:
                var = tk.StringVar(
                    value=prev if prev else field.get("default", ""))
                entry = ttk.Entry(block, textvariable=var)
                entry.pack(fill="x", pady=(3, 0))
                self._widgets[raw] = ("text", var)
                widget = entry

            if first_widget is None:
                first_widget = widget

        ttk.Separator(self.top).pack(fill="x")
        btns = ttk.Frame(self.top, padding=(14, 10, 14, 12))
        btns.pack(fill="x")
        ttk.Label(btns, text="Ctrl+Enter 粘贴 · Esc 取消",
                  foreground="#888").pack(side="left")
        ttk.Button(btns, text="粘贴", command=self._on_ok, width=10)\
            .pack(side="right", padx=4)
        ttk.Button(btns, text="取消", command=self._on_cancel, width=8)\
            .pack(side="right", padx=4)

        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self.top.bind("<Escape>", lambda e: self._on_cancel())
        self.top.bind("<Control-Return>", lambda e: self._on_ok())
        self.top.bind("<Control-KP_Enter>", lambda e: self._on_ok())

        self.top.update_idletasks()
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            tw, th = self.top.winfo_width(), self.top.winfo_height()
            x = max(0, px + (pw - tw) // 2)
            y = max(0, py + (ph - th) // 2)
            self.top.geometry(f"+{x}+{y}")
        except Exception:
            pass

        if first_widget is not None:
            self.top.after(80, first_widget.focus_set)

        parent.wait_window(self.top)

    def _on_ok(self):
        values = {}
        for raw, (wtype, w) in self._widgets.items():
            if wtype == "multiline":
                values[raw] = w.get("1.0", "end-1c")
            else:
                values[raw] = w.get()
        self.result = values
        try:
            self._canvas.unbind_all("<MouseWheel>")
        except Exception:
            pass
        self.top.destroy()

    def _on_cancel(self):
        self.result = None
        try:
            self._canvas.unbind_all("<MouseWheel>")
        except Exception:
            pass
        self.top.destroy()


# ========== 快捷键捕获对话框 ==========
class HotkeyCaptureDialog:
    def __init__(self, parent, current="", title="按下新的快捷键",
                 require_modifier=True):
        self.result = None
        self._current_capture = ""
        self._require_modifier = require_modifier

        self.top = tk.Toplevel(parent)
        self.top.title(title)
        self.top.transient(parent)
        self.top.grab_set()
        self.top.geometry("440x190")
        self.top.resizable(False, False)

        frm = ttk.Frame(self.top, padding=14)
        frm.pack(fill="both", expand=True)

        tip = "请按下新的快捷键组合"
        if require_modifier:
            tip += "(需含至少一个修饰键如 Ctrl/Alt)"
        else:
            tip += "(可以是单个功能键如 F2、Delete)"
        ttk.Label(frm, text=tip, font=("", 11)).pack(anchor="w")

        ttk.Label(frm, text=f"当前:{hotkey_to_display(current) or '(未设置)'}",
                  foreground="#777").pack(anchor="w", pady=(2, 6))

        self.capture_var = tk.StringVar(value="… 等待按键 …")
        ttk.Label(frm, textvariable=self.capture_var,
                  font=("", 14, "bold"), anchor="center",
                  relief="groove", padding=10).pack(fill="x", pady=6)

        ttk.Label(frm, text="提示:按 Esc 取消;只按修饰键不会被记录",
                  foreground="#888").pack(anchor="w")

        btns = ttk.Frame(frm)
        btns.pack(fill="x", pady=(10, 0))
        ttk.Button(btns, text="清除", command=self._on_clear)\
            .pack(side="left", padx=4)
        ttk.Button(btns, text="确定", command=self._on_ok)\
            .pack(side="right", padx=4)
        ttk.Button(btns, text="取消", command=self._on_cancel)\
            .pack(side="right", padx=4)

        self.top.bind("<KeyPress>", self._on_key)
        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)

        self.top.update_idletasks()
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            tw, th = self.top.winfo_width(), self.top.winfo_height()
            x = max(0, px + (pw - tw) // 2)
            y = max(0, py + (ph - th) // 2)
            self.top.geometry(f"+{x}+{y}")
        except Exception:
            pass

        self.top.focus_force()
        parent.wait_window(self.top)

    def _on_key(self, event):
        if event.keysym == "Escape":
            self._on_cancel()
            return "break"

        hk = event_to_pynput_hotkey(event)
        if not hk:
            mods = []
            state = event.state or 0
            if state & 0x0004:
                mods.append("Ctrl")
            if sys.platform == "win32":
                alt_pressed = bool(state & 0x20000)
            else:
                alt_pressed = bool(state & 0x0008)
            if alt_pressed:
                mods.append("Alt")
            if state & 0x0001:
                mods.append("Shift")
            self.capture_var.set("+".join(mods) + ("+…" if mods else "… 等待按键 …"))
            return "break"

        parts = hk.split("+")
        if self._require_modifier and len(parts) < 2:
            self.capture_var.set(f"{hotkey_to_display(hk)}(请加上修饰键如 Ctrl/Alt)")
            return "break"

        self._current_capture = hk
        self.capture_var.set(hotkey_to_display(hk))
        return "break"

    def _on_clear(self):
        self._current_capture = ""
        self.capture_var.set("(清除 - 不绑定)")

    def _on_ok(self):
        self.result = self._current_capture or ""
        self.top.destroy()

    def _on_cancel(self):
        self.result = None
        self.top.destroy()


# ========== 设置对话框 ==========
class SettingsDialog:
    QUICK_MOD_OPTIONS = [
        ("<alt>",          "Alt"),
        ("<ctrl>",         "Ctrl"),
        ("<shift>",        "Shift"),
        ("<ctrl>+<alt>",   "Ctrl+Alt"),
        ("<ctrl>+<shift>", "Ctrl+Shift"),
        ("<alt>+<shift>",  "Alt+Shift"),
    ]

    LOCAL_HOTKEY_ITEMS = [
        ("paste",         "粘贴到当前窗口"),
        ("copy_only",     "仅复制到剪贴板"),
        ("favorite",      "切换收藏"),
        ("edit",          "编辑(打开对话框)"),
        ("rename",        "重命名(行内修改标题)"),
        ("delete",        "删除"),
        ("new",           "新增提示词"),
        ("duplicate",     "复制一份"),
        ("select_all",    "全选"),
        ("focus_search",  "聚焦到搜索框"),
        ("quick_paster",  "打开快速粘贴小窗"),
        ("rate_up",       "评分 +1"),
        ("rate_down",     "评分 -1"),
    ]

    def __init__(self, parent, config):
        self.result = None
        self.cfg = json.loads(json.dumps(config))

        self.top = tk.Toplevel(parent)
        self.top.title("设置")
        self.top.transient(parent)
        self.top.grab_set()
        self.top.geometry("580x560")
        self.top.minsize(560, 500)

        nb = ttk.Notebook(self.top)
        nb.pack(fill="both", expand=True, padx=10, pady=10)

        self._build_tab_global(nb)
        self._build_tab_local(nb)
        self._build_tab_ui(nb)

        btns = ttk.Frame(self.top, padding=(10, 0, 10, 10))
        btns.pack(fill="x")
        ttk.Button(btns, text="恢复默认", command=self._restore_default)\
            .pack(side="left", padx=4)
        ttk.Button(btns, text="保存", command=self._on_ok)\
            .pack(side="right", padx=4)
        ttk.Button(btns, text="取消", command=self._on_cancel)\
            .pack(side="right", padx=4)

        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self.top.bind("<Escape>", lambda e: self._on_cancel())

        self.top.update_idletasks()
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            tw, th = self.top.winfo_width(), self.top.winfo_height()
            x = max(0, px + (pw - tw) // 2)
            y = max(0, py + (ph - th) // 2)
            self.top.geometry(f"+{x}+{y}")
        except Exception:
            pass

        parent.wait_window(self.top)

    def _build_tab_global(self, nb):
        frm = ttk.Frame(nb, padding=14)
        nb.add(frm, text="全局快捷键")

        ttk.Label(frm,
                  text="这些热键在系统任意位置都可触发(窗口未显示时也有效)",
                  foreground="#666")\
            .grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))

        ttk.Label(frm, text="显示 / 隐藏主窗口:")\
            .grid(row=1, column=0, sticky="w", pady=6)
        self._toggle_value = self.cfg["hotkeys"].get("toggle", "")
        self.toggle_var = tk.StringVar(value=hotkey_to_display(self._toggle_value))
        self._add_capture_row(frm, 1, self.toggle_var,
                              lambda: self._capture_into("toggle", "toggle_var",
                                                        "_toggle_value",
                                                        "按下显隐主窗口的快捷键",
                                                        require_mod=True))

        ttk.Label(frm, text="新增提示词:")\
            .grid(row=2, column=0, sticky="w", pady=6)
        self._new_value = self.cfg["hotkeys"].get("new_prompt", "")
        self.new_var = tk.StringVar(value=hotkey_to_display(self._new_value))
        self._add_capture_row(frm, 2, self.new_var,
                              lambda: self._capture_into("new_prompt", "new_var",
                                                        "_new_value",
                                                        "按下新增提示词的快捷键",
                                                        require_mod=True))

        ttk.Label(frm, text="打开「快速粘贴」小窗:")\
            .grid(row=3, column=0, sticky="w", pady=6)
        self._qp_window_value = self.cfg["hotkeys"].get("quick_paster", "")
        self.qp_window_var = tk.StringVar(
            value=hotkey_to_display(self._qp_window_value))
        self._add_capture_row(frm, 3, self.qp_window_var,
                              lambda: self._capture_into("quick_paster",
                                                        "qp_window_var",
                                                        "_qp_window_value",
                                                        "按下打开快速粘贴小窗的快捷键",
                                                        require_mod=True))

        ttk.Label(frm, text="快速粘贴修饰键(+1~9):")\
            .grid(row=4, column=0, sticky="w", pady=6)
        cur_mod = self.cfg["hotkeys"].get("quick_paste_modifier", "<alt>")
        default_disp = next((d for v, d in self.QUICK_MOD_OPTIONS if v == cur_mod),
                            "Alt")
        self.qp_mod_var = tk.StringVar(value=default_disp)
        qp_box = ttk.Frame(frm)
        qp_box.grid(row=4, column=1, columnspan=2, sticky="ew", pady=6)
        ttk.Combobox(qp_box, textvariable=self.qp_mod_var, state="readonly",
                     values=[d for _, d in self.QUICK_MOD_OPTIONS],
                     width=16).pack(side="left", padx=(0, 6))
        ttk.Label(qp_box, text="(例:Alt+1、Alt+2 …)",
                  foreground="#888").pack(side="left")

        frm.columnconfigure(1, weight=1)

    def _build_tab_local(self, nb):
        outer = ttk.Frame(nb, padding=14)
        nb.add(outer, text="列表快捷键")

        ttk.Label(outer,
                  text="这些键只在程序窗口聚焦时生效。留空 = 不绑定。",
                  foreground="#666").pack(anchor="w", pady=(0, 6))

        canvas = tk.Canvas(outer, borderwidth=0, highlightthickness=0)
        sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        def _on_resize(_):
            canvas.configure(scrollregion=canvas.bbox("all"))
        inner.bind("<Configure>", _on_resize)

        def _on_mwheel(e):
            canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")
        canvas.bind_all("<MouseWheel>", _on_mwheel)
        self._local_canvas = canvas

        self._local_value = {}
        self._local_var = {}
        local_cfg = self.cfg.get("local_hotkeys", {})

        for i, (key, label) in enumerate(self.LOCAL_HOTKEY_ITEMS):
            value = local_cfg.get(key, "")
            self._local_value[key] = value
            self._local_var[key] = tk.StringVar(
                value=hotkey_to_display(value) or "(未设置)")

            ttk.Label(inner, text=label + ":")\
                .grid(row=i, column=0, sticky="w", padx=4, pady=4)
            ttk.Label(inner, textvariable=self._local_var[key],
                      relief="groove", padding=(8, 4), width=22,
                      anchor="center")\
                .grid(row=i, column=1, sticky="w", padx=4, pady=4)
            ttk.Button(inner, text="修改", width=6,
                       command=lambda k=key, lbl=label: self._capture_local(k, lbl))\
                .grid(row=i, column=2, sticky="w", padx=4, pady=4)
            ttk.Button(inner, text="清除", width=6,
                       command=lambda k=key: self._clear_local(k))\
                .grid(row=i, column=3, sticky="w", padx=4, pady=4)

        inner.columnconfigure(1, weight=1)

    def _build_tab_ui(self, nb):
        frm = ttk.Frame(nb, padding=14)
        nb.add(frm, text="界面外观")

        ui = self.cfg.get("ui", {})

        ttk.Label(frm, text="字体大小:")\
            .grid(row=0, column=0, sticky="w", pady=6)
        self.font_var = tk.IntVar(value=int(ui.get("font_size", 11)))
        font_box = ttk.Frame(frm)
        font_box.grid(row=0, column=1, columnspan=2, sticky="ew", pady=6)
        ttk.Spinbox(font_box, from_=9, to=18, textvariable=self.font_var,
                    width=6).pack(side="left", padx=(0, 6))
        ttk.Label(font_box, text="(保存后立即生效)",
                  foreground="#888").pack(side="left")

        self.always_on_top_var = tk.BooleanVar(
            value=bool(ui.get("always_on_top", False)))
        ttk.Checkbutton(frm, text="始终置顶(窗口浮在所有其他窗口之上)",
                        variable=self.always_on_top_var)\
            .grid(row=1, column=0, columnspan=3, sticky="w", pady=6)

        self.expand_vars_var = tk.BooleanVar(
            value=bool(ui.get("expand_variables", True)))
        ttk.Checkbutton(frm,
                        text="启用变量替换 — 粘贴时自动展开 {clipboard} {date} 等",
                        variable=self.expand_vars_var)\
            .grid(row=2, column=0, columnspan=3, sticky="w", pady=6)

        help_text = (
            "内置变量(粘贴时自动替换):\n"
            "  {clipboard}    — 当前剪贴板内容\n"
            "  {date}         — 日期,如 2026-05-16\n"
            "  {time}         — 时间,如 14:30:25\n"
            "  {datetime}     — 日期+时间\n"
            "  {year} {month} {day}  {hour} {minute} {second}\n"
            "  {weekday} {weekday_cn}\n\n"
            "模板字段(粘贴时弹窗让你填写):\n"
            "  {主题}                          单行输入\n"
            "  {风格:专业|轻松|犀利|温柔}      下拉选择\n"
            "  {内容:多行}                     多行文本框"
        )
        box = tk.Text(frm, height=14, wrap="word", relief="flat",
                      bg=self.top.cget("bg"))
        box.insert("1.0", help_text)
        box.configure(state="disabled")
        box.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(10, 0))

        frm.columnconfigure(1, weight=1)

    def _add_capture_row(self, parent, row, var, command):
        box = ttk.Frame(parent)
        box.grid(row=row, column=1, columnspan=2, sticky="ew", pady=6)
        ttk.Label(box, textvariable=var,
                  relief="groove", padding=(8, 4), width=22, anchor="center")\
            .pack(side="left", padx=(0, 6))
        ttk.Button(box, text="修改", width=8, command=command)\
            .pack(side="left")

    def _capture_into(self, _key, var_attr, val_attr, title, require_mod=True):
        dlg = HotkeyCaptureDialog(self.top,
                                  current=getattr(self, val_attr),
                                  title=title,
                                  require_modifier=require_mod)
        if dlg.result is None:
            return
        setattr(self, val_attr, dlg.result)
        getattr(self, var_attr).set(hotkey_to_display(dlg.result) or "(未设置)")

    def _capture_local(self, key, label):
        dlg = HotkeyCaptureDialog(self.top,
                                  current=self._local_value.get(key, ""),
                                  title=f"按下「{label}」的快捷键",
                                  require_modifier=False)
        if dlg.result is None:
            return
        self._local_value[key] = dlg.result
        self._local_var[key].set(hotkey_to_display(dlg.result) or "(未设置)")

    def _clear_local(self, key):
        self._local_value[key] = ""
        self._local_var[key].set("(未设置)")

    def _restore_default(self):
        if not messagebox.askyesno("确认", "恢复所有设置为默认值?",
                                   parent=self.top):
            return
        d = DEFAULT_CONFIG
        self._toggle_value = d["hotkeys"]["toggle"]
        self._new_value = d["hotkeys"]["new_prompt"]
        self._qp_window_value = d["hotkeys"]["quick_paster"]
        self.toggle_var.set(hotkey_to_display(self._toggle_value))
        self.new_var.set(hotkey_to_display(self._new_value))
        self.qp_window_var.set(hotkey_to_display(self._qp_window_value))
        self.qp_mod_var.set(next(disp for v, disp in self.QUICK_MOD_OPTIONS
                                  if v == d["hotkeys"]["quick_paste_modifier"]))
        for k, _label in self.LOCAL_HOTKEY_ITEMS:
            v = d["local_hotkeys"].get(k, "")
            self._local_value[k] = v
            self._local_var[k].set(hotkey_to_display(v) or "(未设置)")
        self.font_var.set(d["ui"]["font_size"])
        self.always_on_top_var.set(bool(d["ui"]["always_on_top"]))
        self.expand_vars_var.set(bool(d["ui"]["expand_variables"]))

    def _on_ok(self):
        qp_disp = self.qp_mod_var.get()
        qp_mod_value = next((v for v, d in self.QUICK_MOD_OPTIONS if d == qp_disp),
                            "<alt>")
        try:
            font_size = max(9, min(18, int(self.font_var.get())))
        except Exception:
            font_size = 11

        if not self._toggle_value:
            messagebox.showwarning("校验失败", "显隐主窗口的快捷键未设置",
                                   parent=self.top)
            return
        if not self._new_value:
            messagebox.showwarning("校验失败", "新增提示词的快捷键未设置",
                                   parent=self.top)
            return
        global_set = [v for v in (self._toggle_value, self._new_value,
                                  self._qp_window_value) if v]
        if len(global_set) != len(set(global_set)):
            messagebox.showwarning("校验失败", "全局快捷键不能重复",
                                   parent=self.top)
            return

        used = {}
        for k, _label in self.LOCAL_HOTKEY_ITEMS:
            v = self._local_value.get(k, "")
            if not v:
                continue
            if v in used:
                messagebox.showwarning(
                    "快捷键冲突",
                    f"「{_label}」与「{used[v]}」都使用了 "
                    f"{hotkey_to_display(v)},请改成不同的组合。",
                    parent=self.top)
                return
            used[v] = _label

        local = {k: self._local_value.get(k, "")
                 for k, _ in self.LOCAL_HOTKEY_ITEMS}

        try:
            self._local_canvas.unbind_all("<MouseWheel>")
        except Exception:
            pass

        self.result = {
            "hotkeys": {
                "toggle":               self._toggle_value,
                "new_prompt":           self._new_value,
                "quick_paster":         self._qp_window_value,
                "quick_paste_modifier": qp_mod_value,
            },
            "local_hotkeys": local,
            "ui": {
                "font_size":        font_size,
                "always_on_top":    bool(self.always_on_top_var.get()),
                "expand_variables": bool(self.expand_vars_var.get()),
            },
        }
        self.top.destroy()

    def _on_cancel(self):
        try:
            self._local_canvas.unbind_all("<MouseWheel>")
        except Exception:
            pass
        self.result = None
        self.top.destroy()


# ========== Ditto 风「快速粘贴」小窗 ==========
# 已拆分到独立文件 quick_paster_window.py；主程序只保留引用，避免遗漏功能。
from quick_paster_window import QuickPasterWindow


# ========== 主应用 ==========
class PromptPasterApp:
    QUICK_PASTE_NUMS = [str(i) for i in range(1, 10)]

    SORT_KEYS = {
        "fav":      lambda p: int(p.get("is_favorite") or 0),
        "rating":   lambda p: int(p.get("rating") or 0),
        "title":    lambda p: str(p.get("title") or "").lower(),
        "category": lambda p: str(p.get("category") or "").lower(),
        "use":      lambda p: int(p.get("use_count") or 0),
    }

    COLOR_HOVER       = "#eef4fc"
    COLOR_ODD         = "#fafbfc"
    COLOR_SEL         = "#cce4f7"
    COLOR_SEL_FOCUS   = "#99c9ef"
    COLOR_SEL_HOVER   = "#b8d6f0"
    COLOR_FAV_FG      = "#c47b00"

    LOCAL_ACTIONS = {
        "favorite":      "toggle_favorite",
        "edit":          "edit_prompt",
        "rename":        "start_inline_rename",
        "copy_only":     "copy_selected",
        "paste":         "paste_selected",
        "delete":        "delete_prompt",
        "new":           "add_prompt",
        "duplicate":     "duplicate_prompt",
        "select_all":    "select_all_items",
        "focus_search":  "focus_search",
        "quick_paster":  "show_quick_paster",
        "rate_up":       "rating_up",
        "rate_down":     "rating_down",
    }

    GLOBAL_LIKE_ACTIONS = {"new", "focus_search", "quick_paster"}

    def __init__(self):
        self.config = load_config()
        self.db = PromptDB(DB_PATH)
        self._kb_controller = keyboard.Controller()

        self.displayed_prompts = []
        self._exiting = False
        # 记住每个模板上次填的值,下次粘贴时回显
        self._last_template_values = {}

        self.root = tk.Tk()
        self.root.title("提示词管理器")
        self.root.protocol("WM_DELETE_WINDOW", self.minimize_to_tray)

        self._setup_fonts(self.config.get("ui", {}).get("font_size", 11))

        w = self.config["window"].get("width") or 920
        h = self.config["window"].get("height") or 580
        x = self.config["window"].get("x")
        y = self.config["window"].get("y")
        if isinstance(x, int) and isinstance(y, int):
            self.root.geometry(f"{w}x{h}+{x}+{y}")
        else:
            self.root.geometry(f"{w}x{h}")
        try:
            self.root.minsize(760, 480)
        except Exception:
            pass

        self.window_visible = True
        self._init_ttk_style()

        # 顶部变量
        self.status_var = tk.StringVar(value="就绪")
        self.hotkey_status_var = tk.StringVar(value="")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._refresh_list())
        self.category_var = tk.StringVar(
            value=self.config.get("category_filter", "全部"))
        self.fav_only_var = tk.BooleanVar(
            value=bool(self.config.get("show_only_favorites", False)))
        self.sort_var = tk.BooleanVar(
            value=bool(self.config.get("sort_by_use_count", True)))
        self.always_on_top_var = tk.BooleanVar(
            value=bool(self.config.get("ui", {}).get("always_on_top", False)))

        self._sort_state = None
        self._hover_item = None
        self._rename_entry = None
        self._active_rating_pid = None
        self._bound_tree_keys = []
        self._bound_root_keys = []

        self.quick_paster = QuickPasterWindow(self)

        self._build_ui()
        self._build_context_menu()
        self._install_entry_text_helpers()
        self._refresh_categories()
        self._refresh_list()
        self._refresh_hotkey_status()

        self._bind_local_hotkeys()
        self._apply_always_on_top()

        self.root.bind_all("<Escape>", self._on_escape)

        self.tray_icon = None
        self._start_tray()
        self.hotkey_listener = None
        self._start_hotkeys()

    # ---------- ttk 样式 ----------
    def _init_ttk_style(self):
        try:
            style = ttk.Style()
            for theme in ("vista", "clam", "default"):
                if theme in style.theme_names():
                    try:
                        style.theme_use(theme)
                        break
                    except Exception:
                        pass
            style.map(
                "Treeview",
                background=[
                    ("selected", "focus", self.COLOR_SEL_FOCUS),
                    ("selected", "!focus", self.COLOR_SEL),
                ],
                foreground=[
                    ("selected", "focus", "black"),
                    ("selected", "!focus", "black"),
                ],
            )
        except Exception:
            log_exception("初始化 ttk 样式失败")

    def _setup_fonts(self, size: int):
        try:
            size = int(size)
        except Exception:
            size = 11
        size = max(9, min(18, size))
        try:
            for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont",
                         "TkHeadingFont", "TkTooltipFont"):
                tkfont.nametofont(name).configure(size=size)
            tkfont.nametofont("TkFixedFont").configure(size=size)
        except Exception:
            log_exception("设置字体失败")

    def _apply_tree_rowheight(self):
        try:
            size = tkfont.nametofont("TkDefaultFont").cget("size")
            ttk.Style().configure("Treeview", rowheight=int(size * 2.2))
        except Exception:
            pass

    def _install_entry_text_helpers(self):
        def entry_select_all(e):
            try:
                e.widget.select_range(0, "end")
                e.widget.icursor("end")
            except Exception:
                pass
            return "break"

        def text_select_all(e):
            try:
                e.widget.tag_add("sel", "1.0", "end-1c")
                e.widget.mark_set("insert", "1.0")
                e.widget.see("insert")
            except Exception:
                pass
            return "break"

        for cls in ("Entry", "TEntry"):
            self.root.bind_class(cls, "<Control-a>", entry_select_all)
            self.root.bind_class(cls, "<Control-A>", entry_select_all)
        self.root.bind_class("Text", "<Control-a>", text_select_all)
        self.root.bind_class("Text", "<Control-A>", text_select_all)

    # ---------- UI 构建 ----------
    def _build_ui(self):
        # ============ 顶部工具条 ============
        top = ttk.Frame(self.root, padding=(8, 6))
        top.pack(fill="x")

        left_top = ttk.Frame(top)
        left_top.pack(side="left", fill="x", expand=True)

        ttk.Label(left_top, text="搜索").pack(side="left")
        self.search_entry = ttk.Entry(left_top, textvariable=self.search_var,
                                      width=22)
        self.search_entry.pack(side="left", padx=(4, 8))
        self.search_entry.focus_set()
        self.search_entry.bind(
            "<Down>",
            lambda e: (self.tree.focus_set(), self._select_first(), "break")[2])
        self.search_entry.bind(
            "<Return>",
            lambda e: (self.tree.focus_set(), self._select_first(), "break")[2])

        ttk.Label(left_top, text="分类").pack(side="left")
        self.category_combo = ttk.Combobox(
            left_top, textvariable=self.category_var, width=10, state="readonly"
        )
        self.category_combo.pack(side="left", padx=(4, 8))
        self.category_combo.bind("<<ComboboxSelected>>",
                                 lambda e: self._refresh_list())

        ttk.Checkbutton(left_top, text="收藏", variable=self.fav_only_var,
                        command=self._refresh_list).pack(side="left", padx=2)
        ttk.Checkbutton(left_top, text="常用优先", variable=self.sort_var,
                        command=self._on_default_sort_toggle).pack(side="left", padx=2)
        ttk.Checkbutton(left_top, text="📌 置顶", variable=self.always_on_top_var,
                        command=self._toggle_always_on_top).pack(side="left", padx=2)

        right_top = ttk.Frame(top)
        right_top.pack(side="right")
        ttk.Button(right_top, text="⚡ 小窗", command=self.show_quick_paster,
                   width=8).pack(side="left", padx=2)
        ttk.Separator(right_top, orient="vertical").pack(side="left", fill="y", padx=4)
        ttk.Button(right_top, text="➕ 新增", command=self.add_prompt, width=8)\
            .pack(side="left", padx=2)
        ttk.Button(right_top, text="✎ 编辑", command=self.edit_prompt, width=8)\
            .pack(side="left", padx=2)
        ttk.Button(right_top, text="✕ 删除", command=self.delete_prompt, width=8)\
            .pack(side="left", padx=2)
        ttk.Separator(right_top, orient="vertical").pack(side="left", fill="y", padx=4)
        ttk.Button(right_top, text="⚙", command=self.open_settings, width=3)\
            .pack(side="left", padx=2)

        # ============ 中部 ============
        body = ttk.PanedWindow(self.root, orient="horizontal")
        body.pack(fill="both", expand=True, padx=8, pady=2)

        # —— 左:列表 ——
        left = ttk.Frame(body)
        body.add(left, weight=2)

        cols = ("idx", "fav", "rating", "title", "category", "use")
        self.tree = ttk.Treeview(
            left, columns=cols, show="headings",
            selectmode="extended",
        )

        self._col_titles = {
            "idx": "#",
            "fav": "★",
            "rating": "评分",
            "title": "标题",
            "category": "分类",
            "use": "次数",
        }
        for c, label in self._col_titles.items():
            self.tree.heading(c, text=label,
                              command=lambda cc=c: self._on_heading_click(cc))

        self.tree.column("idx",      width=30, anchor="center", stretch=False)
        self.tree.column("fav",      width=28, anchor="center", stretch=False)
        self.tree.column("rating",   width=70, anchor="center", stretch=False)
        self.tree.column("title",    width=200, anchor="w")
        self.tree.column("category", width=64, anchor="center", stretch=False)
        self.tree.column("use",      width=50, anchor="center", stretch=False)

        self._apply_tree_rowheight()

        self.tree.tag_configure("odd",        background=self.COLOR_ODD)
        self.tree.tag_configure("hover",      background=self.COLOR_HOVER)
        self.tree.tag_configure("hover_sel",  background=self.COLOR_SEL_HOVER)
        self.tree.tag_configure("fav",        foreground=self.COLOR_FAV_FG)

        vsb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self.tree.bind("<<TreeviewSelect>>", lambda e: self._on_select())
        self.tree.bind("<Double-Button-1>", self._on_tree_double_click)
        self.tree.bind("<Return>", lambda e: self._tree_return())

        self.tree.bind("<Button-3>", self._on_tree_right_click)
        if sys.platform == "darwin":
            self.tree.bind("<Button-2>", self._on_tree_right_click)
            self.tree.bind("<Control-Button-1>", self._on_tree_right_click)

        self.tree.bind("<Motion>", self._on_tree_motion)
        self.tree.bind("<Leave>", self._on_tree_leave)

        # —— 右:预览 ——
        right = ttk.Frame(body)
        body.add(right, weight=3)

        info = ttk.Frame(right)
        info.pack(fill="x", pady=(0, 4))

        self.detail_title = ttk.Label(info, text="标题:",
                                       font=("", 11, "bold"))
        self.detail_title.pack(anchor="w")

        rating_row = ttk.Frame(info)
        rating_row.pack(anchor="w", fill="x", pady=(2, 0))
        ttk.Label(rating_row, text="评分:").pack(side="left")
        self.detail_rating = StarRating(rating_row, value=0, size=12,
                                         command=self._on_rating_changed)
        self.detail_rating.pack(side="left", padx=(4, 0))
        self.detail_last_used = ttk.Label(rating_row, text="",
                                           foreground="#888")
        self.detail_last_used.pack(side="left", padx=(16, 0))

        self.detail_meta = ttk.Label(info, text="", foreground="#666",
                                      justify="left")
        self.detail_meta.pack(anchor="w")

        self.detail_note = ttk.Label(info, text="", foreground="#555",
                                      wraplength=440, justify="left")
        self.detail_note.pack(anchor="w", fill="x", pady=(2, 0))

        prev_frame = ttk.Frame(right)
        prev_frame.pack(fill="both", expand=True)
        self.preview = tk.Text(prev_frame, wrap="word", undo=False, height=8)
        psb = ttk.Scrollbar(prev_frame, orient="vertical", command=self.preview.yview)
        self.preview.configure(yscrollcommand=psb.set)
        self.preview.pack(side="left", fill="both", expand=True)
        psb.pack(side="right", fill="y")
        self.preview.tag_configure("search_match", background="#fff3a4")
        self.preview.tag_configure("template", background="#e8f1ff",
                                    foreground="#0f5fbf")
        self.preview.configure(state="disabled")

        act = ttk.Frame(right)
        act.pack(fill="x", pady=4)
        ttk.Button(act, text="粘贴", command=self.paste_selected)\
            .pack(side="left", padx=2)
        ttk.Button(act, text="复制", command=self.copy_selected)\
            .pack(side="left", padx=2)
        ttk.Button(act, text="重命名", command=self.start_inline_rename)\
            .pack(side="left", padx=2)
        ttk.Button(act, text="复制一份", command=self.duplicate_prompt)\
            .pack(side="left", padx=2)
        ttk.Button(act, text="收藏/取消", command=self.toggle_favorite)\
            .pack(side="left", padx=2)

        # ============ 底部 ============
        bottom = ttk.Frame(self.root, padding=(8, 4))
        bottom.pack(fill="x")
        ttk.Button(bottom, text="导入", command=self.import_json)\
            .pack(side="left", padx=2)
        ttk.Button(bottom, text="导出", command=self.export_json)\
            .pack(side="left", padx=2)
        ttk.Button(bottom, text="退出", command=self.quit_app)\
            .pack(side="right", padx=2)
        ttk.Button(bottom, text="最小化到后台", command=self.minimize_to_tray)\
            .pack(side="right", padx=2)

        # ============ 状态栏 ============
        status = ttk.Frame(self.root, relief="sunken")
        status.pack(fill="x", side="bottom")
        ttk.Label(status, textvariable=self.status_var, anchor="w")\
            .pack(side="left", fill="x", expand=True, padx=6, pady=2)
        ttk.Label(status, textvariable=self.hotkey_status_var, anchor="e",
                  foreground="#666").pack(side="right", padx=6, pady=2)

    def _build_context_menu(self):
        self.context_menu = tk.Menu(self.root, tearoff=0)

    def _rebuild_context_menu(self, selected_count: int):
        m = self.context_menu
        m.delete(0, "end")

        lh = self.config.get("local_hotkeys", {})

        def kdisp(k):
            v = lh.get(k, "")
            return f"   ({hotkey_to_display(v)})" if v else ""

        if selected_count <= 1:
            m.add_command(label=f"粘贴到当前窗口{kdisp('paste')}",
                          command=self.paste_selected)
            m.add_command(label=f"仅复制到剪贴板{kdisp('copy_only')}",
                          command=self.copy_selected)
            m.add_separator()
            m.add_command(label=f"编辑{kdisp('edit')}",
                          command=self.edit_prompt)
            m.add_command(label=f"重命名(行内){kdisp('rename')}",
                          command=self.start_inline_rename)
            m.add_command(label=f"复制一份{kdisp('duplicate')}",
                          command=self.duplicate_prompt)
            m.add_command(label=f"收藏 / 取消收藏{kdisp('favorite')}",
                          command=self.toggle_favorite)

            rating_menu = tk.Menu(m, tearoff=0)
            for n in range(0, 6):
                label = "无评分 ☆" if n == 0 else "★" * n
                rating_menu.add_command(
                    label=label, command=lambda v=n: self._set_rating(v))
            m.add_cascade(label="设置评分", menu=rating_menu)

            m.add_separator()
            m.add_command(label=f"删除{kdisp('delete')}",
                          command=self.delete_prompt)
        else:
            m.add_command(label=f"批量复制({selected_count} 条)"
                                f"{kdisp('copy_only')}",
                          command=self.copy_selected)
            m.add_command(label=f"批量加入/取消收藏({selected_count} 条)"
                                f"{kdisp('favorite')}",
                          command=self.toggle_favorite)
            m.add_command(label=f"复制一份({selected_count} 条)"
                                f"{kdisp('duplicate')}",
                          command=self.duplicate_prompt)

            rating_menu = tk.Menu(m, tearoff=0)
            for n in range(0, 6):
                label = "无评分 ☆" if n == 0 else "★" * n
                rating_menu.add_command(
                    label=label, command=lambda v=n: self._set_rating(v))
            m.add_cascade(label=f"批量设置评分({selected_count} 条)",
                          menu=rating_menu)

            m.add_separator()
            m.add_command(label=f"批量删除({selected_count} 条){kdisp('delete')}",
                          command=self.delete_prompt)

    def _on_tree_right_click(self, event):
        try:
            iid = self.tree.identify_row(event.y)
            if iid and iid not in self.tree.selection():
                self.tree.selection_set(iid)
                self._on_select()
            self._rebuild_context_menu(len(self.tree.selection()))
            self.context_menu.tk_popup(event.x_root, event.y_root)
        except Exception:
            log_exception("弹出右键菜单失败")
        finally:
            try:
                self.context_menu.grab_release()
            except Exception:
                pass

    def _on_tree_double_click(self, event):
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
            self._on_select()
        self.edit_prompt()

    def _tree_return(self):
        self.paste_selected()
        return "break"

    def _on_escape(self, event):
        if self._rename_entry is not None:
            try:
                self._commit_rename(save=False)
            except Exception:
                pass
            return
        try:
            w = self.root.focus_get()
            if isinstance(w, (tk.Entry, ttk.Entry, tk.Text)):
                return
        except Exception:
            pass
        self.minimize_to_tray()

    def _on_default_sort_toggle(self):
        self._sort_state = None
        self._refresh_list()

    def _toggle_always_on_top(self):
        self.config.setdefault("ui", {})["always_on_top"] = bool(
            self.always_on_top_var.get())
        self._apply_always_on_top()
        save_config(self.config)

    def _apply_always_on_top(self):
        try:
            self.root.attributes("-topmost",
                                 bool(self.always_on_top_var.get()))
        except Exception:
            log_exception("设置置顶失败")

    # ---------- 悬停高亮 ----------
    def _tags_without_hover(self, tags):
        return [t for t in tags if t not in ("hover", "hover_sel")]

    def _apply_hover_tag(self, iid, on):
        if not iid or not self.tree.exists(iid):
            return
        try:
            tags = self._tags_without_hover(list(self.tree.item(iid, "tags")))
            if on:
                is_selected = iid in self.tree.selection()
                tags.append("hover_sel" if is_selected else "hover")
            self.tree.item(iid, tags=tags)
        except Exception:
            log_exception("更新 hover 标签失败")

    def _set_hover(self, iid):
        if iid == self._hover_item:
            return
        if self._hover_item:
            self._apply_hover_tag(self._hover_item, on=False)
        if iid:
            self._apply_hover_tag(iid, on=True)
        self._hover_item = iid

    def _on_tree_motion(self, event):
        try:
            iid = self.tree.identify_row(event.y)
            self._set_hover(iid or None)
        except Exception:
            pass

    def _on_tree_leave(self, event):
        self._set_hover(None)

    # ---------- 状态栏 ----------
    def _refresh_hotkey_status(self):
        hk = self.config.get("hotkeys", {})
        toggle = hotkey_to_display(hk.get("toggle", ""))
        new_hk = hotkey_to_display(hk.get("new_prompt", ""))
        quick = hotkey_to_display(hk.get("quick_paster", ""))
        qp_mod = hotkey_to_display(hk.get("quick_paste_modifier", ""))
        bits = [
            f"显隐: {toggle}",
            f"新增: {new_hk}",
        ]
        if quick:
            bits.append(f"小窗: {quick}")
        bits.append(f"快粘: {qp_mod}+1~9")
        self.hotkey_status_var.set("   ".join(bits))

    def _set_status(self, msg):
        try:
            self.status_var.set(msg)
        except Exception:
            pass

    def _set_status_default(self):
        total = len(self.displayed_prompts)
        try:
            fav = sum(1 for p in self.displayed_prompts if p.get("is_favorite"))
            rated = sum(1 for p in self.displayed_prompts
                        if int(p.get("rating") or 0) > 0)
        except Exception:
            fav = 0
            rated = 0
        sel = len(self.tree.selection()) if hasattr(self, "tree") else 0
        bits = [f"共 {total} 条", f"★ {fav}", f"评分 {rated}"]
        if sel > 1:
            bits.append(f"已选 {sel}")
        self._set_status("   ".join(bits))

    # ---------- 列表刷新 ----------
    def _refresh_categories(self):
        cats = ["全部"] + self.db.categories()
        try:
            self.category_combo["values"] = cats
            if self.category_var.get() not in cats:
                self.category_var.set("全部")
        except Exception:
            log_exception("刷新分类下拉失败")

    @staticmethod
    def _parse_ts(s):
        try:
            return time.mktime(time.strptime(s or "1970-01-01 00:00:00",
                                             "%Y-%m-%d %H:%M:%S"))
        except Exception:
            return 0

    def _quick_prefix(self, idx: int) -> str:
        if idx < 1 or idx > 9:
            return ""
        mod = self.config.get("hotkeys", {}).get("quick_paste_modifier", "<alt>")
        return f"[{hotkey_to_display(mod)}+{idx}] "

    def _update_heading_arrows(self):
        for col, base in self._col_titles.items():
            if self._sort_state and self._sort_state["col"] == col:
                arrow = " ↓" if self._sort_state["reverse"] else " ↑"
                self.tree.heading(col, text=base + arrow)
            else:
                self.tree.heading(col, text=base)

    def _on_heading_click(self, col):
        if self._sort_state and self._sort_state["col"] == col:
            self._sort_state = {"col": col, "reverse": not self._sort_state["reverse"]}
        else:
            self._sort_state = {"col": col, "reverse": False}
        self._refresh_list()

    def _default_sort(self, prompts, by_use):
        if by_use:
            prompts.sort(key=lambda p: (
                0 if p.get("is_favorite") else 1,
                -int(p.get("rating") or 0),
                -int(p.get("use_count") or 0),
                -self._parse_ts(p.get("updated_at")),
            ))
        else:
            prompts.sort(key=lambda p: (
                0 if p.get("is_favorite") else 1,
                -int(p.get("rating") or 0),
                -self._parse_ts(p.get("updated_at")),
            ))

    def _refresh_list(self):
        if self._rename_entry is not None:
            return
        try:
            keyword = self.search_var.get().strip().lower()
            cat = self.category_var.get()
            fav_only = self.fav_only_var.get()
            sort_by_use = self.sort_var.get()

            all_prompts = self.db.list_all()
            filtered = []
            for p in all_prompts:
                try:
                    if cat != "全部" and (p.get("category") or "") != cat:
                        continue
                    if fav_only and not p.get("is_favorite"):
                        continue
                    if keyword:
                        hay = " ".join([
                            str(p.get("title")    or ""),
                            str(p.get("category") or ""),
                            str(p.get("tags")     or ""),
                            str(p.get("note")     or ""),
                            str(p.get("content")  or ""),
                        ]).lower()
                        if keyword not in hay:
                            continue
                    filtered.append(p)
                except Exception:
                    log_exception("处理某条提示词时出错(已跳过)")
                    continue

            if self._sort_state:
                col = self._sort_state["col"]
                rev = self._sort_state["reverse"]
                if col == "idx":
                    self._default_sort(filtered, sort_by_use)
                    if rev:
                        filtered.reverse()
                else:
                    key_fn = self.SORT_KEYS.get(col, lambda p: 0)
                    filtered.sort(key=key_fn, reverse=rev)
            else:
                self._default_sort(filtered, sort_by_use)

            self.displayed_prompts = filtered
            self._hover_item = None

            for item in self.tree.get_children():
                self.tree.delete(item)

            for idx, p in enumerate(filtered, start=1):
                fav_mark = "★" if p.get("is_favorite") else ""
                rating = int(p.get("rating") or 0)
                rating_str = "★" * rating if rating > 0 else ""
                title = (p.get("title") or "")[:80]
                # 给模板加 📝 前缀
                if has_template_fields(p.get("content") or ""):
                    title = "📝 " + title
                if idx <= 9:
                    title = f"{self._quick_prefix(idx)}{title}"
                tags = []
                if idx % 2 == 0:
                    tags.append("odd")
                if p.get("is_favorite"):
                    tags.append("fav")
                self.tree.insert(
                    "", "end", iid=str(p["id"]),
                    values=(idx, fav_mark, rating_str, title,
                            p.get("category") or "",
                            p.get("use_count") or 0),
                    tags=tuple(tags),
                )

            self._update_heading_arrows()

            if filtered:
                first_id = str(filtered[0]["id"])
                self.tree.selection_set(first_id)
                self.tree.see(first_id)
                self._on_select()
            else:
                self._clear_preview()
                self._set_status_default()

            # 如果小窗已开,也同步刷新
            if self.quick_paster and self.quick_paster.is_visible():
                self.quick_paster._refresh()
        except Exception:
            log_exception("刷新列表失败")
            self._set_status("刷新列表失败,请查看日志")

    def _refresh_keep_selection(self, pids):
        if isinstance(pids, (int, str)):
            pids = [pids]
        try:
            self._refresh_list()
            to_select = [str(pid) for pid in pids
                         if str(pid) in self.tree.get_children()]
            if to_select:
                self.tree.selection_set(to_select)
                self.tree.see(to_select[0])
                self._on_select()
        except Exception:
            log_exception("保持选中刷新失败")

    def _select_first(self):
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(children[0])
            self.tree.see(children[0])
            self._on_select()

    # ---------- 选中获取 ----------
    def _get_selected_prompts(self):
        sel = self.tree.selection()
        if not sel:
            return []
        children = self.tree.get_children()
        sel_set = set(sel)
        ordered_ids = [c for c in children if c in sel_set]
        result = []
        for iid in ordered_ids:
            try:
                p = self.db.get(int(iid))
                if p:
                    result.append(p)
            except Exception:
                log_exception(f"读取选中行 {iid} 失败")
        return result

    def _get_selected_prompt(self):
        items = self._get_selected_prompts()
        return items[0] if items else None

    # ---------- 预览 ----------
    def _on_select(self):
        items = self._get_selected_prompts()
        if not items:
            self._clear_preview()
            self._set_status_default()
            return

        p = items[0]
        if len(items) == 1:
            self._active_rating_pid = p["id"]
            self.detail_title.config(text=f"标题:{p.get('title') or ''}")
            self.detail_rating.set_enabled(True)
            self.detail_rating.set(int(p.get("rating") or 0))

            last_used = p.get("last_used_at") or "—"
            self.detail_last_used.config(text=f"   最近使用:{last_used}")

            meta = (f"分类:{p.get('category') or ''}    "
                    f"标签:{p.get('tags') or ''}    "
                    f"使用次数:{p.get('use_count') or 0}    "
                    f"更新:{p.get('updated_at') or ''}")
            self.detail_meta.config(text=meta)

            note = (p.get("note") or "").strip()
            self.detail_note.config(
                text=(f"📌 {note}" if note else ""))
            self._set_preview_text(p.get("content") or "")
        else:
            self._active_rating_pid = None
            self.detail_title.config(
                text=f"已选 {len(items)} 条　|　首条:{p.get('title') or ''}")
            self.detail_rating.set_enabled(False)
            self.detail_rating.set(0)
            self.detail_last_used.config(text="")
            self.detail_meta.config(
                text="多选模式:右键或按钮可批量复制 / 收藏 / 评分 / 删除;"
                     "粘贴只会粘贴第一条")
            self.detail_note.config(text="")
            self._set_preview_text(p.get("content") or "")
        self._set_status_default()

    def _set_preview_text(self, text):
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", text)

        # 模板字段高亮(蓝底)
        try:
            for m in _TEMPLATE_PATTERN.finditer(text):
                spec = m.group(1).strip()
                # 跳过纯内置变量
                name = spec.split(":", 1)[0].strip() if ":" in spec else spec
                if name.lower() in RESERVED_VARS and ":" not in spec:
                    continue
                start_idx = m.start()
                end_idx = m.end()
                start = f"1.0+{start_idx}c"
                end = f"1.0+{end_idx}c"
                self.preview.tag_add("template", start, end)
        except Exception:
            pass

        # 搜索匹配高亮
        kw = self.search_var.get().strip()
        if kw:
            try:
                start = "1.0"
                while True:
                    pos = self.preview.search(kw, start, stopindex="end",
                                              nocase=True)
                    if not pos:
                        break
                    end = f"{pos}+{len(kw)}c"
                    self.preview.tag_add("search_match", pos, end)
                    start = end
            except Exception:
                pass

        self.preview.configure(state="disabled")

    def _clear_preview(self):
        self._active_rating_pid = None
        self.detail_title.config(text="标题:")
        self.detail_rating.set(0)
        self.detail_rating.set_enabled(False)
        self.detail_last_used.config(text="")
        self.detail_meta.config(text="")
        self.detail_note.config(text="")
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.configure(state="disabled")

    # ---------- 评分回调 ----------
    def _on_rating_changed(self, value):
        if not self._active_rating_pid:
            return
        pid = self._active_rating_pid
        try:
            self.db.update_rating(pid, value)
            self._refresh_keep_selection(pid)
            msg = "已清除评分" if value == 0 else f"已设置评分:{'★' * value}"
            self._set_status(msg)
        except Exception:
            log_exception("更新评分失败")
            messagebox.showerror("错误", "更新评分失败,请查看日志")

    def _set_rating(self, value):
        """右键菜单的批量评分。"""
        items = self._get_selected_prompts()
        if not items:
            return
        try:
            for p in items:
                self.db.update_rating(p["id"], value)
            self._refresh_keep_selection([p["id"] for p in items])
            msg = "已清除评分" if value == 0 else f"已设置评分:{'★' * value}"
            self._set_status(f"{msg}({len(items)} 条)")
        except Exception:
            log_exception("批量设置评分失败")
            messagebox.showerror("错误", "设置评分失败,请查看日志")

    def rating_up(self):
        """快捷键:评分 +1"""
        items = self._get_selected_prompts()
        if not items:
            return
        try:
            for p in items:
                new_v = min(5, int(p.get("rating") or 0) + 1)
                self.db.update_rating(p["id"], new_v)
            self._refresh_keep_selection([p["id"] for p in items])
            self._set_status(f"评分 +1({len(items)} 条)")
        except Exception:
            log_exception("评分 +1 失败")

    def rating_down(self):
        """快捷键:评分 -1"""
        items = self._get_selected_prompts()
        if not items:
            return
        try:
            for p in items:
                new_v = max(0, int(p.get("rating") or 0) - 1)
                self.db.update_rating(p["id"], new_v)
            self._refresh_keep_selection([p["id"] for p in items])
            self._set_status(f"评分 -1({len(items)} 条)")
        except Exception:
            log_exception("评分 -1 失败")

    # ---------- 剪贴板与粘贴 ----------
    def _copy_to_clipboard(self, text):
        try:
            pyperclip.copy(text or "")
            return True
        except Exception:
            log_exception("写入剪贴板失败")
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(text or "")
                self.root.update()
                return True
            except Exception:
                log_exception("tk 剪贴板也失败")
                return False

    def _release_modifier_keys(self):
        candidates = [
            "alt", "alt_l", "alt_r", "alt_gr",
            "ctrl", "ctrl_l", "ctrl_r",
            "shift", "shift_l", "shift_r",
            "cmd", "cmd_l", "cmd_r",
        ]
        for name in candidates:
            k = getattr(keyboard.Key, name, None)
            if k is None:
                continue
            try:
                self._kb_controller.release(k)
            except Exception:
                pass

    def _simulate_paste(self):
        try:
            self._release_modifier_keys()
            modifier = (keyboard.Key.cmd if sys.platform == "darwin"
                        else keyboard.Key.ctrl)
            with self._kb_controller.pressed(modifier):
                self._kb_controller.press("v")
                self._kb_controller.release("v")
            return True
        except Exception:
            log_exception("模拟粘贴失败")
            return False

    def _expand(self, text):
        enabled = bool(self.config.get("ui", {}).get("expand_variables", True))
        return expand_variables(text, enabled=enabled)

    def copy_selected(self):
        items = self._get_selected_prompts()
        if not items:
            self._set_status("未选中提示词")
            return

        # 复制不做模板填空,只展开内置变量(用户可能想保留 {主题} 这种占位符
        # 自己复制走;粘贴流程才会弹填空框)
        if len(items) == 1:
            text = self._expand(items[0].get("content") or "")
            ok_msg = f"已复制:{items[0].get('title')}"
        else:
            sep = "\n\n---\n\n"
            text = sep.join(self._expand(p.get("content") or "") for p in items)
            ok_msg = f"已合并复制 {len(items)} 条到剪贴板"

        if self._copy_to_clipboard(text):
            for p in items:
                self.db.increment_use(p["id"])
            self._set_status(ok_msg)
            self._refresh_keep_selection([p["id"] for p in items])
        else:
            self._set_status("复制失败,请查看日志")

    def paste_selected(self):
        items = self._get_selected_prompts()
        if not items:
            self._set_status("未选中提示词")
            return
        if len(items) > 1:
            self._set_status(f"已选 {len(items)} 条,只粘贴第一条;批量请用复制")
        self._paste_prompt(items[0])

    def _paste_prompt(self, p, parent=None):
        """统一的粘贴入口。

        流程:
          1. 若内容含模板字段 → 弹「填写参数」对话框,用户取消则中止
          2. 展开内置变量({clipboard}/{date}/...)
          3. 写剪贴板 + 累加 use_count + 写 last_used_at
          4. 隐藏当前可见的程序窗口
          5. 模拟 Ctrl+V 粘到原应用
        """
        parent = parent or self.root
        content = p.get("content") or ""

        # —— 1. 模板填空 ——
        fields = parse_template_fields(content)
        if fields:
            try:
                last_vals = self._last_template_values.get(p["id"], {})
                dlg = TemplateFillDialog(parent, p.get("title", ""),
                                         fields, last_values=last_vals)
            except Exception:
                log_exception("打开模板填空对话框失败")
                return
            if dlg.result is None:
                # 用户取消 — 不动任何东西
                return
            # 记住这次填的值,下次同一模板回显
            self._last_template_values[p["id"]] = dict(dlg.result)
            content = fill_template(content, dlg.result)

        # —— 2. 展开内置变量 ——
        content = self._expand(content)

        # —— 3. 剪贴板 ——
        if not self._copy_to_clipboard(content):
            self._set_status("剪贴板写入失败")
            return

        self.db.increment_use(p["id"])

        # —— 4. 隐藏可见窗口 ——
        hidden_any = False
        if self.window_visible:
            self._hide_window()
            hidden_any = True
        if self.quick_paster and self.quick_paster.is_visible():
            self.quick_paster.hide()
            hidden_any = True

        delay = 240 if hidden_any else 130

        def do_paste():
            ok = self._simulate_paste()
            if ok:
                self._set_status(f"已粘贴:{p.get('title')}")
            else:
                self._set_status(f"已复制(粘贴模拟失败):{p.get('title')}")
            try:
                self._refresh_keep_selection(p["id"])
            except Exception:
                log_exception("粘贴后刷新失败")

        self.root.after(delay, do_paste)

    # ---------- 收藏 ----------
    def toggle_favorite(self):
        items = self._get_selected_prompts()
        if not items:
            return
        try:
            all_fav = all(p.get("is_favorite") for p in items)
            target = 0 if all_fav else 1
            for p in items:
                self.db.update(
                    p["id"], p["title"], p["category"], p["tags"], p["content"],
                    target,
                    rating=p.get("rating", 0),
                    note=p.get("note", ""),
                )
            self._refresh_categories()
            self._refresh_keep_selection([p["id"] for p in items])
            self._set_status(
                f"{'取消收藏' if target == 0 else '加入收藏'}:{len(items)} 条"
            )
        except Exception:
            log_exception("切换收藏失败")
            messagebox.showerror("错误", "切换收藏失败,请查看日志")

    # ---------- 行内重命名 ----------
    def start_inline_rename(self):
        items = self._get_selected_prompts()
        if not items:
            self._set_status("未选中提示词")
            return
        if len(items) > 1:
            self._set_status("只能对单条提示词重命名")
            return
        p = items[0]
        iid = str(p["id"])
        if not self.tree.exists(iid):
            return

        self.tree.see(iid)
        self.tree.update_idletasks()
        bbox = self.tree.bbox(iid, "title")
        if not bbox:
            return
        x, y, w, h = bbox

        current_title = p.get("title") or ""

        entry = tk.Entry(self.tree, borderwidth=1, relief="solid",
                         font=tkfont.nametofont("TkDefaultFont"))
        entry.insert(0, current_title)
        entry.select_range(0, "end")
        entry.icursor("end")
        entry.place(x=x, y=y, width=w, height=h)
        entry.focus_set()

        self._rename_entry = entry
        self._rename_pid = p["id"]
        self._rename_original = current_title
        self._rename_done = False

        entry.bind("<Return>",    lambda e: self._commit_rename(save=True))
        entry.bind("<KP_Enter>",  lambda e: self._commit_rename(save=True))
        entry.bind("<Escape>",    lambda e: self._commit_rename(save=False))
        entry.bind("<FocusOut>",  lambda e: self._commit_rename(save=True))

    def _commit_rename(self, save: bool):
        if self._rename_done or self._rename_entry is None:
            return
        self._rename_done = True
        new_title = self._rename_entry.get().strip() if save else None
        pid = self._rename_pid
        original = self._rename_original
        try:
            self._rename_entry.destroy()
        except Exception:
            pass
        self._rename_entry = None

        if save and new_title and new_title != original:
            p = self.db.get(pid)
            if not p:
                return
            try:
                self.db.update(
                    p["id"], new_title, p["category"], p["tags"],
                    p["content"], p.get("is_favorite") or 0,
                    rating=p.get("rating", 0),
                    note=p.get("note", ""),
                )
                self._refresh_keep_selection(pid)
                self._set_status(f"已重命名:{new_title}")
            except Exception:
                log_exception("行内重命名失败")
                messagebox.showerror("错误", "重命名失败,请查看日志")

    # ---------- 复制一份 ----------
    def duplicate_prompt(self):
        items = self._get_selected_prompts()
        if not items:
            return
        new_ids = []
        try:
            for p in items:
                new_title = f"{p.get('title') or ''} - 副本"
                new_id = self.db.add(
                    new_title,
                    p.get("category") or "默认",
                    p.get("tags") or "",
                    p.get("content") or "",
                    int(p.get("is_favorite") or 0),
                    rating=int(p.get("rating") or 0),
                    note=p.get("note") or "",
                )
                new_ids.append(new_id)
            self._refresh_categories()
            self._refresh_keep_selection(new_ids)
            self._set_status(f"已复制 {len(new_ids)} 条")
        except Exception:
            log_exception("复制提示词失败")
            messagebox.showerror("错误", "复制失败,请查看日志")

    # ---------- 增删改 ----------
    def add_prompt(self):
        if not self.window_visible:
            self.show_window()
        dlg = EditDialog(self.root, title="新增提示词")
        if dlg.result:
            try:
                pid = self.db.add(**dlg.result)
                self._refresh_categories()
                self._refresh_keep_selection(pid)
                self._set_status("已保存")
            except Exception:
                log_exception("新增失败")
                messagebox.showerror("错误", "新增失败,请查看日志")

    def edit_prompt(self):
        items = self._get_selected_prompts()
        if not items:
            self._set_status("未选中提示词")
            return
        if len(items) > 1:
            messagebox.showinfo(
                "提示", f"已选中 {len(items)} 条,编辑功能只对单条生效。\n"
                       f"请先点击其中某一条再编辑。"
            )
            return
        p = items[0]
        dlg = EditDialog(self.root, title="编辑提示词", initial=p)
        if dlg.result:
            try:
                self.db.update(
                    p["id"],
                    dlg.result["title"], dlg.result["category"],
                    dlg.result["tags"], dlg.result["content"],
                    dlg.result["is_favorite"],
                    rating=dlg.result.get("rating", 0),
                    note=dlg.result.get("note", ""),
                )
                self._refresh_categories()
                self._refresh_keep_selection(p["id"])
                self._set_status("已保存")
            except Exception:
                log_exception("编辑失败")
                messagebox.showerror("错误", "保存失败,请查看日志")

    def delete_prompt(self):
        items = self._get_selected_prompts()
        if not items:
            return

        if len(items) == 1:
            msg = f"确定要删除「{items[0].get('title')}」吗?\n此操作不可撤销。"
        else:
            preview = "\n".join(f"  • {p.get('title')}" for p in items[:5])
            if len(items) > 5:
                preview += f"\n  … 还有 {len(items) - 5} 条"
            msg = (f"确定要删除选中的 {len(items)} 条提示词吗?\n"
                   f"此操作不可撤销。\n\n{preview}")

        if not messagebox.askyesno("确认删除", msg):
            return
        try:
            for p in items:
                self.db.delete(p["id"])
            self._refresh_categories()
            self._refresh_list()
            self._set_status(f"已删除 {len(items)} 条")
        except Exception:
            log_exception("删除失败")
            messagebox.showerror("错误", "删除失败,请查看日志")

    # ---------- 全选 / 聚焦搜索 ----------
    def select_all_items(self):
        items = self.tree.get_children()
        if items:
            self.tree.selection_set(items)
            self._on_select()
        return "break"

    def focus_search(self):
        try:
            self.search_entry.focus_set()
            self.search_entry.select_range(0, "end")
        except Exception:
            pass
        return "break"

    # ---------- 快速粘贴小窗 ----------
    def show_quick_paster(self):
        if self.quick_paster is None:
            self.quick_paster = QuickPasterWindow(self)
        try:
            self.quick_paster.show()
        except Exception:
            log_exception("打开快速粘贴小窗失败")
        return "break"

    def toggle_quick_paster(self):
        if self.quick_paster is None:
            self.quick_paster = QuickPasterWindow(self)
        try:
            self.quick_paster.toggle()
        except Exception:
            log_exception("切换快速粘贴小窗失败")

    # ---------- 导入 / 导出 ----------
    def export_json(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".json",
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")],
            initialfile=f"prompts_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json",
            title="导出为 JSON",
        )
        if not path:
            return
        try:
            data = self.db.list_all()
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            self._set_status(f"已导出到 {path}")
            messagebox.showinfo("成功", f"已导出 {len(data)} 条提示词到:\n{path}")
        except Exception:
            log_exception("导出失败")
            messagebox.showerror("错误", "导出失败,请查看日志")

    def import_json(self):
        path = filedialog.askopenfilename(
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")],
            title="导入 JSON",
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                raise ValueError("JSON 顶层必须是列表")
            ok, skipped = 0, 0
            for item in data:
                try:
                    if not isinstance(item, dict):
                        skipped += 1
                        continue
                    title = (item.get("title") or "").strip()
                    content = item.get("content") or ""
                    if not title or not content.strip():
                        skipped += 1
                        continue
                    self.db.add(
                        title,
                        item.get("category") or "默认",
                        item.get("tags") or "",
                        content,
                        1 if item.get("is_favorite") else 0,
                        rating=int(item.get("rating") or 0),
                        note=item.get("note") or "",
                    )
                    ok += 1
                except Exception:
                    log_exception("导入某条失败(已跳过)")
                    skipped += 1
                    continue
            self._refresh_categories()
            self._refresh_list()
            self._set_status(f"导入完成:成功 {ok} 条,跳过 {skipped} 条")
            messagebox.showinfo("成功", f"成功导入 {ok} 条提示词\n跳过 {skipped} 条")
        except Exception:
            log_exception("导入失败")
            messagebox.showerror("错误", "导入失败,请查看日志")

    # ---------- 设置 ----------
    def open_settings(self):
        dlg = SettingsDialog(self.root, self.config)
        if not dlg.result:
            return
        try:
            new_font = dlg.result["ui"]["font_size"]
            if new_font != self.config.get("ui", {}).get("font_size"):
                self._setup_fonts(new_font)
                self._apply_tree_rowheight()

            self.config.setdefault("ui", {}).update(dlg.result["ui"])
            self.config.setdefault("hotkeys", {}).update(dlg.result["hotkeys"])
            self.config["local_hotkeys"] = dlg.result["local_hotkeys"]
            save_config(self.config)

            self.always_on_top_var.set(
                bool(self.config["ui"].get("always_on_top", False)))
            self._apply_always_on_top()

            self._restart_hotkeys()
            self._bind_local_hotkeys()

            self._refresh_list()
            self._refresh_hotkey_status()
            self._set_status("设置已保存并生效")
        except Exception:
            log_exception("应用设置失败")
            messagebox.showerror("错误", "应用设置失败,请查看日志")

    # ---------- 本地快捷键绑定 ----------
    def _bind_local_hotkeys(self):
        for binding in self._bound_tree_keys:
            try:
                self.tree.unbind(binding)
            except Exception:
                pass
        for binding in self._bound_root_keys:
            try:
                self.root.unbind_all(binding)
            except Exception:
                pass
        self._bound_tree_keys = []
        self._bound_root_keys = []

        cfg = self.config.get("local_hotkeys", {})

        for action, method_name in self.LOCAL_ACTIONS.items():
            hk = cfg.get(action, "")
            if not hk:
                continue
            tk_binding = pynput_hotkey_to_tk_binding(hk)
            if not tk_binding:
                logger.warning("无法转换本地热键 %s: %s", action, hk)
                continue

            method = getattr(self, method_name, None)
            if method is None:
                continue

            handler = self._make_local_handler(method)

            if action in self.GLOBAL_LIKE_ACTIONS:
                try:
                    self.root.bind_all(tk_binding, handler)
                    self._bound_root_keys.append(tk_binding)
                except Exception:
                    log_exception(f"绑定 root 失败: {action}")
            else:
                try:
                    self.tree.bind(tk_binding, handler)
                    self._bound_tree_keys.append(tk_binding)
                except Exception:
                    log_exception(f"绑定 tree 失败: {action}")

        logger.info("本地热键已应用 tree=%s root=%s",
                    self._bound_tree_keys, self._bound_root_keys)

    @staticmethod
    def _make_local_handler(method):
        def handler(_event=None):
            try:
                method()
            except Exception:
                log_exception("本地热键回调出错")
            return "break"
        return handler

    # ---------- 窗口显示 / 隐藏 / 退出 ----------
    def show_window(self):
        def _show():
            try:
                self.root.deiconify()
                try:
                    self.root.state("normal")
                except Exception:
                    pass
                self.root.lift()
                self.root.focus_force()
                if not self.always_on_top_var.get():
                    try:
                        self.root.attributes("-topmost", True)
                        self.root.after(250,
                                        lambda: self.root.attributes("-topmost", False))
                    except Exception:
                        pass
                self.window_visible = True
            except Exception:
                log_exception("显示窗口失败")
        self.root.after(0, _show)

    def _hide_window(self):
        try:
            self.root.withdraw()
            self.window_visible = False
        except Exception:
            log_exception("隐藏窗口失败")

    def hide_window(self):
        self.root.after(0, self._hide_window)

    def minimize_to_tray(self):
        if self.tray_icon is None:
            try:
                self.root.iconify()
            except Exception:
                pass
            self.window_visible = False
            self._set_status("已最小化(未启用托盘)")
            return
        self._hide_window()
        self._set_status("已最小化到后台")

    def toggle_window(self):
        if self.window_visible:
            self.hide_window()
        else:
            self.show_window()

    def quit_app(self):
        if not messagebox.askyesno("退出", "确认要退出提示词管理器吗?"):
            return
        self.root.after(0, self._do_quit)

    def _do_quit(self):
        if self._exiting:
            return
        self._exiting = True

        try:
            self.config["window"] = {
                "width":  self.root.winfo_width(),
                "height": self.root.winfo_height(),
                "x":      self.root.winfo_x(),
                "y":      self.root.winfo_y(),
            }
            self.config["show_only_favorites"] = bool(self.fav_only_var.get())
            self.config["category_filter"] = self.category_var.get()
            self.config["sort_by_use_count"] = bool(self.sort_var.get())
            self.config.setdefault("ui", {})["always_on_top"] = bool(
                self.always_on_top_var.get())
            save_config(self.config)
        except Exception:
            log_exception("保存配置失败")

        try:
            if self.hotkey_listener is not None:
                self.hotkey_listener.stop()
        except Exception:
            log_exception("停止热键失败")

        try:
            if self.tray_icon is not None:
                self.tray_icon.stop()
        except Exception:
            log_exception("停止托盘失败")

        try:
            if self.quick_paster is not None:
                self.quick_paster.destroy()
        except Exception:
            log_exception("销毁小窗失败")

        try:
            self.root.destroy()
        except Exception:
            log_exception("销毁窗口失败")

    # ---------- 系统托盘 ----------
    def _make_tray_image(self):
        if Image is None or ImageDraw is None:
            return None
        try:
            img = Image.new("RGB", (64, 64), color=(40, 110, 200))
            d = ImageDraw.Draw(img)
            d.rectangle((6, 6, 58, 58), outline=(255, 255, 255), width=3)
            d.rectangle((20, 16, 26, 48), fill=(255, 255, 255))
            d.ellipse((20, 16, 44, 34), outline=(255, 255, 255), width=4)
            return img
        except Exception:
            log_exception("创建托盘图标失败")
            return None

    def _start_tray(self):
        if pystray is None or Image is None:
            logger.warning("未启用系统托盘(pystray/pillow 不可用)")
            return
        image = self._make_tray_image()
        if image is None:
            return
        try:
            menu = TrayMenu(
                TrayItem("显示主窗口", lambda icon, item: self.show_window(),
                         default=True),
                TrayItem("隐藏主窗口", lambda icon, item: self.hide_window()),
                TrayItem("⚡ 快速粘贴小窗",
                         lambda icon, item: self.root.after(0, self.show_quick_paster)),
                TrayItem("新增提示词",
                         lambda icon, item: self.root.after(0, self.add_prompt)),
                TrayItem("始终置顶",
                         lambda icon, item: self._tray_toggle_topmost(),
                         checked=lambda item: bool(self.always_on_top_var.get())),
                TrayItem("设置",
                         lambda icon, item: self.root.after(0, self.open_settings)),
                TrayMenu.SEPARATOR,
                TrayItem("退出", lambda icon, item: self.root.after(0, self._do_quit)),
            )
            self.tray_icon = pystray.Icon("prompt_paster", image, "提示词管理器", menu)
            t = threading.Thread(target=self._tray_run_safe, daemon=True)
            t.start()
        except Exception:
            log_exception("启动托盘失败")
            self.tray_icon = None

    def _tray_toggle_topmost(self):
        def _do():
            self.always_on_top_var.set(not self.always_on_top_var.get())
            self._toggle_always_on_top()
        self.root.after(0, _do)

    def _tray_run_safe(self):
        try:
            self.tray_icon.run()
        except Exception:
            log_exception("托盘运行异常")

    # ---------- 全局热键 ----------
    def _build_hotkey_mapping(self):
        hk = self.config.get("hotkeys", {})
        toggle = hk.get("toggle")       or DEFAULT_CONFIG["hotkeys"]["toggle"]
        new_hk = hk.get("new_prompt")   or DEFAULT_CONFIG["hotkeys"]["new_prompt"]
        quick  = hk.get("quick_paster") or ""
        qp_mod = hk.get("quick_paste_modifier") \
            or DEFAULT_CONFIG["hotkeys"]["quick_paste_modifier"]

        mapping = {
            toggle: self._hotkey_toggle,
            new_hk: self._hotkey_new,
        }
        if quick and quick not in mapping:
            mapping[quick] = self._hotkey_quick_paster

        for n in self.QUICK_PASTE_NUMS:
            combo = f"{qp_mod}+{n}"
            if combo in mapping:
                continue
            mapping[combo] = (lambda nn=n: self._hotkey_quick_paste(int(nn)))
        return mapping

    def _start_hotkeys(self):
        mapping = self._build_hotkey_mapping()
        try:
            self.hotkey_listener = keyboard.GlobalHotKeys(mapping)
            self.hotkey_listener.start()
            logger.info("全局热键启动成功: %s", list(mapping.keys()))
        except Exception:
            log_exception("注册全局热键失败")
            self.hotkey_listener = None
            self.root.after(500, lambda: messagebox.showwarning(
                "全局热键不可用",
                "无法注册全局热键。\n\n"
                "可能原因:\n"
                "  • Linux Wayland 不支持 pynput 全局热键,请改用 X11;\n"
                "  • macOS 需在「系统设置 → 隐私 → 输入监控 / 辅助功能」"
                "里给运行 Python 的终端授权;\n"
                "  • 当前快捷键被其他程序占用,可在 ⚙ 设置 中改成别的组合。\n\n"
                "程序仍可正常使用,只是不能用全局快捷键。"
            ))

    def _restart_hotkeys(self):
        try:
            if self.hotkey_listener is not None:
                self.hotkey_listener.stop()
        except Exception:
            log_exception("停止旧热键失败")
        self.hotkey_listener = None
        self._start_hotkeys()

    def _hotkey_toggle(self):
        self.root.after(0, self.toggle_window)

    def _hotkey_new(self):
        self.root.after(0, self.add_prompt)

    def _hotkey_quick_paster(self):
        self.root.after(0, self.toggle_quick_paster)

    def _hotkey_quick_paste(self, n):
        def _do():
            try:
                if 1 <= n <= len(self.displayed_prompts):
                    p_short = self.displayed_prompts[n - 1]
                    p = self.db.get(p_short["id"]) or p_short
                    self._paste_prompt(p)
                else:
                    self._set_status(f"当前列表没有第 {n} 条提示词")
            except Exception:
                log_exception("快速粘贴失败")
                self._set_status("快速粘贴失败,请查看日志")
        self.root.after(0, _do)

    # ---------- 运行 ----------
    def run(self):
        try:
            self.root.mainloop()
        except Exception:
            log_exception("主循环异常")
        finally:
            try:
                if self.hotkey_listener is not None:
                    self.hotkey_listener.stop()
            except Exception:
                pass
            try:
                if self.tray_icon is not None:
                    self.tray_icon.stop()
            except Exception:
                pass


# ========== 开机自启(预留) ==========
def enable_autostart(enable: bool = True):
    raise NotImplementedError("开机自启功能预留,暂未实现")


# ========== 入口 ==========
def main():
    def _excepthook(exc_type, exc_value, exc_tb):
        logger.error("未捕获异常", exc_info=(exc_type, exc_value, exc_tb))
        try:
            messagebox.showerror(
                "程序异常",
                f"{exc_type.__name__}: {exc_value}\n\n详细信息已写入:\n{LOG_PATH}"
            )
        except Exception:
            pass

    sys.excepthook = _excepthook

    try:
        app = PromptPasterApp()
        app.run()
    except Exception:
        log_exception("启动失败")
        try:
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror(
                "启动失败",
                f"程序启动失败,请查看日志:\n{LOG_PATH}"
            )
            r.destroy()
        except Exception:
            pass

if __name__ == "__main__":
    main()