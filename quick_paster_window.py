# -*- coding: utf-8 -*-
"""
快速粘贴小窗模块

从原 prompt_paster 单文件版中拆分出来的 Ditto 风「快速粘贴」小窗。
主程序通过 `from quick_paster_window import QuickPasterWindow` 引入。

新增：
- 小窗口列表中右键提示词，可打开菜单；
- 菜单支持「详细查看」和「粘贴」；
- 详细查看窗口展示标题、分类、标签、收藏、评分、使用次数、时间信息、备注、完整提示词内容；
- 详情窗口内也可直接点击「粘贴」。
"""

import logging
import re
import sys
import traceback
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk


logger = logging.getLogger("prompt_paster")


def log_exception(prefix: str = ""):
    logger.error((prefix or "异常") + "\n" + traceback.format_exc())


# 与主程序模板字段识别逻辑保持一致：纯内置变量不显示为模板字段；
# 普通 {字段}、{字段:默认值}、{字段:选项1|选项2}、{字段:多行} 都视为模板字段。
_TEMPLATE_PATTERN = re.compile(r"\{([^{}\n]+?)\}")

RESERVED_VARS = {
    "clipboard", "date", "time", "datetime", "iso_date",
    "year", "month", "day", "hour", "minute", "second",
    "weekday", "weekday_cn",
}


def has_template_fields(text: str) -> bool:
    if not text:
        return False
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
        return True
    return False


# ========== Ditto 风「快速粘贴」小窗 ==========
class QuickPasterWindow:
    """紧凑浮窗。鼠标附近弹出 + 搜索 + ↑↓ + Enter + Ctrl+1~9。"""

    WIDTH = 460
    HEIGHT = 520

    # 共享主窗的配色
    COLOR_HOVER     = "#eef4fc"
    COLOR_ODD       = "#fafbfc"
    COLOR_SEL       = "#cce4f7"
    COLOR_SEL_FOCUS = "#99c9ef"
    COLOR_FAV_FG    = "#c47b00"

    def __init__(self, app):
        self.app = app
        self.window = None
        self.tree = None
        self.search_var = None
        self.search_entry = None
        self.preview_label = None
        self.fav_var = None
        self.context_menu = None
        self._prompts = []

    def is_visible(self):
        if self.window is None:
            return False
        try:
            return bool(self.window.winfo_exists() and self.window.winfo_viewable())
        except Exception:
            return False

    def show(self):
        if self.window is not None:
            try:
                exists = bool(self.window.winfo_exists())
            except Exception:
                exists = False
            if exists:
                try:
                    self.window.deiconify()
                    self.window.lift()
                    if self.search_var is not None:
                        self.search_var.set("")
                    self._refresh()
                    self._position()
                    self.window.focus_force()
                    if self.search_entry is not None:
                        self.search_entry.focus_set()
                    return
                except Exception:
                    log_exception("重新显示快速粘贴失败")
                    self.window = None

        self._build()
        self._refresh()
        self._position()
        try:
            self.window.focus_force()
            self.search_entry.focus_set()
        except Exception:
            pass

    def hide(self):
        if self.window is None:
            return
        try:
            self.window.withdraw()
        except Exception:
            log_exception("隐藏快速粘贴窗口失败")

    def destroy(self):
        if self.window is None:
            return
        try:
            self.window.destroy()
        except Exception:
            pass
        self.window = None
        self.context_menu = None

    def toggle(self):
        if self.is_visible():
            self.hide()
        else:
            self.show()

    def _build(self):
        win = tk.Toplevel(self.app.root)
        self.window = win
        self.context_menu = None
        win.title("快速粘贴")
        win.geometry(f"{self.WIDTH}x{self.HEIGHT}")
        win.minsize(380, 360)
        try:
            win.attributes("-topmost", True)
        except Exception:
            pass
        win.protocol("WM_DELETE_WINDOW", self.hide)

        # —— 顶部 ——
        topbar = ttk.Frame(win, padding=(10, 10, 10, 6))
        topbar.pack(fill="x")
        ttk.Label(topbar, text="⚡", font=("", 14),
                  foreground="#3478b9").pack(side="left", padx=(0, 6))
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._refresh())
        entry = ttk.Entry(topbar, textvariable=self.search_var,
                          font=("", 11))
        entry.pack(side="left", fill="x", expand=True)
        self.search_entry = entry

        # —— 过滤行 ——
        filter_row = ttk.Frame(win, padding=(10, 0, 10, 4))
        filter_row.pack(fill="x")
        self.fav_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(filter_row, text="仅收藏", variable=self.fav_var,
                        command=self._refresh).pack(side="left")
        ttk.Label(filter_row,
                  text="↑↓ 选择    Enter 粘贴    Esc 关闭    右键详情",
                  foreground="#888").pack(side="right")

        # —— 列表 ——
        list_frame = ttk.Frame(win, padding=(8, 0, 8, 4))
        list_frame.pack(fill="both", expand=True)

        cols = ("idx", "rating", "title", "cat")
        tree = ttk.Treeview(list_frame, columns=cols, show="headings",
                            selectmode="browse")
        tree.heading("idx",    text="#")
        tree.heading("rating", text="★")
        tree.heading("title",  text="标题")
        tree.heading("cat",    text="分类")
        tree.column("idx",    width=30,  anchor="center", stretch=False)
        tree.column("rating", width=70,  anchor="center", stretch=False)
        tree.column("title",  width=220, anchor="w")
        tree.column("cat",    width=70,  anchor="center", stretch=False)

        try:
            size = tkfont.nametofont("TkDefaultFont").cget("size")
            ttk.Style().configure("Treeview", rowheight=int(size * 2.1))
        except Exception:
            pass

        tree.tag_configure("odd", background=self.COLOR_ODD)
        tree.tag_configure("fav", foreground=self.COLOR_FAV_FG)

        sb = ttk.Scrollbar(list_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree = tree

        # —— 预览 ——
        prev_frame = ttk.Frame(win, padding=(10, 4, 10, 8))
        prev_frame.pack(fill="x")
        self.preview_label = ttk.Label(
            prev_frame, text="", foreground="#555",
            wraplength=self.WIDTH - 30, justify="left",
            anchor="w",
        )
        self.preview_label.pack(fill="x")

        # —— 绑定 ——
        entry.bind("<Down>",      self._move_sel_down)
        entry.bind("<Up>",        self._move_sel_up)
        entry.bind("<Return>",    self._on_paste_current)
        entry.bind("<KP_Enter>",  self._on_paste_current)
        entry.bind("<Escape>",    lambda e: (self.hide(), "break")[1])

        tree.bind("<<TreeviewSelect>>",  lambda e: self._update_preview())
        tree.bind("<Double-Button-1>",   self._on_paste_current)
        tree.bind("<Return>",            self._on_paste_current)
        tree.bind("<KP_Enter>",          self._on_paste_current)
        tree.bind("<Escape>",            lambda e: (self.hide(), "break")[1])

        # 右键菜单：详细查看 / 粘贴
        tree.bind("<Button-3>", self._on_tree_right_click)
        if sys.platform == "darwin":
            tree.bind("<Button-2>", self._on_tree_right_click)
            tree.bind("<Control-Button-1>", self._on_tree_right_click)

        # 数字快速粘贴(Ctrl+1~9)
        for i in range(1, 10):
            win.bind(f"<Control-Key-{i}>", lambda e, n=i: self._paste_nth(n))

    def _position(self):
        try:
            self.window.update_idletasks()
            sw = self.window.winfo_screenwidth()
            sh = self.window.winfo_screenheight()
            w = self.window.winfo_width()
            h = self.window.winfo_height()
            try:
                mx = self.window.winfo_pointerx()
                my = self.window.winfo_pointery()
                x = max(20, min(sw - w - 20, mx - w // 2))
                y = max(20, min(sh - h - 40, my - 30))
            except Exception:
                x = (sw - w) // 2
                y = (sh - h) // 3
            self.window.geometry(f"+{x}+{y}")
        except Exception:
            log_exception("定位快速粘贴窗口失败")

    def _filtered_prompts(self):
        keyword = (self.search_var.get() or "").strip().lower() if self.search_var else ""
        fav_only = self.fav_var.get() if self.fav_var else False
        prompts = self.app.db.list_all()

        out = []
        for p in prompts:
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
            out.append(p)

        out.sort(key=lambda p: (
            0 if p.get("is_favorite") else 1,
            -int(p.get("rating")    or 0),
            -int(p.get("use_count") or 0),
        ))
        return out[:200]

    def _refresh(self):
        if self.tree is None:
            return
        try:
            for item in self.tree.get_children():
                self.tree.delete(item)
            self._prompts = self._filtered_prompts()
            for idx, p in enumerate(self._prompts, start=1):
                rating = int(p.get("rating") or 0)
                stars = "★" * rating if rating > 0 else ""
                title = (p.get("title") or "")[:60]
                if p.get("is_favorite"):
                    title = "♥ " + title
                if has_template_fields(p.get("content") or ""):
                    title = "📝 " + title
                tags = []
                if idx % 2 == 0:
                    tags.append("odd")
                if p.get("is_favorite"):
                    tags.append("fav")
                self.tree.insert(
                    "", "end", iid=str(p["id"]),
                    values=(idx, stars, title, p.get("category") or ""),
                    tags=tuple(tags),
                )
            if self._prompts:
                first = str(self._prompts[0]["id"])
                self.tree.selection_set(first)
                self.tree.see(first)
                self._update_preview()
            else:
                self.preview_label.configure(text="(无匹配结果)")
        except Exception:
            log_exception("刷新快速粘贴窗口失败")

    def _update_preview(self):
        if not self.tree or not self.preview_label:
            return
        sel = self.tree.selection()
        if not sel:
            self.preview_label.configure(text="")
            return
        try:
            pid = int(sel[0])
            p = next((x for x in self._prompts if x["id"] == pid), None)
            if not p:
                self.preview_label.configure(text="")
                return
            content = (p.get("content") or "").strip()
            if len(content) > 140:
                content = content[:140] + "…"
            content = content.replace("\n", " ⏎ ")
            note = (p.get("note") or "").strip()
            lines = []
            if note:
                lines.append(f"📌 {note}")
            lines.append(content)
            self.preview_label.configure(text="\n".join(lines))
        except Exception:
            self.preview_label.configure(text="")

    def _move_sel_down(self, event=None):
        items = self.tree.get_children()
        if not items:
            return "break"
        sel = self.tree.selection()
        if not sel:
            self.tree.selection_set(items[0])
            self.tree.see(items[0])
        else:
            try:
                cur_idx = items.index(sel[0])
                new_idx = min(len(items) - 1, cur_idx + 1)
                self.tree.selection_set(items[new_idx])
                self.tree.see(items[new_idx])
            except Exception:
                pass
        self._update_preview()
        return "break"

    def _move_sel_up(self, event=None):
        items = self.tree.get_children()
        if not items:
            return "break"
        sel = self.tree.selection()
        if not sel:
            self.tree.selection_set(items[0])
            self.tree.see(items[0])
        else:
            try:
                cur_idx = items.index(sel[0])
                new_idx = max(0, cur_idx - 1)
                self.tree.selection_set(items[new_idx])
                self.tree.see(items[new_idx])
            except Exception:
                pass
        self._update_preview()
        return "break"

    def _on_tree_right_click(self, event):
        """小窗列表右键菜单。"""
        if self.tree is None:
            return "break"

        try:
            iid = self.tree.identify_row(event.y)
            if not iid:
                return "break"

            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self._update_preview()

            if self.context_menu is None:
                self.context_menu = tk.Menu(self.window, tearoff=0)
            else:
                self.context_menu.delete(0, "end")

            self.context_menu.add_command(
                label="详细查看",
                command=self._show_detail_current,
            )
            self.context_menu.add_separator()
            self.context_menu.add_command(
                label="粘贴",
                command=self._on_paste_current,
            )

            self.context_menu.tk_popup(event.x_root, event.y_root)

        except Exception:
            log_exception("快速粘贴右键菜单失败")
        finally:
            try:
                if self.context_menu is not None:
                    self.context_menu.grab_release()
            except Exception:
                pass

        return "break"

    def _show_detail_current(self):
        """查看当前选中提示词的完整详情。"""
        if self.tree is None:
            return

        sel = self.tree.selection()
        if not sel:
            return

        try:
            pid = int(sel[0])
            p = self.app.db.get(pid)
            if not p:
                return
            self._show_detail_window(p)
        except Exception:
            log_exception("打开快速粘贴详情失败")

    def _show_detail_window(self, p):
        """快速粘贴小窗里的只读详情窗口。"""
        parent = self.window or self.app.root

        top = tk.Toplevel(parent)
        top.title("提示词详情")
        top.geometry("680x560")
        top.minsize(520, 420)
        top.transient(parent)

        try:
            top.attributes("-topmost", True)
        except Exception:
            pass

        root = ttk.Frame(top, padding=12)
        root.pack(fill="both", expand=True)

        # 标题
        title = p.get("title") or ""
        ttk.Label(
            root,
            text=title,
            font=("", 13, "bold"),
            wraplength=620,
            justify="left",
        ).pack(anchor="w", fill="x")

        # 元信息
        rating = int(p.get("rating") or 0)
        rating_text = "★" * rating if rating > 0 else "无评分"
        fav_text = "是" if p.get("is_favorite") else "否"

        meta_text = (
            f"分类：{p.get('category') or ''}    "
            f"标签：{p.get('tags') or ''}\n"
            f"收藏：{fav_text}    "
            f"评分：{rating_text}    "
            f"使用次数：{p.get('use_count') or 0}\n"
            f"最近使用：{p.get('last_used_at') or '—'}\n"
            f"创建时间：{p.get('created_at') or '—'}    "
            f"更新时间：{p.get('updated_at') or '—'}"
        )

        ttk.Label(
            root,
            text=meta_text,
            foreground="#666",
            justify="left",
        ).pack(anchor="w", fill="x", pady=(8, 8))

        # 备注
        note = (p.get("note") or "").strip()
        if note:
            note_box = ttk.LabelFrame(root, text="备注", padding=8)
            note_box.pack(fill="x", pady=(0, 8))
            ttk.Label(
                note_box,
                text=note,
                foreground="#555",
                wraplength=620,
                justify="left",
            ).pack(anchor="w", fill="x")

        # 内容
        content_box = ttk.LabelFrame(root, text="提示词内容", padding=6)
        content_box.pack(fill="both", expand=True)

        txt = tk.Text(content_box, wrap="word", undo=False)
        sb = ttk.Scrollbar(content_box, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb.set)

        txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        txt.insert("1.0", p.get("content") or "")
        txt.configure(state="disabled")

        # 底部按钮
        btns = ttk.Frame(root)
        btns.pack(fill="x", pady=(10, 0))

        ttk.Button(
            btns,
            text="粘贴",
            command=lambda: self._detail_paste_and_close(top, p),
            width=10,
        ).pack(side="right", padx=4)

        ttk.Button(
            btns,
            text="关闭",
            command=top.destroy,
            width=10,
        ).pack(side="right", padx=4)

        top.bind("<Escape>", lambda e: top.destroy())

        try:
            top.update_idletasks()
            px = parent.winfo_rootx()
            py = parent.winfo_rooty()
            pw = parent.winfo_width()
            ph = parent.winfo_height()
            tw = top.winfo_width()
            th = top.winfo_height()
            x = max(0, px + (pw - tw) // 2)
            y = max(0, py + (ph - th) // 2)
            top.geometry(f"+{x}+{y}")
            top.focus_force()
        except Exception:
            pass

    def _detail_paste_and_close(self, detail_window, p):
        """详情窗口里点击粘贴。"""
        try:
            detail_window.destroy()
        except Exception:
            pass

        try:
            self.app._paste_prompt(p, parent=self.window or self.app.root)
        except Exception:
            log_exception("详情窗口粘贴失败")

    def _on_paste_current(self, event=None):
        sel = self.tree.selection()
        if not sel:
            return "break"
        try:
            pid = int(sel[0])
            p = self.app.db.get(pid)
            if not p:
                return "break"
            # 把 self.window 作为 fill 弹窗的 parent,这样填空对话框
            # 是相对小窗居中的;_paste_prompt 内部会负责把小窗 / 主窗
            # 都隐掉再 Ctrl+V。
            self.app._paste_prompt(p, parent=self.window)
        except Exception:
            log_exception("快速粘贴失败")
        return "break"

    def _paste_nth(self, n):
        if n < 1 or n > len(self._prompts):
            return "break"
        try:
            p = self.app.db.get(self._prompts[n - 1]["id"])
            if not p:
                return "break"
            self.app._paste_prompt(p, parent=self.window)
        except Exception:
            log_exception("快速粘贴(数字)失败")
        return "break"
