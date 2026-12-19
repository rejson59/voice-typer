(function () {
  "use strict";

  var REPO = "rejson59/voice-typer";
  var API_LATEST = "https://api.github.com/repos/" + REPO + "/releases/latest";
  var FALLBACK_DOWNLOAD = "https://github.com/" + REPO + "/releases/latest/download/VoiceTyper-Setup.exe";
  var FALLBACK_SHA = "https://github.com/" + REPO + "/releases/latest/download/SHA256SUMS.txt";
  var CACHE_KEY = "vt-latest-release-v1";
  var CACHE_TTL_MS = 15 * 60 * 1000;

  var reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------------------------------------------------------------------- */
  /* Theme toggle                                                           */
  /* ---------------------------------------------------------------------- */

  var themeBtn = document.getElementById("theme-toggle");
  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      var current = document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
      var next = current === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      try {
        localStorage.setItem("vt-theme", next);
      } catch (e) {
        // Ignore storage errors in restricted browsing contexts.
      }
      var metaTheme = document.querySelector('meta[name="theme-color"]');
      if (metaTheme) {
        metaTheme.setAttribute("content", next === "light" ? "#F6F7F9" : "#111316");
      }
    });
  }

  /* ---------------------------------------------------------------------- */
  /* Latest GitHub Release metadata hydration (with instant fallback)       */
  /* ---------------------------------------------------------------------- */

  function formatMegabytes(bytes) {
    if (!bytes || typeof bytes !== "number") return "";
    var mb = bytes / (1024 * 1024);
    return mb.toFixed(1).replace(".", ",") + " MB";
  }

  function formatPolishDate(isoString) {
    if (!isoString) return "";
    var date = new Date(isoString);
    if (isNaN(date.getTime())) return "";
    try {
      return new Intl.DateTimeFormat("pl-PL", {
        day: "numeric",
        month: "long",
        year: "numeric"
      }).format(date);
    } catch (e) {
      return isoString.slice(0, 10);
    }
  }

  function extractBuildLabel(tag, name) {
    var source = tag || name || "";
    var match = source.match(/(\d+)\s*$/);
    if (match) {
      return "build " + match[1];
    }
    return source || "Najnowsza";
  }

  function applyReleaseMetadata(data) {
    if (!data || typeof data !== "object") return;

    var assets = Array.isArray(data.assets) ? data.assets : [];
    var installer = null;
    var shaFile = null;
    for (var i = 0; i < assets.length; i++) {
      var asset = assets[i];
      if (!asset || !asset.name) continue;
      if (asset.name === "VoiceTyper-Setup.exe") installer = asset;
      if (asset.name === "SHA256SUMS.txt") shaFile = asset;
    }

    var downloadUrl = (installer && installer.browser_download_url) || FALLBACK_DOWNLOAD;
    var shaUrl = (shaFile && shaFile.browser_download_url) || FALLBACK_SHA;
    var releasePageUrl = data.html_url || ("https://github.com/" + REPO + "/releases/latest");
    var buildLabel = extractBuildLabel(data.tag_name, data.name);
    var sizeLabel = installer && installer.size ? formatMegabytes(installer.size) : "Instalator Windows";
    var dateLabel = formatPolishDate(data.published_at) || "Najnowsza wersja";

    document.querySelectorAll("[data-download-link]").forEach(function (el) {
      el.setAttribute("href", downloadUrl);
    });
    document.querySelectorAll("[data-sha-link]").forEach(function (el) {
      el.setAttribute("href", shaUrl);
    });
    document.querySelectorAll("[data-release-page-link]").forEach(function (el) {
      el.setAttribute("href", releasePageUrl);
    });
    document.querySelectorAll("[data-release-tag]").forEach(function (el) {
      el.textContent = "Wydanie " + buildLabel;
    });
    document.querySelectorAll("[data-release-tag-short]").forEach(function (el) {
      el.textContent = buildLabel;
    });
    document.querySelectorAll("[data-release-size]").forEach(function (el) {
      el.textContent = sizeLabel;
    });
    document.querySelectorAll("[data-release-date]").forEach(function (el) {
      el.textContent = dateLabel;
    });
    if (data.name) {
      document.querySelectorAll("[data-release-title]").forEach(function (el) {
        el.textContent = data.name;
      });
    }
  }

  function loadLatestRelease() {
    try {
      var cachedRaw = sessionStorage.getItem(CACHE_KEY);
      if (cachedRaw) {
        var cached = JSON.parse(cachedRaw);
        if (cached && cached.ts && Date.now() - cached.ts < CACHE_TTL_MS && cached.data) {
          applyReleaseMetadata(cached.data);
          return;
        }
      }
    } catch (e) {
      // Ignore sessionStorage read failures.
    }

    if (typeof window.fetch !== "function") return;

    fetch(API_LATEST, {
      headers: { Accept: "application/vnd.github+json" }
    })
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.json();
      })
      .then(function (data) {
        applyReleaseMetadata(data);
        try {
          sessionStorage.setItem(CACHE_KEY, JSON.stringify({ ts: Date.now(), data: data }));
        } catch (e) {
          // Ignore quota errors.
        }
      })
      .catch(function () {
        // Direct /releases/latest/download/VoiceTyper-Setup.exe links remain fully functional.
        document.querySelectorAll("[data-release-size]").forEach(function (el) {
          if (el.textContent === "Ładowanie…") {
            el.textContent = "Instalator x64";
          }
        });
      });
  }

  loadLatestRelease();

  /* ---------------------------------------------------------------------- */
  /* Copy SHA-256 PowerShell verification command                           */
  /* ---------------------------------------------------------------------- */

  var copyBtn = document.getElementById("copy-hash-btn");
  var hashCode = document.getElementById("hash-command");
  if (copyBtn && hashCode) {
    copyBtn.addEventListener("click", function () {
      var text = hashCode.textContent.trim();
      var done = function () {
        copyBtn.textContent = "Skopiowano";
        setTimeout(function () {
          copyBtn.textContent = "Kopiuj";
        }, 1800);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done).catch(function () {});
      } else {
        var area = document.createElement("textarea");
        area.value = text;
        area.setAttribute("readonly", "");
        area.style.position = "absolute";
        area.style.left = "-9999px";
        document.body.appendChild(area);
        area.select();
        try {
          document.execCommand("copy");
          done();
        } catch (e) {
          // Ignore fallback errors.
        }
        document.body.removeChild(area);
      }
    });
  }

  /* ---------------------------------------------------------------------- */
  /* Interactive live dictation demo in Hero                                */
  /* ---------------------------------------------------------------------- */

  var SCENARIOS = {
    chat: {
      title: "Komunikator · Aktywne pole tekstowe",
      key: "F9",
      engine: "Parakeet v3 · lokalnie w RAM",
      contextHtml: 'Dyktujesz bez odrywania wzroku od rozmowy:',
      caption: "Pisanie na żywo przez Win32 SendInput (<1 ms) ze stabilizacją LocalAgreement — bez ruszania schowka.",
      steps: [
        "Cześć! ",
        "Przesyłam podsumowanie dzisiejszego spotkania. ",
        "Zamykamy wdrożenie w piątek o 14:00, ",
        "a wszystkie testy są już zielone."
      ]
    },
    email: {
      title: "Outlook · Nowa wiadomość",
      key: "F9",
      engine: "Parakeet v3 + komendy głosowe",
      contextHtml: 'Komenda głosowa <span class="selected-chip">„nowy akapit”</span> automatycznie łamie wiersze:',
      caption: "Prywatny słownik poprawia nazwy projektów, a po zakończeniu schowek pozostaje nienaruszony.",
      steps: [
        "Dzień dobry,\n\n",
        "dziękuję za wczorajszą rozmowę. ",
        "W załączniku przesyłam zaktualizowany harmonogram prac dla projektu VoiceTyper.\n\n",
        "Pozdrawiam serdecznie!"
      ]
    },
    rewrite: {
      title: "Dokument · Głosowa edycja zaznaczenia",
      key: "F10",
      engine: "Opcjonalna edycja AI · Groq Llama 3.1",
      contextHtml: 'Zaznaczono tekst, a potem powiedziano: <span class="selected-chip">„napisz zwięźlej i bardziej formalnie”</span>',
      caption: "VoiceTyper odczytuje zaznaczenie, przetwarza Twoje polecenie głosowe i wkleja gotowy tekst.",
      steps: [
        "Uprzejmie informuję, ",
        "że raport za trzeci kwartał został ukończony ",
        "i jest gotowy do akceptacji."
      ]
    }
  };

  var demoWindowTitle = document.getElementById("demo-window-title");
  var demoContext = document.getElementById("demo-context");
  var demoText = document.getElementById("demo-text");
  var demoCaption = document.getElementById("demo-caption");
  var demoPill = document.getElementById("demo-pill");
  var demoKeyBtn = document.getElementById("demo-key-btn");
  var demoPillState = document.getElementById("demo-pill-state");
  var demoPillEngine = document.getElementById("demo-pill-engine");
  var demoReplay = document.getElementById("demo-replay");
  var demoTabs = document.querySelectorAll(".demo-tab");

  var activeScenarioKey = "chat";
  var demoTimer = null;

  function clearDemoTimer() {
    if (demoTimer) {
      clearTimeout(demoTimer);
      demoTimer = null;
    }
  }

  function runScenario(key) {
    var scenario = SCENARIOS[key] || SCENARIOS.chat;
    activeScenarioKey = key;
    clearDemoTimer();

    demoTabs.forEach(function (tab) {
      var active = tab.getAttribute("data-scenario") === key;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", active ? "true" : "false");
    });

    if (demoWindowTitle) demoWindowTitle.textContent = scenario.title;
    if (demoContext) demoContext.innerHTML = scenario.contextHtml;
    if (demoCaption) demoCaption.textContent = scenario.caption;
    if (demoKeyBtn) demoKeyBtn.textContent = scenario.key;
    if (demoPillEngine) demoPillEngine.textContent = scenario.engine;

    var fullText = scenario.steps.join("");
    if (reducedMotion) {
      if (demoText) demoText.textContent = fullText;
      if (demoPill) demoPill.setAttribute("data-state", "done");
      if (demoPillState) demoPillState.textContent = "Wstawiono do pola tekstowego";
      return;
    }

    if (demoText) demoText.textContent = "";
    if (demoPill) demoPill.setAttribute("data-state", "listening");
    if (demoPillState) demoPillState.textContent = "Słucham na żywo…";

    var tokens = fullText.match(/(\S+|\s+)/g) || [];
    var idx = 0;

    function tick() {
      if (idx >= tokens.length) {
        if (demoPill) demoPill.setAttribute("data-state", "done");
        if (demoPillState) demoPillState.textContent = "Gotowe · tekst wstawiony";
        return;
      }
      if (demoText) {
        demoText.textContent += tokens[idx];
      }
      var token = tokens[idx];
      idx += 1;
      var delay = /\s+/.test(token) ? 45 : (95 + Math.min(token.length * 12, 110));
      if (/[.!?]$/.test(token)) delay += 220;
      demoTimer = setTimeout(tick, delay);
    }

    demoTimer = setTimeout(tick, 320);
  }

  demoTabs.forEach(function (tab) {
    tab.addEventListener("click", function () {
      runScenario(tab.getAttribute("data-scenario"));
    });
  });

  if (demoReplay) {
    demoReplay.addEventListener("click", function () {
      runScenario(activeScenarioKey);
    });
  }

  if (demoKeyBtn) {
    demoKeyBtn.addEventListener("click", function () {
      runScenario(activeScenarioKey);
    });
  }

  runScenario("chat");
})();
