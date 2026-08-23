/* ============================================================
   Agentic RAG 智能运维平台 · 展示页交互
   ============================================================ */

(function () {
    "use strict";

    /* ---------- 主题切换（浅色 / 深色） ---------- */
    const themeToggle = document.getElementById("themeToggle");
    const root = document.documentElement;
    const STORAGE_KEY = "ar-theme";

    function applyTheme(theme) {
        if (theme === "dark") {
            root.setAttribute("data-theme", "dark");
        } else {
            root.removeAttribute("data-theme");
        }
        try {
            localStorage.setItem(STORAGE_KEY, theme);
        } catch (_) {
            /* 隐私模式等场景忽略 */
        }
    }

    // 初始化：默认深色；仅当用户之前显式选择过浅色时才用浅色
    (function initTheme() {
        let saved = null;
        try {
            saved = localStorage.getItem(STORAGE_KEY);
        } catch (_) {
            /* ignore */
        }
        // 未保存过偏好时，一律使用深色作为默认
        applyTheme(saved === "light" ? "light" : "dark");
    })();

    // 更新切换按钮的可访问提示（深色 → 提示可切浅色）
    function updateToggleHint() {
        if (!themeToggle) return;
        const isDark = root.getAttribute("data-theme") === "dark";
        themeToggle.title = isDark
            ? "切换到浅色风格"
            : "切换到深色风格";
        themeToggle.setAttribute("aria-label", themeToggle.title);
    }

    if (themeToggle) {
        themeToggle.addEventListener("click", () => {
            const isDark = root.getAttribute("data-theme") === "dark";
            applyTheme(isDark ? "light" : "dark");
            updateToggleHint();
        });
    }

    updateToggleHint();

    /* ---------- Reveal on scroll ---------- */
    const revealEls = document.querySelectorAll(".section, .hl-item");

    // 为内容块添加 reveal 动画（但不强制，避免破坏布局）
    const prefersReduced = window.matchMedia(
        "(prefers-reduced-motion: reduce)"
    ).matches;

    if (!prefersReduced) {
        revealEls.forEach((el, i) => {
            el.classList.add("reveal");
            // 亮点条目稍微错开，制造节奏
            if (el.classList.contains("hl-item")) {
                el.style.transitionDelay = (i % 3) * 0.06 + "s";
            }
        });
    }

    const io = new IntersectionObserver(
        (entries) => {
            entries.forEach((entry) => {
                if (entry.isIntersecting) {
                    entry.target.classList.add("visible");
                    io.unobserve(entry.target);
                }
            });
        },
        { threshold: 0.12, rootMargin: "0px 0px -40px 0px" }
    );

    revealEls.forEach((el) => io.observe(el));

    /* ---------- 导航高亮（滚动跟随） ---------- */
    const sections = document.querySelectorAll("main section[id]");
    const navLinks = document.querySelectorAll(".nav-links a");

    const navSpy = new IntersectionObserver(
        (entries) => {
            entries.forEach((entry) => {
                if (entry.isIntersecting) {
                    navLinks.forEach((link) => {
                        const target = link.getAttribute("href").slice(1);
                        link.style.color =
                            target === entry.target.id
                                ? getComputedStyle(
                                      document.documentElement
                                  ).getPropertyValue("--brand")
                                : "";
                    });
                }
            });
        },
        { rootMargin: "-40% 0px -55% 0px" }
    );

    sections.forEach((sec) => navSpy.observe(sec));

    /* ---------- 平滑滚动（增强锚点） ---------- */
    document.querySelectorAll('a[href^="#"]').forEach((anchor) => {
        anchor.addEventListener("click", function (e) {
            const targetId = this.getAttribute("href");
            if (targetId.length > 1) {
                const target = document.querySelector(targetId);
                if (target) {
                    e.preventDefault();
                    target.scrollIntoView({ behavior: "smooth", block: "start" });
                }
            }
        });
    });

    /* ---------- 运行实录：图片画廊轻交互 ----------
       卡片点击放大查看（点击 body 任意处关闭） */
    document.querySelectorAll(".runs-card img, .proto-figure img").forEach((img) => {
        img.style.cursor = "zoom-in";
        img.addEventListener("click", () => {
            const overlay = document.createElement("div");
            overlay.className = "img-zoom-overlay";
            overlay.innerHTML =
                `<button class="img-zoom-close" aria-label="关闭">×</button>` +
                `<img src="${img.src}" alt="${img.alt}">`;
            document.body.appendChild(overlay);
            document.body.style.overflow = "hidden";

            function close() {
                overlay.remove();
                document.body.style.overflow = "";
            }
            overlay.addEventListener("click", close);
            overlay.querySelector(".img-zoom-close").addEventListener(
                "click",
                close
            );
        });
    });
})();
