import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile


LANGUAGES = {"ja": "日本語", "en": "English", "zh": "简体中文"}

TRANSLATIONS = {
    "PDF デスク": ("PDFDesk", "PDFDesk"),
    "PDFDesk について": ("About PDFDesk", "关于 PDFDesk"),
    "開く": ("Open", "打开"),
    "検索": ("Search", "搜索"),
    "印刷": ("Print", "打印"),
    "保存": ("Save", "保存"),
    "別名で保存": ("Save As", "另存为"),
    "AI チャット": ("AI Chat", "AI 聊天"),
    "対話履歴を保存できませんでした。": ("Could not save the chat history.", "无法保存对话记录。"),
    "対話履歴を読み込めませんでした。": ("Could not load the chat history.", "无法读取对话记录。"),
    "墨消し後の PDF では新しい対話履歴を開始します。": (
        "The redacted PDF will start a new chat history.", "涂黑后的 PDF 将开始新的对话记录。",
    ),
    "ヘルプ ▾": ("Help ▾", "帮助 ▾"),
    "ショートカット一覧": ("Keyboard Shortcuts", "键盘快捷键"),
    "ショートカット一覧…": ("Keyboard Shortcuts…", "键盘快捷键…"),
    "コメントモード": ("Comment Mode", "批注模式"),
    "編集モード": ("Edit Mode", "编辑模式"),
    "移動": ("Pan", "平移"),
    "テキスト選択": ("Select Text", "选择文本"),
    "コピー": ("Copy", "复制"),
    "選択した文字を変更": ("Replace Selection", "替换所选文本"),
    "行を編集": ("Edit Line", "编辑行"),
    "ハイライト": ("Highlight", "高亮"),
    "Delete   選択したハイライトを削除": ("Delete   Remove the selected highlight", "Delete   删除选中的高亮"),
    "単語をダブルクリックしてハイライト": ("Double-click a word to highlight it", "双击词语即可高亮"),
    "移動中に文字の近くをダブルクリックしてテキスト選択に切り替え": (
        "In Pan, double-click near text to switch to Text Selection", "在移动工具中双击文字附近可切换到文本选择",
    ),
    "ハイライトを削除しました · 保存すると PDF に反映します": (
        "Highlight removed · Save to write changes to the PDF", "已删除高亮 · 保存后写入 PDF",
    ),
    "ハイライトを削除できませんでした": ("Could Not Remove Highlight", "无法删除高亮"),
    "ハイライトを元に戻しました": ("Highlight restored", "已恢复高亮"),
    "削除するハイライトが見つかりませんでした。": ("The highlight to remove was not found.", "未找到要删除的高亮。"),
    "● 黄": ("● Yellow", "● 黄"),
    "● 緑": ("● Green", "● 绿"),
    "● 青": ("● Blue", "● 蓝"),
    "● 赤": ("● Red", "● 红"),
    "▰ 墨消し": ("▰ Redact", "▰ 涂黑"),
    "コメント入力…": ("Edit Note…", "编辑评论…"),
    "コメント一覧": ("Comments", "评论列表"),
    "コメント {count} 件": ("Comments ({count})", "{count} 条评论"),
    "コメントはまだありません。": ("No comments yet.", "暂无评论。"),
    "ハイライトのコメント": ("Highlight Comment", "高亮评论"),
    "Enter で適用、Shift+Enter で改行。空欄で適用するとコメントを削除します。": (
        "Enter applies. Shift+Enter inserts a line break. Apply an empty comment to remove it.",
        "按 Enter 应用，按 Shift+Enter 换行。留空后应用可删除评论。",
    ),
    "ハイライトの色を変更できませんでした": ("Could Not Change Highlight Color", "无法更改高亮颜色"),
    "変更するハイライトが見つかりませんでした。": ("The highlight to change was not found.", "未找到要更改的高亮。"),
    "ハイライトの色を変更しました · 保存すると PDF に反映します": (
        "Highlight color changed · Save to update the PDF", "已更改高亮颜色 · 保存后写入 PDF",
    ),
    "コメントを更新しました · 保存すると PDF に反映します": (
        "Comment updated · Save to write it to the PDF", "评论已更新 · 保存后写入 PDF",
    ),
    "ハイライトを追加しました · 右クリックで操作を選択": (
        "Highlight added · Right-click for actions", "已添加高亮 · 右键点击选择操作",
    ),
    "LLMに用語を質問": ("Ask the LLM about this term", "向大语言模型查询术语"),
    "PDFで選んだ語句「{text}」の意味と使われ方を説明してください。": (
        "Explain the meaning and usage of this term or phrase selected in the PDF: “{text}”",
        "请解释从 PDF 选取的词语“{text}”的含义和用法。",
    ),
    "元に戻す": ("Undo", "撤销"),
    "元に戻せませんでした": ("Could Not Undo", "无法撤销"),
    "幅に合わせる": ("Fit Width", "适应宽度"),
    "ページ全体": ("Fit Page", "适应页面"),
    "文書内検索": ("Find in Document", "在文档中搜索"),
    "{count} 件": ("{count} matches", "{count} 条结果"),
    "{page} ページ": ("Page {page}", "第 {page} 页"),
    "検索中…": ("Searching…", "搜索中…"),
    "検索未完了": ("Incomplete", "未完成"),
    "検索を完了できませんでした · {error}": ("Search could not finish · {error}", "搜索未完成 · {error}"),
    "Web リンクを開けませんでした": ("Could not open web link", "无法打开网页链接"),
    "{page} ページ  ·  {snippet}": ("Page {page}  ·  {snippet}", "第 {page} 页  ·  {snippet}"),
    "実行ファイル…": ("Choose CLI…", "选择程序…"),
    "PDF情報を添付": ("Attach PDF information", "附上 PDF 信息"),
    "送信": ("Send", "发送"),
    "編集案を作る": ("Propose Edits", "生成编辑建议"),
    "停止": ("Stop", "停止"),
    "{service} の応答を待っています…": ("Waiting for {service}…", "正在等待 {service} 回复…"),
    "{service} が見つかりません。CLI の導入後に {command} でログインしてください。": (
        "{service} was not found. Install the CLI and sign in with {command}.",
        "未找到 {service}。请安装命令行工具，然后运行 {command} 登录。",
    ),
    "PDF情報は会話の最初に添付。Enter で送信、Shift+Enter で改行。": (
        "PDF information is attached once. Enter sends. Shift+Enter inserts a line break.",
        "每个对话只附上一次 PDF 信息。按 Enter 发送，按 Shift+Enter 换行。",
    ),
    "Windows 実行ファイル": ("Windows executables", "Windows 可执行文件"),
    "すべてのファイル": ("All files", "所有文件"),
    "{service} の実行ファイルを選ぶ": ("Select the {service} executable", "选择 {service} 可执行文件"),
    "{service} の実行ファイルを選んでください。": (
        "Select the {service} executable.", "请选择 {service} 可执行文件。",
    ),
    "あなた": ("You", "你"),
    "編集して再送": ("Edit and resend", "编辑并重新发送"),
    "再送": ("Resend", "重新发送"),
    "{page} ページを添付": ("Page {page} attached", "已附上第 {page} 页"),
    "PDF情報を添付済み": ("PDF information attached", "已附上 PDF 信息"),
    "PDF情報を一部添付": ("Partial PDF information attached", "已附上部分 PDF 信息"),
    "PDFのファイル名とページ数を添付": ("PDF file name and page count attached", "已附上 PDF 文件名和页数"),
    "前回のPDF情報を使用": ("Reused PDF information", "已沿用 PDF 信息"),
    "AIセッションの履歴を読み込めませんでした。": ("Could not load the AI session.", "无法载入 AI 会话。"),
    "AIセッションの履歴を保存できませんでした。": ("Could not save the AI session.", "无法保存 AI 会话。"),
    "AIセッションが見つかりません。再送するとPDF情報を添付し直します。": (
        "The AI session could not be found. Resend to attach the PDF information again.",
        "找不到 AI 会话。重新发送时会再次附上 PDF 信息。",
    ),
    "PDFの編集案を再送するには、編集モードに切り替えてください。": (
        "Switch to Edit Mode to resend the PDF edit request.", "请切换到编辑模式以重新发送 PDF 编辑请求。",
    ),
    "応答が完了してから再送してください。": ("Wait for the reply before resending.", "请等待回复完成后再重新发送。"),
    "投稿を編集して再送": ("Edit and Resend Message", "编辑并重新发送消息"),
    "表示ページの編集情報を添付": ("Attach editing information for this page", "附上当前页的编辑信息"),
    "文字サイズ": ("Text size", "字号"),
    "文字サイズの設定を保存できませんでした": ("Could Not Save Text Size", "无法保存字号设置"),
    "再送するテキストを入力してください。": ("Enter a message to resend.", "请输入要重新发送的消息。"),
    "キャンセル": ("Cancel", "取消"),
    "編集案を再送": ("Resend Edit Request", "重新发送编辑请求"),
    "質問は12,000文字以内にしてください。": ("Keep the message within 12,000 characters.", "消息不得超过 12,000 个字符。"),
    "PDF情報を読み取れませんでした。": ("Could not read the PDF information.", "无法读取 PDF 信息。"),
    "編集案を作るには、編集モードに切り替えてください。": (
        "Switch to Edit Mode to request edits.", "请切换到编辑模式以请求编辑建议。",
    ),
    "編集するPDFを開いてください。": ("Open a PDF to edit.", "请打开要编辑的 PDF。"),
    "この PDF には編集の権限制限があります。": ("Editing is restricted in this PDF.", "此 PDF 限制编辑。"),
    "編集案を作るには添付をオンにしてください。": (
        "Enable the attachment to request edits.", "请开启附件后再请求编辑建议。",
    ),
    "既存の墨消し注釈が付いたページでは本文を編集できません。": (
        "Page text cannot be edited where redaction annotations already exist.", "已有涂黑批注的页面无法编辑正文。",
    ),
    "このページには編集できる行がありません。": ("This page has no editable lines.", "此页没有可编辑的文本行。"),
    "接続エラー": ("Connection Error", "连接错误"),
    "応答を停止しました。": ("Response stopped.", "已停止回复。"),
    "編集モードを離れたため、編集案の適用を取り消しました。": (
        "The proposed edits were canceled after leaving Edit Mode.", "已离开编辑模式，编辑建议已取消。",
    ),
    "文書が変わったため編集案を反映できません。対象ページから作成し直してください。": (
        "The document changed. Request edits again from the target page.", "文档已更改。请在目标页面重新请求编辑建议。",
    ),
    "このページに適用できる編集案はありません。": ("There are no applicable edits for this page.", "没有适用于此页的编辑建议。"),
    "編集案の適用をキャンセルしました。": ("Applying the proposed edits was canceled.", "已取消应用编辑建议。"),
    "{page} ページの {count} 行に編集案を反映しました。": (
        "Applied edits to {count} lines on page {page}.", "已应用对第 {page} 页 {count} 行的编辑。",
    ),
    "{page} ページに {count} 件の変更を適用しました。": (
        "Applied {count} changes on page {page}.", "已在第 {page} 页应用 {count} 项更改。",
    ),
    "{service} の編集案 · {page} ページ": ("{service} Edits · Page {page}", "{service} 编辑建议 · 第 {page} 页"),
    "変更前後を確認してください。適用後は保存するまで元のファイルに反映されません。": (
        "Review the changes before applying. Save the PDF to write them to the file.",
        "请核对修改前后的内容。应用后，保存 PDF 即可将修改写入文件。",
    ),
    "適用": ("Apply", "应用"),
    "行 {line}\n変更前　{before}\n変更後　{after}": (
        "Line {line}\nBefore  {before}\nAfter  {after}", "第 {line} 行\n修改前　{before}\n修改后　{after}",
    ),
    "（削除）": ("(deleted)", "（删除）"),
    "ハイライトの色か墨消しを選び、範囲をドラッグ": (
        "Choose a highlight color or Redact, then drag over the area.", "选择高亮颜色或涂黑，然后拖选范围。",
    ),
    "ドラッグで移動": ("Drag to pan", "拖动以平移"),
    "Ctrl+O で PDF を開く": ("Press Ctrl+O to open a PDF", "按 Ctrl+O 打开 PDF"),
    "墨消ししたい範囲をドラッグ": ("Drag over the area to redact", "拖选要涂黑的范围"),
    "変更する文字をドラッグし、「選択した文字を変更」を押す": (
        "Select text by dragging, then click Replace Selection.", "拖选要修改的文本，然后点击「替换所选文本」。",
    ),
    "文字をドラッグして選択し、Ctrl+C でコピー": ("Drag to select text, then press Ctrl+C to copy.", "拖选文本，然后按 Ctrl+C 复制。"),
    "編集する本文の行をダブルクリック": ("Double-click a line of text to edit it", "双击要编辑的文本行"),
    "文字の上からドラッグして{color}でハイライト": (
        "Start dragging on text to highlight in {color}", "从文字上开始拖动，以{color}高亮",
    ),
    "黄": ("yellow", "黄色"),
    "緑": ("green", "绿色"),
    "青": ("blue", "蓝色"),
    "赤": ("red", "红色"),
    "未保存の変更": ("Unsaved Changes", "未保存的更改"),
    "保存していない変更を保存しますか？": ("Save unsaved changes?", "是否保存未保存的更改？"),
    "保存していない変更を破棄しますか？": ("Discard unsaved changes?", "是否放弃未保存的更改？"),
    "PDF を開く": ("Open a PDF", "打开 PDF"),
    "PDF ファイルを1件ずつドロップしてください。": ("Drop one PDF file at a time.", "请每次拖入一个 PDF 文件。"),
    "暗号化された PDF": ("Encrypted PDF", "已加密的 PDF"),
    "PDF を開けませんでした": ("Could Not Open PDF", "无法打开 PDF"),
    "PDF をここにドロップするか、「開く」を選んでください。": (
        "Drop a PDF here or choose Open.", "将 PDF 拖到此处，或点击「打开」。",
    ),
    "ページを表示できません": ("Could not display the page", "无法显示页面"),
    "編集できません": ("Could Not Edit", "无法编辑"),
    "この場所に編集できる文字がありません。": ("There is no editable text here.", "此处没有可编辑的文本。"),
    "PDF 本文を編集": ("Edit PDF Text", "编辑 PDF 正文"),
    "置き換え後のテキスト": ("Replacement text", "替换后的文本"),
    "文字を変更しました · 保存すると PDF に反映します": (
        "Text updated · Save to write the changes to the PDF", "文本已修改 · 保存后写入 PDF",
    ),
    "「選択した文字を変更」で置換": ("Use Replace Selection to edit", "点击「替换所选文本」进行修改"),
    "Ctrl+C でコピー": ("Press Ctrl+C to copy", "按 Ctrl+C 复制"),
    "{count:,} 文字を選択 · {action}": ("{count:,} characters selected · {action}", "已选中 {count:,} 个字符 · {action}"),
    "選択範囲にコピーできる文字がありません。": ("The selection has no text to copy.", "所选范围内没有可复制的文本。"),
    "クリップボードにコピーできませんでした。": ("Could not copy to the clipboard.", "无法复制到剪贴板。"),
    "コピーしました · チャット欄に Ctrl+V で貼り付け": (
        "Copied · Press Ctrl+V in the chat box to paste", "已复制 · 在聊天框中按 Ctrl+V 粘贴",
    ),
    "墨消し": ("Redacted", "已涂黑"),
    "保存できません": ("Could Not Save", "无法保存"),
    "指定範囲を黒で塗りつぶし、全ページを画像として新しい PDF に保存します。": (
        "The marked areas will be blacked out and all pages will be saved as images in the output PDF.",
        "标记区域将被涂黑，所有页面将以图像形式写入输出 PDF。",
    ),
    "保存先では文字検索、リンク、フォームが使えなくなります。": (
        "Text search, links, and forms will be unavailable in the saved PDF.", "保存后的 PDF 将无法使用文本搜索、链接和表单。",
    ),
    "保存済みの注釈と、墨消し範囲に重なるハイライトのコメントは引き継がれません。": (
        "Previously saved annotations and comments on highlights that overlap redactions will be removed.",
        "已有批注及与涂黑范围重叠的高亮评论将被移除。",
    ),
    "現在開いている PDF を上書きします。確定後は元に戻せません。": (
        "This will overwrite the current PDF. The change cannot be undone.", "这将覆盖当前 PDF，确认后无法撤销。",
    ),
    "保存先にパスワードは設定されません。": ("The saved PDF will have no password.", "保存后的 PDF 将不设密码。"),
    "墨消しを確定": ("Confirm Redaction", "确认涂黑"),
    "保存中…": ("Saving…", "正在保存…"),
    "保存できませんでした": ("Could Not Save", "保存失败"),
    "保存しました · {name}": ("Saved · {name}", "已保存 · {name}"),
    "保存しました": ("Saved", "已保存"),
    "保存先を開き直せませんでした。": ("Could not reopen the saved file.", "无法重新打开已保存的文件。"),
    "印刷できません": ("Could Not Print", "无法打印"),
    "この PDF には印刷の権限制限があります。": ("Printing is restricted in this PDF.", "此 PDF 限制打印。"),
    "印刷設定を開いています…": ("Opening print settings…", "正在打开打印设置…"),
    "印刷キューに送信しました": ("Sent to the print queue", "已发送到打印队列"),
    "印刷をキャンセルしました": ("Printing canceled", "已取消打印"),
    "印刷できませんでした": ("Could Not Print", "打印失败"),
    "言語設定を保存できませんでした": ("Could Not Save Language", "无法保存语言设置"),
    "Ctrl+O   PDF を開く": ("Ctrl+O   Open a PDF", "Ctrl+O   打开 PDF"),
    "Ctrl+F   文書内検索": ("Ctrl+F   Find in document", "Ctrl+F   在文档中搜索"),
    "F3 / Shift+F3   次／前の検索結果": ("F3 / Shift+F3   Next / previous match", "F3 / Shift+F3   下一个／上一个结果"),
    "Ctrl+C   選択した文字やハイライトをコピー": ("Ctrl+C   Copy selected or highlighted text", "Ctrl+C   复制选中或高亮的文本"),
    "Ctrl+V   チャット欄に貼り付け": ("Ctrl+V   Paste in chat", "Ctrl+V   粘贴到聊天框"),
    "Enter   チャット送信": ("Enter   Send chat message", "Enter   发送聊天消息"),
    "Shift+Enter   コメント・チャットで改行": (
        "Shift+Enter   Insert a line break in comments or chat", "Shift+Enter   在评论或聊天中换行",
    ),
    "Ctrl+P   印刷": ("Ctrl+P   Print", "Ctrl+P   打印"),
    "Ctrl++ / Ctrl+− / Ctrl+0   拡大／縮小／全体表示": (
        "Ctrl++ / Ctrl+− / Ctrl+0   Zoom in / out / fit page", "Ctrl++ / Ctrl+− / Ctrl+0   放大／缩小／适应页面",
    ),
    "Page Up / Page Down   上下スクロール": ("Page Up / Page Down   Scroll up / down", "Page Up / Page Down   向上／向下滚动"),
    "F1   この一覧": ("F1   Show shortcuts", "F1   显示快捷键"),
    "Ctrl+V（ハイライト未選択時） / Ctrl+B   次／前のページ": (
        "Ctrl+V (with no highlight selected) / Ctrl+B   Next / previous page",
        "Ctrl+V（未选择高亮时） / Ctrl+B   下一页／上一页",
    ),
    "クリック（移動・テキスト選択） / Ctrl+クリック   Web リンクを開く": (
        "Click (Pan / Select text) or Ctrl+click   Open web link",
        "单击（移动 / 文本选择）或 Ctrl+单击   打开网页链接",
    ),
    "ハイライトの色を選び、文字の上からドラッグ": (
        "Choose a highlight color and start dragging on text", "选择高亮颜色，然后从文字上开始拖动",
    ),
    "ハイライトを右クリックしてコメント入力や用語の質問": (
        "Right-click a highlight to edit its comment or ask about the term", "右键点击高亮以编辑评论或查询术语",
    ),
    "Enter   入力したコメントを適用": (
        "Enter   Apply the comment", "Enter   应用评论",
    ),
    "Ctrl+V   選択したハイライトにコメントを貼り付け": (
        "Ctrl+V   Paste a comment on the selected highlight", "Ctrl+V   粘贴选中高亮的评论",
    ),
    "「コメント一覧」の項目を選ぶと該当箇所へ移動": (
        "Select a comment in Comments to jump to its highlight", "选择评论列表中的项目即可跳转到对应高亮",
    ),
    "選んだ文字を「選択した文字を変更」で置換": ("Select text, then click Replace Selection", "选择文本，然后点击「替换所选文本」"),
    "Ctrl+S / Ctrl+Shift+S   保存／別名で保存": ("Ctrl+S / Ctrl+Shift+S   Save / Save As", "Ctrl+S / Ctrl+Shift+S   保存／另存为"),
    "Ctrl+Z   変更を取り消す": ("Ctrl+Z   Undo changes", "Ctrl+Z   撤销更改"),
    "PDF を開くには正しいパスワードが必要です。": ("Enter the correct password to open this PDF.", "请输入正确的密码以打开此 PDF。"),
    "ページがありません。": ("The PDF has no pages.", "此 PDF 没有页面。"),
    "選択範囲に変更できる文字がありません。": ("The selection has no editable text.", "所选范围内没有可编辑的文本。"),
    "同じ行の中で変更したい文字を選択してください。": ("Select the text to replace within a single line.", "请在同一行内选取要替换的文字。"),
    "この向きの文字は編集できません。": ("Text in this orientation cannot be edited.", "无法编辑此方向的文本。"),
    "墨消しを指定した範囲と重なる行は編集できません。": ("Lines overlapping a redaction cannot be edited.", "无法编辑与涂黑范围重叠的文本行。"),
    "隣の文字と重なっている行は編集できません。": ("Lines overlapping adjacent text cannot be edited.", "无法编辑与相邻文字重叠的文本行。"),
    "置換テキストに表示できない文字があります。": ("The replacement contains unsupported characters.", "替换文本含有无法显示的字符。"),
    "元の行の幅に収まりません。置換する文字数を減らしてください。": (
        "The replacement does not fit the original line. Shorten it and try again.", "替换内容无法放入原行。请缩短后重试。",
    ),
    "元の文字を置換できませんでした。": ("Could not replace the original text.", "无法替换原文。"),
    "ファイルが別のアプリで変更されました。「別名で保存」を使ってください。": (
        "Another app changed the file. Use Save As.", "文件已被其他应用修改。请使用「另存为」。",
    ),
    "編集案の形式を読み取れませんでした。": ("Could not read the format of the proposed edits.", "无法读取编辑建议的格式。"),
    "1回の編集案は12件までです。範囲を絞ってください。": (
        "An edit request can contain up to 12 changes. Narrow the range.", "每次编辑请求最多可包含 12 项更改。请缩小范围。",
    ),
    "リンクを追加\n対象　{text}\nリンク先　{url}": (
        "Add link\nText  {text}\nURL  {url}", "添加链接\n文本　{text}\n网址　{url}",
    ),
    "編集案に有効なリンク対象の文字列がありません。": (
        "The proposal has no valid link text.", "编辑建议中没有有效的链接文本。",
    ),
    "リンク先には有効な HTTP または HTTPS の URL を指定してください。": (
        "Enter a valid HTTP or HTTPS URL.", "请输入有效的 HTTP 或 HTTPS 网址。",
    ),
    "リンクを付ける文字列がこのページに見つかりません。": (
        "The link text was not found on this page.", "在此页中找不到要添加链接的文本。",
    ),
    "リンクを付ける文字列が複数あります。対象を一つに絞ってください。": (
        "The link text appears more than once. Specify a unique target.", "链接文本出现多次。请指定唯一目标。",
    ),
    "墨消しを指定した範囲にリンクを追加できません。": (
        "A link cannot overlap an area marked for redaction.", "链接不能与标记为涂黑的区域重叠。",
    ),
    "指定範囲にはすでにリンクがあります。": (
        "The selected text already contains a link.", "所选文本中已经有链接。",
    ),
    "リンクの範囲が別の変更と重なっています。": (
        "The link overlaps another proposed change.", "链接范围与同一建议中的另一项更改重叠。",
    ),
    "編集案に無効な行が含まれています。": ("The proposed edits contain an invalid line.", "编辑建议包含无效的文本行。"),
    "編集案に無効な行番号が含まれています。": ("The proposed edits contain an invalid line number.", "编辑建议包含无效的行号。"),
    "編集案に複数行または無効な文字が含まれています。": (
        "A replacement contains multiple lines or invalid characters.", "替换内容包含多行或无效字符。",
    ),
    "プリンターに接続できません。": ("Could not connect to the printer.", "无法连接到打印机。"),
    "プリンターの印刷範囲を取得できません。": ("Could not get the printer's printable area.", "无法获取打印机的可打印范围。"),
    "ページをプリンターに送れませんでした。": ("Could not send a page to the printer.", "无法将页面发送到打印机。"),
    "印刷ジョブを開始できませんでした。": ("Could not start the print job.", "无法启动打印任务。"),
    "ページの印刷を開始できませんでした。": ("Could not start printing a page.", "无法开始打印页面。"),
    "ページの印刷を完了できませんでした。": ("Could not finish printing a page.", "无法完成页面打印。"),
    "印刷ジョブを確定できませんでした。": ("Could not finish the print job.", "无法完成打印任务。"),
    "拡張子なしの claude を起動できません。同じフォルダーの claude.cmd を選んでください。": (
        "Could not launch claude without a file extension. Select claude.cmd from the same folder.",
        "无法启动没有扩展名的 claude。请选择同一文件夹中的 claude.cmd。",
    ),
    "claude、claude.exe、claude.cmd、claude.bat のいずれかを選んでください。": (
        "Select claude, claude.exe, claude.cmd, or claude.bat.", "请选择 claude、claude.exe、claude.cmd 或 claude.bat。",
    ),
    "Claude Code からエラーが返りました。": ("Claude Code returned an error.", "Claude Code 返回错误。"),
    "Claude Code の応答を読み取れませんでした。": ("Could not read the Claude Code response.", "无法读取 Claude Code 的回复。"),
    "Codex CLI にログインしてください。端末で codex login を実行できます。": (
        "Sign in to the Codex CLI by running codex login in a terminal.", "请在终端中运行 codex login 以登录 Codex CLI。",
    ),
    "Codex から応答を受け取れませんでした。": ("No response was received from Codex.", "未收到 Codex 的回复。"),
}


def translate(language, key, **values):
    if language != "ja" and key in TRANSLATIONS:
        key = TRANSLATIONS[key][0 if language == "en" else 1]
    return key.format(**values) if values else key


def settings_path():
    local = os.environ.get("LOCALAPPDATA")
    if not local and sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "PDFDesk" / "settings.json"
    return (Path(local) if local else Path.home() / ".config") / "PDFDesk" / "settings.json"


def load_settings(path):
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return settings if isinstance(settings, dict) else {}


def load_language():
    language = load_settings(settings_path()).get("language")
    return language if isinstance(language, str) and language in LANGUAGES else "ja"


def save_language(language):
    save_setting("language", language)


def save_setting(key, value):
    path = settings_path()
    settings = load_settings(path)
    settings[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = NamedTemporaryFile(mode="w", dir=path.parent, prefix="settings-", suffix=".tmp",
                                  encoding="utf-8", delete=False)
    temporary_path = Path(temporary.name)
    try:
        with temporary:
            json.dump(settings, temporary, ensure_ascii=False, indent=2)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)
