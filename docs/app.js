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

  // Language selection order: saved preference -> browser language -> Polish (site default).
  var activeLang = "pl";
  try {
    var savedLang = localStorage.getItem("vt-lang");
    if (savedLang === "en" || savedLang === "pl") {
      activeLang = savedLang;
    } else if (typeof navigator !== "undefined" && navigator.language && /^en([-_]|$)/i.test(navigator.language)) {
      activeLang = "en"; // first visit on an English-language browser
    }
  } catch (e) {
    // Ignore storage failures.
  }

  var I18N = {
    pl: {
      pageTitle: "VoiceTyper — Lokalne dyktowanie głosem dla Windows 10/11",
      "lang.toggleTitle": "Switch to English",

      "a11y.skip": "Przejdź do treści",
      "a11y.brandHome": "VoiceTyper — strona główna",
      "a11y.mainNav": "Nawigacja główna",
      "a11y.theme": "Przełącz motyw kolorystyczny",
      "a11y.themeTitle": "Przełącz motyw (jasny / ciemny)",
      "a11y.demoRegion": "Interaktywny podgląd działania VoiceTyper",
      "a11y.demoTabs": "Wybierz scenariusz demonstracji",

      "nav.features": "Funkcje",
      "nav.engines": "Silniki mowy",
      "nav.privacy": "Prywatność",
      "nav.download": "Pobierz",
      "nav.changelog": "Nowości",
      "nav.faq": "FAQ",

      "release.latest": "Najnowsze wydanie",
      "release.tagged": "Wydanie {label}",
      "release.sizeUnknown": "Instalator Windows",
      "release.dateUnknown": "Najnowsza wersja",
      "release.latestShort": "Najnowsze",
      "release.sizeFallbackHero": "Instalator per-user",
      "release.dateFallbackHero": "Zawsze najnowsza stabilna wersja",
      "release.titleFallback": "VoiceTyper dla Windows (64-bit)",
      "release.sizeFallbackCard": "Lekka natywna binarka Rust",
      "release.dateFallbackCard": "Najnowsze wydanie na GitHubie",

      "hero.title1": "Dyktuj po polsku",
      "hero.title2": "tam, gdzie piszesz.",
      "hero.lead": "Lekka aplikacja w zasobniku Windows. Rozpoznaje mowę lokalnie w pamięci RAM, wpisuje słowa na żywo bezpośrednio w aktywnym oknie i nie wysyła Twojego głosu w chmurę.",
      "hero.downloadCta": "Pobierz VoiceTyper dla Windows",
      "hero.githubCta": "Kod na GitHubie",

      "trust.noAdmin": "Bez uprawnień administratora i bez Pythona",
      "trust.offlineModel": "Model offline <code>tiny</code> wbudowany w instalator",
      "trust.noAccounts": "Zero kont, subskrypcji i limitów dyktowania",

      "demo.tabChat": "Wiadomość",
      "demo.tabEmail": "E-mail",
      "demo.tabRewrite": "Edycja AI (F10)",
      "demo.replay": "Odtwórz",
      "demo.replayTitle": "Odtwórz demonstrację ponownie",
      "demo.keyTitle": "Kliknij, aby odtworzyć scenariusz",
      "demo.stateListening": "Słucham na żywo…",
      "demo.stateDone": "Gotowe · tekst wstawiony",
      "demo.stateInserted": "Wstawiono do pola tekstowego",

      "steps.heading": "Jak działa VoiceTyper w trzech krokach",
      "steps.step1Title": "Przytrzymaj <kbd>F9</kbd>",
      "steps.step1Desc": "Użyj klawisza, skrótu wieloklawiszowego (np. <kbd>Ctrl+Shift+Space</kbd>) albo bocznego przycisku myszy <kbd>X1</kbd>/<kbd>X2</kbd>. Możesz też włączyć tryb przełączania.",
      "steps.step2Title": "Mów swobodnie",
      "steps.step2Desc": "Słowa pojawiają się na żywo w dowolnym polu tekstowym — w przeglądarce, Wordzie, Slacku czy edytorze kodu — już podczas mówienia.",
      "steps.step3Title": "Puść — gotowe",
      "steps.step3Desc": "VoiceTyper domyka interpunkcję, usuwa powtórzenia na granicach zdań, przywraca głośność muzyki i cicho wraca do zasobnika.",

      "features.eyebrow": "Możliwości",
      "features.heading": "Stworzony do codziennego pisania bez zacinania",
      "features.desc": "Każdy element — od przechwytywania dźwięku w pamięci po natywne wpisywanie znaków Unicode — zaprojektowano pod niskie opóźnienie i pełną kontrolę użytkownika.",

      "feat.realtimeTitle": "Pisanie na żywo słowo po słowie",
      "feat.realtimeDesc": "W domyślnym trybie na żywo tekst pojawia się w aktywnym polu przez natywne Win32 <code>SendInput</code> (<code>KEYEVENTF_UNICODE</code>, opóźnienie &lt;1 ms) bez nadpisywania schowka. Stabilizacja <code>LocalAgreement</code> i zakładka audio 0,22 s eliminują migotanie oraz ucięte sylaby.",
      "tags.autoStop": "Auto-stop po ciszy",
      "feat.nativeTitle": "Natywny Rust i lokalny Whisper GGML offline",
      "feat.nativeDesc": "Aplikacja zajmuje zaledwie ~6 MB w instalatorze, startuje błyskawicznie bez ciężkich runtime'ów i uruchamia lokalne modele <strong>Whisper GGML</strong> (<code>tiny</code>, <code>base</code>, <code>small</code>, <code>large-v3-turbo-q5</code>) prosto w pamięci RAM.",
      "feat.liveTitle": "Dyktowanie na żywo — zdania pojawiają się, gdy mówisz",
      "feat.liveDesc": "Gotowe zdania są rozpoznawane i wpisywane w aktywnym oknie przy naturalnych pauzach (czułość 0,35–2,5 s), w ścisłej kolejności i bez czekania na koniec wypowiedzi. Długie monologi są dzielone na okna ciszy, więc Whisper nigdy nie gubi początku, a wklejanie przez schowek natychmiast przywraca jego wcześniejszą zawartość.",
      "feat.fixTitle": "Autokorekta pisania w każdej aplikacji",
      "feat.fixDesc": "Jak w klawiaturze telefonu: po spacji VoiceTyper dodaje brakujące polskie znaki („slowo” → „słowo”), poprawia przestawione litery („neiodpowiedniej” → „nieodpowiedniej”) i opcjonalnie literówki. Słowniki 30 000 form PL i 20 000 EN są wkompilowane offline, a hasła, terminale i menedżery haseł są zawsze pomijane.",
      "feat.aiTitle": "Głosowa edycja AI (<kbd>F10</kbd>) — także offline w Ollamie",
      "feat.aiDesc": "Zaznacz tekst w dowolnym programie, przytrzymaj F10 i powiedz „skróć do dwóch zdań” lub „przetłumacz na angielski”. Działa z lokalną Ollamą (localhost), LM Studio / OpenAI-compatible albo Groq Cloud.",
      "feat.filesTitle": "Transkrypcja plików audio i wideo",
      "feat.filesDesc": "Upuść nagranie MP3, WAV, M4A, OGG, MP4 lub MKV (Drag & Drop) i wygeneruj lokalnie offline gotową transkrypcję z czasami w formacie TXT, Markdown lub napisów SRT.",
      "feat.snippetsTitle": "Słownik, snippety głosowe i komendy",
      "feat.snippetsDesc": "Wieloliniowe szablony (np. „podpis formalny”, „notatka ze spotkania”) ze zmiennymi <code>{date}</code>, <code>{time}</code> i <code>{clipboard}</code>, komendy edycji PL/EN oraz ochrona schowka.",
      "feat.trayTitle": "Dyktowanie na żywo, ergonomia zasobnika i aktualizacje w 2 sekundy",
      "feat.trayDesc": "VoiceTyper wpisuje gotowe zdania w trakcie mówienia (z licznikiem słów w pigułce HUD), nigdy nie gubi początku długiej wypowiedzi i wkleja tekst przez schowek z natychmiastowym przywróceniem jego zawartości. Do tego niekradnący fokusu pływający HUD ze wskaźnikiem poziomu głosu, dynamiczna ikona stanu w zasobniku Windows, auto-stop po ciszy (VAD), statystyki zaoszczędzonego czasu, bezpieczny eksport/import kopii konfiguracji JSON oraz weryfikowany aktualizator SHA-256.",
      "tags.mouseButtons": "Boczne przyciski myszy",
      "tags.werBenchmark": "Benchmark WER modeli",

      "engines.eyebrow": "Silniki rozpoznawania mowy",
      "engines.heading": "Wybierz szybkość, dokładność i poziom prywatności",
      "engines.desc": "Wszystkie lokalne silniki działają bez limitów i bez połączenia z siecią po pobraniu wag. W ustawieniach dostępny jest też wbudowany benchmark porównujący czas i WER na Twoim głosie.",
      "engines.thModel": "Model / silnik",
      "engines.thMode": "Tryb pracy",
      "engines.thSpeed": "Szybkość",
      "engines.thQuality": "Jakość po polsku",
      "engines.thBest": "Najlepszy do",
      "engines.recommended": "Polecany",
      "engines.offline": "100% offline",
      "engines.row1Sub": "Natywny lokalny Whisper w Rust (466 MB)",
      "engines.row1Speed": "Szybki na CPU",
      "engines.row1Quality": "Bardzo wysoka",
      "engines.row1Best": "Codzienne dyktowanie po polsku bez chmury i bez GPU",
      "engines.ultralight": "Ultralekki",
      "engines.row2Sub": "75 MB / 142 MB · pobierane 1-klikiem do LocalAppData",
      "engines.row2Speed": "Błyskawiczny",
      "engines.row2Quality": "Dobra",
      "engines.row2Best": "Laptopy z małą ilością RAM i błyskawiczne notatki",
      "engines.row3Sub": "547 MB · kwantyzowany model klasy studyjnej",
      "engines.row3Speed": "Średni / szybki",
      "engines.row3Quality": "Najwyższa lokalnie",
      "engines.row3Best": "Długie transkrypcje plików audio i terminologia techniczna",
      "engines.row4Name": "Lokalna Ollama / OpenAI-compatible",
      "engines.localAI": "100% lokalne AI",
      "engines.row4Sub": "Korekta AI Polish i edycja zaznaczenia F10 na localhost",
      "engines.noCloud": "Zero chmury",
      "engines.row4Speed": "Zależy od modelu",
      "engines.row4Quality": "Bardzo wysoka",
      "engines.row4Best": "Prywatne redagowanie tekstów bez wysyłania danych poza PC",
      "engines.byok": "Opcjonalne BYOK",
      "engines.row5Sub": "Własny klucz API szyfrowany Windows DPAPI",
      "engines.apiKey": "Własny klucz API",
      "engines.row5Quality": "Najwyższa",
      "engines.row5Best": "Ultraniski czas reakcji na bardzo słabym CPU",

      "privacy.eyebrow": "Prywatność i bezpieczeństwo",
      "privacy.heading": "Twój głos zostaje w pamięci RAM",
      "privacy.intro": "VoiceTyper powstał jako narzędzie prywatne z założenia — bez telemetrii, bez zakładania konta i bez wysyłania mikrofonu na cudze serwery.",
      "privacy.item1Title": "Audio nigdy nie trafia na dysk",
      "privacy.item1Desc": "Strumień z mikrofonu jest przetwarzany wyłącznie w buforach RAM i natychmiast czyszczony po transkrypcji. Pliki dźwiękowe nie są tworzone nawet tymczasowo.",
      "privacy.item2Title": "Offline do wyboru",
      "privacy.item2Desc": "Silnik rozpoznawania wybierasz wprost: chmura Groq (whisper-large-v3-turbo, zalecana) albo offline 100% — lokalny Whisper GGML albo własny serwer STT. Tryby chmurowe wymagają świadomego podania własnego klucza API.",
      "privacy.item3Title": "Szyfrowanie Windows DPAPI",
      "privacy.item3Desc": "Opcjonalna historia dyktowań (którą możesz całkowicie wyłączyć) oraz opcjonalne klucze API są szyfrowane systemowym mechanizmem Windows DPAPI powiązanym z Twoim kontem.",
      "privacy.item4Title": "Otwarty kod i sumy SHA-256",
      "privacy.item4Desc": "Cały kod źródłowy oraz proces budowania instalatora w GitHub Actions są publiczne na licencji MIT. Każde wydanie publikuje zweryfikowany plik <code>SHA256SUMS.txt</code>.",

      "download.eyebrow": "Pobieranie i instalacja",
      "download.heading": "Natywna aplikacja w Rust — błyskawiczny start, zero ciężkich środowisk",
      "download.desc": "Samodzielny plik wykonywalny dla Windows 10/11 (x64) bez Pythona, bez Electrona i bez WebView2. Instaluje się wyłącznie w katalogu użytkownika (bez UAC) ze skrótem w Menu Start i pełnym deinstalatorem.",
      "download.stableBadge": "Stabilne wydanie Windows (Rust)",
      "download.factFile": "Plik instalatora",
      "download.factSize": "Rozmiar",
      "download.factDate": "Data publikacji",
      "download.factRequirements": "Wymagania",
      "download.requirements": "Windows 10 / 11 (x64), mikrofon",
      "download.button": "Pobierz VoiceTyper-Setup.exe",
      "download.autoUpdate": "Po instalacji VoiceTyper sam sprawdza nowe wydania w tle (co 30 minut i przy każdym otwarciu okna) i pokazuje dokładny numer kompilacji, np. „2.13.0 (build 157)”, w panelu bocznym oraz w zakładce System.",
      "download.linkManifest": "Manifest aktualizacji (JSON)",
      "download.linkNotes": "Opis wydania",
      "download.linkRepo": "Repozytorium GitHub",

      "install.title": "Instrukcja instalacji krok po kroku",
      "install.steps": "<strong>1.</strong> Pobierz <code>VoiceTyper-Setup.exe</code> i uruchom instalator (nie wymaga uprawnień administratora).<br><strong>2.</strong> Instalator utworzy skrót w Menu Start i opcjonalnie na pulpicie oraz doda wpis do panelu odinstalowania Windows.<br><strong>3.</strong> Przy pierwszym starcie 3-krokowy kreator skalibruje mikrofon i pobierze wybrany model Whisper offline do <code>%LOCALAPPDATA%\\VoiceTyper\\models</code>.<br><strong>4.</strong> Przytrzymaj <kbd>F9</kbd> w dowolnym programie, aby dyktować.",
      "migrate.title": "Masz jeszcze wersję 1.0.0 (Python) i nie widzisz aktualizacji?",
      "migrate.body": "Wersja <strong>1.x</strong> to poprzednia linia wydań (Python, ostatnia kompilacja to <strong>build 85</strong>). Jej okno „Aktualizacje” domyślnie patrzy na <em>kanał testowy</em>, w którym najnowsze wydanie to build 82 — dlatego pokazuje „Aktualna”. Aby przejść na obecną wersję (Rust 2.x):<br><strong>1.</strong> W starym oknie ustaw <strong>Kanał wydań → Stabilne</strong> i kliknij „Sprawdź aktualizacje”. Powinno pokazać <strong>2.13.0 (build 157 lub nowszy)</strong>.<br><strong>2.</strong> Jeśli tak się nie stanie, pobierz <code>VoiceTyper-Setup.exe</code> przyciskiem powyżej — instalator nowej wersji możesz uruchomić bezpośrednio.<br><strong>3.</strong> Odinstaluj starą wersję 1.0.0 (Ustawienia → Aplikacje → VoiceTyper), żeby nie działały dwie kopie i nie walczyły o skrót <kbd>F9</kbd>. Ustawienia starej wersji nie są przenoszone — nowa ma własny kreator konfiguracji.",
      "verify.title": "Weryfikacja integralności (PowerShell)",
      "verify.intro": "Porównaj sumę kontrolną pobranego instalatora z oficjalnym <code>SHA256SUMS.txt</code> lub <code>update-manifest.json</code>:",
      "verify.copy": "Kopiuj",
      "verify.copied": "Skopiowano",
      "verify.copyAria": "Kopiuj polecenie PowerShell",

      "changelog.eyebrow": "Co nowego",
      "changelog.heading": "Najnowsze ulepszenia i historia wydań",
      "changelog.desc": "Lista ostatnich stabilnych wydań pobierana automatycznie z GitHub Releases.",
      "releases.summaryFallback": "Samodzielny instalator per-user dla Windows x64.",

      "log.1.tag": "v2.13.0 · Chmura",
      "log.1.badge": "Jak GoBart",
      "log.1.title": "Chmura jako pierwszy wybór — jak GoBart",
      "log.1.body": "Silnik <strong>Groq Whisper Cloud</strong> (whisper-large-v3-turbo) jest teraz pierwszą i wyróżnioną opcją STT — jak dyktowanie w klawiaturze GoBart: ok. 1 s odpowiedzi, wysoka jakość polszczyzny i zero dużych plików na dysku. Offline zostaje pierwszą ścieżką boczną (lokalny Whisper z własną kwantyzacją, własny serwer STT). Przy silniku chmurowym karta lokalnych modeli pokazuje łącznie zajmowaną objętość i pozwala <strong>usunąć wszystkie pliki jednym kliknięciem</strong> (dwukrotne kliknięcie jako potwierdzenie). Onboarding pyta teraz, czy chcesz chmurę (zalecane), czy offline.",
      "log.2.tag": "v2.12.0 · Kontekst",
      "log.2.badge": "Per aplikacja",
      "log.2.title": "Ten sam dźwięk, inny kontekst",
      "log.2.body": "Każdy profil może nieść <strong>własne terminy</strong> — nazwy repozytoriów i komend w edytorze, nazwiska klientów w mailu, kryptonimy w czacie — które trafiają do promptu modelu <em>przed</em> słownikiem osobistym, ale tylko w oknie, które pasuje do profilu. Szablony mają gotowe przykłady, a przycisk <strong>„Dodaj dla &lt;aplikacja&gt;”</strong> nie tworzy już duplikatów. Doszło też uczenie się słowników personalnych z korekt tekstu wstawionego przez aplikację (poprawka litery w dokumencie = trzy wystąpienia na raz) oraz tygodniowy raport <strong>„Ten tydzień”</strong> na dashboardzie — zaoszczędzony czas, liczba dyktowań i słów.",
      "log.3.tag": "v2.11.0 · Podpis",
      "log.3.badge": "Bez „Nieznanego wydawcy”",
      "log.3.title": "Gotowość na podpis cyfrowy",
      "log.3.body": "Pipeline Authenticode jest w repo i czeka na certyfikat: <code>scripts/sign-file.ps1</code> obsługuje <strong>Azure Trusted Signing</strong> (klucz zostaje w HSM, certyfikat odnawiany automatycznie — dokładnie to, czego oczekuje SmartScreen) oraz klasyczny <strong>certyfikat PFX</strong> z sekretów. Exe podpisujemy <em>przed</em> pakowaniem do instalatora, każdy podpis ma timestamp, a <code>signtool verify /pa</code> przerywa build przy złym podpisie. Konfiguracja krok po kroku jest w <code>SIGNING.md</code>; bez sekretów wszystko działa jak dotąd.",
      "log.4.tag": "v2.10.0 · Jakość",
      "log.4.badge": "Powtarzalne buildy",
      "log.4.title": "Ten sam instalator, za każdym razem",
      "log.4.body": "<code>Cargo.lock</code> trafił do repozytorium, a każdy build używa <code>--locked</code> — zależności nie mogą się już zmienić „przy okazji” między jednym wydaniem a drugim. Dependabot pilnuje crate'ów i akcji GitHub (tygodniowe, pogrupowane PR-y; major <code>egui</code>, <code>eframe</code> i <code>whisper-rs</code> świadomie poza automatem, bo wymagają ręcznych testów audio i UI), a <code>cargo clippy</code> i <code>cargo audit</code> raportują w CI w trybie doradczym. Pierwszy publiczny <a href=\"https://github.com/rejson59/voice-typer/blob/main/CHANGELOG.md\">CHANGELOG</a> zbiera całą drogę od 2.4.0. Zachowanie aplikacji bez zmian.",
      "log.5.tag": "v2.9.0 · Wygody",
      "log.5.badge": "Mniej klikania",
      "log.5.title": "Model pobierze się sam, a ustawienia pójdą z Tobą",
      "log.5.body": "Brak modelu w Ollamie? Jedno kliknięcie uruchamia <code>ollama pull</code> <strong>w tle</strong> — okno zostaje responsywne, a po zakończeniu lista modeli odświeża się sama. Przy polu klucza Groq jest teraz <strong>Sprawdź klucz</strong> (zapytanie o listę modeli, żadnego audio). Słownik osobisty i profile aplikacji można <strong>wyeksportować do JSON-a</strong> bez kluczy, statystyk i historii i <strong>zaimportować na innym komputerze</strong> — import scala z obecnymi ustawieniami i niczego nie kasuje. A przy zgłoszeniu problemu wystarczy <strong>Kopiuj diagnostykę</strong>: wersja, silnik, RTF i ostatnie 40 wpisów logu lądują w schowku.",
      "log.6.tag": "v2.8.0 · faster-whisper",
      "log.6.badge": "Wybierasz silnik",
      "log.6.title": "Dyktowanie przez własny serwer faster-whisper",
      "log.6.body": "Nowy silnik <strong>faster-whisper-server (lokalny)</strong> rozmawia z serwerem, który już masz: <code>faster-whisper-server</code>, Speaches albo whisper.cpp server. Podajesz tylko adres bazowy — VoiceTyper sam dokleja <code>/v1/audio/transcriptions</code> lub wykrywa <code>/inference</code>. Przycisk <strong>Wykryj serwer</strong> przeskanuje porty 8000, 8001 i 8080, <strong>Sprawdź połączenie</strong> pokaże modele serwera, a klucz API (gdy potrzebny) jest szyfrowany DPAPI. GPU i kwantyzację wybiera serwer, więc instalator VoiceTypera nie puchnie o drugi stos ML.",
      "log.7.tag": "v2.7.0 · Vulkan",
      "log.7.badge": "GPU w standardzie",
      "log.7.title": "Rozpoznawanie mowy liczone na karcie graficznej",
      "log.7.body": "Instalator zawiera teraz silnik <strong>Vulkan</strong>: model Whisper liczy się na GPU (NVIDIA, AMD, Intel — dowolna karta ze sterownikiem), co dla Large v3 Turbo zamienia kilkanaście sekund w 2–4 s. Gdy karta jest zajęta, za słaba albo jej brak, whisper.cpp <strong>sam wraca do CPU</strong> — jeden instalator dla wszystkich komputerów. Obok exe jedzie <code>vulkan-1.dll</code>, więc aplikacja uruchomi się także tam, gdzie sterownik grafiki nie zainstalował systemowej kopii loadera. W <em>System → Diagnostyka wydajności</em> widać aktywny tryb (GPU/CPU) i przełącznik „Używaj GPU (Vulkan)”; RTF po pierwszym zdaniu mówi, czy przyspieszenie naprawdę zadziałało.",
      "log.8.tag": "v2.6.0 · Rust",
      "log.8.badge": "Podgląd na żywo",
      "log.8.title": "Widzisz zdanie, zanim je wypowiesz do końca",
      "log.8.body": "HUD pokazuje teraz <strong>rosnące zdanie w trakcie mówienia</strong>: najlżejszy pobrany model (domyślnie <code>tiny</code>, 2 wątki) rozpoznaje ostatnie ~4 s mowy co ~0,9 s i wyświetla wynik w pasku — wyłącznie jako podgląd, więc błędne rozpoznanie nigdy nie trafi do maila. Tempo samo się zwalnia, gdy komputer nie nadąża. Doszły <strong>gotowe szablony profili</strong> (Slack/Teams/Discord, poczta, edytor kodu/terminal) — jeden wybór z listy zamiast wpisywania nazw procesów — a po <strong>benchmarku 10 s</strong> aplikacja sama proponuje lżejszy model, gdy wynik mówi, że obecny nie nadąża za mową.",
      "log.9.tag": "v2.5.0 · Rust",
      "log.9.badge": "AI w tle, profile, słownik",
      "log.9.title": "Tekst wpada od razu, a AI poprawia go w tle",
      "log.9.body": "Korekta AI nie blokuje już wpisywania: rozpoznany tekst pojawia się natychmiast, a model poprawia go chwilę później — o ile nie zaczniesz pisać i kursor zostanie na końcu wstawionego zdania (wtedy Twoje zmiany mają pierwszeństwo). Doszły <strong>profile aplikacji</strong>: w każdym programie możesz wymusić inny format, włączyć lub wyłączyć AI Polish i dopisać własne wymagania („pisz krótko, bez emoji”) — profil dopasowuje się po nazwie procesu okna. <strong>Słownik osobisty uczy się sam</strong>: słowa, które piszesz z klawiatury, a których nie zna żaden słownik (nazwy firm, bibliotek, nazwiska), po trzech wystąpieniach trafiają do zatwierdzenia, a potem do podpowiedzi dla rozpoznawania mowy i poza zasięg autokorekty. HUD pokazuje wreszcie <strong>podgląd rozpoznanego tekstu</strong> na żywo, więc widzisz, że dyktowanie działa, jeszcze zanim przełączysz się do okna docelowego.",
      "log.10.tag": "v2.4.0 · Rust",
      "log.10.badge": "Pakiet szybkości",
      "log.10.title": "Model gotowy w pamięci, presety i cofanie dyktowania",
      "log.10.body": "Po starcie aplikacja wczytuje wybrany model Whisper w tle, więc pierwsze dyktowanie nie płaci już 2–5 s za czytanie pliku z dysku — w zakładce <em>Mowa i AI</em> widać status „Model w pamięci”. Doszły kwantyzowane modele <em>Base Q5</em> (57 MB) i <em>Small Q5</em> (190 MB), około 3× szybsze od pełnych odpowiedników, oraz trzy presety: <strong>Szybkość</strong>, <strong>Zbalansowany</strong> i <strong>Jakość</strong>. Nowy skrót <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Backspace</kbd> cofa ostatnie dyktowanie, a drugie naciśnięcie wpisuje je ponownie — już bez korekty AI. W zakładce <em>System</em> pojawiła się diagnostyka wydajności: RTF (ile sekund pracy kosztuje sekunda mowy), czasy STT/AI i benchmark 10 s, a kanał wydań <strong>Stabilne / Testowe</strong> jest wreszcie podłączony do aktualizatora.",
      "log.11.tag": "v2.4.0 · Rust",
      "log.11.badge": "Migracja z 1.x",
      "log.11.title": "Aktualizator rozumie też stare źródło wydań",
      "log.11.body": "Jeśli w polu źródła aktualizacji podasz adres listy wydań GitHub (domyślny adres starej wersji 1.x), aplikacja nie kończy się już błędem — wybiera najnowsze <em>stabilne</em> wydanie i porównuje wersję oraz numer kompilacji, pomijając wersje testowe i szkice. Dzięki temu migracja ze starej linii <code>voicetyper-windows-85</code> na 2.3.x działa również przez ręcznie ustawione źródło.",
      "log.12.tag": "v2.3.2 · Rust",
      "log.12.badge": "Aktualizacje w tle",
      "log.12.title": "Nowa wersja pojawia się sama",
      "log.12.body": "Aplikacja działa w zasobniku przez wiele dni, więc teraz sprawdza aktualizacje także w tle — co 30 minut i przy każdym otwarciu okna — zamiast tylko raz przy starcie. Manifest jest pobierany z pominięciem 10-minutowego cache CDN GitHuba, numer kompilacji (np. <em>2.3.2 (build 118)</em>) jest wpisany w wersję i porównywany, więc przebudowania tej samej wersji też się pojawiają, a o nowej wersji informuje pigułka HUD, baner i odnośnik w panelu bocznym.",
      "log.13.tag": "v2.3.1 · Rust",
      "log.13.badge": "Język i szybkość",
      "log.13.title": "Polski zostaje polskim — i szybciej",
      "log.13.body": "Rozpoznawanie mowy dostaje polski kontekst startowy i blokadę języka, więc szum nie zamienia dyktowania w duńskie czy angielskie zdania, a takie fragmenty są pomijane zamiast wpisywane. Korekta AI ma budżet 9 s, odrzuca odpowiedzi przetłumaczone, streszczające lub odmowne, a lokalny model jest wczytywany raz po starcie i trzymany w pamięci (keep_alive 30 min). Cisza jest wycinana przed transkrypcją, wątki dobierane do rdzeni fizycznych, a przy zbyt wolnym modelu aplikacja sama to zgłasza.",
      "log.14.tag": "v2.3.0 · Rust",
      "log.14.badge": "Autokorekta pisania",
      "log.14.title": "Autokorekta w każdej aplikacji, jak w telefonie",
      "log.14.body": "VoiceTyper obserwuje pisane słowa i po spacji sam dodaje brakujące polskie znaki („slowo” → „słowo”, „dzien” → „dzień”), poprawia przestawione litery („neiodpowiedniej” → „nieodpowiedniej”) oraz — opcjonalnie — pojedyncze literówki. Słowniki 30 000 form polskich i 20 000 angielskich są wkompilowane w aplikację, a pola haseł, terminale i menedżery haseł są zawsze pomijane.",
      "log.15.tag": "v2.2.0 · Rust",
      "log.15.badge": "Dyktowanie na żywo",
      "log.15.title": "Wpisywanie zdań w trakcie mówienia",
      "log.15.body": "VoiceTyper rozpoznaje i wkleja gotowe zdania przy naturalnych pauzach, w ścisłej kolejności, bez czekania na koniec wypowiedzi. Długie monologi nie gubią już pierwszych zdań, a wklejanie przez schowek natychmiast przywraca jego wcześniejszą zawartość.",
      "log.16.tag": "v2.1.0 · Rust",
      "log.16.badge": "HUD & VAD",
      "log.16.title": "Pływający HUD, ikona stanu w trayu i auto-stop VAD",
      "log.16.body": "Niekradnąca fokusu pigułka stanu u dołu monitora z poziomem głosu, dynamiczna ikona zasobnika Windows, automatyczne zatrzymywanie po ciszy w trybie Przełącznik oraz bezpieczna kopia konfiguracji JSON.",
      "log.17.tag": "v2.0.0 · Rust",
      "log.17.badge": "Windows x64",
      "log.17.title": "Przepisanie w 100% na natywny Rust",
      "log.17.body": "Instalator ~6 MB, błyskawiczny start bez Pythona i WebView2, własny pasek tytułu z Windows Aero Snap, zasobnik systemowy, blokada wielu instancji, lokalny Whisper GGML, Ollama AI i pliki audio (TXT/MD/SRT).",
      "log.18.tag": "Bezpieczeństwo",
      "log.18.badge": "SHA-256 & DPAPI",
      "log.18.title": "Weryfikowane aktualizacje SHA-256 i szyfrowanie DPAPI",
      "log.18.body": "Wbudowany aktualizator sprawdza manifest JSON lub GitHub Releases, weryfikuje kryptograficznie SHA-256 przed instalacją, a klucze API i historię chroni Windows DPAPI.",

      "faq.eyebrow": "Częste pytania",
      "faq.heading": "Najważniejsze odpowiedzi",
      "faq.q1": "Czy VoiceTyper działa całkowicie bez internetu?",
      "faq.a1": "Tak. Po jednorazowym pobraniu wybranego modelu <strong>Whisper GGML</strong> (<code>tiny</code> ~75 MB, <code>base</code>, <code>small</code> lub <code>large-v3-turbo-q5</code>) do <code>%LOCALAPPDATA%\\VoiceTyper\\models</code> całe rozpoznawanie mowy — a także korekta AI przez lokalną Ollamę — działa w 100% offline, bez wysyłania nagrań na zewnętrzne serwery.",
      "faq.q2": "Czy muszę mieć zainstalowanego Pythona, WebView2 albo uprawnienia administratora?",
      "faq.a2": "Nie. VoiceTyper jest skompilowany do pojedynczego natywnego pliku <code>VoiceTyper.exe</code> w języku Rust (~6 MB w instalatorze) i instaluje się wyłącznie dla Twojego konta użytkownika w Windows (per-user), tworząc skrót w Menu Start bez prośby o uprawnienia administratora.",
      "faq.q3": "W jakich aplikacjach działa dyktowanie?",
      "faq.a3": "W praktycznie każdej aplikacji na Windows: w przeglądarkach (Chrome, Edge, Firefox), Outlooku, Teamsach, Slacku, Discordzie, Wordzie, Notatniku, VS Code i terminalach. Jedynym wyjątkiem narzuconym przez Windows są okna uruchomione „Jako administrator” — aby pisać także w nich, uruchom VoiceTyper z tym samym poziomem uprawnień.",
      "faq.q4": "Jak działają aktualizacje programu?",
      "faq.a4": "Wbudowany aktualizator w zakładce <em>System</em> sprawdza manifest <code>update-manifest.json</code> lub GitHub Releases, pobiera <code>VoiceTyper-Setup.exe</code> w tle, obowiązkowo weryfikuje kryptograficzną sumę kontrolną SHA-256 i uruchamia instalator dopiero po Twoim potwierdzeniu, zachowując całą konfigurację w <code>%LOCALAPPDATA%\\VoiceTyper</code>.",
      "faq.q5": "Czy potrzebuję płatnego klucza API, żeby korzystać z aplikacji?",
      "faq.a5": "Nie — lokalne modele Whisper GGML (<code>tiny</code>, <code>base</code>, <code>base-q5_1</code>, <code>small</code>, <code>small-q5_1</code>, <code>large-v3-turbo-q5</code>) oraz lokalna Ollama dla AI Polish i edycji <kbd>F10</kbd> są całkowicie darmowe i działają lokalnie. Własny klucz API (Groq, Deepgram lub serwer OpenAI-compatible) jest wyłącznie opcjonalnym dodatkiem.",

      "footer.license": "Open Source na licencji MIT",
      "footer.repo": "Repozytorium GitHub",
      "footer.latest": "Najnowsze wydanie",
      "footer.issues": "Zgłoś błąd lub pomysł",
      "footer.mit": "Licencja MIT"
    },
    en: {
      pageTitle: "VoiceTyper — Local Offline Voice Dictation for Windows 10/11",
      "lang.toggleTitle": "Switch to Polish",

      "a11y.skip": "Skip to content",
      "a11y.brandHome": "VoiceTyper — home page",
      "a11y.mainNav": "Main navigation",
      "a11y.theme": "Toggle color theme",
      "a11y.themeTitle": "Toggle theme (light / dark)",
      "a11y.demoRegion": "Interactive preview of VoiceTyper in action",
      "a11y.demoTabs": "Choose a demo scenario",

      "nav.features": "Features",
      "nav.engines": "Speech Engines",
      "nav.privacy": "Privacy",
      "nav.download": "Download",
      "nav.changelog": "What's New",
      "nav.faq": "FAQ",

      "release.latest": "Latest release",
      "release.tagged": "Release {label}",
      "release.sizeUnknown": "Windows installer",
      "release.dateUnknown": "Latest release",
      "release.latestShort": "Latest",
      "release.sizeFallbackHero": "Per-user installer",
      "release.dateFallbackHero": "Always the latest stable version",
      "release.titleFallback": "VoiceTyper for Windows (64-bit)",
      "release.sizeFallbackCard": "Lightweight native Rust binary",
      "release.dateFallbackCard": "Latest release on GitHub",

      "hero.title1": "Dictate anywhere",
      "hero.title2": "100% offline on Windows.",
      "hero.lead": "Lightweight Windows tray app that transcribes speech locally in RAM, types finished sentences live into any app as you speak, never drops the start of a long dictation, and never uploads your audio to the cloud.",
      "hero.downloadCta": "Download VoiceTyper for Windows",
      "hero.githubCta": "View on GitHub",

      "trust.noAdmin": "No administrator rights and no Python",
      "trust.offlineModel": "Offline <code>tiny</code> model bundled with the installer",
      "trust.noAccounts": "No accounts, subscriptions or dictation limits",

      "demo.tabChat": "Message",
      "demo.tabEmail": "Email",
      "demo.tabRewrite": "AI editing (F10)",
      "demo.replay": "Replay",
      "demo.replayTitle": "Replay the demo",
      "demo.keyTitle": "Click to replay the scenario",
      "demo.stateListening": "Listening live…",
      "demo.stateDone": "Done · text inserted",
      "demo.stateInserted": "Inserted into the text field",

      "steps.heading": "How VoiceTyper works in three steps",
      "steps.step1Title": "Hold <kbd>F9</kbd>",
      "steps.step1Desc": "Use a single key, a multi-key shortcut (e.g. <kbd>Ctrl+Shift+Space</kbd>) or the mouse side buttons <kbd>X1</kbd>/<kbd>X2</kbd>. You can also enable toggle mode.",
      "steps.step2Title": "Speak freely",
      "steps.step2Desc": "Words appear live in any text field — in a browser, Word, Slack or a code editor — while you are still speaking.",
      "steps.step3Title": "Release — done",
      "steps.step3Desc": "VoiceTyper closes the punctuation, removes repeats at sentence boundaries, restores the music volume and quietly returns to the tray.",

      "features.eyebrow": "Capabilities",
      "features.heading": "Built for everyday typing without lag",
      "features.desc": "Every element — from in-memory audio capture to native Unicode character input — is designed for low latency and full user control.",

      "feat.realtimeTitle": "Live typing, word by word",
      "feat.realtimeDesc": "In the default live mode, text appears in the focused field through native Win32 <code>SendInput</code> (<code>KEYEVENTF_UNICODE</code>, &lt;1 ms delay) without overwriting the clipboard. <code>LocalAgreement</code> stabilization and a 0.22 s audio lookahead eliminate flicker and clipped syllables.",
      "tags.autoStop": "Auto-stop on silence",
      "feat.nativeTitle": "Native Rust and offline local Whisper GGML",
      "feat.nativeDesc": "The app weighs just ~6 MB in the installer, starts instantly without heavy runtimes and runs local <strong>Whisper GGML</strong> models (<code>tiny</code>, <code>base</code>, <code>small</code>, <code>large-v3-turbo-q5</code>) straight in RAM.",
      "feat.liveTitle": "Live dictation — sentences appear while you speak",
      "feat.liveDesc": "Finished sentences are recognized and typed into the focused app on natural pauses (0.35–2.5 s sensitivity), in exact order, without waiting for you to stop talking. Long monologues are split on quiet windows so Whisper never drops the beginning, and clipboard pasting restores your previous clipboard instantly.",
      "feat.fixTitle": "Typing autocorrect in every app",
      "feat.fixDesc": "Phone-keyboard style: on every space VoiceTyper restores missing Polish diacritics („slowo” → „słowo”), fixes swapped letters („neiodpowiedniej” → „nieodpowiedniej”) and optionally single-letter typos. 30k Polish + 20k English forms are embedded offline, and password fields, terminals and password managers are always skipped.",
      "feat.aiTitle": "Voice AI editing (<kbd>F10</kbd>) — also offline via Ollama",
      "feat.aiDesc": "Select text in any app, hold F10, and say “make it two sentences” or “translate to English”. Works with local Ollama (localhost), LM Studio / OpenAI-compatible servers, or Groq Cloud.",
      "feat.filesTitle": "Offline Audio & Video Transcription",
      "feat.filesDesc": "Drag & drop MP3, WAV, M4A, OGG, MP4, or MKV files to generate local timestamped transcripts exported to TXT, Markdown, or SRT subtitles.",
      "feat.snippetsTitle": "Dictionary, Voice Snippets & Commands",
      "feat.snippetsDesc": "Multi-line templates (e.g. “formal signature”, “meeting notes”) with <code>{date}</code>, <code>{time}</code> and <code>{clipboard}</code> variables, Polish/English editing commands, and full clipboard protection.",
      "feat.trayTitle": "Live dictation, tray ergonomics and 2-second updates",
      "feat.trayDesc": "VoiceTyper types finished sentences while you speak (with a word counter in the HUD pill), never loses the start of a long utterance and pastes text through the clipboard with its previous content restored instantly. Plus a focus-stealing-free floating HUD with a voice-level meter, a dynamic status icon in the Windows tray, auto-stop on silence (VAD), time-saved statistics, safe JSON configuration export/import and a SHA-256-verified updater.",
      "tags.mouseButtons": "Mouse side buttons",
      "tags.werBenchmark": "Model WER benchmark",

      "engines.eyebrow": "Speech recognition engines",
      "engines.heading": "Choose speed, accuracy and privacy level",
      "engines.desc": "All local engines work without limits and without a network connection once the weights are downloaded. The settings also include a built-in benchmark comparing time and WER on your own voice.",
      "engines.thModel": "Model / engine",
      "engines.thMode": "Mode",
      "engines.thSpeed": "Speed",
      "engines.thQuality": "Polish quality",
      "engines.thBest": "Best for",
      "engines.recommended": "Recommended",
      "engines.offline": "100% offline",
      "engines.row1Sub": "Native local Whisper in Rust (466 MB)",
      "engines.row1Speed": "Fast on CPU",
      "engines.row1Quality": "Very high",
      "engines.row1Best": "Everyday Polish dictation without cloud or GPU",
      "engines.ultralight": "Ultralight",
      "engines.row2Sub": "75 MB / 142 MB · one-click download to LocalAppData",
      "engines.row2Speed": "Instant",
      "engines.row2Quality": "Good",
      "engines.row2Best": "Low-RAM laptops and instant notes",
      "engines.row3Sub": "547 MB · quantized studio-grade model",
      "engines.row3Speed": "Medium / fast",
      "engines.row3Quality": "Highest locally",
      "engines.row3Best": "Long audio transcriptions and technical terminology",
      "engines.row4Name": "Local Ollama / OpenAI-compatible",
      "engines.localAI": "100% local AI",
      "engines.row4Sub": "AI Polish correction and F10 selection editing on localhost",
      "engines.noCloud": "Zero cloud",
      "engines.row4Speed": "Depends on the model",
      "engines.row4Quality": "Very high",
      "engines.row4Best": "Private text editing without sending data off the PC",
      "engines.byok": "Optional BYOK",
      "engines.row5Sub": "Your own API key encrypted with Windows DPAPI",
      "engines.apiKey": "Own API key",
      "engines.row5Quality": "Highest",
      "engines.row5Best": "Ultra-low latency on very weak CPUs",

      "privacy.eyebrow": "Privacy & security",
      "privacy.heading": "Your voice stays in RAM",
      "privacy.intro": "VoiceTyper was built privacy-first — no telemetry, no account creation and no microphone uploads to anyone else's servers.",
      "privacy.item1Title": "Audio never touches the disk",
      "privacy.item1Desc": "The microphone stream is processed exclusively in RAM buffers and wiped immediately after transcription. No sound files are created, not even temporarily.",
      "privacy.item2Title": "Offline by choice",
      "privacy.item2Desc": "You pick the recognition engine explicitly: Groq cloud (whisper-large-v3-turbo, recommended) or 100% offline — local Whisper GGML or your own STT server. Cloud modes require consciously providing your own API key.",
      "privacy.item3Title": "Windows DPAPI encryption",
      "privacy.item3Desc": "The optional dictation history (which you can disable entirely) and optional API keys are encrypted with the Windows DPAPI mechanism bound to your account.",
      "privacy.item4Title": "Open source and SHA-256 checksums",
      "privacy.item4Desc": "All source code and the installer build process in GitHub Actions are public under the MIT license. Every release publishes a verified <code>SHA256SUMS.txt</code> file.",

      "download.eyebrow": "Download & installation",
      "download.heading": "Native Rust app — instant start, zero heavy runtimes",
      "download.desc": "A standalone executable for Windows 10/11 (x64) with no Python, no Electron and no WebView2. It installs only into the user's own directory (no UAC) with a Start menu shortcut and a full uninstaller.",
      "download.stableBadge": "Stable Windows release (Rust)",
      "download.factFile": "Installer file",
      "download.factSize": "Size",
      "download.factDate": "Published",
      "download.factRequirements": "Requirements",
      "download.requirements": "Windows 10 / 11 (x64), microphone",
      "download.button": "Download VoiceTyper-Setup.exe",
      "download.autoUpdate": "After installation VoiceTyper checks for new releases in the background (every 30 minutes and whenever the window is opened) and shows the exact build number, e.g. “2.13.0 (build 157)”, in the sidebar and the System tab.",
      "download.linkManifest": "Update manifest (JSON)",
      "download.linkNotes": "Release notes",
      "download.linkRepo": "GitHub repository",

      "install.title": "Step-by-step installation guide",
      "install.steps": "<strong>1.</strong> Download <code>VoiceTyper-Setup.exe</code> and run the installer (no administrator rights required).<br><strong>2.</strong> The installer creates a Start menu shortcut and optionally a desktop one, and adds an entry to the Windows uninstall panel.<br><strong>3.</strong> On first launch, a 3-step wizard calibrates your microphone and downloads the selected offline Whisper model to <code>%LOCALAPPDATA%\\VoiceTyper\\models</code>.<br><strong>4.</strong> Hold <kbd>F9</kbd> in any app to dictate.",
      "migrate.title": "Still on version 1.0.0 (Python) and not seeing updates?",
      "migrate.body": "Version <strong>1.x</strong> is the previous release line (Python; the last build was <strong>build 85</strong>). Its Updates window watches the <em>beta channel</em> by default, where the newest release is build 82 — that is why it shows “Up to date”. To move to the current version (Rust 2.x):<br><strong>1.</strong> In the old app, set <strong>Release channel → Stable</strong> and click “Check for updates”. It should show <strong>2.13.0 (build 157 or newer)</strong>.<br><strong>2.</strong> If that does not help, download <code>VoiceTyper-Setup.exe</code> with the button above — you can run the new installer directly.<br><strong>3.</strong> Uninstall the old 1.0.0 (Settings → Apps → VoiceTyper) so the two copies do not fight over the <kbd>F9</kbd> shortcut. Settings from the old version are not migrated — the new one has its own setup wizard.",
      "verify.title": "Integrity verification (PowerShell)",
      "verify.intro": "Compare the downloaded installer's checksum with the official <code>SHA256SUMS.txt</code> or <code>update-manifest.json</code>:",
      "verify.copy": "Copy",
      "verify.copied": "Copied",
      "verify.copyAria": "Copy the PowerShell command",

      "changelog.eyebrow": "What's New",
      "changelog.heading": "Recent Improvements & Release History",
      "changelog.desc": "Latest stable Windows builds hydrated automatically from GitHub Releases.",
      "releases.summaryFallback": "Standalone per-user Windows x64 installer.",

      "log.1.tag": "v2.13.0 · Cloud",
      "log.1.badge": "GoBart-style",
      "log.1.title": "Cloud as the first choice — GoBart-style",
      "log.1.body": "The <strong>Groq Whisper Cloud</strong> engine (whisper-large-v3-turbo) is now the first, highlighted STT option — like dictation in the GoBart keyboard: ~1 s responses, high Polish quality and zero large files on disk. Offline stays the first side path (local Whisper with custom quantization, your own STT server). When a cloud engine is active, the local models card shows the total disk usage and lets you <strong>delete all files with one click</strong> (double-click as confirmation). Onboarding now asks whether you want the cloud (recommended) or offline.",
      "log.2.tag": "v2.12.0 · Context",
      "log.2.badge": "Per app",
      "log.2.title": "Same audio, different context",
      "log.2.body": "Each profile can carry <strong>its own terms</strong> — repository and command names in the editor, client surnames in mail, codenames in chat — injected into the model prompt <em>before</em> the personal dictionary, but only in a window matching the profile. Templates ship with ready examples, and the <strong>“Add for &lt;app&gt;”</strong> button no longer creates duplicates. Personal dictionaries also learn from corrections to app-inserted text (fixing one letter in the document counts as three occurrences at once), and the dashboard gained a weekly <strong>“This week”</strong> report — time saved, dictations and words.",
      "log.3.tag": "v2.11.0 · Signing",
      "log.3.badge": "No “Unknown publisher”",
      "log.3.title": "Ready for code signing",
      "log.3.body": "The Authenticode pipeline is in the repo and waits for a certificate: <code>scripts/sign-file.ps1</code> supports <strong>Azure Trusted Signing</strong> (the key stays in an HSM, the certificate renews automatically — exactly what SmartScreen expects) and a classic <strong>PFX certificate</strong> from secrets. The exe is signed <em>before</em> installer packaging, every signature is timestamped, and <code>signtool verify /pa</code> aborts the build on a bad signature. Step-by-step configuration lives in <code>SIGNING.md</code>; without secrets everything behaves as before.",
      "log.4.tag": "v2.10.0 · Hygiene",
      "log.4.badge": "Reproducible builds",
      "log.4.title": "The same installer, every single time",
      "log.4.body": "<code>Cargo.lock</code> landed in the repository and every build uses <code>--locked</code> — dependencies can no longer change “in passing” between releases. Dependabot watches crates and GitHub Actions (weekly grouped PRs; major <code>egui</code>, <code>eframe</code> and <code>whisper-rs</code> bumps are deliberately kept out of automation because they need manual audio and UI testing), and <code>cargo clippy</code> + <code>cargo audit</code> report in CI in advisory mode. The first public <a href=\"https://github.com/rejson59/voice-typer/blob/main/CHANGELOG.md\">CHANGELOG</a> collects the whole road from 2.4.0. App behaviour unchanged.",
      "log.5.tag": "v2.9.0 · Convenience",
      "log.5.badge": "Fewer clicks",
      "log.5.title": "The model downloads itself, and your settings travel with you",
      "log.5.body": "Missing an Ollama model? One click starts <code>ollama pull</code> <strong>in the background</strong> — the window stays responsive and the model list refreshes itself afterwards. The Groq key field now has a <strong>Test key</strong> button (a model-list request, no audio). The personal dictionary and app profiles can be <strong>exported to JSON</strong> without keys, statistics or history and <strong>imported on another computer</strong> — the import merges with current settings and deletes nothing. And when filing an issue, <strong>Copy diagnostics</strong> is enough: version, engine, RTF and the last 40 log entries land on the clipboard.",
      "log.6.tag": "v2.8.0 · faster-whisper",
      "log.6.badge": "Pick your engine",
      "log.6.title": "Dictation through your own faster-whisper server",
      "log.6.body": "The new <strong>faster-whisper-server (local)</strong> engine talks to a server you already have: <code>faster-whisper-server</code>, Speaches or a whisper.cpp server. You only provide the base URL — VoiceTyper appends <code>/v1/audio/transcriptions</code> or detects <code>/inference</code> itself. <strong>Detect server</strong> scans ports 8000, 8001 and 8080, <strong>Test connection</strong> lists the server's models, and the API key (when needed) is DPAPI-encrypted. GPU and quantization are the server's business, so the VoiceTyper installer does not grow a second ML stack.",
      "log.7.tag": "v2.7.0 · Vulkan",
      "log.7.badge": "GPU built in",
      "log.7.title": "Speech recognition computed on the GPU",
      "log.7.body": "The installer now ships the <strong>Vulkan</strong> engine: the Whisper model runs on the GPU (NVIDIA, AMD, Intel — any card with a driver), turning a dozen-or-so seconds into 2–4 s for Large v3 Turbo. When the card is busy, too weak or missing, whisper.cpp <strong>falls back to the CPU by itself</strong> — one installer for every computer. <code>vulkan-1.dll</code> ships next to the exe, so the app also starts where the graphics driver never installed the system loader copy. <em>System → Performance diagnostics</em> shows the active mode (GPU/CPU) and the “Use GPU (Vulkan)” toggle; the RTF after the first sentence tells you whether the acceleration really kicked in.",
      "log.8.tag": "v2.6.0 · Rust",
      "log.8.badge": "Live preview",
      "log.8.title": "You see the sentence before you finish saying it",
      "log.8.body": "The HUD now shows the <strong>growing sentence while you speak</strong>: the lightest downloaded model (default <code>tiny</code>, 2 threads) recognizes the last ~4 s of speech every ~0.9 s and displays it in the bar — strictly as a preview, so a wrong guess never reaches your e-mail. The pace throttles automatically when the computer cannot keep up. Also new: <strong>ready-made profile templates</strong> (Slack/Teams/Discord, mail, code editor/terminal — one pick from a list instead of typing process names) and, after the <strong>10 s benchmark</strong>, an automatic suggestion of a lighter model when the current one cannot keep up with speech.",
      "log.9.tag": "v2.5.0 · Rust",
      "log.9.badge": "Background AI, profiles, dictionary",
      "log.9.title": "Text lands instantly, AI polishes it in the background",
      "log.9.body": "AI correction no longer blocks typing: recognized text appears immediately and the model polishes it a moment later — as long as you have not started typing and the cursor is still at the end of the inserted sentence (your own edits take precedence). <strong>App profiles</strong> arrived: in every program you can force a different format, toggle AI Polish and add custom requirements (“write short, no emoji”) — the profile matches by window process name. The <strong>personal dictionary learns by itself</strong>: words you type that no dictionary knows (company names, libraries, surnames) go to approval after three occurrences, then into speech-recognition hints and out of autocorrect's reach. The HUD finally shows a <strong>live preview of recognized text</strong>, so you can see dictation working before you switch to the target window.",
      "log.10.tag": "v2.4.0 · Rust",
      "log.10.badge": "Speed pack",
      "log.10.title": "Model ready in memory, presets, and dictation undo",
      "log.10.body": "At startup the app loads the selected Whisper model in the background, so the first dictation no longer pays 2–5 s for reading the file from disk — the <em>Speech & AI</em> tab shows a “Model in memory” status. Quantized <em>Base Q5</em> (57 MB) and <em>Small Q5</em> (190 MB) models joined — about 3× faster than their full counterparts — plus three presets: <strong>Speed</strong>, <strong>Balanced</strong> and <strong>Quality</strong>. A new <kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Backspace</kbd> shortcut undoes the last dictation, and pressing it again re-inserts the text — without another AI correction. The <em>System</em> tab gained performance diagnostics: RTF (how many seconds of work one second of speech costs), STT/AI timings and a 10 s benchmark, and the <strong>Stable / Beta</strong> release channel is finally wired to the updater.",
      "log.11.tag": "v2.4.0 · Rust",
      "log.11.badge": "1.x migration",
      "log.11.title": "The updater also understands the old release source",
      "log.11.body": "If you point the update source field at a GitHub Releases list (the default address of the old 1.x version), the app no longer fails — it picks the newest <em>stable</em> release and compares version and build number, skipping test versions and drafts. Thanks to that, migrating from the old <code>voicetyper-windows-85</code> line to 2.3.x also works via a manually set source.",
      "log.12.tag": "v2.3.2 · Rust",
      "log.12.badge": "Background updates",
      "log.12.title": "New versions appear on their own",
      "log.12.body": "The app sits in the tray for days, so it now also checks for updates in the background — every 30 minutes and whenever the window is opened — instead of only once at startup. The manifest is fetched with GitHub's 10-minute CDN cache bypassed, the build number (e.g. <em>2.3.2 (build 118)</em>) is embedded in the version and compared, so rebuilds of the same version show up too, and the HUD pill, a banner and a sidebar link announce the new version.",
      "log.13.tag": "v2.3.1 · Rust",
      "log.13.badge": "Language & speed",
      "log.13.title": "Polish stays Polish — and faster",
      "log.13.body": "Speech recognition now receives a Polish starting context and a language lock, so noise no longer turns dictation into Danish or English sentences, and such fragments are skipped instead of typed. AI correction got a 9 s budget, rejects translated, summarizing or refusing answers, and the local model loads once at startup and stays in memory (keep_alive 30 min). Silence is trimmed before transcription, threads are matched to physical cores, and the app reports by itself when the model is too slow.",
      "log.14.tag": "v2.3.0 · Rust",
      "log.14.badge": "Typing autocorrect",
      "log.14.title": "Autocorrect in every app, phone-style",
      "log.14.body": "VoiceTyper watches the words you type and after each space adds missing Polish diacritics (“slowo” → “słowo”, “dzien” → “dzień”), fixes swapped letters (“neiodpowiedniej” → “nieodpowiedniej”) and — optionally — single typos. Dictionaries with 30,000 Polish and 20,000 English forms are compiled into the app, and password fields, terminals and password managers are always skipped.",
      "log.15.tag": "v2.2.0 · Rust",
      "log.15.badge": "Live dictation",
      "log.15.title": "Typing sentences while you speak",
      "log.15.body": "VoiceTyper recognizes and pastes finished sentences at natural pauses, in strict order, without waiting for the end of the utterance. Long monologues no longer lose their first sentences, and clipboard pasting instantly restores the previous clipboard content.",
      "log.16.tag": "v2.1.0 · Rust",
      "log.16.badge": "HUD & VAD",
      "log.16.title": "Floating HUD, tray status icon and VAD auto-stop",
      "log.16.body": "A focus-stealing-free status pill at the bottom of the monitor with a voice level, a dynamic Windows tray icon, automatic stop on silence in Toggle mode and a safe JSON configuration backup.",
      "log.17.tag": "v2.0.0 · Rust",
      "log.17.badge": "Windows x64",
      "log.17.title": "100% rewrite in native Rust",
      "log.17.body": "A ~6 MB installer, instant startup with no Python and no WebView2, a custom title bar with Windows Aero Snap, the system tray, a single-instance lock, local Whisper GGML, Ollama AI and audio files (TXT/MD/SRT).",
      "log.18.tag": "Security",
      "log.18.badge": "SHA-256 & DPAPI",
      "log.18.title": "SHA-256-verified updates and DPAPI encryption",
      "log.18.body": "The built-in updater checks a JSON manifest or GitHub Releases, cryptographically verifies the SHA-256 checksum before installing, and Windows DPAPI protects API keys and history.",

      "faq.eyebrow": "FAQ",
      "faq.heading": "Key answers",
      "faq.q1": "Does VoiceTyper work completely without internet?",
      "faq.a1": "Yes. After a one-time download of the selected <strong>Whisper GGML</strong> model (<code>tiny</code> ~75 MB, <code>base</code>, <code>small</code> or <code>large-v3-turbo-q5</code>) into <code>%LOCALAPPDATA%\\VoiceTyper\\models</code>, all speech recognition — as well as AI correction through local Ollama — works 100% offline, with no recordings sent to external servers.",
      "faq.q2": "Do I need to have Python or WebView2 installed, or administrator rights?",
      "faq.a2": "No. VoiceTyper is compiled into a single native Rust <code>VoiceTyper.exe</code> (~6 MB in the installer) and installs only for your Windows user account (per-user), creating a Start menu shortcut without asking for administrator rights.",
      "faq.q3": "Which apps does dictation work in?",
      "faq.a3": "Practically every Windows app: browsers (Chrome, Edge, Firefox), Outlook, Teams, Slack, Discord, Word, Notepad, VS Code and terminals. The only exception imposed by Windows are windows launched “As administrator” — to type there too, run VoiceTyper with the same privilege level.",
      "faq.q4": "How do app updates work?",
      "faq.a4": "The built-in updater in the <em>System</em> tab checks the <code>update-manifest.json</code> manifest or GitHub Releases, downloads <code>VoiceTyper-Setup.exe</code> in the background, mandatorily verifies the cryptographic SHA-256 checksum and launches the installer only after your confirmation, keeping the whole configuration in <code>%LOCALAPPDATA%\\VoiceTyper</code>.",
      "faq.q5": "Do I need a paid API key to use the app?",
      "faq.a5": "No — local <strong>Whisper GGML</strong> models (<code>tiny</code>, <code>base</code>, <code>base-q5_1</code>, <code>small</code>, <code>small-q5_1</code>, <code>large-v3-turbo-q5</code>) and local Ollama for AI Polish and <kbd>F10</kbd> editing are completely free and run locally. Your own API key (Groq, Deepgram or an OpenAI-compatible server) is a purely optional add-on.",

      "footer.license": "Open Source under the MIT license",
      "footer.repo": "GitHub repository",
      "footer.latest": "Latest release",
      "footer.issues": "Report a bug or idea",
      "footer.mit": "MIT license"
    }
  };

  function dict() {
    return I18N[activeLang] || I18N.pl;
  }

  /* ---------------------------------------------------------------------- */
  /* Language application                                                    */
  /* ---------------------------------------------------------------------- */

  var lastReleaseData = null;
  var lastReleasesList = null;
  var staticChangelog = null;
  var changelogShowingApi = false;

  function captureStaticChangelog() {
    var container = document.getElementById("changelog-list");
    if (container && !staticChangelog) {
      staticChangelog = container.cloneNode(true);
    }
  }

  function restoreStaticChangelog() {
    var container = document.getElementById("changelog-list");
    if (!container || !staticChangelog || !changelogShowingApi) return;
    while (container.firstChild) {
      container.removeChild(container.firstChild);
    }
    var clone = staticChangelog.cloneNode(true);
    while (clone.firstChild) {
      container.appendChild(clone.firstChild);
    }
    changelogShowingApi = false;
  }

  function renderChangelog() {
    var container = document.getElementById("changelog-list");
    if (!container) return;
    if (activeLang === "en" && lastReleasesList) {
      renderRecentReleases(lastReleasesList);
    } else if (activeLang === "pl") {
      restoreStaticChangelog();
    }
  }

  function applyLanguage(lang) {
    activeLang = lang === "en" ? "en" : "pl";
    var d = dict();

    // Snapshot the curated Polish cards before any translation pass touches them.
    captureStaticChangelog();

    document.documentElement.setAttribute("lang", activeLang);
    document.title = d.pageTitle;

    document.querySelectorAll("[data-i18n]").forEach(function (el) {
      var key = el.getAttribute("data-i18n");
      if (key && d[key]) {
        el.textContent = d[key];
      }
    });
    document.querySelectorAll("[data-i18n-html]").forEach(function (el) {
      var key = el.getAttribute("data-i18n-html");
      if (key && d[key]) {
        el.innerHTML = d[key]; // controlled markup from our own dictionary only
      }
    });
    document.querySelectorAll("[data-i18n-aria]").forEach(function (el) {
      var key = el.getAttribute("data-i18n-aria");
      if (key && d[key]) {
        el.setAttribute("aria-label", d[key]);
      }
    });
    document.querySelectorAll("[data-i18n-title]").forEach(function (el) {
      var key = el.getAttribute("data-i18n-title");
      if (key && d[key]) {
        el.setAttribute("title", d[key]);
      }
    });

    var langToggle = document.getElementById("lang-toggle");
    if (langToggle) {
      langToggle.textContent = activeLang === "pl" ? "EN" : "PL";
      langToggle.setAttribute("title", d["lang.toggleTitle"] || "");
    }

    var copyBtn = document.getElementById("copy-hash-btn");
    if (copyBtn) {
      copyBtn.textContent = d["verify.copy"];
    }

    // Re-localize hydrated GitHub release metadata and the changelog list.
    if (lastReleaseData) {
      applyReleaseMetadata(lastReleaseData);
    }
    renderChangelog();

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
    var decimal = activeLang === "pl" ? "," : ".";
    return mb.toFixed(1).replace(".", decimal) + " MB";
  }

  function formatLocaleDate(isoString) {
    if (!isoString) return "";
    var date = new Date(isoString);
    if (isNaN(date.getTime())) return "";
    try {
      return new Intl.DateTimeFormat(activeLang === "en" ? "en-GB" : "pl-PL", {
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
    return source || dict()["release.latestShort"] || "Latest";
  }

  function applyReleaseMetadata(data) {
    if (!data || typeof data !== "object") return;
    lastReleaseData = data;

    var d = dict();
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
    var sizeLabel = installer && installer.size ? formatMegabytes(installer.size) : d["release.sizeUnknown"];
    var dateLabel = formatLocaleDate(data.published_at) || d["release.dateUnknown"];
    var tagLabel = (d["release.tagged"] || "Release {label}").replace("{label}", buildLabel);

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
      el.textContent = tagLabel;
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
        // Direct /releases/latest/download/VoiceTyper-Setup.exe links and the
        // localized static fallbacks in the markup remain fully functional.
      });
  }

  function renderRecentReleases(releases) {
    var container = document.getElementById("changelog-list");
    if (!container || !Array.isArray(releases)) return;
    var stable = releases.filter(function (rel) {
      return rel && !rel.draft && !rel.prerelease;
    }).slice(0, 3);
    if (!stable.length) return;

    if (!staticChangelog) staticChangelog = container.cloneNode(true);

    while (container.firstChild) {
      container.removeChild(container.firstChild);
    }
    changelogShowingApi = true;

    stable.forEach(function (rel) {
      var card = document.createElement("article");
      card.className = "changelog-card";

      var head = document.createElement("div");
      head.className = "changelog-card-head";
      var tag = document.createElement("strong");
      tag.textContent = extractBuildLabel(rel.tag_name, rel.name);
      var dt = document.createElement("span");
      dt.textContent = formatLocaleDate(rel.published_at) || rel.tag_name || "";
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
      summary.textContent = rawBody.length > 180 ? rawBody.slice(0, 177) + "…" : (rawBody || dict()["releases.summaryFallback"]);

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
          lastReleasesList = cached.data;
          if (activeLang === "en") renderChangelog();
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
        lastReleasesList = list;
        // Polish visitors keep the curated static cards; English visitors get
        // cards generated from the (English) release bodies.
        if (activeLang === "en") renderChangelog();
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
        copyBtn.textContent = dict()["verify.copied"];
        setTimeout(function () {
          copyBtn.textContent = dict()["verify.copy"];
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
      pl: {
        title: "Komunikator · Aktywne pole tekstowe",
        key: "F9",
        engine: "Whisper GGML · lokalnie w RAM",
        contextHtml: "Dyktujesz bez odrywania wzroku od rozmowy:",
        caption: "Pisanie na żywo przez Win32 SendInput (<1 ms) ze stabilizacją LocalAgreement — bez ruszania schowka.",
        steps: [
          "Cześć! ",
          "Przesyłam podsumowanie dzisiejszego spotkania. ",
          "Zamykamy wdrożenie w piątek o 14:00, ",
          "a wszystkie testy są już zielone."
        ]
      },
      en: {
        title: "Messenger · Active text field",
        key: "F9",
        engine: "Whisper GGML · local in RAM",
        contextHtml: "Dictate without taking your eyes off the conversation:",
        caption: "Live typing through Win32 SendInput (<1 ms) with LocalAgreement stabilization — the clipboard stays untouched.",
        steps: [
          "Hi! ",
          "Sending over a summary of today's meeting. ",
          "We are closing the rollout on Friday at 2:00 PM, ",
          "and all tests are already green."
        ]
      }
    },
    email: {
      pl: {
        title: "Outlook · Nowa wiadomość",
        key: "F9",
        engine: "Whisper GGML + komendy głosowe",
        contextHtml: "Komenda głosowa <span class=\"selected-chip\">„nowy akapit”</span> automatycznie łamie wiersze:",
        caption: "Prywatny słownik poprawia nazwy projektów, a po zakończeniu schowek pozostaje nienaruszony.",
        steps: [
          "Dzień dobry,\n\n",
          "dziękuję za wczorajszą rozmowę. ",
          "W załączniku przesyłam zaktualizowany harmonogram prac dla projektu VoiceTyper.\n\n",
          "Pozdrawiam serdecznie!"
        ]
      },
      en: {
        title: "Outlook · New message",
        key: "F9",
        engine: "Whisper GGML + voice commands",
        contextHtml: "A voice command <span class=\"selected-chip\">“new paragraph”</span> breaks the lines automatically:",
        caption: "The private dictionary fixes project names, and once it is done your clipboard remains untouched.",
        steps: [
          "Hello,\n\n",
          "thank you for yesterday's call. ",
          "Attached is the updated project schedule for VoiceTyper.\n\n",
          "Best regards!"
        ]
      }
    },
    rewrite: {
      pl: {
        title: "Dokument · Głosowa edycja zaznaczenia",
        key: "F10",
        engine: "Opcjonalna edycja AI · Groq Llama 3.1",
        contextHtml: "Zaznaczono tekst, a potem powiedziano: <span class=\"selected-chip\">„napisz zwięźlej i bardziej formalnie”</span>",
        caption: "VoiceTyper odczytuje zaznaczenie, przetwarza Twoje polecenie głosowe i wkleja gotowy tekst.",
        steps: [
          "Uprzejmie informuję, ",
          "że raport za trzeci kwartał został ukończony ",
          "i jest gotowy do akceptacji."
        ]
      },
      en: {
        title: "Document · Voice editing of the selection",
        key: "F10",
        engine: "Optional AI editing · Groq Llama 3.1",
        contextHtml: "Text was selected, then spoken at: <span class=\"selected-chip\">“make it shorter and more formal”</span>",
        caption: "VoiceTyper reads the selection, processes your voice command and pastes the finished text.",
        steps: [
          "Please be advised, ",
          "that the third-quarter report has been completed ",
          "and is ready for review."
        ]
      }
    }
  };

  function scenarioData(key) {
    var scenario = SCENARIOS[key] || SCENARIOS.chat;
    return scenario[activeLang] || scenario.pl;
  }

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
    var scenario = scenarioData(key);
    var d = dict();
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
      if (demoPillState) demoPillState.textContent = d["demo.stateInserted"];
      return;
    }

    if (demoText) demoText.textContent = "";
    if (demoPill) demoPill.setAttribute("data-state", "listening");
    if (demoPillState) demoPillState.textContent = d["demo.stateListening"];

    var tokens = fullText.match(/(\S+|\s+)/g) || [];
    var idx = 0;

    function tick() {
      if (idx >= tokens.length) {
        if (demoPill) demoPill.setAttribute("data-state", "done");
        if (demoPillState) demoPillState.textContent = d["demo.stateDone"];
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
