/**
 * BizManga — 制作事例モーダル（静的ページ用の汎用モジュール）
 *
 * 用途:
 *   /works/category/{slug} のような静的生成ページで、カードクリック時に
 *   works.html / index.html と同じ「制作事例モーダル」を開く。
 *   モーダル内の「詳細を見る」ボタンから個別作品ページ /works/{id} へ遷移させる。
 *
 * データ供給:
 *   1. ページ内の <script type="application/json" id="bmWorksModalData"> （ビルド時埋め込み）
 *   2. window.BM_WORKS_DATA（bm-wp-api.js が読み込まれているページのみ・後着で上書き）
 *   静的ページはWP APIを叩かなくても即座にモーダルが開くよう 1 を正とする。
 *
 * 前提:
 *   - ページに works.html と同じ id 群のモーダルHTMLがあること（無ければ何もしない）
 *   - 縦読み/見開きの判定は window.bmViewType に委譲する（BUGS.md #012/#013 の再発防止）
 *
 * 公開API: window.bmWorkModal = { open, close, setWorks }
 */
(function() {
  'use strict';

  var wdOverlay = document.getElementById('workDetailOverlay');
  if (!wdOverlay) return;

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
  var wdLoader = document.getElementById('workDetailLoader');

  var wdCurrentPage = 0;
  var wdTotalPages = 0;

  function esc(s) {
    return window.bmSanitize ? window.bmSanitize.html(s) : (s || '');
  }
  function showLoader() { if (wdLoader) wdLoader.classList.remove('hidden'); }
  function hideLoader() { if (wdLoader) wdLoader.classList.add('hidden'); }

  // ===== 作品データ =====
  var worksMap = {};
  function setWorks(list) {
    if (!list || !list.length) return;
    list.forEach(function(w) { if (w && w.id) worksMap[w.id] = w; });
  }

  var dataEl = document.getElementById('bmWorksModalData');
  if (dataEl) {
    try {
      setWorks(JSON.parse(dataEl.textContent));
    } catch (e) {
      if (window.console) console.warn('[bm-work-modal] 埋め込みJSONの解析に失敗', e);
    }
  }
  if (window.BM_WORKS_DATA) setWorks(window.BM_WORKS_DATA);
  window.addEventListener('bm-data-ready', function() {
    setWorks(window.BM_WORKS_DATA || []);
  });

  // ===== モーダル本体 =====
  // 開いた回ごとの番号。縦読みの判定（画像の読み込み待ち）が届いたときに、同じ回のポップアップがまだ開いているかを確かめる
  var wdOpenSeq = 0;

  function open(workId) {
    var work = worksMap[workId];
    if (!work) return false;
    var seq = ++wdOpenSeq;
    showLoader();

    var titleJa = work.title_ja || '';
    var catJa = work.category || '';

    if (wdTitle) {
      wdTitle.textContent = titleJa;
    }
    if (wdCategory) {
      wdCategory.textContent = catJa;
    }
    if (wdMedia) {
      wdMedia.innerHTML = (work.media || []).map(function(m) {
        return '<li>' + esc(m) + '</li>';
      }).join('');
    }
    if (wdSpec) {
      var spec = work.spec || {};
      // ページ数の表示は gallery の長さから作らない: 埋め込みの gallery は5枚に絞ってあり、
      // spec.pages はビルドが絞る前の実枚数で作っている（work_pages_label、BUGS #049/#050）
      var pagesV = esc(spec.pages || (work.pages ? work.pages + 'P' : '—'));
      var periodV = esc(spec.period || '—');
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

    // gallery実枚数があればwork.pages(WP手入力)より優先する(BUGS #049/#050と同種。bm-hero.js・bm-works-page.jsと同じ)
    // 手入力が実枚数より多いと、gallery に無いページを素材フォルダの連番URLから読みに行き壊れた画像が並ぶ
    var galleryLenForPreview = (work.gallery && work.gallery.length) || 0;
    var previewPages = Math.min(galleryLenForPreview > 0 ? galleryLenForPreview : (work.pages || 5), 5);
    wdTotalPages = previewPages;
    wdCurrentPage = 0;

    if (wdCarousel) {
      wdCarousel.innerHTML = '';
      wdCarousel.style.transform = 'translateX(0)';

      var hasGallery = work.gallery && work.gallery.length > 0;

      function buildPages() {
        var frag = document.createDocumentFragment();
        for (var i = 1; i <= previewPages; i++) {
          var img = document.createElement('img');
          if (hasGallery && work.gallery[i - 1]) {
            img.src = work.gallery[i - 1];
          } else {
            img.src = 'https://contentsx.jp/material/manga/' + work.id + '/' + String(i).padStart(2, '0') + '.webp';
          }
          img.alt = titleJa + ' ' + i + 'ページ';
          if (i === 1) {
            img.onload = hideLoader;
            img.onerror = hideLoader;
          }
          frag.appendChild(img);
        }
        wdCarousel.appendChild(frag);
      }

      function applyVerticalMode() {
        wdCarousel.classList.add('vertical-scroll');
        if (wdCarousel.parentElement) wdCarousel.parentElement.classList.add('has-vertical-scroll');
        wdCarousel.style.transform = '';
        if (wdDots) wdDots.style.display = 'none';
        if (wdPrev) wdPrev.style.display = 'none';
        if (wdNext) wdNext.style.display = 'none';
      }

      function applyCarouselMode() {
        wdCarousel.classList.remove('vertical-scroll');
        if (wdCarousel.parentElement) wdCarousel.parentElement.classList.remove('has-vertical-scroll');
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
      }

      // 縦読み判定は共通ヘルパーに委譲（自前判定はしない）
      if (window.bmViewType && window.bmViewType.isForcedVertical(work)) {
        applyVerticalMode();
        buildPages();
      } else {
        applyCarouselMode();
        buildPages();
        // view_type 未設定の旧データ向けフォールバック: 1ページ目の縦横比で判定
        var firstSrc = (hasGallery && work.gallery[0])
          ? work.gallery[0]
          : 'https://contentsx.jp/material/manga/' + work.id + '/01.webp';
        if (window.bmViewType && window.bmViewType.probeVerticalByImage) {
          window.bmViewType.probeVerticalByImage(firstSrc).then(function(isV) {
            // 判定が届く前に閉じた・別の作品を開いたときは何もしない（後から開いた横読みの作品が縦読みに変わり、ドットと矢印が消えていた。2026-12-14）
            if (isV && seq === wdOpenSeq && wdOverlay.classList.contains('active')) applyVerticalMode();
          });
        }
      }
    }

    wdOverlay.classList.add('active');
    wdOverlay.scrollTop = 0;
    document.body.style.overflow = 'hidden';

    return true;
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

  function close() {
    wdOverlay.classList.remove('active');
    document.body.style.overflow = '';
    hideLoader();
  }

  if (wdPrev) wdPrev.addEventListener('click', function() {
    if (wdCurrentPage > 0) goToPage(wdCurrentPage - 1);
  });
  if (wdNext) wdNext.addEventListener('click', function() {
    if (wdCurrentPage < wdTotalPages - 1) goToPage(wdCurrentPage + 1);
  });
  if (wdClose) wdClose.addEventListener('click', close);
  wdOverlay.addEventListener('click', function(e) {
    if (e.target === wdOverlay) close();
  });
  document.addEventListener('keydown', function(e) {
    if (!wdOverlay.classList.contains('active')) return;
    if (e.key === 'Escape') close();
    if (e.key === 'ArrowLeft' && wdCurrentPage > 0) goToPage(wdCurrentPage - 1);
    if (e.key === 'ArrowRight' && wdCurrentPage < wdTotalPages - 1) goToPage(wdCurrentPage + 1);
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
    wdCarousel.addEventListener('touchmove', function() {
      touchMoved = true;
    }, { passive: true });
    wdCarousel.addEventListener('touchend', function(e) {
      if (wdCarousel.classList.contains('vertical-scroll')) return;
      if (!touchMoved) return;
      var dx = e.changedTouches[0].clientX - touchStartX;
      var dy = e.changedTouches[0].clientY - touchStartY;
      if (Math.abs(dy) > Math.abs(dx)) return;
      if (dx < -SWIPE_THRESHOLD && wdCurrentPage < wdTotalPages - 1) {
        goToPage(wdCurrentPage + 1);
      } else if (dx > SWIPE_THRESHOLD && wdCurrentPage > 0) {
        goToPage(wdCurrentPage - 1);
      }
    }, { passive: true });
  }

  // ===== カードにモーダルを被せる =====
  // カードは <a href="/works/{id}"> のままにしておく（SEOの内部リンク・
  // Cmd/Ctrl+クリック・中クリックの新規タブを維持するため）。
  function hydrateCards() {
    var cards = document.querySelectorAll('.bm-works-card[data-work-id]');
    cards.forEach(function(card) {
      if (card.dataset.bmModalBound) return;
      card.dataset.bmModalBound = '1';
      var workId = card.getAttribute('data-work-id');
      card.addEventListener('click', function(ev) {
        if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button === 1) return;
        // データが無い作品はリンク本来の遷移に任せる
        if (!worksMap[workId]) return;
        ev.preventDefault();
        open(workId);
      });
    });
  }
  hydrateCards();

  window.bmWorkModal = { open: open, close: close, setWorks: setWorks, hydrate: hydrateCards };
})();
