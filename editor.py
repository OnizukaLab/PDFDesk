from bisect import bisect_right
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import islice
import math
from multiprocessing import freeze_support, get_context
import os
from pathlib import Path
import sqlite3
import sys
from threading import Event
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, simpledialog, ttk
import webbrowser

import pymupdf as pdf
from PIL import Image, ImageTk
from tkinterdnd2 import COPY, DND_FILES, REFUSE_DROP, TkinterDnD

from ai_edits import parse_proposal, proposal_request
from chat_history import (
    ChatEntry, ChatPost, ChatSession, document_key, forget_pdf_thread, load_chat_session,
    pdf_thread, save_chat_session, save_pdf_thread,
)
from claude_code import CLAUDE_SUFFIXES, ChatSessionUnavailable, ask_claude, locate_claude
from codex_code import ask_codex, locate_codex
from localization import LANGUAGES, load_language, load_settings, save_language, save_setting, settings_path, translate
from pdf_document import (
    HIGHLIGHTS, HighlightColor, HighlightComment, HighlightDeletion, HighlightNote, LinkEdit, Mark, TextEditBatch,
    apply_document_edits, document_info_for_chat, editable_lines, export_pdf, file_signature, group_comment_notes, group_marks, highlight_notes,
    initialize_search_worker, make_text_edit, open_document, page_text_for_chat, preview_highlights,
    search_page, search_page_order, search_worker_pages, select_page_text, selected_text_line, selection_lines, text_in_highlight, text_line_at,
    text_near_point, web_link_at, word_highlight_at,
)
from version import APP_VERSION

if sys.platform == "darwin":
    from macos_print import print_pdf
else:
    from windows_print import print_pdf


BG = "#111827"
PANEL = "#1a2435"
BORDER = "#34435c"
INK = "#edf2fb"
MUTED = "#adbbd0"
ACCENT = "#60a5fa"
FONT = ("Yu Gothic UI", 10)
EDITOR_FONT_SIZES = (9, 10, 11, 12, 14, 16, 18, 20, 22, 24)
LEFT_PANE_MIN = 180
PDF_PANE_MIN = 220
CHAT_PANE_MIN = 235
PANE_DIVIDER_WIDTH = 7
CHAT_SERVICES = {"Codex": "ChatGPT", "Claude Code": "Claude"}
PAGE_MARGIN = 24
PAGE_GAP = 18


@dataclass(frozen=True)
class PageLayout:
    x: float
    y: float
    width: int
    height: int
    scale: float


class Editor:
    def __init__(self, root):
        self.root = root
        self.language = load_language()
        self.localized_widgets = {}
        self.status_messages = {}
        settings = load_settings(settings_path())
        self.editor_font_sizes = {}
        self.editor_fonts = {}
        for kind in ("comment", "chat"):
            size = settings.get(f"{kind}_font_size")
            if type(size) is not int or size not in EDITOR_FONT_SIZES:
                size = FONT[1]
            self.editor_font_sizes[kind] = tk.IntVar(master=root, value=size)
            self.editor_fonts[kind] = tkfont.Font(root=root, family=FONT[0], size=size)
        self.chat_speaker_font = tkfont.Font(root=root, family=FONT[0], weight="bold",
                                            size=self.editor_font_sizes["chat"].get() + 1)
        self.root.title(self.tr("PDF デスク"))
        self.root.geometry("1180x840")
        self.root.minsize(780, 520)
        self.root.configure(bg=BG)
        self.document = None
        self.data = None
        self.password = None
        self.path = None
        self.signature = None
        self.index = 0
        self.marks = []
        self.zoom = None
        self.fit_page_mode = False
        self.drag = None
        self.drag_text_lines = None
        self.pointer_start = None
        self.pointer_moved = False
        self.selected_highlight = None
        self.comment_notes = []
        self.text_selection = None
        self.geometry_document = None
        self.page_sizes = ()
        self.page_layout = []
        self.page_tops = []
        self.page_rasters = {}
        self.image_size = None
        self.origin = (0, 0)
        self.mode = "コメント"
        self.tool = "移動"
        self.exporting = False
        self.search_hits = []
        self.search_phrase = ""
        self.search_index = -1
        self.search_pool = None
        self.search_future = None
        self.search_job = None
        self.search_pages = None
        self.search_running = False
        self.search_failed = False
        self.search_origin = None
        self.search_auto_jump = False
        self.claude = locate_claude()
        self.codex = locate_codex()
        self.chat_service = "Codex"
        self.chat_session = ChatSession()
        self.running_chat_session = None
        self.running_service = None
        self.chat_cancel = None
        self.resize_job = None
        self.executor = ProcessPoolExecutor(max_workers=1)
        self.chat_executor = ThreadPoolExecutor(max_workers=1)
        self.build()
        self.set_mode("コメント")

    def tr(self, key, **values):
        return translate(self.language, key, **values)

    def localized(self, widget, key):
        if widget.winfo_toplevel() == self.root:
            self.localized_widgets[widget] = key
        widget.configure(text=self.tr(key))
        return widget

    def set_status(self, widget, key, *, labels=None, **values):
        self.status_messages[widget] = key, labels or {}, values
        self.refresh_status(widget)

    def refresh_status(self, widget):
        key, labels, values = self.status_messages[widget]
        widget.configure(text=self.tr(key, **values, **{name: self.tr(label) for name, label in labels.items()}))

    def set_language(self, language):
        if self.language == language:
            return
        try:
            save_language(language)
        except OSError as error:
            self.language_choice.set(self.language)
            self.notify(messagebox.showerror, "言語設定を保存できませんでした", str(error))
            return
        self.language = language
        self.root.title(self.tr("PDF デスク"))
        for widget, key in self.localized_widgets.items():
            widget.configure(text=self.tr(key))
        self.help_menu.entryconfigure(0, label=self.tr("ショートカット一覧…"))
        self.language_choice.set(language)
        self.language_button.configure(text=f"{LANGUAGES[language]} ▾")
        for widget in self.status_messages:
            self.refresh_status(widget)
        self.populate_search_results()
        self.refresh_transcript()
        self.refresh_comments()
        if self.document is None:
            self.render()

    def notify(self, dialog, title, message):
        return dialog(self.tr(title), self.tr(message), parent=self.root)

    def button(self, parent, label, action):
        button = tk.Button(
            parent, command=action, font=FONT, fg=INK, bg=PANEL,
            activebackground=BORDER, activeforeground=INK, disabledforeground="#77859d",
            relief="flat", padx=10, pady=5, highlightthickness=0, cursor="hand2",
        )
        button.pack(side="left", padx=2)
        return self.localized(button, label)

    def font_size_picker(self, parent, kind):
        controls = tk.Frame(parent, bg=PANEL)
        label = tk.Label(controls, bg=PANEL, fg=MUTED, font=FONT)
        self.localized(label, "文字サイズ").pack(side="left", padx=(0, 4))
        choice = ttk.Combobox(controls, width=3, state="readonly", values=EDITOR_FONT_SIZES,
                              textvariable=self.editor_font_sizes[kind])
        choice.pack(side="left")

        def apply_size(_event):
            size = self.editor_font_sizes[kind].get()
            self.editor_fonts[kind].configure(size=size)
            if kind == "chat":
                self.chat_speaker_font.configure(size=size + 1)
            try:
                save_setting(f"{kind}_font_size", size)
            except OSError as error:
                messagebox.showerror(self.tr("文字サイズの設定を保存できませんでした"),
                                     str(error), parent=parent.winfo_toplevel())

        choice.bind("<<ComboboxSelected>>", apply_size)
        return controls

    def build(self):
        top = tk.Frame(self.root, bg=BG, padx=18, pady=12)
        top.pack(fill="x")
        title = tk.Label(top, bg=BG, fg=INK, font=("Yu Gothic UI", 18, "bold"))
        self.localized(title, "PDF デスク").pack(side="left")
        actions = tk.Frame(top, bg=BG)
        actions.pack(side="right")
        self.open_button = self.button(actions, "開く", self.pick_file)
        self.search_button = self.button(actions, "検索", self.open_search)
        self.print_button = self.button(actions, "印刷", self.print_document)
        self.file_edit_actions = tk.Frame(actions, bg=BG)
        self.file_edit_actions.pack(side="left")
        self.save_button = self.button(self.file_edit_actions, "保存", self.save)
        self.save_button.configure(bg="#20446f")
        self.save_as_button = self.button(self.file_edit_actions, "別名で保存", self.save_as)
        self.chat_button = self.button(actions, "AI チャット", self.toggle_chat)
        self.language_choice = tk.StringVar(master=self.root, value=self.language)
        self.language_button = tk.Menubutton(
            actions, text=f"{LANGUAGES[self.language]} ▾", font=FONT, fg=INK, bg=PANEL,
            activebackground=BORDER, activeforeground=INK, padx=10, pady=5,
        )
        self.language_button.pack(side="left", padx=2)
        self.language_menu = tk.Menu(self.language_button, tearoff=False)
        for code, label in LANGUAGES.items():
            self.language_menu.add_radiobutton(
                label=label, value=code, variable=self.language_choice,
                command=lambda code=code: self.set_language(code),
            )
        self.language_button.configure(menu=self.language_menu)
        help_button = tk.Menubutton(actions, font=FONT, fg=INK, bg=PANEL,
                                    activebackground=BORDER, activeforeground=INK, padx=10, pady=5)
        self.localized(help_button, "ヘルプ ▾").pack(side="left", padx=2)
        self.help_menu = tk.Menu(help_button, tearoff=False)
        self.help_menu.add_command(label=self.tr("ショートカット一覧…"), command=self.show_shortcuts)
        self.help_menu.add_separator()
        version_label = f"PDFDesk {APP_VERSION}"
        self.help_menu.add_command(
            label=version_label,
            command=lambda: self.notify(messagebox.showinfo, "PDFDesk について", version_label),
        )
        help_button.configure(menu=self.help_menu)
        self.filename = tk.Label(top, bg=BG, fg=MUTED, font=FONT, anchor="w")
        self.filename.pack(side="left", fill="x", expand=True, padx=18)

        bar = tk.Frame(self.root, bg=PANEL, padx=12, pady=5)
        bar.pack(fill="x")
        mode_bar = tk.Frame(bar, bg=PANEL)
        mode_bar.pack(fill="x")
        self.mode_buttons = {
            name: self.button(mode_bar, f"{name}モード", lambda name=name: self.set_mode(name))
            for name in ("コメント", "編集")
        }
        self.tool_buttons = {"移動": self.button(mode_bar, "移動", lambda: self.choose_tool("移動"))}
        self.tool_buttons["テキスト選択"] = self.button(
            mode_bar, "テキスト選択", lambda: self.choose_tool("テキスト選択"),
        )
        self.copy_button = self.button(mode_bar, "コピー", self.copy_selection)

        self.change_tools = tk.Frame(bar, bg=PANEL)
        self.comment_tools = tk.Frame(self.change_tools, bg=PANEL)
        self.edit_tools = tk.Frame(self.change_tools, bg=PANEL)
        self.replace_button = self.button(self.edit_tools, "選択した文字を変更", self.edit_selection)
        self.tool_buttons["編集"] = self.button(self.edit_tools, "行を編集", lambda: self.choose_tool("編集"))
        highlight_label = tk.Label(self.comment_tools, fg=MUTED, bg=PANEL, font=FONT)
        self.localized(highlight_label, "ハイライト").pack(side="left", padx=(8, 3))
        for name, (color, _) in HIGHLIGHTS.items():
            button = self.button(self.comment_tools, f"● {name}", lambda name=name: self.apply_highlight_color(name))
            button.configure(fg=color)
            self.tool_buttons[name] = button
        self.tool_buttons["墨消し"] = self.button(self.comment_tools, "▰ 墨消し", lambda: self.choose_tool("墨消し"))
        self.edit_comment_button = self.button(self.comment_tools, "コメント入力…", self.edit_highlight_comment)
        self.comments_button = self.button(self.comment_tools, "コメント一覧", self.toggle_comments)
        self.undo_button = self.button(self.change_tools, "元に戻す", self.undo)

        bottom = tk.Frame(self.root, bg=PANEL, padx=12, pady=6)
        bottom.pack(side="bottom", fill="x")
        self.page_number = tk.StringVar(value="–")
        self.page_entry = tk.Entry(bottom, width=5, justify="center", textvariable=self.page_number,
                                   font=FONT, bg=BG, fg=INK, insertbackground=INK, relief="flat")
        self.page_entry.pack(side="left", padx=4, ipady=4)
        self.page_entry.bind("<Return>", self.go_to_page)
        self.page_total = tk.Label(bottom, fg=MUTED, bg=PANEL, font=FONT)
        self.page_total.pack(side="left")
        self.minus_button = self.button(bottom, "−", lambda: self.adjust_zoom(1 / 1.25))
        self.plus_button = self.button(bottom, "+", lambda: self.adjust_zoom(1.25))
        self.fit_button = self.button(bottom, "幅に合わせる", self.fit_width)
        self.fit_page_button = self.button(bottom, "ページ全体", self.fit_page)
        self.scale_label = tk.Label(bottom, fg=MUTED, bg=PANEL, font=FONT)
        self.scale_label.pack(side="left", padx=6)
        self.status = tk.Label(bottom, fg=MUTED, bg=PANEL, font=FONT, anchor="e")
        self.status.pack(side="right", fill="x", expand=True)

        self.panes = tk.Frame(self.root, bg=BG)
        self.panes.pack(fill="both", expand=True)
        self.panes.grid_columnconfigure(2, weight=1, minsize=PDF_PANE_MIN)
        self.panes.grid_rowconfigure(0, weight=1)
        self.left_width = 260
        self.chat_width = 290
        self.pane_resize_start = None
        self.left_pane = tk.Frame(self.panes, bg=PANEL)
        self.left_pane.grid_columnconfigure(0, weight=1)
        self.left_pane.grid_rowconfigure(0, weight=1)
        self.left_pane.grid_propagate(False)
        self.build_search(self.left_pane)
        self.build_comments(self.left_pane)
        self.build_chat(self.panes)
        self.chat_panel.pack_propagate(False)
        self.left_divider = self.build_divider("left")
        self.chat_divider = self.build_divider("chat")
        self.panes.bind("<Configure>", self.layout_panes)
        view = tk.Frame(self.panes, bg=BG)
        view.grid(row=0, column=2, sticky="nsew")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(view, bg=BG, highlightthickness=0, yscrollincrement=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vertical = ttk.Scrollbar(view, orient="vertical", command=self.vertical_scrollbar)
        self.vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(view, orient="horizontal", command=self.canvas.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self.canvas.configure(yscrollcommand=self.report_vertical_scroll, xscrollcommand=horizontal.set)
        self.canvas.bind("<Configure>", self.on_resize)
        self.canvas.bind("<ButtonPress-1>", self.start_drag)
        self.canvas.bind("<B1-Motion>", self.move_drag)
        self.canvas.bind("<ButtonRelease-1>", self.click_page)
        self.canvas.bind("<Control-ButtonRelease-1>", self.open_page_link)
        self.canvas.bind("<Motion>", self.update_link_cursor)
        self.canvas.bind("<Double-Button-1>", self.double_click_page)
        self.canvas.bind("<ButtonRelease-3>", self.right_click_highlight)
        if sys.platform == "darwin":
            self.canvas.bind("<ButtonRelease-2>", self.right_click_highlight)
            self.canvas.bind("<Command-v>", self.paste_highlight_comment)
            self.canvas.bind("<Command-c>", self.copy_selection)
        self.selection_menu = tk.Menu(self.canvas, tearoff=False)
        self.canvas.bind("<MouseWheel>", self.scroll)
        self.canvas.bind("<Control-c>", self.copy_selection)
        self.canvas.bind("<Delete>", self.delete_selected_highlight)
        if isinstance(self.root, TkinterDnD.Tk):
            # Register the page surface and its toplevel so a file can also
            # be dropped over the surrounding controls.
            for target in (self.root, self.canvas):
                target.drop_target_register(DND_FILES)
                target.dnd_bind("<<Drop>>", self.open_dropped_files)
        self.root.bind("<Control-o>", lambda _e: self.pick_file())
        self.root.bind("<Control-Shift-S>", lambda _e: self.save_as())
        if sys.platform == "darwin":
            self.root.bind("<Command-o>", lambda _e: self.pick_file())
            self.root.bind("<Command-Shift-S>", lambda _e: self.save_as())
            self.root.bind("<Command-f>", self.open_search)
            self.root.bind("<Command-z>", lambda _e: self.undo())
            self.root.createcommand("::tk::mac::OpenDocument", self.open_macos_document)
            self.root.createcommand("::tk::mac::Quit", self.close)
        for target in (self.root, self.page_entry, self.search_entry, self.chat_input, self.transcript,
                       self.results, self.comment_list, self.comment_detail):
            target.bind("<Control-s>", self.save_shortcut)
            target.bind("<Control-p>", self.print_shortcut)
            if sys.platform == "darwin":
                target.bind("<Command-s>", self.save_shortcut)
                target.bind("<Command-p>", self.print_shortcut)
        self.root.bind("<Control-f>", self.open_search)
        self.root.bind("<Control-v>", self.paste_or_next_page)
        self.root.bind("<Control-b>", lambda event: self.page_shortcut(event, -1))
        self.root.bind("<F3>", lambda _e: self.next_hit(1))
        self.root.bind("<Shift-F3>", lambda _e: self.next_hit(-1))
        for key in ("equal", "plus", "KP_Add"):
            self.root.bind(f"<Control-{key}>", lambda _e: self.zoom_key(1.25))
        for key in ("minus", "KP_Subtract"):
            self.root.bind(f"<Control-{key}>", lambda _e: self.zoom_key(1 / 1.25))
        self.root.bind("<Control-0>", lambda _e: self.fit_page())
        self.root.bind("<Control-z>", lambda _e: self.undo())
        self.root.bind("<F1>", lambda _e: self.show_shortcuts())
        self.root.bind("<Escape>", self.escape)
        self.root.bind("<Prior>", lambda e: self.key_page(e, -1))
        self.root.bind("<Next>", lambda e: self.key_page(e, 1))
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def print_shortcut(self, _event):
        self.print_document()
        return "break"

    def save_shortcut(self, _event):
        self.save()
        return "break"

    def show_shortcuts(self):
        mode_shortcuts = {
            "コメント": (
                "ハイライトの色を選び、文字の上からドラッグ",
                "移動中に文字の近くをダブルクリックしてテキスト選択に切り替え",
                "墨消ししたい範囲をドラッグ",
                "単語をダブルクリックしてハイライト",
                "ハイライトを右クリックしてコメント入力や用語の質問",
                "Delete   選択したハイライトを削除",
                "Enter   入力したコメントを適用",
                "Ctrl+V   選択したハイライトにコメントを貼り付け",
                "「コメント一覧」の項目を選ぶと該当箇所へ移動",
            ),
            "編集": ("選んだ文字を「選択した文字を変更」で置換",),
        }[self.mode]
        lines = [
            "Ctrl+O   PDF を開く",
            "Ctrl+F   文書内検索",
            "F3 / Shift+F3   次／前の検索結果",
            "Ctrl+C   選択した文字やハイライトをコピー",
            "Ctrl+V   チャット欄に貼り付け",
            "Ctrl+V（ハイライト未選択時） / Ctrl+B   次／前のページ",
            "クリック（移動・テキスト選択） / Ctrl+クリック   Web リンクを開く",
            "Enter   チャット送信",
            "Shift+Enter   コメント・チャットで改行",
            "Ctrl+P   印刷",
            "Ctrl++ / Ctrl+− / Ctrl+0   拡大／縮小／全体表示",
            "Page Up / Page Down   上下スクロール",
            "F1   この一覧",
            "Ctrl+S / Ctrl+Shift+S   保存／別名で保存",
            "Ctrl+Z   変更を取り消す",
            "", f"{self.mode}モード", *mode_shortcuts,
        ]
        messagebox.showinfo(
            self.tr("ショートカット一覧"), "\n".join(self.tr(line) for line in lines),
            parent=self.root,
        )

    def build_search(self, parent):
        self.search_panel = tk.Frame(parent, bg=PANEL, padx=10, pady=12)
        self.search_panel.grid(row=0, column=0, sticky="nsew")
        self.search_panel.grid_remove()
        header = tk.Frame(self.search_panel, bg=PANEL)
        header.pack(fill="x")
        title = tk.Label(header, bg=PANEL, fg=INK, font=("Yu Gothic UI", 11, "bold"))
        self.localized(title, "文書内検索").pack(side="left", padx=3)
        close = self.button(header, "×", self.close_search)
        close.pack_configure(side="right")
        self.query = tk.StringVar()
        self.search_input_undo = []
        self.previous_query = ""
        self.query.trace_add("write", self.record_search_input)
        self.search_entry = tk.Entry(self.search_panel, textvariable=self.query, font=FONT,
                                     bg=BG, fg=INK, insertbackground=INK, relief="flat", width=27)
        self.search_entry.pack(fill="x", pady=(7, 4), ipady=6)
        self.search_entry.bind("<Return>", lambda _e: self.run_search())
        self.search_entry.bind("<Shift-Return>", lambda _e: self.next_hit(-1))
        self.search_entry.bind("<Control-z>", self.undo_search_input)
        if sys.platform == "darwin":
            self.search_entry.bind("<Command-z>", self.undo_search_input)
        controls = tk.Frame(self.search_panel, bg=PANEL)
        controls.pack(fill="x", pady=(0, 6))
        self.button(controls, "検索", self.run_search)
        self.button(controls, "‹", lambda: self.next_hit(-1))
        self.button(controls, "›", lambda: self.next_hit(1))
        self.search_count = tk.Label(self.search_panel, bg=PANEL, fg=MUTED, font=FONT)
        self.search_count.pack(anchor="w", padx=4, pady=(0, 4))
        results_frame = tk.Frame(self.search_panel, bg=BG)
        results_frame.pack(fill="both", expand=True)
        scrollbar = ttk.Scrollbar(results_frame, orient="vertical")
        scrollbar.pack(side="right", fill="y")
        self.results = tk.Listbox(
            results_frame, bg=BG, fg=INK, font=FONT, height=10, width=29,
            selectbackground="#275684", selectforeground=INK, relief="flat",
            borderwidth=0, highlightthickness=0, exportselection=False,
            yscrollcommand=scrollbar.set,
        )
        self.results.pack(side="left", fill="both", expand=True)
        scrollbar.configure(command=self.results.yview)
        self.results.bind("<<ListboxSelect>>", self.click_hit)

    def record_search_input(self, *_args):
        query = self.query.get()
        if query != self.previous_query:
            self.search_input_undo.append(self.previous_query)
            if len(self.search_input_undo) > 100:
                del self.search_input_undo[0]
            self.previous_query = query

    def undo_search_input(self, _event):
        if self.search_input_undo:
            self.previous_query = self.search_input_undo.pop()
            self.query.set(self.previous_query)
            self.search_entry.icursor("end")
        return "break"

    def open_search(self, _event=None):
        if self.document is not None and not self.exporting:
            self.hide_comments()
            self.show_left_panel(self.search_panel)
            self.search_entry.focus_set()
            self.search_entry.selection_range(0, "end")
        return "break"

    def close_search(self):
        if self.search_panel.winfo_manager():
            self.hide_left_panel(self.search_panel)
        self.canvas.delete("search_hit")
        self.canvas.focus_set()

    def show_left_panel(self, panel):
        panel.grid()
        self.left_pane.grid(row=0, column=0, sticky="nsew")
        self.left_divider.grid(row=0, column=1, sticky="ns")
        self.layout_panes()

    def hide_left_panel(self, panel):
        panel.grid_remove()
        self.left_pane.grid_remove()
        self.left_divider.grid_remove()
        self.layout_panes()

    def build_divider(self, side):
        divider = tk.Frame(self.panes, bg=BORDER, width=PANE_DIVIDER_WIDTH, cursor="sb_h_double_arrow")
        divider.bind("<Button-1>", lambda event: self.start_pane_resize(event, side))
        divider.bind("<B1-Motion>", lambda event: self.resize_pane(event, side))
        divider.bind("<ButtonRelease-1>", self.end_pane_resize)
        return divider

    def start_pane_resize(self, event, side):
        if self.left_pane.winfo_manager():
            self.left_width = self.left_pane.winfo_width()
        if self.chat_panel.winfo_manager():
            self.chat_width = self.chat_panel.winfo_width()
        self.pane_resize_start = event.x_root, self.left_width if side == "left" else self.chat_width

    def resize_pane(self, event, side):
        if self.pane_resize_start is None:
            return
        start_x, width = self.pane_resize_start
        delta = event.x_root - start_x
        available = self.pane_space()
        if side == "left":
            other = self.chat_width if self.chat_panel.winfo_manager() else 0
            self.left_width = max(LEFT_PANE_MIN, min(width + delta, available - other))
        else:
            other = self.left_width if self.left_pane.winfo_manager() else 0
            self.chat_width = max(CHAT_PANE_MIN, min(width - delta, available - other))
        self.layout_panes()

    def end_pane_resize(self, _event):
        self.pane_resize_start = None

    def pane_space(self):
        divider_count = bool(self.left_pane.winfo_manager()) + bool(self.chat_panel.winfo_manager())
        return self.panes.winfo_width() - PDF_PANE_MIN - divider_count * PANE_DIVIDER_WIDTH

    def layout_panes(self, _event=None):
        left_open = bool(self.left_pane.winfo_manager())
        chat_open = bool(self.chat_panel.winfo_manager())
        left_min = LEFT_PANE_MIN if left_open else 0
        chat_min = CHAT_PANE_MIN if chat_open else 0
        left_extra = max(0, self.left_width - left_min) if left_open else 0
        chat_extra = max(0, self.chat_width - chat_min) if chat_open else 0
        requested = left_extra + chat_extra
        if requested:
            scale = min(1, max(0, self.pane_space() - left_min - chat_min) / requested)
            left_extra = int(left_extra * scale)
            chat_extra = int(chat_extra * scale)
        self.panes.grid_columnconfigure(0, minsize=left_min + left_extra)
        self.panes.grid_columnconfigure(4, minsize=chat_min + chat_extra)

    def escape(self, _event):
        if self.chat_panel.winfo_ismapped() and str(self.root.focus_get()).startswith(str(self.chat_panel)):
            self.toggle_chat()
        elif self.search_panel.winfo_ismapped():
            self.close_search()
        elif self.comments_panel.winfo_ismapped():
            self.hide_comments()
            self.canvas.focus_set()
        else:
            self.choose_tool("移動")

    def cancel_search(self):
        if self.search_job is not None:
            self.root.after_cancel(self.search_job)
            self.search_job = None
        if self.search_future is not None:
            self.search_future.cancel()
            self.search_future = None
        if self.search_pool is not None:
            self.search_pool.shutdown(wait=False, cancel_futures=True)
            self.search_pool = None
        self.search_running = False
        self.search_pages = None

    def refresh_search(self, *, auto_jump=False):
        self.cancel_search()
        self.search_hits = []
        self.search_index = -1
        self.search_failed = False
        self.search_origin = self.index
        self.search_auto_jump = auto_jump
        self.populate_search_results()
        self.paint_search()
        if not self.search_phrase or self.document is None:
            return
        try:
            self.search_hits = list(search_page(self.document[self.index], self.search_phrase, self.marks))
            self.search_pages = search_page_order(self.document.page_count, self.index)
            next(self.search_pages)  # Already searched the displayed page.
            self.populate_search_results()
            if auto_jump and self.search_hits:
                self.jump_to_hit(0)
            first = tuple(islice(self.search_pages, 8))
            if not first:
                return
            self.search_pool = ProcessPoolExecutor(
                max_workers=1, mp_context=get_context("spawn"),
                initializer=initialize_search_worker,
                initargs=(self.data, self.password, tuple(self.marks)),
            )
            self.search_running = True
            self.update_search_count()
            # Let Tk paint the current-page results before starting the worker.
            self.search_job = self.root.after(1, self.submit_search_pages, first)
        except (OSError, RuntimeError, ValueError) as error:
            self.fail_search(error)

    def submit_search_pages(self, numbers):
        self.search_job = None
        try:
            self.search_future = self.search_pool.submit(search_worker_pages, numbers, self.search_phrase)
            self.search_job = self.root.after(15, self.poll_search)
        except (OSError, RuntimeError, ValueError) as error:
            self.fail_search(error)

    def poll_search(self):
        self.search_job = None
        if not self.search_future.done():
            self.search_job = self.root.after(15, self.poll_search)
            return
        try:
            hits = self.search_future.result()
        except Exception as error:
            self.fail_search(error)
            return
        self.search_future = None
        if hits:
            self.search_hits.extend(hits)
            self.results.insert("end", *self.search_rows(hits))
            if (self.search_auto_jump and self.search_index < 0 and self.index == self.search_origin
                    and self.search_panel.winfo_ismapped() and not self.exporting):
                self.jump_to_hit(0)
        self.update_search_count()
        numbers = tuple(islice(self.search_pages, 8))
        if not numbers:
            self.cancel_search()
            self.update_search_count()
        else:
            self.submit_search_pages(numbers)

    def fail_search(self, error):
        self.cancel_search()
        self.search_failed = True
        self.update_search_count()
        self.set_status(self.status, "検索を完了できませんでした · {error}", error=str(error))

    def search_rows(self, hits):
        return [self.tr("{page} ページ  ·  {snippet}", page=number + 1, snippet=snippet)
                for number, _, snippet in hits]

    def update_search_count(self):
        if self.search_index >= 0:
            count = f"{self.search_index + 1} / {len(self.search_hits)}"
        else:
            count = self.tr("{count} 件", count=len(self.search_hits)) if self.search_phrase else ""
        if self.search_running:
            count += " · " + self.tr("検索中…")
        elif self.search_failed:
            count += " · " + self.tr("検索未完了")
        self.search_count.configure(text=count)

    def populate_search_results(self):
        first, _ = self.results.yview()
        self.results.delete(0, "end")
        if self.search_hits:
            self.results.insert("end", *self.search_rows(self.search_hits))
        if self.search_index >= 0:
            self.results.selection_set(self.search_index)
        self.results.yview_moveto(first)
        self.update_search_count()

    def run_search(self):
        if self.document is None or self.exporting:
            return "break"
        phrase = self.query.get().strip()
        if phrase == self.search_phrase and not self.search_failed:
            if self.search_index >= 0:
                return self.next_hit(1)
            if self.search_running:
                return "break"
        self.search_phrase = phrase
        self.refresh_search(auto_jump=True)
        return "break"

    def next_hit(self, direction):
        if self.search_hits and not self.exporting:
            self.hide_comments()
            self.show_left_panel(self.search_panel)
            origin = self.search_index if self.search_index >= 0 else (-1 if direction == 1 else 0)
            self.jump_to_hit((origin + direction) % len(self.search_hits))
        return "break"

    def click_hit(self, _event):
        selected = self.results.curselection()
        if selected and not self.exporting:
            self.jump_to_hit(selected[0])

    def jump_to_hit(self, index):
        self.search_index = index
        self.results.selection_clear(0, "end")
        self.results.selection_set(index)
        self.results.see(index)
        self.update_search_count()
        number, bounds, _ = self.search_hits[index]
        if number != self.index:
            self.show_page(number)
        self.paint_search()
        self.center_match()

    def center_match(self):
        if self.search_index < 0 or not self.search_panel.winfo_ismapped():
            return
        number, bounds, _ = self.search_hits[self.search_index]
        if number == self.index and self.image_size is not None:
            x, y = self.to_canvas((bounds.x0 + bounds.x1) / 2, (bounds.y0 + bounds.y1) / 2)
            self.center_at(x, y)

    def build_comments(self, parent):
        self.comments_panel = tk.Frame(parent, bg=PANEL, padx=10, pady=12)
        self.comments_panel.grid(row=0, column=0, sticky="nsew")
        self.comments_panel.grid_remove()
        header = tk.Frame(self.comments_panel, bg=PANEL)
        header.pack(fill="x")
        title = tk.Label(header, bg=PANEL, fg=INK, font=("Yu Gothic UI", 11, "bold"))
        self.localized(title, "コメント一覧").pack(side="left", padx=3)
        close = self.button(header, "×", self.hide_comments)
        close.pack_configure(side="right")
        self.comment_count = tk.Label(self.comments_panel, fg=MUTED, bg=PANEL, font=FONT)
        self.comment_count.pack(anchor="w", pady=4)
        rows = tk.Frame(self.comments_panel, bg=BG)
        rows.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(rows, orient="vertical")
        scroll.pack(side="right", fill="y")
        self.comment_list = tk.Listbox(
            rows, width=29, bg=BG, fg=INK, font=FONT, relief="flat", highlightthickness=0,
            selectbackground="#275684", exportselection=False, yscrollcommand=scroll.set,
        )
        self.comment_list.pack(side="left", fill="both", expand=True)
        scroll.configure(command=self.comment_list.yview)
        self.comment_list.bind("<<ListboxSelect>>", self.jump_to_comment)
        self.comment_list.bind("<Delete>", self.delete_selected_highlight)
        self.comment_list.bind("<Control-c>", self.copy_selection)
        self.comment_list.bind("<Control-v>", self.paste_highlight_comment)
        if sys.platform == "darwin":
            self.comment_list.bind("<Command-c>", self.copy_selection)
            self.comment_list.bind("<Command-v>", self.paste_highlight_comment)
        details = tk.Frame(self.comments_panel, bg=BG)
        details.pack(fill="x", pady=(6, 0))
        detail_scroll = ttk.Scrollbar(details, orient="vertical")
        detail_scroll.pack(side="right", fill="y")
        self.comment_detail = tk.Text(
            details, width=29, height=6, wrap="word", bg=BG, fg=INK, font=FONT,
            relief="flat", padx=5, pady=5, state="disabled", yscrollcommand=detail_scroll.set,
        )
        self.comment_detail.pack(side="left", fill="x", expand=True)
        self.comment_detail.bind("<Control-v>", self.paste_highlight_comment)
        if sys.platform == "darwin":
            self.comment_detail.bind("<Command-v>", self.paste_highlight_comment)
        detail_scroll.configure(command=self.comment_detail.yview)
        self.comment_occurrences = tk.Frame(self.comments_panel, bg=PANEL)
        self.comment_previous = self.button(self.comment_occurrences, "‹", lambda: self.step_comment_occurrence(-1))
        self.comment_next = self.button(self.comment_occurrences, "›", lambda: self.step_comment_occurrence(1))
        self.comment_position = tk.Label(self.comment_occurrences, bg=PANEL, fg=MUTED, font=FONT)
        self.comment_position.pack(side="left", padx=5)

    def toggle_comments(self):
        if self.comments_panel.winfo_manager():
            self.hide_comments()
        elif self.document is not None and not self.exporting:
            self.close_search()
            self.show_left_panel(self.comments_panel)
            self.comments_button.configure(bg="#334967")
            self.refresh_comments()

    def hide_comments(self):
        if not self.comments_panel.winfo_manager():
            return
        if str(self.root.focus_get()).startswith(str(self.comments_panel)):
            self.canvas.focus_set()
        self.hide_left_panel(self.comments_panel)
        self.comments_button.configure(bg=PANEL)

    def refresh_comments(self):
        if not self.comments_panel.winfo_manager() or self.document is None:
            return
        first, _ = self.comment_list.yview()
        self.comment_notes = group_comment_notes(self.document, self.marks)
        self.comment_list.delete(0, "end")
        for index, group in enumerate(self.comment_notes):
            note = group[0]
            snippet = " ".join(note.text.split())
            if len(snippet) > 64:
                snippet = snippet[:63] + "…"
            if len(group) > 1:
                snippet = f"×{len(group)}  {snippet}"
            self.comment_list.insert("end", self.tr("{page} ページ  ·  {snippet}", page=note.page + 1, snippet=snippet))
            if self.selected_highlight and any(n.key == self.selected_highlight.key for n in group):
                self.comment_list.selection_set(index)
        count = len(self.comment_notes)
        self.comment_count.configure(text=self.tr("コメント {count} 件", count=count) if count
                                     else self.tr("コメントはまだありません。"))
        self.comment_list.yview_moveto(first)
        self.show_comment_detail(self.selected_highlight)

    def show_comment_detail(self, note):
        self.comment_detail.configure(state="normal")
        self.comment_detail.delete("1.0", "end")
        if note is not None:
            self.comment_detail.insert("1.0", note.text)
        self.comment_detail.configure(state="disabled")
        self.comment_occurrences.pack_forget()
        if note is not None:
            for group in self.comment_notes:
                for index, occurrence in enumerate(group):
                    if occurrence.key == note.key and len(group) > 1:
                        self.comment_position.configure(text=self.tr("{page} ページ", page=occurrence.page + 1)
                                                            + f" · {index + 1} / {len(group)}")
                        self.comment_occurrences.pack(fill="x")
                        return

    def step_comment_occurrence(self, direction):
        if self.exporting or self.selected_highlight is None:
            return
        for group in self.comment_notes:
            for index, note in enumerate(group):
                if note.key == self.selected_highlight.key:
                    self.go_to_comment_occurrence(group[(index + direction) % len(group)])
                    return

    def jump_to_comment(self, _event):
        selected = self.comment_list.curselection()
        if not selected or self.exporting:
            return
        group = self.comment_notes[selected[0]]
        note = next((n for n in group if self.selected_highlight and n.key == self.selected_highlight.key), group[0])
        self.go_to_comment_occurrence(note)

    def go_to_comment_occurrence(self, note):
        self.select_highlight(note)
        if note.page != self.index:
            self.show_page(note.page)
        x0, y0, x1, y1 = note.boxes[0]
        if self.image_size is not None:
            self.center_at(*self.to_canvas((x0 + x1) / 2, (y0 + y1) / 2))

    def select_highlight(self, note):
        self.selected_highlight = note
        self.update_controls()
        self.paint_comment_selection()
        if self.comments_panel.winfo_manager():
            self.comment_list.selection_clear(0, "end")
            for index, row in enumerate(self.comment_notes):
                if note is not None and any(n.key == note.key for n in row):
                    self.comment_list.selection_set(index)
                    self.comment_list.see(index)
                    break
            self.show_comment_detail(note)

    def select_highlight_at(self, point):
        note = self.highlight_at(point)
        if note is not None and self.text_selection:
            self.text_selection = None
            self.paint_marks()
        self.select_highlight(note)

    def highlight_at(self, point):
        if point is None:
            return None
        position = pdf.Point(point)
        notes = list(highlight_notes(self.document, self.marks, self.index))
        return next((note for note in reversed(notes)
                     if any(position in pdf.Rect(box) for box in note.boxes)), None)

    def right_click_highlight(self, event):
        if self.exporting or not self.activate_page_at(event):
            return
        point = self.point_at(event)
        if point is None:
            return
        note = self.highlight_at(point)
        selection = self.text_selection
        if selection and selection[0] == self.index and any(pdf.Point(point) in pdf.Rect(box) for box in selection[2]):
            boxes = selection[2]
            if note is None or note.boxes != boxes:
                color = self.tool if self.tool in HIGHLIGHTS else "黄"
                note = HighlightNote(self.index, boxes, "", color=color)
        elif note is not None:
            boxes = note.boxes
        else:
            return
        self.canvas.focus_set()
        if self.mode == "コメント" and (note.xref is not None or note.mark_index is not None):
            self.select_highlight(note)
        excerpt = text_in_highlight(self.document[self.index], boxes, self.marks)
        menu = self.selection_menu
        menu.delete(0, "end")
        menu.add_command(
            label=self.tr("LLMに用語を質問"),
            command=lambda: self.ask_about_selection(excerpt), state="normal" if excerpt else "disabled",
        )
        if self.mode == "コメント":
            menu.add_command(label=self.tr("コメント入力…"),
                             command=lambda: self.edit_highlight_comment(note=note, anchor=(event.x_root, event.y_root)),
                             state="normal" if self.can_edit_comment(note) else "disabled")
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def ask_about_selection(self, excerpt):
        if not self.chat_panel.winfo_manager():
            self.toggle_chat()
        question = self.tr("PDFで選んだ語句「{text}」の意味と使われ方を説明してください。", text=excerpt)
        self.send_chat(question=question, attach=False)

    def paint_comment_selection(self):
        self.canvas.delete("comment_selection")
        note = self.selected_highlight
        if note and self.mode == "コメント" and note.page in self.page_rasters:
            for x0, y0, x1, y1 in note.boxes:
                self.canvas.create_rectangle(
                    *self.to_canvas(x0, y0, note.page), *self.to_canvas(x1, y1, note.page),
                    outline=ACCENT, dash=(3, 2), width=2, tags="comment_selection",
                )

    def paste_highlight_comment(self, _event):
        if self.can_edit_comment():
            self.edit_highlight_comment(paste=True)
            return "break"

    def paste_or_next_page(self, event):
        if event.widget in (self.root, self.canvas):
            return self.paste_highlight_comment(event) or self.page_shortcut(event, 1)

    def edit_highlight_comment(self, *, note=None, anchor=None, paste=False):
        if note is None:
            note = self.selected_highlight
        if not self.can_edit_comment(note):
            return
        dialog = tk.Toplevel(self.root, bg=PANEL, padx=12, pady=12)
        dialog.withdraw()
        dialog.title(self.tr("ハイライトのコメント"))
        if sys.platform == "win32":
            # XKeymacs uses an owned foreground window to select its dialog keymap.
            # Keep this window unowned while retaining the modal Tk grab.
            dialog.attributes("-toolwindow", True)
        else:
            dialog.transient(self.root)
        self.font_size_picker(dialog, "comment").pack(anchor="e", pady=(0, 5))
        label = tk.Label(dialog, text=self.tr("Enter で適用、Shift+Enter で改行。空欄で適用するとコメントを削除します。"),
                         bg=PANEL, fg=INK, font=FONT, wraplength=460, justify="left")
        label.pack(anchor="w")
        text = tk.Text(dialog, width=56, height=6, wrap="word", bg=BG, fg=INK,
                       insertbackground=INK, font=self.editor_fonts["comment"], padx=6, pady=6, undo=True)
        text.pack(fill="both", expand=True, pady=8)
        text.insert("1.0", note.text)
        text.edit_reset()
        controls = tk.Frame(dialog, bg=PANEL)
        controls.pack(anchor="e")

        def apply(_event=None):
            comment = text.get("1.0", "end-1c").strip()
            if comment != note.text:
                self.apply_highlight_comment(note, comment)
            dialog.destroy()
            return "break"

        self.button(controls, "キャンセル", dialog.destroy)
        self.button(controls, "適用", apply)
        self.bind_text_editor(text, apply, dialog=dialog)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        self.position_comment_dialog(dialog, note, anchor)
        dialog.deiconify()
        dialog.wait_visibility()
        dialog.grab_set()
        text.focus_force()
        if paste:
            text.mark_set("insert", "end-1c")
            text.event_generate("<<Paste>>")

    def position_comment_dialog(self, dialog, note, anchor):
        dialog.update_idletasks()
        canvas = self.canvas
        if anchor is None:
            x0, _, _, y1 = note.boxes[0]
            x, y = self.to_canvas(x0, y1)
            anchor = (canvas.winfo_rootx() + x - canvas.canvasx(0),
                      canvas.winfo_rooty() + y - canvas.canvasy(0))
        left, top = self.root.winfo_rootx(), self.root.winfo_rooty()
        parent_width, parent_height = self.root.winfo_width(), self.root.winfo_height()
        width = min(dialog.winfo_reqwidth(), parent_width)
        height = min(dialog.winfo_reqheight(), max(1, parent_height - 32))
        right, bottom = left + parent_width, top + parent_height
        outer_height = height + 32
        x, y = anchor
        x = max(left, min(x + 12, right - width))
        y = y + 12 if y + 12 + outer_height <= bottom else y - 12 - outer_height
        y = max(top, min(y, bottom - outer_height))
        dialog.geometry(f"{width}x{height}+{int(x)}+{int(y)}")

    def can_edit_comment(self, note=None):
        if note is None:
            note = self.selected_highlight
        return (self.mode == "コメント" and not self.exporting and self.document is not None
                and note is not None and note.page == self.index
                and bool(self.document.permissions & pdf.PDF_PERM_ANNOTATE))

    def delete_selected_highlight(self, _event):
        if not self.can_edit_comment():
            return
        note = self.selected_highlight
        deletion = HighlightDeletion(note.page, xref=note.xref, mark_index=note.mark_index)
        if note.xref is not None:
            try:
                self.rebuild_document_edits((*self.marks, deletion))
            except (ValueError, RuntimeError) as error:
                self.notify(messagebox.showerror, "ハイライトを削除できませんでした", str(error))
                return "break"
        self.marks.append(deletion)
        self.selected_highlight = None
        self.refresh_comments()
        if note.xref is None:
            self.paint_marks()
        else:
            self.render()
        self.update_controls()
        self.set_status(self.status, "ハイライトを削除しました · 保存すると PDF に反映します")
        return "break"

    def apply_highlight_comment(self, note, comment):
        if note.xref is None and note.mark_index is None:
            self.add_highlight(note.color, note.boxes, comment=comment)
        else:
            self.marks.append(HighlightComment(note.page, comment, xref=note.xref, mark_index=note.mark_index))
            self.selected_highlight = replace(note, text=comment)
        self.refresh_comments()
        self.select_highlight(self.selected_highlight)
        self.set_status(self.status, "コメントを更新しました · 保存すると PDF に反映します")

    def apply_highlight_color(self, color):
        if self.exporting or self.mode != "コメント":
            return
        self.choose_tool(color)
        if self.document is None or not self.document.permissions & pdf.PDF_PERM_ANNOTATE:
            return
        if self.text_selection and self.text_selection[0] == self.index:
            self.add_highlight(color, self.text_selection[2])
            return
        if not self.can_edit_comment() or self.selected_highlight.color == color:
            return
        note = self.selected_highlight
        change = HighlightColor(note.page, color, note.xref, note.mark_index)
        if note.xref is not None:
            try:
                self.rebuild_document_edits((*self.marks, change))
            except (ValueError, RuntimeError) as error:
                self.notify(messagebox.showerror, "ハイライトの色を変更できませんでした", str(error))
                return
        self.marks.append(change)
        self.selected_highlight = replace(note, color=color)
        self.refresh_comments()
        if note.xref is not None:
            self.render(reset=False)
        else:
            self.paint_marks()
        self.select_highlight(self.selected_highlight)
        self.set_status(self.status, "ハイライトの色を変更しました · 保存すると PDF に反映します")

    def paint_search(self):
        self.canvas.delete("search_hit")
        if self.search_index < 0 or not self.search_panel.winfo_ismapped():
            return
        number, bounds, _ = self.search_hits[self.search_index]
        if number in self.page_rasters:
            self.canvas.create_rectangle(
                *self.to_canvas(bounds.x0, bounds.y0, number), *self.to_canvas(bounds.x1, bounds.y1, number),
                outline="#1d4ed8", width=2, tags="search_hit",
            )

    def build_chat(self, parent):
        self.chat_panel = tk.Frame(parent, bg=PANEL, padx=10, pady=12)
        header = tk.Frame(self.chat_panel, bg=PANEL)
        header.pack(fill="x")
        title = tk.Label(header, bg=PANEL, fg=INK, font=("Yu Gothic UI", 11, "bold"))
        self.localized(title, "AI チャット").pack(side="left", padx=3)
        close = self.button(header, "×", self.toggle_chat)
        close.pack_configure(side="right")
        self.chat_picker = self.button(header, "実行ファイル…", self.choose_chat_executable)
        self.chat_picker.pack_configure(side="right")
        options = tk.Frame(self.chat_panel, bg=PANEL)
        options.pack(fill="x", pady=(6, 0))
        self.chat_service_choice = tk.StringVar(master=self.root, value=self.chat_service)
        self.chat_service_button = tk.Menubutton(
            options, text=f"{CHAT_SERVICES[self.chat_service]} ▾", font=FONT, fg=INK, bg=PANEL,
            activebackground=BORDER, activeforeground=INK, padx=10, pady=5,
        )
        self.chat_service_button.pack(side="left")
        self.font_size_picker(options, "chat").pack(side="right")
        self.chat_service_menu = tk.Menu(self.chat_service_button, tearoff=False)
        for service, label in CHAT_SERVICES.items():
            self.chat_service_menu.add_radiobutton(
                label=label, value=service, variable=self.chat_service_choice,
                command=lambda service=service: self.select_chat_service(service),
            )
        self.chat_service_button.configure(menu=self.chat_service_menu)
        composer = tk.Frame(self.chat_panel, bg=PANEL)
        composer.pack(side="bottom", fill="x")
        self.chat_panel.bind("<Configure>", self.resize_chat_status)
        chat_body = tk.Frame(self.chat_panel, bg=BG)
        chat_body.pack(fill="both", expand=True)
        self.transcript_frame = tk.Frame(chat_body, bg=BG)
        self.transcript_frame.pack(fill="both", expand=True)
        scrollbar = ttk.Scrollbar(self.transcript_frame, orient="vertical")
        scrollbar.pack(side="right", fill="y")
        self.transcript = tk.Text(self.transcript_frame, bg=BG, fg=INK, font=self.editor_fonts["chat"], width=31,
                                  height=4, padx=8, pady=8, wrap="word", relief="flat",
                                  state="disabled", yscrollcommand=scrollbar.set)
        self.transcript.pack(side="left", fill="both", expand=True)
        self.transcript.tag_configure("speaker", foreground=ACCENT, font=self.chat_speaker_font)
        self.transcript.tag_configure("repost", foreground=ACCENT, underline=True)
        self.transcript.tag_bind("repost", "<Button-1>", self.repost_click)
        self.transcript.tag_bind("repost", "<Enter>", lambda _event: self.transcript.configure(cursor="hand2"))
        self.transcript.tag_bind("repost", "<Leave>", lambda _event: self.transcript.configure(cursor="xterm"))
        scrollbar.configure(command=self.transcript.yview)
        self.chat_input = tk.Text(composer, bg=BG, fg=INK, insertbackground=INK,
                                  font=self.editor_fonts["chat"], width=31, height=4, padx=7, pady=5,
                                  wrap="word", relief="flat", undo=True)
        self.chat_input.pack(fill="x", pady=(8, 3))
        self.bind_text_editor(self.chat_input, self.chat_action)
        self.attach_pdf = {service: tk.BooleanVar(master=self.root, value=True) for service in CHAT_SERVICES}
        self.attach_button = tk.Checkbutton(
            composer,
            variable=self.attach_pdf[self.chat_service],
            bg=PANEL, fg=INK, activebackground=PANEL, activeforeground=INK, selectcolor=BG,
            font=FONT, anchor="w",
        )
        self.localized(self.attach_button, "PDF情報を添付").pack(fill="x")
        self.chat_status = tk.Label(composer, bg=PANEL, fg=MUTED, font=FONT,
                                    anchor="w", justify="left", wraplength=270)
        self.chat_status.pack(fill="x", pady=(3, 5))
        self.chat_actions = tk.Frame(composer, bg=PANEL)
        self.chat_actions.pack(fill="x", pady=(3, 0))
        self.chat_send = self.button(self.chat_actions, "送信", self.chat_action)
        self.chat_edit = self.button(self.chat_actions, "編集案を作る", lambda: self.send_chat(editing=True))
        self.chat_stop = self.button(self.chat_actions, "停止", self.stop_chat)
        self.set_chat_ready()

    def select_chat_service(self, name):
        if name == self.chat_service:
            return
        self.chat_service = name
        self.chat_service_choice.set(name)
        self.chat_service_button.configure(text=f"{CHAT_SERVICES[name]} ▾")
        self.refresh_transcript(follow_end=True)
        self.set_chat_ready()

    def refresh_transcript(self, *, follow_end=False):
        first, _ = self.transcript.yview()
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        self.transcript.configure(state="disabled")
        for index, entry in enumerate(self.chat_session.entries):
            if entry.service == self.chat_service:
                self.display_chat(index, entry.post)
        if not follow_end:
            self.transcript.yview_moveto(first)

    def set_chat_ready(self):
        service = self.chat_service
        is_codex = service == "Codex"
        executable = self.codex if is_codex else self.claude
        self.attach_button.configure(variable=self.attach_pdf[service])
        running = self.chat_cancel is not None
        self.chat_send.configure(state="normal" if executable and not running else "disabled")
        can_edit = self.mode == "編集" and executable and not running and not self.exporting and self.document is not None
        self.chat_edit.configure(state="normal" if can_edit else "disabled")
        self.chat_stop.configure(state="normal" if running else "disabled")
        if running:
            self.set_status(self.chat_status, "{service} の応答を待っています…", service=self.running_service)
        elif not executable:
            command = "codex login" if is_codex else "claude"
            self.set_status(self.chat_status,
                            "{service} が見つかりません。CLI の導入後に {command} でログインしてください。",
                            service=service, command=command)
        else:
            self.set_status(self.chat_status, "PDF情報は会話の最初に添付。Enter で送信、Shift+Enter で改行。")

    def toggle_chat(self):
        if self.chat_panel.winfo_manager():
            self.chat_panel.grid_remove()
            self.chat_divider.grid_remove()
            self.canvas.focus_set()
        else:
            self.claude = self.claude or locate_claude()
            self.codex = self.codex or locate_codex()
            self.set_chat_ready()
            self.chat_panel.grid(row=0, column=4, sticky="nsew")
            self.chat_divider.grid(row=0, column=3, sticky="ns")
            self.chat_input.focus_set()
        self.layout_panes()

    def resize_chat_status(self, event):
        self.chat_status.configure(wraplength=max(1, event.width - 20))

    def choose_chat_executable(self):
        service = self.chat_service
        is_codex = service == "Codex"
        filetypes = [(self.tr("すべてのファイル"), "*")] if sys.platform == "darwin" else (
            [("Codex", "codex.exe"), (self.tr("Windows 実行ファイル"), "*.exe")] if is_codex else
            [("Claude Code", ("claude", "claude.exe", "claude.cmd", "claude.bat")),
             (self.tr("すべてのファイル"), "*")]
        )
        name = filedialog.askopenfilename(
            parent=self.root, title=self.tr("{service} の実行ファイルを選ぶ", service=service),
            filetypes=filetypes,
        )
        if not name:
            return
        file = Path(name)
        valid = file.is_file() and os.access(file, os.X_OK) if sys.platform == "darwin" else (
            file.suffix.casefold() in ((".exe",) if is_codex else CLAUDE_SUFFIXES)
        )
        if not valid:
            self.set_status(self.chat_status, "{service} の実行ファイルを選んでください。", service=service)
            return
        if is_codex:
            self.codex = file.resolve()
        else:
            self.claude = file.resolve()
        self.set_chat_ready()

    def append_chat(self, session, service, speaker, contents, *,
                    editing=None, reposted=False, attached_page=None, attached_pdf=None, question=None):
        post = ChatPost(speaker, contents, editing, reposted, attached_page, attached_pdf)
        session.entries.append(ChatEntry(service, post, question))
        if session is self.chat_session and service == self.chat_service:
            self.display_chat(len(session.entries) - 1, post)
        self.persist_chat(session)

    def persist_chat(self, session, *, destination=None, closing=False, preserve_threads=False):
        try:
            save_chat_session(session, destination=destination, preserve_threads=preserve_threads)
        except (OSError, sqlite3.Error):
            if destination is not None and destination != session.key:
                session.key = destination
                session.saved_count = 0
            if closing:
                self.notify(messagebox.showwarning, "AI チャット", "対話履歴を保存できませんでした。")
            else:
                self.set_status(self.status, "対話履歴を保存できませんでした。")

    def restore_chat(self, key, *, redacted=False):
        if not redacted and self.chat_session.key == key:
            return
        if redacted:
            self.chat_session = ChatSession(key)
        elif self.running_chat_session is not None and self.running_chat_session.key == key:
            self.chat_session = self.running_chat_session
        else:
            try:
                self.chat_session = load_chat_session(key)
            except (OSError, sqlite3.Error, TypeError, ValueError):
                self.chat_session = ChatSession(key)
                self.notify(messagebox.showwarning, "AI チャット", "対話履歴を読み込めませんでした。")
        self.refresh_transcript(follow_end=True)

    def display_chat(self, index, post):
        self.transcript.configure(state="normal")
        caption = [self.tr(post.speaker)]
        if post.reposted:
            caption.append(self.tr("再送"))
        if post.attached_page is not None:
            caption.append(self.tr("{page} ページを添付", page=post.attached_page))
        if post.attached_pdf is not None:
            caption.append(self.tr({
                "complete": "PDF情報を添付済み",
                "partial": "PDF情報を一部添付",
                "metadata": "PDFのファイル名とページ数を添付",
                "continued": "前回のPDF情報を使用",
            }[post.attached_pdf]))
        self.transcript.insert("end", " · ".join(caption) + "\n", "speaker")
        self.transcript.insert("end", post.text + "\n")
        if post.editing is not None:
            self.transcript.insert("end", self.tr("編集して再送"), ("repost", f"repost:{index}"))
            self.transcript.insert("end", "\n")
        self.transcript.insert("end", "\n")
        self.transcript.configure(state="disabled")
        self.transcript.see("end")

    def repost_click(self, event):
        tags = self.transcript.tag_names(f"@{event.x},{event.y}")
        for tag in tags:
            if tag.startswith("repost:"):
                index = int(tag.partition(":")[2])
                self.edit_chat_post(self.chat_session.entries[index].post)
                return "break"

    def edit_chat_post(self, post):
        if post.editing is None:
            return
        if post.editing and self.mode != "編集":
            self.set_status(self.chat_status, "PDFの編集案を再送するには、編集モードに切り替えてください。")
            return
        if self.chat_cancel is not None:
            self.set_status(self.chat_status, "応答が完了してから再送してください。")
            return
        dialog = tk.Toplevel(self.root, padx=12, pady=12, bg=PANEL)
        dialog.title(f"{self.chat_service} · {self.tr('投稿を編集して再送')}")
        dialog.transient(self.root)
        body = tk.Frame(dialog, bg=PANEL)
        body.pack(fill="both", expand=True)
        scrollbar = ttk.Scrollbar(body, orient="vertical")
        scrollbar.pack(side="right", fill="y")
        contents = tk.Text(body, width=60, height=10, wrap="word", undo=True, bg=BG, fg=INK,
                           insertbackground=INK, font=self.editor_fonts["chat"], padx=8, pady=8,
                           yscrollcommand=scrollbar.set)
        contents.pack(side="left", fill="both", expand=True)
        contents.insert("1.0", post.text)
        contents.edit_reset()
        scrollbar.configure(command=contents.yview)
        self.font_size_picker(dialog, "chat").pack(anchor="e", pady=(6, 0))
        attach = tk.BooleanVar(master=dialog, value=self.attach_pdf[self.chat_service].get())
        label = "表示ページの編集情報を添付" if post.editing else "PDF情報を添付"
        tk.Checkbutton(dialog, text=self.tr(label), variable=attach,
                       bg=PANEL, fg=INK, activebackground=PANEL, activeforeground=INK,
                       selectcolor=BG, font=FONT).pack(anchor="w", pady=(6, 0))
        status = tk.Label(dialog, text="", bg=PANEL, fg=MUTED, font=FONT,
                          anchor="w", justify="left", wraplength=500)
        status.pack(fill="x")
        controls = tk.Frame(dialog, bg=PANEL)
        controls.pack(anchor="e")

        def resend(_event=None):
            question = contents.get("1.0", "end-1c").strip()
            if not question:
                status.configure(text=self.tr("再送するテキストを入力してください。"))
            elif self.send_chat(question=question, attach=attach.get(), editing=post.editing, reposted=True):
                dialog.destroy()
            else:
                status.configure(text=self.chat_status.cget("text"))
            return "break"

        self.button(controls, "キャンセル", dialog.destroy)
        self.button(controls, "編集案を再送" if post.editing else "再送", resend)
        self.bind_text_editor(contents, resend)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.wait_visibility()
        dialog.grab_set()
        contents.focus_set()

    def bind_text_editor(self, widget, submit, *, dialog=None):
        def edit_event(sequence):
            widget.event_generate(sequence)
            return "break"

        def select_all(_event):
            widget.tag_add("sel", "1.0", "end-1c")
            return "break"

        def newline(_event):
            if widget.tag_ranges("sel"):
                widget.delete("sel.first", "sel.last")
            widget.insert("insert", "\n")
            widget.see("insert")
            return "break"

        modifiers = ("Control", "Command") if sys.platform == "darwin" else ("Control",)
        for modifier in modifiers:
            for key, sequence in (("x", "<<Cut>>"), ("c", "<<Copy>>"), ("v", "<<Paste>>"),
                                  ("z", "<<Undo>>"), ("y", "<<Redo>>"), ("Shift-Z", "<<Redo>>")):
                shortcut = f"<{modifier}-{key}>"
                action = lambda _event, sequence=sequence: edit_event(sequence)
                widget.bind(shortcut, action)
                if dialog is not None:
                    dialog.bind(shortcut, action)
            widget.bind(f"<{modifier}-a>", select_all)
        for key in ("Return", "KP_Enter"):
            widget.bind(f"<{key}>", submit)
            widget.bind(f"<Control-{key}>", submit)
            widget.bind(f"<Shift-{key}>", newline)

    def chat_action(self, _event=None):
        self.send_chat()
        return "break"

    def prepare_chat(self, question, include_pdf):
        question = question.strip()
        if not question:
            return None
        if len(question) > 12_000:
            self.set_status(self.chat_status, "質問は12,000文字以内にしてください。")
            return None
        context = None
        if include_pdf:
            try:
                context = document_info_for_chat(self.document, self.path.name, self.index, self.marks)
            except (ValueError, RuntimeError):
                self.set_status(self.chat_status, "PDF情報を読み取れませんでした。")
                return None
        return question, context

    def send_chat(self, *, editing=False, question=None, attach=None, reposted=False):
        service = self.chat_service
        executable, ask = (self.codex, ask_codex) if service == "Codex" else (self.claude, ask_claude)
        if self.chat_cancel is not None or not executable:
            self.set_chat_ready()
            return False
        from_draft = question is None
        if from_draft:
            question = self.chat_input.get("1.0", "end-1c")
        if attach is None:
            attach = self.attach_pdf[service].get()
        session = self.chat_session
        thread = None
        revision_marks = ()
        include_pdf = attach and self.document is not None and not editing
        if include_pdf and session.key is not None:
            revision_marks = tuple(mark for mark in self.marks if mark.tool in ("編集", "墨消し"))
            revision = sha256(repr(revision_marks).encode("utf-8")).hexdigest()
            try:
                session_id = pdf_thread(session.key, service, revision)
            except (OSError, sqlite3.Error):
                self.set_status(self.chat_status, "AIセッションの履歴を読み込めませんでした。")
                return False
            thread = (session.key, revision, session_id)
            include_pdf = session_id is None
        request = self.prepare_chat(question, include_pdf)
        if request is None:
            return False
        question, context = request
        proposal = None
        model_question = question
        if editing:
            if self.mode != "編集":
                self.set_status(self.chat_status, "編集案を作るには、編集モードに切り替えてください。")
                return False
            if self.document is None or self.exporting:
                self.set_status(self.chat_status, "編集するPDFを開いてください。")
                return False
            if not self.document.permissions & pdf.PDF_PERM_MODIFY:
                self.set_status(self.chat_status, "この PDF には編集の権限制限があります。")
                return False
            if not attach:
                self.set_status(self.chat_status, "編集案を作るには添付をオンにしてください。")
                return False
            proposal = self.prepare_edit_proposal()
            if proposal is None:
                return False
            context = {"page": proposal[2] + 1, "edit_request": True, "editable_lines": [
                {"line": number, "text": line[0]} for number, line in enumerate(proposal[3], start=1)
            ]}
            if not proposal[3]:
                context["linkable_text"] = page_text_for_chat(self.document[self.index], self.marks)[:12_000]
            model_question = proposal_request(question)
        attached_page = context["page"] if editing else None
        attached_pdf = "continued" if thread and thread[2] else None
        if context is not None and not editing:
            attached_pdf = "partial" if context["truncated"] else "complete" if context["pages"] else "metadata"
        self.append_chat(session, service, "あなた", question, editing=editing, reposted=reposted,
                         attached_page=attached_page, attached_pdf=attached_pdf)
        if from_draft:
            self.chat_input.delete("1.0", "end")
            self.chat_input.edit_reset()
        history = [] if attached_pdf == "continued" or any(
            mark.tool == "墨消し" for mark in revision_marks
        ) else session.recent_history(service)
        session_options = {}
        if thread:
            session_options = {
                "session_dir": settings_path().with_name("chat-workspace"),
                "session_id": thread[2],
                "current_page": self.index + 1,
            }
        self.chat_cancel = Event()
        self.running_service = service
        self.running_chat_session = session
        self.set_chat_ready()
        future = self.chat_executor.submit(ask, executable, model_question, history, context,
                                           self.chat_cancel, **session_options)
        self.root.after(100, self.finish_chat, future, session, service, question, proposal, thread)
        return True

    def prepare_edit_proposal(self):
        page = self.document[self.index]
        if list(page.annots(types=(pdf.PDF_ANNOT_REDACT,))):
            self.set_status(self.chat_status, "既存の墨消し注釈が付いたページでは本文を編集できません。")
            return None
        selected = []
        length = 0
        for line in editable_lines(page, self.marks):
            length += len(line[0]) + 32
            if length > 12_000:
                break
            selected.append(line)
        if not selected and not page_text_for_chat(page, self.marks).strip():
            self.set_status(self.chat_status, "このページには編集できる行がありません。")
            return None
        return self.document, tuple(self.marks), self.index, selected

    def stop_chat(self):
        if self.chat_cancel is not None:
            self.chat_cancel.set()

    def finish_chat(self, future, session, service, question, proposal, thread):
        if not future.done():
            self.root.after(100, self.finish_chat, future, session, service, question, proposal, thread)
            return
        self.chat_cancel = None
        self.running_service = None
        self.running_chat_session = None
        self.set_chat_ready()
        try:
            result = future.result()
        except ChatSessionUnavailable:
            try:
                forget_pdf_thread(thread[0], service, thread[2])
            except (OSError, sqlite3.Error):
                message = "AIセッションの履歴を保存できませんでした。"
            else:
                message = "AIセッションが見つかりません。再送するとPDF情報を添付し直します。"
            self.append_chat(session, service, "接続エラー", self.tr(message))
        except (OSError, RuntimeError) as error:
            self.append_chat(session, service, "接続エラー", self.tr(str(error)))
        else:
            if result is None:
                if self.chat_session is session and self.chat_service == service:
                    self.set_status(self.chat_status, "応答を停止しました。")
                return
            answer, session_id = result
            if thread and session_id and session_id != thread[2]:
                try:
                    save_pdf_thread(thread[0], service, thread[1], session_id)
                except (OSError, sqlite3.Error):
                    if self.chat_session is session and self.chat_service == service:
                        self.set_status(self.chat_status, "AIセッションの履歴を保存できませんでした。")
            elif thread and not session_id and self.chat_session is session and self.chat_service == service:
                self.set_status(self.chat_status, "AIセッションの履歴を保存できませんでした。")
            if proposal is not None:
                answer = self.review_edit_proposal(service, answer, proposal)
            self.append_chat(session, service, service, answer, question=question)

    def review_edit_proposal(self, service, answer, proposal):
        if self.mode != "編集":
            return self.tr("編集モードを離れたため、編集案の適用を取り消しました。")
        document, marks, page, lines = proposal
        if self.document is not document or tuple(self.marks) != marks or self.exporting:
            return self.tr("文書が変わったため編集案を反映できません。対象ページから作成し直してください。")
        try:
            edits, preview, reason = parse_proposal(
                answer, page, lines, page=document[page], marks=marks, language=self.language,
            )
            if not edits:
                return reason or self.tr("このページに適用できる編集案はありません。")
            if not self.confirm_edit_proposal(service, page, preview):
                return self.tr("編集案の適用をキャンセルしました。")
            batch = TextEditBatch(page, tuple(edits))
            self.rebuild_document_edits((*self.marks, batch))
        except (ValueError, RuntimeError) as error:
            return self.tr(str(error))
        self.marks.append(batch)
        self.index = page
        self.after_text_edit()
        message = ("{page} ページに {count} 件の変更を適用しました。" if any(isinstance(edit, LinkEdit) for edit in edits)
                   else "{page} ページの {count} 行に編集案を反映しました。")
        summary = self.tr(message, page=page + 1, count=len(edits))
        return f"{summary}\n\n{preview}"

    def confirm_edit_proposal(self, service, page, preview):
        dialog = tk.Toplevel(self.root)
        dialog.title(self.tr("{service} の編集案 · {page} ページ", service=service, page=page + 1))
        dialog.transient(self.root)
        dialog.configure(bg=PANEL, padx=12, pady=12)
        tk.Label(dialog, text=self.tr("変更前後を確認してください。適用後は保存するまで元のファイルに反映されません。"),
                 bg=PANEL, fg=INK, font=FONT, wraplength=560, justify="left").pack(anchor="w")
        body = tk.Frame(dialog, bg=PANEL)
        body.pack(fill="both", expand=True, pady=8)
        scrollbar = ttk.Scrollbar(body, orient="vertical")
        scrollbar.pack(side="right", fill="y")
        text = tk.Text(body, width=66, height=16, wrap="word", bg=BG, fg=INK, font=FONT,
                       padx=8, pady=8, yscrollcommand=scrollbar.set)
        text.insert("1.0", preview)
        text.configure(state="disabled")
        text.pack(side="left", fill="both", expand=True)
        scrollbar.configure(command=text.yview)
        controls = tk.Frame(dialog, bg=PANEL)
        controls.pack(anchor="e")
        result = tk.BooleanVar(master=dialog, value=False)

        def apply():
            result.set(True)
            dialog.destroy()

        self.button(controls, "適用", apply)
        cancel = self.button(controls, "キャンセル", dialog.destroy)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.wait_visibility()
        dialog.grab_set()
        cancel.focus_set()
        self.root.wait_window(dialog)
        return result.get()

    def dirty(self):
        return bool(self.marks)

    def update_controls(self):
        ready = self.document is not None and not self.exporting
        can_edit = ready and self.mode == "編集"
        self.open_button.configure(state="disabled" if self.exporting else "normal")
        self.save_button.configure(state="normal" if ready and self.marks else "disabled")
        self.save_as_button.configure(state="normal" if ready else "disabled")
        self.search_button.configure(state="normal" if ready else "disabled")
        self.print_button.configure(state="normal" if ready else "disabled")
        executable = self.codex if self.chat_service == "Codex" else self.claude
        self.chat_edit.configure(state="normal" if can_edit and executable and not self.chat_cancel else "disabled")
        can_copy = ready and self.text_selection and self.text_selection[0] == self.index
        can_copy_highlight = ready and self.selected_highlight and self.selected_highlight.page == self.index
        self.copy_button.configure(state="normal" if can_copy or can_copy_highlight else "disabled")
        self.replace_button.configure(state="normal" if can_copy and can_edit else "disabled")
        self.edit_comment_button.configure(state="normal" if self.can_edit_comment() else "disabled")
        self.comments_button.configure(state="normal" if ready else "disabled")
        self.undo_button.configure(state="normal" if ready and self.marks else "disabled")
        for button in (self.page_entry, self.minus_button, self.plus_button,
                       self.fit_button, self.fit_page_button):
            button.configure(state="normal" if ready else "disabled")
        for name, button in self.tool_buttons.items():
            button.configure(state="normal" if ready or name == "移動" else "disabled")
        self.page_number.set(str(self.index + 1) if self.document else "–")
        self.page_total.configure(text=f"/ {self.document.page_count}" if self.document else "/ –")
        if self.path:
            name = self.path.name
            self.filename.configure(text=("● " if self.dirty() else "") + (
                name if len(name) <= 43 else name[:29] + "…" + name[-12:]
            ))
        else:
            self.filename.configure(text="")

    def set_mode(self, mode):
        if self.exporting:
            return
        self.mode = mode
        if mode != "コメント":
            self.hide_comments()
            self.selected_highlight = None
            self.paint_comment_selection()
        for name, button in self.mode_buttons.items():
            button.configure(bg="#334967" if name == mode else PANEL)
        self.comment_tools.pack_forget()
        self.edit_tools.pack_forget()
        self.chat_edit.pack_forget()
        self.change_tools.pack(fill="x", pady=(4, 0))
        tools = self.edit_tools if mode == "編集" else self.comment_tools
        tools.pack(side="left", before=self.undo_button)
        if mode == "編集":
            self.chat_edit.pack(side="left", padx=2, before=self.chat_stop)
        self.choose_tool("テキスト選択" if mode == "編集" else "移動")
        if mode == "コメント" and self.document is not None:
            self.set_status(self.status, "ハイライトの色か墨消しを選び、範囲をドラッグ")
        self.canvas.focus_set()
        self.update_controls()

    def choose_tool(self, name):
        if name == "編集" and self.mode != "編集":
            return
        if (name in HIGHLIGHTS or name == "墨消し") and self.mode != "コメント":
            return
        self.cancel_drag()
        self.tool = name
        for key, button in self.tool_buttons.items():
            button.configure(bg="#334967" if key == name else PANEL)
        cursor = {"移動": "fleur", "編集": "xterm", "テキスト選択": "xterm"}.get(name, "crosshair")
        if name in HIGHLIGHTS:
            cursor = "xterm"
        self.canvas.configure(cursor=cursor)
        if self.exporting:
            return
        if name == "移動":
            hint = "ドラッグで移動" if self.document else "Ctrl+O で PDF を開く"
        elif name == "墨消し":
            hint = "墨消ししたい範囲をドラッグ"
        elif name == "テキスト選択":
            hint = ("変更する文字をドラッグし、「選択した文字を変更」を押す"
                    if self.mode == "編集" else "文字をドラッグして選択し、Ctrl+C でコピー")
        elif name == "編集":
            hint = "編集する本文の行をダブルクリック"
        else:
            self.set_status(self.status, "文字の上からドラッグして{color}でハイライト", labels={"color": name})
            return
        self.set_status(self.status, hint)

    def confirm_discard(self):
        return not self.dirty() or self.notify(
            messagebox.askyesno, "未保存の変更", "保存していない変更を破棄しますか？",
        )

    def pick_file(self):
        if self.exporting:
            return
        name = filedialog.askopenfilename(
            parent=self.root, title=self.tr("PDF を開く"), filetypes=[("PDF", "*.pdf")],
        )
        if name:
            self.load(Path(name))

    def open_macos_document(self, *paths):
        if paths:
            self.root.after_idle(self.load, Path(paths[0]))

    def open_dropped_files(self, event):
        if self.exporting:
            return REFUSE_DROP
        try:
            paths = self.root.tk.splitlist(event.data)
        except tk.TclError:
            return REFUSE_DROP
        if len(paths) != 1 or Path(paths[0]).suffix.casefold() != ".pdf":
            self.set_status(self.status, "PDF ファイルを1件ずつドロップしてください。")
            return REFUSE_DROP
        return COPY if self.load(Path(paths[0])) else REFUSE_DROP

    def load(self, path):
        if self.exporting or not self.confirm_discard():
            return False
        password = None
        try:
            path = path.resolve(strict=True)
            with path.open("rb") as stream:
                data = stream.read()
                signature = file_signature(os.fstat(stream.fileno()))
            while True:
                try:
                    document = open_document(data, password)
                    break
                except PermissionError as error:
                    password = simpledialog.askstring(
                        self.tr("暗号化された PDF"), self.tr(str(error)), show="*", parent=self.root,
                    )
                    if password is None:
                        return False
        except (OSError, ValueError, RuntimeError) as error:
            self.notify(messagebox.showerror, "PDF を開けませんでした", str(error))
            return False
        if self.document is not None:
            self.document.close()
        self.document, self.data, self.password, self.path = document, data, password, path
        self.signature = signature
        self.restore_chat(document_key(path, data))
        self.index = 0
        self.marks = []
        self.selected_highlight = None
        self.refresh_comments()
        self.text_selection = None
        self.zoom = None
        self.fit_page_mode = False
        self.query.set("")
        self.search_input_undo.clear()
        self.search_phrase = ""
        self.refresh_search()
        self.choose_tool("テキスト選択" if self.mode == "編集" else "移動")
        self.canvas.focus_set()
        self.update_controls()
        self.render(reset=True)
        return True

    def on_resize(self, _event):
        if self.resize_job is not None:
            self.root.after_cancel(self.resize_job)
        self.resize_job = self.root.after(100, lambda: self.render(focus_search=True))

    def render(self, *, reset=False, focus_search=False):
        if self.resize_job is not None:
            self.root.after_cancel(self.resize_job)
            self.resize_job = None
        self.cancel_drag()
        offset = None
        if not reset and self.index < len(self.page_layout):
            previous = self.page_layout[self.index]
            offset = (self.canvas.canvasy(0) - previous.y) / previous.scale
        self.canvas.delete("all")
        self.page_rasters.clear()
        width = max(self.canvas.winfo_width(), 1)
        height = max(self.canvas.winfo_height(), 1)
        if self.document is None:
            self.page_layout.clear()
            self.page_tops.clear()
            self.image_size = None
            self.canvas.configure(scrollregion=(0, 0, width, height))
            center = width / 2
            self.canvas.create_text(center, height / 2 - 28, text=self.tr("PDF を開く"), fill=INK,
                                    font=("Yu Gothic UI", 26, "bold"))
            self.canvas.create_text(center, height / 2 + 20,
                                    text=self.tr("PDF をここにドロップするか、「開く」を選んでください。"),
                                    fill=MUTED, font=("Yu Gothic UI", 11))
            return
        if self.geometry_document is not self.document:
            self.page_sizes = tuple((page.rect.width, page.rect.height) for page in self.document)
            self.geometry_document = self.document
        y = PAGE_MARGIN
        self.page_layout = []
        for page_width, page_height in self.page_sizes:
            fit = (width - 68) / page_width
            if self.fit_page_mode:
                fit = min(fit, (height - 48) / page_height)
            scale = min(self.zoom or max(0.1, fit), 5600 / max(page_width, page_height),
                        math.sqrt(14_000_000 / (page_width * page_height)))
            pixels_w, pixels_h = math.ceil(page_width * scale), math.ceil(page_height * scale)
            self.page_layout.append(PageLayout(max(PAGE_MARGIN, (width - pixels_w) / 2),
                                               y, pixels_w, pixels_h, scale))
            y += pixels_h + PAGE_GAP
        self.page_tops = [page.y for page in self.page_layout]
        region_width = max(width, max(page.width for page in self.page_layout) + 2 * PAGE_MARGIN)
        region_height = max(height, y - PAGE_GAP + PAGE_MARGIN)
        self.region_size = region_width, region_height
        self.canvas.configure(scrollregion=(0, 0, *self.region_size))
        self.activate_page(self.index)
        if reset:
            self.canvas.xview_moveto(0)
        self.scroll_to_page(self.index, offset)
        if focus_search:
            self.center_match()

    def activate_page(self, number):
        self.index = number
        page = self.page_layout[number]
        self.image_size = page.width, page.height
        self.render_scale = page.scale
        self.origin = page.x, page.y
        self.scale_label.configure(text=f"{page.scale:.0%}")
        self.update_controls()

    def scroll_to_page(self, number, offset=None):
        page = self.page_layout[number]
        top = page.y - PAGE_MARGIN if offset is None else page.y + offset * page.scale
        self.canvas.yview_moveto(top / self.region_size[1])
        self.render_visible_pages()

    def render_visible_pages(self):
        if not self.page_layout:
            return
        top = self.canvas.canvasy(0)
        bottom = top + self.canvas.winfo_height()
        first = max(0, bisect_right(self.page_tops, top) - 1)
        last = max(first, bisect_right(self.page_tops, bottom) - 1)
        visible = range(first, last + 1)
        changed = False
        for number in tuple(self.page_rasters):
            if number not in visible:
                self.canvas.delete(f"page:{number}")
                del self.page_rasters[number]
                changed = True
        for number in visible:
            if number not in self.page_rasters:
                self.render_page(number)
                changed = True
        if changed:
            self.paint_marks()

    def render_page(self, number):
        layout = self.page_layout[number]
        x, y, width, height, scale = layout.x, layout.y, layout.width, layout.height, layout.scale
        tag = f"page:{number}"
        try:
            pix = self.document[number].get_pixmap(matrix=pdf.Matrix(scale, scale), colorspace=pdf.csRGB)
            base = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        except (RuntimeError, tk.TclError) as error:
            item = self.canvas.create_text(x + width / 2, y + height / 2, fill=INK, tags=tag,
                                           text=self.tr(str(error)), font=FONT)
            self.page_rasters[number] = item, None, None
            return
        self.canvas.create_rectangle(x + 5, y + 6, x + width + 5, y + height + 6,
                                     fill="#0a0f1a", outline="", tags=tag)
        item = self.canvas.create_image(x, y, anchor="nw", tags=tag)
        self.page_rasters[number] = item, base, None

    def to_canvas(self, x, y, number=None):
        page = self.page_layout[self.index if number is None else number]
        return page.x + x * page.scale, page.y + y * page.scale

    def activate_page_at(self, event):
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        number = bisect_right(self.page_tops, y) - 1
        if number < 0:
            return False
        page = self.page_layout[number]
        if not (page.x <= x < page.x + page.width and y < page.y + page.height):
            return False
        if number != self.index:
            self.activate_page(number)
        return True

    def point_at(self, event, *, clamp=False):
        x = (self.canvas.canvasx(event.x) - self.origin[0]) / self.render_scale
        y = (self.canvas.canvasy(event.y) - self.origin[1]) / self.render_scale
        bounds = self.document[self.index].rect
        if clamp:
            return max(0, min(bounds.width, x)), max(0, min(bounds.height, y))
        return (x, y) if 0 <= x <= bounds.width and 0 <= y <= bounds.height else None

    def paint_marks(self):
        self.canvas.delete("mark")
        pages = group_marks(self.marks)
        for number, (item, base, _) in self.page_rasters.items():
            if base is None:
                continue
            marks = pages.get(number, ())
            colors = [mark for mark in marks if mark.tool in HIGHLIGHTS]
            if self.text_selection and self.text_selection[0] == number:
                colors.append(Mark(number, "青", self.text_selection[2]))
            scale = self.page_layout[number].scale
            image = ImageTk.PhotoImage(preview_highlights(base, colors, scale), master=self.root)
            self.canvas.itemconfigure(item, image=image)
            self.page_rasters[number] = item, base, image
            for mark in marks:
                if mark.tool == "墨消し":
                    for x0, y0, x1, y1 in mark.boxes:
                        self.canvas.create_rectangle(
                            *self.to_canvas(x0, y0, number), *self.to_canvas(x1, y1, number),
                            fill="#080a0e", outline="#fb923c", dash=(4, 3), tags="mark",
                        )
        self.paint_search()
        self.paint_comment_selection()

    def start_drag(self, event):
        if self.exporting or self.image_size is None:
            return
        self.canvas.focus_set()
        self.pointer_start = event.x, event.y
        self.pointer_moved = False
        over_page = self.activate_page_at(event)
        if not over_page and self.tool != "移動":
            self.cancel_drag()
            return
        if self.tool == "移動":
            self.canvas.scan_mark(event.x, event.y)
            self.drag = "pan"
        elif self.tool != "編集":
            self.drag = self.point_at(event)
            if self.drag is not None and (self.tool == "テキスト選択" or self.tool in HIGHLIGHTS):
                self.drag_text_lines = selection_lines(self.document[self.index])
                if self.text_selection is not None:
                    self.text_selection = None
                    self.paint_marks()
                    self.update_controls()

    def double_click_page(self, event):
        if self.exporting or not self.activate_page_at(event):
            return
        if self.tool in ("移動", "テキスト選択") and self.link_at_event(event):
            self.cancel_drag()
            return "break"
        if self.mode == "編集":
            return self.edit_text(event)
        point = self.point_at(event)
        self.cancel_drag()
        if point is None:
            return "break"
        existing = self.highlight_at(point)
        can_annotate = bool(self.document.permissions & pdf.PDF_PERM_ANNOTATE)
        if existing and can_annotate:
            self.select_highlight(existing)
            self.edit_highlight_comment(anchor=(event.x_root, event.y_root))
            return "break"
        if self.tool == "移動":
            if text_near_point(self.document[self.index], point, self.marks, 6 / self.render_scale):
                self.choose_tool("テキスト選択")
            return "break"
        if not can_annotate:
            return "break"
        boxes = word_highlight_at(self.document[self.index], point, self.marks)
        if boxes:
            self.add_highlight(self.tool if self.tool in HIGHLIGHTS else "黄", boxes)
        return "break"

    def edit_text(self, event):
        if self.mode != "編集" or self.tool != "編集" or self.exporting or self.image_size is None:
            return
        if not self.document.permissions & pdf.PDF_PERM_MODIFY:
            self.notify(messagebox.showerror, "編集できません", "この PDF には編集の権限制限があります。")
            return "break"
        point = self.point_at(event)
        if point is None:
            return "break"
        self.cancel_drag()
        try:
            line = text_line_at(self.document[self.index], point, self.marks)
            if line is None:
                self.set_status(self.status, "この場所に編集できる文字がありません。")
                return "break"
            self.prompt_text_replacement(line, 0, len(line[0]))
        except (ValueError, RuntimeError) as error:
            self.notify(messagebox.showerror, "編集できません", str(error))
        return "break"

    def edit_selection(self):
        if (self.mode != "編集" or self.exporting or self.text_selection is None
                or self.text_selection[0] != self.index):
            return
        if not self.document.permissions & pdf.PDF_PERM_MODIFY:
            self.notify(messagebox.showerror, "編集できません", "この PDF には編集の権限制限があります。")
            return
        try:
            start, end = self.text_selection[3]
            line, left, right = selected_text_line(self.document[self.index], start, end, self.marks)
            self.prompt_text_replacement(line, left, right)
        except (ValueError, RuntimeError) as error:
            self.notify(messagebox.showerror, "編集できません", str(error))

    def prompt_text_replacement(self, line, left, right):
        original = line[0]
        selected = original[left:right]
        replacement = simpledialog.askstring(
            self.tr("PDF 本文を編集"), self.tr("置き換え後のテキスト"), initialvalue=selected, parent=self.root,
        )
        if replacement is None or replacement == selected:
            return
        edit = make_text_edit(self.index, line, original[:left] + replacement + original[right:])
        self.rebuild_document_edits((*self.marks, edit))
        self.marks.append(edit)
        self.after_text_edit()
        self.set_status(self.status, "文字を変更しました · 保存すると PDF に反映します")

    def rebuild_document_edits(self, marks):
        edited = open_document(self.data, self.password)
        try:
            apply_document_edits(edited, marks)
        except Exception:
            edited.close()
            raise
        self.document.close()
        self.document = edited

    def after_text_edit(self):
        self.text_selection = None
        self.refresh_search()
        self.render()
        self.update_controls()

    def move_drag(self, event):
        if self.pointer_start is not None and math.dist(self.pointer_start, (event.x, event.y)) >= 3:
            self.pointer_moved = True
        if self.drag is None:
            return
        if self.drag == "pan":
            self.canvas.scan_dragto(event.x, event.y, gain=1)
            return
        x, y = self.point_at(event, clamp=True)
        self.canvas.delete("drag")
        if self.drag_text_lines is not None:
            if math.dist(self.drag, (x, y)) * self.render_scale < 3:
                return
            text, boxes = select_page_text(self.document[self.index], self.drag, (x, y), self.marks,
                                           text_start_only=True, lines=self.drag_text_lines)
            if text:
                color = HIGHLIGHTS[self.tool][0] if self.tool in HIGHLIGHTS else ACCENT
                for x0, y0, x1, y1 in boxes:
                    self.canvas.create_rectangle(*self.to_canvas(x0, y0), *self.to_canvas(x1, y1),
                                                 fill=color, outline="", stipple="gray25", tags="drag")
            return
        coordinates = (*self.to_canvas(*self.drag), *self.to_canvas(x, y))
        self.canvas.create_rectangle(*coordinates, outline=ACCENT, dash=(3, 2), width=2, tags="drag")

    def cancel_drag(self):
        self.drag = None
        self.drag_text_lines = None
        self.pointer_start = None
        self.canvas.delete("drag")

    def end_drag(self, event):
        start = self.drag
        lines = self.drag_text_lines
        pointer_start = self.pointer_start
        self.cancel_drag()
        if (pointer_start is not None and self.mode == "コメント"
                and math.dist(pointer_start, (event.x, event.y)) < 3):
            if self.tool == "テキスト選択":
                self.text_selection = None
                self.paint_marks()
            self.select_highlight_at(self.point_at(event))
            return
        if not isinstance(start, tuple):
            return
        end = self.point_at(event, clamp=True)
        if lines is not None:
            text, boxes = "", ()
            moved = math.dist(start, end) * self.render_scale >= 3
            if moved:
                text, boxes = select_page_text(self.document[self.index], start, end, self.marks,
                                               text_start_only=True, lines=lines)
            if self.tool in HIGHLIGHTS:
                if text:
                    self.add_highlight(self.tool, boxes)
                return
            self.text_selection = None
            if moved:
                if text:
                    self.text_selection = self.index, text, boxes, (start, end)
                    suffix = "「選択した文字を変更」で置換" if self.mode == "編集" else "Ctrl+C でコピー"
                    self.set_status(self.status, "{count:,} 文字を選択 · {action}",
                                    count=len(text), labels={"action": suffix})
                else:
                    self.set_status(self.status, "選択範囲にコピーできる文字がありません。")
            self.paint_marks()
            self.update_controls()
            return
        if self.mode != "コメント" or self.tool != "墨消し":
            return
        selection = pdf.Rect(*start, *end).normalize()
        if min(selection.width, selection.height) * self.render_scale < 3:
            return
        self.marks.append(Mark(self.index, self.tool, (tuple(selection),)))
        if self.text_selection and self.text_selection[0] == self.index:
            self.text_selection = None
        if self.search_phrase:
            self.refresh_search()
        self.paint_marks()
        self.update_controls()

    def add_highlight(self, color, boxes, *, comment=""):
        self.text_selection = None
        self.marks.append(Mark(self.index, color, boxes, comment))
        self.select_highlight(HighlightNote(self.index, boxes, comment, mark_index=len(self.marks) - 1, color=color))
        self.set_status(self.status, "ハイライトを追加しました · 右クリックで操作を選択")
        self.paint_marks()

    def copy_selection(self, _event=None):
        if self.exporting or self.document is None:
            return "break"
        if self.text_selection and self.text_selection[0] == self.index:
            text = self.text_selection[1]
        elif self.selected_highlight and self.selected_highlight.page == self.index:
            text = text_in_highlight(self.document[self.index], self.selected_highlight.boxes, self.marks)
        else:
            text = ""
        if text:
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(text)
            except tk.TclError:
                self.set_status(self.status, "クリップボードにコピーできませんでした。")
            else:
                self.set_status(self.status, "コピーしました · チャット欄に Ctrl+V で貼り付け")
        return "break"

    def undo(self):
        if not self.marks or self.exporting:
            return
        mark = self.marks[-1]
        rebuild_annotation = isinstance(mark, (HighlightColor, HighlightDeletion)) and mark.xref is not None
        if mark.tool == "編集" or rebuild_annotation:
            try:
                self.rebuild_document_edits(self.marks[:-1])
            except (ValueError, RuntimeError) as error:
                self.notify(messagebox.showerror, "元に戻せませんでした", str(error))
                return
        self.marks.pop()
        self.selected_highlight = None
        self.refresh_comments()
        if mark.tool == "墨消し" and self.search_phrase:
            self.refresh_search()
        reset = self.index != mark.page
        self.index = mark.page
        if mark.tool == "編集":
            self.after_text_edit()
            return
        self.update_controls()
        if reset or rebuild_annotation:
            self.render(reset=reset)
        else:
            self.paint_marks()
        if isinstance(mark, HighlightDeletion):
            self.set_status(self.status, "ハイライトを元に戻しました")

    def key_page(self, event, offset):
        if event.widget in (self.root, self.canvas):
            self.scroll_vertical(offset, "pages")
            return "break"

    def page_shortcut(self, event, offset):
        if event.widget in (self.root, self.canvas) and self.document is not None and not self.exporting:
            self.show_page(self.index + offset)
            return "break"

    def go_to_page(self, _event):
        try:
            index = int(self.page_number.get()) - 1
        except ValueError:
            index = self.index
        self.show_page(index)

    def click_page(self, event):
        if self.tool in ("移動", "テキスト選択"):
            return self.open_page_link(event)
        return self.end_drag(event)

    def link_at_event(self, event):
        if self.exporting or self.document is None or not self.page_layout:
            return None
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        number = bisect_right(self.page_tops, y) - 1
        if number < 0:
            return None
        layout = self.page_layout[number]
        if not (layout.x <= x < layout.x + layout.width and layout.y <= y < layout.y + layout.height):
            return None
        point = ((x - layout.x) / layout.scale, (y - layout.y) / layout.scale)
        return web_link_at(self.document[number], point, self.marks)

    def update_link_cursor(self, event):
        if self.tool not in ("移動", "テキスト選択") or self.drag is not None:
            return
        cursor = "hand2" if self.link_at_event(event) else ("fleur" if self.tool == "移動" else "xterm")
        self.canvas.configure(cursor=cursor)

    def open_page_link(self, event):
        if (self.pointer_start is None or self.pointer_moved
                or math.dist(self.pointer_start, (event.x, event.y)) >= 3):
            return self.end_drag(event)
        url = self.link_at_event(event)
        if url:
            self.cancel_drag()
            try:
                if not webbrowser.open(url):
                    self.set_status(self.status, "Web リンクを開けませんでした")
            except (OSError, webbrowser.Error):
                self.set_status(self.status, "Web リンクを開けませんでした")
            return "break"
        return self.end_drag(event)

    def show_page(self, index):
        if self.document is None or self.exporting:
            return
        index = min(max(0, index), self.document.page_count - 1)
        self.cancel_drag()
        self.activate_page(index)
        self.scroll_to_page(index)

    def adjust_zoom(self, factor):
        if self.image_size is not None and not self.exporting:
            x = (self.canvas.canvasx(self.canvas.winfo_width() / 2) - self.origin[0]) / self.render_scale
            y = (self.canvas.canvasy(self.canvas.winfo_height() / 2) - self.origin[1]) / self.render_scale
            self.zoom = min(6, max(0.15, self.render_scale * factor))
            self.render()
            if self.image_size is not None:
                self.center_at(*self.to_canvas(x, y))

    def center_at(self, x, y):
        width, height = self.region_size
        self.canvas.xview_moveto((x - self.canvas.winfo_width() / 2) / width)
        self.canvas.yview_moveto((y - self.canvas.winfo_height() / 2) / height)

    def zoom_key(self, factor):
        self.adjust_zoom(factor)
        return "break"

    def fit_width(self):
        if self.document is not None and not self.exporting:
            self.zoom = None
            self.fit_page_mode = False
            self.render(reset=True)

    def fit_page(self):
        if self.document is not None and not self.exporting:
            self.zoom = None
            self.fit_page_mode = True
            self.render(reset=True)

    def scroll(self, event):
        if event.state & 0x4:
            self.adjust_zoom(1.15 if event.delta > 0 else 1 / 1.15)
        elif event.state & 0x1:
            self.canvas.xview_scroll(-(event.delta // 120), "units")
        else:
            if event.delta:
                scale = 10 if sys.platform == "darwin" else 48 / 120
                pixels = max(1, round(abs(event.delta) * scale))
                self.scroll_vertical(pixels if event.delta < 0 else -pixels, "pixels")

    def scroll_vertical(self, amount, unit):
        if not amount or self.exporting or self.document is None:
            return
        if unit == "pages":
            self.canvas.yview_scroll(amount, unit)
        else:
            self.canvas.yview_scroll(amount if unit == "pixels" else amount * 48, "units")

    def report_vertical_scroll(self, first, last):
        self.vertical.set(first, last)
        if not self.page_layout:
            return
        self.render_visible_pages()
        if not isinstance(self.drag, tuple):
            y = self.canvas.canvasy(self.canvas.winfo_height() / 3)
            number = max(0, bisect_right(self.page_tops, y) - 1)
            if number != self.index:
                self.activate_page(number)

    def vertical_scrollbar(self, action, position, unit=None):
        if self.exporting or self.document is None:
            return
        if action == "scroll":
            self.scroll_vertical(int(position), unit)
        elif action == "moveto":
            self.canvas.yview_moveto(float(position))

    def save(self):
        if self.document is not None and self.marks and not self.exporting:
            self.save_to(self.path)

    def save_as(self):
        if self.document is None or self.exporting:
            return
        redacted = any(mark.tool == "墨消し" for mark in self.marks)
        suffix = self.tr("墨消し" if redacted else "コピー")
        name = filedialog.asksaveasfilename(
            parent=self.root, title=self.tr("別名で保存"), defaultextension=".pdf",
            filetypes=[("PDF", "*.pdf")], initialdir=self.path.parent,
            initialfile=f"{self.path.stem}-{suffix}.pdf",
        )
        if name:
            self.save_to(Path(name).resolve())

    def save_to(self, destination, *, close_after=False):
        marks = tuple(self.marks)
        redacted = any(mark.tool == "墨消し" for mark in marks)
        overwrite = destination == self.path
        if not marks and overwrite:
            return
        editing = any(mark.tool == "編集" for mark in marks)
        permission = pdf.PDF_PERM_MODIFY if redacted or editing else pdf.PDF_PERM_ANNOTATE
        if marks and not self.document.permissions & permission:
            self.notify(messagebox.showerror, "保存できません", "この PDF には編集の権限制限があります。")
            return
        if redacted:
            details = (
                self.tr("指定範囲を黒で塗りつぶし、全ページを画像として新しい PDF に保存します。") + "\n"
                + self.tr("保存先では文字検索、リンク、フォームが使えなくなります。")
                + "\n" + self.tr("保存済みの注釈と、墨消し範囲に重なるハイライトのコメントは引き継がれません。")
            )
            if self.chat_session.entries:
                details += "\n" + self.tr("墨消し後の PDF では新しい対話履歴を開始します。")
            if overwrite:
                details += "\n\n" + self.tr("現在開いている PDF を上書きします。確定後は元に戻せません。")
            if self.document.needs_pass or self.password:
                details += "\n" + self.tr("保存先にパスワードは設定されません。")
            if not messagebox.askokcancel(self.tr("墨消しを確定"), details, parent=self.root):
                return
        self.cancel_drag()
        try:
            future = self.executor.submit(
                export_pdf, self.data, self.password, marks, destination,
                self.signature if overwrite else None,
            )
        except (OSError, RuntimeError) as error:
            self.set_status(self.status, "保存できませんでした")
            self.notify(messagebox.showerror, "保存できませんでした", str(error))
            return
        self.exporting = True
        self.update_controls()
        self.set_status(self.status, "保存中…")
        self.root.after(100, self.finish_save, future, destination, redacted, close_after)

    def finish_save(self, future, destination, redacted, close_after=False):
        if not future.done():
            self.root.after(100, self.finish_save, future, destination, redacted, close_after)
            return
        self.exporting = False
        try:
            future.result()
        except Exception as error:
            self.set_status(self.status, "保存できませんでした")
            self.notify(messagebox.showerror, "保存できませんでした", str(error))
        else:
            preserve_threads = (self.path.name == destination.name and
                                not any(mark.tool in ("編集", "墨消し") for mark in self.marks))
            if close_after:
                if not redacted and self.chat_session.entries:
                    try:
                        key = document_key(destination, destination.read_bytes())
                    except OSError:
                        self.notify(messagebox.showwarning, "AI チャット", "対話履歴を保存できませんでした。")
                    else:
                        self.persist_chat(self.chat_session, destination=key, closing=True,
                                          preserve_threads=preserve_threads)
                self.destroy_window()
                return
            self.set_status(self.status, "保存しました · {name}", name=destination.name)
            password = None if redacted else self.password
            try:
                with destination.open("rb") as stream:
                    data = stream.read()
                    signature = file_signature(os.fstat(stream.fileno()))
                document = open_document(data, password)
            except (OSError, ValueError, RuntimeError) as error:
                messagebox.showwarning(
                    self.tr("保存しました"), self.tr("保存先を開き直せませんでした。") + "\n" + self.tr(str(error)),
                    parent=self.root,
                )
            else:
                self.document.close()
                self.document, self.data, self.password = document, data, password
                self.path, self.signature = destination, signature
                key = document_key(destination, data)
                if redacted:
                    self.restore_chat(key, redacted=True)
                else:
                    self.persist_chat(self.chat_session, destination=key, preserve_threads=preserve_threads)
                self.marks.clear()
                self.selected_highlight = None
                self.text_selection = None
                self.refresh_search()
                self.refresh_comments()
                self.render()
        self.update_controls()

    def print_document(self):
        if self.document is None or self.exporting:
            return
        if not self.document.permissions & pdf.PDF_PERM_PRINT:
            self.notify(messagebox.showerror, "印刷できません", "この PDF には印刷の権限制限があります。")
            return
        self.cancel_drag()
        self.exporting = True
        self.update_controls()
        self.set_status(self.status, "印刷設定を開いています…")
        self.root.update_idletasks()
        try:
            printed = print_pdf(
                self.root.winfo_id(), self.data, self.password, tuple(self.marks),
                self.path.name, self.document.page_count, self.index,
            )
            self.set_status(self.status, "印刷キューに送信しました" if printed else "印刷をキャンセルしました")
        except (OSError, ValueError, RuntimeError) as error:
            self.set_status(self.status, "印刷できませんでした")
            self.notify(messagebox.showerror, "印刷できませんでした", str(error))
        finally:
            self.exporting = False
            self.update_controls()

    def close(self):
        if self.exporting:
            return
        if self.dirty():
            save = self.notify(messagebox.askyesnocancel, "未保存の変更", "保存していない変更を保存しますか？")
            if save is None:
                return
            if save:
                self.save_to(self.path, close_after=True)
                return
        self.destroy_window()

    def destroy_window(self):
        self.cancel_search()
        if self.document is not None:
            self.document.close()
        self.executor.shutdown(wait=False)
        self.stop_chat()
        self.chat_executor.shutdown(wait=False)
        self.root.destroy()


if __name__ == "__main__":
    freeze_support()
    if sys.argv[1:] == ["--version"]:
        print(APP_VERSION)
        sys.exit(0)
    root = TkinterDnD.Tk()
    editor = Editor(root)
    if sys.argv[1:] == ["--smoke-test"]:
        root.withdraw()
        root.update()
        # Check the spawned MuPDF worker in the frozen desktop app as well as
        # startup: PyInstaller's multiprocessing support differs across OSes.
        with pdf.open() as sample:
            sample.new_page().insert_text((30, 50), "PDFDesk smoke test")
            data = sample.tobytes()
        try:
            with ProcessPoolExecutor(
                max_workers=1, mp_context=get_context("spawn"),
                initializer=initialize_search_worker, initargs=(data, None, ()),
            ) as pool:
                hits = pool.submit(search_worker_pages, (0,), "smoke test").result(timeout=30)
                if len(hits) != 1 or hits[0][0] != 0:
                    raise RuntimeError("Packaged search worker smoke test failed.")
        finally:
            editor.destroy_window()
        sys.exit(0)
    if len(sys.argv) > 1:
        root.after_idle(editor.load, Path(sys.argv[1]))
    root.mainloop()
