/**
 * BizManga 制作事例ページ
 * - 全作品をbook.asahi.com風カードで一覧表示
 * - カテゴリフィルター
 * - クリックで制作事例モーダル（Hero同様の2カラム）
 * - 初期表示は静的カード（build-works.py の出力）。WordPress API のデータが届いたら作り直す（手書きの予備データは持たない）
 */
(function() {
  'use strict';

  var grid = document.getElementById('bmWorksGrid');
  var filterContainer = document.getElementById('bmCategoryFilter');
  if (!grid) return;

  // 個別ページ（/works/{id}）がある作品＝ビルドが書き出した静的カードの作品。WP にあっても個別ページが
  // まだ無い作品（新作で build-works 前など）は、404 へのリンクにせずビズ書庫で開く（Issue #85 のレビュー）
  var STATIC_WORK_IDS = {};
  Array.prototype.forEach.call(grid.querySelectorAll('.bm-works-card[data-build-static][data-work-id]'), function(c) {
    STATIC_WORK_IDS[c.getAttribute('data-work-id')] = true;
  });
  function workHref(id) {
    return STATIC_WORK_IDS[id] ? '/works/' + encodeURIComponent(id) : '/biz-library?manga=' + encodeURIComponent(id);
  }

  // ===== カテゴリ → カテゴリページ slug マップ =====
  // build-works.py の CATEGORY_PAGES と整合させる。
  var CATEGORY_SLUG = {
    '採用': 'recruit',
    '商品紹介': 'product',
    '紹介': 'product',
    '営業': 'sales',
    'ブランド': 'company',
    '集客': 'ad',
    'IP': 'ad',
    '研修': 'training',
    'IR': 'ir'
  };

  // ===== O(1) ルックアップ用マップ =====
  var worksMap = {};
  function rebuildMap(works) {
    worksMap = {};
    works.forEach(function(w) { worksMap[w.id] = w; });
  }

  // ===== ページネーション設定 =====
  var ITEMS_PER_PAGE = 20;
  var currentPage = 1;
  var currentFiltered = [];
  var currentAllWorks = [];
  var currentFilterCategory = null;

  // ===== 静的ビルドカード検出 =====
  // build-works.py で事前レンダリングされた静的カードが存在する場合、
  // 初回レンダリングではそれを温存し、click→モーダル のハンドラだけ付与する。
  // フィルター操作が起きたら通常の動的レンダリングに切り替わる。
  function hasStaticCards() {
    return !!grid.querySelector('[data-build-static]');
  }
  // カードのクリック（静的カード・JSで描くカード共通。どちらも <a class="bm-works-card-link" href="/works/{id}"> を含む）:
  // 普通のクリックはモーダル。Cmd/Ctrl/Shift+クリック・中クリックはリンク本来の動き（新しいタブ・ウィンドウで個別ページ）。
  // 判定は bm-work-modal.js と同じ
  function bindCardClick(card, workId) {
    card.addEventListener('click', function(ev) {
      if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button === 1) return;
      // WP待機中・取得失敗時も、データ未取得の作品は静的詳細ページを開ける。
      if (!worksMap[workId]) return;
      ev.preventDefault();
      openWorkDetail(workId);
    });
  }
  function hydrateStaticCards() {
    var cards = grid.querySelectorAll('[data-build-static]');
    cards.forEach(function(card) {
      var workId = card.getAttribute('data-work-id');
      if (!workId) return;
      bindCardClick(card, workId);
    });
  }
  var staticHydrated = false;

  // ===== カード生成 =====
  function renderWorks(works, filterCategory, page) {
    currentAllWorks = works;
    currentFilterCategory = filterCategory;
    currentPage = page || 1;

    // 初回かつ静的カード存在 & フィルター未適用 → 静的カードを温存
    if (!staticHydrated && hasStaticCards() && !filterCategory) {
      hydrateStaticCards();
      staticHydrated = true;
      buildFilter(works, filterCategory);
      buildPagination(works.length, currentPage);
      return;
    }

    var filtered = works;
    if (filterCategory && filterCategory !== 'すべて') {
      filtered = works.filter(function(w) {
        return w.category === filterCategory;
      });
    }
    currentFiltered = filtered;

    var totalPages = Math.ceil(filtered.length / ITEMS_PER_PAGE);
    if (currentPage > totalPages) currentPage = totalPages || 1;

    var start = (currentPage - 1) * ITEMS_PER_PAGE;
    var pageItems = filtered.slice(start, start + ITEMS_PER_PAGE);

    grid.innerHTML = '';
    var frag = document.createDocumentFragment();
    pageItems.forEach(function(w) {
      var card = document.createElement('article');
      card.className = 'bm-works-card';
      card.dataset.workId = w.id;

      var coverSrc = w.thumbnail || 'https://contentsx.jp/material/manga/' + w.id + '/01.webp';
      var mediaArr = (w.media || []);
      var mediaStrJa = mediaArr.join(' / ');

      var esc = window.bmSanitize ? window.bmSanitize.html : function(s){ return s || ''; };
      // 静的カード（tools/build-works.py の build_card）と同じく個別ページへのリンクで包む（個別ページが無ければビズ書庫）。
      // WP 取得後に作り直しても、新しいタブで開ける・リンクとして読める状態を保つ（Issue #85）
      card.innerHTML =
        '<a href="' + esc(workHref(w.id)) + '" class="bm-works-card-link">' +
          '<div class="bm-works-card-thumb">' +
            '<img src="' + esc(coverSrc) + '" alt="' + esc(w.title_ja) + '" loading="lazy" width="400" height="560">' +
          '</div>' +
          '<div class="bm-works-card-body">' +
            '<span class="bm-works-card-category">' + esc(w.category) + '</span>' +
            '<h3 class="bm-works-card-title">' + esc(w.title_ja) + '</h3>' +
            (w.point ? '<p class="bm-works-card-desc">' + esc(w.point) + '</p>' : '') +
            '<div class="bm-works-card-meta">' +
              (mediaStrJa ? '<span class="bm-works-card-media">' + esc(mediaStrJa) + '</span>' : '') +
            '</div>' +
          '</div>' +
        '</a>';

      bindCardClick(card, w.id);

      frag.appendChild(card);
    });
    grid.appendChild(frag);

    // フィルター構築
    buildFilter(works, filterCategory);

    // ページネーション構築
    buildPagination(filtered.length, currentPage);

  }

  // ===== 一覧の1行目を、追従するフィルター帯（.bm-category-filter）のすぐ下へ戻す =====
  // 送り先の計算（帯が貼り付いているときは帯の実際の高さを差し引く／追従しない画面はヘッダーの下 16px）は
  // 全ページ共通の window.bmScrollBelowSticky（js/bm-nav.js。SPEC §0.6）。
  // grid.scrollIntoView だと1行目がヘッダー＋帯の裏に隠れていた（PR #78 レビュー）。
  //   onlyIfBelow=false: ページ送り（常に送る）
  //   onlyIfBelow=true : 「すべて」・カテゴリページの無いカテゴリのボタン（その場で絞り込む）。
  //                      一覧の途中・下で押したときだけ戻し、一覧より上で押したときは動かさない
  function scrollToGridTop(onlyIfBelow) {
    if (!window.bmScrollBelowSticky) return;
    window.bmScrollBelowSticky(grid, filterContainer, { onlyIfBelow: !!onlyIfBelow });
  }

  function buildPagination(totalItems, activePage) {
    var paginationEl = document.getElementById('bmWorksPagination');
    if (!paginationEl) return;
    var totalPages = Math.ceil(totalItems / ITEMS_PER_PAGE);
    if (totalPages <= 1) { paginationEl.innerHTML = ''; return; }

    var html = '';
    // Previous
    html += '<button class="pg-btn' + (activePage <= 1 ? ' disabled' : '') + '" data-page="' + (activePage - 1) + '">‹ 前へ</button>';

    for (var i = 1; i <= totalPages; i++) {
      if (totalPages > 7 && i > 2 && i < totalPages - 1 && Math.abs(i - activePage) > 1) {
        if (i === 3 || i === totalPages - 2) html += '<span class="pg-ellipsis">…</span>';
        continue;
      }
      html += '<button class="pg-btn' + (i === activePage ? ' active' : '') + '" data-page="' + i + '">' + i + '</button>';
    }

    // Next
    html += '<button class="pg-btn' + (activePage >= totalPages ? ' disabled' : '') + '" data-page="' + (activePage + 1) + '">次へ ›</button>';

    paginationEl.innerHTML = html;

    // イベント
    paginationEl.querySelectorAll('.pg-btn:not(.disabled)').forEach(function(btn) {
      btn.addEventListener('click', function() {
        var page = parseInt(btn.getAttribute('data-page'), 10);
        renderWorks(currentAllWorks, currentFilterCategory, page);
        scrollToGridTop();
      });
    });
  }

  // ===== カテゴリフィルター =====
  function buildFilter(works, activeCategory) {
    if (!filterContainer) return;
    filterContainer.innerHTML = '';

    var categories = {};
    categories['すべて'] = works.length;
    works.forEach(function(w) {
      if (w.category) {
        categories[w.category] = (categories[w.category] || 0) + 1;
      }
    });
    var currentWorks = works;
    Object.keys(categories).forEach(function(cat) {
      var labelJa = cat + '（' + categories[cat] + '）';

      if (cat === 'すべて') {
        // 「すべて」はフィルター解除ボタン（/works に留まる）
        var allBtn = document.createElement('button');
        var isActive = !activeCategory;
        allBtn.className = 'bm-filter-btn' + (isActive ? ' active' : '');
        allBtn.textContent = labelJa;
        allBtn.addEventListener('click', function() {
          renderWorks(currentWorks, null, 1);
          scrollToGridTop(true);
        });
        filterContainer.appendChild(allBtn);
        return;
      }

      var slug = CATEGORY_SLUG[cat];
      if (slug) {
        // カテゴリページがある場合は <a> リンクとして描画（SEO: 個別URL認識のため）
        var link = document.createElement('a');
        link.className = 'bm-filter-btn';
        link.href = '/works/category/' + slug;
        link.textContent = labelJa;
        filterContainer.appendChild(link);
      } else {
        // 未マップのカテゴリは従来通り JS フィルター（保険）
        var fbtn = document.createElement('button');
        fbtn.className = 'bm-filter-btn';
        fbtn.textContent = labelJa;
        fbtn.addEventListener('click', function() {
          renderWorks(currentWorks, cat, 1);
          scrollToGridTop(true);
        });
        filterContainer.appendChild(fbtn);
      }
    });
  }

  // ===== 制作事例モーダル（bm-hero.jsと同じ） =====
  var wdOverlay = document.getElementById('workDetailOverlay');
  var wdClose = document.getElementById('workDetailClose');
  var wdCarousel = document.getElementById('workDetailCarousel');
  var wdDots = document.getElementById('workDetailDots');
  var wdPrev = document.getElementById('workDetailPrev');
  var wdNext = document.getElementById('workDetailNext');
  var wdTitle = document.getElementById('workDetailTitle');
  var wdCategory = document.getElementById('workDetailCategory');
  var wdMedia = document.getElementById('workDetailMedia');
  var wdSpec = document.getElementById('workDetailSpec');
  var wdPoint = document.getElementById('workDetailPoint');
  var wdComment = document.getElementById('workDetailComment');
  var wdLink = document.getElementById('workDetailLink');

  var wdCurrentPage = 0;
  var wdTotalPages = 0;
  var wdLoader = document.getElementById('workDetailLoader');

  function showWdLoader() { if (wdLoader) wdLoader.classList.remove('hidden'); }
  function hideWdLoader() { if (wdLoader) wdLoader.classList.add('hidden'); }

  function openWorkDetail(workId) {
    if (!wdOverlay) return;
    var work = worksMap[workId];
    if (!work) return;
    showWdLoader();
    var titleJa = work.title_ja || '';
    var catJa = work.category || '';

    if (wdTitle) {
      wdTitle.textContent = titleJa;
    }
    if (wdCategory) {
      wdCategory.textContent = catJa;
    }
    /* 全フィールド escM() 済み（XSS対策） */
    var escM = window.bmSanitize ? window.bmSanitize.html : function(s){ return s || ''; };
    if (wdMedia) {
      wdMedia.innerHTML = (work.media || []).map(function(m) {
        return '<li>' + escM(m) + '</li>';
      }).join('');
    }
    if (wdSpec) {
      var spec = work.spec || {};
      // spec.pages(WP手入力の表示文字列)より実galleryの枚数を優先する
      // (BUGS #049/#050と同種。手入力ミスでズレるとスペック表記だけ古いまま残るため)
      var galleryLenForSpec = (work.gallery && work.gallery.length) || 0;
      var pagesV = escM(galleryLenForSpec > 0 ? (galleryLenForSpec + 'P') : (spec.pages || '—'));
      var periodV = escM(spec.period || '—');
      wdSpec.innerHTML =
        '<li>ページ数：' + pagesV + '</li>' +
        '<li>納期：' + periodV + '</li>';
    }
    if (wdPoint) {
      wdPoint.textContent = work.point || '';
    }
    if (wdComment) {
      wdComment.textContent = work.comment || '';
    }
    // 「詳細を見る」→ 個別作品ページ
    if (wdLink) wdLink.href = '/works/' + encodeURIComponent(work.id);

    // gallery実枚数があればwork.pages(WP手入力)より優先する
    // (BUGS #049/#050と同種。手入力が実枚数より多いと壊れたURLをプレビューに表示しかねない)
    var galleryLenForPreview = (work.gallery && work.gallery.length) || 0;
    var previewPages = Math.min(galleryLenForPreview > 0 ? galleryLenForPreview : (work.pages || 5), 5);
    wdTotalPages = previewPages;
    wdCurrentPage = 0;

    if (wdCarousel) {
      wdCarousel.innerHTML = '';
      wdCarousel.style.transform = 'translateX(0)';

      function buildPages(isVertical) {
        var frag = document.createDocumentFragment();
        var hasGallery = work.gallery && work.gallery.length > 0;
        for (var i = 1; i <= previewPages; i++) {
          var img = document.createElement('img');
          if (hasGallery && work.gallery[i - 1]) {
            img.src = work.gallery[i - 1];
          } else {
            img.src = 'https://contentsx.jp/material/manga/' + work.id + '/' + String(i).padStart(2, '0') + '.webp';
          }
          img.alt = (work.title_ja || '') + ' ' + i + 'ページ';
          if (i === 1) {
            img.onload = hideWdLoader;
            img.onerror = hideWdLoader;
          }
          frag.appendChild(img);
        }
        wdCarousel.appendChild(frag);
      }

      // 共通ヘルパーで判定（bm-hero.js / works.js と同ロジック）
      var isVertical = window.bmViewType ? window.bmViewType.isForcedVertical(work) : false;
      if (isVertical) {
        wdCarousel.classList.add('vertical-scroll');
        if (wdCarousel.parentElement) wdCarousel.parentElement.classList.add('has-vertical-scroll');
        wdCarousel.style.transform = '';
        buildPages(true);
        if (wdDots) wdDots.style.display = 'none';
        if (wdPrev) wdPrev.style.display = 'none';
        if (wdNext) wdNext.style.display = 'none';
        // スマホ縦読みは上下2ペインに分割（漫画を読み切らないと詳細に届かない問題の解消）
        if (window.bmWdSplit) window.bmWdSplit.apply();
      } else {
        wdCarousel.classList.remove('vertical-scroll');
        if (wdCarousel.parentElement) wdCarousel.parentElement.classList.remove('has-vertical-scroll');
        buildPages(false);
        if (wdDots) {
          wdDots.style.display = 'flex';
          while (wdDots.firstChild) wdDots.removeChild(wdDots.firstChild);
          for (var j = 0; j < previewPages; j++) {
            var dot = document.createElement('div');
            dot.className = 'work-detail-dot' + (j === 0 ? ' active' : '');
            (function(idx) {
              dot.addEventListener('click', function() { goToPage(idx); });
            })(j);
            wdDots.appendChild(dot);
          }
        }
        if (wdPrev) wdPrev.style.display = '';
        if (wdNext) wdNext.style.display = '';
        // 横読みは従来どおり一体スクロール（前回の縦読みの分割状態を残さない）
        if (window.bmWdSplit) window.bmWdSplit.reset();
      }
    }

    wdOverlay.classList.add('active');
    document.body.style.overflow = 'hidden';
  }

  function goToPage(idx) {
    wdCurrentPage = idx;
    if (wdCarousel) wdCarousel.style.transform = 'translateX(-' + (idx * 100) + '%)';
    if (wdDots) {
      var dots = wdDots.querySelectorAll('.work-detail-dot');
      for (var i = 0; i < dots.length; i++) {
        dots[i].classList.toggle('active', i === idx);
      }
    }
  }

  function closeModal() {
    if (wdOverlay) wdOverlay.classList.remove('active');
    document.body.style.overflow = '';
    hideWdLoader();
    if (window.bmWdSplit) window.bmWdSplit.reset();
  }

  // モーダル操作
  if (wdPrev) wdPrev.addEventListener('click', function() {
    if (wdCurrentPage > 0) goToPage(wdCurrentPage - 1);
  });
  if (wdNext) wdNext.addEventListener('click', function() {
    if (wdCurrentPage < wdTotalPages - 1) goToPage(wdCurrentPage + 1);
  });
  if (wdClose) wdClose.addEventListener('click', closeModal);
  if (wdOverlay) wdOverlay.addEventListener('click', function(e) {
    if (e.target === wdOverlay) closeModal();
  });
  document.addEventListener('keydown', function(e) {
    if (e.key === 'Escape' && wdOverlay && wdOverlay.classList.contains('active')) closeModal();
    if (wdOverlay && wdOverlay.classList.contains('active')) {
      if (e.key === 'ArrowLeft' && wdCurrentPage > 0) goToPage(wdCurrentPage - 1);
      if (e.key === 'ArrowRight' && wdCurrentPage < wdTotalPages - 1) goToPage(wdCurrentPage + 1);
    }
  });

  // ===== スマホ用: 横スワイプでページ切替 =====
  if (wdCarousel) {
    var touchStartX = 0;
    var touchStartY = 0;
    var touchMoved = false;
    var SWIPE_THRESHOLD = 40;
    wdCarousel.addEventListener('touchstart', function(e) {
      if (wdCarousel.classList.contains('vertical-scroll')) return;
      touchStartX = e.touches[0].clientX;
      touchStartY = e.touches[0].clientY;
      touchMoved = false;
    }, { passive: true });
    wdCarousel.addEventListener('touchmove', function(e) {
      touchMoved = true;
    }, { passive: true });
    wdCarousel.addEventListener('touchend', function(e) {
      if (wdCarousel.classList.contains('vertical-scroll')) return;
      if (!touchMoved) return;
      var dx = e.changedTouches[0].clientX - touchStartX;
      var dy = e.changedTouches[0].clientY - touchStartY;
      // 縦スワイプが主体ならページ切替しない
      if (Math.abs(dy) > Math.abs(dx)) return;
      if (dx < -SWIPE_THRESHOLD && wdCurrentPage < wdTotalPages - 1) {
        goToPage(wdCurrentPage + 1);
      } else if (dx > SWIPE_THRESHOLD && wdCurrentPage > 0) {
        goToPage(wdCurrentPage - 1);
      }
    }, { passive: true });
  }

  // ===== 初期表示 =====
  // 静的カード（build-works.py が WP から書き出したもの）をそのまま使い、クリックでモーダルを開けるようにする。
  // モーダルの中身は WP のデータが届いてから（届く前・届かないときは、カードのリンクどおり個別ページ /works/{id} を開く）。
  // 以前はここで手書きの5作品（FALLBACK_WORKS）を使っていたが、題名・ページ数・カテゴリが WP と違い、
  // モーダルの「客先コメント」にお客様の実際のコメントではない仮の文を出していたので撤去した（2026-11-29）。
  // 絞り込み・ページ送りも、WP に無いカテゴリ（プロモーション・創業ストーリー・その他）で5件分作られていた
  if (hasStaticCards()) {
    hydrateStaticCards();
    staticHydrated = true;
  }

  // ===== WP APIデータ到着時に再構築 =====
  window.addEventListener('bm-data-ready', function() {
    var works = window.BM_WORKS_DATA || [];
    if (works.length > 0) {
      rebuildMap(works);
      renderWorks(works, null);
    }
  });
})();
