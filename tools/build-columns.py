#!/usr/bin/env python3
"""
BizManga コラム静的HTMLビルダー

WP API `/columns` からコラム記事を取得し、以下を自動生成する:
  1. column/{slug}.html 個別ページを生成（SEOフレンドリーURL）
  2. column.html 内の <!-- BUILD:COLUMN_GRID --> マーカー間に静的カードを展開
     （一覧はこれが正。静的カードがあればブラウザ側で WP から作り直さないので、新しい記事は次のビルド後に一覧へ出る）
  3. sitemap.xml に個別コラムURLを追加
  4. column.html head に ItemList JSON-LD を挿入

使い方:
    cd BizManga
    python3 tools/build-columns.py

実行タイミング:
    - WordPress でコラムを追加・更新した後
    - 日次の定期実行（GitHub Actions）
"""

import html
import pathlib
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from bm_build import API_BASE, SITE_URL
from bm_build import (
    fetch_json, output_batch, put_sitemap_block, remove_file, render_template,
    replace_block, require_records, safe_ymd, script_json, write_text,
)
from bm_content import COLUMNS_API, column_modified_ymd, fetch_all_columns, make_slug, normalize_brand_text
from bm_html import _Sanitizer
from bm_pricing import normalize_price_html, normalize_price_text, write_browser_script

# WP excerpt が誤っているコラムの description override (再ビルド時の上書き対策)
DESC_OVERRIDES = {
    "business-manga-production-guide": "ビジネスマンガ制作の完全ガイド。企画ヒアリング・シナリオ設計・ネーム・作画・修正・納品の7ステップと、業界相場40,000〜100,000円/ページに対するビズマンガ1ページ25,740円〜（税抜・原稿料別途）の透明料金体系を解説。発注前に読むべき完全マニュアル。",
}


API_LIST = COLUMNS_API
API_SINGLE = API_BASE + '/columns/{id}'
SITE = SITE_URL
ROOT = pathlib.Path(__file__).resolve().parent.parent
TEMPLATE_PATH = ROOT / "tools" / "templates" / "column-detail.html.tpl"
COLUMN_DIR = ROOT / "column"

DETAIL_FETCH_WORKERS = 5

def esc(s):
    return html.escape(str(s if s is not None else ""), quote=True)


# 編集者が末尾に書いたサイト名（「｜ビズマンガ」「｜ContentsX」など）。サイト名はテンプレートが付けるので外す
SITE_NAME_TAIL = re.compile(r"(?:\s*[|｜]\s*(?:コラム|ビズマンガ|BizManga|Contents ?X|イチオシ採用))+\s*$", re.IGNORECASE)


def plain_text(value):
    """WP の入力欄の値を1行の文字列にする（タグを外し、保存時に &lt; などへ変わった文字を戻し、空白をまとめる）。
    先に1000字で切る（どの欄も検索結果に出るのは百数十字。極端に長い値で正規表現が遅くなりビルドが止まるのを防ぐ）"""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", (value or "")[:1000])).split())


def sanitize_content_html(raw):
    """WP本文HTMLをallowlistでサニタイズし、ブランド方針で正規化して返す。"""
    if not raw:
        return ""
    p = _Sanitizer()
    p.feed(raw)
    p.close()
    # 料金文言がstrong等で分かれていても揃える。タグ・URLは変更しない。
    return normalize_brand_text(normalize_price_html("".join(p.out)), prices=False)


def fetch_columns():
    # 全ページを取る（1ページ目だけだと 101 件目以降のページを「古いファイル」として消してしまう。bm_content.fetch_all_columns）
    return require_records(fetch_all_columns(fetch_json), label="columns")


def fetch_column_detail(col_id):
    return fetch_json(API_SINGLE.format(id=col_id))


def estimate_readtime(text):
    """本文文字数から日本語読了時間を推定 (600字/分、最小3分)"""
    if not text:
        return 3
    plain = re.sub(r"<[^>]+>", "", text)
    plain = re.sub(r"\s+", "", plain)
    minutes = max(3, round(len(plain) / 600))
    return minutes


H2_PATTERN = re.compile(r"<h2(\s[^>]*)?>(.*?)</h2>", re.DOTALL | re.IGNORECASE)

# テンプレートの共通の「本記事の参考文献・出典」（<aside class="bm-col-static-refs">）と、本文がすでに持つ参考文献の節。
# 本文に参考文献の見出し（h2〜h4。または「参考文献」「参考資料」だけのリンクの無い段落）がある記事では共通の節の見出しと文献リストを外す
# （数値の但し書きは残す。keep_only_refs_note）
# （以前は全記事に付け、本文の節と2つ並んでいた。2026-11-30 時点で real-estate-manga-ad・manga-production-cost）。
# 見出しは文字の全体で見る（下の OWN_REFS_*）
REFS_ASIDE = re.compile(r'[ \t]*<aside class="bm-col-static-refs"[^>]*>.*?</aside>[ \t]*\n?', re.DOTALL)
# 見出しの文字（タグを外し、文字参照を戻し、空白をまとめたもの）の全体が「参考文献」「参考資料」「出典」か、その組み合わせ
# （「参考文献・出典」「出典／参考資料」「参考文献と出典」など3語まで）のときだけ当てる。前後の記号・かっこ（■【】：など）、
# 先頭の番号（「1.」「（3）」）、前の「本記事の」「主な」、後の「一覧」は許す。以前は一部だけで見ていたので
# 「営業の参考資料の作り方」のような普通の見出しでも外し、[^<]* で見ていたので <h2><strong>参考文献</strong></h2> を取りこぼした。
# 中身が500字を超える見出し・段落は見ない（参考文献の見出しではない。長い段落を何度も読み直さないため）
OWN_REFS_BLOCK = re.compile(r"<(h[2-4]|p)\b[^>]*>(.{0,500}?)</\1\s*>", re.DOTALL | re.IGNORECASE)
OWN_REFS_EDGE = " ■□◆◇●○◎▼▽▶▷►★☆※・#＃―─—【】［］[]「」『』〔〕（）()〈〉《》＜＞:："
OWN_REFS_NUMBER = re.compile(r"\d{1,2}[.．、)）]?")
OWN_REFS_LEAD = re.compile(r"(?:本記事|この記事|当記事|本稿)の|主な|主要")
OWN_REFS_SEP = re.compile(r"\s*(?:[・･/／、,，&＆]|と|および|及び)\s*|\s+")
OWN_REFS_WORDS = {"参考文献", "参考資料", "出典"}
# 飛び先の目印だけの <a id="..."></a> はリンクではない（href のある <a> だけを見る）
OWN_REFS_LINK = re.compile(r"<a\b[^>]*\shref\s*=", re.IGNORECASE)


def references_label_words(text):
    """見出しの文字の全体が参考文献の見出しなら、使われている語（「参考文献」「参考資料」「出典」）を返す。違えば空の集合"""
    label = text.strip(OWN_REFS_EDGE)
    number = OWN_REFS_NUMBER.match(label)
    if number:
        label = label[number.end():].strip(OWN_REFS_EDGE)
    lead = OWN_REFS_LEAD.match(label)
    if lead:
        label = label[lead.end():].strip(OWN_REFS_EDGE)
    if label.endswith("一覧"):
        label = label[:-2].strip(OWN_REFS_EDGE)
    words = OWN_REFS_SEP.split(label)
    return set(words) if len(words) <= 3 and set(words) <= OWN_REFS_WORDS else set()


def has_own_references(content_html):
    for block in OWN_REFS_BLOCK.finditer(content_html or ""):
        words = references_label_words(plain_text(block.group(2)))
        if block.group(1).lower() == "p":
            # 段落は「参考文献」「参考資料」を含むものだけ（「出典」だけの段落は図や表の出典の書き出しのこともある）。
            # リンクのある段落は当てない（<p><a href="/download">参考資料</a></p> のような資料ダウンロードへの案内で、
            # 参考文献の節ではない。当てると共通の文献リストが外れ、記事のどこにも参考文献が無くなる）
            if OWN_REFS_LINK.search(block.group(2)):
                continue
            words &= {"参考文献", "参考資料"}
        if words:
            return True
    return False
H2_ID_ATTR = re.compile(r'\bid\s*=\s*"([^"]+)"', re.IGNORECASE)


def build_toc_and_inject_ids(content_html):
    """
    本文HTMLの <h2> を走査して:
      - 各見出しに id="sec-N" を付与（既存idは尊重）
      - 目次HTMLを生成

    h2 が 2 つ未満なら目次は出さない（""を返す）。
    Returns: (toc_html, content_with_ids)
    """
    if not content_html:
        return "", content_html or ""

    matches = list(H2_PATTERN.finditer(content_html))
    if len(matches) < 2:
        return "", content_html

    items = []
    pieces = []
    last_end = 0

    for i, m in enumerate(matches, start=1):
        attrs = m.group(1) or ""
        inner = m.group(2) or ""
        existing = H2_ID_ATTR.search(attrs)
        if existing:
            sec_id = existing.group(1)
            new_h2 = m.group(0)  # idがあるならそのまま
        else:
            sec_id = f"sec-{i}"
            new_h2 = f'<h2{attrs} id="{sec_id}">{inner}</h2>'

        toc_text = re.sub(r"<[^>]+>", "", inner).strip()
        if not toc_text:
            continue

        items.append((sec_id, toc_text))
        pieces.append(content_html[last_end:m.start()])
        pieces.append(new_h2)
        last_end = m.end()

    pieces.append(content_html[last_end:])
    content_with_ids = "".join(pieces)

    if len(items) < 2:
        return "", content_html

    li_html = "".join(
        f'        <li><a href="#{esc(sid)}">{esc(text)}</a></li>\n'
        for sid, text in items
    )
    toc_html = (
        '      <nav class="bm-col-toc" aria-label="この記事の目次">\n'
        '        <p class="bm-col-toc-label">この記事の目次</p>\n'
        '        <ol class="bm-col-toc-list">\n'
        f'{li_html}'
        '        </ol>\n'
        '      </nav>\n'
    )
    return toc_html, content_with_ids


def build_card(c, *, featured=False):
    """一覧カード1枚。featured=True は特集記事と同じ記事のカード（bm-column-card--featured）。
    PC は特集枠があるので CSS で隠し、特集枠を隠すスマホ（〜768px）でだけ一覧の先頭に見せる。"""
    slug = make_slug(c)
    thumb = c.get("thumbnail") or f"{SITE}/material/images/og/og-index.webp"
    title_ja = normalize_price_text(c.get("title_ja", ""))
    category = c.get("category") or "その他"
    excerpt = normalize_brand_text(c.get("excerpt_ja", ""))
    date = c.get("date", "")
    readtime = c.get("_readtime", 5)
    detail_url = f"/column/{slug}"

    cat_html = (
        f'<span class="bm-column-card-cat">{esc(category)}</span>' if c.get("category") else ""
    )
    card_class = "bm-column-card bm-column-card--featured" if featured else "bm-column-card"
    return (
        f'      <a class="{card_class}" href="{esc(detail_url)}" data-category="{esc(category)}">\n'
        f'        <div class="bm-column-card-img">\n'
        f'          <img src="{esc(thumb)}" alt="{esc(title_ja)}" loading="lazy" width="400" height="225">\n'
        f'        </div>\n'
        f'        <div class="bm-column-card-body">\n'
        f'          {cat_html}\n'
        f'          <h3 class="bm-column-card-title">{esc(title_ja)}</h3>\n'
        f'          <p class="bm-column-card-excerpt">{esc(excerpt)}</p>\n'
        f'          <div class="bm-column-card-meta">\n'
        f'            <span class="bm-column-card-readtime">{readtime}分</span>\n'
        f'            <time class="bm-column-card-date">{esc(date)}</time>\n'
        f'          </div>\n'
        f'        </div>\n'
        f'      </a>\n'
    )


def update_column_html(columns):
    p = ROOT / "column.html"
    s = p.read_text(encoding="utf-8")

    # Featured = 最新1件 (日付降順の先頭)
    featured = columns[0] if columns else None
    rest = columns[1:] if featured else columns

    # 一覧はこの静的カードが正（静的カードがあればブラウザ側で WP から作り直さない。Issue #85 / #74）。
    # スマホは特集枠を CSS で隠すので、特集の記事も先頭に置き、PC だけ CSS で隠す
    cards = (build_card(featured, featured=True) if featured else "") + "".join(build_card(c) for c in rest)
    start = "<!-- BUILD:COLUMN_GRID -->"
    end = "<!-- /BUILD:COLUMN_GRID -->"
    block = f"{start}\n{cards}      {end}"
    s, _ = replace_block(s, start, end, block, required=True)

    # Featured + カテゴリ一覧をJSONで埋め込む (bm-column-filter.jsが読む)
    cat_counts = {}
    for c in columns:
        k = c.get("category") or "その他"
        cat_counts[k] = cat_counts.get(k, 0) + 1
    # カテゴリ一覧は件数降順、"その他"は末尾
    sorted_cats = sorted(
        [{"name": k, "count": v} for k, v in cat_counts.items()],
        key=lambda x: (x["name"] == "その他", -x["count"]),
    )
    data_payload = {
        "total": len(columns),
        "categories": sorted_cats,
        "featured": {
            "slug": make_slug(featured),
            "title": normalize_price_text(featured.get("title_ja", "")),
            "excerpt": normalize_brand_text(featured.get("excerpt_ja", "")),
            "thumbnail": featured.get("thumbnail") or f"{SITE}/material/images/og/og-index.webp",
            # 一覧のカード（build_card）と同じく分類なしは「その他」。食い違うと「その他」の絞り込みで特集が消える
            "category": featured.get("category") or "その他",
            "date": featured.get("date", ""),
            "readtime": featured.get("_readtime", 5),
        } if featured else None,
    }
    data_tag = (
        '<script type="application/json" id="bm-column-data">\n'
        + script_json(data_payload, indent=2)
        + "\n</script>"
    )
    s, _ = replace_block(s, '<script type="application/json" id="bm-column-data">', "</script>", data_tag, required=True)

    # ItemList JSON-LD
    ld = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": "BizManga コラム一覧",
        "numberOfItems": len(columns),
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": i,
                "url": f"{SITE}/column/{make_slug(c)}",
                "name": normalize_price_text(c.get("title_ja") or str(c["id"])),
            }
            for i, c in enumerate(columns, start=1)
        ],
    }
    ld_tag = (
        '<script type="application/ld+json" id="column-itemlist-ld">\n'
        + script_json(ld, indent=2)
        + "\n</script>"
    )
    s, _ = replace_block(s, '<script type="application/ld+json" id="column-itemlist-ld">', "</script>", ld_tag, required=True)

    write_text(p, s)
    print(f"Updated {p}")


# 共通の参考文献の見出しと文献の項目（テンプレートでは1行に1つ）。数値の但し書き（REFS_NOTE_MARK を含む最後の項目）は含めない
REFS_NOTE_MARK = "自社実績調査"
REFS_COMMON_LINES = re.compile(
    r'^[ \t]*(?:<h2 class="bm-col-static-refs-title">.*</h2>|<li>(?:(?!' + REFS_NOTE_MARK + r').)*</li>)[ \t]*\n',
    re.MULTILINE)


def keep_only_refs_note(page):
    """本文に参考文献の節がある記事: 共通の参考文献の見出しと文献は外し、数値の但し書きだけを同じ枠に残す。

    但し書き（記事中の数値は自社実績調査に基づく）は本文の参考文献に無い内容なので消さない。
    class はテンプレートのまま使う（CSS は変えない）。但し書きだけを残せない形のときは、黙って消さずに止める。
    """
    found = REFS_ASIDE.search(page)
    if not found:
        raise ValueError("column-detail.html.tpl: the common references <aside> was not found")
    aside = REFS_COMMON_LINES.sub("", found[0])
    if len(re.findall(r"<li\b", aside)) != 1 or REFS_NOTE_MARK not in aside or "<h2" in aside:
        raise ValueError("column-detail.html.tpl: could not keep only the numbers note in the common references <aside>")
    aside = aside.replace('aria-label="参考文献"', 'aria-label="本記事の数値について"', 1)
    return page[:found.start()] + aside + page[found.end():]


def build_detail_page(col, detail_data, template):
    slug = make_slug(col)
    title_ja = normalize_price_text(col.get("title_ja") or slug)
    thumb = col.get("thumbnail") or f"{SITE}/material/images/og/og-index.webp"
    # og:image:width/height は、サイト共通の OG 画像（1200x630）を使うときだけ出す。WP のアイキャッチ（2026-11-30 時点で
    # 全50本が 1024x569〜576）にも 1200x630 と申告していた。寸法を出さなければ SNS 側が実寸を読む（制作事例と同じ。build-works.py）。
    # 構造化データの ImageObject には寸法を書かない（画像ごとに違い、テンプレートでは分からないため）
    og_image_size = "" if col.get("thumbnail") else (
        '  <meta property="og:image:width" content="1200">\n'
        '  <meta property="og:image:height" content="630">\n')
    category = col.get("category") or ""
    date = col.get("date") or ""
    date_ymd = safe_ymd(col.get("date_ymd"))
    # 更新日の決め方は sitemap・RSS と共通（「今日」や公開日より前の WP 更新日は使わない）
    modified_ymd = column_modified_ymd(col)
    excerpt = normalize_brand_text(col.get("excerpt_ja") or "")
    # WP本文はXSS対策でallowlistサニタイズ＋ブランド方針で正規化（SPEC §15.1 S1）
    content = sanitize_content_html(detail_data.get("content") or "")

    # 検索結果・SNS 向けのタイトルと説明文は、WP の「SEOタイトル」「SEO説明文」を優先する
    # （空なら記事タイトル・抜粋。見出し h1・構造化データの headline・パンくずは記事タイトルのまま）
    seo_title = SITE_NAME_TAIL.sub("", normalize_brand_text(plain_text(col.get("seo_title")))) or title_ja
    seo_desc = normalize_brand_text(plain_text(col.get("seo_description")))

    # 人が書いた説明文（SEO説明文 > 個別の上書き）は長めに残す
    written = seo_desc or DESC_OVERRIDES.get(slug)
    if written:
        description = written[:200]
    else:
        raw_desc = re.sub(r"<[^>]+>", "", excerpt or content).replace("\n", " ").strip()
        description = (raw_desc or f"{title_ja}｜ビズマンガ コラム")[:150]

    cat_html = (
        f'<span class="bm-col-static-cat">{esc(category)}</span>' if category else ""
    )
    hero_html = ""
    if thumb:
        hero_html = (
            f'<figure class="bm-col-static-hero">'
            f'<img src="{esc(thumb)}" alt="{esc(title_ja)}" loading="eager">'
            f'</figure>'
        )

    toc_html, content_with_ids = build_toc_and_inject_ids(content)

    replacements = {
        "{{slug}}": esc(slug),
        "{{title_ja}}": esc(title_ja),
        "{{seo_title}}": esc(seo_title),
        "{{description}}": esc(description),
        "{{thumbnail}}": esc(thumb),
        "{{og_image_size}}": og_image_size,
        "{{category}}": esc(category),
        "{{category_html}}": cat_html,
        "{{date}}": esc(date),
        "{{date_ymd}}": esc(date_ymd),
        "{{modified_ymd}}": esc(modified_ymd),
        "{{url}}": f"{SITE}/column/{slug}",
        "{{hero_html}}": hero_html,
        "{{toc_html}}": toc_html,
        "{{content_html}}": content_with_ids,
    }

    page = render_template(template, replacements)
    if has_own_references(content):
        page = keep_only_refs_note(page)
    return page


def _fetch_detail_safe(column):
    try:
        return column, fetch_column_detail(column["id"]), None
    except Exception as e:
        return column, None, e


def generate_details(columns):
    if not TEMPLATE_PATH.exists():
        print(f"ERROR: template not found: {TEMPLATE_PATH}", file=sys.stderr)
        sys.exit(1)
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    COLUMN_DIR.mkdir(exist_ok=True)

    with ThreadPoolExecutor(max_workers=DETAIL_FETCH_WORKERS) as executor:
        results = list(executor.map(_fetch_detail_safe, columns))

    failures = [str(c["id"]) for c, detail, err in results if err is not None or not isinstance(detail, dict)]
    if failures:
        raise RuntimeError("Column detail fetch failed: " + ", ".join(failures))
    require_records([{"id": make_slug(c)} for c in columns], label="column slugs")
    current_slugs = set()
    written = 0
    for c, detail, err in results:
        slug = make_slug(c)
        current_slugs.add(slug)
        c["_readtime"] = estimate_readtime(detail.get("content", ""))
        out = build_detail_page(c, detail, template)
        write_text(COLUMN_DIR / f"{slug}.html", out)
        print(f"  Generated column/{slug}.html")
        written += 1

    removed = 0
    for existing in COLUMN_DIR.glob("*.html"):
        if existing.stem == "index":
            continue
        if existing.stem not in current_slugs:
            remove_file(existing)
            removed += 1

    print(f"Generated {written}/{len(columns)} column pages, removed {removed} stale files")


def update_sitemap(columns):
    p = ROOT / "sitemap.xml"
    s = p.read_text(encoding="utf-8")

    # ブロック（BUILD:COLUMNS）は今ある位置で差し替える（bm_build.put_sitemap_block。以前は消して末尾に付け直していて、
    # 制作事例のビルドと交互に動くたびに順番だけが入れ替わっていた）
    entries = []
    for c in columns:
        slug = make_slug(c)
        # lastmod はWP側の実更新日のみ使う。ビルド日を書くと「全記事毎日更新」という
        # 嘘のシグナルになり、Googleがsitemapのlastmodを信用しなくなる(2026-06-12)
        # 記事ページの dateModified と同じ決め方にする（公開日より前の WP 更新日は使わない、Issue #86）
        modified = column_modified_ymd(c)
        lastmod_line = f"    <lastmod>{modified}</lastmod>\n" if modified else ""
        entries.append(
            "  <url>\n"
            f"    <loc>{SITE}/column/{slug}</loc>\n"
            f"{lastmod_line}"
            "    <changefreq>monthly</changefreq>\n"
            "    <priority>0.6</priority>\n"
            "  </url>"
        )
    block = (
        "  <!-- BUILD:COLUMNS (auto-generated by tools/build-columns.py) -->\n"
        + "\n".join(entries)
        + "\n  <!-- /BUILD:COLUMNS -->\n"
    )
    s = put_sitemap_block(s, "COLUMNS", block)
    write_text(p, s)
    print(f"Updated {p}")


def _build():
    write_browser_script()
    try:
        columns = fetch_columns()
    except Exception as e:
        print(f"ERROR fetching columns: {e}", file=sys.stderr)
        sys.exit(1)

    # 0件は fetch_columns() が拒否する（既存ページを消さないため）
    print(f"Total columns from WP: {len(columns)}")

    # 順序: detail生成 (readtimeを記録) → column.html 更新 → sitemap
    generate_details(columns)
    update_column_html(columns)
    update_sitemap(columns)
    print("Done.")


def main():
    with output_batch(ROOT):
        return _build()


if __name__ == "__main__":
    main()
