from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import math
from multiprocessing import freeze_support
import os
from pathlib import Path
import sys
from threading import Event
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import pymupdf as pdf
from PIL import Image, ImageTk
from tkinterdnd2 import COPY, DND_FILES, REFUSE_DROP, TkinterDnD

from ai_edits import parse_proposal, proposal_request
from claude_code import CLAUDE_SUFFIXES, ask_claude, locate_claude
from codex_code import ask_codex, locate_codex
from pdf_document import (
    HIGHLIGHTS, Mark, TextEditBatch, apply_text_edits, editable_lines,
    export_pdf, file_signature, highlight_boxes,
    make_text_edit, open_document, page_text_for_chat, preview_highlights,
    search_document, select_page_text, text_line_at,
)
from windows_print import print_pdf


BG = "#111827"
PANEL = "#1a2435"
BORDER = "#34435c"
INK = "#edf2fb"
MUTED = "#adbbd0"
ACCENT = "#60a5fa"
FONT = ("Yu Gothic UI", 10)


class Editor:
    def __init__(self, root):
        self.root = root
        self.root.title("PDF デスク")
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
        self.text_selection = None
        self.image = None
        self.base_image = None
        self.page_image = None
        self.image_size = None
        self.origin = (0, 0)
        self.tool = "閲覧"
        self.exporting = False
        self.search_hits = []
        self.search_phrase = ""
        self.search_index = -1
        self.claude = locate_claude()
        self.codex = locate_codex()
        self.chat_service = "Codex"
        self.chat_history = {"Codex": [], "Claude Code": []}
        self.chat_messages = {"Codex": [], "Claude Code": []}
        self.running_service = None
        self.chat_cancel = None
        self.resize_job = None
        self.executor = ProcessPoolExecutor(max_workers=1)
        self.chat_executor = ThreadPoolExecutor(max_workers=1)
        self.build()
        self.choose_tool("閲覧")
        self.update_controls()

    def button(self, parent, label, action):
        button = tk.Button(
            parent, text=label, command=action, font=FONT, fg=INK, bg=PANEL,
            activebackground=BORDER, activeforeground=INK, disabledforeground="#77859d",
            relief="flat", padx=10, pady=5, highlightthickness=0, cursor="hand2",
        )
        button.pack(side="left", padx=2)
        return button

    def build(self):
        top = tk.Frame(self.root, bg=BG, padx=18, pady=12)
        top.pack(fill="x")
        tk.Label(top, bg=BG, fg=INK, font=("Yu Gothic UI", 18, "bold"),
                 text="PDF デスク").pack(side="left")
        actions = tk.Frame(top, bg=BG)
        actions.pack(side="right")
        self.open_button = self.button(actions, "開く", self.pick_file)
        self.search_button = self.button(actions, "検索", self.open_search)
        self.print_button = self.button(actions, "印刷", self.print_document)
        self.save_button = self.button(actions, "保存", self.save)
        self.save_button.configure(bg="#20446f")
        self.save_as_button = self.button(actions, "別名で保存", self.save_as)
        self.button(actions, "AI チャット", self.toggle_chat)
        help_button = tk.Menubutton(actions, text="ヘルプ ▾", font=FONT, fg=INK, bg=PANEL,
                                    activebackground=BORDER, activeforeground=INK, padx=10, pady=5)
        help_button.pack(side="left", padx=2)
        help_menu = tk.Menu(help_button, tearoff=False)
        help_menu.add_command(label="ショートカット一覧…", command=self.show_shortcuts)
        help_button.configure(menu=help_menu)
        self.filename = tk.Label(top, bg=BG, fg=MUTED, font=FONT, anchor="w")
        self.filename.pack(side="left", fill="x", expand=True, padx=18)

        bar = tk.Frame(self.root, bg=PANEL, padx=12, pady=5)
        bar.pack(fill="x")
        self.tool_buttons = {"閲覧": self.button(bar, "閲覧", lambda: self.choose_tool("閲覧"))}
        self.tool_buttons["編集"] = self.button(bar, "編集", lambda: self.choose_tool("編集"))
        self.tool_buttons["テキスト選択"] = self.button(
            bar, "テキスト選択", lambda: self.choose_tool("テキスト選択"),
        )
        self.copy_button = self.button(bar, "コピー", self.copy_selection)
        tk.Label(bar, text="ハイライト", fg=MUTED, bg=PANEL, font=FONT).pack(side="left", padx=(12, 3))
        for name, (color, _) in HIGHLIGHTS.items():
            button = self.button(bar, f"● {name}", lambda name=name: self.choose_tool(name))
            button.configure(fg=color)
            self.tool_buttons[name] = button
        self.tool_buttons["墨消し"] = self.button(bar, "▰ 墨消し", lambda: self.choose_tool("墨消し"))
        self.undo_button = self.button(bar, "元に戻す", self.undo)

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

        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)
        self.build_search(body)
        self.build_chat(body)
        view = tk.Frame(body, bg=BG)
        view.grid(row=0, column=1, sticky="nsew")
        view.grid_columnconfigure(0, weight=1)
        view.grid_rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(view, bg=BG, highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vertical = ttk.Scrollbar(view, orient="vertical", command=self.vertical_scrollbar)
        self.vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(view, orient="horizontal", command=self.canvas.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self.canvas.configure(yscrollcommand=self.report_vertical_scroll, xscrollcommand=horizontal.set)
        self.canvas.bind("<Configure>", self.on_resize)
        self.canvas.bind("<ButtonPress-1>", self.start_drag)
        self.canvas.bind("<B1-Motion>", self.move_drag)
        self.canvas.bind("<ButtonRelease-1>", self.end_drag)
        self.canvas.bind("<Double-Button-1>", self.edit_text)
        self.canvas.bind("<MouseWheel>", self.scroll)
        self.canvas.bind("<Control-c>", self.copy_selection)
        if isinstance(self.root, TkinterDnD.Tk):
            # Register the page surface and its toplevel so a file can also
            # be dropped over the surrounding controls.
            for target in (self.root, self.canvas):
                target.drop_target_register(DND_FILES)
                target.dnd_bind("<<Drop>>", self.open_dropped_files)
        self.root.bind("<Control-o>", lambda _e: self.pick_file())
        self.root.bind("<Control-s>", lambda _e: self.save())
        self.root.bind("<Control-Shift-S>", lambda _e: self.save_as())
        self.root.bind("<Control-p>", lambda _e: self.print_document())
        self.root.bind("<Control-f>", self.open_search)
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

    def show_shortcuts(self):
        messagebox.showinfo(
            "ショートカット一覧",
            "Ctrl+O   PDF を開く\n"
            "Ctrl+F   文書内検索\n"
            "F3 / Shift+F3   次／前の検索結果\n"
            "Ctrl+C   PDFで選択した文字をコピー\n"
            "Ctrl+V   チャット欄に貼り付け\n"
            "Shift+Enter / Ctrl+Enter   チャット送信\n"
            "Ctrl+S / Ctrl+Shift+S   保存／別名で保存\n"
            "Ctrl+P   印刷\n"
            "Ctrl+Z   直前の編集を取り消す\n"
            "Ctrl++ / Ctrl+− / Ctrl+0   拡大／縮小／全体表示\n"
            "Page Up / Page Down   上下スクロール\n"
            "編集モードで本文をダブルクリック   1行を置換\n"
            "F1   この一覧",
            parent=self.root,
        )

    def build_search(self, parent):
        self.search_panel = tk.Frame(parent, bg=PANEL, padx=10, pady=12)
        self.search_panel.grid(row=0, column=0, sticky="ns")
        self.search_panel.grid_remove()
        header = tk.Frame(self.search_panel, bg=PANEL)
        header.pack(fill="x")
        tk.Label(header, text="文書内検索", bg=PANEL, fg=INK,
                 font=("Yu Gothic UI", 11, "bold")).pack(side="left", padx=3)
        close = self.button(header, "×", self.close_search)
        close.pack_configure(side="right")
        self.query = tk.StringVar()
        self.search_entry = tk.Entry(self.search_panel, textvariable=self.query, font=FONT,
                                     bg=BG, fg=INK, insertbackground=INK, relief="flat", width=27)
        self.search_entry.pack(fill="x", pady=(7, 4), ipady=6)
        self.search_entry.bind("<Return>", lambda _e: self.run_search())
        self.search_entry.bind("<Shift-Return>", lambda _e: self.next_hit(-1))
        controls = tk.Frame(self.search_panel, bg=PANEL)
        controls.pack(fill="x", pady=(0, 6))
        self.button(controls, "検索", self.run_search)
        self.button(controls, "‹", lambda: self.next_hit(-1))
        self.button(controls, "›", lambda: self.next_hit(1))
        self.search_count = tk.Label(controls, bg=PANEL, fg=MUTED, font=FONT)
        self.search_count.pack(side="right", padx=4)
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

    def open_search(self, _event=None):
        if self.document is not None and not self.exporting:
            self.search_panel.grid()
            self.search_entry.focus_set()
            self.search_entry.selection_range(0, "end")
        return "break"

    def close_search(self):
        self.search_panel.grid_remove()
        self.canvas.delete("search_hit")
        self.canvas.focus_set()

    def escape(self, _event):
        if self.chat_panel.winfo_ismapped() and str(self.root.focus_get()).startswith(str(self.chat_panel)):
            self.toggle_chat()
        elif self.search_panel.winfo_ismapped():
            self.close_search()
        else:
            self.choose_tool("閲覧")

    def refresh_search(self):
        self.search_hits = []
        if self.search_phrase:
            self.search_hits = list(search_document(self.document, self.search_phrase, self.marks))
        self.search_index = -1
        self.results.delete(0, "end")
        if self.search_hits:
            rows = [f"{number + 1} ページ  ·  {snippet}" for number, _, snippet in self.search_hits]
            self.results.insert("end", *rows)
        self.search_count.configure(text=f"{len(self.search_hits)} 件" if self.search_phrase else "")
        self.paint_search()

    def run_search(self):
        if self.document is None or self.exporting:
            return "break"
        phrase = self.query.get().strip()
        if phrase == self.search_phrase and self.search_index >= 0:
            return self.next_hit(1)
        self.search_phrase = phrase
        self.refresh_search()
        if self.search_hits:
            self.jump_to_hit(0)
        return "break"

    def next_hit(self, direction):
        if self.search_hits and not self.exporting:
            self.search_panel.grid()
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
        self.search_count.configure(text=f"{index + 1} / {len(self.search_hits)}")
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

    def paint_search(self):
        self.canvas.delete("search_hit")
        if self.image_size is None or self.search_index < 0 or not self.search_panel.winfo_ismapped():
            return
        number, bounds, _ = self.search_hits[self.search_index]
        if number == self.index:
            self.canvas.create_rectangle(
                *self.to_canvas(bounds.x0, bounds.y0), *self.to_canvas(bounds.x1, bounds.y1),
                outline="#1d4ed8", width=2, tags="search_hit",
            )

    def build_chat(self, parent):
        self.chat_panel = tk.Frame(parent, bg=PANEL, padx=10, pady=12)
        self.chat_panel.grid(row=0, column=2, sticky="ns")
        self.chat_panel.grid_remove()
        header = tk.Frame(self.chat_panel, bg=PANEL)
        header.pack(fill="x")
        tk.Label(header, text="AI チャット", bg=PANEL, fg=INK,
                 font=("Yu Gothic UI", 11, "bold")).pack(side="left", padx=3)
        close = self.button(header, "×", self.toggle_chat)
        close.pack_configure(side="right")
        self.chat_picker = self.button(header, "実行ファイル…", self.choose_chat_executable)
        self.chat_picker.pack_configure(side="right")
        providers = tk.Frame(self.chat_panel, bg=PANEL)
        providers.pack(fill="x", pady=(6, 0))
        self.chat_providers = {
            name: self.button(providers, name, lambda name=name: self.select_chat_service(name))
            for name in ("Codex", "Claude Code")
        }
        self.chat_status = tk.Label(self.chat_panel, bg=PANEL, fg=MUTED, font=FONT,
                                    justify="left", wraplength=270)
        self.chat_status.pack(fill="x", pady=(4, 6))
        chat_body = tk.Frame(self.chat_panel, bg=BG)
        chat_body.pack(fill="both", expand=True)
        self.transcript_frame = tk.Frame(chat_body, bg=BG)
        self.transcript_frame.pack(fill="both", expand=True)
        scrollbar = ttk.Scrollbar(self.transcript_frame, orient="vertical")
        scrollbar.pack(side="right", fill="y")
        self.transcript = tk.Text(self.transcript_frame, bg=BG, fg=INK, font=FONT, width=31,
                                  height=4, padx=8, pady=8, wrap="word", relief="flat",
                                  state="disabled", yscrollcommand=scrollbar.set)
        self.transcript.pack(side="left", fill="both", expand=True)
        self.transcript.tag_configure("speaker", foreground=ACCENT, font=("Yu Gothic UI", 10, "bold"))
        scrollbar.configure(command=self.transcript.yview)
        self.chat_input = tk.Text(self.chat_panel, bg=BG, fg=INK, insertbackground=INK,
                                  font=FONT, width=31, height=4, padx=7, pady=5,
                                  wrap="word", relief="flat")
        self.chat_input.pack(fill="x", pady=(8, 3))
        self.chat_input.bind("<Control-Return>", self.chat_action)
        self.chat_input.bind("<Shift-Return>", self.chat_action)
        self.attach_page = {"Codex": tk.BooleanVar(value=True), "Claude Code": tk.BooleanVar(value=True)}
        self.attach_button = tk.Checkbutton(
            self.chat_panel, text="表示ページのテキストを添付",
            variable=self.attach_page[self.chat_service],
            bg=PANEL, fg=INK, activebackground=PANEL, activeforeground=INK, selectcolor=BG,
            font=FONT, anchor="w",
        )
        self.attach_button.pack(fill="x")
        self.chat_actions = tk.Frame(self.chat_panel, bg=PANEL)
        self.chat_actions.pack(fill="x", pady=(3, 0))
        self.chat_send = self.button(self.chat_actions, "送信", self.chat_action)
        self.chat_edit = self.button(self.chat_actions, "編集案を作る", lambda: self.send_chat(editing=True))
        self.chat_stop = self.button(self.chat_actions, "停止", self.stop_chat)
        self.set_chat_ready()

    def select_chat_service(self, name):
        if name == self.chat_service:
            return
        self.chat_service = name
        self.transcript.configure(state="normal")
        self.transcript.delete("1.0", "end")
        self.transcript.configure(state="disabled")
        for speaker, contents in self.chat_messages[name]:
            self.display_chat(speaker, contents)
        self.set_chat_ready()

    def set_chat_ready(self):
        for name, button in self.chat_providers.items():
            button.configure(bg="#334967" if name == self.chat_service else PANEL)
        service = self.chat_service
        is_codex = service == "Codex"
        executable = self.codex if is_codex else self.claude
        self.attach_button.configure(variable=self.attach_page[service])
        running = self.chat_cancel is not None
        self.chat_send.configure(state="normal" if executable and not running else "disabled")
        can_edit = executable and not running and not self.exporting and self.document is not None
        self.chat_edit.configure(state="normal" if can_edit else "disabled")
        self.chat_stop.configure(state="normal" if running else "disabled")
        if running:
            hint = f"{self.running_service} の応答を待っています…"
        elif not executable:
            command = "codex login" if is_codex else "claude"
            hint = f"{service} が見つかりません。CLI の導入後に {command} でログインしてください。"
        else:
            hint = "チェックがオンなら表示ページの本文も送ります。Shift+Enter で送信。"
        self.chat_status.configure(text=hint)

    def toggle_chat(self):
        if self.chat_panel.winfo_ismapped():
            self.chat_panel.grid_remove()
            self.canvas.focus_set()
        else:
            self.claude = self.claude or locate_claude()
            self.codex = self.codex or locate_codex()
            self.set_chat_ready()
            self.chat_panel.grid()
            self.chat_input.focus_set()

    def choose_chat_executable(self):
        service = self.chat_service
        is_codex = service == "Codex"
        filetypes = (
            [("Codex", "codex.exe"), ("Windows 実行ファイル", "*.exe")] if is_codex else
            [("Claude Code", ("claude", "claude.exe", "claude.cmd", "claude.bat")),
             ("すべてのファイル", "*")]
        )
        name = filedialog.askopenfilename(
            parent=self.root, title=f"{service} の実行ファイルを選ぶ",
            filetypes=filetypes,
        )
        if not name:
            return
        file = Path(name)
        if file.suffix.casefold() not in ((".exe",) if is_codex else CLAUDE_SUFFIXES):
            self.chat_status.configure(text=f"{service} の実行ファイルを選んでください。")
            return
        if is_codex:
            self.codex = file.resolve()
        else:
            self.claude = file.resolve()
        self.set_chat_ready()

    def append_chat(self, service, speaker, contents):
        self.chat_messages[service].append((speaker, contents))
        if service == self.chat_service:
            self.display_chat(speaker, contents)

    def display_chat(self, speaker, contents):
        self.transcript.configure(state="normal")
        self.transcript.insert("end", speaker + "\n", "speaker")
        self.transcript.insert("end", contents + "\n\n")
        self.transcript.configure(state="disabled")
        self.transcript.see("end")

    def chat_action(self, _event=None):
        self.send_chat()
        return "break"

    def prepare_chat(self):
        question = self.chat_input.get("1.0", "end-1c").strip()
        if not question:
            return None
        if len(question) > 12_000:
            self.chat_status.configure(text="質問は12,000文字以内にしてください。")
            return None
        context = None
        if self.attach_page[self.chat_service].get() and self.document is not None:
            text = page_text_for_chat(self.document[self.index], self.marks).strip()
            if text:
                context = {"page": self.index + 1, "text": text[:12_000], "truncated": len(text) > 12_000}
        return question, context

    def send_chat(self, *, editing=False):
        service = self.chat_service
        executable, ask = (self.codex, ask_codex) if service == "Codex" else (self.claude, ask_claude)
        if self.chat_cancel is not None or not executable:
            return
        request = self.prepare_chat()
        if request is None:
            return
        question, context = request
        proposal = None
        model_question = question
        if editing:
            if self.document is None or self.exporting:
                return
            if not self.document.permissions & pdf.PDF_PERM_MODIFY:
                self.chat_status.configure(text="この PDF には編集の権限制限があります。")
                return
            if not self.attach_page[service].get():
                self.chat_status.configure(text="編集案を作るにはページ本文の添付をオンにしてください。")
                return
            proposal = self.prepare_edit_proposal()
            if proposal is None:
                return
            context = {"page": proposal[2] + 1, "edit_request": True, "editable_lines": [
                {"line": number, "text": line[0]} for number, line in enumerate(proposal[3], start=1)
            ]}
            model_question = proposal_request(question)
        caption = "あなた"
        if context:
            caption += f" · {context['page']} ページを添付"
        self.append_chat(service, caption, question)
        self.chat_input.delete("1.0", "end")
        history = self.chat_history[service][:]
        self.chat_cancel = Event()
        self.running_service = service
        self.set_chat_ready()
        future = self.chat_executor.submit(ask, executable, model_question, history, context, self.chat_cancel)
        self.root.after(100, self.finish_chat, future, service, question, proposal)

    def prepare_edit_proposal(self):
        page = self.document[self.index]
        if list(page.annots(types=(pdf.PDF_ANNOT_REDACT,))):
            self.chat_status.configure(text="既存の墨消し注釈が付いたページでは本文を編集できません。")
            return None
        selected = []
        length = 0
        for line in editable_lines(page, self.marks):
            length += len(line[0]) + 32
            if length > 12_000:
                break
            selected.append(line)
        if not selected:
            self.chat_status.configure(text="このページには編集できる行がありません。")
            return None
        return self.document, tuple(self.marks), self.index, selected

    def stop_chat(self):
        if self.chat_cancel is not None:
            self.chat_cancel.set()

    def finish_chat(self, future, service, question, proposal):
        if not future.done():
            self.root.after(100, self.finish_chat, future, service, question, proposal)
            return
        self.chat_cancel = None
        self.running_service = None
        self.set_chat_ready()
        try:
            answer = future.result()
        except (OSError, RuntimeError) as error:
            self.append_chat(service, "接続エラー", str(error))
        else:
            if answer is None:
                if self.chat_service == service:
                    self.chat_status.configure(text="応答を停止しました。")
                return
            if proposal is not None:
                answer = self.review_edit_proposal(service, answer, proposal)
            self.append_chat(service, service, answer)
            self.chat_history[service].extend([
                {"role": "user", "text": question}, {"role": "assistant", "text": answer[:8000]},
            ])
            self.chat_history[service] = self.chat_history[service][-4:]

    def review_edit_proposal(self, service, answer, proposal):
        document, marks, page, lines = proposal
        if self.document is not document or tuple(self.marks) != marks or self.exporting:
            return "文書が変わったため編集案を反映できません。対象ページから作成し直してください。"
        try:
            edits, preview, reason = parse_proposal(answer, page, lines)
            if not edits:
                return reason or "このページに適用できる編集案はありません。"
            if not self.confirm_edit_proposal(service, page, preview):
                return "編集案の適用をキャンセルしました。"
            batch = TextEditBatch(page, tuple(edits))
            self.rebuild_text_edits((*self.marks, batch))
        except (ValueError, RuntimeError) as error:
            return str(error)
        self.marks.append(batch)
        self.index = page
        self.after_text_edit()
        return f"{page + 1} ページの {len(edits)} 行に編集案を反映しました。\n\n{preview}"

    def confirm_edit_proposal(self, service, page, preview):
        dialog = tk.Toplevel(self.root)
        dialog.title(f"{service} の編集案 · {page + 1} ページ")
        dialog.transient(self.root)
        dialog.configure(bg=PANEL, padx=12, pady=12)
        tk.Label(dialog, text="変更前後を確認してください。適用後は保存するまで元のファイルに反映されません。",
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
        self.open_button.configure(state="disabled" if self.exporting else "normal")
        self.save_button.configure(state="normal" if ready and self.marks else "disabled")
        self.save_as_button.configure(state="normal" if ready else "disabled")
        self.search_button.configure(state="normal" if ready else "disabled")
        self.print_button.configure(state="normal" if ready else "disabled")
        executable = self.codex if self.chat_service == "Codex" else self.claude
        self.chat_edit.configure(state="normal" if ready and executable and not self.chat_cancel else "disabled")
        can_copy = ready and self.text_selection and self.text_selection[0] == self.index
        self.copy_button.configure(state="normal" if can_copy else "disabled")
        self.undo_button.configure(state="normal" if ready and self.marks else "disabled")
        for button in (self.page_entry, self.minus_button, self.plus_button,
                       self.fit_button, self.fit_page_button):
            button.configure(state="normal" if ready else "disabled")
        for name, button in self.tool_buttons.items():
            button.configure(state="normal" if ready or name == "閲覧" else "disabled")
        self.page_number.set(str(self.index + 1) if self.document else "–")
        self.page_total.configure(text=f"/ {self.document.page_count}" if self.document else "/ –")
        if self.path:
            name = self.path.name
            self.filename.configure(text=("● " if self.dirty() else "") + (
                name if len(name) <= 43 else name[:29] + "…" + name[-12:]
            ))
        else:
            self.filename.configure(text="")

    def choose_tool(self, name):
        self.cancel_drag()
        self.tool = name
        for key, button in self.tool_buttons.items():
            button.configure(bg="#334967" if key == name else PANEL)
        cursor = {"閲覧": "fleur", "編集": "xterm", "テキスト選択": "xterm"}.get(name, "crosshair")
        self.canvas.configure(cursor=cursor)
        if self.exporting:
            return
        if name == "閲覧":
            hint = "ドラッグで移動" if self.document else "Ctrl+O で PDF を開く"
        elif name == "墨消し":
            hint = "墨消ししたい範囲をドラッグ"
        elif name == "テキスト選択":
            hint = "文字をドラッグして選択し、Ctrl+C でコピー"
        elif name == "編集":
            hint = "編集する本文の行をダブルクリック"
        else:
            hint = f"{name}でハイライトする範囲をドラッグ"
        self.status.configure(text=hint)

    def confirm_discard(self):
        return not self.dirty() or messagebox.askyesno(
            "未保存の変更", "保存していない変更を破棄しますか？", parent=self.root,
        )

    def pick_file(self):
        if self.exporting:
            return
        name = filedialog.askopenfilename(
            parent=self.root, title="PDF を開く", filetypes=[("PDF", "*.pdf")],
        )
        if name:
            self.load(Path(name))

    def open_dropped_files(self, event):
        if self.exporting:
            return REFUSE_DROP
        try:
            paths = self.root.tk.splitlist(event.data)
        except tk.TclError:
            return REFUSE_DROP
        if len(paths) != 1 or Path(paths[0]).suffix.casefold() != ".pdf":
            self.status.configure(text="PDF ファイルを1件ずつドロップしてください。")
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
                        "暗号化された PDF", str(error), show="*", parent=self.root,
                    )
                    if password is None:
                        return False
        except (OSError, ValueError, RuntimeError) as error:
            messagebox.showerror("PDF を開けませんでした", str(error), parent=self.root)
            return False
        if self.document is not None:
            self.document.close()
        self.document, self.data, self.password, self.path = document, data, password, path
        self.signature = signature
        self.index = 0
        self.marks = []
        self.text_selection = None
        self.zoom = None
        self.fit_page_mode = False
        self.query.set("")
        self.search_phrase = ""
        self.refresh_search()
        self.choose_tool("閲覧")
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
        self.canvas.delete("all")
        width = max(self.canvas.winfo_width(), 1)
        height = max(self.canvas.winfo_height(), 1)
        if self.document is None:
            self.canvas.configure(scrollregion=(0, 0, width, height))
            center = width / 2
            self.canvas.create_text(center, height / 2 - 28, text="PDF を開く", fill=INK,
                                    font=("Yu Gothic UI", 26, "bold"))
            self.canvas.create_text(center, height / 2 + 20,
                                    text="PDF をここにドロップするか、「開く」を選んでください。",
                                    fill=MUTED, font=("Yu Gothic UI", 11))
            return
        page = self.document[self.index]
        fit = (width - 68) / page.rect.width
        if self.fit_page_mode:
            fit = min(fit, (height - 48) / page.rect.height)
        desired = self.zoom or max(0.1, fit)
        scale = min(desired, 5600 / max(page.rect.width, page.rect.height),
                    math.sqrt(14_000_000 / page.rect.get_area()))
        try:
            pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), colorspace=pdf.csRGB)
            self.base_image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        except (RuntimeError, tk.TclError) as error:
            self.image_size = None
            self.base_image = None
            self.status.configure(text="ページを表示できません")
            self.canvas.create_text(width / 2, height / 2, fill=INK, text=str(error), font=FONT)
            return
        self.image_size = (pix.width, pix.height)
        self.render_scale = scale
        self.origin = (max(24, (width - pix.width) / 2), max(24, (height - pix.height) / 2))
        x, y = self.origin
        self.canvas.create_rectangle(x + 5, y + 6, x + pix.width + 5, y + pix.height + 6,
                                     fill="#0a0f1a", outline="")
        self.page_image = self.canvas.create_image(x, y, anchor="nw")
        self.region_size = max(width, pix.width + 48), max(height, pix.height + 48)
        self.canvas.configure(scrollregion=(0, 0, *self.region_size))
        self.scale_label.configure(text=f"{scale:.0%}")
        self.paint_marks()
        if reset:
            self.canvas.xview_moveto(0)
            self.canvas.yview_moveto(0)
        if focus_search:
            self.center_match()

    def to_canvas(self, x, y):
        return self.origin[0] + x * self.render_scale, self.origin[1] + y * self.render_scale

    def point_at(self, event, *, clamp=False):
        x = (self.canvas.canvasx(event.x) - self.origin[0]) / self.render_scale
        y = (self.canvas.canvasy(event.y) - self.origin[1]) / self.render_scale
        bounds = self.document[self.index].rect
        if clamp:
            return max(0, min(bounds.width, x)), max(0, min(bounds.height, y))
        return (x, y) if 0 <= x <= bounds.width and 0 <= y <= bounds.height else None

    def paint_marks(self):
        if self.base_image is None:
            return
        self.canvas.delete("mark")
        marks = [mark for mark in self.marks if mark.page == self.index]
        colors = [mark for mark in marks if mark.tool in HIGHLIGHTS]
        if self.text_selection and self.text_selection[0] == self.index:
            colors.append(Mark(self.index, "青", self.text_selection[2]))
        self.image = ImageTk.PhotoImage(
            preview_highlights(self.base_image, colors, self.render_scale), master=self.root,
        )
        self.canvas.itemconfigure(self.page_image, image=self.image)
        for mark in marks:
            if mark.tool != "墨消し":
                continue
            for x0, y0, x1, y1 in mark.boxes:
                coordinates = (*self.to_canvas(x0, y0), *self.to_canvas(x1, y1))
                self.canvas.create_rectangle(
                    *coordinates, fill="#080a0e", outline="#fb923c", dash=(4, 3), tags="mark",
                )
        self.paint_search()

    def start_drag(self, event):
        if self.exporting or self.image_size is None:
            return
        if self.tool == "閲覧":
            self.canvas.scan_mark(event.x, event.y)
            self.drag = "pan"
        elif self.tool != "編集":
            if self.tool == "テキスト選択":
                self.canvas.focus_set()
            self.drag = self.point_at(event)

    def edit_text(self, event):
        if self.tool != "編集" or self.exporting or self.image_size is None:
            return
        if not self.document.permissions & pdf.PDF_PERM_MODIFY:
            messagebox.showerror("編集できません", "この PDF には編集の権限制限があります。", parent=self.root)
            return "break"
        point = self.point_at(event)
        if point is None:
            return "break"
        self.cancel_drag()
        try:
            line = text_line_at(self.document[self.index], point, self.marks)
            if line is None:
                self.status.configure(text="この場所に編集できる文字がありません。")
                return "break"
            replacement = simpledialog.askstring(
                "PDF 本文を編集", "この行を置き換えるテキスト", initialvalue=line[0], parent=self.root,
            )
            if replacement is None or replacement == line[0]:
                return "break"
            edit = make_text_edit(self.index, line, replacement)
            self.rebuild_text_edits((*self.marks, edit))
        except (ValueError, RuntimeError) as error:
            messagebox.showerror("編集できません", str(error), parent=self.root)
        else:
            self.marks.append(edit)
            self.after_text_edit()
            self.status.configure(text="行を変更しました · 保存すると PDF に反映します")
        return "break"

    def rebuild_text_edits(self, marks):
        edited = open_document(self.data, self.password)
        try:
            apply_text_edits(edited, marks)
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
        if self.drag is None:
            return
        if self.drag == "pan":
            self.canvas.scan_dragto(event.x, event.y, gain=1)
            return
        x, y = self.point_at(event, clamp=True)
        coordinates = (*self.to_canvas(*self.drag), *self.to_canvas(x, y))
        self.canvas.delete("drag")
        self.canvas.create_rectangle(*coordinates, outline=ACCENT, dash=(3, 2), width=2, tags="drag")

    def cancel_drag(self):
        self.drag = None
        self.canvas.delete("drag")

    def end_drag(self, event):
        start = self.drag
        self.cancel_drag()
        if not isinstance(start, tuple):
            return
        x, y = self.point_at(event, clamp=True)
        if self.tool == "テキスト選択":
            self.text_selection = None
            if math.dist(start, (x, y)) * self.render_scale >= 3:
                page = self.document[self.index]
                text, boxes = select_page_text(page, start, (x, y), self.marks)
                if text:
                    self.text_selection = self.index, text, boxes
                    self.status.configure(text=f"{len(text):,} 文字を選択 · Ctrl+C でコピー")
                else:
                    self.status.configure(text="選択範囲にコピーできる文字がありません。")
            self.paint_marks()
            self.update_controls()
            return
        selection = pdf.Rect(*start, x, y).normalize()
        if min(selection.width, selection.height) * self.render_scale < 3:
            return
        page = self.document[self.index]
        boxes = (tuple(selection),) if self.tool == "墨消し" else highlight_boxes(page, selection)
        self.marks.append(Mark(self.index, self.tool, boxes))
        if self.tool == "墨消し":
            if self.text_selection and self.text_selection[0] == self.index:
                self.text_selection = None
            if self.search_phrase:
                self.refresh_search()
        self.paint_marks()
        self.update_controls()

    def copy_selection(self, _event=None):
        if not self.exporting and self.text_selection and self.text_selection[0] == self.index:
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(self.text_selection[1])
            except tk.TclError:
                self.status.configure(text="クリップボードにコピーできませんでした。")
            else:
                self.status.configure(text="コピーしました · チャット欄に Ctrl+V で貼り付け")
        return "break"

    def undo(self):
        if not self.marks or self.exporting:
            return
        mark = self.marks[-1]
        if mark.tool == "編集":
            try:
                self.rebuild_text_edits(self.marks[:-1])
            except (ValueError, RuntimeError) as error:
                messagebox.showerror("元に戻せませんでした", str(error), parent=self.root)
                return
            self.marks.pop()
            self.index = mark.page
            self.after_text_edit()
            return
        self.marks.pop()
        if mark.tool == "墨消し" and self.search_phrase:
            self.refresh_search()
        reset = self.index != mark.page
        self.index = mark.page
        self.update_controls()
        if reset:
            self.render(reset=True)
        else:
            self.paint_marks()

    def key_page(self, event, offset):
        if event.widget in (self.root, self.canvas):
            self.scroll_vertical(offset, "pages")
            return "break"

    def go_to_page(self, _event):
        try:
            index = int(self.page_number.get()) - 1
        except ValueError:
            index = self.index
        self.show_page(index)

    def show_page(self, index):
        if self.document is None or self.exporting:
            return
        self.index = min(max(0, index), self.document.page_count - 1)
        self.update_controls()
        self.render(reset=True)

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
                step = max(1, abs(event.delta) // 120)
                self.scroll_vertical(step if event.delta < 0 else -step, "units")

    def scroll_vertical(self, amount, unit):
        if not amount or self.exporting or self.document is None:
            return
        top, bottom = self.canvas.yview()
        if amount > 0 and bottom >= 0.999 and self.index + 1 < self.document.page_count:
            self.show_page(self.index + 1)
        elif amount < 0 and top <= 0.001 and self.index > 0:
            self.show_page(self.index - 1)
            self.canvas.yview_moveto(1)
        else:
            self.canvas.yview_scroll(amount, unit)

    def report_vertical_scroll(self, first, last):
        total = self.document.page_count if self.document else 1
        self.vertical.set((self.index + float(first)) / total, (self.index + float(last)) / total)

    def vertical_scrollbar(self, action, position, unit=None):
        if self.exporting or self.document is None:
            return
        if action == "scroll":
            self.scroll_vertical(int(position), unit)
        elif action == "moveto":
            page_offset = min(self.document.page_count - 1e-6, max(0, float(position) * self.document.page_count))
            page = int(page_offset)
            if page != self.index:
                self.show_page(page)
            self.canvas.yview_moveto(page_offset - page)

    def save(self):
        if self.document is not None and self.marks and not self.exporting:
            self.save_to(self.path)

    def save_as(self):
        if self.document is None or self.exporting:
            return
        redacted = any(mark.tool == "墨消し" for mark in self.marks)
        name = filedialog.asksaveasfilename(
            parent=self.root, title="別名で保存", defaultextension=".pdf",
            filetypes=[("PDF", "*.pdf")], initialdir=self.path.parent,
            initialfile=f"{self.path.stem}-{'墨消し' if redacted else 'コピー'}.pdf",
        )
        if name:
            self.save_to(Path(name).resolve())

    def save_to(self, destination):
        marks = tuple(self.marks)
        redacted = any(mark.tool == "墨消し" for mark in marks)
        overwrite = destination == self.path
        if not marks and overwrite:
            return
        editing = any(mark.tool == "編集" for mark in marks)
        permission = pdf.PDF_PERM_MODIFY if redacted or editing else pdf.PDF_PERM_ANNOTATE
        if marks and not self.document.permissions & permission:
            messagebox.showerror("保存できません", "この PDF には編集の権限制限があります。", parent=self.root)
            return
        if redacted:
            details = (
                "指定範囲を黒で塗りつぶし、全ページを画像として新しい PDF に保存します。\n"
                "保存先では文字検索、リンク、フォームが使えなくなります。"
            )
            if overwrite:
                details += "\n\n現在開いている PDF を上書きします。確定後は元に戻せません。"
            if self.document.needs_pass or self.password:
                details += "\n保存先にパスワードは設定されません。"
            if not messagebox.askokcancel("墨消しを確定", details, parent=self.root):
                return
        self.cancel_drag()
        self.exporting = True
        self.update_controls()
        self.status.configure(text="保存中…")
        future = self.executor.submit(
            export_pdf, self.data, self.password, marks, destination,
            self.signature if overwrite else None,
        )
        self.root.after(100, self.finish_save, future, destination, redacted)

    def finish_save(self, future, destination, redacted):
        if not future.done():
            self.root.after(100, self.finish_save, future, destination, redacted)
            return
        self.exporting = False
        try:
            future.result()
        except Exception as error:
            self.status.configure(text="保存できませんでした")
            messagebox.showerror("保存できませんでした", str(error), parent=self.root)
        else:
            self.status.configure(text=f"保存しました · {destination.name}")
            password = None if redacted else self.password
            try:
                with destination.open("rb") as stream:
                    data = stream.read()
                    signature = file_signature(os.fstat(stream.fileno()))
                document = open_document(data, password)
            except (OSError, ValueError, RuntimeError) as error:
                messagebox.showwarning("保存しました", f"保存先を開き直せませんでした。\n{error}", parent=self.root)
            else:
                self.document.close()
                self.document, self.data, self.password = document, data, password
                self.path, self.signature = destination, signature
                self.marks.clear()
                self.text_selection = None
                self.refresh_search()
                self.render()
        self.update_controls()

    def print_document(self):
        if self.document is None or self.exporting:
            return
        if not self.document.permissions & pdf.PDF_PERM_PRINT:
            messagebox.showerror("印刷できません", "この PDF には印刷の権限制限があります。", parent=self.root)
            return
        self.cancel_drag()
        self.exporting = True
        self.update_controls()
        self.status.configure(text="印刷設定を開いています…")
        self.root.update_idletasks()
        try:
            printed = print_pdf(
                self.root.winfo_id(), self.data, self.password, tuple(self.marks),
                self.path.name, self.document.page_count, self.index,
            )
            self.status.configure(text="印刷キューに送信しました" if printed else "印刷をキャンセルしました")
        except (OSError, ValueError, RuntimeError) as error:
            self.status.configure(text="印刷できませんでした")
            messagebox.showerror("印刷できませんでした", str(error), parent=self.root)
        finally:
            self.exporting = False
            self.update_controls()

    def close(self):
        if self.exporting or not self.confirm_discard():
            return
        if self.document is not None:
            self.document.close()
        self.executor.shutdown(wait=False)
        self.stop_chat()
        self.chat_executor.shutdown(wait=False)
        self.root.destroy()


if __name__ == "__main__":
    freeze_support()
    root = TkinterDnD.Tk()
    editor = Editor(root)
    if len(sys.argv) > 1:
        root.after_idle(editor.load, Path(sys.argv[1]))
    root.mainloop()
