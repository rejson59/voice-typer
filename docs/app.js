(function () {
  "use strict";

  var REPO = "rejson59/voice-typer";
  var API_LATEST = "https://api.github.com/repos/" + REPO + "/releases/latest";
  var API_RELEASES = "https://api.github.com/repos/" + REPO + "/releases?per_page=6";
  var FALLBACK_DOWNLOAD = "https://github.com/" + REPO + "/releases/latest/download/VoiceTyper-Setup.exe";
  var FALLBACK_SHA = "https://github.com/" + REPO + "/releases/latest/download/SHA256SUMS.txt";
  var CACHE_KEY = "vt-latest-release-v1";
  var RELEASES_CACHE_KEY = "vt-recent-releases-v1";
  var CACHE_TTL_MS = 15 * 60 * 1000;

  var reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var activeLang = "pl";
  try {
    if (localStorage.getItem("vt-lang") === "en") activeLang = "en";
  } catch (e) {
    // Ignore storage failures.
  }

  var I18N = {
    pl: {
      pageTitle: "VoiceTyper — Lokalne dyktowanie głosem dla Windows 10/11",
      "nav.features": "Funkcje",
      "nav.engines": "Silniki mowy",
      "nav.privacy": "Prywatność",
      "nav.download": "Pobierz",
      "nav.changelog": "Nowości",
      "nav.faq": "FAQ",
      "hero.title1": "Dyktuj po polsku",
      "hero.title2": "tam, gdzie piszesz.",
      "hero.lead": "Lekka aplikacja w zasobniku Windows. Rozpoznaje mowę lokalnie w pamięci RAM, wpisuje słowa na żywo bezpośrednio w aktywnym oknie i nie wysyła Twojego głosu w chmurę.",
      "hero.downloadCta": "Pobierz VoiceTyper dla Windows",
      "hero.githubCta": "Kod na GitHubie",
      "download.autoUpdate": "Po instalacji VoiceTyper sam sprawdza nowe wydania w tle (co 30 minut i przy każdym otwarciu okna) i pokazuje dokładny numer kompilacji, np. „2.3.2 (build 114)”, w panelu bocznym oraz w zakładce System.",
      "feat.fixTitle": "Autokorekta pisania w każdej aplikacji",
      "feat.fixDesc": "Jak w klawiaturze telefonu: po spacji VoiceTyper dodaje brakujące polskie znaki („slowo” → „słowo”), poprawia przestawione litery („neiodpowiedniej” → „nieodpowiedniej”) i opcjonalnie literówki. Słowniki 30 000 form PL i 20 000 EN są wkompilowane offline, a hasła, terminale i menedżery haseł są zawsze pomijane.",
      "feat.aiTitle": "Głosowa edycja AI (F10) — także offline w Ollamie",
      "feat.aiDesc": "Zaznacz tekst w dowolnym programie, przytrzymaj F10 i powiedz „skróć do dwóch zdań” lub „przetłumacz na angielski”. Działa z lokalną Ollamą (localhost), LM Studio / OpenAI-compatible albo Groq Cloud.",
      "feat.liveTitle": "Dyktowanie na żywo — zdania pojawiają się, gdy mówisz",
      "feat.liveDesc": "Gotowe zdania są rozpoznawane i wpisywane w aktywnym oknie przy naturalnych pauzach (czułość 0,4–2,0 s), w ścisłej kolejności i bez czekania na koniec wypowiedzi. Długie monologi są dzielone na okna ciszy, więc Whisper nigdy nie gubi początku, a wklejanie przez schowek natychmiast przywraca jego wcześniejszą zawartość.",
      "feat.filesTitle": "Transkrypcja plików audio i wideo",
      "feat.filesDesc": "Upuść nagranie MP3, WAV, M4A, OGG, MP4 lub MKV (Drag & Drop) i wygeneruj lokalnie offline gotową transkrypcję z czasami w formacie TXT, Markdown lub napisów SRT.",
      "feat.snippetsTitle": "Słownik, snippety głosowe i komendy",
      "feat.snippetsDesc": "Wieloliniowe szablony (np. „podpis formalny”, „notatka ze spotkania”) ze zmiennymi {data}, {godzina} i {schowek}, komendy edycji PL/EN oraz ochrona schowka.",
      "changelog.eyebrow": "Co nowego",
      "changelog.heading": "Najnowsze ulepszenia i historia wydań",
      "changelog.desc": "Lista ostatnich stabilnych wydań pobierana automatycznie z GitHub Releases."
    },
    en: {
      pageTitle: "VoiceTyper — Local Offline Voice Dictation for Windows 10/11",
      "nav.features": "Features",
      "nav.engines": "Speech Engines",
      "nav.privacy": "Privacy",
      "nav.download": "Download",
      "nav.changelog": "What's New",
      "nav.faq": "FAQ",
      "hero.title1": "Dictate anywhere",
      "hero.title2": "100% offline on Windows.",
      "hero.lead": "Lightweight Windows tray app that transcribes speech locally in RAM, types finished sentences live into any app as you speak, never drops the start of a long dictation, and never uploads your audio to the cloud.",
      "hero.downloadCta": "Download VoiceTyper for Windows",
      "hero.githubCta": "View on GitHub",
      "download.autoUpdate": "After installation VoiceTyper checks for new releases in the background (every 30 minutes and whenever the window is opened) and shows the exact build number, e.g. \"2.3.2 (build 114)\", in the sidebar and the System tab.",
      "feat.fixTitle": "Typing autocorrect in every app",
      "feat.fixDesc": "Phone-keyboard style: on every space VoiceTyper restores missing Polish diacritics (\"slowo\" → \"słowo\"), fixes swapped letters (\"neiodpowiedniej\" → \"nieodpowiedniej\") and optionally single-letter typos. 30k Polish + 20k English forms are embedded offline, and password fields, terminals and password managers are always skipped.",
      "feat.aiTitle": "Voice AI Editing (F10) — cloud or local Ollama",
      "feat.aiDesc": "Select text in any app, hold F10, and say 'make it concise' or 'translate to English'. Works locally with Ollama or LM Studio (zero cloud) as well as Groq Cloud.",
      "feat.liveTitle": "Live dictation — sentences appear while you speak",
      "feat.liveDesc": "Finished sentences are recognized and typed into the focused app on natural pauses (0.4–2.0 s sensitivity), in exact order, without waiting for you to stop talking. Long monologues are split on quiet windows so Whisper never drops the beginning, and clipboard pasting restores your previous clipboard instantly.",
      "feat.filesTitle": "Offline Audio & Video Transcription",
      "feat.filesDesc": "Drag & drop MP3, WAV, M4A, OGG, MP4, or MKV files to generate local timestamped transcripts exported to TXT, Markdown, or SRT subtitles.",
      "feat.snippetsTitle": "Dictionary, Voice Snippets & Commands",
      "feat.snippetsDesc": "Multi-line voice templates with dynamic {date}, {time}, and {clipboard} variables, Polish/English voice editing commands, and full clipboard preservation.",
      "changelog.eyebrow": "What's New",
      "changelog.heading": "Recent Improvements & Release History",
      "changelog.desc": "Latest stable Windows builds hydrated automatically from GitHub Releases."
    }
  };

  function applyLanguage(lang) {
    activeLang = lang === "en" ? "en" : "pl";
    var dict = I18N[activeLang] || I18N.pl;
    document.documentElement.setAttribute("lang", activeLang);
    document.title = dict.pageTitle;
    document.querySelectorAll("[data-i18n]").forEach(function (el) {
      var key = el.getAttribute("data-i18n");
      if (key && dict[key]) {
        el.textContent = dict[key];
      }
    });
    var langToggle = document.getElementById("lang-toggle");
    if (langToggle) {
      langToggle.textContent = activeLang === "pl" ? "EN" : "PL";
      langToggle.setAttribute("title", activeLang === "pl" ? "Switch to English" : "Przełącz na język polski");
    }
    try {
      localStorage.setItem("vt-lang", activeLang);
    } catch (e) {
      // Ignore storage errors.
    }
  }

  var langBtn = document.getElementById("lang-toggle");
  if (langBtn) {
    langBtn.addEventListener("click", function () {
      applyLanguage(activeLang === "pl" ? "en" : "pl");
      runScenario(activeScenarioKey);
    });
  }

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

  function renderRecentReleases(releases) {
    var container = document.getElementById("changelog-list");
    if (!container || !Array.isArray(releases)) return;
    var stable = releases.filter(function (rel) {
      return rel && !rel.draft && !rel.prerelease;
    }).slice(0, 3);
    if (!stable.length) return;

    while (container.firstChild) {
      container.removeChild(container.firstChild);
    }
    stable.forEach(function (rel) {
      var card = document.createElement("article");
      card.className = "changelog-card";

      var head = document.createElement("div");
      head.className = "changelog-card-head";
      var tag = document.createElement("strong");
      tag.textContent = extractBuildLabel(rel.tag_name, rel.name);
      var dt = document.createElement("span");
      dt.textContent = formatPolishDate(rel.published_at) || rel.tag_name || "";
      head.appendChild(tag);
      head.appendChild(dt);

      var title = document.createElement("h3");
      var link = document.createElement("a");
      link.href = rel.html_url || ("https://github.com/" + REPO + "/releases");
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = rel.name || rel.tag_name || "VoiceTyper";
      title.appendChild(link);

      var summary = document.createElement("p");
      var rawBody = String(rel.body || "").replace(/\s+/g, " ").trim();
      summary.textContent = rawBody.length > 180 ? rawBody.slice(0, 177) + "…" : (rawBody || "Standalone per-user Windows x64 installer.");

      card.appendChild(head);
      card.appendChild(title);
      card.appendChild(summary);
      container.appendChild(card);
    });
  }

  function loadRecentReleases() {
    try {
      var cachedRaw = sessionStorage.getItem(RELEASES_CACHE_KEY);
      if (cachedRaw) {
        var cached = JSON.parse(cachedRaw);
        if (cached && cached.ts && Date.now() - cached.ts < CACHE_TTL_MS && Array.isArray(cached.data)) {
          renderRecentReleases(cached.data);
          return;
        }
      }
    } catch (e) {
      // Ignore storage read failures.
    }
    if (typeof window.fetch !== "function") return;
    fetch(API_RELEASES, { headers: { Accept: "application/vnd.github+json" } })
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.json();
      })
      .then(function (list) {
        renderRecentReleases(list);
        try {
          sessionStorage.setItem(RELEASES_CACHE_KEY, JSON.stringify({ ts: Date.now(), data: list }));
        } catch (e) {
          // Ignore quota errors.
        }
      })
      .catch(function () {
        // Static highlight cards remain visible as fallback.
      });
  }

  applyLanguage(activeLang);
  loadLatestRelease();
  loadRecentReleases();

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
      engine: "Whisper GGML · lokalnie w RAM",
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
      engine: "Whisper GGML + komendy głosowe",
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
