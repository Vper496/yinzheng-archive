(function () {
        var c = document.getElementById('loading-curtain'),
            solid = document.getElementById('curtain-solid');
        if (!c) return;
        var rm = matchMedia('(prefers-reduced-motion: reduce)').matches;
        /* 减少动态偏好或不支持 path 时，直接显示页面并普通跳转 */
        if (rm || !(window.CSS && CSS.supports && CSS.supports('clip-path', 'path("M0 0 L10 10 Z")'))) {
          c.style.display = 'none'; solid.style.display = 'none';
          window.__loadingIn = function (u) { location.href = u; };
          return;
        }
        var word = document.getElementById('curtain-word'),
            text = document.getElementById('curtain-text'),
            root = document.documentElement,
            WORDS = ['取证', '比对', '核验', '印证'],
            BULGE = 340,
            W = 0, H = 0, lastY = null, lastB = 0,
            loadDone = false, seqDone = false, lifted = false, covering = false,
            homeReturn = root.classList.contains('is-home-return'),
            heroReady = !homeReturn, heroWaitStarted = false;
        root.classList.add('is-preloading');

        function draw(bottom, bulge) {
          lastY = bottom; lastB = bulge;
          var d = 'path("M0 0 L' + W + ' 0 L' + W + ' ' + bottom +
            ' Q' + W / 2 + ' ' + (bottom + bulge) + ' 0 ' + bottom + ' Z")';
          c.style.clipPath = d;
          solid.style.clipPath = d;
        }
        function size() {
          W = innerWidth; H = innerHeight;
          draw(lastY == null ? H : lastY, lastY == null ? BULGE : lastB);
        }
        function activate() { /* 转场需要玻璃时恢复合成层属性 */
          c.style.backdropFilter = ''; c.style.webkitBackdropFilter = '';
          c.style.willChange = ''; solid.style.willChange = '';
        }
        function deactivate() { /* 平时撤掉常驻全屏合成层（backdrop-filter/will-change），避免明暗过渡闪帧 */
          c.style.backdropFilter = 'none'; c.style.webkitBackdropFilter = 'none';
          c.style.willChange = 'auto'; solid.style.willChange = 'auto';
        }
        function tween(to, dur, onUpdate, onDone) {
          var from = 0, t0 = performance.now();
          (function step(now) {
            var t = Math.min((now - t0) / dur, 1),
                e = t < .5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2,
                p = from + (to - from) * e;
            onUpdate(p);
            if (t < 1) requestAnimationFrame(step); else onDone && onDone();
          })(t0);
        }
        function showWord(i) {
          text.textContent = WORDS[i];
          word.classList.toggle('brand', i === WORDS.length - 1);
        }
        function lift() {
          if (lifted || covering) return;
          lifted = true;
          word.classList.remove('show');
          solid.style.opacity = '0'; /* 实底退场露出玻璃，透出的是已就绪的页面 */
          setTimeout(function () {
            tween(1, 850, function (p) { draw(H * (1 - p), BULGE * (1 - p)); }, function () {
              draw(0, 0);
              deactivate();
              root.style.overflow = ''; /* 揭幕完成，滚动条随页面一起还回来 */
              /* 保留返场态到本页离开；删掉它会重新启用 .rise，导致幕布后再上浮一次。 */
              root.classList.remove('is-preloading');
            });
          }, 280);
        }
        function waitForHero() {
          if (heroWaitStarted || heroReady) return;
          heroWaitStarted = true;
          var settled = false;
          var fallback = setTimeout(finish, 2500);
          function finish() {
            if (settled) return;
            settled = true;
            heroReady = true;
            clearTimeout(fallback);
            maybeLift();
          }
          function inspect() {
            if (settled) return;
            var hero = document.querySelector('#root [data-home-hero]');
            if (!hero) { requestAnimationFrame(inspect); return; }
            var fontsReady = document.fonts && document.fonts.ready ? document.fonts.ready.catch(function () {}) : Promise.resolve();
            /* 返场的 .rise 已固定为最终状态；等字体就绪并完成两帧绘制，幕布下的首屏再揭开。 */
            Promise.resolve(fontsReady).then(function () {
              requestAnimationFrame(function () {
                requestAnimationFrame(finish);
              });
            }, finish);
          }
          requestAnimationFrame(inspect);
        }
        function maybeLift() {
          if (!seqDone || !loadDone) return;
          if (homeReturn && !heroReady) { waitForHero(); return; }
          lift();
        }

        size();
        addEventListener('resize', size);
        addEventListener('load', function () { loadDone = true; maybeLift(); });
        addEventListener('pageshow', function (e) {
          if (e.persisted) {
            covering = false; lifted = true;
            word.classList.remove('show'); solid.style.opacity = '0'; draw(0, 0);
            deactivate();
            root.style.overflow = '';
            /* BFCache 恢复时也保留返场最终态，避免重新触发 Hero 入场动画。 */
            root.classList.remove('is-preloading');
            try { sessionStorage.removeItem('yinzheng:home-reveal-ready'); } catch (_) {}
          }
        });

        if (!rm) root.style.overflow = 'hidden'; /* 转场期间藏滚动条（幕布盖不住视口滚动条） */

        /* 词序渐快（咚·咚·咚），印证长音收尾（咚~~~~）；总长不变 */
        word.classList.add('show');
        word.style.transition = 'opacity .7s ease';
        setTimeout(function () { word.style.transition = ''; }, 750);
        setTimeout(function () { showWord(1); }, 620);
        setTimeout(function () { showWord(2); }, 960);
        setTimeout(function () { showWord(3); }, 1160);
        setTimeout(function () { seqDone = true; maybeLift(); }, 1900);
        setTimeout(function () { seqDone = true; loadDone = true; maybeLift(); }, 4000); /* 兜底 */

        window.__loadingIn = function (url) {
          if (rm) { location.href = url; return; }
          if (covering) return;
          covering = true;
          root.classList.add('is-preloading');
          root.style.overflow = 'hidden'; /* 盖屏瞬间即藏本页滚动条，不留尾巴 */
          activate();
          /* 玻璃弧形前沿自顶下滑（透出旧页虚化），盖满后实底淡入，再跳转遮住加载期 */
          tween(1, 750, function (p) { draw(H * p, BULGE * Math.sin(Math.PI * p)); });
          setTimeout(function () { solid.style.opacity = '1'; }, 770);
          setTimeout(function () { location.href = url; }, 1040);
        };
      })();
