"""Canonical column URLs shared by page and feed builders."""
from datetime import date, datetime, timedelta, timezone
import re
import sys

from bm_build import API_BASE, safe_slug, safe_ymd
from bm_pricing import normalize_price_text

# The column pages and the RSS feed must list the same articles.
COLUMNS_PER_PAGE = 100
COLUMNS_API = API_BASE + f"/columns?site=bizmanga&per_page={COLUMNS_PER_PAGE}"
# 取りに行くページ数の上限（WP が全ページに同じ中身を返す異常でビルドが止まらないようにするため）
COLUMNS_MAX_PAGES = 50
# 2ページ以上あるとき、一覧がそろうまで取り直す回数の上限
COLUMNS_STABLE_ATTEMPTS = 3


class ColumnsChangedWhilePaging(ValueError):
    """取り直しても記事の並びがそろわない（ビルドの間に記事の公開・非公開が続いた）"""


def _column_ids(columns):
    return [c.get("id") if isinstance(c, dict) else None for c in columns]


def _stable_columns(fetch):
    """複数ページにまたがる一覧を、取得の途中の公開・非公開でずれていないものにする。

    /columns は公開日の新しい順に per_page 件ずつ切るので、1ページ目と2ページ目の取得の間に1件公開されると
    前のページの末尾が次のページの先頭にも出て（二重）、1件非公開になると境目の記事が飛ぶ（抜け）。抜けた記事は
    build-columns.py が「古いファイル」として消し、sitemap と feed からも外れる。
    そこで2ページ以上あるときは、別の _cb を付けて（サーバー側のキャッシュを通さず）取り直し、記事の id の並びが
    2回続けて同じで重複も無いものだけを返す。そろわなければ失敗させる（古いページは消さない）。
    1ページに収まるときは1回の応答なので、ずれは起きず取り直さない。
    """
    import time

    columns = fetch_all_columns(fetch, cache_buster="")
    if not isinstance(columns, list) or len(columns) < COLUMNS_PER_PAGE:
        return columns
    run = int(time.time())
    for attempt in range(1, COLUMNS_STABLE_ATTEMPTS + 1):
        again = fetch_all_columns(fetch, cache_buster=f"{run}-{attempt}")
        if not isinstance(again, list):
            return again
        ids = _column_ids(again)
        if ids == _column_ids(columns) and len(set(ids)) == len(ids):
            return again
        columns = again
    raise ColumnsChangedWhilePaging(
        f"columns: the list changed while paging {COLUMNS_STABLE_ATTEMPTS + 1} times in a row "
        "(posts were published or unpublished during the build); keeping the existing pages")


def fetch_all_columns(fetch, cache_buster=None):
    """コラムの一覧を全ページ取る（fetch は bm_build.fetch_json と同じ呼び方の関数）。

    columns API は per_page を守る（X-WP-Total が件数・X-WP-TotalPages がページ数）。1ページ目だけ取ると
    101件目以降が一覧に入らず、build-columns.py がそのページを「古いファイル」として消し、sitemap と feed からも
    外れる。ページ数の超過は 200 の空配列で返るので、per_page より少ない件数が返ったページで終わる。
    配列でない応答は呼び出し側の require_records に判定させるため、そのまま返す。
    cache_buster を省くと、ページの境目のずれを取り直しで防いだ一覧を返す（_stable_columns）。
    cache_buster を渡すと全ページを1回だけ取る（空でなければ各 URL にその _cb を付ける）。
    """
    if cache_buster is None:
        return _stable_columns(fetch)
    columns = []
    for page in range(1, COLUMNS_MAX_PAGES + 1):
        url = f"{COLUMNS_API}&page={page}"
        if cache_buster:
            url += f"&_cb={cache_buster}"
        batch = fetch(url)
        if not isinstance(batch, list):
            return batch
        columns.extend(batch)
        if len(batch) < COLUMNS_PER_PAGE:
            return columns
    raise ValueError(f"columns: more than {COLUMNS_MAX_PAGES} pages")

def make_slug(column):
    slug = column.get("slug") or ""
    if slug:
        try:
            return safe_slug(slug)
        except ValueError:
            # 公開URLが変わるので黙って切り替えない（Actions の画面に警告を出す）
            print(f"::warning::column {column.get('id')}: slug {slug!r} is not a safe URL; "
                  "falling back to another URL. Fix the slug in WordPress.", file=sys.stderr)
    # 以前はここで題名から固定の slug を引く表（SLUG_MAP）を見ていたが、WP の全コラムに slug があり使われず、
    # 表の行き先の3つは他のコラムの slug と同じで、使われると URL が重なってビルドが止まる作りだったので外した（2026-11-30）
    return safe_slug(f"column-{column['id']}")


def column_modified_ymd(column, today=None):
    """コラムの更新日（YYYY-MM-DD）。記事ページ（dateModified 等）・sitemap の lastmod・RSS の並び順で共通に使う。

    WP の modified_ymd は次の場合に信用せず、公開日（date_ymd）にする:
      - 公開日より前（予約投稿などで公開前に保存した日が入る。sitemap が公開日より前の lastmod を出していた、Issue #86）
      - 今日（WP 側で全記事の更新日が一括で「今日」になることがあるため。翌日のビルドで反映される）。
        「今日」は日本時間で数える（GitHub のランナーは UTC で、03:00 JST のビルドでは前日扱いがずれるため）
    """
    published = safe_ymd(column.get("date_ymd"))
    modified = safe_ymd(column.get("modified_ymd"))
    today = today or datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    if modified and modified != today and modified >= published:
        return modified
    return published


def normalize_brand_text(text, *, prices=True):
    """ブランド方針に沿ってWP由来テキストを正規化する（冪等）。
    - AI混在比率表現（「人間7割×AI3割」「人間7割・AI3割」「ハイブリッド制作」等）→「独自の制作メソッド」
      （方針: 比率系コピー禁止。memory feedback_no_ai_ratio_copy）
      区切りは「×」「x」「X」のほか「・」も同じ扱い（Issue #86: 「・」の表記だけ素通りしていた）
    - 旧料金コピー → 現行基本料金25,740円〜（税抜・原稿料別途）
    WP本文がマスターのままでも、ビルド時に公開HTMLを方針準拠へ正規化する。
    コラムの抜粋を出すところ（一覧のカード・注目記事・詳細・feed.xml）は必ずここを通す（2026-11-30 まで注目記事と
    feed.xml は料金の置き換えだけで、比率の表現が素通りしていた）。
    """
    if not text:
        return text
    text = re.sub(r'「人間7割[×xX・]AI3割」のハイブリッド制作体制', '独自の制作メソッド', text)
    text = re.sub(r'「人間7割[×xX・]AI3割」のハイブリッド制作', '独自の制作メソッド', text)
    text = re.sub(r'「人間7割[×xX・]AI3割」のハイブリッド', '独自の制作メソッド', text)
    text = re.sub(r'「人間7割[×xX・]AI3割」の体制', '独自の制作メソッド', text)
    text = re.sub(r'「人間7割[×xX・]AI3割」', '独自の制作メソッド', text)
    text = re.sub(r'人間7割[×xX・]AI3割のハイブリッド制作体制', '独自の制作メソッド', text)
    text = re.sub(r'人間7割[×xX・]AI3割のハイブリッド制作', '独自の制作メソッド', text)
    text = re.sub(r'人間7割[×xX・]AI3割のハイブリッド', '独自の制作メソッド', text)
    text = re.sub(r'人間7割[×xX・]AI3割の体制', '独自の制作メソッド', text)
    text = re.sub(r'人間7割[×xX・]AI3割', '独自の制作メソッド', text)
    text = re.sub(r'7割人間・3割AI', '独自の制作メソッド', text)
    text = re.sub(r'人の手7割[×xX・]AI3割のハイブリッド制作', '独自の制作メソッド', text)
    text = re.sub(r'人の手7割[×xX・]AI3割', '独自の制作メソッド', text)
    return normalize_price_text(text) if prices else text
