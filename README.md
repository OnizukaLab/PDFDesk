# PDFDesk

Windows 11 x64 用の PDF ビューアー兼エディターです。ドラッグ＆ドロップ、文書内検索、4色のハイライト、墨消し、印刷ができます。右ペインから Codex と Claude Code を呼び出せます。

## Windows へのインストール

1. [Releases](https://github.com/OnizukaLab/PDFDesk/releases/latest) を開き、**Assets** の `PDFDesk-Setup-0.1.0-x64.exe` をダウンロードします。非公開リポジトリへのアクセス権が必要です。
2. ダウンロードしたファイルをダブルクリックし、セットアップ画面でインストールを進めます。既定の保存先は `%LOCALAPPDATA%\Programs\PDFDesk` です。管理者権限は不要です。
3. スタートメニューから **PDFDesk** を開くか、セットアップの最後に **PDFDesk** を起動します。開きたい PDF をウィンドウにドロップできます。

更新するときは、PDFDesk を閉じてから新しいセットアップを実行します。アンインストールは **設定 → アプリ → インストールされているアプリ → PDFDesk** から行えます。

セットアップは未署名です。ファイルの SHA-256 は Releases の記載と比較できます。

```powershell
Get-FileHash -Algorithm SHA256 .\PDFDesk-Setup-0.1.0-x64.exe
```

## 使い方

| 操作 | 使い方 |
| --- | --- |
| 検索 | `Ctrl+F` で左ペインを開き、結果をクリックして一致箇所に移動します。 |
| ページ移動 | 下端で下に、上端で上にスクロールすると隣のページへ移動します。 |
| テキストのコピー | **テキスト選択**で文字をドラッグし、`Ctrl+C` でコピーします。 |
| 本文の編集 | **編集**を選び、置き換える行をダブルクリックします。テキスト層がある横書きの PDF が対象です。 |
| ハイライト | ツールバーの黄・緑・青・赤を選び、範囲をドラッグします。 |
| 墨消し | **墨消し**で範囲を指定し、保存時に確定します。元の PDF を残すには **別名で保存**を選びます。 |
| 保存・印刷 | `Ctrl+S` で上書き、`Ctrl+Shift+S` で別名保存、`Ctrl+P` で印刷します。 |
| 拡大・縮小 | `Ctrl`＋マウスホイール、または下の倍率ボタンを使います。 |
| ショートカット一覧 | **ヘルプ → ショートカット一覧**、または `F1` で開きます。 |

墨消しを含む保存では全ページを画像として書き出します。保存先では元の文字を検索・コピーできず、リンクや入力フォームも使えません。ハイライトのみの保存では文字と標準の PDF 注釈を保持します。

### AI チャット

PDF の閲覧・編集はローカルで動作します。AI 機能を使う場合は、対象の CLI を個別にインストールし、ログインしてください。

- **Codex** は [Codex CLI](https://developers.openai.com/codex/cli) にログインして使います。
- **Claude Code** は [Claude Code CLI](https://code.claude.com/docs/en/setup) にログインして使います。自動検出されない場合は、右ペインの **実行ファイル…** から `claude.exe`、`claude.cmd`、または `claude` を選びます。

両方のチャットで `Shift+Enter` を押すと送信できます。「表示ページのテキストを添付」は初期状態でオンです。オンのまま送信すると、質問と一緒に表示中のページから抽出したテキストが選択中のサービスに渡ります。

PDF 本文を修正したい場合は、指示を書いて **編集案を作る** を押します。AI が表示ページの行の置換を提案します。変更前後を確認し、**適用**を押してから保存します。適用した編集案は `Ctrl+Z` で一括して取り消せます。

## ソースからビルド

Windows x64、Python 3.12 x64、[Inno Setup](https://jrsoftware.org/inno-setup/downloads) 6.7 以降が必要です。PowerShell でリポジトリのルートを開きます。

```powershell
.\build.ps1 -InnoCompiler 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe'
```

インストーラーは `dist` に生成されます。依存関係とそのソースは [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt) に掲載しています。
